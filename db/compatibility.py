"""Versioned identity for the immutable replay pack and SQLite layout."""
import hashlib
import sqlite3
from contextlib import closing
from db.generate_schema import SCHEMA, DATA_VERSION

VERSION = 1
INDEX = "CREATE INDEX hdt_runs_recent ON simulation_runs(created_at DESC, simulation_id DESC)"
TRACKING = "CREATE TABLE hdt_disposable (simulation_id TEXT PRIMARY KEY REFERENCES simulation_runs(simulation_id) ON DELETE CASCADE)"

def dataset_id(directory):
    digest = hashlib.sha256()
    for path in sorted((*directory.glob("*.csv"), *directory.glob("*.json"))):
        digest.update(path.name.encode() + bytes([0]) + hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()

def stamp(db, data):
    db.execute(INDEX)
    db.execute(TRACKING)
    db.execute("INSERT INTO hdt_metadata VALUES ('dataset_sha256',?)", (dataset_id(data),))
    db.execute(f"PRAGMA user_version={VERSION}")

def validate(db, data):
    if db.execute("PRAGMA user_version").fetchone()[0] != VERSION:
        raise RuntimeError("Incompatible database version. Stop service, back up both state directories and run python -m db.maintenance upgrade on an offline copy.")
    metadata = dict(db.execute("SELECT key,value FROM hdt_metadata"))
    if metadata.get("data_version") != DATA_VERSION or metadata.get("dataset_sha256") != dataset_id(data):
        raise RuntimeError("Dataset identity mismatch. Restore the matching source pack and database backup.")
    with closing(sqlite3.connect(":memory:")) as reference:
        reference.executescript(SCHEMA.read_text(encoding="utf-8"))
        reference.execute(INDEX)
        reference.execute(TRACKING)
        query = "SELECT name,sql FROM sqlite_master WHERE sql IS NOT NULL"
        actual = dict(db.execute(query))
        if any(actual.get(name) != sql for name, sql in reference.execute(query)):
            raise RuntimeError("Required database table or index differs from the release schema.")
    if db.execute("PRAGMA integrity_check").fetchone() != ("ok",) or db.execute("PRAGMA foreign_key_check").fetchone():
        raise RuntimeError("Database integrity check failed. Restore a verified backup.")
    for table in ("beds", "visits", "daily_metrics"):
        if not db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
            raise RuntimeError(f"Missing required replay data in {table}")
