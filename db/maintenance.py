"""Offline state backup, restore and version-zero upgrade. Stop all writers first."""
import argparse
import hashlib
import json
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from db.build_db import build
from db.compatibility import stamp, validate
from db.generate_schema import DATA, DATA_VERSION, PRIMARY_KEYS


def manifest(directory):
    result = {}
    for file in directory.rglob("*"):
        if file.is_file() and file != directory / "manifest.json":
            with file.open("rb") as stream:
                result[file.relative_to(directory).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    return result


def backup(runtime, policies, destination):
    for source in (runtime, policies):
        if not source.is_dir() or destination.resolve().is_relative_to(source.resolve()):
            raise ValueError("Choose existing state directories and a separate new backup destination")
    destination.mkdir(parents=True, exist_ok=False)
    for name, source in (("runtime", runtime), ("policies", policies)):
        shutil.copytree(source, destination / name)
        if manifest(source) != manifest(destination / name):
            raise ValueError("Source changed during cold backup")
    (destination / "manifest.json").write_text(json.dumps(manifest(destination), indent=2), encoding="utf-8")


def restore(source, destination):
    if destination.resolve().is_relative_to(source.resolve()):
        raise ValueError("Choose a separate restore destination")
    expected = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    if manifest(source) != expected:
        raise ValueError("Backup checksum mismatch")
    shutil.copytree(source, destination)
    if manifest(destination) != expected:
        raise ValueError("Restored copy checksum mismatch")


def upgrade(runtime, policies, destination):
    backup(runtime, policies, destination)
    with tempfile.TemporaryDirectory() as tmp:
        ref = Path(tmp) / "reference.sqlite"
        build(DATA, ref)
        path = runtime / "hdt.sqlite"
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=rw", uri=True)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("ATTACH DATABASE ? AS reference", (str(ref),))
            with db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("PRAGMA main.user_version").fetchone() != (0,):
                    raise ValueError("Only legacy version 0 can be upgraded")
                if dict(db.execute("SELECT key,value FROM main.hdt_metadata")).get("data_version") != DATA_VERSION:
                    raise ValueError("Unknown legacy dataset")
                for table in PRIMARY_KEYS:
                    if table == "forecast_evaluation":  # regenerated evaluation
                        continue
                    source, current = f'reference."{table}"', f'main."{table}"'
                    if db.execute(f"SELECT * FROM {source} EXCEPT SELECT * FROM {current} LIMIT 1").fetchone():
                        raise ValueError(f"Legacy source rows differ in {table}")
                    if table not in ("simulation_runs","simulation_events","decisions") and db.execute(
                            f"SELECT (SELECT COUNT(*) FROM {source}) != (SELECT COUNT(*) FROM {current})").fetchone()[0]:
                        raise ValueError(f"Unexpected legacy rows in {table}")
                stamp(db, DATA)
                validate(db, DATA)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)
    for name in ("backup", "upgrade"):
        cmd = commands.add_parser(name)
        for arg in ("runtime", "policies", "destination"):
            cmd.add_argument(arg, type=Path)
    cmd = commands.add_parser("restore")
    cmd.add_argument("source", type=Path)
    cmd.add_argument("destination", type=Path)
    args = vars(parser.parse_args())
    operation = args.pop("operation")
    {"backup": backup, "restore": restore, "upgrade": upgrade}[operation](**args)

if __name__ == "__main__":
    main()
