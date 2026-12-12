"""Backtest short-horizon departure odds at fixed overdue checkpoints."""

import argparse
import json
import sqlite3
from bisect import bisect_right
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path
from statistics import mean

from backend.replay import PT
from scripts.benchmark_inbound_dwell import observations
from scripts.check_publication_timing import epoch

CHECKPOINTS = (5, 10, 15, 30, 60)
MAX_RECEIPT_AGE = 300
MIN_SUPPORT = 50
OUTCOMES = ("already_departed", "next_five_minutes", "later")
MODELS = ("route", "elapsed", "inbound", "freshness")


def checkpoints(rows, fleet):
    observations = defaultdict(lambda: defaultdict(set))
    for route, slot, received, _, inbound, actual in rows:
        observations[route, slot][received].add((inbound, actual))
    fleet_receipts = {vessel: sorted(history) for vessel, history in fleet.items()}
    for (route, slot), history in observations.items():
        stamps = sorted(history)
        vessel, origin, destination, scheduled = slot
        fleet_stamps = fleet_receipts.get(vessel, ())
        for minutes in CHECKPOINTS:
            cutoff = slot[-1] + minutes * 60
            index = bisect_right(stamps, cutoff) - 1
            if index < 0 or cutoff - stamps[index] > MAX_RECEIPT_AGE:
                continue
            received = stamps[index]
            samples = history[received]
            latest = bisect_right(fleet_stamps, cutoff) - 1
            if (
                latest < 0
                or fleet_stamps[latest] != received
                or fleet[vessel][received] != {(origin, destination, scheduled, 1, 1)}
            ):
                continue
            case = dict(
                route=route,
                slot=slot,
                cutoff=cutoff,
                minutes=minutes,
                received=received,
            )
            if len(samples) != 1:
                yield dict(case, label="ambiguous_receipt", inbound=None, actual=None)
                continue
            ((inbound, actual),) = samples
            if actual is None:
                label = "unresolved_departure"
            elif actual <= received:
                label = "departure_conflicts_with_dock_receipt"
            elif actual <= cutoff:
                label = "already_departed"
            elif actual <= cutoff + 300:
                label = "next_five_minutes"
            else:
                label = "later"
            yield dict(case, label=label, inbound=inbound, actual=actual)


def keys(case):
    route, minutes = case["route"], case["minutes"]
    inbound = case["inbound"]
    crossing_age = inbound[1] if inbound else None
    receipt_age_band = (case["cutoff"] - case["received"]) // 90
    return (
        (route,),
        (route, minutes),
        (route, minutes, crossing_age),
        (route, minutes, crossing_age, receipt_age_band),
    )


def fit(cases, train_before):
    cells = defaultdict(Counter)
    for case in cases:
        if (
            case["label"] in OUTCOMES
            and max(case["cutoff"], case["actual"]) < train_before
        ):
            for key in keys(case):
                cells[key][case["label"]] += 1
    return cells


def probabilities(cells, case):
    groups = keys(case)
    if cells.get(groups[1], Counter()).total() < MIN_SUPPORT:
        return None
    result = {}
    for model, key in zip(MODELS, groups, strict=True):
        while cells.get(key, Counter()).total() < MIN_SUPPORT:
            key = key[:-1]
        counts = cells[key]
        support = counts.total()
        result[model] = (
            [(counts[label] + 1) / (support + len(OUTCOMES)) for label in OUTCOMES],
            len(key),
        )
    return result


def summarize(cases):
    ready = [row for row in cases if row["estimates"] and row["label"] in OUTCOMES]
    models = {}
    for name in MODELS:
        errors = []
        expected = Counter()
        sources = Counter()
        for row in ready:
            probs, depth = row["estimates"][name]
            actual = OUTCOMES.index(row["label"])
            brier = sum((p - (i == actual)) ** 2 for i, p in enumerate(probs))
            five_minute_brier = (probs[1] - (actual == 1)) ** 2
            errors.append((brier, five_minute_brier))
            expected.update(dict(zip(OUTCOMES, probs, strict=True)))
            sources[depth] += 1
        models[name] = dict(
            brier=mean(row[0] for row in errors) if errors else None,
            next_five_brier=mean(row[1] for row in errors) if errors else None,
            mean_probabilities={k: v / len(ready) for k, v in expected.items()},
            support_levels=sources,
        )
    return dict(
        queries=len(cases),
        historical_support=sum(row["estimates"] is not None for row in cases),
        labels=Counter(row["label"] for row in cases),
        paired_queries=len(ready),
        distinct_paired_sailings=len({row["slot"] for row in ready}),
        paired_outcomes=Counter(row["label"] for row in ready),
        models=models,
    )


def evaluate(cases, cells, test_start):
    by_route = defaultdict(list)
    for case in cases:
        if case["cutoff"] >= test_start:
            by_route[case["route"]].append(
                dict(case, estimates=probabilities(cells, case))
            )
    return {
        route: dict(
            summary=summarize(rows),
            fresh_under_90_seconds=summarize(
                [row for row in rows if row["cutoff"] - row["received"] < 90]
            ),
            checkpoints={
                age: summarize([row for row in rows if row["minutes"] == age])
                for age in CHECKPOINTS
            },
        )
        for route, rows in sorted(by_route.items())
    }


def exact_epoch_sql(column):
    return f"exact_epoch({column})"


def load_cases(path, *, label_before=None):
    fleet = defaultdict(lambda: defaultdict(set))
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.create_function("exact_epoch", 1, epoch, deterministic=True)
        rows = list(
            observations(
                db,
                label_before=label_before,
                epoch_sql=exact_epoch_sql,
                strict_identity=True,
            )
        )
        for (
            vessel,
            received,
            origin,
            destination,
            scheduled,
            dock,
            active,
        ) in db.execute("""
            SELECT vessel_id,exact_epoch(collected_at),departing_terminal_id,
                   arriving_terminal_id,exact_epoch(scheduled_departure),at_dock,in_service
            FROM vessel_snapshots
        """):
            if received is not None:
                fleet[vessel][received].add(
                    (origin, destination, scheduled, dock, active)
                )
    return checkpoints(rows, fleet)


def service_start(day):
    return int(datetime.combine(day, time(3), PT).timestamp())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("training_index", type=Path)
    parser.add_argument("test_index", type=Path)
    parser.add_argument("--train-before", type=date.fromisoformat, required=True)
    parser.add_argument("--test-start", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    if args.train_before + timedelta(days=7) > args.test_start:
        parser.error("Leave at least seven days between training and evaluation")
    train_before = service_start(args.train_before)
    test_start = service_start(args.test_start)
    cells = fit(
        load_cases(args.training_index, label_before=train_before), train_before
    )
    print(
        json.dumps(
            dict(
                train_before=args.train_before.isoformat(),
                test_start=args.test_start.isoformat(),
                routes=evaluate(load_cases(args.test_index), cells, test_start),
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
