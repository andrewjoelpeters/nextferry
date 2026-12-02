"""Score paired drive-on risks from complete saved outlooks for one service day."""

import argparse
import json
import sqlite3
import zlib
from bisect import bisect_right
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

from backend.config import TRACKED_DIRECTIONS
from backend.drive_on import outcome
from backend.fill_risk_shadow import (
    LEAD_SECONDS,
    VERSION,
    features,
    frozen_counts,
    probabilities,
)
from backend.replay import PT

MAX_ISSUE_AGE = 360


def recorded_departures(db, slots, start, end):
    outcomes = defaultdict(set)
    local_slots = defaultdict(list)
    for origin, destination, scheduled in slots:
        wall = datetime.fromtimestamp(scheduled, PT).replace(tzinfo=None)
        local_slots[origin, destination, wall].append(scheduled)
    for origin, destination, scheduled, vessel, actual in db.execute(
        """SELECT departing_terminal_id, arriving_terminal_id,
                  scheduled_departure, vessel_name, actual_departure
           FROM sailing_events
           WHERE unixepoch(scheduled_departure) BETWEEN ? AND ?""",
        (start - 9 * 3600, end + 9 * 3600),
    ):
        scheduled = datetime.fromisoformat(scheduled)
        if scheduled.utcoffset() is None:
            for stamp in local_slots[origin, destination, scheduled]:
                outcomes[origin, destination, stamp, vessel].add(None)
            continue
        key = origin, destination, int(scheduled.timestamp())
        if key in slots:
            actual = datetime.fromisoformat(actual)
            outcomes[*key, vessel].add(
                int(actual.timestamp()) if actual.utcoffset() is not None else None
            )
    return outcomes


def observed_fill(reports, publications, issue, actual, vessel, capacity):
    if actual is None or actual <= issue:
        return None
    future = []
    missing = False
    for stamp in publications[
        bisect_right(publications, issue) : bisect_right(publications, actual)
    ]:
        rows = reports.get(stamp)
        if not rows:
            missing = True
            continue
        if len(rows) != 1:
            return None
        row = rows[0]
        if (
            row["vessel"] != vessel
            or row["state"] == "cancelled"
            or row["availability"] in ("ambiguous", "reassigned")
            or row["capacity"] not in (None, capacity)
        ):
            return None
        remaining = row["remaining"]
        if (
            remaining is None
            or row["capacity"] is None
            or row["availability"] != "reported"
        ):
            missing = True
        elif 0 <= remaining <= capacity:
            future.append((stamp, remaining))
        else:
            missing = True
    filled, _ = outcome(future, issue, actual)
    return None if filled is False and missing else filled


def saved_outlooks(db, start, end, scan_start, *, verify_issue_clock=False):
    by_slot = defaultdict(lambda: defaultdict(list))
    publications = []
    for stamp, payload in db.execute(
        """SELECT observed, payload FROM drive_on_replays
           WHERE artifact='outlook' AND observed>=? ORDER BY observed""",
        (scan_start,),
    ):
        outlook = json.loads(zlib.decompress(payload))
        if verify_issue_clock and stamp < end and outlook.get("now") != stamp:
            raise ValueError(
                f"Outlook payload clock differs from its issue key at {stamp}"
            )
        publications.append(stamp)
        for row in outlook["sailings"]:
            key = row["origin"], row["destination"], row["scheduled"]
            if key[:2] in TRACKED_DIRECTIONS and start <= key[2] < end:
                by_slot[key][stamp].append(row)

    return by_slot, publications


def score(db, day):
    start = datetime(day.year, day.month, day.day, 3, tzinfo=PT)
    end = int((start + timedelta(days=1)).timestamp())
    start = int(start.timestamp())
    by_slot, publications = saved_outlooks(
        db, start, end, start - LEAD_SECONDS - MAX_ISSUE_AGE
    )

    pairs = {
        (a, b, schedule, vessel, stamp): (baseline, candidate, preceding)
        for a, b, schedule, vessel, stamp, baseline, candidate, preceding in db.execute(
            """SELECT origin,destination,scheduled,vessel,observed,baseline,candidate,preceding
               FROM fill_risk_shadow WHERE version=? AND scheduled>=? AND scheduled<?""",
            (VERSION, start, end),
        )
    }
    slots = set(by_slot) | {key[:3] for key in pairs}
    actuals = recorded_departures(db, slots, start, end)
    counts = {
        direction: Counter(
            dict.fromkeys(
                (
                    "slots",
                    "no_recent_outlook",
                    "absent_from_outlook",
                    "ineligible",
                    "no_matching_pair",
                    "departed_by_cutoff",
                    "paired",
                    "preceding_observed",
                    "unresolved",
                    "resolved",
                    "reported_zero",
                ),
                0,
            )
        )
        for direction in TRACKED_DIRECTIONS
    }
    squared = defaultdict(Counter)
    for slot in sorted(slots):
        origin, destination, scheduled = slot
        group = counts[origin, destination]
        group["slots"] += 1
        cutoff = scheduled - LEAD_SECONDS
        index = bisect_right(publications, cutoff) - 1
        if index < 0 or cutoff - publications[index] > MAX_ISSUE_AGE:
            group["no_recent_outlook"] += 1
            continue
        issue = publications[index]
        rows = by_slot[slot].get(issue, [])
        if not rows:
            group["absent_from_outlook"] += 1
            continue
        if len(rows) != 1:
            group["ineligible"] += 1
            continue
        row = rows[0]
        remaining, capacity, vessel = row["remaining"], row["capacity"], row["vessel"]
        if (
            row["availability"] != "reported"
            or row["state"] == "cancelled"
            or remaining is None
            or not capacity
            or not 0 < remaining <= capacity
            or not vessel
        ):
            group["ineligible"] += 1
            continue
        pair = pairs.get((*slot, vessel, issue))
        _, key = features(origin, scheduled, remaining, capacity)
        if pair is None or pair[:2] != probabilities(frozen_counts(), key, pair[2]):
            group["no_matching_pair"] += 1
            continue
        baseline, candidate, preceding = pair
        group["paired"] += 1
        group["preceding_observed"] += preceding != "unknown"
        departures = actuals.get((*slot, vessel), set())
        actual = next(iter(departures)) if len(departures) == 1 else None
        if actual is not None and actual <= cutoff:
            group["departed_by_cutoff"] += 1
            group["unresolved"] += 1
            continue
        filled = observed_fill(
            by_slot[slot], publications, issue, actual, vessel, capacity
        )
        if filled is None:
            group["unresolved"] += 1
            continue
        group["resolved"] += 1
        group["reported_zero"] += int(filled)
        squared[origin, destination]["calendar"] += (baseline - filled) ** 2
        squared[origin, destination]["preceding"] += (candidate - filled) ** 2

    return [
        dict(
            origin=a,
            destination=b,
            **group,
            brier={
                name: round(squared[a, b][name] / group["resolved"], 5)
                if group["resolved"]
                else None
                for name in ("calendar", "preceding")
            },
        )
        for (a, b), group in sorted(counts.items())
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("history", type=Path)
    parser.add_argument("--day", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    with closing(
        sqlite3.connect(args.history.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        print(
            json.dumps(
                {
                    "day": args.day.isoformat(),
                    "version": VERSION,
                    "directions": score(db, args.day),
                },
                indent=2,
            )
        )
