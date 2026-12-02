"""Cross-check Wenatchee overnight assignments against NOAA historical AIS."""

import argparse
import csv
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from math import cos, hypot, radians
from pathlib import Path

from backend.replay import PT

MMSI = "366749710"
TERMINALS = {
    "Bainbridge": (47.622558, -122.509842),
    "Seattle": (47.602527, -122.339414),
}


def area(lat, lon):
    for terminal, (origin_lat, origin_lon) in TERMINALS.items():
        if (
            111_200
            * hypot(lat - origin_lat, (lon - origin_lon) * cos(radians(origin_lat)))
            <= 500
        ):
            return terminal
    return "outside_terminal_areas"


def ais_track(stream, start, end):
    positions = defaultdict(set)
    for row in csv.DictReader(stream):
        if row["mmsi"] != MMSI or not row["latitude"] or not row["longitude"]:
            continue
        # The NOAA archive has UTC fields without an offset.
        stamp = datetime.fromisoformat(row["base_date_time"]).replace(tzinfo=UTC)
        if start <= stamp <= end:
            positions[stamp].add((float(row["latitude"]), float(row["longitude"])))
    track = [
        (stamp, area(*next(iter(coords))))
        for stamp, coords in sorted(positions.items())
        if len(coords) == 1
    ]
    transitions = []
    previous = None
    for stamp, location in track:
        if previous is None or location != previous[1]:
            transitions.append(
                dict(
                    previous=previous[0].astimezone(PT).isoformat()
                    if previous
                    else None,
                    time=stamp.astimezone(PT).isoformat(),
                    area=location,
                )
            )
        previous = stamp, location
    return dict(
        points=len(track),
        ambiguous_timestamps=len(positions) - len(track),
        maximum_gap_seconds=max(
            ((b[0] - a[0]).total_seconds() for a, b in pairwise(track)),
            default=None,
        ),
        transitions=transitions,
    )


def wsf_assignment(db, scheduled):
    key = scheduled.timestamp()
    reports = db.execute(
        """
        SELECT collected_at FROM vessel_snapshots WHERE vessel_name='Wenatchee'
          AND in_service AND at_dock AND departing_terminal_id=3 AND arriving_terminal_id=7
          AND unixepoch(scheduled_departure)=? AND unixepoch(collected_at)>=?
        ORDER BY unixepoch(collected_at)
        """,
        (key, key + 7200),
    ).fetchall()
    departures = db.execute(
        """
        SELECT DISTINCT vessel_name,actual_departure FROM sailing_events
        WHERE departing_terminal_id=3 AND arriving_terminal_id=7
          AND unixepoch(scheduled_departure)=?
        ORDER BY vessel_name,actual_departure
        """,
        (key,),
    ).fetchall()
    return dict(
        first_report_over_two_hours=reports[0][0] if reports else None,
        last_report_over_two_hours=reports[-1][0] if reports else None,
        reports_over_two_hours=len(reports),
        indexed_departures=departures,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wsf_index", type=Path)
    parser.add_argument("ais_csv", type=Path)
    parser.add_argument("--scheduled", type=datetime.fromisoformat, required=True)
    args = parser.parse_args()
    if args.scheduled.utcoffset() is None:
        parser.error("--scheduled requires an explicit UTC offset")
    scheduled = args.scheduled
    with (
        closing(
            sqlite3.connect(args.wsf_index.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db,
        args.ais_csv.open(newline="") as stream,
    ):
        report = dict(
            scheduled=scheduled.astimezone(PT).isoformat(),
            wsf=wsf_assignment(db, scheduled),
            ais=ais_track(
                stream,
                scheduled - timedelta(minutes=20),
                scheduled + timedelta(hours=9),
            ),
        )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
