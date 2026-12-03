"""Import a verified offline volume into an exclusively owned PostgreSQL schema."""

from decimal import Decimal
import argparse
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import shutil
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
from psycopg.types.json import Jsonb
from db.build_db import _insert_order
from db.compatibility import dataset_id
from db.generate_schema import DATA, ROOT, SCHEMA, PRIMARY_KEYS
from db.maintenance import manifest
from hospital_agents.llm import load_env

NAMESPACE = "hospital_twin_v1"
VERSION = "1"


def direct_url(url):
    parts = urlsplit(url)
    authority = parts.netloc
    if (
        parts.hostname
        and parts.hostname.endswith(".neon.tech")
        and "-pooler." in parts.hostname
    ):
        user, sep, host = authority.rpartition("@")
        authority = user + sep + host.replace("-pooler.", ".", 1)
    return urlunsplit(parts._replace(netloc=authority))


def as_json(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default


def hash_rows(rows):
    digest = hashlib.sha256()
    count = 0
    for row in rows:
        digest.update(
            json.dumps(list(row), ensure_ascii=False, separators=(",", ":")).encode()
            + b"\n"
        )
        count += 1
    return {"rows": count, "sha256": digest.hexdigest()}


def create_tables(pg):
    # Preserve literal historical timestamps, including sub-microsecond digits.
    # SQLite's numeric affinity returns integral numbers as integers. Import
    # NUMERIC columns as NUMERIC and normalize both sides for the content audit.
    ddl = SCHEMA.read_text(encoding="utf-8")
    tables = {
        name: body
        for name, body in re.findall(r'CREATE TABLE "(\w+)" \((.*?)\n\);', ddl, re.S)
    }
    for name in _insert_order():
        body = re.sub(r"\b(TIMESTAMP|DATE|TIME)\b", "TEXT", tables[name])
        body = re.sub(r'("  *TEXT)(?=[,\n])', r'\1 COLLATE "C"', body)
        pg.execute(f'CREATE TABLE "{name}" ({body}\n)')
    for index in re.findall(r"CREATE INDEX [^;]+;", ddl):
        pg.execute(index)
    pg.execute(
        "CREATE INDEX hdt_runs_recent ON simulation_runs(created_at DESC,simulation_id DESC)"
    )
    pg.execute(
        "CREATE TABLE hdt_disposable(simulation_id text PRIMARY KEY REFERENCES simulation_runs ON DELETE CASCADE)"
    )
    pg.execute("CREATE TABLE hdt_metadata(key text PRIMARY KEY, value text NOT NULL)")
    pg.execute("CREATE TABLE hdt_documents(name text PRIMARY KEY, body jsonb NOT NULL)")
    pg.execute(
        "CREATE TABLE hdt_audit(seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, event jsonb NOT NULL)"
    )
    pg.execute(
        "CREATE TABLE sessions(token_hash text PRIMARY KEY, username text NOT NULL, expires_at double precision NOT NULL)"
    )
    pg.execute("CREATE INDEX sessions_expiry_idx ON sessions(expires_at)")


def migrate(url, volume):
    rt, policies = volume / "runtime", volume / "policies"
    if manifest(volume) != as_json(volume / "manifest.json", None):
        raise ValueError("A verified cold volume backup is required")
    with tempfile.TemporaryDirectory() as scratch:
        scratch_rt = Path(scratch) / "runtime"
        shutil.copytree(rt, scratch_rt)
        return import_snapshot(url, volume, scratch_rt, policies)


def import_snapshot(url, volume, rt, policies):
    with closing(
        sqlite3.connect((rt / "hdt.sqlite").resolve().as_uri() + "?mode=ro", uri=True)
    ) as src, psycopg.connect(
        direct_url(url), connect_timeout=20, prepare_threshold=None
    ) as pg:
        if (
            src.execute("PRAGMA integrity_check").fetchone() != ("ok",)
            or src.execute("PRAGMA foreign_key_check").fetchone()
        ):
            raise ValueError("Source database failed integrity checks")
        pg.execute("SELECT pg_advisory_xact_lock(82177911)")
        existing = pg.execute("SELECT to_regnamespace(%s)", (NAMESPACE,)).fetchone()[0]
        if existing:
            pg.execute("SET LOCAL search_path=hospital_twin_v1,pg_catalog")
            meta = dict(pg.execute("SELECT key,value FROM hdt_metadata"))
            if (
                meta.get("schema_version") != VERSION
                or meta.get("dataset_id") != dataset_id(DATA)
                or meta.get("backup_id")
                != hashlib.sha256((volume / "manifest.json").read_bytes()).hexdigest()
            ):
                raise ValueError(
                    "Existing schema or source snapshot differs. No records replaced."
                )
            return {
                "already_imported": True,
                "manifest": json.loads(meta["manifest"]),
                "database_bytes": pg.execute(
                    "SELECT pg_database_size(current_database())"
                ).fetchone()[0],
            }
        pg.execute("CREATE SCHEMA hospital_twin_v1")
        pg.execute("SET LOCAL search_path=hospital_twin_v1,pg_catalog")
        create_tables(pg)
        report = {}
        for name in _insert_order():
            info = list(src.execute(f'PRAGMA table_info("{name}")'))
            cols = [r[1] for r in info]
            order = ",".join(f'"{k}"' for k in PRIMARY_KEYS[name])
            bools = [i for i, row in enumerate(info) if row[2] == "BOOLEAN"]

            def normalize(row):
                return [
                    (
                        None
                        if v is None
                        else (
                            bool(v)
                            if i in bools
                            else (
                                format(Decimal(str(v)), "f")
                                if info[i][2] == "NUMERIC"
                                else v
                            )
                        )
                    )
                    for i, v in enumerate(row)
                ]

            with pg.cursor().copy(f'COPY "{name}" FROM STDIN') as writer:
                for row in src.execute(f'SELECT * FROM "{name}"'):
                    writer.write_row(normalize(row))
            expected = hash_rows(
                normalize(r)
                for r in src.execute(f'SELECT * FROM "{name}" ORDER BY {order}')
            )
            with pg.cursor(name="verify_rows") as read:
                read.itersize = 8192
                read.execute(f'SELECT * FROM "{name}" ORDER BY {order}')
                actual = hash_rows(normalize(r) for r in read)
            if expected != actual:
                raise ValueError(f"Content verification failed in {name}")
            report[name] = actual
            print(f"{name}: {actual['rows']} verified", flush=True)
        if src.execute(
            "SELECT 1 FROM sqlite_master WHERE name='hdt_disposable'"
        ).fetchone():
            with pg.cursor().copy("COPY hdt_disposable FROM STDIN") as writer:
                for row in src.execute("SELECT simulation_id FROM hdt_disposable"):
                    writer.write_row(row)
        docs = {
            "users": as_json(rt / "users.json", {}),
            "state": as_json(rt / "state.json", {}),
            "drafts": as_json(rt / "scenario_drafts.json", {}),
            "policies": {
                p.name: p.read_text(encoding="utf-8") for p in policies.glob("*.md")
            },
        }
        if docs["users"].get("manager", {}).get("role") != "operations_manager":
            raise ValueError("Manager identity missing from backup")
        if not (rt / "state.json").exists() and any(
            (rt / f).exists() for f in ("decisions.json", "sandbox.json")
        ):
            raise ValueError(
                "Resolve legacy split decision files on an offline copy first"
            )
        for key, value in docs.items():
            pg.execute("INSERT INTO hdt_documents VALUES(%s,%s)", (key, Jsonb(value)))
        if (rt / "audit.jsonl").exists():
            with pg.cursor().copy("COPY hdt_audit(event) FROM STDIN") as writer:
                for line in (
                    (rt / "audit.jsonl").read_text(encoding="utf-8").splitlines()
                ):
                    if line.strip():
                        writer.write_row((Jsonb(json.loads(line)),))
        if (rt / "sessions.sqlite").exists():
            with closing(
                sqlite3.connect(
                    (rt / "sessions.sqlite").resolve().as_uri() + "?mode=ro", uri=True
                )
            ) as session_db:
                with pg.cursor().copy("COPY sessions FROM STDIN") as writer:
                    for row in session_db.execute(
                        "SELECT token_hash,username,expires_at FROM sessions"
                    ):
                        writer.write_row(row)
        for k, v in {
            "schema_version": VERSION,
            "dataset_id": dataset_id(DATA),
            "manifest": json.dumps(report),
            "backup_id": hashlib.sha256(
                (volume / "manifest.json").read_bytes()
            ).hexdigest(),
        }.items():
            pg.execute("INSERT INTO hdt_metadata VALUES(%s,%s)", (k, v))
        return {
            "already_imported": False,
            "manifest": report,
            "database_bytes": pg.execute(
                "SELECT pg_database_size(current_database())"
            ).fetchone()[0],
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", type=Path)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    load_env(ROOT / ".env")
    result = migrate(os.environ["DATABASE_URL"], args.backup)
    args.report.write_text(json.dumps(result, indent=2), encoding="utf-8")
