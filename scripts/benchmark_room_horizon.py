"""Compare room-call coverage and risk at 5 and 15 minutes to schedule."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from backend.fill_risk_shadow import probabilities
from scripts.benchmark_demand_history import examples
from scripts.benchmark_demand_history import fit_counts as fit_calendar

FORECAST_WINDOW = 21 * 60
LEADS = (5, 15)
LIMITS = (0.025, 0.05, 0.10, 0.20)


def score(rows, counts, test_start):
    """Keep the denominator, unresolved cases and subsequent zeros visible."""
    metrics = defaultdict(Counter)
    for day, origin, room, weekend, period, trend, carryover, label, widened in rows:
        if day < test_start:
            continue
        _, risk = probabilities(counts, (origin, room, weekend, period), carryover)
        calls = {
            "current": trend == "space",
            "extended": widened == "space",
            **{
                f"risk_at_most_{limit:g}": widened == "space" and risk <= limit
                for limit in LIMITS
            },
        }
        for group in ("all", str(origin)):
            stats = metrics[group]
            stats["eligible"] += 1
            stats["resolved"] += label is not None
            stats["reported_zero"] += label is True
            for name, call in calls.items():
                stats[f"{name}_calls"] += call
                stats[f"{name}_resolved"] += call and label is not None
                stats[f"{name}_false_room"] += call and label is True
                stats[f"{name}_observed_open_left_out"] += not call and label is False
    return metrics


def read(path, test_start, lead):
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        return list(examples(db, lead, test_start, room_window_seconds=FORECAST_WINDOW))


def compare(primary, test_start, holdout=None, holdout_start=None):
    train_end = test_start - timedelta(days=7)
    result = {"winter": {}, "summer": {}, "training_resolved": {}}
    for lead in LEADS:
        rows = read(primary, test_start, lead)
        counts = fit_calendar((row[:-1] for row in rows), train_end)
        _, training_resolved = counts.get((), (0, 0))
        if training_resolved == 0:
            raise ValueError(f"No resolved training examples at the {lead}-minute lead")
        result["training_resolved"][lead] = training_resolved
        result["winter"][lead] = score(rows, counts, test_start)
        if holdout:
            result["summer"][lead] = score(
                read(holdout, holdout_start, lead), counts, holdout_start
            )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--test-start", type=date.fromisoformat, required=True)
    parser.add_argument("--holdout", type=Path)
    parser.add_argument("--holdout-start", type=date.fromisoformat)
    args = parser.parse_args()
    if bool(args.holdout) != bool(args.holdout_start):
        parser.error("--holdout and --holdout-start must be supplied together")
    if args.holdout_start and args.holdout_start < args.test_start:
        parser.error("--holdout-start must be on or after --test-start")
    print(
        json.dumps(
            compare(args.archive, args.test_start, args.holdout, args.holdout_start),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
