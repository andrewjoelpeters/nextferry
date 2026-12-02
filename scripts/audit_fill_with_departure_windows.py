"""Audit reported drive-on fill outcomes across inferred departure windows."""

import argparse
import json
from bisect import bisect_left, bisect_right
from collections import Counter
from functools import lru_cache
from math import inf, nextafter
from pathlib import Path

from backend.drive_on import forecast
from scripts.audit_loading_order import reading, space_captures, space_rows

LEADS = (5, 15, 30)
RESOLVED = {"reported_zero", "observed_space"}


def covers(segments, first, last):
    """Return whether intervals cover every possible departure time."""
    cursor = first
    for start, end in segments:
        if end < cursor:
            continue
        if start > cursor:
            return False
        if end >= last:
            return True
        cursor = end
    return False


def assess(frames, cutoff, scheduled, lower, upper):
    if lower <= cutoff:
        return "possibly_departed", None

    points = []
    capacity = None
    for stamp, remaining, deck, state in frames:
        if stamp + 1 > cutoff:
            break
        if state != "reported" or deck != capacity:
            points.clear()
        capacity = deck if state == "reported" else None
        if state == "reported":
            points.append((stamp + 1, remaining))
    if not points or cutoff - (points[-1][0] - 1) > 180:
        return "no_timely_count", None
    if points[-1][1] == 0:
        return "already_reported_zero", "full"

    call, _ = forecast(points, cutoff, scheduled)
    last_positive = points[-1][0] - 1
    segments = []
    prefix_end = inf
    for stamp, remaining, deck, state in frames:
        if stamp + 1 <= cutoff:
            continue
        if stamp > upper:
            break

        # A vessel or deck change ends the assignment's history. A missing
        # observation breaks continuous positive evidence but a later exact
        # count can still directly establish a zero.
        changes_assignment = state in ("reassigned", "ambiguous") or (
            deck is not None and deck > 0 and deck != capacity
        )
        if changes_assignment or state != "reported" or stamp + 1 - last_positive > 420:
            prefix_end = min(prefix_end, nextafter(stamp, -inf))
        if changes_assignment:
            break
        if state != "reported":
            continue
        if remaining == 0:
            if stamp <= cutoff:
                return "uncertain_issue_receipt", call
            if stamp + 1 <= lower:
                return "reported_zero", call
            return "departure_sensitive", call
        if prefix_end == inf:
            segments.append((stamp + 1, stamp + 90))
            last_positive = stamp

    segments = [
        (start, min(end, prefix_end)) for start, end in segments if start <= prefix_end
    ]
    if covers(segments, lower, upper):
        return "observed_space", call
    if any(start <= upper and lower <= end for start, end in segments):
        return "departure_sensitive", call
    return (
        "interrupted_history" if prefix_end < inf else "insufficient_coverage"
    ), call


def audit(windows, captures, *, point_reference="midpoint"):
    files = space_captures(captures)
    if not files:
        raise ValueError("No usable terminal-space capture receipts")
    stamps = sorted(files)

    @lru_cache(maxsize=128)
    def snapshot(stamp):
        return space_rows(files[stamp])

    counts = {
        lead: Counter(resolved=0, reported_zero=0, observed_space=0) for lead in LEADS
    }
    resolved_calls = {lead: Counter() for lead in LEADS}
    point_only = {lead: Counter() for lead in LEADS}
    cases = []
    for event in sorted(windows, key=lambda row: row["scheduled"]):
        scheduled = event["scheduled"]
        slot = event["origin"], event["destination"], scheduled
        lower, upper = event["docked_at"], event["outbound_at"]
        if not lower < upper:
            raise ValueError(
                f"Nonpositive departure window for {event['vessel']} {slot}"
            )
        first_issue = scheduled - 60 * max(LEADS)
        start = bisect_left(stamps, first_issue - 1800)
        stop = bisect_right(stamps, upper)
        frames = [
            (stamp, *reading(snapshot(stamp), slot, event["vessel"]))
            for stamp in stamps[start:stop]
        ]
        anchor = (
            event["actual"]
            if point_reference == "indexed_clock"
            else (lower + upper) / 2
        )
        decisions = {}
        for lead in LEADS:
            cutoff = scheduled - 60 * lead
            result, call = assess(frames, cutoff, scheduled, lower, upper)
            point, _ = assess(frames, cutoff, scheduled, anchor, anchor)
            counts[lead][result] += 1
            counts[lead]["resolved"] += result in RESOLVED
            counts[lead]["point_resolved"] += point in RESOLVED
            counts[lead]["point_only"] += point in RESOLVED and result not in RESOLVED
            counts[lead]["window_conflicts_with_point"] += (
                result in RESOLVED and result != point
            )
            if point in RESOLVED and result not in RESOLVED:
                point_only[lead][point] += 1
            if result in RESOLVED and call is not None:
                resolved_calls[lead][f"{call}:{result}"] += 1
            decisions[lead] = {"window": result, "point": point, "forecast": call}
        cases.append(
            dict(
                vessel=event["vessel"],
                origin=slot[0],
                destination=slot[1],
                scheduled=scheduled,
                docked_at=lower,
                outbound_at=upper,
                outcomes=decisions,
            )
        )
    return dict(
        assignments=len(windows),
        point_reference=point_reference,
        leads=counts,
        resolved_schedule_clock_calls=resolved_calls,
        point_only_by_outcome=point_only,
        cases=cases,
    )


def supported_windows(path):
    with path.open() as source:
        for row in map(json.loads, source):
            if row["status"] == "supported_clock":
                lower, upper, _ = row["position_clocks"]
                if lower <= row["actual"] <= upper:
                    yield dict(row, docked_at=lower, outbound_at=upper)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("captures", type=Path)
    cohorts = parser.add_mutually_exclusive_group(required=True)
    cohorts.add_argument(
        "--windows", type=Path, help="JSON output from audit_missing_departure_windows"
    )
    cohorts.add_argument(
        "--movement", type=Path, help="JSONL sidecar from audit_departure_movement"
    )
    args = parser.parse_args()
    try:
        if args.windows:
            windows = json.loads(args.windows.read_text())["missing"]
            report = audit(windows, args.captures)
        else:
            report = audit(
                list(supported_windows(args.movement)),
                args.captures,
                point_reference="indexed_clock",
            )
        print(json.dumps(report, indent=2))
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
