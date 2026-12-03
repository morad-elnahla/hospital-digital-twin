from contextlib import closing
from datetime import datetime
from pathlib import Path
import shutil
import sqlite3
from types import SimpleNamespace

import pytest
from db import maintenance
from db.build_db import build
from db.compatibility import validate
from db.generate_schema import DATA, ROOT
from hospital_agents.auth import Auth, AuthError
from hospital_agents.service import App, ApiError
from hospital_agents.assistant import Assistant


@pytest.mark.parametrize("raw,want", [
    ("2026-10-17T08:59", "2026-10-17T08:00"),
    ("2026-10-17T08:00:00+02:00", "2026-10-17T08:00"),
    ("2026-10-17T06:00:00Z", "2026-10-17T08:00"),
    ("2026-10-16T23:15Z", "2026-10-17T01:00"),
    ("2026-10-32", None), ("2026-10-20T23:59Z", None), ("", None)])
def test_replay_clock(raw, want):
    app = SimpleNamespace(twin=SimpleNamespace(first_day="2025-01-01", last_day="2026-10-20"))
    if want:
        assert App.parse_as_of(app, raw) == datetime.fromisoformat(want)
    else:
        with pytest.raises(ApiError) as error:
            App.parse_as_of(app, raw)
        assert error.value.status == 400


def test_manager_rotation_and_restart(tmp_path, monkeypatch):
    for role in ("ANALYST","CLINICIAN","VIEWER","MANAGER"):
        monkeypatch.delenv(f"HDT_{role}_PASSWORD",raising=False)
    monkeypatch.setenv("RENDER","true")
    def open_store():
        return Auth(tmp_path/"users.json", session_db=tmp_path/"sessions.sqlite")
    with pytest.raises(ValueError, match="HDT_MANAGER_PASSWORD"):
        open_store()
    monkeypatch.setenv("HDT_MANAGER_PASSWORD","first-test-only")
    auth = open_store()
    assert list(auth.users) == ["manager"]
    token, _ = auth.login("manager","first-test-only")
    with pytest.raises(ValueError):
        auth.create_user("another","valid-fixture","operations_manager")
    monkeypatch.setenv("HDT_MANAGER_PASSWORD","second-test-only")
    auth = open_store()
    assert auth.principal(token)
    auth.rotate_manager("second-test-only")
    auth = open_store()
    assert auth.principal(token) is None
    with pytest.raises(AuthError):
        auth.login("manager","first-test-only")
    assert auth.login("manager","second-test-only")[1].can("decide")


def test_context_lifetime():
    chat = Assistant(None)
    chat._remember("manager", topic="capacity")
    assert chat.history("manager") and not chat.history("viewer")
    assert not Assistant(None).history("manager")
    chat.reset("manager")
    assert not chat.history("manager")


def test_verified_upgrade_and_restore(tmp_path):
    runtime = tmp_path/"runtime"
    runtime.mkdir()
    policies = tmp_path/"policies"
    policies.mkdir()
    (policies/"proof.md").write_text("QA policy fixture")
    path = runtime/"hdt.sqlite"
    shutil.copy2(ROOT/"runtime/hdt.sqlite", path)
    with pytest.raises(FileExistsError):
        build(DATA,path)
    with closing(sqlite3.connect(path)) as db:
        db.executescript("DROP INDEX hdt_runs_recent; DROP TABLE hdt_disposable; DELETE FROM hdt_metadata WHERE key='dataset_sha256'; PRAGMA user_version=0;")
        with pytest.raises(RuntimeError,match="Incompatible"):
            validate(db,DATA)
    copy = tmp_path/"backup"
    maintenance.upgrade(runtime,policies,copy)
    with closing(sqlite3.connect(path)) as db:
        validate(db,DATA)
        db.execute("DROP INDEX hdt_runs_recent")
        with pytest.raises(RuntimeError,match="index"):
            validate(db,DATA)
    dest = tmp_path/"restored"
    maintenance.restore(copy,dest)
    assert (dest/"policies/proof.md").read_text() == "QA policy fixture"
    with closing(sqlite3.connect(dest/"runtime/hdt.sqlite")) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (0,)
    (copy/"policies/proof.md").write_text("changed")
    with pytest.raises(ValueError,match="checksum"):
        maintenance.restore(copy,tmp_path/"invalid")


