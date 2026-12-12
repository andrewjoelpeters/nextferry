"""Compare a position-based arrival ceiling on public inbound crossings."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
from math import isfinite
from pathlib import Path

from backend.config import CROSSING_TIME_MINUTES
from backend.inbound_position import arrival_ceiling
from backend.next_sailings import predict_eta_bounded_delay
from backend.replay import PT
from scripts.replay_inbound_eta_guard import (
    add_archive_reader,
    cases,
    clock,
    error_counts,
    seasonal_block,
)


def capture_position(captures, case):
    from scripts.backtest_wsf_delay_notices import epoch

    receipt, _, a, b, slot, left, _ = case.poll
    when = datetime.fromtimestamp(receipt, PT)
    path = captures / f"vessels_{when:%Y%m%d_%H%M%S}.jsonl"
    if not path.is_file():
        return None
    with path.open() as stream:
        matches = {
            (
                epoch(row.get("TimeStamp")),
                row["Latitude"],
                row["Longitude"],
                row["Speed"],
            )
            for row in map(json.loads, stream)
            if row["VesselName"] == case.vessel
            and row["InService"]
            and not row["AtDock"]
            and (row["DepartingTerminalID"], row["ArrivingTerminalID"]) == (a, b)
            and epoch(row["ScheduledDeparture"]) == slot
            and epoch(row["LeftDock"]) == left
        }
    if len(matches) != 1:
        return None
    source, lat, lon, speed = matches.pop()
    if source is None or not 0 <= receipt - source <= 180:
        return None
    return source, lat, lon, speed


def legacy_positions(db):
    from scripts.backtest_wsf_delay_notices import epoch

    series = defaultdict(set)
    for vessel, seen, a, b, scheduled, left, lat, lon, speed in db.execute("""
        SELECT vessel_name, collected_at, departing_terminal_id, arriving_terminal_id,
               scheduled_departure, left_dock, latitude, longitude, speed
        FROM vessel_snapshots WHERE in_service AND NOT at_dock
    """):
        if (receipt := epoch(seen)) is not None:
            series[vessel, receipt, a, b, epoch(scheduled), epoch(left)].add(
                (receipt, lat, lon, speed)
            )
    return {key: records.pop() for key, records in series.items() if len(records) == 1}


def movement_windows(path):
    evidence = {}
    with path.open() as stream:
        for row in map(json.loads, stream):
            key = tuple(
                row[name]
                for name in ("origin", "destination", "scheduled", "vessel", "actual")
            )
            status, clocks = row["status"], tuple(row["position_clocks"])
            if status == "supported_clock" and (
                len(clocks) != 3
                or not all(isfinite(t) for t in clocks)
                or not clocks[0] <= row["actual"] <= clocks[1] < clocks[2]
            ):
                raise ValueError(f"Invalid supported departure window for {key}")
            if key in evidence and evidence[key] != (status, clocks):
                raise ValueError(f"Conflicting departure movement evidence for {key}")
            evidence[key] = status, clocks
    return {
        key: clocks[:2]
        for key, (status, clocks) in evidence.items()
        if status == "supported_clock"
    }


def count_window(stats, window, cutoff, baseline, candidate, actual):
    stats["scored"] += 1
    recorded_correction = baseline - actual > 600 >= candidate - actual
    recorded_regression = candidate - actual < -300 <= baseline - actual
    supported = window is not None and cutoff < window[0]
    stats["supported"] += supported
    stats["recorded_corrections_without_window"] += (
        recorded_correction and not supported
    )
    stats["recorded_new_early5_without_window"] += recorded_regression and not supported
    if not supported or candidate >= baseline:
        return
    lower, upper = window
    stats["recorded_corrections_with_window"] += recorded_correction
    stats["recorded_new_early5_with_window"] += recorded_regression
    # A >10m late correction requires candidate-600 <= actual < baseline-600.
    stats["possible_corrections"] += upper >= candidate - 600 and lower < baseline - 600
    stats["certain_corrections"] += lower >= candidate - 600 and upper < baseline - 600
    # A new >5m early miss requires candidate+300 < actual <= baseline+300.
    stats["possible_new_early5"] += upper > candidate + 300 and lower <= baseline + 300
    stats["certain_new_early5"] += lower > candidate + 300 and upper <= baseline + 300


def compare(seasonal, summer, captures, lead, *, windows=None):
    totals = defaultdict(Counter)
    examples = {}
    sensitivity = defaultdict(Counter)
    for path, legacy in ((seasonal, False), (summer, True)):
        with closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            coordinates = legacy_positions(db) if legacy else None
            for case in cases(db, lead):
                receipt, docked, a, b, assigned, left, eta = case.poll
                issue = case.scheduled - lead * 60
                if (
                    docked
                    or (a, b) == case.direction
                    or left is None
                    or eta is None
                    or eta < issue
                    or eta <= left
                    or case.replacement is not None
                ):
                    continue
                block = "June–July" if legacy else seasonal_block(case.scheduled)
                stats = totals[block]
                stats["issued"] += 1
                position = (
                    coordinates.get((case.vessel, receipt, a, b, assigned, left))
                    if legacy
                    else capture_position(captures, case)
                )
                ceiling = None
                if position:
                    source, lat, lon, speed = position
                    ceiling = arrival_ceiling(
                        (a, b),
                        (lat, lon),
                        speed,
                        source,
                        left,
                        receipt,
                        issue,
                        CROSSING_TIME_MINUTES[case.route] * 60,
                    )
                stats["position_available"] += ceiling is not None
                baseline = case.baseline
                candidate = baseline
                if ceiling is not None and ceiling < eta:
                    trace = predict_eta_bounded_delay(
                        (left - assigned) // 60,
                        clock(ceiling),
                        clock(case.scheduled),
                        case.route,
                        arrival_source="estimated_crossing",
                    )
                    candidate = min(baseline, trace.predicted_departure.timestamp())
                stats["changed"] += candidate != baseline
                if case.actual is None:
                    continue
                if windows is not None:
                    count_window(
                        sensitivity[block],
                        windows.get(
                            (*case.direction, case.scheduled, case.vessel, case.actual)
                        ),
                        issue,
                        baseline,
                        candidate,
                        case.actual,
                    )
                stats["scored"] += 1
                error_counts(stats, "baseline", baseline - case.actual)
                error_counts(stats, "candidate", candidate - case.actual)
                stats["scored_changed"] += candidate != baseline
                stats["new_early5"] += (
                    candidate - case.actual < -300 <= baseline - case.actual
                )
                if baseline - case.actual > 600 >= candidate - case.actual:
                    examples.setdefault(
                        block,
                        dict(
                            vessel=case.vessel,
                            scheduled=case.scheduled,
                            issue=issue,
                            origin=b,
                            destination=a,
                            position_source=source,
                            eta=eta,
                            position_ceiling=ceiling,
                            baseline=baseline,
                            candidate=candidate,
                            actual=case.actual,
                        ),
                    )
    report = {"lead_minutes": lead, "blocks": totals, "examples": examples}
    if windows is not None:
        report["departure_window_sensitivity"] = sensitivity
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seasonal", type=Path)
    parser.add_argument("summer", type=Path)
    parser.add_argument("captures", type=Path)
    parser.add_argument(
        "--reader-worktree", type=Path, help="Checkout with the PR #146 archive reader"
    )
    parser.add_argument("--lead", type=int, choices=(5, 10, 15), default=15)
    parser.add_argument(
        "--departure-movement", type=Path, help="Per-departure movement audit JSONL"
    )
    args = parser.parse_args()
    add_archive_reader(args.reader_worktree)
    print(
        json.dumps(
            compare(
                args.seasonal,
                args.summer,
                args.captures,
                args.lead,
                windows=movement_windows(args.departure_movement)
                if args.departure_movement
                else None,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
