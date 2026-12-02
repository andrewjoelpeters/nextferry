"""Replay overdue dock estimates with a recent, credible inbound position."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
from math import ceil
from pathlib import Path

from backend.config import CROSSING_TIME_MINUTES
from backend.inbound_position import arrival_ceiling, distance
from backend.next_sailings import _TURNAROUND_FLOOR
from backend.replay import PT
from scripts.capture_wsf_departure_history import history_departures
from scripts.check_publication_timing import epoch

THRESHOLDS = (0, 15, 30, 60)
MAX_TRANSITION_GAP = 360


def inbound_arrival_floor(previous, current, before, now, direction, route):
    """Earliest plausible arrival at the terminal area, from inbound movement."""
    prior_clock, dock_clock = epoch(previous["TimeStamp"]), epoch(current["TimeStamp"])
    if (
        prior_clock is None
        or dock_clock is None
        or not 0 <= now - dock_clock <= 180
        or dock_clock <= prior_clock
        or previous["VesselID"] != current["VesselID"]
        or previous["VesselName"] != current["VesselName"]
        or previous["AtDock"] is not False
        or current["AtDock"] is not True
        or not 0 < now - before <= MAX_TRANSITION_GAP
    ):
        return None
    origin, destination = direction
    if (previous["DepartingTerminalID"], previous["ArrivingTerminalID"]) != (
        destination,
        origin,
    ) or (current["DepartingTerminalID"], current["ArrivingTerminalID"]) != direction:
        return None
    inbound = previous["Latitude"], previous["Longitude"]
    dock = current["Latitude"], current["Longitude"]
    if (
        None in dock
        or distance(*dock, origin) > 500
        or arrival_ceiling(
            (destination, origin),
            inbound,
            previous["Speed"],
            prior_clock,
            epoch(previous["LeftDock"]),
            before,
            before,
            CROSSING_TIME_MINUTES[route] * 60,
        )
        is None
    ):
        return None

    # 18 m/s is a generous speed bound. The berth area begins 500 m out.
    remaining = distance(*inbound, origin) - 500
    if remaining <= 0:
        return None
    earliest = prior_clock + remaining / 18
    return earliest if earliest <= dock_clock else None


def compare(now, scheduled, dock_eta, inferred_arrival, route):
    """Compare the existing no-cache dock branch with the inferred arrival."""
    turnaround = _TURNAROUND_FLOOR[route] * 60
    baseline = scheduled + (now - scheduled) // 60 * 60
    if dock_eta is not None and dock_eta <= now < dock_eta + turnaround:
        baseline = scheduled + ceil((dock_eta + turnaround - scheduled) / 60) * 60
    if inferred_arrival is None or not now < inferred_arrival + turnaround:
        return baseline, baseline
    return baseline, max(
        baseline,
        scheduled + ceil((inferred_arrival + turnaround - scheduled) / 60) * 60,
    )


def frame(directory, received, vessel_id, name):
    stamp = datetime.fromtimestamp(received, PT)
    path = directory / f"vessels_{stamp:%Y%m%d_%H%M%S}.jsonl"
    if not path.is_file():
        return None
    with path.open() as source:
        matches = [
            row
            for row in map(json.loads, source)
            if row["VesselID"] == vessel_id or row["VesselName"] == name
        ]
    if (
        len(matches) != 1
        or matches[0]["InService"] is not True
        or (matches[0]["VesselID"], matches[0]["VesselName"]) != (vessel_id, name)
    ):
        return None
    return matches[0]


def previous_fleet_receipts(directory):
    """Use complete poll order, even if a poll has no matching vessel."""
    times = []
    for path in directory.glob("vessels_*.jsonl"):
        try:
            stamp = datetime.strptime(
                path.stem.removeprefix("vessels_"), "%Y%m%d_%H%M%S"
            ).replace(tzinfo=PT)
        except ValueError:
            continue
        if stamp.utcoffset() == stamp.replace(fold=1).utcoffset():
            times.append(stamp.timestamp())
    times.sort()
    return dict(zip(times[1:], times[:-1], strict=True))


def resolved_departures(actuals):
    """Exclude competing vessel assignments and cross-slot clock aliases."""
    names_by_slot = defaultdict(set)
    slots_by_clock = defaultdict(set)
    for (*slot, name), clocks in actuals.items():
        slot = tuple(slot)
        names_by_slot[slot].add(name)
        for clock in clocks:
            slots_by_clock[name, clock].add(slot)
    conflicts = {slot for slot, names in names_by_slot.items() if len(names) > 1}
    conflicts.update(key[:3] for key, clocks in actuals.items() if len(clocks) != 1)
    for slots in slots_by_clock.values():
        if len(slots) > 1:
            conflicts.update(slots)
    return {
        key: next(iter(clocks))
        for key, clocks in actuals.items()
        if key[:3] not in conflicts and len(clocks) == 1
    }, conflicts


def evaluate(db, directory, history):
    actuals = defaultdict(set)
    for slot, name, actual in history_departures(history):
        actuals[*slot, name].add(actual)

    visits = defaultdict(list)
    for (
        stamp,
        vessel_id,
        name,
        route,
        a,
        b,
        docked,
        scheduled,
        eta,
        left,
    ) in db.execute("""
        SELECT collected_at, vessel_id, vessel_name, route_abbrev,
               departing_terminal_id, arriving_terminal_id, at_dock,
               scheduled_departure, eta, left_dock
        FROM vessel_snapshots WHERE in_service=1
    """):
        received, slot, departure = epoch(stamp), epoch(scheduled), epoch(left)
        if received is None:
            continue
        visits[vessel_id].append(
            (received, name, route, a, b, docked, slot, epoch(eta))
        )
        if (
            not docked
            and slot is not None
            and departure is not None
            and departure <= received
        ):
            actuals[a, b, slot, name].add(departure)

    actuals, conflicts = resolved_departures(actuals)
    preceding = previous_fleet_receipts(directory)
    summary = defaultdict(Counter)
    changed = []
    for vessel_id, rows in visits.items():
        rows.sort(key=lambda row: row[0])
        seen = set()
        for index, row in enumerate(rows):
            now, name, route, a, b, docked, scheduled, eta = row
            if not docked or route not in _TURNAROUND_FLOOR or scheduled is None:
                continue
            slot = a, b, scheduled, name
            levels = [
                level
                for level in THRESHOLDS
                if now - scheduled >= level * 60 and (slot, level) not in seen
            ]
            if not levels:
                continue
            seen.update((slot, level) for level in levels)
            actual = actuals.get(slot)
            for level in levels:
                summary[level, route].update(
                    observed=1,
                    resolved_predeparture=actual is not None and actual > now,
                    leaves_within_10=actual is not None and 0 < actual - now <= 600,
                    already_left=actual is not None and actual <= now,
                    unresolved=actual is None,
                    conflicting_assignment=slot[:3] in conflicts,
                )
            if index == 0:
                continue
            before, prior_name, prior_route, pa, pb, prior_docked, prior_slot, _ = rows[
                index - 1
            ]
            if not (
                0 < now - before <= MAX_TRANSITION_GAP
                and preceding.get(now) == before
                and not prior_docked
                and prior_slot is not None
                and prior_name == name
                and prior_route == route
                and (pa, pb) == (b, a)
            ):
                continue
            previous, current = (
                frame(directory, before, vessel_id, name),
                frame(directory, now, vessel_id, name),
            )
            if previous is None or current is None:
                for level in levels:
                    summary[level, route]["missing_raw_transition"] += 1
                continue
            if (
                epoch(previous["ScheduledDeparture"]) != prior_slot
                or epoch(current["ScheduledDeparture"]) != scheduled
            ):
                for level in levels:
                    summary[level, route]["raw_slot_mismatch"] += 1
                continue
            inferred = inbound_arrival_floor(
                previous, current, before, now, (a, b), route
            )
            baseline, candidate = compare(now, scheduled, eta, inferred, route)
            if candidate == baseline:
                continue
            changed.append(
                dict(
                    direction=(a, b),
                    route=route,
                    vessel=name,
                    scheduled=scheduled,
                    received=now,
                    inbound_received=before,
                    inbound_source=epoch(previous["TimeStamp"]),
                    arrival_floor=inferred,
                    baseline=baseline,
                    candidate=candidate,
                    actual=actual,
                    thresholds=levels,
                )
            )
            for level in levels:
                counts = summary[level, route]
                counts["changed"] += 1
                if actual is None or actual <= now:
                    continue
                counts.update(
                    scored_changed=1,
                    baseline_abs_seconds=abs(actual - baseline),
                    candidate_abs_seconds=abs(actual - candidate),
                    baseline_over_10_early=actual - baseline > 600,
                    candidate_over_10_early=actual - candidate > 600,
                    baseline_over_5_late=baseline - actual > 300,
                    candidate_over_5_late=candidate - actual > 300,
                )
    return {
        "summary": [
            dict(threshold=level, route=route, **counts)
            for (level, route), counts in sorted(summary.items())
        ],
        "changed_forecasts": changed,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument("captures", type=Path)
    parser.add_argument("--wsf-history", type=Path, nargs="+", default=[])
    args = parser.parse_args()
    history = [
        json.loads(line)
        for path in args.wsf_history
        for line in path.read_text().splitlines()
        if line.strip()
    ]
    if not args.captures.is_dir():
        parser.error("Use the directory of original WSF JSONL captures")
    with closing(
        sqlite3.connect(f"{args.index.resolve().as_uri()}?mode=ro", uri=True)
    ) as db:
        print(json.dumps(evaluate(db, args.captures, history), indent=2))


if __name__ == "__main__":
    main()
