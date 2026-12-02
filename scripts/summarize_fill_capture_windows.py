"""Find archive windows with repeated observed zeros after the rider cutoff."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date
from pathlib import Path

from scripts.benchmark_demand_history import examples


def summarize(rows, start):
    buckets = defaultdict(Counter)
    days, zero_days = defaultdict(set), defaultdict(set)
    for day, origin, _, weekend, period, _, _, label in rows:
        if day < start:
            continue
        key = origin, weekend, period
        days[key].add(day)
        stats = buckets[key]
        stats["eligible"] += 1
        if label is True:
            stats["later_zero"] += 1
            zero_days[key].add(day)
        elif label is False:
            stats["positive_near_departure"] += 1
        else:
            stats["unresolved"] += 1
    return [
        dict(
            origin=origin,
            weekend=weekend,
            local_hour_start=period * 3,
            local_hour_end=(period + 1) * 3,
            service_days=len(days[origin, weekend, period]),
            service_days_with_zero=len(zero_days[origin, weekend, period]),
            eligible=counts["eligible"],
            later_zero=counts["later_zero"],
            positive_near_departure=counts["positive_near_departure"],
            unresolved=counts["unresolved"],
        )
        for (origin, weekend, period), counts in sorted(buckets.items())
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    with closing(
        sqlite3.connect(args.archive.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        report = summarize(examples(db, 15, args.start), args.start)
    print(
        json.dumps(
            dict(
                cutoff_minutes=15,
                from_service_day=args.start.isoformat(),
                windows=report,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
