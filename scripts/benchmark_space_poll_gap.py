"""Compare a reset and one missing reading on minute-cadence WSF archives."""

import argparse
import json
import sqlite3
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from itertools import pairwise
from pathlib import Path

from backend.config import TRACKED_DIRECTIONS
from backend.drive_on import forecast
from backend.replay import PT
from scripts.check_publication_timing import epoch

LEAD_SECONDS = 5 * 60


def space_count(reports, vessel, capacity):
    if len(reports) == 1:
        name, count, deck = next(iter(reports))
        if (
            name == vessel
            and deck == capacity
            and type(count) is int
            and 0 <= count <= capacity
        ):
            return count
    return None


def compare_drop(points, scheduled, recovered_reads):
    # Keep the latest actual count in both policies. Simulate a single failed
    # poll before it and do not invent a replacement count for the missing poll.
    window = points[-(recovered_reads + 2) :]
    if len(window) != recovered_reads + 2 or not all(
        45 <= b[0] - a[0] <= 90 for a, b in pairwise(window)
    ):
        return None
    now = points[-1][0]
    return {
        "intact": forecast(points, now, scheduled),
        "reset": forecast(points[-recovered_reads:], now, scheduled),
        "bridge": forecast(
            points[: -(recovered_reads + 1)] + points[-recovered_reads:], now, scheduled
        ),
    }


def observed_outcome(frames, cutoff, assignment, vessel, capacity, issue):
    if len(assignment) != 1:
        return "unresolved"
    departure_vessel, departure = next(iter(assignment))
    if departure_vessel != vessel or departure is None or departure <= cutoff:
        return "unresolved"
    positives = [issue]
    zero = missing = False
    for stamp, reports in frames:
        if not cutoff < stamp < departure:
            continue
        if not reports:
            missing = True
            continue
        if len(reports) != 1:
            return "unresolved"
        name, count, deck = next(iter(reports))
        if name != vessel or deck != capacity:
            return "unresolved"
        if type(count) is not int or not 0 <= count <= capacity:
            missing = True
            continue
        if count == 0:
            zero = True
        else:
            positives.append(stamp)
    if zero:
        return "later_zero"
    if (
        not missing
        and len(positives) > 1
        and departure - positives[-1] <= 90
        and all(b - a <= 120 for a, b in pairwise(positives))
    ):
        return "positive_near_departure"
    return "unresolved"


