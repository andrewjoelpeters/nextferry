"""Replay an inbound-position disagreement and compare earlier departure estimates."""

import argparse
import json
import sqlite3
from bisect import bisect_left
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
from functools import lru_cache
from math import isfinite
from pathlib import Path

from backend.next_sailings import predict_eta_bounded_delay
from backend.position_disagreement import Frame, disagreement_arrival
from backend.replay import PT
from scripts.replay_inbound_eta_guard import (
    add_archive_reader,
    cases,
    clock,
    guarded,
    seasonal_block,
)
from scripts.replay_inbound_position import count_window, movement_windows


@lru_cache(maxsize=512)
def captured_frames(captures, receipt):
    from scripts.backtest_wsf_delay_notices import epoch

    when = datetime.fromtimestamp(receipt, PT)
    if when.utcoffset() != when.replace(fold=1 - when.fold).utcoffset():
        return {}
    path = captures / f"vessels_{when:%Y%m%d_%H%M%S}.jsonl"
    if not path.is_file():
        return {}
    rows = defaultdict(list)
    with path.open() as stream:
        for row in map(json.loads, stream):
            rows[row["VesselName"]].append(row)
    frames = {}
    for vessel, reports in rows.items():
        # A duplicate leaves the vessel's position at this receipt ambiguous.
        if len(reports) != 1:
            continue
        row = reports[0]
        source = epoch(row.get("TimeStamp"))
        lat, lon, speed = row.get("Latitude"), row.get("Longitude"), row.get("Speed")
        if (
            not row["InService"]
            or source is None
            or not 0 <= receipt - source <= 180
            or not all(
                isinstance(v, (int, float)) and isfinite(v) for v in (lat, lon, speed)
            )
        ):
            continue
        assignment = (
            row["DepartingTerminalID"],
            row["ArrivingTerminalID"],
            epoch(row.get("ScheduledDeparture")),
        )
        frames[vessel] = Frame(source, lat, lon, speed, assignment, row["AtDock"])
    return frames


def candidate_departure(case, prior_frames, latest):
    _, _, origin, destination, assigned, left, _ = case.poll
    if (origin, destination) != case.direction[::-1]:
        return None
    arrival = disagreement_arrival(
        (origin, destination, assigned), prior_frames, latest
    )
    if arrival is None:
        return None
    evidence = prior_frames[-1]
    departure_delay = (
        max(0, (left - assigned) // 60)
        if left is not None and left <= evidence.source
        else 0
    )
    trace = predict_eta_bounded_delay(
        departure_delay,
        clock(arrival),
        clock(case.scheduled),
        case.route,
    )
    return trace.predicted_departure.timestamp()


def compare(db, captures, lead, windows):
    receipts = [
        stamp
        for (stamp,) in db.execute(
            "SELECT DISTINCT unixepoch(collected_at) FROM vessel_snapshots ORDER BY 1"
        )
        if stamp is not None
    ]
    totals = defaultdict(Counter)
    changed = []
    for case in cases(db, lead):
        if case.poll[2:4] != case.direction[::-1]:
            continue
        receipt = case.poll[0]
        issue = case.scheduled - lead * 60
        period = seasonal_block(case.scheduled)
        stats = totals[period]
        stats["inbound_forecasts"] += 1
        stats["inbound_with_outcome"] += case.actual is not None
        baseline = (
            case.baseline
            if case.replacement is None
            else guarded(
                case.scheduled,
                case.assigned,
                case.left,
                case.route,
                case.replacement,
                6,
            )
        )
        if case.actual is not None:
            stats["baseline_recorded_late10"] += baseline - case.actual > 600
            stats["baseline_recorded_early10"] += baseline - case.actual < -600
        latest = captured_frames(captures, receipt).get(case.vessel)
        if latest is None:
            continue
        stats["fresh_position"] += 1
        history = receipts[
            bisect_left(receipts, receipt - 1440) : bisect_left(receipts, receipt)
        ]
        prior = [captured_frames(captures, seen).get(case.vessel) for seen in history]
        candidate = candidate_departure(case, prior, latest)
        if candidate is None:
            continue
        if candidate >= baseline:
            continue
        stats["earlier_estimates"] += 1
        entry = dict(
            period=period,
            vessel=case.vessel,
            direction=case.direction,
            issue=issue,
            scheduled=case.scheduled,
            baseline=baseline,
            candidate=candidate,
            actual=case.actual,
        )
        changed.append(entry)
        if case.actual is None:
            stats["unknown_changed_outcome"] += 1
            continue

        stats["scored_changes"] += 1
        key = (*case.direction, case.scheduled, case.vessel, case.actual)
        for offset in (0, 5, 10):
            # An offset is a sensitivity check. Never make the original estimate later.
            adjusted = min(baseline, candidate + offset * 60)
            baseline_error, adjusted_error = (
                baseline - case.actual,
                adjusted - case.actual,
            )
            stats[f"offset_{offset}_recorded_late10_removed"] += (
                baseline_error > 600 >= adjusted_error
            )
            for threshold in (5, 10):
                stats[f"offset_{offset}_recorded_new_early{threshold}"] += (
                    adjusted_error < -threshold * 60 <= baseline_error
                )
            counts = Counter()
            count_window(
                counts, windows.get(key), issue, baseline, adjusted, case.actual
            )
            for metric, count in counts.items():
                stats[f"offset_{offset}_window_{metric}"] += count
    return dict(lead_minutes=lead, totals=totals, changes=changed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument("captures", type=Path)
    parser.add_argument("--reader-worktree", type=Path, required=True)
    parser.add_argument("--movement-windows", type=Path)
    parser.add_argument("--lead", type=int, nargs="+", default=[15])
    args = parser.parse_args()
    if not args.captures.is_dir() or any(lead < 1 for lead in args.lead):
        parser.error("supply a capture directory and positive lead minutes")
    add_archive_reader(args.reader_worktree)
    windows = movement_windows(args.movement_windows) if args.movement_windows else {}
    with closing(
        sqlite3.connect(args.index.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        results = [compare(db, args.captures, lead, windows) for lead in args.lead]
    print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
