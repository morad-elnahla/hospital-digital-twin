"""PostgreSQL storage and per-request transactions for the single-manager service."""

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from pathlib import Path
import tempfile

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from db.generate_schema import PRIMARY_KEYS
from hospital_agents.audit import to_jsonable
from hospital_agents.auth import Auth
from hospital_agents.store import DecisionStore, StoreConflict


class Database:
    def __init__(self, url):
        self.current = ContextVar("hospital_pg_connection", default=None)
        self.pool = ConnectionPool(
            url,
            min_size=0,
            max_size=3,
            timeout=18,
            max_idle=60,
            check=ConnectionPool.check_connection,
            kwargs={"connect_timeout": 8, "prepare_threshold": None},
            reconnect_timeout=15,
            open=True,
        )

    @contextmanager
    def transaction(self):
        if self.current.get() is not None:
            yield self.current.get()
            return
        with self.pool.connection() as conn:
            with conn.transaction():
                conn.execute("SET LOCAL statement_timeout='90s'")
                conn.execute("SET LOCAL search_path=hospital_twin_v1,pg_catalog")
                token = self.current.set(conn)
                try:
                    yield conn
                finally:
                    self.current.reset(token)

    def document(self, name):
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT body FROM hdt_documents WHERE name=%s", (name,)
            ).fetchone()
            if row is None:
                raise RuntimeError("Missing migrated document: " + name)
            return row[0]

    def save_document(self, name, value):
        with self.transaction() as conn:
            conn.execute(
                "UPDATE hdt_documents SET body=%s WHERE name=%s", (Jsonb(value), name)
            )


class Query:
    """Run domain SQL on the request transaction. The caller owns its transaction boundary."""

    def __init__(self, database):
        self.scope = database.transaction()
        self.conn = self.scope.__enter__()
        self.row_factory = None
        self.failed = None

    def execute(self, sql, params=()):
        if sql in (
            "PRAGMA foreign_keys=ON",
            "PRAGMA temp_store=MEMORY",
            "BEGIN IMMEDIATE",
        ):
            return self
        sql = sql.replace("LIMIT -1 OFFSET", "OFFSET").replace("?", "%s")
        try:
            cur = self.conn.cursor(row_factory=dict_row if self.row_factory else None)
            return cur.execute(sql, params or None)
        except Exception as exc:
            self.failed = exc
            raise

    def executemany(self, sql, rows):
        try:
            self.conn.cursor().executemany(sql.replace("?", "%s"), rows)
        except Exception as exc:
            self.failed = exc
            raise

    def commit(self):
        pass  # committed together with decisions, audit and all other request writes

    def close(self):
        exc = self.failed
        self.scope.__exit__(type(exc) if exc else None, exc, None)


class PgTable:
    def __init__(self, db, name, cache):
        self.db, self.name = db, name
        self.cache = (
            cache / (name + ".csv")
            if name
            not in (
                "simulation_runs",
                "simulation_events",
                "decisions",
                "forecast_evaluation",
            )
            else None
        )

    def __iter__(self):
        import csv
        import os

        if self.cache and self.cache.exists():
            with self.cache.open(encoding="utf8", newline="") as stream:
                yield from csv.DictReader(stream)
            return
        # The cache belongs to one service lifespan. Partial reads never publish it.
        scratch = (
            tempfile.NamedTemporaryFile(
                dir=self.cache.parent,
                delete=False,
                mode="w",
                encoding="utf8",
                newline="",
            )
            if self.cache
            else None
        )
        try:
            writer = None
            with self.db.transaction() as conn:
                with conn.cursor(name="rows_" + self.name, row_factory=dict_row) as cur:
                    cur.itersize = 8192
                    cur.execute(f'SELECT * FROM "{self.name}"')
                    for row in cur:
                        decoded = {
                            key: "" if val is None else str(val)
                            for key, val in row.items()
                        }
                        if scratch:
                            if writer is None:
                                writer = csv.DictWriter(scratch, fieldnames=list(row))
                                writer.writeheader()
                            writer.writerow(decoded)
                        yield decoded
            if scratch:
                scratch.close()
                os.replace(scratch.name, self.cache)
        finally:
            if scratch:
                scratch.close()
                Path(scratch.name).unlink(missing_ok=True)

    def __len__(self):
        with self.db.transaction() as conn:
            return conn.execute(f'SELECT count(*) FROM "{self.name}"').fetchone()[0]

    def __getitem__(self, index):
        return list(self)[index]

    def __add__(self, other):
        return list(self) + list(other)


