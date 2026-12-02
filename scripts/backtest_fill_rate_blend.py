"""Compare fill points that combine a short loading trend with the current estimate."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from itertools import product
from pathlib import Path
from random import Random
from statistics import quantiles

from backend.drive_on import depletion_rate, depletion_window
from backend.drive_on_evaluation import score
from backend.replay import PT

LEADS = (5, 15, 30)
WINDOWS = (10, 15, 20)
POLICIES = tuple(product(WINDOWS, (0.5, 1), (2, 5), (True, False)))


def short_points(case):
    _, issue, baseline, _, _, departure, readings = case
    estimates = {}
    for minutes in WINDOWS:
        window = depletion_window(readings, issue, minutes * 60)
        if len(window) < 3 or window[-1][0] - window[0][0] < 300:
            estimates[minutes] = baseline
            continue
        rate = depletion_rate(window)
        estimates[minutes] = (
            max(issue, min(departure, round(window[-1][0] + window[-1][1] / rate)))
            if rate > 0
            else baseline
        )
    return estimates


def apply(case, short, policy):
    _, issue, baseline, _, _, departure, _ = case
    if policy is None:
        return baseline
    minutes, weight, max_shift, earlier_only = policy
    shift = weight * (short[minutes] - baseline)
    if earlier_only:
        shift = min(0, shift)
    cap = max_shift * 60
    return max(issue, min(departure, round(baseline + min(cap, max(-cap, shift)))))


def errors(case, point):
    _, _, _, last_positive, first_zero, _, _ = case
    return max(last_positive - point, 0), max(point - first_zero, 0)


def weighted_loss(case, point):
    early, late = errors(case, point)
    return early + 2 * late


def fit(cases):
    return min(
        (None, *POLICIES),
        key=lambda policy: sum(
            weighted_loss(case, apply(case, short, policy)) for case, short in cases
        ),
    )


def summarize(cases, policy):
    rows = []
    by_day = defaultdict(lambda: [0, 0])
    baseline_totals, candidate_totals = Counter(), Counter()
    for case, short in cases:
        slot, issue, baseline, positive, zero, departure, _ = case
        candidate = apply(case, short, policy)
        for point, counts in (
            (baseline, baseline_totals),
            (candidate, candidate_totals),
        ):
            early, late = errors(case, point)
            counts.update(
                early_points=point <= positive,
                late_points=point > zero,
                early_over_five_minutes=early > 300,
                late_over_five_minutes=late > 300,
                absolute_interval_error_seconds=early + late,
                weighted_interval_error_seconds=early + 2 * late,
            )
        gain = weighted_loss(case, baseline) - weighted_loss(case, candidate)
        day = (
            (datetime.fromtimestamp(slot[2], PT) - timedelta(hours=3))
            .date()
            .isoformat()
        )
        by_day[day][0] += gain
        by_day[day][1] += 1
        rows.append(
            dict(
                slot=slot,
                issue=issue,
                departure=departure,
                positive=positive,
                zero=zero,
                baseline=baseline,
                candidate=candidate,
                short_window_point=short[policy[0]] if policy is not None else None,
                weighted_gain_seconds=gain,
            )
        )
    values = tuple(by_day.values())
    interval = None
    if len(values) > 1:
        rng = Random(614)
        gains = []
        for _ in range(1000):
            sample = rng.choices(values, k=len(values))
            gains.append(sum(g for g, _ in sample) / sum(n for _, n in sample))
        percentiles = quantiles(gains, n=40, method="inclusive")
        interval = [round(percentiles[0], 1), round(percentiles[-1], 1)]
    return dict(
        bracketed=len(rows),
        changed=sum(r["candidate"] != r["baseline"] for r in rows),
        avoided_late=sum(r["candidate"] <= r["zero"] < r["baseline"] for r in rows),
        introduced_late=sum(r["baseline"] <= r["zero"] < r["candidate"] for r in rows),
        service_days=len(by_day),
        baseline=baseline_totals,
        candidate=candidate_totals,
        weighted_gain_ci_seconds=interval,
        largest_gain=max(rows, key=lambda r: r["weighted_gain_seconds"], default=None),
        largest_loss=min(rows, key=lambda r: r["weighted_gain_seconds"], default=None),
    )


def read(path, lead, start, end, available_before=None):
    cases = []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        counts = score(
            db,
            lead,
            start,
            "archive",
            end,
            fill_rate_cases=cases,
            archive_received_before=available_before,
        )
    return counts["fill_time_issued"], [(case, short_points(case)) for case in cases]


def epoch(day):
    return datetime.combine(day, time(3), PT).timestamp()


def compare(seasonal, summer):
    split, january, june = map(
        epoch, (date(2025, 12, 1), date(2026, 1, 1), date(2026, 6, 19))
    )
    report = {}
    for lead in LEADS:
        _, training = read(seasonal, lead, None, split, split)
        if len(training) < 40:
            raise ValueError(f"Need at least 40 training brackets at lead {lead}")
        policy = fit(training)
        blocks = {}
        for name, path, start, end in (
            ("december", seasonal, split, january),
            ("winter", seasonal, january, None),
            ("summer", summer, june, None),
        ):
            issued, cases = read(path, lead, start, end)
            blocks[name] = dict(issued=issued, **summarize(cases, policy))
        report[lead] = dict(training_brackets=len(training), policy=policy, **blocks)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seasonal", type=Path)
    parser.add_argument("summer", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.seasonal, args.summer), indent=2))


if __name__ == "__main__":
    main()
