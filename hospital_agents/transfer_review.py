"""Operational review of capacity-feasible bed transfers before recommendation."""
from dataclasses import replace

from .contracts import PoolAdjustment, ceil_exact


def preferred_quantity(options):
    """Conservative partial order on paired changes, with no unit weights."""
    if len(options) < 2 or any(
        v[k] is None for option in options for v in option["units"].values()
        for k in ("wait", "queue", "shortage_after")
    ):
        return None

    def dominates(left, right):
        strict = False
        for unit, a in left["units"].items():
            b = right["units"][unit]
            if a["shortage_after"] > b["shortage_after"]:
                return False
            strict |= a["shortage_after"] < b["shortage_after"]
            for key in ("wait", "queue"):
                x, y = a[key], b[key]
                if x["delta"] > y["delta"] or x["p90"] > y["p10"]:
                    return False
                strict |= x["p90"] < y["p10"]
        return strict

    return next((a["beds"] for a in options if all(
        a is b or dominates(a, b) for b in options)), None)


def review_transfers(adapter, inputs, resolution, arbitrator):
    transfers = [p for p in resolution.accepted if any(
        isinstance(a, PoolAdjustment) and a.pool.endswith(":beds") and a.delta < 0
        for a in p.actions)]
    if not transfers:
        return None
    review = {"proposal_ids": [p.id for p in transfers], "recommended_beds": None, "options": [],
              "summary": {"en": "No transfer recommended. Comparable operational effects are unavailable for all affected units or interventions.",
                          "ar": "لا توجد توصية بالنقل. لا تتوفر محاكاة قابلة للمقارنة لكل الأقسام أو التدخلات المتأثرة."}}
    review["selected_actions"] = [{"pool": a.pool, "delta": a.delta} for p in transfers
                                  for a in p.actions if isinstance(a, PoolAdjustment) and a.pool.endswith(":beds")]
    review["review_quantity"] = sum(-a["delta"] for a in review["selected_actions"] if a["delta"]<0)
    proposal = transfers[0]
    if len(transfers) != 1 or len(proposal.actions) != 2:
        return review
    if not all(isinstance(a, PoolAdjustment) for a in proposal.actions):
        return review
    donor, recipient = sorted(proposal.actions, key=lambda a: a.delta)
    if donor.delta != -recipient.delta or {donor.pool, recipient.pool} != {"ER:beds", "WARD:beds"}:
        return review
    pools = inputs.twin.pools
    donor_unit, receiver_unit = donor.pool.split(":")[0], recipient.pool.split(":")[0]
    review.update(donor=donor_unit, receiver=receiver_unit, review_quantity=recipient.delta)
    other = tuple(p for p in resolution.accepted if p != proposal)
    compound = adapter.scenario.interventions or any(
        isinstance(a, PoolAdjustment) or hasattr(a, "booking_id") for p in other for a in p.actions)
    for quantity in range(recipient.delta + 1):
        actions = (replace(donor, delta=-quantity), replace(recipient, delta=quantity))
        if quantity and arbitrator.resolve(inputs.twin, inputs.policies, (*other, replace(proposal, actions=actions))).rejected:
            continue
        units = {}
        for action in actions:
            unit = action.pool.split(":")[0]
            model = adapter.model if unit == "ER" else adapter.ward
            capacity = pools[action.pool].total
            demand = inputs.forecast.peak(f"{action.pool}:demand", arbitrator.settings.forecast_stat)
            shortage = None if demand is None else max(0, ceil_exact(demand) - capacity - action.delta)
            before = None if demand is None else max(0, ceil_exact(demand) - capacity)
            metrics = None
            if model and not compound and model.ready(inputs.twin.as_of):
                base = model.nominal + capacity - model.twin.beds_total[unit]
                scale = adapter.scenario.demand_multiplier if adapter.scenario.unit == unit else 1.0
                metrics = model.compare(inputs.twin.as_of, adapter.scenario.horizon, scale,
                                        adapter.scenario.seed, base, base + action.delta)
            units[unit] = {"capacity_before":capacity, "capacity_after":capacity + action.delta,
                           "shortage_before": before, "shortage_after": shortage,
                           "metrics": metrics,
                           "wait": metrics["wait_min"] if metrics else None,
                           "queue": metrics["peak_bed_queue"] if metrics else None}
        worsening = [u for u, v in units.items() if any(v[k] and v[k]["delta"] > 0 for k in ("wait", "queue"))]
        improving = [u for u, v in units.items() if any(v[k] and v[k]["delta"] < 0 for k in ("wait", "queue"))]
        review["options"].append({"beds": quantity, "units": units, "worsening": worsening, "improving": improving})
    preferred = preferred_quantity(review["options"])
    review["recommended_beds"] = preferred
    if preferred is not None:
        review["summary"] = {
            "en": f"Exploratory preference: {preferred} beds transferred. This option improves at least one outcome and compares favorably on both units' waiting time, queues and shortage across the tested alternatives. The modeled effect has no clinical validation.",
            "ar": f"الخيار المفضل في المحاكاة هو نقل {preferred} أسرّة. يحسّن هذا الخيار نتيجة واحدة على الأقل مع مراعاة الانتظار والطوابير والعجز في القسمين مقارنة بكل البدائل المختبرة. الأثر المتوقع لم يُتحقق منه سريريًا."}
    elif any(o["worsening"] and o["improving"] for o in review["options"]):
        review["summary"] = {
            "en": "No transfer recommended. The replay projects a benefit in one unit and longer waits or queues in another. No validated hospital priority weighs these outcomes. Zero beds is the comparison baseline.",
            "ar": "لا توجد توصية بالنقل. تتوقع المحاكاة تحسّنًا في قسم وزيادة الانتظار أو الطابور في قسم آخر. لا تتوفر أولوية معتمدة للمستشفى لترجيح الأثرين. خيار صفر أسرّة هو خط المقارنة."}
    elif review["options"] and all(v["wait"] for o in review["options"] for v in o["units"].values()):
        review["summary"] = {
            "en": "No reliable transfer recommendation. No option demonstrates a clear advantage across waits, queues and shortages in both units. Historical checks cover baseline bed access. The transfer effect has no independent validation.",
            "ar": "لا تتوفر توصية موثوقة بالنقل. يغطي التحقق التاريخي انتظار السرير عند السعة الأصلية. أثر تحويل الأسرّة بين الأقسام لم يُتحقق منه بصورة مستقلة."}
    return review


