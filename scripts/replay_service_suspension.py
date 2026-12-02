"""Replay manually verified WSF interruption windows against scheduled slots."""

import argparse
import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path

from backend.bulletin_history import bulletins_at
from backend.config import ROUTES
from backend.service_suspensions import Suspension, suspension_for


def instant(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("Supply a time with an explicit UTC offset")
    return stamp


def bulletin_digest(row):
    payload = json.dumps(row, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def archive_decisions(db, case, cutoff):
    cutoff_ms = int(cutoff.timestamp() * 1000)
    snapshot = bulletins_at(db, cutoff_ms)
    receipt = snapshot[0] if snapshot else None
    age = (cutoff_ms - receipt) / 1000 if receipt is not None else None
    status = "no_poll" if age is None else "stale" if age > 600 else "fresh"
    matched = []
    if status == "fresh" and snapshot:
        rows = json.loads(snapshot[1])
        id_counts = Counter(row["BulletinID"] for row in rows)
        available = {
            (row["BulletinID"], bulletin_digest(row)): row
            for row in rows
            if id_counts[row["BulletinID"]] == 1 and not row.get("AllRoutesFlag")
        }
        route_by_terminals = {frozenset(r["terminals"]): r["route_id"] for r in ROUTES}
        for window in case["windows"]:
            source = available.get(
                (window.get("bulletin_id"), window.get("bulletin_sha256"))
            )
            route_id = route_by_terminals.get(
                frozenset((window["origin"], window["destination"]))
            )
            if (
                source
                and route_id is not None
                and route_id in (source.get("AffectedRouteIDs") or [])
            ):
                matched.append(window)
    return dict(
        archive_status=status,
        latest_success_ms=receipt,
        age_seconds=age,
        matched_windows=len(matched),
        decisions=replay(dict(case, windows=matched), cutoff),
    )


def replay(case, cutoff):
    windows = [
        Suspension(
            row["incident"],
            row["origin"],
            row["destination"],
            instant(row["last_allowed"]),
            instant(row["end_exclusive"]),
            instant(row["known_at"]),
            row["source"],
        )
        for row in case["windows"]
    ]
    results = []
    for slot in case["slots"]:
        scheduled = instant(slot["scheduled"])
        window = suspension_for(
            windows, slot["origin"], slot["destination"], scheduled, cutoff
        )
        results.append(
            dict(
                **slot,
                suppressed=window is not None,
                source=window.source if window else None,
            )
        )
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", type=Path)
    parser.add_argument("--at", type=instant, required=True)
    parser.add_argument(
        "--archive",
        type=Path,
        help="Require that reviewed revisions appear in a fresh archived API snapshot",
    )
    args = parser.parse_args()
    case = json.loads(args.case.read_text())
    if args.archive:
        with closing(
            sqlite3.connect(args.archive.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            result = archive_decisions(db, case, args.at)
    else:
        result = replay(case, args.at)
    print(json.dumps(result, indent=2))
