from phase4_helpers import app_and_snapshot


def test_agents_reserve_donor_beds_from_the_modified_snapshot():
    from hospital_agents.auth import Principal

    temp, app, as_of, snapshot = app_and_snapshot()
    try:
        manager = Principal("manager", "operations_manager")
        for unit, value in (("ER", 4), ("WARD", 8)):
            app.set_policy({"unit":unit, "value":value}, manager)
        app.set_policy({"unit":"ER", "approve":True}, manager)
        body = {"as_of": "2026-10-17T08:00:00", "unit":"WARD", "multiplier":1.5,
                "interventions":[{"type":"bed_change", "unit":"ER", "delta":-1}]}
        preview = app.simulate(body, manager)
        assert preview["before"]["ER"]["beds"] == 11
        assert preview["bed_change"]["WARD"] == 2
        blocked = app.simulate({**body, "interventions": [
            {"type": "bed_change", "unit": "ER", "delta": -3}]}, manager, persist=False)
        row = blocked["core"]["bed_demand"]["WARD"]
        assert row["donor_headroom_beds"] == 0
        assert "No verified donor surplus" in row["transfer_limit"]["en"]
        decision = app.run({**body, "simulation_id":preview["simulation_id"]}, manager)
        assert decision["scenario_core"]["bed_demand"]["WARD"]["verified_action_beds"] == 2
        assert not app.applied
    finally:
        temp.cleanup()


def test_combined_staff_cut_demand_surge_and_move_rejects_violations_and_is_monotone():
    temp, app, as_of, snapshot = app_and_snapshot()
    try:
        one = app.parse_scenario({"unit": "ICU", "multiplier": 1.3})
        twelve = app.parse_scenario({"unit": "ICU", "multiplier": 12})
        low = app._scenario_core(as_of, one, snapshot)
        high = app._scenario_core(as_of, twelve, snapshot)
        assert low == app._scenario_core(as_of, one, snapshot)
        assert high["bed_demand"]["ICU"]["shortfall"] >= low["bed_demand"]["ICU"]["shortfall"]
        assert high["bed_demand"]["ICU"]["demand"] > low["bed_demand"]["ICU"]["demand"]
        assert high["bed_demand"]["ICU"]["label"] == "assumption: unvalidated baseline forecast"
        assert low["bed_demand"]["ICU"]["why_nothing_moved"]
        assert low["bed_demand"]["ICU"]["what_would_help"]

        booking = next((b for b in snapshot.bookings if b.slot.domain == "OR"), None)
        destination = next((s for s in snapshot.slots if booking and s.key.domain == "OR"
                            and s.key.resource_id != booking.slot.resource_id
                            and s.key.start > as_of), None)
        interventions = [
            {"type": "staff_change", "unit": "ICU", "role": "DOCTOR", "delta": -1000},
            {"type": "demand_change", "unit": "ICU", "x": 12},
        ]
        if booking and destination:
            interventions.append({"type": "reschedule_surgery", "booking_id": booking.id,
                                  "target": {"domain": "OR", "resource_id": destination.key.resource_id,
                                             "start": destination.key.start.isoformat()}})
        scenario = app.parse_scenario({"as_of": as_of.isoformat(), "interventions": interventions})
        out = app._scenario_core(as_of, scenario, snapshot)
        assert len(out["rejected"]) >= 1
        assert any(x["reason_code"] == "staff_reduction_exceeds_rostered" for x in out["rejected"])
        if booking and destination:
            assert any(x["reason_code"] == "safety_constraint_rejected" for x in out["rejected"])
    finally:
        temp.cleanup()


def test_contract_rejects_invalid_ids_ranges_and_time_shapes():
    temp, app, _, _ = app_and_snapshot()
    try:
        for body in (
            {"horizon": 31},
            {"multiplier": True},
            {"interventions": [{"type": "or_closed", "dates": ["2026-10-17T00:00:00"]}]},
            {"unit": "CLINIC", "interventions": [{"type": "bed_change", "unit": "ER", "delta": -1}]},
            {"seed": -1},
            {"interventions": [{"type": "bed_change", "unit": "ICU", "delta": 2.5}]},
            {"interventions": [{"type": "reschedule_surgery", "booking_id": "missing", "target": {}}]},
        ):
            try:
                app.parse_scenario(body)
            except Exception as error:
                assert getattr(error, "status", None).value == 400
            else:
                raise AssertionError(f"invalid scenario accepted: {body}")
    finally:
        temp.cleanup()


def test_or_closures_match_slots_and_offset_targets_use_replay_time():
    from datetime import timedelta
    temp, app, as_of, snapshot = app_and_snapshot()
    try:
        slots = [s for s in snapshot.slots if s.key.domain == "OR"]
        day = slots[0].key.start.date()
        item = {"type": "or_closed", "dates": [day.isoformat()], "or_id": None}
        core = app._scenario_core(as_of, app.parse_scenario({"interventions": [item]}), snapshot)
        assert core["notes"][0]["warning_params"]["slots"] == sum(s.key.start.date() == day for s in slots)
        booking = next(b for b in snapshot.bookings if b.slot.domain == "OR")
        start = slots[0].key.start
        target = {"domain": "OR", "resource_id": slots[0].key.resource_id,
                  "start": (start - timedelta(hours=2)).isoformat() + "Z"}
        parsed = app.parse_scenario({"interventions": [
            {"type": "reschedule_surgery", "booking_id": booking.id, "target": target}]})
        assert parsed.interventions[0]["target"]["start"] == start.isoformat()
    finally:
        temp.cleanup()


def test_run_persists_versioned_input_and_replays_with_same_seed():
    import json
    import sqlite3
    from contextlib import closing

    temp, app, as_of, snapshot = app_and_snapshot()
    try:
        result = app.simulate({"as_of": as_of.isoformat(), "unit": "ICU", "multiplier": 1,
                               "seed": 17, "interventions": [{"type": "demand_change", "unit": "ICU", "x": 1.3}]})
        with closing(sqlite3.connect(app.twin.t.path)) as conn:
            saved = conn.execute("SELECT parameters_json,results_json,random_seed FROM simulation_runs WHERE simulation_id=?",
                                 (result["simulation_id"],)).fetchone()
            events = conn.execute("SELECT COUNT(*) FROM simulation_events WHERE simulation_id=?",
                                  (result["simulation_id"],)).fetchone()[0]
        parameters, saved_result, seed = json.loads(saved[0]), json.loads(saved[1]), saved[2]
        assert parameters["data_version"] and parameters["policy_version"]
        assert seed == 17 and events == 2
        replay = app.replay_simulation(result["simulation_id"])
        assert replay["core"] == saved_result["core"]
    finally:
        temp.cleanup()
