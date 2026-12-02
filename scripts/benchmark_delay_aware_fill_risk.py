"""Test whether live vessel context improves 15-minute drive-on fill risk."""

import argparse
import json
import sqlite3
from bisect import bisect_left
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from itertools import groupby
from pathlib import Path
from statistics import mean, median, quantiles
from typing import NamedTuple

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier

from backend.config import TRACKED_DIRECTIONS
from backend.delay_fill_shadow import (
    PHASES,
    VERSION,
    route_for,
    space_features,
    tree_probability,
    vessel_phase,
)
from backend.fill_risk_shadow import probabilities
from backend.replay import PT
from scripts.benchmark_demand_history import examples, fit_counts
from scripts.benchmark_room_horizon import FORECAST_WINDOW

MODELS = ("calendar", "space_trend", "space_and_vessel")
RISK_LIMIT = 0.05


class Example(NamedTuple):
    demand: tuple
    slot: tuple
    vessel: str
    widened: str
    space: tuple
    vessel_context: tuple


def epoch(value):
    if value:
        clock = datetime.fromisoformat(value)
        if clock.utcoffset() is not None:
            return clock.timestamp()
    return None


def vessels_by_receipt(db):
    reports = defaultdict(lambda: defaultdict(set))
    for receipt, vessel, a, b, schedule, active, dock, eta, left in db.execute("""
        SELECT collected_at, vessel_name, departing_terminal_id, arriving_terminal_id,
               scheduled_departure, in_service, at_dock, eta, left_dock
        FROM vessel_snapshots
    """):
        if (stamp := epoch(receipt)) is not None:
            reports[stamp][vessel].add(
                (a, b, epoch(schedule), active, dock, epoch(eta), epoch(left))
            )
    return {
        stamp: {
            name: next(iter(rows)) for name, rows in ships.items() if len(rows) == 1
        }
        for stamp, ships in reports.items()
    }


def fit_timing(polls, before):
    """Estimate route duration and turnaround without later position receipts."""
    crossings = defaultdict(list)
    departures = defaultdict(set)
    arrivals = {}
    last_receipt, last_poll = None, {}
    for stamp in sorted(polls):
        if stamp >= before:
            break
        poll = polls[stamp]
        for vessel, (a, b, slot, active, dock, _, left) in poll.items():
            if not active or (a, b) not in TRACKED_DIRECTIONS or slot is None:
                continue
            key = vessel, a, b, slot
            if not dock:
                if left is not None and slot - 300 <= left <= stamp:
                    departures[key].add(left)
                continue
            if vessel not in last_poll or stamp - last_receipt > 420:
                continue
            pa, pb, previous, was_active, was_docked, _, started = last_poll[vessel]
            if (
                (pa, pb) != (b, a)
                or not was_active
                or was_docked
                or previous is None
                or not 0 < slot - previous <= 5400
                or started is None
                or not previous - 300 <= started <= last_receipt
            ):
                continue
            # Bound the first observed arrival by the adjacent fleet receipts.
            arrive = (last_receipt + stamp) / 2
            crossing = arrive - started
            if 5 * 60 <= crossing <= 90 * 60 and key not in arrivals:
                arrivals[key] = (arrive, stamp)
                crossings[route_for(a, b)].append(crossing)
        last_receipt, last_poll = stamp, poll

    dwell = defaultdict(list)
    for (vessel, a, b, slot), (arrive, seen_docked) in arrivals.items():
        clocks = departures[vessel, a, b, slot]
        if len(clocks) == 1:
            left = next(iter(clocks))
            if seen_docked < left <= arrive + 120 * 60:
                dwell[route_for(a, b)].append(left - arrive)
    result = {}
    for route in ("sea-bi", "ed-king"):
        if len(crossings[route]) < 40 or len(dwell[route]) < 40:
            raise ValueError(f"Insufficient pre-embargo route timing for {route}")
        result[route] = dict(
            crossing_seconds=median(crossings[route]),
            crossing_samples=len(crossings[route]),
            fast_turn_seconds=quantiles(dwell[route], n=10, method="inclusive")[0],
            turn_samples=len(dwell[route]),
        )
    return result


def vessel_context(polls, receipts, slot, vessel, issue, timing):
    index = bisect_left(receipts, issue) - 1
    if index < 0:
        return 0, None
    received = receipts[index]
    return vessel_phase(slot, issue, received, polls[received].get(vessel), timing)


