"""Verify an imported volume against PostgreSQL using a read-only transaction."""

from pathlib import Path
import argparse
import hashlib
import json
import os
import psycopg
from db.generate_schema import ROOT, PRIMARY_KEYS
from db.maintenance import manifest
from db.neon_migration import as_json
from hospital_agents.llm import load_env


def verify(url, backup):
    expected = as_json(backup / "manifest.json", None)
    if manifest(backup) != expected:
        raise ValueError("Backup no longer matches its manifest")
    rt = backup / "runtime"
    with psycopg.connect(url) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        conn.execute("SET LOCAL search_path=hospital_twin_v1,pg_catalog")
        meta = dict(conn.execute("SELECT key,value FROM hdt_metadata"))
        if (
            meta["backup_id"]
            != hashlib.sha256((backup / "manifest.json").read_bytes()).hexdigest()
        ):
            raise ValueError("PostgreSQL records belong to a different backup")
        tables = json.loads(meta["manifest"])
        for name in PRIMARY_KEYS:
            if (
                conn.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
                != tables[name]["rows"]
            ):
                raise ValueError("Table changed since import: " + name)
        docs = dict(conn.execute("SELECT name,body FROM hdt_documents"))
        expected_docs = {
            "users": as_json(rt / "users.json", {}),
            "state": as_json(rt / "state.json", {}),
            "drafts": as_json(rt / "scenario_drafts.json", {}),
            "policies": {
                p.name: p.read_text(encoding="utf8")
                for p in (backup / "policies").glob("*.md")
            },
        }
        for name, value in expected_docs.items():
            if docs.get(name) != value:
                raise ValueError("Operational document differs from backup: " + name)
        events = [
            json.loads(line)
            for line in (rt / "audit.jsonl").read_text(encoding="utf8").splitlines()
            if line
        ]
        restored_events = [
            row[0]
            for row in conn.execute(
                "SELECT event FROM hdt_audit ORDER BY seq LIMIT %s", (len(events),)
            )
        ]
        if restored_events != events:
            raise ValueError("Audit prefix differs from the imported backup")
        fks, invalid = conn.execute(
            """SELECT count(*),count(*) FILTER(WHERE NOT convalidated) FROM pg_constraint
                            WHERE contype='f' AND connamespace='hospital_twin_v1'::regnamespace"""
        ).fetchone()
        if invalid:
            raise ValueError("Unvalidated PostgreSQL foreign keys")
        storage = conn.execute(
            """SELECT sum(pg_total_relation_size(c.oid))::bigint FROM pg_class c
                  WHERE c.relnamespace='hospital_twin_v1'::regnamespace AND c.relkind='r'"""
        ).fetchone()[0]
        indices = conn.execute(
            "SELECT count(*) FROM pg_indexes WHERE schemaname='hospital_twin_v1'"
        ).fetchone()[0]
        return {
            "data_tables": len(tables),
            "records": sum(t["rows"] for t in tables.values()),
            "foreign_keys": fks,
            "invalid_foreign_keys": invalid,
            "indexes": indices,
            "schema_bytes": storage,
            "database_bytes": conn.execute(
                "SELECT pg_database_size(current_database())"
            ).fetchone()[0],
            "decision_records": len(docs["state"].get("records", {})),
            "sandbox_revision": docs["state"].get("revision", 0),
            "applied": len(docs["state"].get("applied", [])),
            "audit_events_at_import": len(events),
            "policy_files": len(docs["policies"]),
            "accounts": len(docs["users"]),
            "stored_sessions_at_check": conn.execute(
                "SELECT count(*) FROM sessions"
            ).fetchone()[0],
            "tables": tables,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", type=Path)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    load_env(ROOT / ".env")
    report = verify(os.environ["DATABASE_URL"], args.backup)
    args.report.write_text(json.dumps(report, indent=2), encoding="utf8")
    print(json.dumps({k: v for k, v in report.items() if k != "tables"}))
