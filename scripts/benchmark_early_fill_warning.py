"""Replay the additional fill warning on dated public count archives."""

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date
from pathlib import Path

from backend.delay_fill_shadow import (
    EARLY_WARNING_MARGIN,
    EARLY_WARNING_VERSION,
    early_fill_projection,
)
from scripts.benchmark_demand_history import examples


def benchmark(path, start, *, before=None, margins=(EARLY_WARNING_MARGIN // 60,)):
    totals = Counter()
    extra = {margin: Counter() for margin in margins}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for day, *_, state, label, history in examples(
            db, 15, start, strict_receipts=True, include_history=True
        ):
            if day >= before if before else day < start:
                continue
            points, issue, scheduled, evidence = history
            totals["eligible"] += 1
            totals["resolved"] += label is not None
            totals["saved_warnings"] += state == "filling"
            projection = early_fill_projection(
                points, issue, scheduled, evidence["reason"]
            )
            if projection is None:
                continue
            for margin, counts in extra.items():
                if projection["fill"] <= scheduled - margin * 60:
                    counts["added"] += 1
                    if label is True:
                        counts["reported_zero"] += 1
                    elif label is False:
                        counts["observed_space"] += 1
                    else:
                        counts["unresolved"] += 1
    return {margin: totals + counts for margin, counts in extra.items()}


def select_margin(training):
    return max(
        (
            margin
            for margin, counts in training.items()
            if counts["reported_zero"]
            and counts["reported_zero"] >= 9 * counts["observed_space"]
        ),
        key=lambda margin: (training[margin]["reported_zero"], -margin),
        default=None,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("winter_archive", type=Path)
    parser.add_argument("summer_archive", type=Path)
    args = parser.parse_args()
    winter_start = date(2026, 1, 5)
    fixed_margin = EARLY_WARNING_MARGIN // 60
    training = benchmark(
        args.winter_archive,
        winter_start,
        before=date(2025, 12, 29),
        margins=(0, 2, 3, 5, 7),
    )
    print(
        json.dumps(
            dict(
                version=EARLY_WARNING_VERSION,
                training_margin_sweep=training,
                selected_training_margin_minutes=select_margin(training),
                fixed_margin_minutes=fixed_margin,
                winter=benchmark(args.winter_archive, winter_start)[fixed_margin],
                summer=benchmark(args.summer_archive, date(2026, 6, 19))[fixed_margin],
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
