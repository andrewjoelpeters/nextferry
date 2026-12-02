"""Compare keeping the countdown, withholding it, or preferring the other ferry."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from backend.database import init_db
from backend.replay import PT
from scripts.replay_berth_timeline import DELAYS, DIRECTIONS, run_case

THRESHOLDS = (30, 60, 120)


def tally(decision, threshold):
    """Use board data to select an action, then score against simulator truth."""
    truth, board, now = decision["expected"], decision["board"], decision["minute"]
    counts = Counter(next_available=bool(truth), with_point=bool(board))
    if not truth or not board:
        return counts
    actual = min(truth.values())
    first, *alternatives = board
    error = first["estimate"] - actual
    wrong = truth[first["vessel"]] != actual
    counts.update(
        baseline_wrong_next=wrong,
        baseline_over_ten_early=error < -10,
        baseline_over_ten_late=error > 10,
    )
    if not (
        first["state"] == "docked"
        and now - first["scheduled"] >= threshold
        and now <= first["estimate"] <= now + 2
    ):
        return counts

    # A policy that withholds the countdown leaves every scheduled card visible.
    counts.update(
        withheld=1,
        withheld_over_ten_early=error < -10,
        withheld_over_ten_late=error > 10,
        withheld_wrong_next=wrong,
        withheld_correct_next_within_ten=not wrong and abs(error) <= 10,
        with_alternative=bool(alternatives),
    )
    if alternatives:
        other = alternatives[0]
        new_wrong = truth[other["vessel"]] != actual
        counts.update(
            alternate_repairs_identity=wrong and not new_wrong,
            alternate_breaks_identity=not wrong and new_wrong,
            alternate_over_ten_early=other["estimate"] - actual < -10,
            alternate_over_ten_late=other["estimate"] - actual > 10,
        )
    return counts


def simulation(seeds):
    totals = defaultdict(Counter)
    with (
        TemporaryDirectory() as directory,
        patch(
            "backend.database.get_db_path", return_value=Path(directory) / "replay.db"
        ),
    ):
        init_db()
        for (origin, dest, route), delay, shared, seed in product(
            DIRECTIONS, DELAYS, (False, True), range(seeds)
        ):
            for sample in ("transition", "fixed_grid"):
                for decision in run_case(
                    origin,
                    dest,
                    route,
                    delay,
                    shared,
                    seed,
                    sample=sample,
                    include_board=True,
                ):
                    for threshold in THRESHOLDS:
                        key = (
                            sample,
                            "shared_berth" if shared else "independent_berths",
                            threshold,
                        )
                        totals[key].update(tally(decision, threshold))
    return dict(
        worlds=len(DIRECTIONS) * len(DELAYS) * 2 * seeds,
        slices=[
            dict(
                sample=sample,
                arrangement=arrangement,
                threshold_minutes=threshold,
                **counts,
            )
            for (sample, arrangement, threshold), counts in sorted(totals.items())
        ],
    )


def parse_clock(value):
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def possible_slots(scheduled):
    if scheduled.utcoffset() is not None:
        return {scheduled.timestamp()}
    local = (scheduled.replace(tzinfo=PT, fold=fold) for fold in (0, 1))
    return {
        value.timestamp()
        for value in local
        if datetime.fromtimestamp(value.timestamp(), PT).replace(tzinfo=None)
        == scheduled
    }


def archive_exposure(db):
    """Count unique eligible dock assignments and cross-check their recording clocks."""
    first = [dict() for _ in THRESHOLDS]
    for a, b, vessel, scheduled, observed in db.execute("""
        SELECT departing_terminal_id, arriving_terminal_id, vessel_name,
               scheduled_departure, collected_at
        FROM vessel_snapshots WHERE in_service AND at_dock
          AND (departing_terminal_id, arriving_terminal_id) IN ((3,7),(7,3),(8,12),(12,8))
    """):
        scheduled, observed = parse_clock(scheduled), parse_clock(observed)
        if (
            scheduled is None
            or scheduled.utcoffset() is None
            or observed is None
            or observed.utcoffset() is None
        ):
            continue
        slot, receipt = scheduled.timestamp(), observed.timestamp()
        key = a, b, vessel, slot
        for threshold, assignments in zip(THRESHOLDS, first, strict=True):
            if receipt - slot >= threshold * 60:
                assignments[key] = min(receipt, assignments.get(key, receipt))

    actuals = defaultdict(set)
    eligible = first[0]
    for a, b, vessel, scheduled, actual in db.execute("""
        SELECT departing_terminal_id, arriving_terminal_id, vessel_name,
               scheduled_departure, actual_departure
        FROM sailing_events
    """):
        scheduled, actual = parse_clock(scheduled), parse_clock(actual)
        if scheduled is None:
            continue
        left = (
            actual.timestamp()
            if scheduled.utcoffset() is not None
            and actual is not None
            and actual.utcoffset() is not None
            else None
        )
        for slot in possible_slots(scheduled):
            key = a, b, vessel, slot
            if key in eligible:
                actuals[key].add(left)
    results = []
    for threshold, assignments in zip(THRESHOLDS, first, strict=True):
        counts = Counter(assigned_docked_trips=len(assignments))
        for key, observed in assignments.items():
            recorded = actuals.get(key, ())
            if len(recorded) != 1 or None in recorded:
                counts["no_unique_departure_clock"] += 1
                continue
            left = next(iter(recorded))
            if left <= observed:
                counts["departure_clock_at_or_before_dock_poll"] += 1
            elif left <= observed + 600:
                counts["departure_clock_within_next_ten_minutes"] += 1
            else:
                counts["departure_clock_more_than_ten_minutes_later"] += 1
        results.append(dict(threshold_minutes=threshold, **counts))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=20)
    parser.add_argument("--index", type=Path)
    args = parser.parse_args()
    if args.seeds < 1:
        parser.error("--seeds must be positive")
    result = {"simulation": simulation(args.seeds)}
    if args.index:
        with closing(
            sqlite3.connect(args.index.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            result["archive_dock_exposure"] = archive_exposure(db)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
