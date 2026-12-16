"""Compare public capacity and calendar signals on a later block of service weeks."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from itertools import groupby
from pathlib import Path

from backend.drive_on import forecast_with_evidence, outcome
from backend.drive_on_evaluation import PAIRS
from backend.inbound_dwell import zoned_epoch_sql
from backend.replay import PT


def examples(db, lead, test_start, *, strict_receipts=False, include_history=False):
    # Reconstruct training labels using only evidence received before testing.
    freeze = int(datetime.combine(test_start, datetime.min.time(), PT).timestamp())

    def seconds(column):
        return zoned_epoch_sql(column) if strict_receipts else f"unixepoch({column})"

    receipt_clock = "julianday" if strict_receipts else "unixepoch"
    events = defaultdict(set)
    for origin, dest, scheduled, vessel, actual, receipt in db.execute(f"""
        SELECT departing_terminal_id, arriving_terminal_id, {seconds("scheduled_departure")},
               vessel_name, {seconds("left_dock")}, {seconds("collected_at")}
        FROM vessel_snapshots WHERE in_service AND NOT at_dock
          AND {receipt_clock}(left_dock) <= {receipt_clock}(collected_at)
          AND scheduled_departure IS NOT NULL
        """):
        if strict_receipts and None in (scheduled, actual, receipt):
            continue
        if scheduled >= freeze or receipt < freeze:
            events[origin, dest, scheduled, vessel].add(actual)
    records = db.execute(f"""SELECT departing_terminal_id,arriving_terminal_id,
        {seconds("departure_time")},{seconds("collected_at")},vessel_name,drive_up_space_count,max_space_count
        FROM sailing_space_snapshots WHERE {seconds("collected_at")} IS NOT NULL
        ORDER BY 1,2,3,4""")
    for (a, b, scheduled), group in groupby(records, key=lambda r: r[:3]):
        if scheduled is None or (a, b) not in PAIRS:
            continue
        cutoff = scheduled - lead * 60
        frames = [
            (stamp, set(r[4:] for r in rows))
            for stamp, rows in groupby(group, key=lambda r: r[3])
        ]
        past = [
            (t, rows)
            for t, rows in frames
            if t < cutoff or (not strict_receipts and t == cutoff)
        ]
        if not past:
            continue
        stamp, rows = past[-1]
        if cutoff - stamp > 360 or len(rows) != 1:
            continue
        vessel, spaces, capacity = next(iter(rows))
        if not vessel or spaces is None or not capacity or not 0 < spaces <= capacity:
            continue
        actuals = events[a, b, scheduled, vessel]
        actual = next(iter(actuals)) if len(actuals) == 1 else None
        points = []
        for t, readings in past:
            if len(readings) == 1:
                v, n, c = next(iter(readings))
                if v == vessel and c == capacity and n is not None and 0 <= n <= c:
                    points.append((t, n))
                    continue
            points.clear()
        trend, _, evidence = forecast_with_evidence(points, stamp, scheduled)
        label = None
        boundary_uncertain = strict_receipts and any(
            t in (cutoff, actual) for t, _ in frames
        )
        if (
            actual
            and actual > cutoff
            and (scheduled >= freeze or actual < freeze)
            and not boundary_uncertain
        ):
            future = []
            missing_count = False
            for t, rows in frames:
                if not cutoff < t <= actual:
                    continue
                if len(rows) != 1:
                    break
                v, n, c = next(iter(rows))
                if v != vessel or (c is not None and c != capacity):
                    break
                if c is None or n is None or not 0 <= n <= c:
                    missing_count = True
                    continue
                future.append((t, n))
            else:
                # Start at last observed positive to enforce continuous coverage for open labels.
                label, _ = outcome(future, stamp, actual)
                if label is False and missing_count:
                    label = None
        local = datetime.fromtimestamp(scheduled, PT)
        day = (local - timedelta(hours=3)).date()
        row = (
            day,
            a,
            min(9, 10 * spaces // capacity),
            day.weekday() >= 5,
            local.hour // 3,
            trend,
            label,
        )
        yield (*row, (points, stamp, scheduled, evidence)) if include_history else row


def benchmark(rows, test_start, test_rows=None):
    # A full service week between historical examples and test predictions.
    train_end = test_start - timedelta(days=7)
    counts = defaultdict(Counter)
    sums = Counter()
    totals = Counter(available=0, resolved=0, reported_zero=0)
    weeks = defaultdict(Counter)
    calibration = defaultdict(Counter)
    ordered = sorted(rows, key=lambda r: r[0])
    if test_rows is not None:
        ordered = [r for r in ordered if r[0] < train_end] + sorted(
            (r for r in test_rows if r[0] >= test_start), key=lambda r: r[0]
        )
    for day, origin, room, weekend, period, trend, label in ordered:
        keys = ((), (origin,), (origin, room), (origin, room, weekend, period))
        trend_key = (origin, trend)
        if day < train_end and label is not None:
            for key in (*keys, trend_key):
                counts[key][label] += 1
        elif day >= test_start:
            totals["available"] += 1
            if label is None:
                continue
            totals["resolved"] += 1
            totals["reported_zero"] += int(label)

            def smoothed(key, prior):
                bucket = counts[key]
                return (bucket[True] + 20 * prior) / (bucket.total() + 20)

            overall = smoothed((), 0.5)
            direction = smoothed((origin,), overall)
            capacity = smoothed((origin, room), direction)
            probability = smoothed((origin, room, weekend, period), capacity)
            rates = dict(
                overall=overall,
                direction=direction,
                capacity=capacity,
                calendar=probability,
                trend=smoothed(trend_key, direction),
            )
            for name, predicted in rates.items():
                sums[name] += (predicted - label) ** 2
            band = calibration[min(4, int(5 * probability))]
            band["n"] += 1
            band["forecast_sum"] += probability
            band["observed"] += int(label)
            week = weeks[day - timedelta(days=day.weekday())]
            week["gain"] += (capacity - label) ** 2 - (probability - label) ** 2
            week["n"] += 1
    if not counts[()].total():
        raise ValueError("No resolved training labels before the embargo")
    return dict(
        training_labels=counts[()].total(),
        **totals,
        brier={k: round(v / totals["resolved"], 5) for k, v in sums.items()},
        calendar_winning_weeks=sum(w["gain"] > 0 for w in weeks.values()),
        scored_weeks=len(weeks),
        calibration=[
            dict(
                lower=k / 5,
                n=v["n"],
                forecast=round(v["forecast_sum"] / v["n"], 3),
                observed=round(v["observed"] / v["n"], 3),
            )
            for k, v in sorted(calibration.items())
        ],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument(
        "--test-start", type=date.fromisoformat, default=date(2026, 1, 5)
    )
    parser.add_argument(
        "--test-index",
        type=Path,
        help="Score this separate archive with the same pre-cutoff training labels",
    )
    args = parser.parse_args()
    with closing(
        sqlite3.connect(args.index.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        for lead in (5, 15, 30):
            train = list(examples(db, lead, args.test_start))
            test = None
            if args.test_index:
                with closing(
                    sqlite3.connect(
                        args.test_index.resolve().as_uri() + "?mode=ro", uri=True
                    )
                ) as external:
                    test = list(examples(external, lead, args.test_start))
            print(
                json.dumps(dict(lead=lead, **benchmark(train, args.test_start, test)))
            )
