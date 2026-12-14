"""Hospital service/domain facade; HTTP transport lives in app.py."""
from __future__ import annotations
from hospital_agents.sql_backend import connect as sql_connect

import asyncio
import hashlib
import json
import math
import sqlite3
import threading
import uuid
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from pathlib import Path

from db.compatibility import validate
from db.build_db import build as build_runtime_database
from hospital_agents.bed_flow import BedFlow, ScenarioFlow
from hospital_agents import Orchestrator, Settings, insights, llm
from hospital_agents.assistant import Assistant
from hospital_agents.audit import InMemoryAudit, JsonlAudit
from hospital_agents.auth import Auth, AuthError, Principal
from hospital_agents.contracts import (PoolAdjustment, Reschedule, Proposal, SlotKey, PolicyBundle,
                                       action_from_dict, invert, to_jsonable)
from hospital_agents.arbitration import Arbitrator
from hospital_agents.explain import TemplateExplainer
from hospital_agents.localize import decision_texts, has_sandbox_effect, no_action_reason, overlay, reason_codes
from hospital_agents.card import describe
from hospital_agents.messages import Msg, codes, render
from hospital_agents.policies import CompositeRetriever, CorpusRetriever, FolderPolicyRetriever
from hospital_agents.ports import AuditEvent
from hospital_agents.store import DecisionStore, atomic_write
from hospital_agents.twin_data import BED_UNITS, Scenario, TwinData, apply_actions

ROOT = Path(__file__).resolve().parents[1]


class ApiError(Exception):
    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status, self.message = status, message