def test_preview_retention_pins_and_pagination(tmp_path, clean_pack):
    runtime = tmp_path/"runtime"
    runtime.mkdir()
    shutil.copy2(clean_pack, runtime/"hdt.sqlite")
    app = App(DATA,runtime,tmp_path/"policies")
    assert app.ready()
    from hospital_agents.twin_data import Scenario
    scene = Scenario()
    at = app.twin.default_as_of
    with closing(sqlite3.connect(app.twin.t.path)) as db:
        supplied = {r[0] for r in db.execute("SELECT simulation_id FROM simulation_runs")}
    pinned = {}
    app._persist_simulation(scene,pinned,at)
    with closing(sqlite3.connect(app.twin.t.path)) as db:
        db.execute("DELETE FROM hdt_disposable WHERE simulation_id=?", (pinned["simulation_id"],))
        db.commit()
    for _ in range(105):
        app._persist_simulation(scene,{},at)
    with closing(sqlite3.connect(app.twin.t.path)) as db:
        ids = {r[0] for r in db.execute("SELECT simulation_id FROM simulation_runs")}
        assert supplied | {pinned["simulation_id"]} <= ids
        assert len(ids) == len(supplied)+101
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    from hospital_agents.insights import recent_runs
    first,second = (recent_runs(app.twin,5,n) for n in (0,5))
    assert len(first) == len(second) == 5
    assert {r["id"] for r in first}.isdisjoint(r["id"] for r in second)
    assert all("results" not in r for r in first)


def test_incompatible_volume_serves_only_liveness(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import create_app
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    bad = runtime / "hdt.sqlite"
    bad.write_bytes(b"invalid database fixture")
    monkeypatch.setenv("HDT_RUNTIME_DIR", str(runtime))
    monkeypatch.setenv("HDT_POLICY_DIR", str(tmp_path / "policies"))
    monkeypatch.setenv("HDT_MANAGER_PASSWORD", "test-configured-password")
    with TestClient(create_app()) as client:
        assert client.get("/livez").json() == {"live": True}
        response = client.get("/readyz")
        assert response.status_code == 503 and response.json() == {"ready": False}
        assert client.get("/api/meta").status_code == 503
    assert bad.read_bytes() == b"invalid database fixture"


def test_conflicting_manager_approvals_are_serialized(tmp_path, clean_pack):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from hospital_agents.auth import Principal

    runtime = tmp_path / "runtime"
    runtime.mkdir()
    shutil.copy2(clean_pack, runtime / "hdt.sqlite")
    app = App(DATA, runtime, tmp_path / "policies")
    manager = Principal("manager", "operations_manager")
    for unit, ratio in (("ER", 4), ("WARD", 8)):
        app.set_policy({"unit": unit, "value": ratio}, manager)
    app.set_policy({"unit": "ER", "approve": True}, manager)
    body = {"as_of": "2026-10-17T08:00:00", "unit": "WARD", "multiplier": 1.5, "horizon": 7}
    decisions = [app.run({**body, "seed": seed}, manager) for seed in (0, 1)]
    barrier = Barrier(2)

    def approve(decision):
        barrier.wait(timeout=10)
        ack = {"acknowledged": True, "decision_id": decision["id"], "beds": 3}
        try:
            app.approve(decision["id"], {"override_acknowledgment": ack}, manager)
            return 200
        except ApiError as error:
            return int(error.status)

    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sorted(workers.map(approve, decisions)) == [200, 409]
    applied = app.sandbox()["applied"]
    assert len(applied) == 1
    assert app.sandbox()["capacities"]["ER"] == 9
    assert app.sandbox()["capacities"]["WARD"] == 39
    winner = next(d["id"] for d in decisions if app.view(d["id"])["status"] == "APPLIED")
    app.rollback({"decision_id": winner}, manager)
    assert app.sandbox()["capacities"]["ER"] == 12
    assert app.sandbox()["capacities"]["WARD"] == 36
    assert set(app.store.records) == {d["id"] for d in decisions}
