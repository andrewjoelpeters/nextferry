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
from scripts.score_vessel_fill_shadow import recorded_departures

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
    previous = None
    for frame in history:
        if not current.received - LOOKBACK <= frame.received < current.received:
            continue
        if frame.source >= current.source:
            return None
        if previous and frame.source <= previous.source:
            if frame[1:] != previous[1:]:
                dock = witness = None
            continue
        previous = frame
        if (
            frame.direction != reverse
            or frame.scheduled is None
            or frame.scheduled <= current.scheduled
        ):
            dock = witness = None
            continue
        if frame.docked:
            dock = frame if in_terminal(frame, destination) else None
            witness = None
            continue
        if dock is not None and frame.scheduled != dock.scheduled:
            dock = witness = None
        can_reach_origin = 500 + 18 * (current.source - frame.source) >= distance(
            *frame.coords, origin
        )
        if not can_reach_origin:
            dock = witness = None
            continue
        if (
            dock is not None
            and frame.left is not None
            and dock.received < frame.received
            and current.scheduled < dock.source <= frame.left < frame.source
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
    slots = {(a, b, scheduled) for a, b, scheduled, _ in flagged}
    if slots:
        start, end = min(slot[2] for slot in slots), max(slot[2] for slot in slots)
        for (*slot, vessel), actuals in recorded_departures(
            db, slots, start, end
        ).items():
            records[tuple(slot)].update((vessel, actual) for actual in actuals)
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
        elif len(outcomes) == 1 and (event := next(iter(outcomes)))[1] is not None:
            label = (
                "already_recorded_as_departed"
                if event[0] == vessel
                else "replacement_recorded_as_departed"
            )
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