class PgTables(dict):
    def __init__(self, db, cache):
        super().__init__({name: PgTable(db, name, cache) for name in PRIMARY_KEYS})
        self.path = db


class PgStore(DecisionStore):
    def __init__(self, db):
        self.db = db
        self.repairs = []
        self.refresh()

    def refresh(self):
        self._load(self.db.document("state"))

    def save(self):
        state = {
            "format": 1,
            "generation": self.generation + 1,
            "seq": self.seq,
            "revision": self.revision,
            "records": self.records,
            "applied": [
                {"decision_id": did, "actions": to_jsonable(actions)}
                for did, actions in self.applied
            ],
        }
        with self.db.transaction() as conn:
            changed = conn.execute(
                """UPDATE hdt_documents SET body=%s WHERE name='state'
                                 AND coalesce((body->>'generation')::bigint,0)=%s""",
                (Jsonb(state), self.generation),
            )
            if changed.rowcount != 1:
                self.refresh()
                raise StoreConflict("Decision state changed. Refresh and retry.")
        self.generation += 1


class PgAudit:
    def __init__(self, db):
        self.db = db

    def record(self, event):
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO hdt_audit(event) VALUES(%s)", (Jsonb(to_jsonable(event)),)
            )

    def tail(self, n):
        with self.db.transaction() as conn:
            return [
                r[0]
                for r in conn.execute(
                    "SELECT event FROM hdt_audit ORDER BY seq DESC LIMIT %s", (n,)
                )
            ]


class PgAuth(Auth):
    def __init__(self, db):
        import threading, time

        self.db = self.session_db = db
        self.clock = time.time
        self._session_lock = threading.Lock()
        self.initial_credentials = None
        self.failures = {}
        self.sessions = {}
        self.users = db.document("users")

    def _save(self):
        self.db.save_document("users", self.users)


class RemoteState:
    def __init__(self, url):
        self.db = Database(url)
        self.directory = tempfile.TemporaryDirectory(prefix="hdt-policy-cache-")
        self.lock = asyncio.Lock()
        self.versions = {}
        self.documents = {}

    def refresh(self, app):
        with self.db.transaction() as conn:
            rows = conn.execute(
                """SELECT name,xmin::text,CASE WHEN xmin::text IS DISTINCT FROM (%s::jsonb ->> name)
                      THEN body END FROM hdt_documents""",
                (Jsonb(self.versions),),
            ).fetchall()
        if {row[0] for row in rows} != {"state", "users", "drafts", "policies"}:
            raise RuntimeError("Incomplete PostgreSQL operational documents")
        for name, version, body in rows:
            if body is not None:
                self.documents[name] = body
                self.versions[name] = version
        # A rejected request may have changed the working copy before rolling back.
        # Rehydrate it from committed values without repeatedly downloading decision history.
        app.store._load(deepcopy(self.documents["state"]))
        app.auth.users = deepcopy(self.documents["users"])
        app.scenario_drafts = deepcopy(self.documents["drafts"])
        self.policies = self.documents["policies"]
        self.materialize(app.policy_dir, self.policies)

    @staticmethod
    def materialize(folder, policies):
        for p in folder.glob("*.md"):
            if p.name not in policies:
                p.unlink()
        for name, text in policies.items():
            if Path(name).name != name or not name.endswith(".md"):
                raise ValueError("Invalid policy name in PostgreSQL")
            path = folder / name
            if not path.exists() or path.read_text(encoding="utf8") != text:
                path.write_text(text, encoding="utf8")

    def close(self):
        self.db.pool.close()
        self.directory.cleanup()
