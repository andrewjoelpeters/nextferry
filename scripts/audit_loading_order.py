"""Replay the docked loading-order shadow against historical public observations."""

import argparse
import json
import sqlite3
from bisect import bisect_right
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from backend import next_sailings
from backend.replay import PT
from backend.serializers import DirectionalSailing, Vessel
from scripts.audit_departure_movement import epoch
from scripts.audit_docked_departures import distance_metres
from scripts.compare_departure_history import read_exports
from scripts.score_next_departure import first_forecast, load_movement, possible_epochs

DOCK_POLLS = """
WITH docked AS (
    SELECT collected_at, departing_terminal_id AS a, arriving_terminal_id AS b,
           vessel_name, unixepoch(scheduled_departure) AS scheduled
    FROM vessel_snapshots
    WHERE at_dock AND in_service AND unixepoch(scheduled_departure) IS NOT NULL
      AND (departing_terminal_id, arriving_terminal_id) IN ((3,7),(7,3),(8,12),(12,8))
)
SELECT collected_at, a, b FROM docked GROUP BY 1, 2, 3
HAVING count(DISTINCT vessel_name)=2 AND count(DISTINCT scheduled)=2
   AND min(scheduled)<unixepoch(collected_at)
   AND max(scheduled)<=unixepoch(collected_at)+1200
ORDER BY collected_at, a, b
"""


def space_captures(directory):
    captures = {}
    for path in directory.glob("sailing_space_*.jsonl"):
        local = datetime.strptime(path.stem, "sailing_space_%Y%m%d_%H%M%S")
        clock = local.replace(tzinfo=PT)
        if clock.utcoffset() == clock.replace(fold=1).utcoffset():
            captures[clock.timestamp()] = path
    return captures


def space_rows(path):
    rows = defaultdict(set)
    with path.open() as stream:
        for row in map(json.loads, stream):
            rows[
                row["DepartingTerminalID"],
                row["ArrivingTerminalID"],
                epoch(row["DepartureTime"]),
            ].add((row["VesselName"], row["DriveUpSpaceCount"], row["MaxSpaceCount"]))
    return rows


def reading(space, slot, vessel):
    matches = space.get(slot, ())
    if len(matches) != 1:
        return None, None, "ambiguous" if matches else "missing"
    name, remaining, capacity = next(iter(matches))
    if name != vessel:
        return None, None, "reassigned"
    if remaining is None or not capacity or not 0 <= remaining <= capacity:
        return None, capacity, "withheld"
    return remaining, capacity, "reported"


def docked_pair(directory, received, direction, issue):
    clock = datetime.fromtimestamp(received, PT)
    path = directory / f"vessels_{clock:%Y%m%d_%H%M%S}.jsonl"
    if not path.is_file():
        return []
    with path.open() as stream:
        vessels = [Vessel(**row) for row in map(json.loads, stream) if row["InService"]]
    pair = [
        v
        for v in vessels
        if v.at_dock
        and (v.departing_terminal_id, v.arriving_terminal_id) == direction
        and v.scheduled_departure
        and v.scheduled_departure.utcoffset() is not None
    ]
    if len(pair) != 2 or not all(
        v.timestamp
        and v.timestamp.utcoffset() is not None
        and issue - 180 <= v.timestamp.timestamp() <= issue
        and v.timestamp.timestamp() < received + 1
        and v.latitude is not None
        and v.longitude is not None
        and distance_metres(v.latitude, v.longitude, direction[0]) <= 500
        and sum(
            other.vessel_position_num == v.vessel_position_num
            and bool(set(v.route_name) & set(other.route_name))
            for other in vessels
        )
        == 1
        for v in pair
    ):
        return []
    return pair


def dock_estimates(pair, issue):
    schedules = {
        vessel.vessel_position_num: [
            DirectionalSailing(
                scheduled_departure=vessel.scheduled_departure,
                vessel_name=vessel.vessel_name,
                vessel_position_num=vessel.vessel_position_num,
                departing_terminal_id=vessel.departing_terminal_id,
                arriving_terminal_id=vessel.arriving_terminal_id,
                departing_terminal_name=vessel.departing_terminal_name,
                arriving_terminal_name=vessel.arriving_terminal_name,
            )
        ]
        for vessel in pair
    }
    with (
        patch.object(
            next_sailings,
            "current_time",
            return_value=datetime.fromtimestamp(issue, PT),
        ),
        patch.object(next_sailings, "get_vessel_positions", return_value=pair),
        patch.object(next_sailings, "get_docked_since", return_value=None),
        patch.object(next_sailings, "CACHED_DELAYS", {}),
        patch.object(next_sailings, "_last_predictions", {}),
    ):
        return next_sailings.get_next_sailings_by_boat(
            schedules, next_sailings.get_vessels_with_delays()
        )


