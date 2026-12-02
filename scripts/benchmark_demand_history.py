"""Compare public capacity and calendar signals on a later block of service weeks."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict, deque
from contextlib import closing
from datetime import date, datetime, timedelta
from itertools import groupby
from pathlib import Path

from backend.drive_on import forecast, outcome
from backend.drive_on_evaluation import PAIRS
from backend.replay import PT


def previous_space(previous, cutoff):
    if previous is None:
        return "unknown"
    scheduled, frames = previous
    if not 0 < cutoff - scheduled <= 90 * 60:
        return "unknown"
    for stamp, rows in reversed(frames):
        if stamp > cutoff:
            continue
        if cutoff - stamp > 45 * 60 or len(rows) != 1:
            break
        vessel, count, capacity = next(iter(rows))
        if vessel and count is not None and capacity and 0 <= count <= capacity:
            return "zero" if count == 0 else "positive"
        break
    return "unknown"


def examples(db, lead, test_start):
    # Reconstruct training labels using only evidence received before testing.
    freeze = int(datetime.combine(test_start, datetime.min.time(), PT).timestamp())
    events = defaultdict(set)
    for origin, dest, scheduled, vessel, actual, receipt in db.execute("""
        SELECT departing_terminal_id, arriving_terminal_id, unixepoch(scheduled_departure),
               vessel_name, unixepoch(left_dock), unixepoch(collected_at)
        FROM vessel_snapshots WHERE in_service AND NOT at_dock
          AND unixepoch(left_dock) <= unixepoch(collected_at) AND scheduled_departure IS NOT NULL
        """):
        if scheduled >= freeze or receipt < freeze:
            events[origin, dest, scheduled, vessel].add(actual)
    records = db.execute("""SELECT departing_terminal_id,arriving_terminal_id,
        unixepoch(departure_time),unixepoch(collected_at),vessel_name,drive_up_space_count,max_space_count
        FROM sailing_space_snapshots WHERE unixepoch(collected_at) IS NOT NULL ORDER BY 1,2,3,4""")
    previous = defaultdict(deque)
    for (a, b, scheduled), group in groupby(records, key=lambda r: r[:3]):
        if scheduled is None or (a, b) not in PAIRS:
            continue
        cutoff = scheduled - lead * 60
        frames = [
            (stamp, set(r[4:] for r in rows))
            for stamp, rows in groupby(group, key=lambda r: r[3])
        ]
        preceding = previous[a, b]
        while preceding and preceding[0][0] < cutoff - 90 * 60:
            preceding.popleft()
        last_visible = next(
            (
                slot
                for slot in reversed(preceding)
                if slot[0] < cutoff and slot[1][0][0] <= cutoff
            ),
            None,
        )
        carryover = previous_space(last_visible, cutoff)
        preceding.append((scheduled, frames))
        past = [(t, rows) for t, rows in frames if t <= cutoff]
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
        trend, _ = forecast(points, stamp, scheduled)
        label = None
        if actual and actual > cutoff and (scheduled >= freeze or actual < freeze):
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
        yield (
            day,
            a,
            min(9, 10 * spaces // capacity),
            day.weekday() >= 5,
            local.hour // 3,
            trend,
            carryover,
            label,
        )


def benchmark(rows, test_start, test_rows=None):
    # A full service week between historical examples and test predictions.
    train_end = test_start - timedelta(days=7)
    counts = defaultdict(Counter)
    sums = Counter()
    totals = Counter(
        available=0,
        resolved=0,
        reported_zero=0,
        room_calls=0,
        previous_sailing_observed=0,
    )
    warnings = {
        name: Counter(flagged=0, resolved=0, later_zero=0)
        for name in ("calendar", "previous_sailing")
    }
    weeks = defaultdict(Counter)
    calibration = defaultdict(Counter)
    conditioned_calibration = defaultdict(Counter)
    ordered = sorted(rows, key=lambda r: r[0])
    if test_rows is not None:
        ordered = [r for r in ordered if r[0] < train_end] + sorted(
            (r for r in test_rows if r[0] >= test_start), key=lambda r: r[0]
        )
    for day, origin, room, weekend, period, trend, carryover, label in ordered:
        keys = ((), (origin,), (origin, room), (origin, room, weekend, period))
        trend_key = (origin, trend)
        carryover_key = (*keys[-1], carryover)
        if day < train_end and label is not None:
            for key in (*keys, trend_key, carryover_key):
                counts[key][label] += 1
        elif day >= test_start:
            totals["available"] += 1

            def smoothed(key, prior):
                bucket = counts[key]
                return (bucket[True] + 20 * prior) / (bucket.total() + 20)

            overall = smoothed((), 0.5)
            direction = smoothed((origin,), overall)
            capacity = smoothed((origin, room), direction)
            probability = smoothed((origin, room, weekend, period), capacity)
            conditioned = (
                smoothed(carryover_key, probability)
                if carryover != "unknown"
                else probability
            )
            if trend == "space":
                totals["room_calls"] += 1
                for name, risk in [
                    ("calendar", probability),
                    ("previous_sailing", conditioned),
                ]:
                    if risk >= 0.20:
                        warnings[name]["flagged"] += 1
                        if label is not None:
                            warnings[name]["resolved"] += 1
                            warnings[name]["later_zero"] += int(label)
            totals["previous_sailing_observed"] += carryover != "unknown"
            if label is None:
                continue
            totals["resolved"] += 1
            totals["reported_zero"] += int(label)
            rates = dict(
                overall=overall,
                direction=direction,
                capacity=capacity,
                calendar=probability,
                previous_sailing=conditioned,
                trend=smoothed(trend_key, direction),
            )
            for name, predicted in rates.items():
                sums[name] += (predicted - label) ** 2
            for risk, bands in (
                (probability, calibration),
                (conditioned, conditioned_calibration),
            ):
                band = bands[min(4, int(5 * risk))]
                band["n"] += 1
                band["forecast_sum"] += risk
                band["observed"] += int(label)
            week = weeks[day - timedelta(days=day.weekday())]
            week["gain"] += (capacity - label) ** 2 - (probability - label) ** 2
            week["n"] += 1
    if not counts[()].total():
        raise ValueError("No resolved training labels before the embargo")

    def reliability(bands):
        return [
            dict(
                lower=k / 5,
                n=v["n"],
                forecast=round(v["forecast_sum"] / v["n"], 3),
                observed=round(v["observed"] / v["n"], 3),
            )
            for k, v in sorted(bands.items())
        ]

    return dict(
        training_labels=counts[()].total(),
        **totals,
        brier={k: round(v / totals["resolved"], 5) for k, v in sums.items()},
        calendar_winning_weeks=sum(w["gain"] > 0 for w in weeks.values()),
        scored_weeks=len(weeks),
        room_warnings={k: dict(v) for k, v in warnings.items()},
        calibration=reliability(calibration),
        previous_sailing_calibration=reliability(conditioned_calibration),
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
