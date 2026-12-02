"""Compare the earliest verified Kingston assignment flag to later VesselWatch records."""

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path

from backend.docked_assignment import DESTINATION, ORIGIN
from backend.replay import PT
from scripts.compare_departure_history import vessel_key
from scripts.inspect_docked_assignment_shadow import inspect
from scripts.vesselwatch_outcomes import export_outcomes


def compare(flag, matches, shared):
    if shared or len(matches) != 1:
        return {"timing": "unresolved_export"}
    vessel, earliest = next(iter(matches))
    if earliest is None:
        return {"timing": "unresolved_export"}
    latest = earliest + 60
    issued = flag["generated"]
    identity = {
        vessel_key(flag["published_vessel"]): "listed",
        vessel_key(flag["unassigned_vessel"]): "unassigned",
    }.get(vessel, "other")
    timing = (
        "future"
        if issued < earliest
        else "elapsed"
        if issued >= latest
        else "minute_overlap"
    )
    return dict(
        timing=timing,
        actual_vessel=vessel,
        identity=identity,
        reported_departure_minute=earliest,
        saved_definitely_over_10_minutes_early=(
            timing == "future" and flag["published_departure"] < earliest - 600
        ),
        saved_definitely_over_10_minutes_late=(
            timing == "future" and flag["published_departure"] >= latest + 600
        ),
    )


def score(db, exports, start_day, through):
    start = datetime.combine(start_day, time(3), PT).timestamp()
    next_day = through + timedelta(days=1)
    end = datetime.combine(next_day, time(3), PT).timestamp()
    last = db.execute(
        "SELECT MAX(observed) FROM drive_on_replays WHERE artifact='outlook'"
    ).fetchone()[0]
    archive_end = max(end, (last or 0) + 1)
    archive = inspect(db, start, archive_end)
    outcomes, shared = export_outcomes(exports, start_day, next_day)
    first_flags = {}
    for flag in archive["flags"]:
        scheduled = flag["scheduled"]
        if start <= scheduled < end:
            first_flags.setdefault(scheduled, flag)
    totals = Counter(
        flagged_sailings=len(first_flags),
        unresolved_export=0,
        elapsed=0,
        minute_overlap=0,
        future=0,
        future_listed_vessel=0,
        future_unassigned_vessel=0,
        future_other_vessel=0,
        saved_definitely_over_10_minutes_early=0,
        saved_definitely_over_10_minutes_late=0,
    )
    rows = []
    for scheduled, flag in sorted(first_flags.items()):
        slot = ORIGIN, DESTINATION, scheduled
        outcome = compare(flag, outcomes[slot], slot in shared)
        totals[outcome["timing"]] += 1
        if outcome["timing"] == "future":
            totals[f"future_{outcome['identity']}_vessel"] += 1
            for condition in (
                "saved_definitely_over_10_minutes_early",
                "saved_definitely_over_10_minutes_late",
            ):
                totals[condition] += outcome[condition]
        rows.append(dict(**flag, outcome=outcome))
    return dict(
        archive_issue_window={"start": start, "end_exclusive": archive_end},
        coverage_by_issue_day=archive["by_day"],
        totals=totals,
        rows=rows,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("vesselwatch", type=Path, nargs="+")
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--through", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    if args.through < args.start:
        parser.error("--through must be on or after --start")
    with closing(
        sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("BEGIN")
        print(
            json.dumps(score(db, args.vesselwatch, args.start, args.through), indent=2)
        )


if __name__ == "__main__":
    main()
