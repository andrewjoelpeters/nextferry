"""Replay saved public WSF receipts through one checkout's live collector."""

import argparse
import json
import os
from contextlib import ExitStack, closing
from datetime import datetime, timedelta
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from backend import collector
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


def replay_artifacts(path, scenario, fleet, space, persist_history):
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
        return collector.collect_once(persist_history=persist_history)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        help="Write each replayed board and other artifacts by issue",
    )
    args = parser.parse_args()
    with (
        TemporaryDirectory(prefix="nextferry-input-replay-") as temp,
        args.capture.open() as source,
    ):
        os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = temp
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
                persist_history = received >= next_history
                artifacts = replay_artifacts(
                    path, scenario, fleet, space, persist_history
                )
                if persist_history:
                    next_history = received + collector.HISTORY_SECONDS
                outlook = artifacts["outlook.json"]
                observed_fleet = artifacts["ferry-data.json"]
                if args.artifacts_dir is not None:
                    collector.write_local(
                        artifacts, args.artifacts_dir / str(outlook["now"])
                    )
                with closing(get_connection()) as db, db:
                    record_outlook(db, outlook["sailings"])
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


if __name__ == "__main__":
    main()
