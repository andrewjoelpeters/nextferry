"""Cross-check suspect seasonal departure labels against docked vessel positions."""

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime
from math import cos, hypot, radians
from pathlib import Path

# WSDOT Terminal Design Manual, Appendix X, page X-6.
TERMINALS = {
    3: (47.622558, -122.509842),
    7: (47.602527, -122.339414),
    8: (47.813234, -122.385059),
    12: (47.795129, -122.494933),
}

CONFLICTS = """
SELECT s.vessel_id, s.collected_at, s.departing_terminal_id, s.arriving_terminal_id,
       s.scheduled_departure, e.actual_departure
FROM vessel_snapshots s JOIN vessel_snapshots u
  USING(vessel_id, scheduled_departure, departing_terminal_id, arriving_terminal_id)
LEFT JOIN sailing_events e
  USING(vessel_id, scheduled_departure, departing_terminal_id, arriving_terminal_id)
WHERE s.in_service AND s.at_dock AND u.in_service AND NOT u.at_dock
  AND unixepoch(u.collected_at) < unixepoch(s.collected_at)
  AND unixepoch(u.left_dock) BETWEEN unixepoch(s.scheduled_departure)-300 AND unixepoch(u.collected_at)
  AND (substr(u.left_dock,-6,1) IN ('+','-') OR u.left_dock LIKE '%Z')
GROUP BY s.vessel_id, s.collected_at, s.departing_terminal_id, s.arriving_terminal_id, s.scheduled_departure
HAVING COUNT(DISTINCT unixepoch(u.left_dock))=1
"""


def separation_metres(lat, lon, reference_lat, reference_lon):
    return (
        hypot(lat - reference_lat, (lon - reference_lon) * cos(radians(reference_lat)))
        * 111_200
    )


def distance_metres(lat, lon, terminal):
    return separation_metres(lat, lon, *TERMINALS[terminal])


def near_terminal(row, terminal):
    return distance_metres(row["Latitude"], row["Longitude"], terminal) <= 500


def audit(index, directory):
    tally = Counter()
    with closing(
        sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        for vessel, receipt, origin, dest, scheduled, label in db.execute(CONFLICTS):
            stamp = datetime.fromisoformat(receipt)
            path = directory / stamp.strftime("vessels_%Y%m%d_%H%M%S.jsonl")
            with path.open() as frames:
                row = next(
                    r
                    for r in map(json.loads, frames)
                    if r["VesselID"] == vessel
                    and r["ScheduledDeparture"] == scheduled
                    and r["DepartingTerminalID"] == origin
                    and r["ArrivingTerminalID"] == dest
                    and r["AtDock"]
                )
            place = "unknown"
            if row.get("Latitude") is not None and row.get("Longitude") is not None:
                place = "elsewhere"
                if near_terminal(row, origin):
                    place = "origin"
                elif near_terminal(row, dest):
                    place = "destination"
            tally[("consistent" if label else "unresolved", place)] += 1
    return tally


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument("captures", type=Path)
    args = parser.parse_args()
    for (label, place), polls in sorted(audit(args.index, args.captures).items()):
        print(f"{label:12} {place:12} {polls:5} polls")
