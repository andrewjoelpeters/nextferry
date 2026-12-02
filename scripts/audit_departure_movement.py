"""Cross-check recorded departures using the public vessel position sequence."""

import argparse
import json
import sqlite3
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from contextlib import closing, nullcontext
from datetime import datetime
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


def positions(captures):
    vessels = defaultdict(lambda: defaultdict(set))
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
                stamp = epoch(row.get("TimeStamp"))
                # Filenames store the receipt only to the second.
                if stamp is None or not -1 < received - stamp <= 180:
                    continue
                direction = row["DepartingTerminalID"], row["ArrivingTerminalID"]
                latitude, longitude = row.get("Latitude"), row.get("Longitude")
                frames = vessels[row["VesselID"]][stamp]
                if (
                    direction not in TRACKED_DIRECTIONS
                    or not row["InService"]
                    or latitude is None
                    or longitude is None
                ):
                    frames.add(Position(stamp, (), False, 0, 0))
                    continue
                assignment = (*direction, epoch(row.get("ScheduledDeparture")))
                frames.add(
                    Position(stamp, assignment, row["AtDock"], latitude, longitude)
                )
    return {
        vessel: [
            next(iter(frames)) if len(frames) == 1 else Position(t, (), False, 0, 0)
            for t, frames in sorted(by_time.items())
        ]
        for vessel, by_time in vessels.items()
    }


def plausible_step(first, second):
    elapsed = second.stamp - first.stamp
    return (
        0 < elapsed <= MAX_GAP
        and separation_metres(
            first.latitude, first.longitude, second.latitude, second.longitude
        )
        <= MAX_SPEED * elapsed
    )


def crosscheck(samples, assignment, actual):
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
            dock = sample if from_origin <= 500 else None
            outbound = None
            if dock is not None and slot == assignment:
                if confirmed is not None:
                    return "reported_at_origin_after_clock", (*confirmed[1], stamp)
                if stamp > actual + 120:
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
                error = max(dock.stamp - actual, actual - first.stamp, 0)
                if error == 0:
                    status = "supported_clock"
                elif error <= 60:
                    status = "clock_near_position_bracket"
                else:
                    status = "movement_outside_clock_bracket"
                confirmed = status, (dock.stamp, first.stamp, stamp)
                continue
            if stamp - first.stamp > MAX_GAP or from_origin <= 500:
                outbound = None
        if outbound is None and from_origin >= 800 and plausible_step(dock, sample):
            outbound = sample, from_origin, to_destination
    if confirmed is not None:
        return confirmed
    if late_dock is not None:
        return "reported_at_origin_after_clock", (late_dock,)
    return "insufficient_position_evidence", ()


def audit(index, captures):
    streams = positions(captures)
    if not any(position.assignment for rows in streams.values() for position in rows):
        raise ValueError(
            "No fresh positions for tracked routes in the capture directory"
        )
    clocks = {vessel: [r.stamp for r in rows] for vessel, rows in streams.items()}
    with closing(
        sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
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
    parser.add_argument("captures", type=Path)
    parser.add_argument(
        "--rows", type=Path, help="Write per-departure evidence as JSONL"
    )
    args = parser.parse_args()
    if not args.captures.is_dir():
        parser.error("captures must be a public vessel capture directory")
    total = Counter()
    by_direction = defaultdict(Counter)
    with args.rows.open("x") if args.rows else nullcontext() as output:
        for row in audit(args.index, args.captures):
            status = row["status"]
            total[status] += 1
            by_direction[f"{row['origin']}-{row['destination']}"][status] += 1
            if output:
                output.write(json.dumps(row) + "\n")
    print(json.dumps(dict(total=total, by_direction=by_direction), indent=2))


if __name__ == "__main__":
    main()