def score(db, start, end):
    assignments = defaultdict(set)
    for origin, destination, scheduled, vessel, actual in db.execute(
        """SELECT departing_terminal_id,arriving_terminal_id,scheduled_departure,
           vessel_name,actual_departure FROM sailing_events
           WHERE unixepoch(scheduled_departure) BETWEEN ? AND ?""",
        (start - 1, end),
    ):
        stamp = epoch(scheduled)
        if stamp is not None and start <= stamp < end:
            assignments[origin, destination, stamp].add((vessel, epoch(actual)))
    by_slot = defaultdict(lambda: defaultdict(set))
    unknown_clock = set()
    for origin, destination, scheduled, received, vessel, count, deck in db.execute(
        """SELECT departing_terminal_id,arriving_terminal_id,departure_time,collected_at,
           vessel_name,drive_up_space_count,max_space_count FROM sailing_space_snapshots
           WHERE unixepoch(departure_time) BETWEEN ? AND ?""",
        (start - 1, end),
    ):
        scheduled_at = epoch(scheduled)
        if (
            (origin, destination) not in TRACKED_DIRECTIONS
            or scheduled_at is None
            or not start <= scheduled_at < end
        ):
            continue
        slot = origin, destination, scheduled_at
        received_at = epoch(received)
        if received_at is None:
            unknown_clock.add(slot)
        else:
            by_slot[slot][received_at].add((vessel, count, deck))
    # A later scheduled slot can be the only evidence a terminal poll
    # occurred. Read receipt clocks independently of the target roster.
    last_departure = max(
        (
            actual
            for values in assignments.values()
            for _, actual in values
            if actual is not None
        ),
        default=end,
    )
    terminal_receipts = defaultdict(set)
    for origin, received in db.execute(
        """SELECT DISTINCT departing_terminal_id,collected_at FROM sailing_space_snapshots
           WHERE unixepoch(collected_at) BETWEEN ? AND ?""",
        (start - LEAD_SECONDS - 1891, max(end, last_departure) + 1),
    ):
        received_at = epoch(received)
        if received_at is not None:
            terminal_receipts[origin].add(received_at)
    terminal_receipts = {
        origin: sorted(receipts) for origin, receipts in terminal_receipts.items()
    }
    results = {offset: defaultdict(Counter) for offset in range(1, 6)}
    for slot, reports in sorted(by_slot.items()):
        if slot in unknown_clock:
            continue
        origin, destination, scheduled = slot
        cutoff = scheduled - LEAD_SECONDS
        assignment = assignments[slot]
        end_at = cutoff
        if len(assignment) == 1:
            _, actual = next(iter(assignment))
            end_at = max(cutoff, actual) if actual is not None else cutoff
        receipts = terminal_receipts.get(origin, ())
        start_index = bisect_left(receipts, cutoff - 90 - 1800)
        end_index = bisect_right(receipts, end_at)
        # The archive omits empty slot rows. A sibling received from the same
        # terminal is evidence that this slot had no usable count in that poll.
        frames = [
            (stamp, reports.get(stamp, ())) for stamp in receipts[start_index:end_index]
        ]
        past = [(stamp, reports) for stamp, reports in frames if stamp <= cutoff]
        if not past:
            continue
        issue, latest = past[-1]
        if cutoff - issue > 90 or len(latest) != 1:
            continue
        vessel, remaining, capacity = next(iter(latest))
        if (
            not vessel
            or type(remaining) is not int
            or type(capacity) is not int
            or not 0 < remaining <= capacity
        ):
            continue
        points = []
        for stamp, reports in past:
            if stamp < issue - 1800:
                continue
            count = space_count(reports, vessel, capacity)
            if count is None:
                points.clear()
            else:
                points.append((stamp, count))
        outcome = observed_outcome(frames, cutoff, assignment, vessel, capacity, issue)
        day = (datetime.fromtimestamp(scheduled, PT) - timedelta(hours=3)).date()
        for offset, cohorts in results.items():
            predictions = compare_drop(points, scheduled, offset)
            if predictions is None:
                continue
            intact, bridge = predictions["intact"], predictions["bridge"]
            for group in ("all", f"{origin}-{destination}", day.isoformat()):
                counts = cohorts[group]
                counts["eligible"] += 1
                counts[outcome] += 1
                counts["same_category"] += bridge[0] == intact[0]
                counts["exact_agreement"] += bridge == intact
                counts["new_room_vs_intact"] += (
                    bridge[0] == "space" and intact[0] != "space"
                )
                if bridge[1] is not None and intact[1] is not None:
                    counts["largest_projection_shift_seconds"] = max(
                        counts["largest_projection_shift_seconds"],
                        abs(bridge[1] - intact[1]),
                    )
                for policy, (state, _) in predictions.items():
                    counts[f"{policy}_{state}"] += 1
                    counts[f"{policy}_resolved_room"] += (
                        state == "space" and outcome != "unresolved"
                    )
                    counts[f"{policy}_later_zero_after_room"] += (
                        state == "space" and outcome == "later_zero"
                    )
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--start", required=True, type=date.fromisoformat)
    parser.add_argument("--through", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    if args.through < args.start:
        parser.error("--through must be on or after --start")
    start = int(datetime.combine(args.start, time(3), PT).timestamp())
    end = int(
        datetime.combine(args.through + timedelta(days=1), time(3), PT).timestamp()
    )
    with closing(
        sqlite3.connect(args.archive.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        print(json.dumps(score(db, start, end), indent=2))


if __name__ == "__main__":
    main()
