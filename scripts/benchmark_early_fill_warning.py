"""Replay the additional fill warning on dated public count archives."""

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date
from pathlib import Path

from backend.delay_fill_shadow import EARLY_WARNING_VERSION, early_fill_warning
from scripts.benchmark_demand_history import examples


def benchmark(path, start, *, before=None):
    counts = Counter()
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for day, *_, state, label, history in examples(
            db, 15, start, strict_receipts=True, include_history=True
        ):
            if day >= before if before else day < start:
                continue
            points, issue, scheduled, evidence = history
            counts["eligible"] += 1
            counts["resolved"] += label is not None
            counts["saved_warnings"] += state == "filling"
            warning = early_fill_warning(points, issue, scheduled, evidence["reason"])
            if warning is not None:
                counts["added"] += 1
                if label is True:
                    counts["reported_zero"] += 1
                elif label is False:
                    counts["observed_space"] += 1
                else:
                    counts["unresolved"] += 1
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("winter_archive", type=Path)
    parser.add_argument("summer_archive", type=Path)
    args = parser.parse_args()
    winter_start = date(2026, 1, 5)
    print(
        json.dumps(
            dict(
                version=EARLY_WARNING_VERSION,
                training=benchmark(
                    args.winter_archive, winter_start, before=date(2025, 12, 29)
                ),
                winter=benchmark(args.winter_archive, winter_start),
                summer=benchmark(args.summer_archive, date(2026, 6, 19)),
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
