"""Fit on pre-embargo polls and compare departure errors on later service dates."""

import argparse
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import datetime
from itertools import groupby
from pathlib import Path
from statistics import mean, quantiles

from backend.inbound_dwell import features, zoned_epoch_sql
from backend.next_sailings import _TURNAROUND_FLOOR
from backend.replay import PT

TRAIN_END = int(datetime(2025, 12, 29, 3, tzinfo=PT).timestamp())
TEST_START = int(datetime(2026, 1, 5, 3, tzinfo=PT).timestamp())


def observations(
    db, *, label_before=None, epoch_sql=zoned_epoch_sql, strict_identity=False
):
    db.execute(f"""CREATE TEMP VIEW IF NOT EXISTS inbound_observations AS
        SELECT vessel_id AS vessel,route_abbrev AS route,departing_terminal_id AS a,
               arriving_terminal_id AS b,at_dock AS dock,
               {epoch_sql("scheduled_departure")} AS scheduled,
               {epoch_sql("eta")} AS eta,{epoch_sql("left_dock")} AS left_at,
               {epoch_sql("collected_at")} AS received
        FROM vessel_snapshots WHERE in_service""")
    labels = defaultdict(set)
    owners = defaultdict(set)
    aliases = defaultdict(set)
    for vessel, a, b, scheduled, left, received in db.execute("""
        SELECT vessel,a,b,scheduled,left_at,received FROM inbound_observations
        WHERE NOT dock AND scheduled IS NOT NULL AND received IS NOT NULL"""):
        if label_before is not None:
            if received >= label_before:
                continue
        elif scheduled < TRAIN_END <= received:
            continue
        slot = a, b, scheduled
        if strict_identity:
            owners[slot].add(vessel)
        if left is not None and left <= received:
            labels[vessel, *slot].add(left)
            if strict_identity:
                aliases[vessel, left].add(slot)
    conflicting_slots = {slot for slot, vessels in owners.items() if len(vessels) > 1}
    for slots in aliases.values():
        if len(slots) > 1:
            conflicting_slots.update(slots)
    latest = {}
    ordered = db.execute(
        "SELECT * FROM inbound_observations WHERE received IS NOT NULL ORDER BY received"
    )
    for received, polls in groupby(ordered, key=lambda row: row[-1]):
        pending = {}
        for vessel, route, a, b, dock, scheduled, eta, left, _ in polls:
            if not dock:
                # A tie at SQLite second precision has no unique latest observation.
                pending[vessel] = (
                    None if vessel in pending else (a, b, scheduled, left, received)
                )
                continue
            if route not in _TURNAROUND_FLOOR or not scheduled or scheduled >= received:
                continue
            if eta and eta <= received < eta + 60 * _TURNAROUND_FLOOR[route]:
                continue
            band = features(a, b, scheduled, received, latest.get(vessel))
            actual = labels[vessel, a, b, scheduled]
            clock = scheduled + ((received - scheduled) // 60) * 60
            yield (
                route,
                (vessel, a, b, scheduled),
                received,
                clock,
                band,
                next(iter(actual))
                if len(actual) == 1 and (a, b, scheduled) not in conflicting_slots
                else None,
            )
        latest.update(pending)


def fit(rows, *, guard_late_calls=False):
    groups = defaultdict(list)
    for route, trip, received, clock, band, actual in rows:
        if band and actual and max(received, actual, trip[-1]) < TRAIN_END:
            _, age, delay = band
            for key in ((route,), (route, age), (route, age, delay)):
                groups[key].append((actual - clock) / 60)

    def offset(key):
        values = sorted(groups[key])
        if len(values) < 40:
            if len(key) == 1:
                raise ValueError("Insufficient route history")
            return offset(key[:-1])
        if guard_late_calls:
            # Clock errors already over two minutes late do not cross the threshold again.
            allowed = [
                minutes
                for minutes in range(9)
                if not any(
                    -remaining <= 2 < minutes - remaining for remaining in values
                )
            ]
            return min(
                allowed, key=lambda minutes: sum(abs(minutes - r) for r in values)
            )
        return min(8, max(0, round(values[(len(values) - 1) // 3])))

    return {
        r: [[offset((r, a, d)) for d in range(5)] for a in range(6)]
        for r in _TURNAROUND_FLOOR
    }


def evaluate(rows, offsets, guarded=None):
    results = []
    for route in _TURNAROUND_FLOOR:
        eligible = [r for r in rows if r[0] == route and r[1][-1] >= TEST_START]
        paired = [r for r in eligible if r[4] and r[5] is not None]
        models = ["clock", "fixed", "inbound"]
        if guarded is not None:
            models.extend(["one_minute", "guarded"])
        for model in models:
            errors = []
            for _, _, _, clock, (_, age, delay), actual in paired:
                choices = {
                    "clock": 0,
                    "fixed": 2 if route == "sea-bi" else 5,
                    "inbound": offsets[route][age][delay],
                }
                if guarded is not None:
                    choices.update(one_minute=1, guarded=guarded[route][age][delay])
                extra = choices[model]
                errors.append((clock - actual) / 60 + extra)
            results.append(
                dict(
                    route=route,
                    model=model,
                    eligible=len(eligible),
                    with_inbound=sum(bool(r[4]) for r in eligible),
                    paired=len(paired),
                    sailings=len({r[1] for r in paired}),
                    mae=round(mean(map(abs, errors)), 2) if errors else None,
                    late_over_10=sum(e > 10 for e in errors),
                    late_over_2=sum(e > 2 for e in errors),
                    early_over_10=sum(e < -10 for e in errors),
                )
            )
    return results


def first_paired(rows):
    first = {}
    for row in rows:  # observations() yields rows in receipt order.
        if row[4] and row[5] is not None:
            first.setdefault((row[0], row[1]), row)
    return first.values()


def departure_windows(training, test):
    """Evaluate nominal 80% windows on one matched forecast per sailing."""
    groups = defaultdict(list)
    for route, trip, received, clock, (_, age, delay), actual in first_paired(training):
        if max(trip[-1], received, actual) < TRAIN_END:
            for key in [(route,), (route, age), (route, age, delay)]:
                groups[key].append((actual - clock) / 60)
    windows = {}
    for key, residuals in groups.items():
        if len(residuals) >= 40:
            deciles = quantiles(residuals, n=10, method="inclusive")
            windows[key] = (deciles[0], deciles[-1])

    results = defaultdict(list)
    for route, trip, _, clock, (_, age, delay), actual in first_paired(test):
        if trip[-1] < TEST_START:
            continue
        if (route,) not in windows:
            raise ValueError("Insufficient route history for a departure window")
        inbound = next(
            k for k in [(route, age, delay), (route, age), (route,)] if k in windows
        )
        remaining = (actual - clock) / 60
        for model, key in [("route", (route,)), ("inbound", inbound)]:
            lo, hi = windows[key]
            width = hi - lo
            score = width + 10 * max(lo - remaining, remaining - hi, 0)
            results[route, model].append((width, remaining < lo, remaining > hi, score))
    summary = []
    for (route, model), rows in sorted(results.items()):
        widths, early, late, scores = zip(*rows, strict=True)
        summary.append(
            dict(
                route=route,
                model=model,
                sailings=len(rows),
                before=sum(early),
                after=sum(late),
                coverage=round(1 - (sum(early) + sum(late)) / len(rows), 4),
                mean_width=round(mean(widths), 2),
                interval_score=round(mean(scores), 2),
            )
        )
    return summary


def load(path, *, label_before=None):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return list(observations(db, label_before=label_before))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("training_index", type=Path)
    parser.add_argument("--test-index", type=Path)
    parser.add_argument(
        "--tradeoff",
        action="store_true",
        help="Compare one minute and a fit constrained by training late calls",
    )
    args = parser.parse_args()
    training = load(args.training_index)
    offsets = fit(training)
    guarded = fit(training, guard_late_calls=True) if args.tradeoff else None
    test = load(args.test_index) if args.test_index else training
    report = dict(offsets=offsets, results=evaluate(test, offsets, guarded))
    if guarded is not None:
        report["guarded_offsets"] = guarded
        report["first_paired_poll_per_sailing"] = evaluate(
            first_paired(test), offsets, guarded
        )
        report["departure_windows"] = departure_windows(training, test)
    print(json.dumps(report))
