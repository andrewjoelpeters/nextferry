"""Replay saved public WSF receipts through one checkout's live collector."""

import argparse
import json
import os
import sqlite3
from contextlib import ExitStack, closing
from datetime import datetime, timedelta
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from backend import collector, database, next_sailings, replay
from backend.database import get_connection, init_db
from backend.drive_on import record_outlook
from backend.replay import PT, activate_replay, current_time


def receipt_clock(response):
    started, received = response["started"], response["received"]
    if not 0 < started <= received or not isfinite(received):
        raise ValueError("Invalid source receipt interval")
    return received


def service_day(stamp):
    return (datetime.fromtimestamp(stamp, PT) - timedelta(hours=3)).date()


def scenarios(header, polls):
    receipts = header["schedule_receipts"]
    if set(receipts) != {"5", "6"} or any(r["data"] is None for r in receipts.values()):
        raise ValueError("Expected successful WSF schedule receipts for routes 5 and 6")
    schedules = {route: response["data"] for route, response in receipts.items()}
    schedule_received = max(receipt_clock(response) for response in receipts.values())
    service_days = {
        service_day(response[key])
        for response in receipts.values()
        for key in ("started", "received")
    }
    if len(service_days) != 1:
        raise ValueError("Schedule receipts span more than one WSF service day")
    schedule_day = next(iter(service_days))
    previous = None
    for poll in polls:
        fleet, space = poll["vessels_wsf"], poll["terminal_space"]
        fleet_received, received = receipt_clock(fleet), receipt_clock(space)
        if fleet_received > space["started"]:
            raise ValueError("Fleet and terminal-space request intervals overlap")
        if fleet["started"] < schedule_received:
            raise ValueError(
                "A schedule receipt was unavailable at the start of the poll"
            )
        if previous is not None and int(received) <= int(previous):
            raise ValueError("Replay inputs must be sorted by distinct receipt time")
        captured = datetime.fromtimestamp(received, PT)
        if (
            service_day(received) != schedule_day
            or service_day(fleet["started"]) != schedule_day
        ):
            raise ValueError("Replay input spans more than one WSF service day")
        previous = received
        if fleet["data"] is None:
            yield fleet, space, None
            continue
        yield (
            fleet,
            space,
            dict(
                captured_at=captured.isoformat(),
                vessels=fleet["data"],
                schedules=schedules,
                sailing_space=space["data"] or [],
            ),
        )


def replay_artifacts(
    path, scenario, fleet, space, persist_history, *, dock_arrival=None
):
    path.write_text(json.dumps(scenario))
    activate_replay(str(path))
    generated = current_time()
    pending = generated

    def clock():
        nonlocal pending
        value, pending = pending, generated
        return value

    def observed(fetch, receipt):
        def replay_fetch():
            nonlocal pending
            if receipt["data"] is None:
                raise RuntimeError("Recorded WSF request failed")
            result = fetch()
            pending = datetime.fromtimestamp(receipt["received"], PT)
            return result

        return replay_fetch

    # Modern collectors stamp each successful fetch on their next clock read.
    # Older collectors do not record fleet receipt; leave that behavior intact.
    with ExitStack() as stack:
        stack.enter_context(patch.object(collector, "current_time", clock))
        stack.enter_context(
            patch.object(
                collector,
                "get_sailing_space",
                observed(collector.get_sailing_space, space),
            )
        )
        if hasattr(collector, "get_vessel_positions"):
            stack.enter_context(
                patch.object(
                    collector,
                    "get_vessel_positions",
                    observed(collector.get_vessel_positions, fleet),
                )
            )
        from backend import data_collector

        # Snapshot bookkeeping in production normally uses the wall clock.
        class ReplayDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return (
                    generated.astimezone(tz) if tz else generated.replace(tzinfo=None)
                )

        stack.enter_context(patch.object(data_collector, "datetime", ReplayDateTime))
        if dock_arrival is None:
            artifacts, _, history_written, *_ = collector._collect_cycle(
                persist_history
            )
        else:
            artifacts, _, history_written, inputs = collector._collect_cycle(
                persist_history,
                persist_departure_positions=True,
                dock_arrival=dock_arrival,
            )
            collector.archive_prediction_issue(
                artifacts["outlook.json"],
                inputs,
                dock_arrival=dock_arrival,
                source="replay",
            )
        if history_written:
            collector.extract_sailing_events()
        return artifacts, history_written


def export_shadow_db(destination):
    with TemporaryDirectory(dir=destination.parent) as temp:
        path = Path(temp) / "shadows.db"
        with closing(get_connection()) as source, closing(sqlite3.connect(path)) as db:
            source.backup(db)
            db.execute("PRAGMA journal_mode=DELETE")
        os.link(path, destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        help="Write each replayed board and other artifacts by issue",
    )
    parser.add_argument(
        "--shadow-db",
        type=Path,
        help="Write a new SQLite export of the private shadow replay",
    )
    args = parser.parse_args()
    dock_arrival = None
    if args.shadow_db is not None:
        if args.shadow_db.exists():
            parser.error("Choose a new shadow database path")
        if not hasattr(collector, "archive_prediction_issue"):
            parser.error("This checkout cannot replay the private shadow writers")
        from backend.dock_arrival_shadow import DockArrivalShadow

        dock_arrival = DockArrivalShadow()
    with (
        TemporaryDirectory(prefix="nextferry-input-replay-") as temp,
        args.capture.open() as source,
        patch.object(database, "_db_path", None),
        patch.object(replay, "_replay_time", None),
        patch.object(replay, "_scenario_data", None),
        patch.object(next_sailings, "CACHED_DELAYS", {}),
        patch.object(next_sailings, "_last_predictions", {}, create=True),
        patch.dict(os.environ, RAILWAY_VOLUME_MOUNT_PATH=temp),
    ):
        path = Path(temp) / "scenario.json"
        init_db()
        header = json.loads(next(source))
        next_history = 0
        for fleet, space, scenario in scenarios(
            header, (json.loads(line) for line in source if line.strip())
        ):
            received = space["received"]
            outlook = observed_fleet = None
            if scenario is not None:
                started = fleet["started"]
                persist_history = started >= next_history
                artifacts, history_written = replay_artifacts(
                    path,
                    scenario,
                    fleet,
                    space,
                    persist_history,
                    dock_arrival=dock_arrival,
                )
                if history_written:
                    next_history = started + collector.HISTORY_SECONDS
                outlook = artifacts["outlook.json"]
                observed_fleet = artifacts["ferry-data.json"]
                if args.artifacts_dir is not None:
                    collector.write_local(
                        artifacts, args.artifacts_dir / str(outlook["now"])
                    )
                if dock_arrival is None:
                    with closing(get_connection()) as db, db:
                        record_outlook(db, outlook["sailings"])
            elif dock_arrival is not None:
                dock_arrival.reset()
            print(
                json.dumps(
                    dict(
                        source="local-wsf-replay",
                        outlook=dict(
                            started=fleet["started"],
                            received=received,
                            data=outlook,
                        ),
                        fleet=dict(
                            started=fleet["started"],
                            received=fleet["received"],
                            data=observed_fleet,
                        ),
                        terminal_space=space,
                    ),
                    separators=(",", ":"),
                )
            )
        if args.shadow_db is not None:
            export_shadow_db(args.shadow_db)


if __name__ == "__main__":
    main()
