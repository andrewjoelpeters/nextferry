"""Compare public capacity and calendar signals on a later block of service weeks."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict, deque
from contextlib import closing
from datetime import date, datetime, timedelta
from itertools import groupby
from pathlib import Path

from backend.drive_on import forecast, forecast_with_evidence, outcome
from backend.drive_on_evaluation import PAIRS
from backend.fill_risk_shadow import VERSION, features, probabilities
from backend.inbound_dwell import zoned_epoch_sql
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


def examples(
    db,
    lead,
    test_start,
    *,
    include_issue=False,
    room_window_seconds=None,
    include_context=False,
    strict_receipts=False,
):
    # Reconstruct training labels using only evidence received before testing.
    freeze = int(datetime.combine(test_start, datetime.min.time(), PT).timestamp())

    def seconds(column):
        return zoned_epoch_sql(column) if strict_receipts else f"unixepoch({column})"

    if strict_receipts:
        left_before_receipt = "julianday(left_dock) <= julianday(collected_at)"
    else:
        left_before_receipt = "unixepoch(left_dock) <= unixepoch(collected_at)"
    events = defaultdict(set)
    for origin, dest, scheduled, vessel, actual, receipt in db.execute(f"""
        SELECT departing_terminal_id, arriving_terminal_id, {seconds("scheduled_departure")},
               vessel_name, {seconds("left_dock")}, {seconds("collected_at")}
        FROM vessel_snapshots WHERE in_service AND NOT at_dock AND {left_before_receipt}
            AND {seconds("scheduled_departure")} IS NOT NULL
            AND {seconds("left_dock")} IS NOT NULL AND {seconds("collected_at")} IS NOT NULL
        """):
        if scheduled >= freeze or receipt < freeze:
            events[origin, dest, scheduled, vessel].add(actual)
    records = db.execute(f"""
        SELECT departing_terminal_id, arriving_terminal_id, {seconds("departure_time")},
               {seconds("collected_at")}, vessel_name, drive_up_space_count, max_space_count
        FROM sailing_space_snapshots WHERE {seconds("collected_at")} IS NOT NULL
        ORDER BY 1,2,3,4
    """)
    previous = defaultdict(deque)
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
        issue = past[-1][0] if past else cutoff
        preceding = previous[a, b]
        while preceding and preceding[0][0] < cutoff - 90 * 60 - 360:
            preceding.popleft()
        last_visible = next(
            (
                slot
                for slot in reversed(preceding)
                if slot[0] < issue and slot[1][0][0] <= issue
            ),
            None,
        )
        carryover = previous_space(last_visible, issue)
        preceding.append((scheduled, frames))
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
        day, key = features(a, scheduled, spaces, capacity)
        row = (day, *key, trend, carryover, label)
        if include_issue:
            row = (*row, issue)
        if room_window_seconds is not None:
            widened, _, evidence = forecast_with_evidence(
                points, stamp, scheduled, room_window_seconds=room_window_seconds
            )
            row = (*row, widened)
        if include_context:
            if room_window_seconds is None:
                _, _, evidence = forecast_with_evidence(points, stamp, scheduled)
            row = (*row, (b, scheduled, vessel, spaces / capacity, evidence))
        yield row


def fit_counts(rows, train_end):
    counts = defaultdict(Counter)
    for day, origin, room, weekend, period, trend, carryover, label in rows:
        if day >= train_end or label is None:
            continue
        calendar = (origin, room, weekend, period)
        for key in (
            (),
            calendar[:1],
            calendar[:2],
            calendar,
            (origin, trend),
            (*calendar, carryover),
        ):
            counts[key][label] += 1
    return {key: (values[True], values.total()) for key, values in counts.items()}


def benchmark(rows, test_start, test_rows=None):
    # A full service week between historical examples and test predictions.
    train_end = test_start - timedelta(days=7)
    if test_rows is None:
        rows = list(rows)
    counts = fit_counts(rows, train_end)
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
    for day, origin, room, weekend, period, trend, carryover, label in (
        rows if test_rows is None else test_rows
    ):
        if day >= test_start:
            totals["available"] += 1

            def smoothed(key, prior):
                zero, total = counts.get(key, (0, 0))
                return (zero + 20 * prior) / (total + 20)

            overall = smoothed((), 0.5)
            direction = smoothed((origin,), overall)
            capacity = smoothed((origin, room), direction)
            probability, conditioned = probabilities(
                counts, (origin, room, weekend, period), carryover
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
                trend=smoothed((origin, trend), direction),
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
    if not counts.get(()):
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
        training_labels=counts[()][1],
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
    parser.add_argument(
        "--write-model", type=Path, help="Export the pre-embargo 30-minute model counts"
    )
    args = parser.parse_args()
    with closing(
        sqlite3.connect(args.index.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        for lead in (5, 15, 30):
            train = list(examples(db, lead, args.test_start))
            if lead == 30 and args.write_model:
                end = args.test_start - timedelta(days=7)
                counts = fit_counts(train, end)
                args.write_model.write_text(
                    json.dumps(
                        dict(
                            version=VERSION,
                            train_end=end.isoformat(),
                            counts=[
                                [key, zero, total]
                                for key, (zero, total) in sorted(
                                    counts.items(), key=lambda item: repr(item[0])
                                )
                            ],
                        ),
                        separators=(",", ":"),
                    )
                    + "\n"
                )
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