def option_text(review, quantity, lang):
    """Describe only the requested alternative, from the stored paired results."""
    option = next((o for o in review["options"] if o["beds"] == quantity), None)
    arabic = lang == "ar"
    if not option:
        return (f"لا توجد نتيجة محاكاة لنقل {quantity} أسرّة ضمن هذه المقارنة." if arabic else
                f"No simulation result is available for a transfer of {quantity} beds in this comparison.")
    choice = {0: "بدون نقل", 1: "نقل سرير واحد", 2: "نقل سريرين"}.get(quantity, f"نقل {quantity} أسرّة")
    lines = [f"خيار {choice}" if arabic else f"Transfer option · {quantity} {'bed' if quantity == 1 else 'beds'}"]
    for unit, row in option["units"].items():
        name = {"ER": "الطوارئ", "WARD": "القسم الداخلي"}.get(unit, unit) if arabic else unit
        metrics = []
        for key, label in (("wait", "انتظار السرير بالدقائق" if arabic else "bed wait (min)"),
                           ("queue", "ذروة الطابور" if arabic else "peak queue")):
            metric = row.get(key)
            if metric:
                before, after = f"{metric['before']:.1f}", f"{metric['after']:.1f}"
                if not quantity:
                    metrics.append(f"{label} {after}")
                elif arabic:
                    metrics.append(f"{label} من {before} إلى {after}")
                else:
                    metrics.append(f"{label} {before} → {after}")
        if row.get("shortage_before") is not None and row.get("shortage_after") is not None:
            before, after = row["shortage_before"], row["shortage_after"]
            if before != after:
                metrics.append(f"العجز من {before} إلى {after}" if arabic else f"shortage {before} → {after}")
            elif unit == review["receiver"] or after:
                metrics.append(f"العجز المتبقي {after}" if arabic else f"remaining shortage {after}")
        if metrics:
            lines.append(name + " · " + ("، " if arabic else ", ").join(metrics))
    if option.get("worsening"):
        names = {"ER": "الطوارئ", "WARD": "القسم الداخلي"}
        units = "، ".join(names.get(u,u) for u in option["worsening"]) if arabic else ", ".join(option["worsening"])
        lines.append(f"الانتظار أو الطابور بيزيد في {units}." if arabic else f"Longer wait or queue in {units}.")
    return "\n".join(lines)


def comparison_text(review, lang):
    """Read the saved option metrics without rerunning a scenario."""
    arabic = lang == "ar"
    title = ("متوسط انتظار السرير بالدقائق لكل خيار" if arabic else "Mean bed wait in minutes for each option")
    lines = [review["summary"][lang]]
    if review["options"]:
        lines.append(title)
    for option in review["options"]:
        count = option["beds"]
        noun = ("سرير" if count == 1 else "أسرّة") if arabic else ("bed" if count == 1 else "beds")
        waits = [f"{unit} {v['wait']['after']:.1f}" if v["wait"] else f"{unit} —"
                 for unit, v in option["units"].items()]
        shortage = option["units"][review["receiver"]]["shortage_after"]
        label = "العجز المتبقي" if arabic else "remaining shortage"
        lines.append(f"{count} {noun} · " + " / ".join(waits) + f" · {label} {shortage if shortage is not None else '—'}")
    if review["options"]:
        lines.append("تقديرات استكشافية. تفاصيل الطوابير ونطاقات التغير في المعاينة." if arabic else
                     "Exploratory estimates. The preview shows queues and the range of paired changes.")
    return "\n".join(lines)
