"""Compare next recorded departures at fixed wall-clock decision times."""

import argparse
import json
import sqlite3
from bisect import bisect_right
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path

from backend.config import TRACKED_DIRECTIONS
from backend.replay import PT
from backend.timetable_coverage import latest_outlook, load_outlooks

STEP = 5 * 60
HORIZON = 4 * 3600
DELAY_BANDS = ((7200, "120m_or_more"), (1800, "30m_to_120m"), (0, "under_30m"))
METRICS = (
    "issued",
    "no_rankable_forecast",
    "ambiguous_order",
    "estimate_before_decision",
    "already_departed",
    "scored",
    "wrong_next_sailing",
    "wrong_next_vessel",
    "late_over_10",
    "early_over_10",
    "absolute_error_seconds",
)


def possible_epochs(value):
    clock = datetime.fromisoformat(value)
    if clock.utcoffset() is not None:
        return {clock.timestamp()}
    # Old collector exports used bare Pacific clocks. At a clock change,
    # keep both possibilities so the event can't make a competing one seem first.
    return {clock.replace(tzinfo=PT, fold=fold).timestamp() for fold in (0, 1)}


def departure_history(db, start, end):
    operations = defaultdict(set)
    choices = defaultdict(set)
    for a, b, scheduled, vessel, actual in db.execute(
        """SELECT departing_terminal_id, arriving_terminal_id,
                  scheduled_departure, vessel_name, actual_departure
           FROM sailing_events
           WHERE unixepoch(actual_departure) BETWEEN ? AND ?
              OR unixepoch(scheduled_departure) BETWEEN ? AND ?""",
        # SQLite interprets bare Pacific text as UTC in the query.
        (
            start - HORIZON - 9 * 3600,
            end + HORIZON,
            start - HORIZON - 9 * 3600,
            end + HORIZON,
        ),
    ):
        if (a, b) not in TRACKED_DIRECTIONS:
            continue
        stamps = possible_epochs(actual)
        for slot in possible_epochs(scheduled):
            operations[a, b, slot].update((vessel, stamp) for stamp in stamps)
            for stamp in stamps:
                if start < stamp <= end + HORIZON:
                    choices[a, b].add((stamp, slot, vessel))
    return operations, {
        direction: sorted(rows, key=lambda row: row[0])
        for direction, rows in choices.items()
    }


def first_forecast(rows, direction):
    active = [
        row
        for row in rows
        if (row["origin"], row["destination"]) == direction
        and row["state"] != "cancelled"
        and row["departure"] is not None
    ]
    if not active:
        return None, "no_rankable_forecast"
    first = min(active, key=lambda row: row["departure"])
    if (
        not first["vessel"]
        or first["availability"] in ("ambiguous", "reassigned")
        or sum(row["departure"] == first["departure"] for row in active) != 1
        or sum(row["scheduled"] == first["scheduled"] for row in active) != 1
    ):
        return None, "ambiguous_order"
    return (first["departure"], first["scheduled"], first["vessel"]), "issued"


def model_counts(forecast, forecast_status, truth, minute, operated):
    counts = Counter()
    counts[forecast_status] += 1
    if forecast is None:
        return counts
    estimate, scheduled, vessel = forecast
    counts["estimate_before_decision"] += estimate < minute
    if len(operated) == 1:
        observed_vessel, stamp = next(iter(operated))
        counts["already_departed"] += observed_vessel == vessel and stamp <= minute
    if truth is not None:
        actual, actual_slot, actual_vessel = truth
        error = estimate - actual
        counts.update(
            scored=1,
            wrong_next_sailing=(scheduled, vessel) != (actual_slot, actual_vessel),
            wrong_next_vessel=vessel != actual_vessel,
            late_over_10=error > 600,
            early_over_10=error < -600,
            absolute_error_seconds=abs(error),
        )
    return counts


def group():
    return dict(
        decisions=0,
        paired_issues=0,
        no_observed_next=0,
        ambiguous_next=0,
        known_next=0,
        shared_scored=0,
        shared_sailings=set(),
        **{
            name: Counter(dict.fromkeys(METRICS, 0))
            for name in (
                "reference",
                "candidate",
                "shared_reference",
                "shared_candidate",
            )
        },
    )


