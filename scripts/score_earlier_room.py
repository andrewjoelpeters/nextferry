"""Score the additive 15-minute room candidate on exact saved collector outlooks."""

import argparse
import json
import sqlite3
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from itertools import pairwise
from pathlib import Path

from backend.config import TRACKED_DIRECTIONS
from backend.drive_on import VERSION, forecast_with_evidence
from backend.fill_risk_shadow import features, probabilities
from backend.replay import PT
from scripts.benchmark_room_horizon import FORECAST_WINDOW, MODEL_VERSION
from scripts.score_fill_risk_shadow import (
    MAX_ISSUE_AGE,
    observed_fill,
    recorded_departures,
    saved_outlooks,
)

LEAD = 15 * 60
RISK_LIMIT = 0.05
MODEL_PATH = Path(__file__).with_name("earlier_room_model.json")
POLICIES = ("published", "unguarded_additions", "guarded_additions", "guarded_policy")
COUNTS = (
    "observed_slots",
    "no_recent_outlook",
    "no_eligible_published_row",
    "eligible",
    "resolved",
    "departed_by_cutoff",
    "incomplete_trace",
    "previous_slot_known",
    "published_known_open_left_out",
    "guarded_policy_known_open_left_out",
    *(
        f"{name}_{metric}"
        for name in POLICIES
        for metric in ("calls", "resolved", "later_zero")
    ),
)


def read_model(day):
    artifact = json.loads(MODEL_PATH.read_text())
    if artifact["version"] != MODEL_VERSION or day < date.fromisoformat(
        artifact["first_evaluation_day"]
    ):
        raise ValueError("Unsupported earlier-room model or evaluation date")
    return {tuple(key): (zero, total) for key, zero, total in artifact["counts"]}


def positive_outlook(row):
    remaining, capacity = row["remaining"], row["capacity"]
    return bool(
        row["availability"] == "reported"
        and row["state"] != "cancelled"
        and row["vessel"]
        and remaining is not None
        and capacity
        and 0 < remaining <= capacity
    )


def earlier_room(row, issue):
    """Verify the retained points cover the exact loading segment used at issue."""
    evidence = row.get("evidence") or {}
    reason = evidence.get("reason")
    if row["state"] == "unknown" and not reason:
        return "incomplete_trace"
    if reason != "outside_room_forecast_window":
        return "no_extension"
    first = evidence.get("first_observed")
    if (
        first is None
        or row["observed"] != issue
        or evidence.get("departure") != row["departure"]
    ):
        return "incomplete_trace"
    points = [point for point in row.get("points", ()) if point[0] >= first]
    if (
        not points
        or len(points) != evidence.get("readings")
        or points[0][0] != first
        or points[-1][0] != issue
        or points[-1][1] != row["remaining"]
        or evidence.get("last_observed") != issue
        or any(later[0] <= earlier[0] for earlier, later in pairwise(points))
    ):
        return "incomplete_trace"
    state, _, reconstructed = forecast_with_evidence(points, issue, row["departure"])
    if state != row["state"] or reconstructed != evidence:
        return "incomplete_trace"
    extension, _, _ = forecast_with_evidence(
        points, issue, row["departure"], room_window_seconds=FORECAST_WINDOW
    )
    return "new_room" if extension == "space" else "no_extension"


def previous_at(by_slot, schedules, direction, issue):
    """Use the last visible earlier slot, with no fallback from an invalid latest row."""
    for scheduled in reversed(schedules[: bisect_left(schedules, issue)]):
        if issue - scheduled > 90 * 60:
            break
        samples = by_slot[(*direction, scheduled)]
        times = list(samples)
        i = bisect_right(times, issue)
        if not i:
            continue
        receipt = times[i - 1]
        rows = samples[receipt]
        if issue - receipt > 45 * 60 or len(rows) != 1:
            break
        row = rows[0]
        remaining, capacity = row["remaining"], row["capacity"]
        if (
            row.get("observed") == receipt
            and row["availability"] == "reported"
            and row["state"] != "cancelled"
            and row["vessel"]
            and remaining is not None
            and capacity
            and 0 <= remaining <= capacity
        ):
            return "zero" if remaining == 0 else "positive"
        break
    return "unknown"


