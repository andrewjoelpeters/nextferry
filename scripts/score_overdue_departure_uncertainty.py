"""Compare keeping the countdown, withholding it, or preferring the other ferry."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from backend.database import init_db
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


def archive_exposure(db):
    """Count unique eligible dock assignments and cross-check their recording clocks."""
    # The seasonal index fields contain explicit offsets. Exclude a bare clock
    # rather than letting SQLite interpret a Pacific wall time as UTC.
    zoned = "GLOB '*[+-][0-9][0-9]:[0-9][0-9]' OR {} GLOB '*Z'"

    def known(column):
        return f"({column} " + zoned.format(column) + ")"

    first = [dict() for _ in THRESHOLDS]
    for a, b, vessel, scheduled, observed in db.execute(f"""
        SELECT departing_terminal_id, arriving_terminal_id, vessel_name,
               unixepoch(scheduled_departure), unixepoch(collected_at)
        FROM vessel_snapshots WHERE in_service AND at_dock
          AND {known("scheduled_departure")} AND {known("collected_at")}
          AND (departing_terminal_id, arriving_terminal_id) IN ((3,7),(7,3),(8,12),(12,8))
        ORDER BY unixepoch(collected_at)
    """):
        if scheduled is None or observed is None:
            continue
        for threshold, assignments in zip(THRESHOLDS, first, strict=True):
            if observed - scheduled >= threshold * 60:
                assignments.setdefault((a, b, vessel, scheduled), observed)

    actuals = defaultdict(set)
    for a, b, vessel, scheduled, actual in db.execute(f"""
        SELECT departing_terminal_id, arriving_terminal_id, vessel_name,
               unixepoch(scheduled_departure), unixepoch(actual_departure)
        FROM sailing_events WHERE {known("scheduled_departure")} AND {known("actual_departure")}
    """):
        if scheduled is not None and actual is not None:
            actuals[a, b, vessel, scheduled].add(actual)
    results = []
    for threshold, assignments in zip(THRESHOLDS, first, strict=True):
        counts = Counter(assigned_docked_trips=len(assignments))
        for key, observed in assignments.items():
            recorded = actuals.get(key, ())
            if len(recorded) != 1:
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
