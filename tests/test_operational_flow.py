from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from hospital_agents.bed_flow import BedFlow
from hospital_agents.insights import unusual_shift_days
from hospital_agents.store import DecisionStore, StoreConflict


def test_staffing_compares_previous_matching_weekdays():
    days = [(date(2025, 1, 1) + timedelta(days=i)).isoformat() for i in range(91)]
    counts = {
        day: 38 if date.fromisoformat(day).weekday() in (4, 5) else 82 for day in days
    }
    assert unusual_shift_days(days, counts) == []
    counts[days[-5]] = 9
    counts.pop(days[-1])
    assert unusual_shift_days(days, counts) == [(days[-5], 9), (days[-1], 0)]


def test_stale_independent_store_cannot_overwrite(tmp_path):
    a, b = DecisionStore(tmp_path), DecisionStore(tmp_path)
    a.records["one"] = {"status": "PENDING"}
    a.save()
    b.records["two"] = {"status": "PENDING"}
    with pytest.raises(StoreConflict):
        b.save()
    assert list(DecisionStore(tmp_path).records) == ["one"]


def test_engine_paired_paths_holdouts_and_cutoff():
    twin = SimpleNamespace(
        t=SimpleNamespace(
            path=Path(__file__).resolve().parents[1] / "runtime/hdt.sqlite"
        ),
        beds_total={"ER": 12},
    )
    model = BedFlow(twin)
    t = datetime(2026, 10, 17, 8)
    r = model.compare(t, 7, 1, 0, 12, 9)
    assert r["arrivals"]["delta"] == 0
    assert r["wait_min"]["delta"] > 0
    assert r["peak_bed_queue"]["delta"] > 0
    assert len(model.validation(t.date())) == 3
    assert all(day["day"] < t.date().isoformat() for day in model.validation(t.date()))
    independent = BedFlow(twin)
    independent.days = {d: visits for d, visits in model.days.items() if d <= t.date()}
    assert independent.compare(t, 7, 1, 0, 12, 9) == r
    assert model.compare(t, 7, 1, 1, 12, 9) != r
    assert model.compare(t, 7, 1, 0, 12, 12)["wait_min"]["delta"] == 0


def test_arabic_preview_is_isolated_and_stale_preview_is_refused(tmp_path, clean_pack):
    import shutil
    import sqlite3
    from contextlib import closing
    from hospital_agents.auth import Principal
    from hospital_agents.service import App, ApiError

    runtime = tmp_path / "runtime"
    runtime.mkdir()
    shutil.copyfile(clean_pack, runtime / "hdt.sqlite")
    app = App(
        Path(__file__).resolve().parents[1] / "data", runtime, tmp_path / "policies"
    )
    manager = Principal("manager", "operations_manager")
    stamp = "2026-10-17T08:00:00"

    def ask(message):
        return app.assistant_ask(
            {"message": message, "language": "ar", "as_of": stamp}, manager
        )

    def count():
        with closing(sqlite3.connect(runtime / "hdt.sqlite")) as db:
            return db.execute("SELECT count(*) FROM simulation_runs").fetchone()[0]

    first = count()
    assert ask("إزيك يا مساعد؟")["intent"] == "greeting"
    assert ask("طب قولي الطوارئ عليها ضغط ولا لأ؟")["unit"] == "ER"
    assert "ER ×1.5" in ask("طيب لو المرضى زادوا 50% هيحصل إيه؟")["answer"]
    assert "ER ×2" in ask("What happens if ER demand doubles?")["answer"]
    comparison = ask("Can you compare two scenarios?")["answer"]
    assert "ER ×2" in comparison and "ER ×1.5" in comparison
    assert "ER ×0.8" in ask("What if ER demand falls by 20%?")["answer"]
    assert ask("What if WARD demand changes?")["intent"] == "what_if"
    assert "WARD ×1.25" in ask("25%")["answer"]
    assert not ask("لو زاد طلب الداخلي 10% أو 20%؟")["evidence"]
    assert not ask("لو زاد طلب الطوارئ والعناية ٣٠٪؟")["evidence"]
    assert "ER ×1.3 خلال 2" in ask("لو زاد طلب الطوارئ ٣٠٪ لمدة يومين")["answer"]
    assert "ER ×1.2 خلال 2" in ask("طب لو ٢٠٪؟")["answer"]
    assert "WARD ×1.2 خلال يوم واحد" in ask("لو زاد طلب الداخلي 20% لمدة يوم واحد؟")["answer"]
    assert "2" in ask("لو زودنا ممرضين في العناية؟")["answer"]
    arrivals = ask("What if ER arrivals increase by 30%?")["answer"]
    assert "وافدي الطوارئ" in arrivals and "لم تتم معايرة" in arrivals
    assert "وافدي الطوارئ" in ask("طب لو ٢٠٪؟")["answer"]
    absent = ask("لو غاب ٢٥٪ من أطباء العناية؟")
    assert absent["intent"] == "staff_absence" and "25٪" in absent["answer"]
    assert "غير معلوم" in absent["answer"] and absent["evidence"]
    assert not ask("What if 125% of ER nurses are absent?")["evidence"]
    assert count() == first and app.store.revision == 0 and not app.store.records
    req = {"unit": "WARD", "as_of": stamp, "multiplier": 1.5}
    p = app.simulate(req)
    with pytest.raises(ApiError, match="Run preview again"):
        app.run({**req, "seed": 3, "simulation_id": p["simulation_id"]}, manager)

    # A simulator selection supersedes earlier chat scenarios, including the same date.
    for policy in [{"unit":"WARD","value":8}, {"unit":"ER","value":4}, {"unit":"ER","approve":True}]:
        app.set_policy(policy, manager)
    chosen = app.simulate(req)
    def follow(question, beds, time=stamp):
        return app.assistant_ask({"message": question, "language":"en", "as_of":time,
            "simulation_id": chosen["simulation_id"], "selected_beds":beds}, manager)
    second = follow("What would we gain from this transfer?", 2)
    assert "90.4" in second["answer"] and "509.3" in second["answer"]
    assert "179.7" not in second["answer"] and "388.1" not in second["answer"]
    assert second["evidence"][0]["table"] == "simulator preview"
    zero = follow("What if we don't move any beds?", 2)
    assert "remaining shortage 9" in zero["answer"] and "90.4" not in zero["answer"]
    assert "remaining shortage 9" in follow("What about the shortage?", 2)["answer"]
    assert "remaining shortage 9" in follow("What would we gain from this transfer?", 0)["answer"]
    assert "No simulation result" in follow("What if we transfer 5 beds?", 2)["answer"]
    assert not follow("What did we gain from this transfer?", 2, "2026-10-14T08:00:00")["evidence"]
    with pytest.raises(ApiError):
        follow("What would we gain from this transfer?", False)
    app.set_policy({"unit":"WARD","value":5}, manager)
    stale = follow("What did we gain from this transfer?", 2)
    assert "Run the preview again" in stale["answer"] and not stale["evidence"]
    assert not app.store.records
