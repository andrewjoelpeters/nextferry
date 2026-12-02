"""Compare how often vessel archives can resolve the same saved fill forecasts."""

import argparse
import json
import sqlite3
from bisect import bisect_left, bisect_right
from collections import Counter
from contextlib import closing
from datetime import date, datetime, time, timedelta
from math import inf, nextafter
from pathlib import Path
from typing import NamedTuple

from backend.replay import PT
from backend.timetable_coverage import iter_outlooks, latest_outlook
from scripts.compare_departure_cadences import compare as compare_vessels

LEADS = (5, 15, 30)
RESOLVED = {"reported_zero", "observed_space"}


class Space(NamedTuple):
    vessel: str
    state: str
    availability: str
    remaining: int | None
    capacity: int | None
    receipt: int | None


AMBIGUOUS = Space("", "unknown", "ambiguous", None, None, None)


def read_outlooks(db, slots, start, end):
    outlooks = {}
    for issue, rows in iter_outlooks(db, start, end, verify_issue_clock=True):
        frames = {}
        for row in rows:
            slot = row["origin"], row["destination"], row["scheduled"]
            if slot not in slots:
                continue
            if slot in frames or row.get("observed") != issue:
                frames[slot] = AMBIGUOUS
                continue
            frames[slot] = Space(
                row["vessel"],
                row["state"],
                row["availability"],
                row.get("remaining"),
                row.get("capacity"),
                row.get("space_received_at"),
            )
        outlooks[issue] = frames
    return outlooks


def valid_count(issue, row):
    return (
        row.availability == "reported"
        and row.receipt is not None
        and 0 <= issue - row.receipt < 180
        and row.capacity
        and row.remaining is not None
        and 0 <= row.remaining <= row.capacity
    )


def conflicting_receipts(frames):
    counts = {}
    conflicts = set()
    for issue, frame in frames:
        if (
            frame is None
            or frame.receipt is None
            or not 0 <= issue - frame.receipt < 180
        ):
            continue
        value = (
            frame.vessel,
            (frame.remaining, frame.capacity) if valid_count(issue, frame) else None,
        )
        if counts.setdefault(frame.receipt, value) != value:
            conflicts.add(frame.receipt)
    return conflicts


def outcome_window(window, cutoff, initial, frames, conflicts):
    if window is None:
        return "no_departure_window"
    lower, upper = window
    if lower <= cutoff:
        return "possibly_departed_by_cutoff"
    if initial.receipt in conflicts:
        return "interrupted_history"

    last_receipt = initial.receipt
    last_value = initial.remaining
    segments = []
    prefix_end = inf
    for issue, frame in frames:
        if issue > upper:
            break
        changed_assignment = frame is not None and (
            frame.vessel != initial.vessel
            or frame.state == "cancelled"
            or frame.availability in ("ambiguous", "reassigned")
            or (
                frame.capacity is not None
                and frame.capacity > 0
                and frame.capacity != initial.capacity
            )
            or frame.receipt in conflicts
        )
        if changed_assignment:
            prefix_end = min(prefix_end, nextafter(issue, -inf))
            break
        usable = frame is not None and valid_count(issue, frame)
        if usable and frame.receipt == last_receipt and frame.remaining == last_value:
            continue  # The same fetch cannot extend availability or provide a later zero.
        if not usable or frame.receipt <= last_receipt:
            prefix_end = min(prefix_end, nextafter(issue, -inf))
            continue
        if frame.receipt - last_receipt >= 420:
            prefix_end = min(prefix_end, nextafter(issue, -inf))
        last_receipt, last_value = frame.receipt, frame.remaining
        if frame.remaining == 0:
            return "reported_zero" if issue + 1 <= lower else "departure_sensitive"
        if prefix_end == inf and issue + 1 <= frame.receipt + 90:
            # Use the saved generation clock as a proxy and age from receipt.
            segments.append((issue + 1, frame.receipt + 90))

    partial = False
    covered = lower
    for start, end in segments:
        end = min(end, prefix_end)
        if start > end or end < lower or start > upper:
            continue
        partial = True
        if start <= covered <= end:
            covered = end
            if covered >= upper:
                return "observed_space"
    if partial:
        return "departure_sensitive"
    return "interrupted_history" if prefix_end < inf else "insufficient_coverage"


