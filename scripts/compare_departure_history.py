"""Compare VesselWatch History CSV departure clocks with local WSF event labels."""

import argparse
import csv
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time
from pathlib import Path

from backend.replay import PT

TERMINALS = {
    "bainbridge island": 3,
    "bainbridge": 3,
    "seattle": 7,
    "edmonds": 8,
    "kingston": 12,
}
DIRECTIONS = {(3, 7), (7, 3), (8, 12), (12, 8)}


def vessel_key(text):
    return "".join((text or "").lower().split())


def usable_clock(wall):
    # Published CSV times have no offset or fold marker.
    return (
        wall.replace(tzinfo=PT, fold=0).utcoffset()
        == wall.replace(tzinfo=PT, fold=1).utcoffset()
    )


def read_exports(
    paths,
    vessel,
    start,
    end,
    *,
    include_ambiguous_schedules=False,
    include_incomplete_actuals=False,
):
    labels = defaultdict(set)
    excluded = Counter()
    for path in paths:
        with path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f, skipinitialspace=True)
            reader.fieldnames = [s.strip() for s in reader.fieldnames or []]
            required = {
                "Vessel",
                "Departing",
                "Arriving",
                "Scheduled Depart",
                "Actual Depart",
                "Date",
            }
            if not required.issubset(reader.fieldnames):
                raise ValueError(f"Unrecognized WSDOT export header in {path}")
            identity_fields = (
                required - {"Actual Depart"} if include_incomplete_actuals else required
            )
            for row in reader:
                if any(row[k] is None for k in identity_fields):
                    excluded["truncated_row"] += 1
                    continue
                if vessel_key(row["Vessel"]) != vessel_key(vessel):
                    excluded["other_vessel"] += 1
                    continue
                pair = tuple(
                    TERMINALS.get(row[k].strip().lower())
                    for k in ("Departing", "Arriving")
                )
                if pair not in DIRECTIONS:
                    excluded["unknown_or_untracked_direction"] += 1
                    continue
                try:
                    scheduled = datetime.strptime(
                        row["Date"].strip() + " " + row["Scheduled Depart"].strip(),
                        "%m/%d/%Y %H:%M",
                    )
                except ValueError:
                    excluded["invalid_or_missing_time"] += 1
                    continue
                try:
                    actual = time.fromisoformat((row["Actual Depart"] or "").strip())
                except ValueError:
                    excluded["invalid_or_missing_time"] += 1
                    if not include_incomplete_actuals:
                        continue
                    actual = None
                if not start <= scheduled.date() <= end:
                    continue
                if not usable_clock(scheduled):
                    excluded["ambiguous_scheduled_clock"] += 1
                    if not include_ambiguous_schedules:
                        continue
                labels[pair, scheduled].add(
                    actual.strftime("%H:%M") if actual is not None else None
                )
    return labels, excluded


def compare(db, paths, vessel, start, end):
    exported, excluded = read_exports(paths, vessel, start, end)
    archived = defaultdict(set)
    for (
        boat,
        a,
        b,
        s,
        t,
    ) in db.execute("""SELECT vessel_name,departing_terminal_id,arriving_terminal_id,
        scheduled_departure,actual_departure FROM sailing_events"""):
        if (
            vessel_key(boat) != vessel_key(vessel)
            or (a, b) not in DIRECTIONS
            or not s
            or not t
        ):
            continue
        scheduled, actual = datetime.fromisoformat(s), datetime.fromisoformat(t)
        if not scheduled.tzinfo or not actual.tzinfo:
            continue
        wall = scheduled.astimezone(PT).replace(tzinfo=None)
        if not start <= wall.date() <= end or not usable_clock(wall):
            continue
        archived[(a, b), wall].add(actual.astimezone(PT).strftime("%H:%M"))
    counts = Counter()
    ambiguous_actual_clock = 0
    disagreements = []
    for key in sorted(archived.keys() | exported.keys()):
        local = archived.get(key, set())
        public = exported.get(key, set())
        if any(
            not usable_clock(datetime.combine(key[1].date(), time.fromisoformat(clock)))
            for clock in public
        ):
            ambiguous_actual_clock += 1
        if len(local) > 1 or len(public) > 1:
            state = "conflicting_clocks"
        elif not local:
            state = "export_only"
        elif not public:
            state = "archive_only"
        elif local == public:
            state = "same_actual_clock_text"
        else:
            state = "different_actual_clock_text"
        counts[state] += 1
        if state in ("conflicting_clocks", "different_actual_clock_text"):
            pair, scheduled = key
            disagreements.append(
                dict(
                    origin=pair[0],
                    destination=pair[1],
                    scheduled_local=scheduled.isoformat(),
                    archive=sorted(local),
                    export=sorted(public),
                )
            )
    return dict(
        vessel=vessel,
        start=str(start),
        end=str(end),
        archived_slots=len(archived),
        export_slots=len(exported),
        export_slots_without_actual_date=len(exported),
        export_actual_clock_ambiguous_on_scheduled_date=ambiguous_actual_clock,
        comparisons=dict(counts),
        disagreements=disagreements,
        excluded_export_rows=dict(excluded),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("csvs", type=Path, nargs="+")
    parser.add_argument("--vessel", required=True)
    parser.add_argument("--start", required=True, type=date.fromisoformat)
    parser.add_argument("--end", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    if args.end < args.start:
        parser.error("--end must be on or after --start")
    with closing(
        sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        print(
            json.dumps(
                compare(db, args.csvs, args.vessel, args.start, args.end),
                sort_keys=True,
            )
        )
