"""Paired bed-flow replay for ER and standard inpatient beds. Times are minutes, capacity is staffed-equivalent ER beds.

The cohort is historical bed users. Standard ward arrivals use recorded admission
requests where known and bed starts otherwise. No new patients are routed between
units. Future triage priority, untreated demand and financial effects are unknown.
"""

from __future__ import annotations
from hospital_agents.sql_backend import connect as sql_connect

import hashlib
import heapq
import random
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import datetime, time, timedelta
from functools import cached_property, lru_cache
from statistics import mean, median

from .contracts import ImpactEstimate, PoolAdjustment
from .twin_data import _dt

DAY = 1440
REPLICATES = 24


def percentile(values, q):
    return sorted(values)[round((len(values) - 1) * q)]


class BedFlow:
    def __init__(self, twin, unit="ER"):
        self.twin = twin
        self.unit = unit
        self.compare = lru_cache(maxsize=32)(self.compare)
        self.validation = lru_cache(maxsize=32)(self.validation)

    @cached_property
    def days(self):
        path = getattr(self.twin.t, "path", None)
        if not path:
            return {}
        # Only aggregate results leave the adapter. Do not access names or identifiers.
        with closing(sql_connect(path)) as db:
            db.execute("PRAGMA temp_store=MEMORY")
            ward = self.unit == "WARD"
            request_time = (
                "CASE WHEN v.admit_target_dept='WARD' THEN COALESCE(v.decision_to_admit_time,s.start_time) ELSE s.start_time END"
                if ward
                else "v.arrival_time"
            )
            rows = db.execute(
                f"""SELECT {request_time}, s.start_time, s.end_time,s.bed_ready_time
                FROM bed_stays s JOIN visits v USING(visit_id)
                WHERE s.department_id=? AND s.bed_type=? ORDER BY 1""",
                ("DEP-" + self.unit, "STANDARD" if ward else "ER"),
            )
            days = defaultdict(list)
            for arrival, start, end, ready in rows:
                a, s = _dt(arrival), _dt(start)
                e = _dt(end) if end else None
                if s >= a and (e is None or e > s):
                    days[a.date()].append((a, s, e, _dt(ready) if ready else e))
        return days

    @cached_property
    def nominal(self):
        if self.unit == "ER":
            return self.twin.beds_total["ER"]
        with closing(sql_connect(self.twin.t.path)) as db:
            return db.execute(
                """SELECT count(*) FROM beds b JOIN rooms r USING(room_id)
                WHERE r.department_id='DEP-WARD' AND b.bed_type='STANDARD' AND b.status='AVAILABLE'"""
            ).fetchone()[0]

    def ready(self, origin):
        try:
            return len(self.validation(origin.date())) == 3
        except (OSError, sqlite3.Error, ValueError):
            return False

    def _history(self, origin):
        # Block bootstrap complete days by weekday. Never use a duration until its end is observed.
        blocks = defaultdict(list)
        durations = []
        for offset in range(1, 57):
            d = origin.date() - timedelta(days=offset)
            visits = self.days.get(d, ())
            complete = [
                (a, s, e, r) for a, s, e, r in visits if e and r and max(r, e) <= origin
            ]
            if not complete:
                continue
            midnight = datetime.combine(d, time.min)
            block = []
            for a, s, e, r in complete:
                delay = (s - a).total_seconds() / 60
                duration = (e - s).total_seconds() / 60
                block.append(
                    (
                        (a - midnight).total_seconds() / 60,
                        delay,
                        duration,
                        max(0, (r - e).total_seconds() / 60),
                    )
                )
                durations.append((duration, block[-1][3]))
            blocks[d.weekday()].append(block)
        return blocks, durations

    def _paths(self, origin, days, multiplier, seed):
        blocks, durations = self._history(origin)
        if len(blocks) != 7 or min(map(len, blocks.values())) < 3:
            return
        # Condition residual service on age, without looking up future discharge times.
        ages = [
            (origin - s).total_seconds() / 60
            for day in range(57)
            for a, s, e, _ in self.days.get(origin.date() - timedelta(days=day), ())
            if s <= origin and (e is None or e > origin)
        ]
        remaining = [
            [(duration - age, turn) for duration, turn in durations if duration > age]
            for age in ages
        ]
        # Ongoing turnover is observable, its future completion time is not.
        cleaning_ages = [
            (origin - e).total_seconds() / 60
            for day in range(57)
            for _, _, e, r in self.days.get(origin.date() - timedelta(days=day), ())
            if e and r and e <= origin < r
        ]
        cleaning_left = [
            [turn - age for _, turn in durations if turn > age] for age in cleaning_ages
        ]
        if any(not choices for choices in (*remaining, *cleaning_left)):
            return
        for rep in range(REPLICATES):
            rng = random.Random(seed + rep)
            initial = [rng.choice(choices) for choices in remaining]
            initial.extend((0.0, rng.choice(choices)) for choices in cleaning_left)
            requests = []
            for offset in range(days + 1):
                d = origin.date() + timedelta(days=offset)
                shift = (datetime.combine(d, time.min) - origin).total_seconds() / 60
                block = rng.choice(blocks[d.weekday()])
                for arrival, delay, duration, turnover in block:
                    t = shift + arrival
                    if 0 <= t < days * DAY:
                        for _ in range(
                            int(multiplier) + (rng.random() < multiplier % 1)
                        ):
                            requests.append((t, delay, duration, turnover))
            yield initial, sorted(requests)

    @staticmethod
    def _simulate(capacity, initial, requests, horizon):
        # FCFS among patients ready for a bed; sampled pre-bed delay includes triage
        # and historical congestion. Only incremental bed blocking is modelled.
        free = [stay + turn for stay, turn in initial] + [0.0] * (
            capacity - len(initial)
        )
        heapq.heapify(free)
        daily_occupied = [0.0] * (horizon // DAY)

        def record_stay(start, end):
            first, last = min(start, horizon), min(end, horizon)
            if last <= first:
                return
            for i in range(
                int(first // DAY), min(len(daily_occupied), int(last // DAY) + 1)
            ):
                daily_occupied[i] += min(last, (i + 1) * DAY) - max(first, i * DAY)

        for stay, _ in initial:
            record_stay(0, stay)
        waits, events = [], []
        completed = sum(0 < stay <= horizon for stay, _ in initial)
        for ready, arrival, duration, turnover in sorted(
            (a + d, a, s, r) for a, d, s, r in requests
        ):
            start = max(ready, heapq.heappop(free))
            end = start + duration
            heapq.heappush(free, end + turnover)
            record_stay(start, end)
            completed += end <= horizon
            # Restricted wait counts outstanding requests up to the end of follow-up.
            waits.append(min(start, horizon) - arrival)
            if ready < horizon and start > ready:
                events.extend(((ready, 1), (min(start, horizon), -1)))
        queue = peak = 0
        for _, delta in sorted(events):
            queue += delta
            peak = max(peak, queue)
        return dict(
            arrivals=len(waits),
            wait_min=mean(waits) if waits else 0.0,
            p90_wait_min=percentile(waits, 0.90) if waits else 0.0,
            peak_bed_queue=peak,
            mean_occupied=sum(daily_occupied) / horizon,
            utilization_pct=100 * sum(daily_occupied) / (capacity * horizon),
            **{
                f"occupied_day_{i+1}": value / DAY
                for i, value in enumerate(daily_occupied)
            },
            departures=completed,
        )

    def compare(
        self, origin, days, multiplier, seed, before, after, initial_multiplier=None
    ):
        if min(before, after) < 1:
            return None
        pairs = []
        modified = self._paths(origin, days, multiplier, seed)
        control = (
            self._paths(origin, days, initial_multiplier, seed)
            if initial_multiplier is not None
            else None
        )
        for initial, requests in modified:
            if len(initial) > min(before, after):
                return None
            base_initial, base_requests = (
                next(control) if control else (initial, requests)
            )
            pairs.append(
                (
                    self._simulate(before, base_initial, base_requests, days * DAY),
                    self._simulate(after, initial, requests, days * DAY),
                )
            )
        if not pairs:
            return None
        out = {}
        for key in pairs[0][0]:
            left, right = zip(*[(a[key], b[key]) for a, b in pairs])
            deltas = [b - a for a, b in zip(left, right)]
            out[key] = dict(
                before=round(mean(left), 3),
                after=round(mean(right), 3),
                delta=round(mean(deltas), 3),
                p10=round(percentile(deltas, 0.1), 3),
                p90=round(percentile(deltas, 0.9), 3),
            )
        return out

    def validation(self, cutoff_day):
        # Three disjoint held-out days: weekday, weekend and highest-volume remaining day.
        earlier = [cutoff_day - timedelta(days=i) for i in range(1, 22)]
        observations = {d: self.days[d] for d in earlier if self.days.get(d)}
        weekday = next((d for d in observations if d.weekday() not in (4, 5)), None)
        weekend = next((d for d in observations if d.weekday() in (4, 5)), None)
        rest = [d for d in observations if d not in (weekday, weekend)]
        if not weekday or not weekend or not rest:
            return []
        reports = []
        for d in (weekday, weekend, max(rest, key=lambda d: len(observations[d]))):
            start = datetime.combine(d, time.min)
            end = start + timedelta(days=1)
            cap = self.nominal
            prediction = self.compare(start, 1, 1.0, 0, cap, cap)
            if not prediction:
                continue
            cohort = observations[d]
            waits = [(min(s, end) - a).total_seconds() / 60 for a, s, _, _ in cohort]
            stays = [
                (s, e or end)
                for i in range(57)
                for _, s, e, _ in self.days.get(d - timedelta(days=i), ())
                if s < end and (e is None or e > start)
            ]
            actual = dict(
                arrivals=len(cohort),
                wait_min=mean(waits),
                p90_wait_min=percentile(waits, 0.90),
                mean_occupied=sum(
                    (min(e, end) - max(s, start)).total_seconds() / 86400
                    for s, e in stays
                ),
                departures=sum(
                    start < e <= end
                    for i in range(57)
                    for _, s, e, _ in self.days.get(d - timedelta(days=i), ())
                    if e
                ),
            )
            reports.append(
                dict(
                    day=d.isoformat(),
                    observed=actual,
                    predicted={k: prediction[k]["before"] for k in actual},
                )
            )
        return reports


class ScenarioFlow:
    def __init__(self, model, scenario, ward=None):
        self.model, self.scenario, self.ward = model, scenario, ward

    async def evaluate(self, snapshot, proposals):
        actions = [a for p in proposals for a in p.actions]
        if not actions or any(
            not isinstance(a, PoolAdjustment) or not a.pool.endswith(":beds")
            for a in actions
        ):
            return None
        delta = sum(a.delta for a in actions if a.pool == "ER:beds")
        if not delta or self.scenario.interventions:
            return None
        base = snapshot.pools["ER:beds"].total
        scale = self.scenario.demand_multiplier if self.scenario.unit == "ER" else 1.0
        metrics = self.model.compare(
            snapshot.as_of,
            self.scenario.horizon,
            scale,
            self.scenario.seed,
            base,
            base + delta,
        )
        validation = self.model.validation(snapshot.as_of.date())
        if not metrics or len(validation) != 3:
            return None
        digest = hashlib.sha256(
            str(
                (
                    snapshot.version,
                    base,
                    delta,
                    scale,
                    self.scenario.horizon,
                    self.scenario.seed,
                )
            ).encode()
        ).hexdigest()[:16]
        ward_metrics = None
        ward_delta = sum(a.delta for a in actions if a.pool == "WARD:beds")
        if self.ward and ward_delta:
            ward_before = (
                self.ward.nominal
                + snapshot.pools["WARD:beds"].total
                - self.ward.twin.beds_total["WARD"]
            )
            ward_scale = (
                self.scenario.demand_multiplier if self.scenario.unit == "WARD" else 1.0
            )
            holdouts = self.ward.validation(snapshot.as_of.date())
            if len(holdouts) == 3:
                values = self.ward.compare(
                    snapshot.as_of,
                    self.scenario.horizon,
                    ward_scale,
                    self.scenario.seed,
                    ward_before,
                    ward_before + ward_delta,
                )
                if values:
                    ward_metrics = {
                        "type": "STANDARD",
                        "metrics": values,
                        "holdouts": holdouts,
                    }
        return ImpactEstimate(
            "er-flow-" + digest,
            self.scenario.seed,
            waiting_minutes_saved=-metrics["wait_min"]["delta"],
            continuity_gain=None,
            cost_saved_egp=None,
            revenue_protected_egp=None,
            flow={
                "unit": "ER",
                "scope": "arrival_to_er_bed",
                "days": self.scenario.horizon,
                "replicates": REPLICATES,
                "metrics": metrics,
                "holdouts": validation,
                "ward_standard": ward_metrics,
            },
        )
