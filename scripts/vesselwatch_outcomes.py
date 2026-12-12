"""Join operator export minutes to unique exact directional slots."""

import csv
from collections import defaultdict
from datetime import datetime, time, timedelta

from backend.replay import PT
from scripts.compare_departure_history import read_exports, usable_clock, vessel_key


def export_minutes(scheduled, clock):
    wall = datetime.combine(scheduled.date(), time.fromisoformat(clock))
    candidates = set()
    for day in (-1, 0, 1):
        candidate = wall + timedelta(days=day)
        if not -1800 <= (candidate - scheduled).total_seconds() <= 6 * 3600:
            continue
        for fold in (0, 1):
            stamp = candidate.replace(tzinfo=PT, fold=fold).timestamp()
            if datetime.fromtimestamp(stamp, PT).replace(tzinfo=None) == candidate:
                candidates.add(stamp)
    return candidates


def export_outcomes(paths, start, end):
    names = set()
    for path in paths:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, skipinitialspace=True)
            reader.fieldnames = [field.strip() for field in reader.fieldnames or []]
            names.update(vessel_key(row.get("Vessel")) for row in reader)
    outcomes = defaultdict(set)
    claims = defaultdict(set)
    for name in names:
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
                clocks = (
                    export_minutes(wall, minute) if name and minute is not None else ()
                )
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