class App:
    def __init__(self, data_dir: Path, runtime: Path = ROOT / "runtime", policy_dir: Path = ROOT / "policies", *, twin_factory=None, remote=None) -> None:
        self.remote = remote
        if remote:
            runtime = Path(remote.directory.name)
            policy_dir = runtime / 'policies'
        self.data_dir, self.runtime, self.policy_dir = Path(data_dir), Path(runtime), Path(policy_dir)
        self.runtime.mkdir(parents=True, exist_ok=True)
        self.policy_dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        db_path = self.runtime / "hdt.sqlite"
        if not remote and not db_path.exists() and (twin_factory is None or twin_factory is TwinData):
            build_runtime_database(data_dir=self.data_dir, db_path=db_path)
        self.dataset_version = None
        if db_path.exists():
            with closing(sql_connect(db_path)) as db:
                validate(db, self.data_dir)
                self.dataset_version = db.execute("SELECT value FROM hdt_metadata WHERE key='dataset_sha256'").fetchone()[0]
                db.execute("PRAGMA journal_mode=WAL")
        from functools import lru_cache
        self._historical_overview = lru_cache(maxsize=12)(self._build_historical_overview)
        self._quality_lock = threading.Lock()
        self._quality = None
        if remote:
            from hospital_agents.pg_backend import PgTables, PgAudit, PgAuth, PgStore
            from db.compatibility import dataset_id
            with remote.db.transaction() as conn:
                meta=dict(conn.execute("SELECT key,value FROM hdt_metadata"))
            if meta.get("schema_version")!="1" or meta.get("dataset_id")!=dataset_id(self.data_dir):
                raise RuntimeError("PostgreSQL migration or dataset version mismatch")
            self.dataset_version=meta["dataset_id"]
            self.twin=TwinData(self.data_dir,tables=PgTables(remote.db,self.runtime))
        else:
            self.twin = (twin_factory or TwinData)(db_path)
        corpus = self.data_dir / "combined.json"
        self.corpus = CorpusRetriever(corpus) if corpus.exists() else None
        self.audit = PgAudit(remote.db) if remote else JsonlAudit(self.runtime / "audit.jsonl")
        self.auth = PgAuth(remote.db) if remote else Auth(self.runtime / "users.json", session_db=self.runtime / "sessions.sqlite")
        self.store = PgStore(remote.db) if remote else DecisionStore(self.runtime)
        self.drafts_path = self.runtime / "scenario_drafts.json"
        self.scenario_drafts = json.loads(self.drafts_path.read_text(encoding="utf-8")) if self.drafts_path.exists() else {}
        if remote:
            remote.refresh(self)
        self.flow = BedFlow(self.twin)
        self.ward_flow = BedFlow(self.twin,"WARD")
        self.assistant = Assistant(self)
        self._alert_cache: dict[tuple, dict] = {}
        self._alert_lock = threading.Lock()

    @property
    def applied(self):
        return self.store.applied

    # ───────────── helpers ─────────────
    def log(self, actor: str, action: str, version: str = "", **detail) -> None:
        self.audit.record(AuditEvent(actor, action, datetime.now(timezone.utc), version, to_jsonable(detail)))

    @staticmethod
    def _need(principal: Principal | None, permission: str) -> Principal:
        try:
            return Auth.require(principal, permission)
        except AuthError as e:
            raise ApiError(HTTPStatus(e.status), e.message) from None

    def parse_as_of(self, raw: str | None) -> datetime:
        try:
            as_of = datetime.fromisoformat(raw) if raw is not None else self.twin.default_as_of
            if as_of.tzinfo is not None:
                as_of = as_of.astimezone(timezone(timedelta(hours=2))).replace(tzinfo=None)
            as_of = as_of.replace(minute=0, second=0, microsecond=0)
        except (ValueError, TypeError, OverflowError):
            raise ApiError(HTTPStatus.BAD_REQUEST, "as_of must be an ISO datetime") from None
        lo, hi = datetime.fromisoformat(self.twin.first_day), datetime.fromisoformat(self.twin.last_day)
        if not lo <= as_of <= hi.replace(hour=23):
            raise ApiError(HTTPStatus.BAD_REQUEST, f"as_of must lie within {lo.date()} and {hi.date()}")
        return as_of

    def parse_scenario(self, body: dict) -> Scenario:
        unit = body.get("unit", "ICU")
        try:
            raw_multiplier = body.get("multiplier", body.get("demand_multiplier", 1.0))
            mult = math.nan if isinstance(raw_multiplier, bool) else float(raw_multiplier)
        except (TypeError, ValueError, OverflowError):
            mult = math.nan
        if unit not in ("ER", "ICU", "WARD", "CLINIC") or not (math.isfinite(mult) and 0.1 <= mult <= 50):
            raise ApiError(HTTPStatus.BAD_REQUEST, "unit must be ER, ICU, WARD or CLINIC and multiplier within 0.1-50")
        horizon = body.get("horizon", 7)
        seed = body.get("seed", 0)
        if isinstance(horizon, bool) or not isinstance(horizon, int) or not 1 <= horizon <= 30:
            raise ApiError(HTTPStatus.BAD_REQUEST, "horizon must be an integer from 1 to 30 days")
        if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= 2**31 - 1:
            raise ApiError(HTTPStatus.BAD_REQUEST, "seed must be an integer from 0 to 2147483647")
        interventions = body.get("interventions", [])
        if not isinstance(interventions, list) or len(interventions) > 100:
            raise ApiError(HTTPStatus.BAD_REQUEST, "interventions must be a list with at most 100 entries")
        if unit == "CLINIC" and interventions:
            raise ApiError(HTTPStatus.BAD_REQUEST, "clinic scheduling cannot be combined with bed, staff, or OR interventions")
        normalized = []
        for i, raw in enumerate(interventions):
            if not isinstance(raw, dict) or not isinstance(raw.get("type"), str):
                raise ApiError(HTTPStatus.BAD_REQUEST, f"interventions[{i}] must be an object with a type")
            kind = raw["type"]
            item = dict(raw)
            if kind == "demand_change":
                u = item.get("unit")
                x = item.get("x")
                if u not in ("ER", "ICU", "WARD") or isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or not 0.1 <= x <= 50:
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"interventions[{i}] demand_change requires unit ER/ICU/WARD and x from 0.1 to 50")
            elif kind == "er_arrivals_surge":
                x = item.get("x")
                if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or not 0.1 <= x <= 50:
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"interventions[{i}] er_arrivals_surge requires x from 0.1 to 50")
            elif kind == "staff_change":
                u, role = item.get("unit"), item.get("role")
                if u not in BED_UNITS or role not in ("NURSE", "DOCTOR") or ("delta" in item) == ("absent_pct" in item):
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"interventions[{i}] staff_change requires unit ER/ICU/WARD, role NURSE/DOCTOR, and exactly one of delta or absent_pct")
                value = item.get("delta", item.get("absent_pct"))
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"interventions[{i}] staff_change value must be finite")
                if "delta" in item and (not isinstance(value, int) or not -1000 <= value <= 1000):
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"interventions[{i}] staff delta must be an integer from -1000 to 1000")
                if "absent_pct" in item and not 0 <= value <= 100:
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"interventions[{i}] absent_pct must be from 0 to 100")
            elif kind == "bed_change":
                d = item.get("delta")
                if item.get("unit") not in BED_UNITS or isinstance(d, bool) or not isinstance(d, int) or not -1000 <= d <= 1000:
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"interventions[{i}] bed_change requires unit ER/ICU/WARD and integer delta from -1000 to 1000")
            elif kind == "or_closed":
                dates = item.get("dates", [])
                if not isinstance(dates, list) or not dates or any(not isinstance(d, str) for d in dates):
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"interventions[{i}] or_closed requires a non-empty dates list")
                try:
                    for d in dates:
                        if datetime.fromisoformat(d).date().isoformat() != d:
                            raise ValueError()
                except ValueError:
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"interventions[{i}] dates must be ISO dates") from None
                if item.get("or_id") is not None and (not isinstance(item["or_id"], str) or not item["or_id"]):
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"interventions[{i}] or_id must be a non-empty string")
                known_rooms = {r["or_id"] for r in self.twin.t["operating_rooms"]}
                if item.get("or_id") is not None and item["or_id"] not in known_rooms:
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"interventions[{i}] names unknown OR {item['or_id']!r}")
            elif kind == "reschedule_surgery":
                if not isinstance(item.get("booking_id"), str) or not item["booking_id"] or not isinstance(item.get("target"), dict):
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"interventions[{i}] reschedule_surgery requires booking_id and target")
                target = item["target"]
                try:
                    if target.get("domain") != "OR" or not isinstance(target.get("resource_id"), str) or not target["resource_id"]:
                        raise ValueError()
                    start = datetime.fromisoformat(target["start"])
                    if start.tzinfo is not None:
                        local = start.astimezone(timezone(timedelta(hours=2))).replace(tzinfo=None)
                        item["target"] = {**target, "start": local.isoformat()}
                except (KeyError, TypeError, ValueError, OverflowError):
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"interventions[{i}] target requires domain OR, resource_id and ISO start") from None
                if target["resource_id"] not in {r["or_id"] for r in self.twin.t["operating_rooms"]}:
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"interventions[{i}] names unknown OR {target['resource_id']!r}")
                if item["booking_id"] not in {r["surgery_id"] for r in self.twin.t["surgeries"]}:
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"interventions[{i}] names unknown surgery {item['booking_id']!r}")
            else:
                raise ApiError(HTTPStatus.BAD_REQUEST, f"interventions[{i}] has unsupported type {kind!r}")
            normalized.append(item)
        data_version = self.dataset_version or "csv-snapshot-2026-11-09"
        return Scenario(unit, mult, body.get("as_of"), horizon, tuple(normalized),
                        str(data_version), str(body.get("policy_version") or self.policy_fingerprint()),
                        seed, str(body.get("created_by", "")))

    def policy_fingerprint(self) -> str:
        """Changes whenever any structured policy file is added, edited or removed."""
        h = hashlib.sha256()
        for p in sorted(self.policy_dir.glob("*.md")):
            h.update(p.name.encode() + b"\0" + p.read_bytes() + b"\0")
        return h.hexdigest()

    def retriever(self):
        structured = FolderPolicyRetriever(self.policy_dir, extra=self.twin.policy_docs())
        return CompositeRetriever(structured, self.corpus) if self.corpus else structured

    def _orchestrator(self, language: str, audit, use_llm: bool = False, scenario=Scenario()) -> Orchestrator:
        """The LLM wording is used only when a user explicitly creates a decision. Dashboard refreshes, alerts
        and previews always use the deterministic template, so they never spend API quota."""
        return Orchestrator(Settings(language=language if language in ("ar", "en") else "ar"), retriever=self.retriever(),
                            simulator=ScenarioFlow(self.flow, scenario, self.ward_flow), explainer=llm.explainer() if use_llm else TemplateExplainer(), audit=audit)

    def _inputs(self, as_of: datetime, scenario: Scenario):
        return self.twin.inputs(as_of, scenario, [a for _, a in self.applied])

    # ───────────── read-only pages ─────────────
    def meta(self) -> dict:
        return {"first_day": self.twin.first_day, "last_day": self.twin.last_day, "default_as_of": self.twin.default_as_of.isoformat(),
                "units": list(BED_UNITS), "synthetic": True}

    def overview(self, q):
        as_of = self.parse_as_of(q.get("as_of", [None])[0])
        try:
            limit, offset = int(q.get("limit", [20])[0]), int(q.get("offset", [0])[0])
        except (ValueError, TypeError):
            raise ApiError(HTTPStatus.BAD_REQUEST, "Invalid history pagination") from None
        if not 1 <= limit <= 100 or not 0 <= offset <= 1000000:
            raise ApiError(HTTPStatus.BAD_REQUEST, "Invalid history pagination")
        return {**self._historical_overview(as_of), "pack_simulations": insights.recent_runs(self.twin, limit, offset)}

    def _build_historical_overview(self, as_of):
        data = insights.overview(self.twin, as_of, limit=0)
        forecast = self.twin.forecast(as_of)
        data["projected_shortages"] = {
            u: None if (peak := forecast.peak(f"{u}:beds:demand", "upper")) is None else
            max(0, math.ceil(peak - 1e-9) - self.twin.beds_total[u]) for u in BED_UNITS}
        return data
    def capacity(self, q): return insights.capacity(self.twin, self.parse_as_of(q.get("as_of", [None])[0]))
    def staff(self, q): return insights.staff(self.twin, self.parse_as_of(q.get("as_of", [None])[0]))
    def operating_rooms(self, q): return insights.operating_rooms(self.twin, self.parse_as_of(q.get("as_of", [None])[0]))
    def forecasts(self, q):
        result = insights.forecasts(self.twin, self.parse_as_of(q.get("as_of", [None])[0]))
        result["historical_capacity"] = dict(self.twin.beds_total)
        result["sandbox_capacity"] = self.sandbox()["capacities"]
        return result

    def quality(self) -> dict:
        with self._quality_lock:
            if self._quality is None:
                self._quality = insights.quality(self.twin, ROOT / "validation_report.json")
            tables = dict(self._quality["tables"])
            for name in ("simulation_runs", "simulation_events"):
                tables[name] = len(self.twin.t[name])
            return {**self._quality, "tables": tables}

    def nurse_policy_units(self) -> set[str]:
        return {d.unit for d in FolderPolicyRetriever(self.policy_dir).docs if d.key == "nurse.max_patients_per_nurse" and d.approved}

    def _alerts_for(self, as_of: datetime) -> dict:
        """Baseline agents run + alerts, cached per (moment, sandbox revision, policy revision). No LLM involved."""
        key = (as_of.isoformat(), self.store.revision, self.policy_fingerprint())
        with self._alert_lock:
            if key not in self._alert_cache:
                decision = asyncio.run(self._orchestrator("en", InMemoryAudit()).run(self._inputs(as_of, Scenario())))
                items = insights.build_alerts(self.twin, as_of, decision, self.nurse_policy_units(), self.quality(), llm.config()["configured"], self.flow.ready(as_of))
                text = lambda a: (f"{a.pool.replace(':', ' ')} {a.delta:+d}" if isinstance(a, PoolAdjustment) else
                                  f"move {a.booking_id} to {a.to_slot.resource_id} on {a.to_slot.start:%d %b}" if isinstance(a, Reschedule) else "alert")
                if len(self._alert_cache) >= 20:
                    self._alert_cache.pop(next(iter(self._alert_cache)))
                self._alert_cache[key] = {
                    "as_of": as_of.isoformat(), "alerts": items, "needs_attention": sum(a["severity"] != "info" for a in items),
                    "unmet": dict(decision.card.unmet), "baseline": {"accepted": len(decision.accepted), "rejected": len(decision.rejected), "bottleneck": decision.card.critical_bottleneck},
                    "recommendations": [{"agent": p.agent, "summary": "; ".join(text(a) for a in p.actions),
                                         "summary_ar": "; ".join(render(describe(a), "ar") for a in p.actions),
                                         "actions": to_jsonable(p.actions), "rationale": list(p.rationale),
                                         "rationale_ar": [render(x, "ar") for x in p.rationale],
                                         "impact_basis": "simulated" if p.impact is not None else "assumed" if p.effects else "none"} for p in decision.accepted
                                         if not decision.card.transfer_review or p.id not in decision.card.transfer_review["proposal_ids"]
                                         or decision.card.transfer_review["recommended_beds"] == decision.card.transfer_review.get("review_quantity", -1)],
                    "rejected": [{"agent": r.proposal.agent, "reasons": list(r.reasons), "reasons_ar": [render(x, "ar") for x in r.reasons],
                                  "reason_codes": [c for m in r.reasons for c in codes(m)]} for r in decision.rejected]}
            return self._alert_cache[key]

    def alerts(self, q: dict) -> dict:
        return self._alerts_for(self.parse_as_of(q.get("as_of", [None])[0]))

    def twin_map(self, q): return insights.twin_map(self.twin, self.parse_as_of(q.get("as_of", [None])[0]))

    def ready(self):
        if self.remote:
            import psycopg
            from psycopg_pool import PoolTimeout
            try:
                with self.remote.db.transaction() as conn:
                    return conn.execute("SELECT value FROM hdt_metadata WHERE key='dataset_id'").fetchone()==(self.dataset_version,)
            except (psycopg.Error, PoolTimeout):
                return False
        import os
        from db.compatibility import VERSION
        try:
            if not all(os.access(p, os.W_OK) and p.is_dir() for p in (self.runtime,self.policy_dir)):
                return False
            if not self.auth.file.is_file() or self.auth.users.get("manager",{}).get("role") != "operations_manager":
                return False
            if self.store.generation and not self.store.file.is_file():
                return False
            with closing(sqlite3.connect(self.auth.session_db.resolve().as_uri()+"?mode=ro", uri=True, timeout=0.3)) as sessions:
                sessions.execute("SELECT token_hash FROM sessions LIMIT 1").fetchone()
            with closing(sqlite3.connect((self.runtime / "hdt.sqlite").resolve().as_uri()+"?mode=ro", uri=True, timeout=0.3)) as db:
                db.execute("SELECT simulation_id FROM simulation_runs INDEXED BY hdt_runs_recent LIMIT 1").fetchone()
                return (db.execute("PRAGMA user_version").fetchone()[0] == VERSION
                        and db.execute("SELECT value FROM hdt_metadata WHERE key='dataset_sha256'").fetchone() == (self.dataset_version,)
                        and bool(db.execute("SELECT bed_id FROM beds LIMIT 1").fetchone()))
        except (OSError, sqlite3.Error):
            return False

    def health(self) -> dict:
        return {"ok": True, "time": datetime.now(timezone.utc).isoformat(), "data": {"from": self.twin.first_day, "to": self.twin.last_day},
                "llm": {"configured": llm.config()["configured"]}, "sandbox_revision": self.store.revision,
                "pending": sum(1 for r in self.store.records.values() if r["status"] == "PENDING"), "synthetic": True}

    def llm_test(self, principal: Principal | None = None) -> dict:
        """A real connection check against the provider. Reads .env again first so a freshly added key works."""
        self._need(principal, "run")
        result = llm.client.test(inference=True)
        self.log(principal.username, "llm.test", ok=result["ok"], category=result["category"])
        return result

    # ───────────── assistant ─────────────
    def assistant_ask(self, body: dict, principal: Principal | None = None) -> dict:
        p = self._need(principal, "read")
        message = str(body.get("message", "")).strip()
        if not message:
            raise ApiError(HTTPStatus.BAD_REQUEST, "message is required")
        selected_beds = body.get("selected_beds")
        if selected_beds is not None and (type(selected_beds) is not int or selected_beds < 0):
            raise ApiError(HTTPStatus.BAD_REQUEST, "selected_beds must be a non-negative integer")
        for key in ("decision_id", "simulation_id"):
            if body.get(key) is not None and not isinstance(body[key], str):
                raise ApiError(HTTPStatus.BAD_REQUEST, f"{key} must be a string")
        as_of = self.parse_as_of(body.get("as_of"))
        with self.lock:
            out = self.assistant.ask(p.username, message, as_of, str(body.get("language", "ar")),
                                     body.get("decision_id"), body.get("simulation_id"), can_preview=p.role in ("operations_manager","analyst","clinician"),
                                     selected_beds=selected_beds)
        self.log(p.username, "assistant.ask", intent=out["intent"], mode=out["mode"], notes=out["notes"])
        return out

    def assistant_history(self, principal: Principal | None = None) -> dict:
        p = self._need(principal, "read")
        return {"history": self.assistant.history(p.username), "mode": "llm" if llm.config()["configured"] else "local"}

    def assistant_reset(self, principal: Principal | None = None) -> dict:
        self.assistant.reset(self._need(principal, "read").username)
        return {"ok": True}

    def status(self, as_of=None) -> dict:
        q = self.quality()
        model = llm.status()
        live = model["state"] == "responding"
        flow_ready = self.flow.ready(self.parse_as_of(as_of))
        return {
            "llm": model,
            "features": [
                {"name": "Executive summary wording", "available": live,
                 "note": "LLM wording, accepted only if every sentence is supported by the evidence." if live else "Live inference is unconfirmed. Local wording is available."},
                {"name": "AI assistant: local answers", "available": True, "note": "Answers from the backend data by intent, with sources. Works without a key."},
                {"name": "AI assistant: LLM-assisted answers", "available": live, "note": "Re-words the same evidence; rejected if unsupported." if live else "Live inference is unconfirmed. Local wording is available."},
                {"name": "Natural-language what-if questions", "available": True, "note": "Runs isolated demand previews and compares recent scenarios."},
                {"name": "Simulation engine (waiting time, queues)", "available": flow_ready, "note": "Empirical bed-access replay with historical validation." if flow_ready else "Insufficient usable history at the selected time."},
                {"name": "Source search (BM25, Arabic and English)", "available": True, "note": "Runs locally on the corpus and the pack policies."},
                {"name": "Constraint checking and arbitration", "available": True, "note": "Deterministic; runs locally."}],
            "persistence": {"decisions": len(self.store.records), "applied_in_sandbox": len(self.applied), "sandbox_revision": self.store.revision, "repairs": self.store.repairs,
                            "audit_events": len(self.audit_tail(10_000)), "runtime_dir": "PostgreSQL" if self.remote else str(self.runtime), "backend": self.twin.storage_backend},
            "corpus": getattr(self.corpus, "stats", None), "data": {"period": q["period"], "days": q["days"], "tables": q["tables"]},
            "quality": q["summary"], "generated_at": datetime.now(timezone.utc).isoformat()}

    def knowledge(self, q: dict) -> dict:
        query = (q.get("q", [""])[0] or "").strip()[:200]
        r = self.retriever()
        passages = asyncio.run(r.search(query, 8)) if query else []
        kind = lambda p: "policy value" if p.doc_id.startswith("dashboard-") else ("pack policy" if p.doc_id.startswith("POL-") else "corpus")
        sources = [{"id": s["id"], "title": s["title"], "version": s.get("version"), "country": s.get("country"),
                    "status": s.get("status"), "license": s.get("license_note") or s.get("license") or s.get("reuse") or None}
                   for s in (self.corpus.sources.values() if self.corpus else [])]
        values = [{"unit": d.unit, "key": d.key, "value": d.value, "source": d.source}
                  for d in FolderPolicyRetriever(self.policy_dir).docs if d.key and d.approved]
        return {"query": query, "passages": [{"id": p.doc_id, "source": p.source, "text": p.text[:600], "score": p.score, "kind": kind(p)} for p in passages],
                "sources": sources, "corpus": getattr(self.corpus, "stats", None), "policy_values": values,
                "pack_policies": [{"id": d.id, "source": d.source, "text": d.text} for d in self.twin.policy_docs()]}

    # ───────────── what-if ─────────────
    def simulate(self, body: dict, principal: Principal | None = None, *, persist: bool = True) -> dict:
        """Preview a scenario: run the agents on it, apply the accepted actions to a copy of the twin and
        compare capacity and supported bed-flow outcomes. Persist an auditable preview when requested."""
        if principal and not body.get("created_by"):
            body = {**body, "created_by": principal.username}
        as_of, scenario = self.parse_as_of(body.get("as_of")), self.parse_scenario(body)
        scenario = replace(scenario, as_of=as_of.isoformat())
        for i, item in enumerate(scenario.interventions):
            if item["type"] == "reschedule_surgery":
                target_start = datetime.fromisoformat(item["target"]["start"])
                if target_start <= as_of:
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"interventions[{i}] target must be after as_of")
                if (target_start - as_of).days > scenario.horizon:
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"interventions[{i}] target must fall within the scenario horizon")
                if self.twin.snapshot(as_of).booking(item["booking_id"]) is None:
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"interventions[{i}] surgery is not a movable booking at as_of")
            elif item["type"] == "or_closed":
                for day in item["dates"]:
                    closed = datetime.fromisoformat(day)
                    if closed.date() < as_of.date() or (closed.date() - as_of.date()).days >= scenario.horizon:
                        raise ApiError(HTTPStatus.BAD_REQUEST, f"interventions[{i}] closure date must fall within as_of and the scenario horizon")
        with self.lock:
            revision, fingerprint = self.store.revision, self.policy_fingerprint()
            inputs = self._inputs(as_of, scenario)
            orchestrator = self._orchestrator(body.get("language", "en"), InMemoryAudit(), scenario=scenario)
            planning = self._planning_inputs(inputs, scenario)
            decision = asyncio.run(orchestrator.run(planning))
            unrelated_actions = []
            scenario_actions = []
            unrelated_proposal_ids = set()
            for proposal in decision.accepted:
                for action in proposal.actions:
                    item = {"proposal_id": proposal.id, "agent": proposal.agent, "action": to_jsonable(action)}
                    if scenario.unit != "CLINIC" and isinstance(action, Reschedule) and action.from_slot.domain == "CLINIC":
                        item["label_code"] = "not_related_action"
                        item["reason_code"] = "clinic_move_unrelated"
                        item["reason_params"] = {}
                        unrelated_actions.append(item)
                        unrelated_proposal_ids.add(proposal.id)
                    else:
                        scenario_actions.append(item)
            actions = [a for p in decision.accepted for a in p.actions
                       if scenario.unit == "CLINIC" or not (isinstance(a, Reschedule) and a.from_slot.domain == "CLINIC")]
            after = apply_actions(planning.twin, actions)
        f = inputs.forecast
        lang = body.get("language") if body.get("language") in ("ar", "en") else "en"
        relief = {}                                      # pool -> demand relief that rests on an ASSUMPTION
        for p in decision.accepted:
            for e in p.effects:
                relief[e.pool] = relief.get(e.pool, 0.0) + e.beds

        def state(snap):
            rows = {}
            for unit in BED_UNITS:
                pool = snap.pools[f"{unit}:beds"]
                peak = f.peak(f"{unit}:beds:demand", "upper")
                short = None if peak is None else max(0, math.ceil(peak - 1e-9) - pool.total)
                assumed = relief.get(pool.key, 0.0)
                rows[unit] = {"beds": pool.total, "occupied_now": pool.committed, "peak_demand_beds": None if peak is None else round(peak, 1),
                              "peak_utilisation_pct": None if peak is None or not pool.total else round(100 * peak / pool.total, 1),
                              # confirmed: counts only beds that really move; never reduced by assumed relief
                              "shortfall_beds": short,
                              "assumed_relief_beds": assumed or None,
                              "shortfall_if_assumed_beds": None if short is None or not assumed else max(0, math.ceil(short - assumed - 1e-9))}
            return rows

        rates = {r["cost_category"]: float(r["rate_egp"]) for r in self.twin.t["cost_rates"]}
        day_rate = {"ICU": rates.get("ICU_BED_DAY"), "WARD": rates.get("BED_DAY")}
        b, a = state(planning.twin), state(after)
        moved = {u: a[u]["beds"] - b[u]["beds"] for u in BED_UNITS}
        cost = None
        if all(day_rate.get(u) is not None for u in ("ICU", "WARD")):
            cost = round(sum(moved[u] * day_rate[u] for u in ("ICU", "WARD")), 0)
        # Only OR moves represent postponed procedures; clinic appointment moves
        # do not imply ICU bed relief or a postponed surgery.
        rescheduled = [x for p in decision.accepted for x in p.actions
                       if hasattr(x, "booking_id") and x.from_slot.domain == "OR"]
        view = decision.to_dict()
        texts = decision_texts(decision, lang)
        view = overlay(view, texts, lang)
        for proposal in view["accepted"]:
            if proposal.get("id") in unrelated_proposal_ids:
                proposal["scenario_relevance"] = "not related to this scenario"
        n_post, total_relief = len(rescheduled), round(sum(relief.values()), 2)
        unavailable = [
            {"metric_key": "waiting", "metric": Msg("sim.m_wait").render(lang), "reason": Msg("sim.na_wait").render(lang)},
            {"metric_key": "revenue", "metric": Msg("sim.m_revenue").render(lang), "reason": Msg("sim.na_revenue").render(lang)},
            {"metric_key": "overtime", "metric": Msg("sim.m_overtime").render(lang), "reason": Msg("sim.na_overtime").render(lang)}]
        if n_post:
            unavailable.insert(0, {"metric_key": "effect", "metric": Msg("sim.m_relief").render(lang),
                                   "reason": Msg("sim.na_relief", n=n_post, relief=total_relief).render(lang)})
        db_path = getattr(self.twin.t, "path", None)
        if db_path is not None:
            # Historical results_json can contain prior pack references. Returning those whole
            # results here made each new simulation recursively duplicate the entire history.
            with closing(sql_connect(db_path)) as conn:
                pack_reference = [{"id": row[0], "name": row[1], "scenario_type": row[2], "status": row[3]}
                                  for row in conn.execute("SELECT simulation_id,scenario_name,scenario_type,status FROM simulation_runs ORDER BY created_at DESC, simulation_id DESC LIMIT 20")]
        else:
            pack_reference = [{"id": r["simulation_id"], "name": r["scenario_name"],
                               "scenario_type": r.get("scenario_type"), "status": r.get("status")}
                              for r in self.twin.t["simulation_runs"]]
        result = {
            "as_of": as_of.isoformat(), "scenario": to_jsonable(scenario), "before": b, "after": a, "bed_change": moved,
            "capacity_cost_change_egp_per_day": cost,
            "cost_note": Msg("sim.cost_note").render(lang),
            # What the cost figure is made of, so it can be checked: moved beds x daily rate. Not a simulation.
            "cost_basis": {"kind": "rate_arithmetic", "simulated": False, "daily_rates_egp": {u: day_rate[u] for u in ("ICU", "WARD")},
                           "beds_moved": {u: moved[u] for u in ("ICU", "WARD")}, "excludes": ["postponed procedures", "staffing cost"]},
            "rescheduled_bookings": n_post,
            "assumed_relief_beds": relief or None,
            "impact_basis": {"capacity_changes": "computed", "postponements": "assumed" if n_post else None},
            "unavailable": unavailable,
            "pack_reference": pack_reference,
            "decision": {"accepted": view["accepted"], "rejected": view["rejected"], "card": view["card"], "reports": view["reports"]}}
        result.update(sandbox_rev=revision, policy_fp=fingerprint)
        result["scenario_relevant_actions"] = scenario_actions
        # The orchestrator records clinic moves before filtering them out of arbitration.
        # Show these only as unrelated suggestions; they never enter this decision.
        result["not_related_actions"] = [{**item, "label_code": "not_related_action",
                                           "reason_code": "clinic_move_unrelated", "reason_params": {}}
                                          for item in orchestrator.unrelated_suggestions]
        result["core"] = self._decision_core(as_of, scenario, inputs, moved, decision)
        residual_total = sum(int((row or {}).get("residual_shortfall_beds", 0) or 0)
                             for row in result["core"].get("bed_demand", {}).values())
        result["status"] = ("PENDING" if has_sandbox_effect(decision.accepted) else
                            "ESCALATE" if residual_total > 0 else "NO_ACTION")
        review = result["core"].get("transfer_review")
        if review:
            result["transfer_assessment"] = self.transfer_assessment(review, "PREVIEW")
        result["decision"].update(status=result["status"], scenario_core=result["core"])
        if persist:
            self._persist_simulation(scenario, result, as_of)
        return result

    @staticmethod
    def transfer_assessment(review, status):
        selected = review.get("selected_beds", review.get("review_quantity"))
        recommended = review.get("recommended_beds")
        return {"stage":status, "feasible_beds":[o["beds"] for o in review["options"]],
                "agent_recommended_beds":recommended, "candidate_beds":selected,
                "override_required":bool(selected and selected != recommended)}

    def _decision_core(self, as_of, scenario, inputs, moved, decision):
        core = self._scenario_core(as_of, scenario, inputs.twin, moved)
        core["wait_metrics"] = {
            "doctor_wait_history": {"source":"daily_metrics.avg_wait_minutes (historical ER series)", "unit":"minutes", "kind":"historical"},
            "bed_access_wait": {"source":"paired ER/WARD flow replay", "unit":"minutes", "kind":"exploratory"},
            "doctor_wait_intervention_effect": {"kind":"unavailable","unit":"minutes"}}
        core["transfer_review"] = decision.card.transfer_review
        core["er_flow"] = self._flow_result(inputs, scenario, decision)
        for prop in decision.accepted:
            for reason in prop.rationale:
                if getattr(reason,"code",None) in ("reb.nurse_cap","reb.nurse_and_donor"):
                    row = core.get("bed_demand",{}).get(reason.params["unit"])
                    if row is not None:
                        row["transfer_limit"] = {lang:reason.render(lang) for lang in ("ar","en")}
        row = core.get("bed_demand",{}).get(scenario.unit,{})
        if row.get("shortfall") and not row.get("verified_action_beds"):
            for rejected in decision.rejected:
                if any(isinstance(a,PoolAdjustment) and a.pool == f"{scenario.unit}:beds" and a.delta > 0
                       for a in rejected.proposal.actions) and rejected.reasons:
                    row["transfer_limit"] = {lang:render(rejected.reasons[0],lang) for lang in ("ar","en")}
                    break
        return core

    def _flow_result(self, inputs, scenario, decision):
        if decision.joint_impact and decision.joint_impact.flow:
            return decision.joint_impact.flow
        # Standalone ER volume stress, at the same installed capacity in both arms.
        if scenario.unit != "ER" or scenario.demand_multiplier == 1 or scenario.interventions:
            return None
        cap = inputs.twin.pools["ER:beds"].total
        validation = self.flow.validation(inputs.twin.as_of.date())
        if len(validation) != 3:
            return None
        metrics = self.flow.compare(inputs.twin.as_of, scenario.horizon, scenario.demand_multiplier,
                                    scenario.seed, cap, cap, initial_multiplier=1.)
        if metrics:
            from hospital_agents.bed_flow import REPLICATES
            return {"unit":"ER", "scope":"demand_stress", "days":scenario.horizon,
                    "replicates":REPLICATES,"metrics":metrics,"holdouts":validation}
        return None

    def _planning_inputs(self, inputs, scenario):
        if not scenario.interventions or scenario.unit == "CLINIC":
            return inputs
        state = self._scenario_state(inputs.twin.as_of, scenario, inputs.twin)
        return replace(inputs, twin=state[0])

    def _scenario_state(self, as_of, scenario, initial_snapshot):
        snap = replace(initial_snapshot, pools=dict(initial_snapshot.pools), slots=tuple(initial_snapshot.slots),
                       bookings=tuple(initial_snapshot.bookings))
        notes, rejected, accepted_moves = [], [], []
        multipliers = {u: (scenario.demand_multiplier if u == scenario.unit else 1.0)
                       for u in BED_UNITS}
        arrivals_multiplier = 1.0
        staff_delta = {}
        assumed_bed_additions = {u: 0 for u in BED_UNITS}
        # Keep modifications local to this immutable snapshot.
        pools = dict(snap.pools)
        slots = list(snap.slots)
        for item in scenario.interventions:
            kind = item["type"]
            if kind == "demand_change":
                multipliers[item["unit"]] *= float(item["x"])
            elif kind == "er_arrivals_surge":
                arrivals_multiplier *= float(item["x"])
            elif kind == "staff_change":
                key = f'{item["unit"]}:{"nurses" if item["role"] == "NURSE" else "doctors"}'
                pool = pools.get(key)
                if pool is None:
                    rejected.append({"intervention": item, "reason_code": "staff_pool_unavailable", "reason_params": {"pool": key}})
                    continue
                before = pool.total
                delta = item.get("delta")
                if delta is None:
                    delta = -math.floor(before * float(item["absent_pct"]) / 100)
                if before + delta < 0:
                    rejected.append({"intervention": item, "reason_code": "staff_reduction_exceeds_rostered", "reason_params": {"pool": key, "available": before}})
                    continue
                if item["role"] == "NURSE" and delta:
                    proposal = Proposal(f"staff-{len(rejected)}", "scenario", "Nurse coverage change",
                                        (PoolAdjustment(key, int(delta)),), ())
                    policies = asyncio.run(self.retriever().values([item["unit"]], as_of))
                    gate = Arbitrator(Settings()).resolve(replace(snap, pools=pools, slots=tuple(slots)), policies, (proposal,))
                    if gate.rejected:
                        rejected.append({"intervention": item, "reason_code": "safety_constraint_rejected", "reason_params": {}})
                        continue
                pools[key] = replace(pool, total=before + delta)
                staff_delta[key] = staff_delta.get(key, 0) + delta
            elif kind == "bed_change":
                key, delta = f'{item["unit"]}:beds', int(item["delta"])
                pool = pools.get(key)
                if pool is None or pool.total + delta < pool.committed:
                    rejected.append({"intervention": item, "reason_code": "bed_change_below_occupied", "reason_params": {}})
                elif delta > 0:
                    assumed_bed_additions[item["unit"]] += delta
                    notes.append({"intervention": item, "status": "assumed", "warning_code": "bed_change_unverified", "warning_params": {}})
                else:
                    pools[key] = replace(pool, total=pool.total + delta)
            elif kind == "or_closed":
                dates, room = set(item["dates"]), item.get("or_id")
                closed = {s.key for s in slots if s.key.domain == "OR" and s.key.start.date().isoformat() in dates
                          and (room is None or s.key.resource_id == room)}
                slots = [s for s in slots if s.key not in closed]
                notes.append({"intervention": item, "status": "assumed", "warning_code": "or_closure_summary",
                              "warning_params": {"slots": len(closed),
                                                 "bookings": sum(b.slot in closed for b in snap.bookings)}})
            elif kind == "reschedule_surgery":
                bid, target = item["booking_id"], item["target"]
                booking = snap.booking(bid)
                target_key = SlotKey("OR", target["resource_id"], datetime.fromisoformat(target["start"]))
                if booking is None:
                    rejected.append({"intervention": item, "reason_code": "booking_unknown_at_as_of", "reason_params": {}})
                    continue
                proposal = Proposal(f"scenario-{len(accepted_moves)}", "scenario", "Requested surgery move",
                                    (Reschedule(bid, booking.slot, target_key),), ())
                test_snapshot = replace(snap, pools=pools, slots=tuple(slots))
                resolution = Arbitrator(Settings()).resolve(test_snapshot, PolicyBundle(), (proposal,))
                if resolution.rejected:
                    rejected.append({"intervention": item, "reason_code": "safety_constraint_rejected", "reason_params": {}})
                else:
                    accepted_moves.append((proposal, item))
                    # Subsequent proposals see this booking and occupancy change.
                    snap = apply_actions(test_snapshot, proposal.actions)
                    slots = list(snap.slots)
        snap = replace(snap, pools=pools, slots=tuple(slots))
        return snap, notes, rejected, accepted_moves, multipliers, arrivals_multiplier, staff_delta, assumed_bed_additions

    def _scenario_core(self, as_of, scenario, initial_snapshot, verified_capacity_changes=None):
        """Deterministic, isolated scenario arithmetic. Unvalidated baselines stay labeled as assumptions."""
        from hospital_agents.forecasting import _targets, _weekday_mean

        if scenario.unit == "CLINIC":
            return {"scope": "clinic_scheduling", "bed_demand": {}, "before_after_delta": {},
                    "doctor_demand": {}, "resource_demand": {}, "notes": [], "rejected": [],
                    "reschedules_accepted": [], "wait_revenue_overtime": {}}
        verified_capacity_changes = verified_capacity_changes or {}
        targets = _targets(self.twin)
        def weekday_values(key):
            values = targets.get(key, {}).get("values", {})
            history = sorted((day, value) for day, value in values.items() if day < as_of.date())
            return [_weekday_mean(history, as_of.date() + timedelta(days=offset))
                    for offset in range(1, scenario.horizon + 1)]
        (snap, notes, rejected, accepted_moves, multipliers, arrivals_multiplier,
         staff_delta, assumed_bed_additions) = self._scenario_state(as_of, scenario, initial_snapshot)
        assumption = "assumption: unvalidated baseline forecast"
        forecast = self.twin.forecast(as_of, scenario)
        required_beds = {}
        demand = {}
        for unit in BED_UNITS:
            points = [value for value in weekday_values(f"{unit}:occupancy") if value is not None]
            pool = snap.pools.get(f"{unit}:beds")
            if not points or pool is None:
                demand[unit] = {"status": "abstain", "reason_code": "no_weekday_mean_baseline", "reason_params": {}}
                continue
            scale = self.twin.beds_total.get(unit, 0) * multipliers[unit]
            peak = max(float(value) * scale for value in points)
            selected = forecast.peak(f"{unit}:beds:demand", "upper")
            if selected is not None:
                peak = selected
            required_beds[unit] = math.ceil(peak - 1e-9)
            shortfall = max(0, required_beds[unit] - pool.total)
            row = {"status": "assumption", "label": assumption, "baseline": round(peak / multipliers[unit], 2),
                   "demand": round(peak, 2), "beds": pool.total, "shortfall": shortfall,
                   "delta_shortfall": None}
            row["model"] = forecast.model_version if selected is not None else "weekday_mean_assumption"
            row["occupied_now"] = pool.committed
            if selected is not None:
                row["label"] = "selected rolling-origin forecast"
            demand[unit] = row
        for unit in BED_UNITS:
            row = demand.get(unit)
            nurse = [value for value in weekday_values(f"{unit}:nurses") if value is not None]
            if row and row.get("status") == "assumption" and nurse:
                required = max(float(value) for value in nurse)
                current = snap.pools.get(f"{unit}:nurses")
                row["nurse_demand"] = {"status": "assumption", "label": assumption, "required": round(required, 2),
                                       "available": current.total if current else None,
                                       "shortfall": max(0, math.ceil(required - 1e-9) - current.total) if current else None}
            if row and row.get("status") == "assumption":
                row["delta_shortfall"] = row["shortfall"] - max(0, math.ceil(row["baseline"] - 1e-9) - initial_snapshot.pools[f"{unit}:beds"].total)
                donor_headroom = 0
                for donor in BED_UNITS:
                    if donor == unit or demand.get(donor, {}).get("status") != "assumption":
                        continue
                    donor_pool = snap.pools.get(f"{donor}:beds")
                    if donor_pool and demand[donor]["model"] == forecast.model_version:
                        donor_headroom += max(0, donor_pool.total - max(required_beds[donor], donor_pool.committed))
                row["donor_headroom_beds"] = donor_headroom
                row["why_nothing_moved"] = ({"code": "no_shortfall_under_assumption", "params": {}} if not row["shortfall"] else
                                             {"code": "no_verified_capacity_action", "params": {}})
                row["what_would_help"] = ([{"code": "verify_transfer_policy", "params": {"beds": donor_headroom}}
                                            if row["shortfall"] and donor_headroom else
                                            {"code": "verify_staffed_bed_ceiling", "params": {}}
                                            if row["shortfall"] else {"code": "no_capacity_action_indicated", "params": {}}])
                verified = max(0, int(verified_capacity_changes.get(unit, 0)))
                row["verified_action_beds"] = verified
                row["capacity_after"] = row["beds"] + verified_capacity_changes.get(unit, 0)
                residual = max(0, required_beds[unit] - row["capacity_after"])
                if verified_capacity_changes.get(unit):
                    row["why_nothing_moved"] = None
                    row["what_would_help"] = []
                elif row["shortfall"]:
                    if row["model"] == "weekday_mean_assumption":
                        row["transfer_limit"] = {
                            "en": "The shortage uses a weekday average. No validated demand forecast is available for a transfer.",
                            "ar": "العجز تقديري مبني على متوسط يوم الأسبوع. لا يتوفر توقع طلب متحقق منه لإجراء نقل."}
                    elif unit == "ER":
                        er = snap.pools["ER:beds"]
                        if er.hard_max is None or er.total >= er.hard_max:
                            row["transfer_limit"] = {
                                "en": "No verified capacity for ER expansion. The ER agent cannot take inpatient beds.",
                                "ar": "لا توجد سعة توسّع مؤكدة للطوارئ. وكيل الطوارئ لا يسحب أسرّة من أقسام الإقامة."}
                    elif not donor_headroom:
                        row["transfer_limit"] = {
                            "en": "No verified donor surplus remains after accounting for occupied beds and peak forecast demand.",
                            "ar": "لا يوجد فائض مؤكّد للنقل من الأقسام الأخرى بعد احتساب الأسرّة المشغولة وذروة الطلب المتوقع."}
                row["residual_shortfall_beds"] = residual
                row["residual_message"] = ({"code": "unresolved_shortfall", "params": {"beds": residual}}
                                           if residual else None)
                added = assumed_bed_additions[unit]
                if added:
                    staffed_total = row["beds"] + added
                    template_ratio = {"ICU": 2, "WARD": 3}.get(unit)
                    nurses = snap.pools.get(f"{unit}:nurses")
                    row["bed_addition_assumption"] = {
                        "status": "assumption", "label": "if added beds were staffed and equipped",
                        "added_beds": added,
                        "shortfall": max(0, math.ceil(row["demand"] - 1e-9) - staffed_total),
                        "nurses_needed": math.ceil(staffed_total / template_ratio) if template_ratio else None,
                        "nurses_on_shift": nurses.total if nurses else None,
                        "observed_patients_per_nurse": round(initial_snapshot.pools[f"{unit}:beds"].committed / initial_snapshot.pools[f"{unit}:nurses"].total, 1) if initial_snapshot.pools[f"{unit}:nurses"].total else None,
                        "hypothetical_beds_per_nurse": round(staffed_total / nurses.total, 1) if nurses and nurses.total else None,
                        "template_ratio": template_ratio,
                        "template_approved": False,
                    }
        arrivals = [value for value in weekday_values("er_arrivals") if value is not None]
        doctor_demand = {u: {"status": "abstain", "reason_code": "no_doctor_demand_baseline", "reason_params": {}} for u in BED_UNITS}
        resources = {u: {"status": "abstain", "reason_code": "no_resource_demand_baseline", "reason_params": {}} for u in BED_UNITS}
        return {"before_after_delta": {u: {"label": demand[u].get("label"),
                                                  "baseline_shortfall": (max(0, math.ceil(demand[u]["baseline"] - 1e-9) - initial_snapshot.pools[f"{u}:beds"].total) if demand[u].get("status") == "assumption" else None),
                                                  "scenario_shortfall": demand[u].get("shortfall"), "delta": demand[u].get("delta_shortfall")}
                                         for u in BED_UNITS},
                "bed_demand": demand, "staff_delta": staff_delta,
                "er_arrivals": {"status": "assumption", "label": assumption, "baseline_mean": round(sum(arrivals) / len(arrivals), 2) if arrivals else None,
                                "scenario_mean": round(sum(arrivals) / len(arrivals) * arrivals_multiplier, 2) if arrivals else None,
                                "bed_impact": {"status": "unavailable", "reason_code": "er_bed_relation_not_calibrated", "reason_params": {}}},
                "doctor_demand": doctor_demand, "resource_demand": resources,
                "reschedules_accepted": [x[1] for x in accepted_moves], "rejected": rejected, "notes": notes,
                "wait_revenue_overtime": {k: {"status": "unavailable", "reason_code": "no_calibrated_simulation_inputs", "reason_params": {}} for k in ("wait", "revenue", "overtime")},
                "seed": scenario.seed}

    def _persist_simulation(self, scenario, result, as_of):
        db_path = getattr(self.twin.t, "path", None)
        if db_path is None:
            return
        sid, now = str(uuid.uuid4()), datetime.now(timezone.utc).isoformat()
        params = to_jsonable(scenario)
        params["as_of"] = as_of.isoformat()
        result["simulation_id"] = sid
        with closing(sql_connect(db_path)) as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("INSERT INTO simulation_runs (simulation_id,created_at,scenario_name,scenario_type,baseline_or_scenario,random_seed,start_time,end_time,status,parameters_json,results_json,notes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                         (sid, now, "what-if", "deterministic", "scenario", scenario.seed, as_of.isoformat(), as_of.isoformat(), "completed", json.dumps(params), json.dumps(result), "replayable scenario contract"))
            conn.execute("INSERT INTO hdt_disposable VALUES (?)", (sid,))
            expired = conn.execute("""SELECT r.simulation_id FROM simulation_runs r JOIN hdt_disposable d USING(simulation_id)
                                     WHERE NOT EXISTS (SELECT 1 FROM decisions WHERE decisions.simulation_id=r.simulation_id)
                                     ORDER BY r.created_at DESC,r.simulation_id DESC LIMIT -1 OFFSET 100""").fetchall()
            for table in ("simulation_events", "hdt_disposable", "simulation_runs"):
                conn.executemany(f"DELETE FROM {table} WHERE simulation_id=?", expired)
            for i, (kind, details) in enumerate((("scenario", params), ("result", result.get("core", {})))):
                conn.execute("INSERT INTO simulation_events (simulation_event_id,simulation_id,event_time,entity_type,entity_id,event_type,details_json) VALUES (?,?,?,?,?,?,?)",
                             (f"{sid}-{i}", sid, now, "scenario", sid, kind, json.dumps(details)))
            conn.commit()

    def replay_simulation(self, simulation_id: str) -> dict:
        db_path = getattr(self.twin.t, "path", None)
        if db_path is None:
            raise ApiError(HTTPStatus.NOT_FOUND, "stored simulations are unavailable for CSV fallback data")
        with closing(sql_connect(db_path)) as conn:
            row = conn.execute("SELECT parameters_json FROM simulation_runs WHERE simulation_id=?", (simulation_id,)).fetchone()
        if row is None:
            raise ApiError(HTTPStatus.NOT_FOUND, "unknown simulation")
        params = json.loads(row[0])
        return self.simulate(params)

    def save_scenario_draft(self, body: dict, principal: Principal | None = None) -> dict:
        actor = self._need(principal, "preview")
        as_of = self.parse_as_of(body.get("as_of"))
        scenario = self.parse_scenario(body)
        scenario = replace(scenario, as_of=as_of.isoformat(), created_by=actor.username)
        draft_id = str(uuid.uuid4())
        draft = {"id": draft_id, "status": "DRAFT", "created_at": datetime.now(timezone.utc).isoformat(),
                 "created_by": actor.username, "scenario": to_jsonable(scenario)}
        with self.lock:
            self.scenario_drafts[draft_id] = draft
            if self.remote:
                self.remote.db.save_document("drafts",self.scenario_drafts)
            else:
                atomic_write(self.drafts_path, json.dumps(self.scenario_drafts, ensure_ascii=False, indent=2), private=True)
        self.log(actor.username, "scenario.draft_saved", scenario_id=draft_id, seed=scenario.seed)
        return draft

    def list_scenario_drafts(self, principal: Principal | None = None) -> list[dict]:
        actor = self._need(principal, "preview")
        rows = self.scenario_drafts.values()
        if actor.role != "operations_manager":
            rows = (r for r in rows if r["created_by"] == actor.username)
        return sorted(rows, key=lambda r: r["created_at"], reverse=True)

    # ───────────── decisions ─────────────
    def run(self, body: dict, principal: Principal | None = None) -> dict:
        """Run the agents and store the result as a PENDING decision."""
        as_of, scenario = self.parse_as_of(body.get("as_of")), self.parse_scenario(body)
        actor = f"{principal.username} ({principal.label})" if principal else "system"
        with self.lock:
            fp, rev, seq = self.policy_fingerprint(), self.store.revision, self.store.next_seq()
            if body.get("sandbox_rev", rev) != rev or body.get("policy_fp", fp) != fp:
                raise ApiError(HTTPStatus.CONFLICT, "Policy or Sandbox changed. Run preview again.")
            if body.get("simulation_id"):
                with closing(sql_connect(self.twin.t.path)) as db:
                    db.execute("BEGIN IMMEDIATE")
                    hit = db.execute("SELECT results_json FROM simulation_runs WHERE simulation_id=?", (body["simulation_id"],)).fetchone()
                    preview = json.loads(hit[0]) if hit else {}
                    params = preview.get("scenario",{})
                    fields = ("unit","demand_multiplier","horizon","seed","interventions")
                    requested = to_jsonable(scenario)
                    if (preview.get("as_of") != as_of.isoformat() or preview.get("sandbox_rev") != rev or preview.get("policy_fp") != fp
                            or any(params.get(k) != requested[k] for k in fields)):
                        raise ApiError(HTTPStatus.CONFLICT,"Scenario inputs or state changed. Run preview again.")
                    db.execute("DELETE FROM hdt_disposable WHERE simulation_id=?", (body["simulation_id"],))
                    db.commit()
            context = f"{scenario.unit}x{scenario.demand_multiplier:g}|policy:{fp[:12]}|run:{seq}"
            inputs = self._inputs(as_of, scenario)
            orchestrator = self._orchestrator(body.get("language", "ar"), self.audit, use_llm=True, scenario=scenario)
            planning = self._planning_inputs(inputs, scenario)
            try:
                decision = asyncio.run(orchestrator.run(planning, context, selected_beds=body.get("selected_beds")))
            except ValueError as exc:
                raise ApiError(HTTPStatus.CONFLICT, str(exc)) from None
            view = decision.to_dict()
            language = body.get("language") if body.get("language") in ("ar", "en") else "ar"
            after = apply_actions(planning.twin, [a for p in decision.accepted for a in p.actions])
            verified_beds = {u: after.pools[f"{u}:beds"].total - planning.twin.pools[f"{u}:beds"].total for u in BED_UNITS}
            scenario_core = (None if scenario.unit == "CLINIC" else
                             self._decision_core(as_of, scenario, inputs, verified_beds, decision))
            key = (as_of.isoformat(), scenario.unit, scenario.demand_multiplier, rev, fp, scenario.horizon, scenario.seed, json.dumps(scenario.interventions,sort_keys=True), body.get("selected_beds"))
            for rec in self.store.records.values():       # an identical earlier pending run is replaced by this one
                if rec["status"] == "PENDING" and rec["key"] == list(key):
                    rec["status"] = "SUPERSEDED"
            # A residual assumption-based shortfall is an escalation, never a "no action required" outcome.
            reason = no_action_reason(decision)
            residual_total = sum(int((row or {}).get("residual_shortfall_beds", 0) or 0)
                                 for row in (scenario_core or {}).get("bed_demand", {}).values())
            status = ("PENDING" if reason is None else "ESCALATE" if residual_total > 0 else "NO_ACTION")
            now = datetime.now(timezone.utc).isoformat()
            for item, code_list in zip(view["rejected"], reason_codes(decision)):
                item["reason_codes"] = code_list
            for item, prop in zip(view["accepted"], decision.accepted):
                item["impact_basis"] = ("simulated" if prop.impact is not None else
                                        "assumed" if prop.effects else "none")
            view.update(status=status, as_of=as_of.isoformat(), scenario=to_jsonable(scenario), sandbox_rev=rev, policy_fp=fp,
                        seq=seq, key=list(key), created_by=actor, simulation_id=body.get("simulation_id"),
                        decided_by="system" if reason and status == "NO_ACTION" else None,
                        decided_at=now if reason and status == "NO_ACTION" else None,
                        note=render(reason, language) if reason and status == "NO_ACTION" else None,
                        escalation_note=None,
                        no_action_code=("manager_escalation" if status == "ESCALATE" else reason.code if reason else None), language=language,
                        scenario_core=scenario_core,
                        texts=decision_texts(decision, language))
            self.store.records[decision.id] = view
            self.store.save()
            self.log(actor, "decision.created" if not reason else "decision.created_escalation" if status == "ESCALATE" else "decision.created_no_action", decision=decision.id, scenario=scenario,
                     accepted=len(view["accepted"]), status=status)
            response = self.view(decision.id, language)
            # Ephemeral UI-only suggestions: never stored in the decision, card, reports, or sandbox.
            response["unrelated_suggestions"] = orchestrator.unrelated_suggestions
            return response

    def _record(self, decision_id: str) -> dict:
        rec = self.store.records.get(decision_id)
        if rec is None:
            raise ApiError(HTTPStatus.NOT_FOUND, "unknown decision")
        return rec

    def _stale_reason(self, rec: dict, lang: str = "en") -> str | None:
        if rec["status"] != "PENDING":
            return None
        if rec["sandbox_rev"] != self.store.revision:
            return Msg("stale.sandbox").render(lang)
        if rec["policy_fp"] != self.policy_fingerprint():
            return Msg("stale.policy").render(lang)
        return None

    def view(self, decision_id: str, lang: str | None = None) -> dict:
        """The stored decision with its text in `lang` (default: the language it was created in)."""
        rec = self._record(decision_id)
        lang = lang if lang in ("ar", "en") else rec.get("language", "en")
        reason = self._stale_reason(rec, lang)
        texts = rec.get("texts") or {}
        out = overlay({k: v for k, v in rec.items() if k != "texts"}, texts, lang) if texts \
            else {k: v for k, v in rec.items() if k != "texts"}
        if rec.get("status") == "ESCALATE":
            residual = sum(int((row or {}).get("residual_shortfall_beds", 0) or 0)
                           for row in (rec.get("scenario_core", {}).get("bed_demand", {}) or {}).values())
            message = Msg("decision.escalation", beds=residual).render(lang)
            out["no_action_reason"] = message
            out["note"] = message
            out["no_action_code"] = "manager_escalation"
        review = (out.get("scenario_core") or {}).get("transfer_review")
        if review:
            out["card"] = {**out["card"], "waiting_minutes_saved": None}
            out["transfer_assessment"] = self.transfer_assessment(review, rec["status"])
        return {**out, "stale": reason is not None, "stale_reason": reason}

    def decisions(self, lang: str | None = None) -> list[dict]:
        out = []
        for rec in sorted(self.store.records.values(), key=lambda r: -r["seq"]):
            lg = lang if lang in ("ar", "en") else rec.get("language", "en")
            reason = self._stale_reason(rec, lg)
            texts = (rec.get("texts") or {}).get(lg) or {}
            out.append({"id": rec["id"], "status": rec["status"], "stale": reason is not None, "stale_reason": reason,
                        "created_at": rec["created_at"], "created_by": rec["created_by"], "decided_by": rec["decided_by"],
                        "approved_by": rec.get("approved_by") or (rec["decided_by"] if rec["status"] == "APPLIED"
                            else (rec.get("override_acknowledgment") or {}).get("actor")),
                        "decided_at": rec["decided_at"], "note": rec["note"], "as_of": rec["as_of"], "scenario": rec["scenario"],
                        "accepted": len(rec["accepted"]), "rejected": len(rec["rejected"]),
                        "no_action_code": rec.get("no_action_code"), "unmet": dict(rec["card"].get("unmet") or {}),
                        "scenario_core": rec.get("scenario_core"), "escalation_note": rec.get("escalation_note"),
                        "bottleneck": rec["card"]["critical_bottleneck"], "summary": texts.get("summary") or rec["explanation"]["text"]})
        return out

    def _gate_refusal(self, rec: dict) -> str | None:
        """Recheck a persisted decision against current data and sourced policies before apply.

        A decision created by an older backend, or loaded from runtime, must not bypass
        hard constraints simply because its actions were once labelled 'accepted'.
        Never silently reinterpret invalid stored actions as safe.
        """
        try:
            scenario_unit = rec.get("scenario", {}).get("unit")
            if scenario_unit in BED_UNITS and any(
                    isinstance(action_from_dict(action), Reschedule) and
                    action_from_dict(action).from_slot.domain == "CLINIC"
                    for item in rec.get("accepted", []) for action in item.get("actions", [])):
                return "contains clinic appointment moves unrelated to the bed-demand scenario"
            as_of = self.parse_as_of(rec["as_of"])
            scenario = self.parse_scenario(rec["scenario"])
            inputs = self._inputs(as_of, scenario)
            snapshot = inputs.twin
            proposals = tuple(Proposal(
                str(item["id"]), str(item["agent"]), str(item.get("title", "")),
                tuple(action_from_dict(a) for a in item["actions"]),
                tuple(item.get("rationale", ()))
            ) for item in rec["accepted"])
            if not proposals or not any(isinstance(a, (PoolAdjustment, Reschedule))
                                        for p in proposals for a in p.actions):
                return "no actionable proposals"
            units = sorted({p.unit for p in snapshot.pools.values()})
            policies = asyncio.run(self.retriever().values(units, as_of))
            snapshots = [snapshot]
            if scenario.interventions:
                snapshots.append(self._planning_inputs(inputs, scenario).twin)
            for candidate in snapshots:
                resolution = Arbitrator(Settings()).resolve(candidate, policies, proposals)
                if len(resolution.accepted) != len(proposals):
                    return "; ".join(str(reason) for r in resolution.rejected for reason in r.reasons) or "hard constraints failed"
            return None
        except Exception:
            # Fail closed. Never reveal parser or validation internals from a stored record.
            return "decision cannot be verified against current data and policies"

    def _decide(self, decision_id: str, principal, kind: str, note: str = "", acknowledgment=None) -> dict:
        actor = self._need(principal, "decide")
        with self.lock:
            rec = self._record(decision_id)
            if rec["status"] == "ESCALATE":
                raise ApiError(HTTPStatus.CONFLICT, "ESCALATE has no verified action to approve or apply; acknowledge or escalate it instead")
            if rec["status"] == "NO_ACTION":
                raise ApiError(HTTPStatus.CONFLICT, "nothing to apply: this decision has no action and was closed automatically (NO_ACTION)")
            if rec["status"] != "PENDING":
                raise ApiError(HTTPStatus.CONFLICT, f"decision is already {rec['status']}")
            if kind == "approve":
                if (reason := self._stale_reason(rec)):
                    raise ApiError(HTTPStatus.CONFLICT, f"stale: {reason}; run the agents again")
                if (refusal := self._gate_refusal(rec)):
                    raise ApiError(HTTPStatus.CONFLICT, f"safety gate refused approval: {refusal}")
                actions = [a for p in rec["accepted"] for a in map(action_from_dict, p["actions"])]
                if not any(isinstance(a, (PoolAdjustment, Reschedule)) for a in actions):
                    raise ApiError(HTTPStatus.CONFLICT, "nothing to apply: this decision has no accepted action that changes the sandbox. Reject it to close it")
                review = (rec.get("scenario_core") or {}).get("transfer_review")
                transfer = any(isinstance(a, PoolAdjustment) and a.pool.endswith(":beds") and a.delta < 0 for a in actions)
                if transfer and not review:
                    raise ApiError(HTTPStatus.CONFLICT, "This transfer predates the risk review. Run preview again.")
                quantity = review.get("selected_beds", review.get("review_quantity")) if review else None
                if transfer and quantity is None:
                    raise ApiError(HTTPStatus.CONFLICT, "Recreate this decision to review its exact transfer quantity.")
                if transfer and (review["recommended_beds"] is None or quantity != review["recommended_beds"]):
                    if not isinstance(acknowledgment, dict) or acknowledgment.get("acknowledged") is not True or acknowledgment.get("decision_id") != decision_id or acknowledgment.get("beds") != quantity or type(acknowledgment.get("beds")) is not int:
                        raise ApiError(HTTPStatus.CONFLICT, "Acknowledge the risk of the selected transfer before applying it in Sandbox.")
                    rec["override_acknowledgment"] = {"actor":actor.username, "decision_id":decision_id,
                        "beds":quantity, "actions":to_jsonable(actions), "risk":review["summary"],
                        "option":next((o for o in review["options"] if o["beds"] == quantity),None),
                        "at":datetime.now(timezone.utc).isoformat()}
                self.applied.append((decision_id, actions))
                self.store.bump()
                rec["status"] = "APPLIED"
                rec["approved_by"] = f"{actor.username} ({actor.label})"
            else:
                rec["status"] = "REJECTED"
            rec.update(decided_by=f"{actor.username} ({actor.label})", decided_at=datetime.now(timezone.utc).isoformat(), note=note[:300] or None)
            self.store.save()
            self.log(actor.username, "decision.approved_and_applied_in_sandbox" if kind == "approve" else "decision.rejected",
                     decision=decision_id, role=actor.role, note=note[:300], acknowledgment=rec.get("override_acknowledgment"))
            return self.view(decision_id)

    def approve(self, decision_id: str, body: dict, principal: Principal | None = None) -> dict:
        return self._decide(decision_id, principal, "approve", str(body.get("note", "")), body.get("override_acknowledgment"))

    def reject(self, decision_id: str, body: dict, principal: Principal | None = None) -> dict:
        return self._decide(decision_id, principal, "reject", str(body.get("reason", "")))

    def acknowledge_escalation(self, decision_id: str, body: dict, principal: Principal | None = None) -> dict:
        actor = self._need(principal, "decide")
        note = str(body.get("note", "")).strip()[:300]
        if not note:
            raise ApiError(HTTPStatus.BAD_REQUEST, "an acknowledge/escalate note is required")
        with self.lock:
            rec = self._record(decision_id)
            if rec["status"] != "ESCALATE":
                raise ApiError(HTTPStatus.CONFLICT, "only ESCALATE decisions can be acknowledged")
            rec.update(escalation_note=note, escalation_acknowledged_by=f"{actor.username} ({actor.label})",
                       escalation_acknowledged_at=datetime.now(timezone.utc).isoformat())
            self.store.save()
            self.log(actor.username, "decision.escalation_acknowledged", decision=decision_id, role=actor.role, note=note)
            return self.view(decision_id)

    def rollback(self, body: dict, principal: Principal | None = None) -> dict:
        """Undo the most recently applied decision (last in, first out keeps the sandbox consistent)."""
        actor = self._need(principal, "decide")
        with self.lock:
            if not self.applied:
                raise ApiError(HTTPStatus.CONFLICT, "nothing to roll back")
            if body.get("decision_id") != self.applied[-1][0]:
                raise ApiError(HTTPStatus.CONFLICT, "That decision is no longer the latest applied decision")
            decision_id, actions = self.applied.pop()
            self.store.bump()
            rec = self.store.records.get(decision_id)
            if rec:
                rec.update(status="ROLLED_BACK", decided_by=f"{actor.username} ({actor.label})",
                           decided_at=datetime.now(timezone.utc).isoformat(), note=str(body.get("note", ""))[:300] or None)
            self.store.save()
            self.log(actor.username, "decision.rolled_back", decision=decision_id, role=actor.role, inverse=invert(actions))
            return self.view(decision_id) if rec else {"id": decision_id, "status": "ROLLED_BACK"}

    def sandbox(self) -> dict:
        with self.lock:
            return self._sandbox_state()

    def _sandbox_state(self) -> dict:
        capacities = dict(self.twin.beds_total)
        for _, actions in self.applied:
            for action in actions:
                if isinstance(action, PoolAdjustment) and action.pool.endswith(":beds"):
                    capacities[action.pool.split(":")[0]] += action.delta
        return {"capacities": capacities, "revision": self.store.revision, "applied": [
            {"decision_id": d, "actions": to_jsonable(a),
             "unit": self.store.records.get(d, {}).get("scenario", {}).get("unit"),
             "seed": self.store.records.get(d, {}).get("scenario", {}).get("seed"),
             "bed_demand": (self.store.records.get(d, {}).get("scenario_core") or {}).get("bed_demand", {}),
             "transfer_review": (self.store.records.get(d, {}).get("scenario_core") or {}).get("transfer_review"),
             "er_flow": (self.store.records.get(d, {}).get("scenario_core") or {}).get("er_flow")}
            for d, a in self.applied]}

    def audit_tail(self, n: int = 200) -> list:
        if self.remote:
            return self.audit.tail(n)
        f = self.runtime / "audit.jsonl"
        lines = f.read_text(encoding="utf-8").splitlines()[-n:] if f.exists() else []
        return [json.loads(l) for l in reversed(lines)]

    # ───────────── policies ─────────────
    # A structured nurse-ratio policy entered by an Operations Manager. It is stored as a policy file whose
    # source says so; it is NOT an approved hospital policy and the dashboard labels it accordingly.
    def policies(self) -> dict:
        r = FolderPolicyRetriever(self.policy_dir)
        rows = [{"unit": d.unit, "value": d.value, "source": d.source, "approved": d.approved,
                 "simulation_policy_status": ("draft" if not d.approved else "manager_approved_for_demo"
                                              if d.unit == "ER" else "entered_for_simulation")}
                for d in r.docs if d.key == "nurse.max_patients_per_nurse"]
        if not any(d.unit == "ER" and d.key == "nurse.max_patients_per_nurse" for d in r.docs):
            rows.append({"unit": "ER", "value": None, "source": "Unapproved template; requires a manager-entered value and approval", "approved": False})
        return {"nurse_ratio": rows, "fingerprint": self.policy_fingerprint()[:12]}

    def set_policy(self, body: dict, principal: Principal | None = None) -> dict:
        actor = self._need(principal, "policy")
        unit = body.get("unit")
        if unit not in BED_UNITS:
            raise ApiError(HTTPStatus.BAD_REQUEST, "unit must be ER, ICU or WARD")
        path = self.policy_dir / f"dashboard-nurse-ratio-{unit}.md"
        with self.lock:
            if body.get("approve") is True:
                if unit != "ER" or not path.exists():
                    raise ApiError(HTTPStatus.CONFLICT, "an ER nurse-ratio draft with a value is required before approval")
                from hospital_agents.policies import parse_policy
                current = parse_policy(path)
                if current.value is None:
                    raise ApiError(HTTPStatus.CONFLICT, "enter a positive ER nurse-ratio value before approval")
                stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
                path.write_text(
                    f"---\nid: dashboard-nurse-ratio-ER\nsource: Entered and approved in the dashboard by {actor.username} ({actor.label}) at {stamp}; not a hospital clinical policy\n"
                    f"key: nurse.max_patients_per_nurse\nunit: ER\nvalue: {current.value:g}\napproved: true\n---\n"
                    "Manager-entered ER operational constraint. Not a clinical standard.\n", encoding="utf-8")
                self.log(actor.username, "policy.approved", role=actor.role, unit=unit, value=current.value)
            elif body.get("value") in (None, ""):
                path.unlink(missing_ok=True)
                self.log(actor.username, "policy.removed", role=actor.role, unit=unit)
            else:
                try:
                    value = float(body["value"])
                except (TypeError, ValueError):
                    value = math.nan
                if not (math.isfinite(value) and value > 0):
                    raise ApiError(HTTPStatus.BAD_REQUEST, "value must be a positive number (max patients per nurse)")
                stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
                approved = unit != "ER"
                source = (f"Entered in the dashboard by {actor.username} ({actor.label}) at {stamp} - NOT an approved hospital policy"
                          if unit != "ER" else f"Unapproved ER draft entered by {actor.username} ({actor.label}) at {stamp}")
                path.write_text(
                    f"---\nid: dashboard-nurse-ratio-{unit}\n"
                    f"source: {source}\nkey: nurse.max_patients_per_nurse\nunit: {unit}\nvalue: {value:g}\napproved: {str(approved).lower()}\n---\n"
                    f"Maximum patients per nurse for {unit}, as entered by {actor.username}.\n", encoding="utf-8")
                self.log(actor.username, "policy.draft_saved" if unit == "ER" else "policy.set", role=actor.role, unit=unit, value=value)
        if self.remote:
            self.remote.db.save_document('policies',{p.name:p.read_text(encoding='utf8') for p in self.policy_dir.glob('*.md')})
        return self.policies()


