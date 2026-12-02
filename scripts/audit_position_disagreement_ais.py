"""Check paired departure estimates against public NOAA AIS terminal exits."""

import argparse
import csv
import json
from collections import defaultdict
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path

from backend.inbound_position import TERMINALS, distance
from backend.replay import PT
from scripts.replay_position_disagreement import TERMINAL_RADIUS


def read_tracks(paths):
    tracks = defaultdict(lambda: defaultdict(lambda: defaultdict(set)))
    for path in paths:
        with path.open(newline="") as stream:
            for row in csv.DictReader(stream):
                if (
                    not row["vessel_name"]
                    or not row["latitude"]
                    or not row["longitude"]
                ):
                    continue
                stamp = datetime.fromisoformat(row["base_date_time"]).replace(
                    tzinfo=UTC
                )
                name = row["vessel_name"].strip().upper().removeprefix("WSF ")
                lat, lon = float(row["latitude"]), float(row["longitude"])
                terminal = next(
                    (t for t in TERMINALS if distance(lat, lon, t) <= TERMINAL_RADIUS),
                    None,
                )
                tracks[name][row["mmsi"]][stamp.timestamp()].add(terminal)

    # Restrict to a unique AIS identity for each ferry name. A conflicting fix
    # interrupts the track, including when this creates a gap in the crossing.
    return {
        name: [
            (stamp, next(iter(areas)) if len(areas) == 1 else "conflict")
            for stamp, areas in sorted(next(iter(identities.values())).items())
        ]
        for name, identities in tracks.items()
        if len(identities) == 1
    }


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


def audit(changes, tracks):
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
    parser.add_argument("ais_csv", type=Path, nargs="+")
    parser.add_argument("--lead", type=int, default=15)
    args = parser.parse_args()
    results = json.loads(args.replay_results.read_text())
    changes = next(
        (r["changes"] for r in results if r["lead_minutes"] == args.lead), None
    )
    if changes is None:
        parser.error("lead is absent from replay results")
    print(json.dumps(list(audit(changes, read_tracks(args.ais_csv))), indent=2))


if __name__ == "__main__":
    main()
