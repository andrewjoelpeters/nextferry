"""Test whether yesterday's public departure delays improve drive-on probabilities."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path

from backend.drive_on_evaluation import PAIRS
from backend.fill_risk_shadow import LEAD_SECONDS, probabilities
from backend.inbound_dwell import zoned_epoch_sql
from backend.replay import PT
from scripts.benchmark_demand_history import examples, fit_counts


def boundary(day):
    return int(datetime.combine(day, time(3), PT).timestamp())


def previous_day_status(db):
    events = defaultdict(set)
    for origin, dest, scheduled, vessel, actual, receipt in db.execute(f"""
        SELECT departing_terminal_id, arriving_terminal_id, {zoned_epoch_sql("scheduled_departure")},
               vessel_name, {zoned_epoch_sql("left_dock")}, {zoned_epoch_sql("collected_at")}
        FROM vessel_snapshots WHERE in_service AND NOT at_dock
        """):
        if (
            (origin, dest) not in PAIRS
            or not vessel
            or None in (scheduled, actual, receipt)
        ):
            continue
        day = (datetime.fromtimestamp(scheduled, PT) - timedelta(hours=3)).date()
        next_day = day + timedelta(days=1)
        if actual <= receipt < boundary(next_day):
            events[next_day, origin, scheduled].add((vessel, actual))

    totals = Counter()
    late = Counter()
    for (next_day, origin, scheduled), departures in events.items():
        if len(departures) == 1:
            _, actual = next(iter(departures))
            key = (next_day, origin)
            totals[key] += 1
            late[key] += actual - scheduled >= 15 * 60
    return {
        key: "disrupted" if late[key] * 4 >= total else "ordinary"
        for key, total in totals.items()
        if total >= 8
    }


def observations(db, test_start):
    status = previous_day_status(db)
    for *row, issue in examples(db, LEAD_SECONDS // 60, test_start, include_issue=True):
        day, origin = row[:2]
        context = (
            status.get((day, origin), "unknown")
            if issue >= boundary(day)
            else "unknown"
        )
        yield tuple(row), context


def compare(training, testing, test_start, train_end):
    base_counts = fit_counts((row for row, _ in training), train_end)
    fitted = defaultdict(Counter)
    observed = defaultdict(Counter)
    training_counts = Counter()
    for (day, origin, room, weekend, period, _, previous, label), context in training:
        if day < train_end and label is not None:
            training_counts[context] += 1
            if context != "unknown":
                key = (origin, room, weekend, period, previous)
                observed[key][label] += 1
                fitted[(*key, context)][label] += 1

    cohorts = {name: Counter() for name in ("all", "ordinary", "disrupted", "unknown")}
    weeks = defaultdict(Counter)
    for (day, origin, room, weekend, period, _, previous, label), context in testing:
        if day < test_start:
            continue
        key = (origin, room, weekend, period)
        _, base = probabilities(base_counts, key, previous)
        bucket = fitted.get((*key, previous, context))
        matched = None if context == "unknown" else observed.get((*key, previous))
        candidate = (
            (bucket[True] + 20 * base) / (bucket.total() + 20) if bucket else base
        )
        pooled = (
            (matched[True] + 20 * base) / (matched.total() + 20) if matched else base
        )
        week = day - timedelta(days=day.weekday())
        for stats in (cohorts["all"], cohorts[context], weeks[week.isoformat()]):
            stats["available"] += 1
            stats["changed"] += candidate != base
            if label is not None:
                stats["resolved"] += 1
                stats["reported_zero"] += label
                stats["previous_sailing_loss"] += (base - label) ** 2
                stats["yesterday_delay_loss"] += (candidate - label) ** 2
                stats["pooled_loss"] += (pooled - label) ** 2

    def summary(stats):
        resolved = stats["resolved"]
        return {
            **{
                key: stats[key]
                for key in ("available", "changed", "resolved", "reported_zero")
            },
            **{
                model: round(stats[f"{model}_loss"] / resolved, 5) if resolved else None
                for model in (
                    "previous_sailing",
                    "pooled",
                    "yesterday_delay",
                )
            },
        }

    return {
        "training_resolved": dict(training_counts),
        "cohorts": {name: summary(stats) for name, stats in cohorts.items()},
        "weeks": {week: summary(stats) for week, stats in sorted(weeks.items())},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--test-start", required=True, type=date.fromisoformat)
    parser.add_argument("--holdout-archive", type=Path)
    parser.add_argument("--holdout-start", type=date.fromisoformat)
    args = parser.parse_args()
    if bool(args.holdout_archive) != bool(args.holdout_start):
        parser.error("--holdout-archive and --holdout-start must be used together")
    if args.holdout_start and args.holdout_start < args.test_start:
        parser.error("--holdout-start must be on or after --test-start")
    train_end = args.test_start - timedelta(days=7)
    with closing(
        sqlite3.connect(args.archive.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        training = list(observations(db, args.test_start))
    results = {"primary": compare(training, training, args.test_start, train_end)}
    if args.holdout_archive:
        uri = args.holdout_archive.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            results["holdout"] = compare(
                training,
                observations(db, args.holdout_start),
                args.holdout_start,
                train_end,
            )
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
