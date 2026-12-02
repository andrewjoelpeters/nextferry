"""Compare one- and five-minute vessel evidence on the same recorded departures."""

import argparse
import json
import sqlite3
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from itertools import groupby
from pathlib import Path
from statistics import median

from backend.config import TRACKED_DIRECTIONS
from backend.replay import PT
from scripts.audit_departure_movement import (
    MAX_GAP,
    SEARCH,
    Position,
    crosscheck,
    epoch,
)
from scripts.score_next_departure import possible_epochs

BRACKET_STATUSES = {
    "supported_clock",
    "clock_near_position_bracket",
    "movement_outside_clock_bracket",
}


def read_rows(db, start, end, *, minute):
    if minute:
        return db.execute(
            """
            SELECT vessel_id, received_at, reported_at, origin, destination,
                   scheduled, at_dock, latitude, longitude, ambiguous
            FROM departure_positions
            WHERE poll_minute BETWEEN ? AND ? AND received_at BETWEEN ? AND ?
            ORDER BY vessel_id, received_at
            """,
            (int(start // 60), int(end // 60), start, end),
        )
    rows = db.execute(
        """
        SELECT vessel_id, position_received_at, position_reported_at,
               departing_terminal_id, arriving_terminal_id, scheduled_departure,
               at_dock, latitude, longitude, NOT in_service
        FROM vessel_snapshots
        WHERE unixepoch(position_received_at) BETWEEN ? AND ?
        ORDER BY vessel_id
        """,
        (start - 1, end + 1),
    )
    # unixepoch without subsec has whole-second precision on deployed SQLite.
    return (
        row
        for row in rows
        if (receipt := epoch(row[1])) is not None and start <= receipt <= end
    )


def stream(rows, *, minute, tracked_vessels=()):
    health = Counter()
    extent = [float("inf"), float("-inf")]
    tracks = {}
    for vessel, receipts in groupby(rows, key=lambda row: row[0]):
        receipts = list(receipts)
        if not minute:
            receipts.sort(key=lambda row: epoch(row[1]))
        if (
            not minute
            and vessel not in tracked_vessels
            and not any((row[3], row[4]) in TRACKED_DIRECTIONS for row in receipts)
        ):
            continue
        samples = []
        last_receipt = last_source = None
        report_indices = {}
        for (
            _,
            received,
            reported,
            origin,
            dest,
            slot,
            docked,
            lat,
            lon,
            blocked,
        ) in receipts:
            if not minute:
                received, reported, slot = epoch(received), epoch(reported), epoch(slot)
            if received is None:
                health["unplaced_receipt"] += 1
                continue
            if minute or (origin, dest) in TRACKED_DIRECTIONS:
                extent = [min(extent[0], received), max(extent[1], received)]
            health["rows"] += 1
            if last_receipt is not None and received - last_receipt > MAX_GAP:
                health["gaps_over_seven_minutes"] += 1
                if samples and samples[-1].assignment:
                    samples.append(Position(samples[-1].stamp, (), False, 0, 0))
            last_receipt = received
            if blocked:
                health["blocked_rows"] += 1
            if reported is None:
                if not blocked:
                    health["missing_source_clock"] += 1
            elif not 0 <= received - reported <= 180:
                health["stale_or_future_rows"] += 1
            else:
                assigned = (origin, dest) in TRACKED_DIRECTIONS and None not in (
                    slot,
                    docked,
                    lat,
                    lon,
                )
                if blocked or not assigned:
                    if not blocked:
                        health["unassigned_or_incomplete_rows"] += 1
                    sample = Position(reported, (), False, 0, 0)
                else:
                    sample = Position(reported, (origin, dest, slot), docked, lat, lon)
                if (prior_index := report_indices.get(reported)) is not None:
                    prior = samples[prior_index]
                    if prior != sample:
                        samples[prior_index] = Position(reported, (), False, 0, 0)
                        health["conflicting_source_clock"] += 1
                    else:
                        health["repeated_source_clock"] += 1
                if last_source is not None and reported < last_source:
                    health["source_clock_reversed"] += 1
                else:
                    if reported != last_source:
                        last_source = reported
                        report_indices[reported] = len(samples)
                        samples.append(sample)
                    continue
            if samples and samples[-1].assignment:
                samples.append(Position(samples[-1].stamp, (), False, 0, 0))
        tracks[vessel] = ([sample.stamp for sample in samples], samples)
    return tracks, health, extent


def movement_at(track, assignment, actual):
    clocks, samples = track
    first = bisect_left(clocks, actual - SEARCH)
    last = bisect_right(clocks, actual + SEARCH)
    status, witnesses = crosscheck(
        samples[first:last], assignment, actual, exact_dock=True
    )
    return status, witnesses[:2] if status in BRACKET_STATUSES else None


def summarize(pairs):
    counts = Counter(both=0, minute_only=0, five_minute_only=0, neither=0)
    overlapping_widths = []
    disjoint = 0
    minute_states = Counter()
    five_minute_states = Counter()
    for (minute_status, minute_window), (five_status, five_window) in pairs:
        minute_states[minute_status] += 1
        five_minute_states[five_status] += 1
        if minute_window is not None and five_window is not None:
            counts["both"] += 1
            m_start, m_end = minute_window
            s_start, s_end = five_window
            if max(m_start, s_start) <= min(m_end, s_end):
                overlapping_widths.append((m_end - m_start, s_end - s_start))
            else:
                disjoint += 1
        elif minute_window is not None:
            counts["minute_only"] += 1
        elif five_window is not None:
            counts["five_minute_only"] += 1
        else:
            counts["neither"] += 1
    delta = [five - minute for minute, five in overlapping_widths]
    return dict(
        compared=len(pairs),
        brackets=counts,
        minute_clock_status=minute_states,
        five_minute_clock_status=five_minute_states,
        disjoint_brackets=disjoint,
        shared_overlapping_width_seconds=dict(
            compared=len(overlapping_widths),
            minute_median=median(row[0] for row in overlapping_widths)
            if delta
            else None,
            five_minute_median=median(row[1] for row in overlapping_widths)
            if delta
            else None,
            median_paired_reduction=median(delta) if delta else None,
            narrower=sum(d > 0 for d in delta),
            unchanged=sum(d == 0 for d in delta),
            wider=sum(d < 0 for d in delta),
        ),
    )


def compare(db, start, end, *, departures=None):
    required = {"departure_positions", "vessel_snapshots"}
    tables = {
        table
        for (table,) in db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    if not required <= tables:
        raise ValueError(
            "Use a collector database that contains both position archives"
        )
    minute, minute_health, minute_extent = stream(
        read_rows(db, start - SEARCH, end + SEARCH, minute=True), minute=True
    )
    sparse, sparse_health, sparse_extent = stream(
        read_rows(db, start - SEARCH, end + SEARCH, minute=False),
        minute=False,
        tracked_vessels=minute,
    )
    overlap_start = max(minute_extent[0], sparse_extent[0]) + SEARCH
    overlap_end = min(minute_extent[1], sparse_extent[1]) - SEARCH
    if overlap_start > overlap_end:
        raise ValueError(
            "Position archives do not have a shared window with 18-minute margins"
        )
    groups = defaultdict(list)
    cohort = Counter()
    events = defaultdict(set)
    in_range = set()
    for vessel, name, a, b, slot, actual in db.execute(
        """
        SELECT vessel_id, vessel_name, departing_terminal_id, arriving_terminal_id,
               scheduled_departure, actual_departure
        FROM sailing_events
        """
    ):
        if (a, b) not in TRACKED_DIRECTIONS or not slot:
            continue
        slots = possible_epochs(slot)
        clock = epoch(actual) if len(slots) == 1 else None
        actual_in_range = actual and any(
            start <= t < end for t in possible_epochs(actual)
        )
        for scheduled in slots:
            key = (vessel, a, b, scheduled)
            events[key].add((name, clock))
            if actual_in_range:
                in_range.add(key)
    for (vessel, a, b, slot), clocks in events.items():
        if (vessel, a, b, slot) not in in_range:
            continue
        cohort["indexed_assignments"] += 1
        if len(clocks) != 1:
            cohort["conflicting_or_unplaced_clock"] += 1
            continue
        name, actual = next(iter(clocks))
        if not name or actual is None:
            cohort["conflicting_or_unplaced_clock"] += 1
            continue
        if not overlap_start <= actual <= overlap_end:
            cohort["outside_shared_window"] += 1
            continue
        assignment = (a, b, slot)
        fast = movement_at(minute.get(vessel, ((), ())), assignment, actual)
        slow = movement_at(sparse.get(vessel, ((), ())), assignment, actual)
        groups[a, b].append((fast, slow))
        if departures is not None:
            departures.append((assignment, name, fast[1], slow[1]))
    return dict(
        cohort=cohort,
        shared_receipt_window=[max(start, overlap_start), min(end, overlap_end)],
        minute_receipts=minute_health,
        five_minute_receipts=sparse_health,
        total=summarize([pair for pairs in groups.values() for pair in pairs]),
        by_direction={
            f"{a}-{b}": summarize(groups[a, b]) for a, b in sorted(TRACKED_DIRECTIONS)
        },
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--through", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    if args.through < args.start:
        parser.error("--through must be on or after --start")
    start = datetime.combine(args.start, time(3), PT).timestamp()
    end = datetime.combine(args.through + timedelta(days=1), time(3), PT).timestamp()
    with closing(
        sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("BEGIN")
        try:
            print(json.dumps(compare(db, start, end), indent=2))
        except ValueError as error:
            parser.error(str(error))


if __name__ == "__main__":
    main()
