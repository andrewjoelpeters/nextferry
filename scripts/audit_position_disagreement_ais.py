"""Check paired departure estimates against public NOAA AIS terminal exits."""

import argparse
import csv
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path

from backend.inbound_position import TERMINALS, distance
from backend.replay import PT
from scripts.replay_position_disagreement import TERMINAL_RADIUS

# Public NOAA vessel identities for the ferries in the case audit.
FERRIES = {
    "366759130": "PUYALLUP",
    "366709780": "SPOKANE",
    "366772760": "TACOMA",
    "366772780": "WALLA WALLA",
    "366749710": "WENATCHEE",
}


def read_tracks(paths):
    tracks = defaultdict(lambda: defaultdict(set))
    for path in paths:
        with path.open(newline="") as stream:
            for row in csv.DictReader(stream):
                name = FERRIES.get(row["mmsi"])
                if not name or not row["latitude"] or not row["longitude"]:
                    continue
                stamp = datetime.fromisoformat(row["base_date_time"]).replace(
                    tzinfo=UTC
                )
                lat, lon = float(row["latitude"]), float(row["longitude"])
                terminal = next(
                    (t for t in TERMINALS if distance(lat, lon, t) <= TERMINAL_RADIUS),
                    None,
                )
                tracks[name][stamp.timestamp()].add(terminal)

    # Conflicting positions at an instant interrupt the track.
    return {
        name: [
            (stamp, next(iter(areas)) if len(areas) == 1 else "conflict")
            for stamp, areas in sorted(positions.items())
        ]
        for name, positions in tracks.items()
    }


def reference_slots(db):
    slots = defaultdict(set)
    for name, origin, destination, value in db.execute("""
        SELECT vessel_name, departing_terminal_id, arriving_terminal_id, scheduled_departure
        FROM sailing_events
        UNION
        SELECT vessel_name, departing_terminal_id, arriving_terminal_id, departure_time
        FROM sailing_space_snapshots
        UNION
        SELECT vessel_name, departing_terminal_id, arriving_terminal_id, scheduled_departure
        FROM vessel_snapshots WHERE in_service
    """):
        if not name or not value:
            continue
        stamp = datetime.fromisoformat(value)
        if stamp.utcoffset() is not None:
            possibilities = (stamp,)
        else:
            possibilities = (stamp.replace(tzinfo=PT), stamp.replace(tzinfo=PT, fold=1))
        key = name.upper(), origin, destination
        for possibility in possibilities:
            when = possibility.timestamp()
            if (
                stamp.tzinfo
                or datetime.fromtimestamp(when, PT).replace(tzinfo=None) == stamp
            ):
                slots[key].add(when)
    return slots


def exit_windows(track, origin, destination, earliest, latest):
    windows = []
    departed = None
    for (before, previous), (after, area) in pairwise(track):
        # Keep the terminal exit bracket tight. A short outage in open water
        # can still be followed by a verified arrival on the same crossing.
        max_gap = 480 if previous is None and area is None else 180
        if after - before > max_gap or area == "conflict" or previous == "conflict":
            departed = None
            continue
        if previous == origin and area is None:
            departed = (
                (before, after) if earliest <= before and after <= latest else None
            )
        elif area is not None:
            if departed and area == destination and 600 <= after - departed[1] <= 3600:
                windows.append((*departed, after))
            departed = None
    return windows


def audit(changes, tracks, slots):
    # Include changed slots even when their assignment came from vessel
    # observations rather than the outcome or space archives.
    candidates = defaultdict(set, {key: set(times) for key, times in slots.items()})
    for item in changes:
        candidates[item["vessel"].upper(), *item["direction"]].add(item["scheduled"])
    for item in changes:
        track = tracks.get(item["vessel"].upper(), [])
        if not track:
            continue
        scheduled = item["scheduled"]
        matches = exit_windows(
            track,
            *item["direction"],
            max(item["issue"], scheduled - 300),
            scheduled + 2700,
        )
        if len(matches) != 1:
            continue
        lower, upper, destination = matches[0]
        key = (item["vessel"].upper(), *item["direction"])
        if any(
            other != scheduled and other - 300 <= lower and upper <= other + 2700
            for other in candidates[key]
        ):
            continue
        yield dict(
            vessel=item["vessel"],
            origin=item["direction"][0],
            scheduled=local(scheduled),
            baseline=local(item["baseline"]),
            candidate=local(item["candidate"]),
            recorded=local(item["actual"]) if item["actual"] is not None else None,
            ais_last_inside=local(lower),
            ais_first_outside=local(upper),
            ais_first_at_destination=local(destination),
        )


def local(stamp):
    return datetime.fromtimestamp(stamp, PT).isoformat()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay_results", type=Path)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("ais_csv", type=Path, nargs="+")
    parser.add_argument("--lead", type=int, default=15)
    args = parser.parse_args()
    results = json.loads(args.replay_results.read_text())
    changes = next(
        (r["changes"] for r in results if r["lead_minutes"] == args.lead), None
    )
    if changes is None:
        parser.error("lead is absent from replay results")
    with closing(
        sqlite3.connect(args.index.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        slots = reference_slots(db)
    print(json.dumps(list(audit(changes, read_tracks(args.ais_csv), slots)), indent=2))


if __name__ == "__main__":
    main()
