"""Replay saved public WSF receipts through one checkout's live collector."""

import argparse
import json
import os
from contextlib import closing
from datetime import datetime, timedelta
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.collector import HISTORY_SECONDS, collect_once, write_local
from backend.database import get_connection, init_db
from backend.drive_on import record_outlook
from backend.replay import PT, activate_replay


def receipt_clock(response):
    started, received = response["started"], response["received"]
    if not 0 < started <= received or not isfinite(received):
        raise ValueError("Invalid source receipt interval")
    return received


def scenarios(header, polls):
    receipts = header["schedule_receipts"]
    if set(receipts) != {"5", "6"} or any(r["data"] is None for r in receipts.values()):
        raise ValueError("Expected successful WSF schedule receipts for routes 5 and 6")
    schedules = {route: response["data"] for route, response in receipts.items()}
    schedule_received = max(receipt_clock(response) for response in receipts.values())
    schedule_day = (
        datetime.fromtimestamp(schedule_received, PT) - timedelta(hours=3)
    ).date()
    previous = None
    for poll in polls:
        fleet, space = poll["vessels_wsf"], poll["terminal_space"]
        received = max(receipt_clock(fleet), receipt_clock(space))
        if min(fleet["started"], space["started"]) < schedule_received:
            raise ValueError(
                "A schedule receipt was unavailable at the start of the poll"
            )
        if previous is not None and int(received) <= int(previous):
            raise ValueError("Replay inputs must be sorted by distinct receipt time")
        captured = datetime.fromtimestamp(received, PT)
        if (captured - timedelta(hours=3)).date() != schedule_day:
            raise ValueError("Replay input spans more than one WSF service day")
        previous = received
        if fleet["data"] is None:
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
            path.write_text(json.dumps(scenario))
            activate_replay(str(path))
            received = max(fleet["received"], space["received"])
            persist_history = received >= next_history
            artifacts = collect_once(persist_history=persist_history)
            if persist_history:
                next_history = received + HISTORY_SECONDS
            outlook = artifacts["outlook.json"]
            if args.artifacts_dir is not None:
                write_local(artifacts, args.artifacts_dir / str(outlook["now"]))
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
                            data=artifacts["ferry-data.json"],
                        ),
                        terminal_space=space,
                    ),
                    separators=(",", ":"),
                )
            )


if __name__ == "__main__":
    main()