def tally(groups, paired, truth_status, results, sailing):
    for counts in groups:
        counts["decisions"] += 1
        counts[truth_status] += 1
        if not paired:
            continue
        counts["paired_issues"] += 1
        shared = all(model["scored"] for model in results.values())
        counts["shared_scored"] += shared
        if shared:
            counts["shared_sailings"].add(sailing)
        for name, model in results.items():
            counts[name].update(model)
            if shared:
                counts[f"shared_{name}"].update(model)


def service_start(day):
    return int(datetime.combine(day, time(3), PT).timestamp())


def score(reference, candidate, first, last):
    start = service_start(first)
    end = service_start(last + timedelta(days=1))
    groups = {
        label: group()
        for label in (
            "all",
            *(f"{a}-{b}" for a, b in sorted(TRACKED_DIRECTIONS)),
            *(label for _, label in DELAY_BANDS),
            "next_two_within_15m",
        )
    }
    operations, departures = departure_history(reference, start, end)
    daily = {}
    for offset in range((last - first).days + 1):
        day = first + timedelta(days=offset)
        begin, finish = service_start(day), service_start(day + timedelta(days=1))
        archives = {
            "reference": load_outlooks(
                reference, begin, finish, verify_issue_clock=True
            ),
            "candidate": load_outlooks(
                candidate, begin, finish, verify_issue_clock=True
            ),
        }
        issues = {name: list(rows) for name, rows in archives.items()}
        daily[day.isoformat()] = group()
        for direction in sorted(TRACKED_DIRECTIONS):
            choices = departures.get(direction, [])
            actual_times = [item[0] for item in choices]
            for minute in range(begin, finish, STEP):
                index = bisect_right(actual_times, minute)
                truth = None
                status = "no_observed_next"
                buckets = [
                    groups["all"],
                    groups[f"{direction[0]}-{direction[1]}"],
                    daily[day.isoformat()],
                ]
                if index < len(choices) and actual_times[index] - minute <= HORIZON:
                    actual, scheduled, vessel = choices[index]
                    if (
                        not vessel
                        or len(operations[*direction, scheduled]) != 1
                        or actual_times[index : index + 2] == [actual, actual]
                    ):
                        status = "ambiguous_next"
                    else:
                        status = "known_next"
                        truth = actual, scheduled, vessel
                        band = next(
                            label
                            for floor, label in DELAY_BANDS
                            if max(0, actual - scheduled) >= floor
                        )
                        buckets.append(groups[band])
                        if index + 1 < len(choices):
                            following, slot, name = choices[index + 1]
                            if (
                                following - actual <= 900
                                and name
                                and len(operations[*direction, slot]) == 1
                                and actual_times[index + 1 : index + 3]
                                != [following, following]
                            ):
                                buckets.append(groups["next_two_within_15m"])
                issue = latest_outlook(issues["reference"], minute)
                paired = issue is not None and issue == latest_outlook(
                    issues["candidate"], minute
                )
                results = {}
                if paired:
                    for name, frames in archives.items():
                        forecast, forecast_status = first_forecast(
                            frames[issue], direction
                        )
                        operated = (
                            operations.get((*direction, forecast[1]), ())
                            if forecast
                            else ()
                        )
                        results[name] = model_counts(
                            forecast, forecast_status, truth, minute, operated
                        )
                tally(buckets, paired, status, results, (direction, truth))
    for counts in (*groups.values(), *daily.values()):
        counts["shared_sailings"] = len(counts["shared_sailings"])
    return {
        "decision_interval_seconds": STEP,
        "outcome_horizon_seconds": HORIZON,
        "truth": "next_recorded_departure",
        "groups": groups,
        "daily": daily,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--through", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    if args.through < args.start:
        parser.error("--through must be on or after --start")
    with (
        closing(
            sqlite3.connect(args.reference.resolve().as_uri() + "?mode=ro", uri=True)
        ) as reference,
        closing(
            sqlite3.connect(args.candidate.resolve().as_uri() + "?mode=ro", uri=True)
        ) as candidate,
    ):
        reference.execute("BEGIN")
        candidate.execute("BEGIN")
        result = score(reference, candidate, args.start, args.through)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