def read(path, test_start, timing):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        polls = vessels_by_receipt(db)
        receipts = sorted(polls)
        for row in examples(
            db,
            15,
            test_start,
            include_issue=True,
            room_window_seconds=FORECAST_WINDOW,
            include_context=True,
            strict_receipts=True,
        ):
            (
                day,
                a,
                bucket,
                weekend,
                period,
                trend,
                carryover,
                label,
                issue,
                widened,
                context,
            ) = row
            b, scheduled, vessel, fraction, evidence = context
            slot = a, b, scheduled
            key = a, bucket, weekend, period
            space = space_features(key, fraction, issue, scheduled, carryover, evidence)
            yield Example(
                (day, a, bucket, weekend, period, trend, carryover, label),
                slot,
                vessel,
                widened,
                space,
                vessel_context(polls, receipts, slot, vessel, issue, timing),
            )


def fit(rows, train_end):
    train = [
        row for row in rows if row.demand[0] < train_end and row.demand[-1] is not None
    ]
    y = [row.demand[-1] for row in train]
    if len(set(y)) != 2:
        raise ValueError("Training must contain resolved open and full outcomes")
    models = [
        HistGradientBoostingClassifier(
            max_iter=150,
            max_leaf_nodes=7,
            max_depth=3,
            min_samples_leaf=40,
            l2_regularization=5,
            random_state=803,
        )
        for _ in range(2)
    ]
    models[0].fit([row.space for row in train], y)
    models[1].fit([row.space + row.vessel_context for row in train], y)
    calendar = fit_counts((row.demand for row in train), train_end)
    return calendar, models, Counter(resolved=len(train), reported_zero=sum(y))


def summarize(rows, forecasts, call_indexes):
    evaluated = [i for i, row in enumerate(rows) if row.demand[-1] is not None]
    resolved_calls = [i for i in call_indexes if rows[i].demand[-1] is not None]
    return dict(
        brier=round(
            mean((forecasts[i] - rows[i].demand[-1]) ** 2 for i in evaluated), 6
        )
        if evaluated
        else None,
        room_calls=len(call_indexes),
        resolved_room_calls=len(resolved_calls),
        false_room=sum(rows[i].demand[-1] for i in resolved_calls),
        known_open_without_room=sum(
            rows[i].demand[-1] is False and i not in call_indexes for i in evaluated
        ),
    )


def score(rows, calendar, models):
    if not rows:
        raise ValueError("Holdout has no eligible positive outlooks")
    probabilities_by_model = {
        "calendar": [
            probabilities(calendar, row.demand[1:5], row.demand[6])[1] for row in rows
        ],
        "space_trend": models[0].predict_proba([row.space for row in rows])[:, 1],
        "space_and_vessel": models[1].predict_proba(
            [row.space + row.vessel_context for row in rows]
        )[:, 1],
    }
    choices = defaultdict(list)
    for i, row in enumerate(rows):
        if row.widened == "space":
            choices[row.slot[:2]].append(i)
    baseline = probabilities_by_model["calendar"]
    budgets = {
        direction: sum(baseline[i] <= RISK_LIMIT for i in indexes)
        for direction, indexes in choices.items()
    }
    results = {}
    for name in MODELS:
        p = probabilities_by_model[name]
        matched = set()
        for direction, indexes in choices.items():
            ranked = sorted(indexes, key=lambda i: (p[i], rows[i].slot, rows[i].vessel))
            matched.update(ranked[: budgets[direction]])
        fixed = {
            i for indexes in choices.values() for i in indexes if p[i] <= RISK_LIMIT
        }
        results[name] = dict(
            matched=summarize(rows, p, matched),
            fixed=summarize(rows, p, fixed),
            matched_by_direction={
                f"{a}-{b}": summarize(
                    [rows[i] for i in group],
                    [p[i] for i in group],
                    {j for j, index in enumerate(group) if index in matched},
                )
                for (a, b), iterator in groupby(
                    sorted(range(len(rows)), key=lambda i: rows[i].slot[:2]),
                    key=lambda i: rows[i].slot[:2],
                )
                if (group := list(iterator))
            },
        )
    phases = Counter(PHASES[row.vessel_context[0]] for row in rows)
    day_losses = defaultdict(lambda: np.zeros(4))
    for i, row in enumerate(rows):
        label = row.demand[-1]
        if label is not None:
            day_losses[row.demand[0]] += [
                1,
                *((probabilities_by_model[name][i] - label) ** 2 for name in MODELS),
            ]
    return dict(
        assignments=len(rows),
        resolved=sum(row.demand[-1] is not None for row in rows),
        phases=phases,
        paired_brier=paired_day_comparison(day_losses),
        results=results,
    )


