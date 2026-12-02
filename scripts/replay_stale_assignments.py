"""Retrospectively test a WSF-only warning for an overdue, reused assignment."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from backend.replay import PT
from backend.stale_assignment_shadow import AssignmentHistory, Position, good_position
from scripts.score_vessel_fill_shadow import recorded_departures


def epoch(value):
    stamp = datetime.fromisoformat(value) if value else None
    return stamp.timestamp() if stamp and stamp.utcoffset() is not None else None


def capture_position(row, received):
    frame = Position(
        received,
        epoch(row.get("TimeStamp")),
        (row["DepartingTerminalID"], row["ArrivingTerminalID"]),
        epoch(row.get("ScheduledDeparture")),
        epoch(row.get("LeftDock")),
        row["AtDock"],
        (row.get("Latitude"), row.get("Longitude")),
        row.get("Speed"),
    )
    return (
        row["VesselID"],
        row["VesselName"],
        frame if good_position(row["InService"], frame) else None,
    )


def replay(captures):
    history = AssignmentHistory()
    flagged = {}
    eligible = set()
    for path in sorted(captures.glob("vessels_*.jsonl")):
        stamp = datetime.strptime(path.stem, "vessels_%Y%m%d_%H%M%S").replace(tzinfo=PT)
        if stamp.utcoffset() != stamp.replace(fold=1).utcoffset():
            continue
        received = stamp.timestamp()
        with path.open() as stream:
            for slot, frame, witness in history.observe(
                capture_position(row, received) for row in map(json.loads, stream)
            ):
                eligible.add(slot)
                if witness is not None:
                    flagged.setdefault(slot, (frame, witness))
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
