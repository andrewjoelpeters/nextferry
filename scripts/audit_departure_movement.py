"""Cross-check recorded departures using the public vessel position sequence."""

import argparse
import json
import sqlite3
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from contextlib import closing, nullcontext
from datetime import datetime
from itertools import chain
from pathlib import Path
from typing import NamedTuple

from backend.config import TRACKED_DIRECTIONS
from backend.replay import PT
from scripts.audit_docked_departures import (
    TERMINALS,
    distance_metres,
    separation_metres,
)

MAX_GAP = 7 * 60
SEARCH = 18 * 60
MAX_SPEED = 18  # metres per second, a generous bound for tracked vessels


class Position(NamedTuple):
    stamp: float
    assignment: tuple
    docked: bool
    latitude: float
    longitude: float


def epoch(text):
    if text:
        stamp = datetime.fromisoformat(text)
        if stamp.utcoffset() is not None:
            return stamp.timestamp()
    return None


def capture_rows(captures):
    for path in captures.glob("vessels_*.jsonl"):
        receipt = datetime.strptime(path.stem, "vessels_%Y%m%d_%H%M%S").replace(
            tzinfo=PT
        )
        if receipt.utcoffset() != receipt.replace(fold=1).utcoffset():
            continue
        received = int(receipt.timestamp())
        with path.open() as stream:
            for line in stream:
                row = json.loads(line)
                yield (
                    received,
                    row.get("TimeStamp"),
                    row["VesselID"],
                    row["DepartingTerminalID"],
                    row["ArrivingTerminalID"],
                    row.get("ScheduledDeparture"),
                    row["InService"],
                    row["AtDock"],
                    row.get("Latitude"),
                    row.get("Longitude"),
                )


def saved_rows(db):
    columns = {row[1] for row in db.execute("PRAGMA table_info(vessel_snapshots)")}
    if not {"position_received_at", "position_reported_at"} <= columns:
        raise ValueError(
            "Collector database has no position clocks. Supply raw captures."
        )
    return db.execute("""
        SELECT position_received_at, position_reported_at, vessel_id,
               departing_terminal_id, arriving_terminal_id, scheduled_departure,
               in_service, at_dock, latitude, longitude
        FROM vessel_snapshots
        WHERE position_received_at IS NOT NULL AND position_reported_at IS NOT NULL
    """)


def position_streams(rows, *, whole_second_receipts=False):
    vessels = defaultdict(lambda: defaultdict(set))
    for receipt, source, vessel, a, b, scheduled, active, docked, lat, lon in rows:
        received = receipt if whole_second_receipts else epoch(receipt)
        stamp = epoch(source)
        if received is None or stamp is None:
            continue
        age = received - stamp
        # Capture filenames record only the second containing the receipt.
        starts_in_future = age <= -1 if whole_second_receipts else age < 0
        if starts_in_future or age > 180:
            continue
        frames = vessels[vessel][stamp]
        if (a, b) not in TRACKED_DIRECTIONS or not active or lat is None or lon is None:
            frames.add(Position(stamp, (), False, 0, 0))
        else:
            frames.add(Position(stamp, (a, b, epoch(scheduled)), docked, lat, lon))
    return {
        vessel: [
            next(iter(frames)) if len(frames) == 1 else Position(t, (), False, 0, 0)
            for t, frames in sorted(by_time.items())
        ]
        for vessel, by_time in vessels.items()
    }


def positions(captures):
    return position_streams(capture_rows(captures), whole_second_receipts=True)


def plausible_step(first, second):
    elapsed = second.stamp - first.stamp
    return (
        0 < elapsed <= MAX_GAP
        and separation_metres(
            first.latitude, first.longitude, second.latitude, second.longitude
        )
        <= MAX_SPEED * elapsed
    )


