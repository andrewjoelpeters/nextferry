"""Test whether publicly observed ferry headways improve 15-minute fill risk."""

import argparse
import json
import sqlite3
from bisect import bisect_left
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time
from itertools import pairwise
from pathlib import Path

import numpy as np
from sklearn.base import clone

from backend.replay import PT
from scripts.benchmark_delay_aware_fill_risk import (
    RISK_LIMIT,
    fit,
    fit_timing,
    read,
    summarize,
    vessel_report_sets,
    vessels_by_receipt,
)

TRAIN_END = date(2025, 12, 29)
WINTER_START = date(2026, 1, 5)
SUMMER_START = date(2026, 6, 19)
LOOKBACK = 120 * 60
UNKNOWN = (float("nan"), float("nan"))


def headway_at(slot, issue, polls, receipts):
    """Use only earlier receipts and require two agreeing underway polls."""
    if issue is None:
        return UNKNOWN
    a, b, target = slot
    previous = defaultdict(lambda: defaultdict(list))
    ambiguous = set()
    for stamp in receipts[
        bisect_left(receipts, issue - LOOKBACK) : bisect_left(receipts, issue)
    ]:
        for vessel, reports in polls[stamp].items():
            for origin, destination, scheduled, active, docked, _, left in reports:
                if (
                    not active
                    or (origin, destination) != (a, b)
                    or scheduled is None
                    or scheduled >= target
                ):
                    continue
                if len(reports) > 1:
                    ambiguous.add(scheduled)
                if (
                    docked == 0
                    and left is not None
                    and scheduled - 300 <= left <= stamp
                ):
                    previous[scheduled][vessel, left].append(stamp)
    last_slot = max(previous.keys() | ambiguous, default=None)
    if last_slot is None or last_slot in ambiguous or len(previous[last_slot]) != 1:
        return UNKNOWN
    scheduled = last_slot
    reports = previous[scheduled]
    (_, left), observed = next(iter(reports.items()))
    if (
        not issue - LOOKBACK <= left < issue
        or not any(0 < after - before <= 420 for before, after in pairwise(observed))
        or any(
            clock >= left
            for other, claims in previous.items()
            if other != scheduled
            for _, clock in claims
        )
    ):
        return UNKNOWN
    return (issue - left) / 60, (left - scheduled) / 60


def enriched(path, freeze, timing):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        polls = vessel_report_sets(db)
    receipts = sorted(polls)
    return [
        (row, headway_at(row.slot, row.issue, polls, receipts))
        for row in read(path, freeze, timing)
    ]


def paired_brier(examples, original, revised):
    by_day = defaultdict(lambda: np.zeros(2))
    for row, before, after in zip(examples, original, revised, strict=True):
        label = row.demand[-1]
        if label is not None:
            by_day[row.demand[0]] += (1, (after - label) ** 2 - (before - label) ** 2)
    if not by_day:
        return {"days": 0}
    days = np.array([by_day[day] for day in sorted(by_day)])
    samples = np.random.default_rng(803).integers(0, len(days), (2000, len(days)))
    weights, losses = days[samples].sum(axis=1).T
    return dict(
        days=len(days),
        candidate_minus_baseline=round(float(days[:, 1].sum() / days[:, 0].sum()), 6),
        interval_95=[
            round(float(x), 6) for x in np.quantile(losses / weights, (0.025, 0.975))
        ],
    )


def call_outcomes(examples, indexes):
    labels = {True: "reported_zero", False: "observed_open", None: "unresolved"}
    return dict(Counter(labels[examples[index].demand[-1]] for index in indexes))


def evaluate(rows, baseline, candidate):
    if not rows:
        raise ValueError("Holdout has no eligible positive outlooks")
    examples = [row for row, _ in rows]
    features = [row.space + row.vessel_context for row in examples]
    original = baseline.predict_proba(features)[:, 1]
    revised = candidate.predict_proba(
        [base + extra for base, (_, extra) in zip(features, rows, strict=True)]
    )[:, 1]
    directions = defaultdict(list)
    for index, row in enumerate(examples):
        if row.widened == "space":
            directions[row.slot[:2]].append(index)
    saved_calls, matched_calls = set(), set()
    for group in directions.values():
        room = [index for index in group if original[index] <= RISK_LIMIT]
        saved_calls.update(room)
        ranked = sorted(
            group, key=lambda i: (revised[i], examples[i].slot, examples[i].vessel)
        )
        matched_calls.update(ranked[: len(room)])
    revised_calls = {
        index
        for group in directions.values()
        for index in group
        if revised[index] <= RISK_LIMIT
    }
    long_gaps = [index for index, (_, (age, _)) in enumerate(rows) if age >= 60]
    return dict(
        assignments=len(rows),
        resolved=sum(row.demand[-1] is not None for row in examples),
        headway_available=sum(age >= 0 for _, (age, _) in rows),
        reported_zero=sum(row.demand[-1] is True for row in examples),
        paired_brier=paired_brier(examples, original, revised),
        at_least_60_minutes_since_departure=dict(
            assignments=len(long_gaps),
            resolved=sum(examples[index].demand[-1] is not None for index in long_gaps),
            paired_brier=paired_brier(
                [examples[index] for index in long_gaps],
                original[long_gaps],
                revised[long_gaps],
            ),
        ),
        calls_changed_at_matched_room_count=dict(
            baseline_only=call_outcomes(examples, saved_calls - matched_calls),
            headway_only=call_outcomes(examples, matched_calls - saved_calls),
        ),
        baseline=summarize(examples, original, saved_calls),
        with_headway_at_matched_room_count=summarize(examples, revised, matched_calls),
        with_headway_at_fixed_threshold=summarize(examples, revised, revised_calls),
    )


def compare(seasonal, summer):
    clock = datetime.combine(TRAIN_END, time(3), PT).timestamp()
    with closing(
        sqlite3.connect(seasonal.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        timing = fit_timing(vessels_by_receipt(db), clock)
    winter = enriched(seasonal, WINTER_START, timing)
    train = [
        (row, extra)
        for row, extra in winter
        if row.demand[0] < TRAIN_END and row.demand[-1] is not None
    ]
    _, (_, baseline), training = fit([row for row, _ in train], TRAIN_END)
    candidate = clone(baseline).fit(
        [row.space + row.vessel_context + extra for row, extra in train],
        [row.demand[-1] for row, _ in train],
    )
    return dict(
        training=training,
        winter=evaluate(
            [(row, extra) for row, extra in winter if row.demand[0] >= WINTER_START],
            baseline,
            candidate,
        ),
        summer=evaluate(
            [
                (row, extra)
                for row, extra in enriched(summer, SUMMER_START, timing)
                if row.demand[0] >= SUMMER_START
            ],
            baseline,
            candidate,
        ),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seasonal", type=Path)
    parser.add_argument("summer", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.seasonal, args.summer), indent=2))


if __name__ == "__main__":
    main()
