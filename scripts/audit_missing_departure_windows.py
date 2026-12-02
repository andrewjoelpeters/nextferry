"""Check whether public vessel tracks can recover missing departure intervals."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from itertools import groupby
from pathlib import Path

from backend.replay import PT
from scripts.audit_departure_movement import crosscheck, epoch, positions
from scripts.audit_docked_departures import distance_metres
from scripts.compare_departure_history import read_exports
from scripts.score_next_departure import possible_epochs


def tracks(streams):
    brackets = defaultdict(set)
    docks = defaultdict(list)
    contradictory = set()
    for vessel_id, samples in streams.items():
        for slot, run in groupby(samples, key=lambda sample: sample.assignment):
            if not slot or slot[2] is None:
                continue
            samples_for_slot = list(run)
            key = (vessel_id, *slot)
            docks[key].extend(
                sample.stamp
                for sample in samples_for_slot
                if sample.docked
                and distance_metres(sample.latitude, sample.longitude, slot[0]) <= 500
            )
            status, clocks = crosscheck(samples_for_slot, slot)
            if status == "position_interval":
                brackets[key].add(clocks[:2])
            elif status == "inconsistent_position_sequence":
                contradictory.add(key)
    for key, windows in brackets.items():
        if key in contradictory or len(windows) != 1:
            continue
        start, end = next(iter(windows))
        if docks[key][-1] <= end:
            yield key, start, end


def export_status(clocks, scheduled, start, end):
    if not clocks:
        return "no_export_clock"
    if len(clocks) != 1:
        return "ambiguous_export_clock"
    actual = time.fromisoformat(next(iter(clocks)))
    day = datetime.fromtimestamp(scheduled, PT).date()
    # CSV records give a time of day. Only place a minute on the timeline
    # when exactly one local date is plausible near the position interval.
    minutes = set()
    for offset in (-1, 0, 1):
        wall = datetime.combine(day + timedelta(days=offset), actual)
        for fold in (0, 1):
            stamp = wall.replace(tzinfo=PT, fold=fold).timestamp()
            if (
                start - 14400 <= stamp <= end + 14400
                and datetime.fromtimestamp(stamp, PT).replace(tzinfo=None) == wall
            ):
                minutes.add(stamp)
    if len(minutes) != 1:
        return "unplaced_export_clock"
    minute = next(iter(minutes))
    return (
        "overlapping_export_minute"
        if minute <= end and start < minute + 60
        else "disputed_export_minute"
    )


def audit(db, streams, exports=()):
    events = defaultdict(set)
    names = defaultdict(set)
    owners = defaultdict(set)
    for vessel_id, name, a, b, scheduled, actual in db.execute("""
        SELECT vessel_id, vessel_name, departing_terminal_id, arriving_terminal_id,
               scheduled_departure, actual_departure
        FROM sailing_events
    """):
        if scheduled:
            slots = possible_epochs(scheduled)
            clock = epoch(actual) if len(slots) == 1 else None
            for slot in slots:
                events[vessel_id, a, b, slot].add(clock)
                owners[a, b, slot].add(vessel_id)
        names[vessel_id].add(name)
    # The seasonal index withholds events whose eligible underway clocks disagree.
    # Reuse its eligibility conditions, with the original precision kept for comparison.
    observed = defaultdict(set)
    for vessel_id, name, a, b, scheduled, actual in db.execute("""
        SELECT DISTINCT vessel_id, vessel_name, departing_terminal_id, arriving_terminal_id,
                        scheduled_departure, left_dock
        FROM vessel_snapshots
        WHERE in_service AND NOT at_dock AND julianday(left_dock)<=julianday(collected_at)
    """):
        slot, clock = epoch(scheduled), epoch(actual)
        if slot is not None and clock is not None:
            observed[vessel_id, a, b, slot].add(clock)
        names[vessel_id].add(name)
    for vessel_id, name in db.execute(
        "SELECT DISTINCT vessel_id, vessel_name FROM vessel_snapshots"
    ):
        names[vessel_id].add(name)

    counts = Counter()
    missing = []
    export_cache = {}
    for key, start, end in tracks(streams):
        stamps = events.get(key, ())
        if stamps:
            if len(stamps) != 1 or None in stamps:
                counts["inconclusive_index_clock"] += 1
                continue
            stamp = next(iter(stamps))
            error = max(start - stamp, stamp - end, 0)
            counts["index_clock_inside"] += error == 0
            counts["index_clock_within_minute"] += 0 < error <= 60
            counts["index_clock_farther_outside"] += error > 60
            continue
        vessel_id, a, b, scheduled = key
        if owners.get((a, b, scheduled)):
            counts["slot_indexed_to_another_vessel"] += 1
            continue
        if len(names[vessel_id]) != 1:
            counts["unidentified_vessel"] += 1
            continue
        vessel = next(iter(names[vessel_id]))
        if vessel not in export_cache:
            export_cache[vessel] = read_exports(exports, vessel, date.min, date.max)[0]
        wall = datetime.fromtimestamp(scheduled, PT).replace(tzinfo=None)
        clocks = sorted(export_cache[vessel].get(((a, b), wall), ()))
        status = export_status(clocks, scheduled, start, end)
        counts["missing_index_clock"] += 1
        counts[status] += 1
        raw_clocks = sorted(observed.get(key, ()))
        inside = [stamp for stamp in raw_clocks if start <= stamp <= end]
        counts["missing_with_conflicting_clocks"] += len(raw_clocks) > 1
        counts["missing_with_unique_clock_inside"] += len(inside) == 1
        if status == "disputed_export_minute" and raw_clocks:
            latest_clock = datetime.fromtimestamp(raw_clocks[-1], PT).strftime("%H:%M")
            counts["disputed_export_matches_latest_clock_text"] += (
                latest_clock in clocks
            )
        counts["missing_with_earliest_clock_inside"] += bool(
            raw_clocks and raw_clocks[0] in inside
        )
        missing.append(
            dict(
                vessel=vessel,
                origin=a,
                destination=b,
                scheduled=scheduled,
                docked_at=start,
                outbound_at=end,
                reported_clocks=raw_clocks,
                reported_clocks_inside=inside,
                export_clocks=clocks,
                status=status,
            )
        )
    missing.sort(key=lambda row: (row["scheduled"], row["origin"], row["vessel"]))
    return {"counts": counts, "missing": missing}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument("captures", type=Path)
    parser.add_argument("--vesselwatch", type=Path, nargs="+", default=())
    args = parser.parse_args()
    if not args.captures.is_dir():
        parser.error("captures must be a public vessel capture directory")
    streams = positions(args.captures)
    if not streams:
        parser.error("captures contain no usable vessel source clocks")
    with closing(
        sqlite3.connect(args.index.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        print(json.dumps(audit(db, streams, args.vesselwatch), indent=2))


if __name__ == "__main__":
    main()