def comparison_frames(pair, estimates, direction, issue, previous, current, space):
    frames = {previous: [], issue: []}
    for vessel in pair:
        rows = estimates[vessel.vessel_position_num]
        if len(rows) != 1 or not rows[0].vessel_at_dock:
            return None
        row = rows[0]
        slot = row.scheduled_departure.timestamp()
        n0, c0, s0 = reading(space[previous], (*direction, slot), row.vessel_name)
        n1, c1, s1 = reading(space[current], (*direction, slot), row.vessel_name)
        base = dict(
            origin=direction[0],
            destination=direction[1],
            scheduled=slot,
            vessel=row.vessel_name,
            departure=slot + 60 * (row.delay_in_minutes or 0),
            state="full" if n1 == 0 else "unknown",
        )
        frames[previous].append(
            dict(
                base,
                observed=previous,
                remaining=n0,
                capacity=c0,
                availability=s0,
                space_received_at=previous,
                state="full" if n0 == 0 else "unknown",
            )
        )
        frames[issue].append(
            dict(
                base,
                observed=issue,
                remaining=n1,
                capacity=c1,
                availability=s1,
                space_received_at=current,
                dock_observed=vessel.timestamp.timestamp(),
                points=[(previous, n0), (issue, n1)]
                if n0 is not None and n1 is not None
                else [],
            )
        )
    return frames


def departure_records(db):
    events = defaultdict(set)
    for a, b, name, scheduled, actual in db.execute("""
        SELECT departing_terminal_id, arriving_terminal_id, vessel_name,
               scheduled_departure, actual_departure FROM sailing_events
    """):
        if scheduled:
            slots = possible_epochs(scheduled)
            # A bare repeated-hour slot cannot certify a match in either fold.
            clock = epoch(actual) if len(slots) == 1 else None
            for slot in slots:
                events[a, b, slot].add((name, clock))
    return events


def compare(db, directory, exports=(), movement=None, *, strict_fleet_cutoff=False):
    captures = space_captures(directory)
    stamps = sorted(captures)
    events = departure_records(db)
    counts = Counter()
    changed = []
    export_cache = {}
    for receipt, a, b in db.execute(DOCK_POLLS):
        counts["candidate_fleet_polls"] += 1
        received = epoch(receipt)
        if received is None:
            continue
        # Historical polls came from separate requests. Match a space receipt
        # within ten seconds after the fleet poll and issue only after both.
        index = bisect_right(stamps, received + (0 if strict_fleet_cutoff else 10))
        if index < 2:
            counts["missing_fresh_space_pair"] += 1
            continue
        previous, current = stamps[index - 2 : index]
        issue = max(received, current)
        if issue - current > 90 or current - previous > 420:
            counts["missing_fresh_space_pair"] += 1
            continue
        pair = docked_pair(directory, received, (a, b), issue)
        if not pair:
            counts["missing_credible_dock_pair"] += 1
            continue
        frames = comparison_frames(
            pair,
            dock_estimates(pair, issue),
            (a, b),
            issue,
            previous,
            current,
            {stamp: space_rows(captures[stamp]) for stamp in (previous, current)},
        )
        if not frames:
            counts["assignment_unmatched"] += 1
            continue
        reference, _ = first_forecast(frames, issue, (a, b))
        candidate, signals = first_forecast(
            frames, issue, (a, b), loading_decision=issue
        )
        counts["unrankable_reference"] += reference is None
        counts["loading_eligible"] += signals["loading_order_eligible"]
        counts["ranked_without_loading_comparison"] += (
            reference is not None and not signals["loading_order_eligible"]
        )
        resolved = []
        details = []
        for row in frames[issue]:
            slot, name = row["scheduled"], row["vessel"]
            labels = events[a, b, slot]
            if len(labels) == 1:
                recorded_name, actual = next(iter(labels))
                if (
                    name == recorded_name
                    and actual is not None
                    and issue < actual <= issue + 14400
                ):
                    resolved.append((actual, name))
            details.append(
                dict(vessel=name, scheduled=slot, labels=sorted(labels, key=repr))
            )
        truth = (
            min(resolved)[1]
            if len(resolved) == 2 and resolved[0][0] != resolved[1][0]
            else None
        )
        counts["reference_with_pair_outcome"] += (
            reference is not None and truth is not None
        )
        if not signals["loading_order_changed"]:
            continue
        counts["changed"] += 1
        counts["changed_without_pair_outcome"] += truth is None
        counts["corrected"] += truth == candidate[2]
        counts["regressed"] += truth == reference[2]
        for row in details:
            name = row["vessel"]
            wall = datetime.fromtimestamp(row["scheduled"], PT).replace(tzinfo=None)
            if name not in export_cache and exports:
                export_cache[name] = read_exports(exports, name, date.min, date.max)[0]
            row["export_clocks"] = sorted(
                export_cache.get(name, {}).get(((a, b), wall), ())
            )
            if movement:
                row["movement_status"] = [
                    movement.get(
                        (a, b, clock, row["scheduled"], vessel), ("unavailable", ())
                    )[0]
                    for vessel, clock in row["labels"]
                ]
        changed.append(
            dict(
                issue=issue,
                direction=(a, b),
                reference=reference,
                candidate=candidate,
                recorded_first=truth,
                evidence=details,
            )
        )
    return {
        "strict_fleet_cutoff": strict_fleet_cutoff,
        "counts": counts,
        "changed": changed,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument("captures", type=Path)
    parser.add_argument("--vesselwatch", type=Path, nargs="+", default=())
    parser.add_argument("--departure-movement", type=Path)
    parser.add_argument(
        "--strict-fleet-cutoff",
        action="store_true",
        help="Use only space receipts at or before the fleet receipt",
    )
    args = parser.parse_args()
    movement = (
        load_movement(args.departure_movement) if args.departure_movement else None
    )
    with closing(
        sqlite3.connect(args.index.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        print(
            json.dumps(
                compare(
                    db,
                    args.captures,
                    args.vesselwatch,
                    movement,
                    strict_fleet_cutoff=args.strict_fleet_cutoff,
                ),
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
