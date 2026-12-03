"""Cold backup and credential bootstrap checks against the packaged service lifespan."""
import pytest
from hospital_agents.service import ApiError

import asyncio
import logging
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from app import ROOT, _JsonFormatter, create_app
from hospital_agents.auth import Principal
from hospital_agents.twin_data import Scenario


def test_bootstrap_restart_and_cold_restore(tmp_path, monkeypatch, caplog):
    source = tmp_path / "non-default-volume"
    runtime = source / "runtime"
    runtime.mkdir(parents=True)
    assert not (runtime / "hdt.sqlite").exists()
    password = "fixture-release-credential"
    monkeypatch.setenv("HDT_MANAGER_PASSWORD", password)
    caplog.set_level(logging.WARNING, logger="hdt.auth")
    manager = Principal("manager", "operations_manager")
    body = {"unit":"WARD", "multiplier":1.5, "as_of":"2026-10-17T08:00:00", "language":"en"}

    def open_volume(volume, operation):
        monkeypatch.setenv("HDT_RUNTIME_DIR", str(volume / "runtime"))
        monkeypatch.setenv("HDT_POLICY_DIR", str(volume / "policies"))
        web = create_app()
        async def check():
            async with web.router.lifespan_context(web):
                return await asyncio.to_thread(operation, web.state.service)
        return asyncio.run(check())

    def seed(app):
        assert app.twin.t.path == runtime / "hdt.sqlite"
        token, _ = app.auth.login("manager", password)
        for unit, ratio in (("WARD", 8), ("ER", 4)):
            app.set_policy({"unit":unit, "value":ratio}, manager)
        app.set_policy({"unit":"ER", "approve":True}, manager)
        preview = app.simulate(body)
        app.save_scenario_draft(body, manager)
        decision = app.run({**body, "simulation_id": preview["simulation_id"]}, manager)
        with pytest.raises(ApiError, match="Acknowledge the risk"):
            app.approve(decision["id"], {}, manager)
        for wrong in ({"decision_id":decision["id"], "beds":2, "acknowledged":True},
                      {"decision_id":"another-decision", "beds":3, "acknowledged":True},
                      {"decision_id":decision["id"], "beds":3, "acknowledged":False}):
            with pytest.raises(ApiError, match="Acknowledge the risk"):
                app.approve(decision["id"], {"override_acknowledgment":wrong}, manager)
        app.approve(decision["id"], {"override_acknowledgment":{"acknowledged":True,"decision_id":decision["id"],"beds":3}}, manager)
        return token, decision["id"], preview["simulation_id"]

    token, did, sid = open_volume(source, seed)
    formatted = [_JsonFormatter().format(record) for record in caplog.records]
    assert any("auth.bootstrap" in line for line in formatted)
    assert all(password not in line for line in formatted)
    assert password not in (runtime / "users.json").read_text()
    restored = tmp_path / "clean-volume"
    shutil.copytree(source, restored)
    monkeypatch.setenv("HDT_MANAGER_PASSWORD", "different-bootstrap-setting")
    def verify(app):
        assert app.auth.login("manager", password)[1] == manager
        assert app.auth.principal(token) == manager
        assert app.view(did)["status"] == "APPLIED"
        ack = next(e["detail"]["acknowledgment"] for e in app.audit_tail()
                   if e["action"]=="decision.approved_and_applied_in_sandbox" and e["detail"]["decision"]==did)
        assert (ack["actor"], ack["beds"], ack["option"]["worsening"]) == ("manager",3,["ER"])

        assert app.sandbox()["applied"][0]["bed_demand"]["WARD"]["residual_shortfall_beds"] == 6
        assert app.scenario_drafts and app.audit_tail()
        assert any(row["approved"] for row in app.policies()["nurse_ratio"] if row["unit"] == "ER")
        with closing(sqlite3.connect(app.twin.t.path)) as conn:
            assert conn.execute("SELECT 1 FROM simulation_runs WHERE simulation_id=?", (sid,)).fetchone()
        as_of = app.parse_as_of(body["as_of"])
        pools = app._inputs(as_of, Scenario()).twin.pools
        assert (pools["WARD:beds"].total, pools["ER:beds"].total) == (39, 9)
        assert (pools["WARD:beds"].committed, pools["ER:beds"].committed) == (26, 3)
        second = app.run({**body, "unit":"CLINIC", "multiplier":1}, manager)
        app.approve(second["id"], {}, manager)
        app.rollback({"decision_id":second["id"]}, manager)
        with pytest.raises(ApiError):
            app.rollback({"decision_id":second["id"]}, manager)
        assert app.sandbox()["capacities"]["WARD"] == 39
        app.rollback({"decision_id":did}, manager)
        pools = app._inputs(as_of, Scenario()).twin.pools
        assert (pools["WARD:beds"].total, pools["ER:beds"].total) == (36, 12)
    open_volume(restored, verify)
