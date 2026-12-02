"""Retrospectively test a WSF-only warning for an overdue, reused assignment."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict, deque
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

from backend.config import CROSSING_TIME_MINUTES, TRACKED_DIRECTIONS
from backend.inbound_position import arrival_ceiling, distance
from backend.replay import PT

LOOKBACK = 90 * 60
MIN_OVERDUE = 15 * 60


class Position(NamedTuple):
    received: float
    source: float
    direction: tuple
    scheduled: float | None
    left: float | None
    docked: bool
    coords: tuple
    speed: float | None


def epoch(value):
    stamp = datetime.fromisoformat(value) if value else None
    return stamp.timestamp() if stamp and stamp.utcoffset() is not None else None


def in_terminal(frame, terminal):
    return distance(*frame.coords, terminal) <= 500


def position(row, received):
    a, b = row["DepartingTerminalID"], row["ArrivingTerminalID"]
    coords = row.get("Latitude"), row.get("Longitude")
    source = epoch(row.get("TimeStamp"))
    if (
        not row["InService"]
        or (a, b) not in TRACKED_DIRECTIONS
        or None in coords
        or source is None
        or not 0 <= received - source <= 180
    ):
        return None
    return Position(
        received,
        source,
        (a, b),
        epoch(row.get("ScheduledDeparture")),
        epoch(row.get("LeftDock")),
        row["AtDock"],
        coords,
        row.get("Speed"),
    )


def return_witness(current, history):
    origin, destination = current.direction
    if (
        not current.docked
        or current.scheduled is None
        or current.received - current.scheduled < MIN_OVERDUE
        or not in_terminal(current, origin)
    ):
        return None
    reverse = destination, origin
    crossing = CROSSING_TIME_MINUTES["sea-bi" if origin in (3, 7) else "ed-king"] * 60
    dock = None
    witness = None
    for frame in history:
        if (
            frame.direction != reverse
            or frame.scheduled is None
            or frame.scheduled <= current.scheduled
        ):
            continue
        if frame.docked and in_terminal(frame, destination):
            dock = frame
        elif (
            not frame.docked
            and dock is not None
            and frame.scheduled == dock.scheduled
            and frame.left is not None
            and current.received - LOOKBACK
            <= dock.received
            < frame.received
            < current.received
            and current.scheduled
            < dock.source
            <= frame.left
            < frame.source
            < current.source
            and arrival_ceiling(
                reverse,
                frame.coords,
                frame.speed,
                frame.source,
                frame.left,
                frame.received,
                frame.received,
                crossing,
            )
            is not None
            and 500 + 18 * (current.source - frame.source)
            >= distance(*frame.coords, origin)
        ):
            witness = dock, frame
    return witness


def replay(captures):
    histories = defaultdict(deque)
    flagged = {}
    eligible = set()
    for path in sorted(captures.glob("vessels_*.jsonl")):
        stamp = datetime.strptime(path.stem, "vessels_%Y%m%d_%H%M%S").replace(tzinfo=PT)
        if stamp.utcoffset() != stamp.replace(fold=1).utcoffset():
            continue
        received = stamp.timestamp()
        with path.open() as stream:
            by_vessel = defaultdict(list)
            for row in map(json.loads, stream):
                by_vessel[row["VesselID"]].append(row)
        for vessel, rows in by_vessel.items():
            if len(rows) != 1 or (frame := position(rows[0], received)) is None:
                histories.pop(vessel, None)
                continue
            history = histories[vessel]
            while history and history[0].received < received - LOOKBACK:
                history.popleft()
            slot = (*frame.direction, frame.scheduled, rows[0]["VesselName"])
            if (
                frame.docked
                and frame.scheduled is not None
                and received - frame.scheduled >= MIN_OVERDUE
                and in_terminal(frame, frame.direction[0])
            ):
                eligible.add(slot)
                if (
                    slot not in flagged
                    and (witness := return_witness(frame, history)) is not None
                ):
                    flagged[slot] = frame, witness
            history.append(frame)
    return eligible, flagged


def iso(stamp):
    return datetime.fromtimestamp(stamp, UTC).astimezone(PT).isoformat()


def summarize(db, eligible, flagged):
    records = defaultdict(set)
    for a, b, vessel, scheduled, actual in db.execute("""
        SELECT departing_terminal_id, arriving_terminal_id, vessel_name, scheduled_departure, actual_departure
        FROM sailing_events
        """):
        if (scheduled := epoch(scheduled)) is not None:
            records[a, b, scheduled].add((vessel, epoch(actual)))
    labels = Counter()
    details = []
    for (a, b, scheduled, vessel), (current, (dock, underway)) in sorted(
        flagged.items()
    ):
        outcomes = records[a, b, scheduled]
        if any(
            actual is not None and actual > current.received for _, actual in outcomes
        ):
            label = "later_recorded_departure"
        elif len(outcomes) == 1 and (actual := next(iter(outcomes))[1]) is not None:
            label = "already_recorded_as_departed"
        else:
            label = "unresolved"
        labels[label] += 1
        details.append(
            dict(
                direction=[a, b],
                vessel=vessel,
                scheduled=iso(scheduled),
                first_flag=iso(current.received),
                reverse_dock=iso(dock.source),
                reverse_underway=iso(underway.source),
                outcome=label,
            )
        )
    return dict(
        eligible_assignments=len(eligible),
        flagged_assignments=len(flagged),
        outcomes=labels,
        flags=details,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("captures", type=Path)
    parser.add_argument("wsf_index", type=Path)
    args = parser.parse_args()
    eligible, flagged = replay(args.captures)
    with closing(
        sqlite3.connect(args.wsf_index.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        print(json.dumps(summarize(db, eligible, flagged), indent=2))


if __name__ == "__main__":
    main()
