"""Replay manually verified WSF interruption windows against scheduled slots."""

import argparse
import json
from datetime import datetime
from pathlib import Path

from backend.service_suspensions import Suspension, suspension_for


def instant(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("Supply a time with an explicit UTC offset")
    return stamp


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
    args = parser.parse_args()
    print(json.dumps(replay(json.loads(args.case.read_text()), args.at), indent=2))
