"""Index the two routes' historical public JSONL captures for offline evaluation."""

import argparse
import json
import os
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.drive_on_evaluation import PAIRS
from backend.replay import PT


def index(directory, output):
    counts = Counter()
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(dir=output.parent) as scratch:
        staged = Path(scratch) / "index.db"
        with closing(sqlite3.connect(staged)) as db:
            db.executescript("""
                CREATE TABLE vessel_snapshots (collected_at TEXT, vessel_id INTEGER, vessel_name TEXT,
                    route_abbrev TEXT, departing_terminal_id INTEGER, arriving_terminal_id INTEGER,
                    in_service INTEGER, at_dock INTEGER, scheduled_departure TEXT, eta TEXT, left_dock TEXT);
                CREATE TABLE sailing_space_snapshots (collected_at TEXT,departing_terminal_id INTEGER,
                    arriving_terminal_id INTEGER,departure_time TEXT,vessel_name TEXT,
                    drive_up_space_count INTEGER,max_space_count INTEGER);
            """)
            for kind in ("vessels", "sailing_space"):
                paths = sorted(directory.glob(f"{kind}_*.jsonl"))
                if not paths:
                    raise ValueError(f"No {kind} captures in {directory}")
                for path in paths:
                    wall = datetime.strptime(
                        path.stem.removeprefix(kind + "_"), "%Y%m%d_%H%M%S"
                    ).replace(tzinfo=PT)
                    if wall.utcoffset() != wall.replace(fold=1).utcoffset():
                        counts["ambiguous_clock_files"] += 1
                        continue
                    stamp = wall.isoformat()
                    with path.open() as lines:
                        for line in lines:
                            item = json.loads(line)
                            origin, dest = (
                                item.get("DepartingTerminalID"),
                                item.get("ArrivingTerminalID"),
                            )
                            if (origin, dest) not in PAIRS:
                                continue
                            if kind == "vessels":
                                routes = item.get("OpRouteAbbrev") or []
                                db.execute(
                                    "INSERT INTO vessel_snapshots VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                                    (
                                        stamp,
                                        item["VesselID"],
                                        item["VesselName"],
                                        routes[0] if routes else None,
                                        origin,
                                        dest,
                                        item["InService"],
                                        item["AtDock"],
                                        item.get("ScheduledDeparture"),
                                        item.get("Eta"),
                                        item.get("LeftDock"),
                                    ),
                                )
                            else:
                                db.execute(
                                    "INSERT INTO sailing_space_snapshots VALUES (?,?,?,?,?,?,?)",
                                    (
                                        stamp,
                                        origin,
                                        dest,
                                        item["DepartureTime"],
                                        item["VesselName"],
                                        item.get("DriveUpSpaceCount"),
                                        item.get("MaxSpaceCount"),
                                    ),
                                )
                            counts[kind + "_rows"] += 1
                    counts[kind + "_files"] += 1
            db.executescript("""
                CREATE TABLE sailing_events AS
                SELECT vessel_id,vessel_name,departing_terminal_id,arriving_terminal_id,
                       scheduled_departure,min(left_dock) AS actual_departure
                FROM vessel_snapshots WHERE in_service=1 AND at_dock=0
                AND julianday(left_dock)<=julianday(collected_at) AND julianday(scheduled_departure) IS NOT NULL
                GROUP BY vessel_id,vessel_name,departing_terminal_id,arriving_terminal_id,scheduled_departure
                HAVING count(DISTINCT unixepoch(left_dock))=1;
                CREATE INDEX archive_event_assignment ON sailing_events(vessel_id,scheduled_departure,departing_terminal_id,arriving_terminal_id);
            """)
            counts["sailing_events"] = db.execute(
                "SELECT count(*) FROM sailing_events"
            ).fetchone()[0]
            if not counts["sailing_events"] or not counts["sailing_space_rows"]:
                raise ValueError("No usable route events or space rows")
        os.link(staged, output)
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("captures", type=Path)
    parser.add_argument("output", type=Path, help="New, offline SQLite file")
    args = parser.parse_args()
    print(json.dumps(index(args.captures, args.output), sort_keys=True))
