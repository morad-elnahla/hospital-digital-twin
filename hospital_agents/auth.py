"""Authentication and authorization.

The role is a property of an *account stored on the server*, never of the request. Passwords are
stored as salted PBKDF2-HMAC-SHA256 hashes; sessions are random bearer tokens held in memory
(a restart signs everyone out); repeated failures lock the account for a short time.

Roles, least to most privileged:
    viewer              read dashboards
    clinician           + preview scenarios and save drafts
    analyst             + run agents, previews, and scenarios
    operations_manager  + approve / reject / roll back decisions, change policies
"""
from __future__ import annotations
from hospital_agents.sql_backend import connect as sql_connect

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .store import atomic_write

ROLES = ("viewer", "clinician", "analyst", "operations_manager")
ROLE_LABELS = {"viewer": "Viewer", "clinician": "Clinician", "analyst": "Analyst", "operations_manager": "Operations Manager"}
PERMISSIONS = {
    "read": ROLES,
    "preview": ("clinician", "analyst", "operations_manager"),
    "run": ("analyst", "operations_manager"),
    "decide": ("operations_manager",),      # approve / reject / roll back
    "policy": ("operations_manager",),      # change structured policies
}
ITERATIONS = 200_000
SESSION_TTL_S = 8 * 3600
LOCK_AFTER, LOCK_FOR_S = 5, 60


class AuthError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status, self.message = status, message


@dataclass(frozen=True)
class Principal:
    username: str
    role: str

    @property
    def label(self) -> str:
        return ROLE_LABELS[self.role]

    def can(self, permission: str) -> bool:
        return self.role in PERMISSIONS[permission]


def _hash(password: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS).hex()