def crosscheck(samples, assignment, actual=None, *, exact_dock=False):
    origin, destination, _ = assignment
    crossing_distance = distance_metres(*TERMINALS[origin], destination)
    dock = None
    outbound = None
    late_dock = None
    confirmed = None
    for sample in samples:
        if not sample.assignment:  # A conflicting report breaks the sequence.
            dock = outbound = None
            continue
        stamp, slot, docked, lat, lon = sample
        from_origin = distance_metres(lat, lon, origin)
        to_destination = distance_metres(lat, lon, destination)
        if docked:
            dock = (
                sample
                if from_origin <= 500 and (not exact_dock or slot == assignment)
                else None
            )
            outbound = None
            if dock is not None and slot == assignment:
                if confirmed is not None:
                    return "inconsistent_position_sequence", (*confirmed, stamp)
                if actual is not None and stamp > actual + 120:
                    late_dock = stamp
            continue
        if confirmed is not None:
            continue
        if (
            slot != assignment
            or from_origin + to_destination > crossing_distance + 1500
        ):
            dock = outbound = None
            continue
        if dock is None:
            continue
        if outbound:
            first, first_distance, first_remaining = outbound
            if (
                plausible_step(first, sample)
                and from_origin - first_distance >= 250
                and to_destination <= first_remaining - 100
            ):
                confirmed = dock.stamp, first.stamp, stamp
                continue
            if stamp - first.stamp > MAX_GAP or from_origin <= 500:
                outbound = None
        if outbound is None and from_origin >= 800 and plausible_step(dock, sample):
            outbound = sample, from_origin, to_destination
    if confirmed is not None:
        if actual is None:
            return "position_interval", confirmed
        start, end, _ = confirmed
        error = max(start - actual, actual - end, 0)
        if error == 0:
            return "supported_clock", confirmed
        if error <= 60:
            return "clock_near_position_bracket", confirmed
        return "movement_outside_clock_bracket", confirmed
    if late_dock is not None:
        return "reported_at_origin_after_clock", (late_dock,)
    return "insufficient_position_evidence", ()


def audit(index, captures=None):
    with closing(
        sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("BEGIN")
        streams = (
            positions(captures)
            if captures is not None
            else position_streams(saved_rows(db))
        )
        range_start, range_end = float("inf"), float("-inf")
        for observations in streams.values():
            for position in observations:
                if position.assignment:
                    range_start = min(range_start, position.stamp)
                    range_end = max(range_end, position.stamp)
        if range_start > range_end:
            raise ValueError("No fresh position clocks for tracked routes")
        clocks = {vessel: [r.stamp for r in rows] for vessel, rows in streams.items()}
        records = db.execute("""
            SELECT DISTINCT vessel_id,vessel_name,departing_terminal_id,arriving_terminal_id,
                            scheduled_departure,actual_departure
            FROM sailing_events
            ORDER BY vessel_id, scheduled_departure, departing_terminal_id,
                     arriving_terminal_id, vessel_name, actual_departure
        """)
        for vessel_id, vessel, a, b, scheduled, actual in records:
            scheduled, actual = epoch(scheduled), epoch(actual)
            if (a, b) not in TRACKED_DIRECTIONS or scheduled is None or actual is None:
                continue
            if captures is None and not range_start <= actual <= range_end:
                continue
            timeline = clocks.get(vessel_id, ())
            rows = streams.get(vessel_id, ())
            first = bisect_left(timeline, actual - SEARCH)
            last = bisect_right(timeline, actual + SEARCH)
            status, witnesses = crosscheck(rows[first:last], (a, b, scheduled), actual)
            yield dict(
                origin=a,
                destination=b,
                vessel=vessel,
                scheduled=scheduled,
                actual=actual,
                status=status,
                position_clocks=witnesses,
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument(
        "captures",
        type=Path,
        nargs="?",
        help="Raw captures, if not using collector clocks",
    )
    parser.add_argument(
        "--rows", type=Path, help="Write per-departure evidence as JSONL"
    )
    args = parser.parse_args()
    if args.captures is not None and not args.captures.is_dir():
        parser.error("captures must be a public vessel capture directory")
    rows = audit(args.index, args.captures)
    try:
        first = next(rows, None)
    except ValueError as error:
        parser.error(str(error))
    total = Counter()
    by_direction = defaultdict(Counter)
    with args.rows.open("x") if args.rows else nullcontext() as output:
        for row in chain((first,) if first else (), rows):
            status = row["status"]
            total[status] += 1
            by_direction[f"{row['origin']}-{row['destination']}"][status] += 1
            if output:
                output.write(json.dumps(row) + "\n")
    print(json.dumps(dict(total=total, by_direction=by_direction), indent=2))


if __name__ == "__main__":
    main()
