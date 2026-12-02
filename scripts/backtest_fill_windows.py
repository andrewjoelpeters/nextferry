"""Test whether historical fill-time errors support an honest rider window."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime
from math import ceil, floor
from pathlib import Path
from statistics import mean, median, quantiles

from backend.drive_on_evaluation import score
from backend.replay import PT
from backend.timetable_coverage import load_outlooks

LEADS = (5, 15, 30)


def epoch(day):
    return int(datetime.combine(day, datetime.min.time(), PT).timestamp())


def read(path, lead, first=None, until=None, *, published=False, received_before=None):
    cases = []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if published:
            outlooks = load_outlooks(db, first - lead * 60, 2**62)
            counts = score(
                db, lead, first, "published", until, outlooks=outlooks, fill_cases=cases
            )
        else:
            counts = score(
                db,
                lead,
                first,
                "archive",
                until,
                fill_cases=cases,
                archive_received_before=received_before,
            )
    return counts, cases


def horizon(case):
    _, issue, point, _, _ = case
    return min(2, (point - issue) // 300)


def fit(cases):
    """Learn offsets that contain the entire observed positive-to-zero bracket."""
    lows = [positive - point for _, _, point, positive, _ in cases]
    highs = [zero - point for _, _, point, _, zero in cases]
    radii = [max(abs(low), abs(high)) for low, high in zip(lows, highs, strict=True)]
    # Ten percent in each tail for an 80% full-bracket target.
    radius = ceil(quantiles(radii, n=10, method="inclusive")[7])
    early = min(0, floor(quantiles(lows, n=10, method="inclusive")[0]))
    late = max(0, ceil(quantiles(highs, n=10, method="inclusive")[8]))
    return (-radius, radius), (early, late)


def learned_offsets(cases):
    symmetric, asymmetric = fit(cases)
    groups = defaultdict(list)
    for case in cases:
        groups[horizon(case)].append(case)
    by_horizon = {
        group: fit(values)[1] for group, values in groups.items() if len(values) >= 40
    }
    return symmetric, asymmetric, by_horizon


def measure(cases, offsets, by_horizon=None):
    counts = Counter(
        samples=len(cases),
        entire_bracket=0,
        intersects_bracket=0,
        entirely_early=0,
        entirely_late=0,
    )
    widths = []
    for case in cases:
        _, issue, point, positive, zero = case
        start, end = by_horizon.get(horizon(case), offsets) if by_horizon else offsets
        lower, upper = max(issue, point + start), point + end
        counts["entire_bracket"] += lower <= positive and zero <= upper
        counts["intersects_bracket"] += lower <= zero and positive < upper
        counts["entirely_early"] += upper <= positive
        counts["entirely_late"] += zero < lower
        widths.append((upper - lower) / 60)
    return dict(
        counts,
        median_width_minutes=round(median(widths), 2) if widths else None,
        mean_width_minutes=round(mean(widths), 2) if widths else None,
    )


def compare(archive, summer, train_until, winter_from, summer_from, published=None):
    output = {}
    blocks = [
        ("december", archive, train_until, winter_from, False),
        ("winter", archive, winter_from, None, False),
        ("summer", summer, summer_from, None, False),
    ]
    if published is not None:
        blocks.append(("published", *published, None, True))
    for lead in LEADS:
        _, training = read(
            archive, lead, until=train_until, received_before=train_until
        )
        if len(training) < 40:
            raise ValueError(f"Need 40 bracketed training cases at {lead} minutes")
        symmetric, asymmetric, by_horizon = learned_offsets(training)
        results = {
            "training_brackets": len(training),
            "offsets_seconds": {
                "symmetric": symmetric,
                "asymmetric": asymmetric,
                "adaptive_by_horizon": by_horizon,
            },
        }
        for name, path, first, last, exact in blocks:
            counts, cases = read(path, lead, first, last, published=exact)
            results[name] = {
                "fill_times_issued": counts["fill_time_issued"],
                "point_entirely_early": counts["fill_time_forecast_early"],
                "point_entirely_late": counts["fill_time_forecast_late"],
                "windows": {
                    "symmetric": measure(cases, symmetric),
                    "asymmetric": measure(cases, asymmetric),
                    "adaptive": measure(cases, asymmetric, by_horizon),
                },
            }
        output[lead] = results
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seasonal", type=Path)
    parser.add_argument("summer", type=Path)
    parser.add_argument(
        "--train-until", type=date.fromisoformat, default=date(2025, 12, 1)
    )
    parser.add_argument(
        "--winter-from", type=date.fromisoformat, default=date(2026, 1, 1)
    )
    parser.add_argument(
        "--summer-from", type=date.fromisoformat, default=date(2026, 6, 19)
    )
    parser.add_argument(
        "--published", type=Path, help="Collector DB with exact outlooks"
    )
    parser.add_argument("--published-from", type=date.fromisoformat)
    args = parser.parse_args()
    if not args.train_until < args.winter_from < args.summer_from:
        parser.error("Dates must follow training, winter, and summer order")
    if bool(args.published) != bool(args.published_from):
        parser.error("--published and --published-from must be supplied together")
    if args.published_from and args.published_from < args.summer_from:
        parser.error("--published-from must be on or after --summer-from")
    published = (args.published, epoch(args.published_from)) if args.published else None
    print(
        json.dumps(
            compare(
                args.seasonal,
                args.summer,
                epoch(args.train_until),
                epoch(args.winter_from),
                epoch(args.summer_from),
                published,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