def room_candidate(row, issue, counts, previous):
    extension = earlier_room(row, issue)
    if extension != "new_room":
        return extension, None
    _, key = features(
        row["origin"], row["scheduled"], row["remaining"], row["capacity"]
    )
    _, risk = probabilities(counts, key, previous)
    return extension, risk


def score(db, day, counts):
    boundary = datetime.combine(day, time(3), PT)
    start = int(boundary.timestamp())
    end = int((boundary + timedelta(days=1)).timestamp())
    lookback = start - LEAD - MAX_ISSUE_AGE - 90 * 60
    # Outlooks can contain prospective slots at most three hours in advance.
    by_slot, publications = saved_outlooks(
        db, lookback, end, lookback - 3 * 3600, verify_issue_clock=True
    )
    schedules = defaultdict(list)
    slots = []
    for origin, destination, scheduled in sorted(by_slot):
        schedules[origin, destination].append(scheduled)
        if start <= scheduled < end:
            slots.append((origin, destination, scheduled))
    actuals = recorded_departures(db, slots, start, end)
    groups = {
        name: Counter(dict.fromkeys(COUNTS, 0))
        for name in (
            "all",
            *(
                f"{origin}-{destination}"
                for origin, destination in sorted(TRACKED_DIRECTIONS)
            ),
        )
    }

    for slot in slots:
        origin, destination, scheduled = slot
        direction = origin, destination
        counters = (groups["all"], groups[f"{origin}-{destination}"])
        for tally in counters:
            tally["observed_slots"] += 1
        cutoff = scheduled - LEAD
        i = bisect_right(publications, cutoff)
        if not i or cutoff - publications[i - 1] > MAX_ISSUE_AGE:
            for tally in counters:
                tally["no_recent_outlook"] += 1
            continue
        issue = publications[i - 1]
        rows = by_slot[slot].get(issue, [])
        if (
            len(rows) != 1
            or not positive_outlook(rows[0])
            or rows[0].get("version") != VERSION
        ):
            for tally in counters:
                tally["no_eligible_published_row"] += 1
            continue
        row = rows[0]
        capacity, vessel = row["capacity"], row["vessel"]
        departure_candidates = actuals.get((*slot, vessel), set())
        actual = (
            next(iter(departure_candidates)) if len(departure_candidates) == 1 else None
        )
        already_departed = actual is not None and actual <= cutoff
        label = (
            None
            if already_departed
            else observed_fill(
                by_slot[slot], publications, issue, actual, vessel, capacity
            )
        )
        previous = previous_at(by_slot, schedules[direction], direction, issue)
        extension, risk = room_candidate(row, issue, counts, previous)
        current = row["state"] == "space"
        widened = extension == "new_room"
        guarded = risk is not None and risk <= RISK_LIMIT
        for tally in counters:
            tally["eligible"] += 1
            tally["resolved"] += label is not None
            tally["departed_by_cutoff"] += already_departed
            tally["incomplete_trace"] += extension == "incomplete_trace"
            tally["previous_slot_known"] += previous != "unknown"
            for name, call in (
                ("published", current),
                ("unguarded_additions", widened),
                ("guarded_additions", guarded),
                ("guarded_policy", current or guarded),
            ):
                tally[f"{name}_calls"] += call
                tally[f"{name}_resolved"] += call and label is not None
                tally[f"{name}_later_zero"] += call and label is True
                if name in ("published", "guarded_policy"):
                    tally[f"{name}_known_open_left_out"] += not call and label is False
    return groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("history", type=Path)
    parser.add_argument("--day", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    with closing(
        sqlite3.connect(args.history.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("BEGIN")
        result = score(db, args.day, read_model(args.day))
    print(
        json.dumps(
            {
                "day": args.day.isoformat(),
                "model": MODEL_VERSION,
                "risk_limit": RISK_LIMIT,
                "cohorts": result,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
