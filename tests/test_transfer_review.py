from hospital_agents.transfer_review import preferred_quantity


def option(count, er_wait, ward_wait, remaining):
    def unit(change, shortage):
        metric = {"delta": change, "p10": change, "p90": change}
        return {"wait": metric.copy(), "queue": metric.copy(), "shortage_after": shortage}
    return {"beds": count, "units": {"ER": unit(er_wait, 0), "WARD": unit(ward_wait, remaining)}}


def test_relative_outcomes_determine_preference():
    baseline = option(0, 0, 0, 3)
    improvement = option(1, 0, -2, 2)
    tradeoff = option(2, 1, -3, 1)
    assert preferred_quantity([baseline, improvement]) == 1
    assert preferred_quantity([baseline, improvement, tradeoff]) is None
    improvement["units"]["ER"]["wait"]["p90"] = 1
    assert preferred_quantity([baseline, improvement]) is None
    improvement["units"]["WARD"]["wait"] = None
    assert preferred_quantity([baseline, improvement]) is None
