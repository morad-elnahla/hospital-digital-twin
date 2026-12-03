"""Read-only domain smoke against configured Neon. Login/logout and Assistant audit are recorded."""

import json
import os
import sys
from pathlib import Path
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import create_app
from hospital_agents.llm import load_env


def main():
    load_env(ROOT / ".env")
    if not os.environ.get("DATABASE_URL"):
        raise SystemExit("DATABASE_URL required")
    os.environ["GROQ_API_KEY"] = ""
    headers = {}
    result = {"routes": {}}

    def read(client, path):
        response = client.get(path, headers=headers)
        result["routes"][path.split("?")[0]] = response.status_code
        response.raise_for_status()
        return response.json()

    with TestClient(create_app()) as client:
        assert read(client, "/readyz") == {"ready": True}
        auth = client.post(
            "/api/login",
            json={
                "username": "manager",
                "password": os.environ["HDT_MANAGER_PASSWORD"],
            },
        )
        auth.raise_for_status()
        headers = {"Authorization": "Bearer " + auth.json()["token"]}
        stamp = "2026-10-17T08:00:00"
        for page in (
            "overview",
            "twin",
            "capacity",
            "staff",
            "or",
            "forecasts",
            "alerts",
            "policies",
            "decisions",
            "audit",
        ):
            read(client, "/api/" + page + "?as_of=" + stamp)
            print("verified", page, flush=True)
        sandbox = read(client, "/api/sandbox")
        saved = read(client, "/api/decisions")
        # Preview explicitly disables history persistence on the production branch.
        service = client.app.state.service
        with service.remote.db.transaction() as conn:
            conn.execute("SET TRANSACTION READ ONLY")
            preview = service.simulate(
                {
                    "as_of": stamp,
                    "unit": "WARD",
                    "multiplier": 1.5,
                    "seed": 0,
                    "horizon": 7,
                },
                persist=False,
            )
        result["production_preview_status"] = preview["status"]
        ask = client.post(
            "/api/assistant",
            headers=headers,
            json={"as_of": stamp, "message": "How is ICU capacity?", "language": "en"},
        )
        ask.raise_for_status()
        result["assistant"] = {
            "mode": ask.json()["mode"],
            "evidence_count": len(ask.json()["evidence"]),
        }
        assert ask.json()["answer"]
    with TestClient(create_app()) as restarted:
        assert read(restarted, "/api/sandbox") == sandbox
        assert read(restarted, "/api/decisions") == saved
        assert read(restarted, "/api/me")["username"] == "manager"
        restarted.post("/api/logout", headers=headers).raise_for_status()
    result.update(restart=True, decisions=len(saved), production_mutation_tests=False)
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
