"""Optional LLM connection (Groq Cloud, OpenAI-compatible chat API), configured only through environment
variables (or a local .env file loaded at start-up):

    GROQ_API_KEY            required to enable the LLM; never sent to the browser, never logged
    GROQ_MODEL              default openai/gpt-oss-120b
    GROQ_BASE_URL           default https://api.groq.com/openai/v1
    GROQ_TIMEOUT_S          per request, default 20
    GROQ_MAX_TOKENS         answer limit per call, default 500
    GROQ_MAX_CALLS_PER_MIN  local budget, default 20

The LLM is only ever used for wording and for explaining numbers the backend already computed.
Calls retry with backoff on 429 / 5xx / timeouts (honouring Retry-After), identical requests are
served from a short cache, a per-minute budget protects the quota, and every failure is reduced to
a safe category: no response body, key or header is ever surfaced or logged.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Awaitable, Callable

from .explain import LLMExplainer, TemplateExplainer

DEFAULT_MODEL = "openai/gpt-oss-120b"
DEFAULT_BASE = "https://api.groq.com/openai/v1"
MAX_INPUT_CHARS = 8000
CACHE_TTL_S, CACHE_MAX = 600, 128
RETRIES, BACKOFF_S, RETRY_AFTER_CAP_S = 3, 1.0, 15.0

MESSAGES = {
    "not_configured": "No API key is set (GROQ_API_KEY).",
    "auth": "The API key was rejected by the provider.",
    "model": "The model was not found or this key has no access to it.",
    "rate_limit": "The provider's rate limit was reached.",
    "timeout": "The provider did not answer in time.",
    "network": "The provider could not be reached.",
    "server": "The provider reported an internal error.",
    "bad_response": "The provider returned an unexpected response.",
    "budget": "The local call budget for this minute is used up.",
}


class LLMError(Exception):
    def __init__(self, category: str, retry_after: float | None = None) -> None:
        super().__init__(MESSAGES.get(category, category))
        self.category, self.retry_after = category, retry_after

    @property
    def message(self) -> str:
        return MESSAGES.get(self.category, self.category)


def load_env(path: str | Path) -> list[str]:
    """Read KEY=VALUE lines from a .env file into os.environ without overriding real environment variables."""
    p, loaded = Path(path), []
    if not p.exists():
        return loaded
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and v and k not in os.environ:
            os.environ[k] = v
            loaded.append(k)
    return loaded


_local_key_file: Path | None = None


def use_local_credentials(path: Path):
    """Only the local app entrypoint opts into reading the demo key on each request."""
    global _local_key_file
    _local_key_file = path


def config() -> dict:
    env = os.environ
    key = env.get("GROQ_API_KEY", "").strip()
    if _local_key_file and _local_key_file.is_file() and env.get("GROQ_BASE_URL", DEFAULT_BASE).rstrip("/") == DEFAULT_BASE:
        for line in _local_key_file.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = line.partition("=")
            if sep and name.strip() == "GROQ_API_KEY":
                key = value.strip().strip(chr(34)).strip(chr(39))
                break
    return {"provider": "Groq Cloud", "configured": bool(key), "model": env.get("GROQ_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL,
            "base_url": env.get("GROQ_BASE_URL", DEFAULT_BASE).rstrip("/"), "timeout": float(env.get("GROQ_TIMEOUT_S", 20)),
            "max_tokens": int(env.get("GROQ_MAX_TOKENS", 500)), "max_calls_per_min": int(env.get("GROQ_MAX_CALLS_PER_MIN", 20)), "_key": key}


class Client:
    """Process-wide Groq client: retries, cache, budget and counters. Safe to call from several threads."""

    def __init__(self, sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> None:
        self.sleep, self.clock = sleep, clock
        self.lock = threading.Lock()
        self.cache: dict[str, tuple[float, str]] = {}
        self.recent: deque[float] = deque()
        self._credential_identity = None
        self.stats = {"calls": 0, "retries": 0, "failures": 0, "cache_hits": 0, "last_error": None, "last_ok": None}

    # ── transport ──
    def _request(self, cfg: dict, path: str, body: bytes | None) -> dict:
        req = urllib.request.Request(cfg["base_url"] + path, data=body, method="POST" if body else "GET",
                                     headers={"Authorization": f"Bearer {cfg['_key']}", "Content-Type": "application/json", "User-Agent": "hospital-digital-twin"})
        try:
            with urllib.request.urlopen(req, timeout=cfg["timeout"]) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            retry_after = None
            try:
                retry_after = float(e.headers.get("Retry-After")) if e.headers.get("Retry-After") else None
            except ValueError:
                pass
            category = {401: "auth", 403: "auth", 404: "model", 429: "rate_limit"}.get(e.code, "server" if e.code >= 500 else "bad_response")
            raise LLMError(category, retry_after) from None
        except TimeoutError:
            raise LLMError("timeout") from None
        except urllib.error.URLError as e:
            raise LLMError("timeout" if isinstance(getattr(e, "reason", None), TimeoutError) else "network") from None
        except (json.JSONDecodeError, ValueError):
            raise LLMError("bad_response") from None

    def _with_retries(self, cfg: dict, path: str, body: bytes | None) -> dict:
        for attempt in range(RETRIES):
            try:
                return self._request(cfg, path, body)
            except LLMError as e:
                if e.category not in ("rate_limit", "server", "timeout", "network") or attempt == RETRIES - 1:
                    raise
                self.stats["retries"] += 1
                delay = min(e.retry_after, RETRY_AFTER_CAP_S) if e.retry_after is not None else BACKOFF_S * 2 ** attempt
                self.sleep(delay)
        raise LLMError("server")                                     # unreachable; keeps the type checker honest

    def _budget(self, limit: int) -> None:
        now = self.clock()
        while self.recent and now - self.recent[0] > 60:
            self.recent.popleft()
        if len(self.recent) >= limit:
            raise LLMError("budget")
        self.recent.append(now)

    # ── public ──
    def _sync_identity(self, cfg):
        identity = hashlib.sha256((cfg["base_url"]+"|"+cfg["model"]+"|"+cfg["_key"]).encode()).digest()
        with self.lock:
            if identity != self._credential_identity:
                self._credential_identity = identity
                self.stats.update(last_error=None,last_ok=None,last_inference=None,reachable=None,authenticated=None)

    def chat(self, system: str, user: str, max_tokens: int | None = None, structured: bool = False) -> str:
        cfg = config()
        self._sync_identity(cfg)
        if not cfg["configured"]:
            raise LLMError("not_configured")
        system, user = system[:MAX_INPUT_CHARS], user[:MAX_INPUT_CHARS]
        limit = min(max_tokens or cfg["max_tokens"], cfg["max_tokens"])
        key = hashlib.sha256(f"{cfg['_key']}|{cfg['base_url']}|{cfg['model']}|{limit}|{structured}|{system}|{user}".encode()).hexdigest()
        with self.lock:
            hit = self.cache.get(key)
            if hit and self.clock() - hit[0] < CACHE_TTL_S:
                self.stats["cache_hits"] += 1
                return hit[1]
            self._budget(cfg["max_calls_per_min"])
            self.stats["calls"] += 1
        body = json.dumps({**({"response_format":{"type":"json_object"}} if structured else {}), "model": cfg["model"], "temperature": 0.1, "max_tokens": limit,
                           "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}).encode()
        try:
            data = self._with_retries(cfg, "/chat/completions", body)
            text = data["choices"][0]["message"]["content"] or ""
        except LLMError as e:
            self._failed(e.category)
            raise
        except (KeyError, IndexError, TypeError):
            self._failed("bad_response")
            raise LLMError("bad_response") from None
        if not text.strip():
            self._failed("bad_response")
            raise LLMError("bad_response")
        with self.lock:
            self.stats.update(reachable=True,authenticated=True)
            self.stats["last_error"] = None
            self.stats["last_inference"] = datetime.now(timezone.utc).isoformat()
            if len(self.cache) >= CACHE_MAX:
                self.cache.pop(next(iter(self.cache)))
            self.cache[key] = (self.clock(), text)
            self.stats["last_ok"] = datetime.now(timezone.utc).isoformat()
        return text

    def select_read_tool(self, question, context, names):
        cfg = config()
        self._sync_identity(cfg)
        with self.lock:
            self._budget(cfg["max_calls_per_min"])
            self.stats["calls"] += 1
        schema = {"name": "read_operations", "description": "Select a read-only aggregate hospital query or hypothetical demand preview.",
                  "parameters": {"type":"object","properties":{"query":{"type":"string","enum":names},
                  "unit":{"type":"string","enum":["ER","ICU","WARD","unspecified"]}},
                  "required":["query","unit"],"additionalProperties":False}}
        messages = [{"role":"system","content":"Classify an operations question. Use unknown when unsupported. Do not infer a unit unless the user or the supplied context identifies it."},
                    {"role":"user","content":json.dumps({"question":question,"previous_topic":context},ensure_ascii=False)}]
        body = {"model":cfg["model"],"messages":messages,"tools":[{"type":"function","function":schema}],
                "tool_choice":{"type":"function","function":{"name":"read_operations"}},"max_completion_tokens":512}
        try:
            response = self._with_retries(cfg,"/chat/completions",json.dumps(body).encode())
            call = response["choices"][0]["message"]["tool_calls"][0]["function"]
            args = json.loads(call["arguments"])
            if call["name"] != schema["name"] or args.get("query") not in names or args.get("unit") not in ("ER","ICU","WARD","unspecified"):
                raise ValueError()
            with self.lock:
                self.stats.update(reachable=True,authenticated=True,last_error=None,last_inference=datetime.now(timezone.utc).isoformat())
            return args["query"], None if args["unit"]=="unspecified" else args["unit"]
        except LLMError as exc:
            self._failed(exc.category)
            raise
        except (IndexError, KeyError, ValueError, TypeError):
            raise LLMError("bad_response") from None

    def _failed(self, category: str) -> None:
        with self.lock:
            self.stats["failures"] += 1
            self.stats["last_error"] = category
            self.stats["reachable"] = category not in ("network","timeout")
            if category=="auth":
                self.stats["authenticated"] = False

    def test(self, inference=False) -> dict:
        """A real round trip: list the models available to the key (cheap, uses no tokens)."""
        cfg = config()
        self._sync_identity(cfg)
        if not cfg["configured"]:
            return {"ok": False, "category": "not_configured", "message": MESSAGES["not_configured"], "model": cfg["model"]}
        started = self.clock()
        try:
            data = self._with_retries(cfg, "/models", None)
        except LLMError as e:
            self._failed(e.category)
            return {"ok": False, "category": e.category, "message": e.message, "model": cfg["model"], "latency_ms": round((self.clock() - started) * 1000)}
        ids = [m.get("id") for m in data.get("data", []) if isinstance(m, dict)]
        found = cfg["model"] in ids
        with self.lock:
            self.stats.update(reachable=True,authenticated=True,last_error=None if found else "model")
            if found:
                self.stats["last_ok"] = datetime.now(timezone.utc).isoformat()
        if found and inference:
            try:
                self.chat("Echo the word OK.", "Connectivity check "+str(time.monotonic_ns()), max_tokens=128)
            except LLMError as exc:
                return {"ok":False,"category":exc.category,"message":exc.message,"model":cfg["model"]}
        return {"ok": found, "category": "ok" if found else "model", "model": cfg["model"], "models_available": len(ids),
                "message": "Connected." if found else MESSAGES["model"], "latency_ms": round((self.clock() - started) * 1000)}


client = Client()


def completion(structured: bool = False) -> Callable[[str, str], Awaitable[str]] | None:
    """Async (system, user) -> text, or None when no key is configured."""
    if not config()["configured"]:
        return None
    return lambda system, user: asyncio.to_thread(client.chat, system, user, structured=structured)


def explainer():
    """LLM-worded summary when a key is configured, otherwise the deterministic template."""
    complete = completion()
    return LLMExplainer(complete) if complete else TemplateExplainer()


def status() -> dict:
    cfg = config()
    client._sync_identity(cfg)
    err = client.stats["last_error"]
    state = ("unconfigured" if not cfg["configured"] else err if err else
             "responding" if client.stats.get("last_inference") else
             "authenticated" if client.stats.get("last_ok") else "configured")
    return {"state": state, "provider": cfg["provider"], "model": cfg["model"], "configured": cfg["configured"], "stats": dict(client.stats),
            "limits": {"timeout_s": cfg["timeout"], "max_tokens": cfg["max_tokens"], "max_calls_per_min": cfg["max_calls_per_min"]},
            "env": ["GROQ_API_KEY", "GROQ_MODEL", "GROQ_BASE_URL", "GROQ_TIMEOUT_S", "GROQ_MAX_TOKENS", "GROQ_MAX_CALLS_PER_MIN"]}