class Auth:
    def __init__(self, users_file: Path, clock=time.time, session_db: Path | None = None) -> None:
        self.file, self.clock = Path(users_file), clock
        self.session_db = Path(session_db) if session_db is not None else None
        self._session_lock = threading.Lock()
        self.sessions: dict[str, tuple[Principal, float]] = {}
        self.failures: dict[str, tuple[int, float]] = {}
        self.users: dict[str, dict] = json.loads(self.file.read_text()) if self.file.exists() else {}
        self.initial_credentials: dict[str, str] | None = None
        if self.session_db is not None:
            self.session_db.parent.mkdir(parents=True, exist_ok=True)
            with closing(sql_connect(self.session_db)) as db:
                db.execute("CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, username TEXT NOT NULL, expires_at REAL NOT NULL)")
                db.execute("CREATE INDEX IF NOT EXISTS sessions_expiry_idx ON sessions(expires_at)")
                db.commit()
        if self.file.exists() and self.users.get("manager", {}).get("role") != "operations_manager":
            raise ValueError("Invalid account store: restore the manager identity from backup")
        if not self.users:
            self.initial_credentials = self._bootstrap()

    # ── accounts ──
    def _save(self) -> None:
        atomic_write(self.file, json.dumps(self.users, indent=1), private=True)

    @staticmethod
    def _make_user(username: str, password: str, role: str) -> dict:
        if role not in ROLES:
            raise ValueError(f"role must be one of {ROLES}")
        if not username.strip() or len(password) < 8:
            raise ValueError("username is required and the password needs at least 8 characters")
        salt = secrets.token_bytes(16)
        return {"role": role, "salt": salt.hex(), "hash": _hash(password, salt)}

    def create_user(self, username: str, password: str, role: str) -> None:
        if role == "operations_manager" and username != "manager":
            raise ValueError("Only the manager identity may hold decision authority")
        self.users[username] = self._make_user(username, password, role)
        self._save()

    def rotate_manager(self, password):
        if self.users.get("manager", {}).get("role") != "operations_manager":
            raise ValueError("Missing existing manager")
        updated = self._make_user("manager", password, "operations_manager")
        with self._session_lock:
            if self.session_db:
                with closing(sql_connect(self.session_db)) as db:
                    db.execute("DELETE FROM sessions WHERE username='manager'")
                    db.commit()
            self.sessions = {k:v for k,v in self.sessions.items() if v[0].username != "manager"}
            self.users["manager"] = updated
            self._save()

    def _bootstrap(self) -> dict[str, str]:
        """Create the initial accounts together, or create none if configuration is invalid."""
        out, records = {}, {}
        for name, role in (("manager", "operations_manager"), ("analyst", "analyst"),
                           ("viewer", "viewer"), ("clinician", "clinician")):
            env_name = f"HDT_{name.upper()}_PASSWORD"
            password = os.environ.get(env_name)
            if not password:
                if name != "manager":
                    continue
                if os.environ.get("RENDER") or os.environ.get("HDT_HOST", "localhost") not in ("localhost","127.0.0.1","::1"):
                    raise ValueError("Set HDT_MANAGER_PASSWORD to provision the manager")
                password = secrets.token_urlsafe(24)
            try:
                records[name] = self._make_user(name, password, role)
            except ValueError as exc:
                raise ValueError(
                    f"Invalid {env_name}: password must have at least 8 characters. "
                    "Set a longer password before provisioning."
                ) from exc
            out[name] = password
        self.users.update(records)
        self._save()
        return out

    # ── sessions ──
    def active_user(self, name):
        user = self.users.get(name)
        if user and user["role"] == "operations_manager" and name != "manager":
            return None
        deployed = os.environ.get("RENDER") or os.environ.get("HDT_HOST","localhost") not in ("localhost","127.0.0.1","::1")
        if deployed and name != "manager" and (not user or not os.environ.get(f"HDT_{user['role'].upper()}_PASSWORD")):
            return None
        return user

    def login(self, username: str, password: str) -> tuple[str, Principal]:
        now = self.clock()
        count, until = self.failures.get(username, (0, 0.0))
        if until > now:
            raise AuthError(429, "too many failed attempts; try again in a minute")
        user = self.active_user(username)
        salt = bytes.fromhex(user["salt"]) if user else b"\0" * 16          # equal work either way
        ok = hmac.compare_digest(_hash(password, salt), user["hash"] if user else "0" * 64)
        if not (user and ok):
            count += 1
            self.failures[username] = (count, now + LOCK_FOR_S if count >= LOCK_AFTER else 0.0)
            raise AuthError(401, "wrong username or password")
        self.failures.pop(username, None)
        token = secrets.token_urlsafe(32)
        principal = Principal(username, user["role"])
        expires = now + SESSION_TTL_S
        if self.session_db is None:
            self.sessions[token] = (principal, expires)
        else:
            token_hash = hashlib.sha256(token.encode()).hexdigest()
            with self._session_lock, closing(sql_connect(self.session_db)) as db:
                db.execute("INSERT INTO sessions(token_hash,username,expires_at) VALUES(?,?,?)",
                           (token_hash, username, expires))
                db.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
                db.commit()
        return token, principal

    def principal(self, token: str | None) -> Principal | None:
        if self.session_db is None:
            entry = self.sessions.get(token or "")
            if entry is None:
                return None
            if entry[1] < self.clock():
                self.sessions.pop(token, None)
                return None
            return entry[0]
        if not token:
            return None
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        now = self.clock()
        with closing(sql_connect(self.session_db)) as db:
            row = db.execute("SELECT username, expires_at FROM sessions WHERE token_hash=?", (token_hash,)).fetchone()
        if row is None or row[1] <= now:
            if row is not None:
                with self._session_lock, closing(sql_connect(self.session_db)) as db:
                    db.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))
                    db.commit()
            return None
        user = self.active_user(row[0])
        return Principal(row[0], user["role"]) if user else None

    def logout(self, token: str | None) -> None:
        if self.session_db is None:
            self.sessions.pop(token or "", None)
        elif token:
            token_hash = hashlib.sha256(token.encode()).hexdigest()
            with self._session_lock, closing(sql_connect(self.session_db)) as db:
                db.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))
                db.commit()

    @staticmethod
    def require(principal: Principal | None, permission: str) -> Principal:
        if principal is None:
            raise AuthError(401, "sign in required")
        if not principal.can(permission):
            raise AuthError(403, f"your role ({principal.label}) is not allowed to do this")
        return principal
