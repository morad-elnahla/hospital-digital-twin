"""Seed a new, empty loopback-only PostgreSQL test cluster from the release dataset."""

import os
from pathlib import Path
import secrets
import sys
import tempfile
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from db.build_db import build
from db.evaluate_forecasts import evaluate
from db.maintenance import backup
from db.neon_migration import migrate
from hospital_agents.auth import Auth


def main():
    url = os.environ["HDT_QA_POSTGRES_URL"]
    if urlsplit(url).hostname != "127.0.0.1":
        raise ValueError("A disposable loopback PostgreSQL cluster is required")
    os.environ["HDT_MANAGER_PASSWORD"] = secrets.token_urlsafe(32)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        runtime, policies = work / "runtime", work / "policies"
        policies.mkdir()
        build(ROOT / "data", runtime / "hdt.sqlite")
        evaluate(runtime / "hdt.sqlite")
        Auth(runtime / "users.json", session_db=runtime / "sessions.sqlite")
        backup(runtime, policies, work / "backup")
        migrate(url, work / "backup")


if __name__ == "__main__":
    main()
