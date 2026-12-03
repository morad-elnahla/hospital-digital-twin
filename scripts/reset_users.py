"""Update only the existing manager password while the application is stopped."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hospital_agents import llm  # noqa: E402
from hospital_agents.auth import Auth  # noqa: E402


def main() -> None:
    llm.load_env(ROOT / ".env")
    if os.environ.get("DATABASE_URL"):
        from hospital_agents.pg_backend import Database, PgAuth
        from getpass import getpass
        db=Database(os.environ["DATABASE_URL"])
        try:
            password=os.environ.get("HDT_MANAGER_PASSWORD") or getpass("New manager password: ")
            with db.transaction() as conn:
                conn.execute("SELECT pg_advisory_xact_lock(82177912)")
                PgAuth(db).rotate_manager(password)
        finally:
            db.pool.close()
        print("Updated the PostgreSQL manager credential and revoked its sessions.")
        return
    runtime = Path(os.environ.get("HDT_RUNTIME_DIR", str(ROOT / "runtime")))
    runtime.mkdir(parents=True, exist_ok=True)
    users_file = runtime / "users.json"
    if not users_file.exists():
        raise SystemExit("Start the app once to initialize the account store")
    from getpass import getpass
    auth = Auth(users_file, session_db=runtime / "sessions.sqlite")
    auth.rotate_manager(os.environ.get("HDT_MANAGER_PASSWORD") or getpass("New manager password: "))
    print("Updated the manager account.")


if __name__ == "__main__":
    main()
