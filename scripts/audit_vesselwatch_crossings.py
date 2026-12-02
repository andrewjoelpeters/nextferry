"""Cross-check missing WSF departure labels with VesselWatch CSV and NOAA AIS."""

import argparse
import json
import sqlite3
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, time, timedelta
from itertools import pairwise
from pathlib import Path

from backend.replay import PT
from scripts.audit_position_disagreement_ais import exit_windows, read_tracks
from scripts.compare_departure_history import read_exports, usable_clock, vessel_key


def epoch(value):
    if not value:
        return None
    try:
        clock = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return clock.timestamp() if clock.utcoffset() is not None else None


def export_minute(scheduled, clock):
    wall = datetime.combine(scheduled.date(), time.fromisoformat(clock))
    candidates = {
        candidate.replace(tzinfo=PT).timestamp()
        for day in (-1, 0, 1)
        if usable_clock(candidate := wall + timedelta(days=day))
        and -1800 <= (candidate - scheduled).total_seconds() <= 6 * 3600
    }
    return next(iter(candidates)) if len(candidates) == 1 else None


def near_one_terminal(track, start, end):
    stamps = [stamp for stamp, _ in track]
    first = bisect_right(stamps, start) - 1
    last = bisect_left(stamps, end)
    if first < 0 or last == len(track):
        return None
    span = track[first : last + 1]
    terminal = span[0][1]
    if (
        type(terminal) is int
        and all(area == terminal for _, area in span)
        and all(recent[0] - previous[0] <= 180 for previous, recent in pairwise(span))
    ):
        return terminal
    return None


def audit(db, exports, tracks, vessel, start, end, other_vessel=None):
    by_slot, exclusions = read_exports(exports, vessel, start.date(), end.date())
    start_at, end_at = start.timestamp(), end.timestamp()
    outcomes = defaultdict(set)
    for a, b, scheduled, name, actual in db.execute(
        """SELECT departing_terminal_id,arriving_terminal_id,scheduled_departure,vessel_name,actual_departure
           FROM sailing_events WHERE unixepoch(scheduled_departure) BETWEEN ? AND ?""",
        (start_at - 1, end_at + 1),
    ):
        stamp = epoch(scheduled)
        if (
            stamp is not None
            and start_at <= stamp < end_at
            and name
            and (actual_at := epoch(actual)) is not None
        ):
            outcomes[a, b, stamp].add((name, actual_at))
    docked = defaultdict(lambda: defaultdict(list))
    for a, b, scheduled, name, collected in db.execute(
        """SELECT departing_terminal_id,arriving_terminal_id,scheduled_departure,vessel_name,collected_at
           FROM vessel_snapshots WHERE in_service AND at_dock
           AND unixepoch(scheduled_departure) BETWEEN ? AND ?""",
        (start_at - 1, end_at + 1),
    ):
        stamp, receipt = epoch(scheduled), epoch(collected)
        if (
            stamp is not None
            and receipt is not None
            and start_at <= stamp < end_at
            and name
        ):
            docked[a, b, stamp][name].append(receipt)

    counts = Counter()
    rows = []
    track = tracks.get(vessel.upper(), ())
    other_track = tracks.get(other_vessel.upper(), ()) if other_vessel else ()
    for (direction, wall), minutes in sorted(
        by_slot.items(), key=lambda entry: entry[0][1]
    ):
        scheduled = wall.replace(tzinfo=PT).timestamp()
        if not start_at <= scheduled < end_at:
            continue
        slot = *direction, scheduled
        recorded = outcomes[slot]
        actual = export_minute(wall, next(iter(minutes))) if len(minutes) == 1 else None
        windows = (
            exit_windows(track, *direction, actual - 180, actual + 300)
            if actual is not None
            else []
        )
        witnesses = {}
        for name, receipts in docked[slot].items():
            before_reported_minute = (
                [stamp for stamp in receipts if scheduled <= stamp < actual]
                if actual is not None
                else []
            )
            if before_reported_minute:
                witnesses[name] = max(before_reported_minute)
        alternative = any(vessel_key(name) != vessel_key(vessel) for name in witnesses)
        counts["export_rows"] += 1
        counts["no_indexed_outcome"] += not recorded
        counts["unique_crossing"] += len(windows) == 1
        counts["missing_index_with_unique_crossing"] += (
            not recorded and len(windows) == 1
        )
        counts["different_docked_vessel"] += alternative
        rows.append(
            dict(
                scheduled=scheduled,
                direction=direction,
                export_departure_minute=actual,
                indexed_outcomes=sorted(recorded),
                docked_reports_before_export_minute=witnesses,
                crossing_windows=windows,
                other_vessel_near_terminal_during_crossing=(
                    near_one_terminal(other_track, windows[0][0], windows[0][2])
                    if len(windows) == 1
                    else None
                ),
            )
        )
    return dict(
        vessel=vessel,
        other_vessel=other_vessel,
        counts=counts,
        excluded_exports=exclusions,
        rows=rows,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument("vesselwatch", type=Path, nargs="+")
    parser.add_argument("--ais", type=Path, action="append", required=True)
    parser.add_argument("--vessel", required=True)
    parser.add_argument("--other-vessel")
    parser.add_argument(
        "--from", dest="start", type=datetime.fromisoformat, required=True
    )
    parser.add_argument("--to", dest="end", type=datetime.fromisoformat, required=True)
    args = parser.parse_args()
    if (
        args.start.utcoffset() is None
        or args.end.utcoffset() is None
        or args.end <= args.start
    ):
        parser.error("Use an increasing interval with explicit UTC offsets")
    with closing(
        sqlite3.connect(args.index.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        result = audit(
            db,
            args.vesselwatch,
            read_tracks(args.ais),
            args.vessel,
            args.start.astimezone(PT),
            args.end.astimezone(PT),
            args.other_vessel,
        )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
