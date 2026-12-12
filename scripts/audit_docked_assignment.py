"""Evaluate an overdue assignment when a second boat is docked without a slot."""

import argparse
import csv
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

from backend.inbound_position import distance
from backend.replay import PT
from scripts.audit_vesselwatch_crossings import epoch, export_minutes
from scripts.compare_departure_history import read_exports, usable_clock, vessel_key

THRESHOLDS = (300, 600, 1800)
DIRECTIONS = {(8, 12), (12, 8)}


def unassigned_witness(
    fleet, origin, destination, scheduled, assigned_id, assigned_name, now
):
    identities = Counter(row.get("VesselID") for row in fleet)
    docked = []
    for row in fleet:
        source = epoch(row.get("TimeStamp"))
        latitude, longitude = row.get("Latitude"), row.get("Longitude")
        if (
            type(row.get("VesselID")) is int
            and identities[row["VesselID"]] == 1
            and row.get("AtDock") is True
            and row.get("InService") is True
            and row.get("DepartingTerminalID") == origin
            and "ed-king" in (row.get("OpRouteAbbrev") or ())
            and source is not None
            and 0 <= now - source <= 180
            and type(latitude) in (int, float)
            and type(longitude) in (int, float)
            and distance(latitude, longitude, origin) <= 500
        ):
            docked.append(row)
    if not any(
        row["VesselID"] == assigned_id
        and vessel_key(row.get("VesselName")) == vessel_key(assigned_name)
        and row.get("ArrivingTerminalID") == destination
        and epoch(row.get("ScheduledDeparture")) == scheduled
        for row in docked
    ):
        return None
    witnesses = [
        row["VesselName"]
        for row in docked
        if row["VesselID"] != assigned_id
        and "ScheduledDeparture" in row
        and row["ScheduledDeparture"] is None
        and "ArrivingTerminalID" in row
        and row["ArrivingTerminalID"] is None
        and row.get("VesselName")
    ]
    return witnesses[0] if len(witnesses) == 1 else None


def flags(db, captures, start, end):
    frames = defaultdict(list)
    for captured, identity, name, origin, destination, scheduled in db.execute(
        """SELECT collected_at,vessel_id,vessel_name,departing_terminal_id,
                  arriving_terminal_id,scheduled_departure FROM vessel_snapshots
           WHERE in_service AND at_dock AND route_abbrev='ed-king'
             AND unixepoch(collected_at)-unixepoch(scheduled_departure)>=?""",
        (min(THRESHOLDS) - 1,),
    ):
        received, scheduled_at = epoch(captured), epoch(scheduled)
        if (
            (origin, destination) in DIRECTIONS
            and received is not None
            and scheduled_at is not None
            and start <= datetime.fromtimestamp(scheduled_at, PT).date() <= end
            and name
        ):
            frames[received].append((identity, name, origin, destination, scheduled_at))
    results = {threshold: {} for threshold in THRESHOLDS}
    coverage = Counter(candidate_receipts=len(frames), unavailable_receipts=0)
    for received, assignments in sorted(frames.items()):
        local = datetime.fromtimestamp(received, PT)
        path = captures / f"vessels_{local:%Y%m%d_%H%M%S}.jsonl"
        if not usable_clock(local.replace(tzinfo=None)) or not path.is_file():
            coverage["unavailable_receipts"] += 1
            continue
        with path.open() as stream:
            fleet = [json.loads(line) for line in stream if line.strip()]
        for identity, name, origin, destination, scheduled in assignments:
            other = unassigned_witness(
                fleet, origin, destination, scheduled, identity, name, received
            )
            if other is None:
                continue
            for threshold in THRESHOLDS:
                if received - scheduled >= threshold:
                    results[threshold].setdefault(
                        (origin, destination, scheduled, name), (received, other)
                    )
    return results, coverage