def paired_day_comparison(day_losses):
    if not day_losses:
        return {"days": 0}
    days = np.array([day_losses[day] for day in sorted(day_losses)])
    boot = np.random.default_rng(803).integers(0, len(days), size=(2000, len(days)))
    losses = days[boot].sum(axis=1)
    aggregate = days.sum(axis=0)
    result = {"days": len(days)}
    for column, name in enumerate(MODELS[:-1], start=1):
        gain = (losses[:, column] - losses[:, -1]) / losses[:, 0]
        result[f"vessel_vs_{name}"] = dict(
            mean=round(float((aggregate[column] - aggregate[-1]) / aggregate[0]), 6),
            interval_95=[round(float(x), 6) for x in np.quantile(gain, (0.025, 0.975))],
            winning_days=int(np.sum(days[:, column] > days[:, -1])),
        )
    return result


def export_artifact(path, calendar, models, timing, train_end, training, rows):
    def model_data(model):
        if any(any(tree.nodes["is_categorical"]) for (tree,) in model._predictors):
            raise ValueError("The frozen scorer supports numerical tree splits only")
        return dict(
            base=float(model._baseline_prediction[0, 0]),
            trees=[
                [
                    [float(node["value"])]
                    if node["is_leaf"]
                    else [
                        int(node["feature_idx"]),
                        float(node["num_threshold"]),
                        int(node["left"]),
                        int(node["right"]),
                        bool(node["missing_go_to_left"]),
                    ]
                    for node in tree.nodes
                ]
                for (tree,) in model._predictors
            ],
        )

    artifact = dict(
        version=VERSION,
        train_end=train_end.isoformat(),
        training=dict(training),
        timing=timing,
        calendar=[
            [list(key), *value]
            for key, value in sorted(calendar.items(), key=lambda item: repr(item[0]))
        ],
    )
    for name, model, vectors in (
        ("space_trend", models[0], [r.space for r in rows]),
        ("space_and_vessel", models[1], [r.space + r.vessel_context for r in rows]),
    ):
        data = model_data(model)
        target = model.predict_proba(vectors)[:, 1]
        deployed = [tree_probability(data, vector) for vector in vectors]
        np.testing.assert_allclose(deployed, target, atol=1e-12, rtol=0)
        artifact[name] = data
    with path.open("x") as output:
        json.dump(artifact, output, separators=(",", ":"), allow_nan=False)
        output.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seasonal", type=Path)
    parser.add_argument("--holdout", type=Path, required=True)
    parser.add_argument(
        "--test-start", type=date.fromisoformat, default=date(2026, 1, 5)
    )
    parser.add_argument(
        "--holdout-start", type=date.fromisoformat, default=date(2026, 6, 19)
    )
    parser.add_argument(
        "--export", type=Path, help="Verify and write the frozen shadow model"
    )
    args = parser.parse_args()
    if args.holdout_start < args.test_start:
        parser.error("--holdout-start must not precede --test-start")
    train_end = args.test_start - timedelta(days=7)
    before = datetime.combine(train_end, time(3), PT).timestamp()
    with closing(
        sqlite3.connect(args.seasonal.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        timing = fit_timing(vessels_by_receipt(db), before)
    rows = list(read(args.seasonal, args.test_start, timing))
    calendar, models, training = fit(rows, train_end)
    winter = [row for row in rows if row.demand[0] >= args.test_start]
    summer = [
        row
        for row in read(args.holdout, args.holdout_start, timing)
        if row.demand[0] >= args.holdout_start
    ]
    if args.export:
        export_artifact(
            args.export, calendar, models, timing, train_end, training, rows + summer
        )
    print(
        json.dumps(
            dict(
                training=training,
                route_timing=timing,
                winter=score(winter, calendar, models),
                summer=score(summer, calendar, models),
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
