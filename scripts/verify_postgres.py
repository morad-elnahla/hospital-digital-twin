"""Run destructive workflow checks only in a fresh loopback database clone."""

import concurrent.futures
import json
import os
from pathlib import Path
import secrets
import sys
import uuid
from urllib.parse import urlsplit, urlunsplit

import psycopg
from psycopg import sql
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import create_app
from hospital_agents.auth import Auth


def isolated_database():
    url = os.environ["HDT_QA_POSTGRES_URL"]
    parts = urlsplit(url)
    if parts.hostname != "127.0.0.1":
        raise RuntimeError("Workflow verification requires a local PostgreSQL cluster")
    dbname = "hdt_test_" + uuid.uuid4().hex
    with psycopg.connect(
        urlunsplit(parts._replace(path="/template1")), autocommit=True
    ) as admin:
        admin.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                sql.Identifier(dbname), sql.Identifier(parts.path[1:])
            )
        )
    local = urlunsplit(parts._replace(path="/" + dbname))

    password = secrets.token_urlsafe(32)
    with psycopg.connect(local) as conn:
        conn.execute("SET search_path=hospital_twin_v1,pg_catalog")
        from psycopg.types.json import Jsonb

        conn.execute(
            "UPDATE hdt_documents SET body=%s WHERE name='users'",
            (
                Jsonb(
                    {
                        "manager": Auth._make_user(
                            "manager", password, "operations_manager"
                        )
                    }
                ),
            ),
        )
        conn.execute(
            "UPDATE hdt_documents SET body='{}' WHERE name IN ('state','policies','drafts')"
        )
    return local, password


def verify():
    local, password = isolated_database()
    os.environ.update(DATABASE_URL=local, GROQ_API_KEY="")

    def get(client, path):
        r = client.get("/api/" + path, headers=headers)
        assert r.status_code == 200, (path, r.status_code, r.text[:120])
        return r.json()

    def post(client, path, body, expected=200):
        r = client.post("/api/" + path, headers=headers, json=body)
        assert r.status_code == expected, (path, r.status_code, r.text[:160])
        return r.json()

    headers = {}
    req = {
        "as_of": "2026-10-17T08:00:00",
        "unit": "WARD",
        "multiplier": 1.5,
        "horizon": 7,
        "seed": 0,
        "language": "en",
    }
    with TestClient(create_app()) as client:
        assert client.get("/readyz").json() == {"ready": True}
        token = post(client, "login", {"username": "manager", "password": password})[
            "token"
        ]
        headers = {"Authorization": "Bearer " + token}
        for route in (
            "overview",
            "twin",
            "capacity",
            "staff",
            "forecasts",
            "alerts",
            "policies",
            "decisions",
            "status",
        ):
            get(client, route + "?as_of=" + req["as_of"])
        for unit, value in (("ER", 4), ("WARD", 8)):
            post(client, "policies", {"unit": unit, "value": value})
        post(client, "policies", {"unit": "ER", "approve": True})
        preview = post(client, "simulate", req)
        review = preview["core"]["transfer_review"]
        assert review["recommended_beds"] is None and [
            o["beds"] for o in review["options"]
        ] == [0, 1, 2, 3]
        before, after = review["options"][0], review["options"][-1]
        assert [o["units"]["WARD"]["shortage_after"] for o in (before, after)] == [9, 6]
        assert abs(after["units"]["ER"]["wait"]["after"] - 179.7) < 0.1
        assert abs(after["units"]["WARD"]["wait"]["after"] - 388.1) < 0.1
        decision = post(
            client, "run", {**req, "simulation_id": preview["simulation_id"]}
        )
        did = decision["id"]
        post(client, "decisions/" + did + "/approve", {}, 409)
        second = post(client, "run", {**req, "seed": 1})["id"]

        def approval(d):
            return client.post(
                "/api/decisions/" + d + "/approve",
                headers=headers,
                json={
                    "override_acknowledgment": {
                        "acknowledged": True,
                        "decision_id": d,
                        "beds": 3,
                    }
                },
            ).status_code

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            codes = list(executor.map(approval, [did, second]))
        assert sorted(codes) == [200, 409], codes
        winner = [did, second][codes.index(200)]
        caps = get(client, "sandbox")["capacities"]
        assert (caps["ER"], caps["WARD"]) == (9, 39)
        assert post(
            client,
            "assistant",
            {"message": "How many beds are in the Sandbox?", "language": "en"},
        )["answer"]
    with TestClient(create_app()) as restart:
        # Terminate only the idle connections belonging to this freshly cloned QA database.
        # Checkout health checks must replace them without replaying a mutation.
        assert restart.get("/readyz").json() == {"ready": True}
        with psycopg.connect(local, autocommit=True) as control:
            killed = control.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() AND state='idle'"
            ).fetchall()
        assert any(r[0] for r in killed)
        assert restart.get("/readyz").json() == {"ready": True}
        assert get(restart, "decisions/" + winner)["status"] == "APPLIED"
        assert get(restart, "sandbox")["capacities"]["WARD"] == 39
        assert get(restart, "audit")
        post(restart, "rollback", {"decision_id": winner})
        caps = get(restart, "sandbox")["capacities"]
        assert (caps["ER"], caps["WARD"]) == (12, 36)
        assert get(restart, "decisions/" + winner)["status"] == "ROLLED_BACK"
    # Verify that an incompatible schema cannot instruct the app to create a local volume.
    with psycopg.connect(local) as conn:
        conn.execute(
            "UPDATE hospital_twin_v1.hdt_metadata SET value='invalid-qa-version' WHERE key='schema_version'"
        )
    try:
        with TestClient(create_app()):
            raise AssertionError("An incompatible PostgreSQL schema must not start")
    except RuntimeError as exc:
        assert "version mismatch" in str(exc)
    print(
        json.dumps(
            {
                "version_mismatch_rejected": True,
                "result": "passed",
                "concurrent_status": codes,
                "restart": True,
                "reconnect": True,
                "undo": True,
                "review_quantities": [0, 1, 2, 3],
            }
        )
    )


if __name__ == "__main__":
    verify()