def export_outcomes(paths, start, end):
    names = set()
    for path in paths:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, skipinitialspace=True)
            reader.fieldnames = [field.strip() for field in reader.fieldnames or []]
            names.update(vessel_key(row.get("Vessel")) for row in reader)
    outcomes = defaultdict(set)
    claims = defaultdict(set)
    for name in names - {""}:
        exports, _ = read_exports(
            paths,
            name,
            start - timedelta(days=1),
            end + timedelta(days=1),
            include_ambiguous_schedules=True,
            include_incomplete_actuals=True,
        )
        for (direction, wall), minutes in exports.items():
            key = *direction, wall.replace(tzinfo=PT).timestamp()
            for minute in minutes:
                clocks = export_minutes(wall, minute) if minute is not None else ()
                for stamp in clocks:
                    claims[direction, name, stamp].add(wall)
                if usable_clock(wall) and start <= wall.date() <= end:
                    outcomes[key].update((name, stamp) for stamp in clocks)
                    if not clocks:
                        outcomes[key].add((name, None))
    shared = {
        slot
        for slot, labels in outcomes.items()
        if any(len(claims[slot[:2], name, stamp]) > 1 for name, stamp in labels)
    }
    return outcomes, shared


def compare_export(outcomes, indexed, assigned, unassigned, issued):
    if len(outcomes) != 1:
        return "unresolved_export", "unresolved_export"
    vessel, minute = next(iter(outcomes))
    if minute is None:
        return "unresolved_export", "unresolved_export"
    identity = {
        vessel_key(assigned): "assigned",
        vessel_key(unassigned): "unassigned",
    }.get(vessel, "third")
    timing = (
        "later"
        if issued < minute
        else "earlier"
        if issued >= minute + 60
        else "minute_overlap"
    )
    index_status = "missing"
    if indexed:
        index_status = (
            "agrees" if indexed == {(vessel, minute)} else "disagrees_or_unresolved"
        )
    return f"{identity}_{timing}", index_status


def audit(db, captures, paths, start, end):
    found, coverage = flags(db, captures, start, end)
    actuals, shared_minutes = export_outcomes(paths, start, end)
    indexed = defaultdict(set)
    for origin, destination, scheduled, name, actual in db.execute(
        """SELECT departing_terminal_id,arriving_terminal_id,scheduled_departure,vessel_name,actual_departure
           FROM sailing_events WHERE departing_terminal_id IN (8,12)"""
    ):
        stamp, clock = epoch(scheduled, assume_pacific=True), epoch(actual)
        if stamp is not None:
            indexed[origin, destination, stamp].add(
                (
                    vessel_key(name),
                    int(clock // 60) * 60
                    if clock is not None and epoch(scheduled) is not None
                    else None,
                )
            )
    results = {}
    for threshold, group in found.items():
        counts = Counter(flags=len(group), without_indexed_row=0)
        rows = []
        for key, (received, other) in sorted(
            group.items(), key=lambda item: item[1][0]
        ):
            slot, vessel = key[:3], key[3]
            if slot in shared_minutes:
                verdict, source = "shared_export_minute", "unresolved_export"
            else:
                verdict, source = compare_export(
                    actuals[slot], indexed[slot], vessel, other, received
                )
            counts[verdict] += 1
            counts[f"index_{source}"] += 1
            counts["without_indexed_row"] += not indexed[slot]
            rows.append(
                dict(
                    slot=slot,
                    assigned=vessel,
                    unassigned=other,
                    received=received,
                    outcome=verdict,
                    index=source,
                    vesselwatch_minutes=sorted(actuals[slot], key=repr),
                )
            )
        results[threshold // 60] = dict(counts=counts, rows=rows)
    return dict(coverage=coverage, thresholds_minutes=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument("captures", type=Path)
    parser.add_argument("vesselwatch", type=Path, nargs="+")
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--through", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    if args.through < args.start:
        parser.error("--through must be on or after --start")
    with closing(
        sqlite3.connect(args.index.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        result = audit(db, args.captures, args.vesselwatch, args.start, args.through)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
