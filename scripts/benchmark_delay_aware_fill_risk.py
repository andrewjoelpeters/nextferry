"""Test whether live vessel context improves 15-minute drive-on fill risk."""

import argparse
import json
import sqlite3
from bisect import bisect_left
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
from itertools import groupby
from pathlib import Path
from statistics import mean
from typing import NamedTuple

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier

from backend.config import CROSSING_TIME_MINUTES
from backend.fill_risk_shadow import probabilities
from backend.next_sailings import _TURNAROUND_FLOOR
from scripts.benchmark_demand_history import examples, fit_counts
from scripts.benchmark_room_horizon import FORECAST_WINDOW

MODELS = ("calendar", "space_trend", "space_and_vessel")
RISK_LIMIT = 0.05
PHASES = (
    "unknown",
    "target_dock",
    "opposite_dock",
    "inbound_eta",
    "inbound_typical_crossing",
)


class Example(NamedTuple):
    demand: tuple
    slot: tuple
    vessel: str
    widened: str
    space: tuple
    vessel_context: tuple


def vessels_by_receipt(db):
    polls = {}
    rows = db.execute("""
        SELECT unixepoch(collected_at), vessel_name, departing_terminal_id,
               arriving_terminal_id, unixepoch(scheduled_departure),
               in_service, at_dock, unixepoch(eta), unixepoch(left_dock)
        FROM vessel_snapshots WHERE unixepoch(collected_at) IS NOT NULL
        ORDER BY 1
    """)
    for stamp, group in groupby(rows, key=lambda row: row[0]):
        reports = defaultdict(set)
        for _, name, *reading in group:
            reports[name].add(tuple(reading))
        polls[stamp] = {
            name: next(iter(readings))
            for name, readings in reports.items()
            if len(readings) == 1
        }
    return polls


def vessel_context(polls, receipts, slot, vessel, issue):
    """Use only the preceding fleet receipt and preserve unknown assignments."""
    index = bisect_left(receipts, issue) - 1
    unknown = (0, np.nan)
    if index < 0 or issue - receipts[index] > 360:
        return unknown
    poll = polls[receipts[index]].get(vessel)
    if not poll:
        return unknown
    a, b, scheduled = slot
    origin, destination, previous, active, docked, eta, left_dock = poll
    if not active:
        return unknown
    if (origin, destination, previous) == slot and docked:
        return 1, 0.0
    if (
        (origin, destination) != (b, a)
        or not previous
        or not 0 < scheduled - previous <= 5400
    ):
        return unknown
    route = "sea-bi" if {a, b} == {3, 7} else "ed-king"
    crossing = CROSSING_TIME_MINUTES[route] * 60
    turn = _TURNAROUND_FLOOR[route] * 60
    if docked:
        phase, ready = 2, max(issue, previous) + crossing + turn
    elif left_dock and left_dock <= issue:
        if eta and eta > left_dock and issue <= eta <= issue + crossing + 900:
            phase, ready = 3, eta + turn
        else:
            phase, ready = 4, max(issue, left_dock + crossing) + turn
    else:
        return unknown
    return phase, max(0.0, ready - scheduled) / 60


def read(path, test_start):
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
            space = (
                a,
                fraction,
                weekend,
                period,
                {"unknown": 0, "positive": 1, "zero": 2}[carryover],
                (scheduled - issue) / 60,
                evidence.get("readings", 0),
                evidence.get("spaces_per_minute", np.nan),
            )
            yield Example(
                (day, a, bucket, weekend, period, trend, carryover, label),
                slot,
                vessel,
                widened,
                space,
                vessel_context(polls, receipts, slot, vessel, issue),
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
    args = parser.parse_args()
    if args.holdout_start < args.test_start:
        parser.error("--holdout-start must not precede --test-start")
    rows = list(read(args.seasonal, args.test_start))
    calendar, models, training = fit(rows, args.test_start - timedelta(days=7))
    winter = [row for row in rows if row.demand[0] >= args.test_start]
    summer = [
        row
        for row in read(args.holdout, args.holdout_start)
        if row.demand[0] >= args.holdout_start
    ]
    print(
        json.dumps(
            dict(
                training=training,
                winter=score(winter, calendar, models),
                summer=score(summer, calendar, models),
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