def score(db, departures):
    leads = {lead: Counter() for lead in LEADS}
    archive_counts = {
        lead: {"minute": Counter(), "five_minute": Counter()} for lead in LEADS
    }
    if departures:
        slots = {slot for slot, *_ in departures}
        last_issue = max(slot[2] - 60 * min(LEADS) for slot in slots)
        last_outcome = max(
            (
                window[1]
                for _, _, *windows in departures
                for window in windows
                if window
            ),
            default=last_issue,
        )
        outlooks = read_outlooks(
            db,
            slots,
            min(slot[2] for slot in slots) - 60 * max(LEADS) - 180,
            max(last_issue, last_outcome),
        )
        issues = list(outlooks)
    else:
        return {"predictions": leads, "outcomes": archive_counts}
    for slot, vessel, fast, slow in departures:
        for lead, counts in leads.items():
            counts["assignments"] += 1
            cutoff = slot[2] - lead * 60
            issue = latest_outlook(issues, cutoff)
            if issue is None:
                counts["no_recent_saved_outlook"] += 1
                continue
            frame = outlooks[issue].get(slot)
            if not frame or frame.vessel != vessel:
                counts["no_exact_forecast_assignment"] += 1
                continue
            if frame.state not in ("space", "tight", "filling"):
                counts["already_full" if frame.state == "full" else "abstained"] += 1
                continue
            counts["issued"] += 1
            if not valid_count(issue, frame) or frame.remaining <= 0:
                counts["no_verifiable_issue_count"] += 1
                continue
            after = bisect_right(issues, issue)
            previous = [
                (t, outlooks[t].get(slot))
                for t in issues[bisect_left(issues, frame.receipt) : after]
            ]
            if frame.receipt in conflicting_receipts(previous):
                counts["unverifiable_issue_receipt_conflict"] += 1
                continue
            counts["eligible"] += 1
            until = max((w[1] for w in (fast, slow) if w is not None), default=issue)
            frames = [
                (t, outlooks[t].get(slot))
                for t in issues[after : bisect_right(issues, until)]
            ]
            # Use one retrospective evidence stream for both departure windows.
            conflicts = conflicting_receipts([*previous, *frames])
            first = outcome_window(fast, cutoff, frame, frames, conflicts)
            second = outcome_window(slow, cutoff, frame, frames, conflicts)
            for archive, status in zip(
                ("minute", "five_minute"), (first, second), strict=True
            ):
                archive_counts[lead][archive][status] += 1
            disjoint = (
                fast is not None
                and slow is not None
                and max(fast[0], slow[0]) > min(fast[1], slow[1])
            )
            counts["disjoint_departure_windows"] += disjoint
            if first in RESOLVED and second in RESOLVED:
                counts["both_resolved"] += 1
                if first != second:
                    counts["resolved_labels_disagree"] += 1
                elif disjoint:
                    counts["agree_on_fill_but_disjoint_departures"] += 1
                elif frame.state == "space":
                    counts["shared_room_forecasts"] += 1
                    counts["shared_false_room"] += first == "reported_zero"
                elif frame.state == "filling":
                    counts["shared_fill_forecasts"] += 1
                    counts["shared_false_full"] += first == "observed_space"
            elif first in RESOLVED:
                counts["minute_only"] += 1
                counts[f"minute_only_{first}"] += 1
            elif second in RESOLVED:
                counts["five_minute_only"] += 1
                counts[f"five_minute_only_{second}"] += 1
            else:
                counts["neither_resolved"] += 1
    return {"predictions": leads, "outcomes": archive_counts}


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
        departures = []
        try:
            vessel_audit = compare_vessels(db, start, end, departures=departures)
            result = score(db, departures)
        except ValueError as error:
            parser.error(str(error))
        result["position_cohort"] = vessel_audit["cohort"]
        result["shared_receipt_window"] = vessel_audit["shared_receipt_window"]
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
