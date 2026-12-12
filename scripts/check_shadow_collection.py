"""Check whether both private prediction collectors ran after activation."""

import argparse
import json
import sqlite3
import zlib
from collections import Counter, defaultdict
from contextlib import closing
from math import floor
from pathlib import Path

from backend.dock_arrival_shadow import VERSION as DOCK_VERSION
from backend.fill_timing_shadow import comparison, history_at
from scripts.check_publication_timing import epoch


def roster_slots(outlook, issue):
    sailings = outlook.get("sailings") if isinstance(outlook, dict) else None
    if not isinstance(sailings, list):
        return None
    slots = defaultdict(list)
    for row in sailings:
        if not isinstance(row, dict):
            return None
        key = tuple(row.get(name) for name in ("origin", "destination", "scheduled"))
        if any(type(value) is not int for value in key) or row.get("observed") != issue:
            return None
        slots[key].append(row)
    return slots


def comparison_row(slots, slot, vessel):
    rows = slots.get(slot, ())
    if (
        len(rows) == 1
        and rows[0].get("vessel") == vessel
        and vessel
        and rows[0].get("state") != "cancelled"
        and rows[0].get("availability") not in ("ambiguous", "reassigned", None)
    ):
        return rows[0]
    return {}


def dock_comparisons(payload, slots, clock, fleet_receipt):
    try:
        pairs = json.loads(payload)
    except (ValueError, TypeError):
        return None
    if not isinstance(pairs, list):
        return None
    used = set()
    for pair in pairs:
        slot = pair.get("slot") if isinstance(pair, dict) else None
        if (
            not isinstance(slot, list)
            or len(slot) != 3
            or any(type(x) is not int for x in slot)
        ):
            return None
        key = tuple(slot)
        row = comparison_row(slots, key, pair.get("vessel"))
        baseline, candidate = pair.get("baseline"), pair.get("candidate")
        vessel_id, dock_reported = pair.get("vessel_id"), pair.get("dock_reported")
        if (
            pair.get("version") != DOCK_VERSION
            or type(vessel_id) is not int
            or vessel_id <= 0
            or type(dock_reported) not in (int, float)
            or not clock - 180 <= dock_reported <= fleet_receipt
            or type(baseline) is not int
            or type(candidate) is not int
            or row.get("departure") != baseline
            or candidate <= baseline
            or key in used
        ):
            return None
        used.add(key)
    return len(pairs)


def fill_comparisons(db, slots, issue, clock, space_receipt):
    count = 0
    history = None
    for (
        origin,
        destination,
        scheduled,
        vessel,
        generated,
        received,
        payload,
    ) in db.execute(
        """SELECT origin,destination,scheduled,vessel,generated,space_received,inputs
           FROM delay_fill_shadow WHERE observed=?""",
        (issue,),
    ):
        try:
            inputs = json.loads(payload)
        except (ValueError, TypeError):
            return None
        if not isinstance(inputs, dict) or (generated, received) != (
            clock,
            space_receipt,
        ):
            return None
        if "fill_timing" not in inputs:
            continue
        pair = inputs["fill_timing"]
        row = comparison_row(slots, (origin, destination, scheduled), vessel)
        if not isinstance(pair, dict) or not row or space_receipt is None:
            return None
        if history is None:
            history = history_at(db, issue)
        if pair != comparison(row, history, space_receipt):
            return None
        count += 1
    return count


def audit(db, since, expected_source):
    tables = {
        row[0]
        for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    if (
        not {
            "drive_on_replays",
            "outlook_clocks",
            "shadow_collection",
            "dock_arrival_shadow",
            "delay_fill_shadow",
        }
        <= tables
    ):
        return dict(ready=False, tracking_available=False, counts={})

    counts = Counter()
    for (
        issue,
        body,
        archived,
        space_receipt,
        generated,
        source,
        fill,
        dock_generation,
        fleet_receipt,
        dock,
    ) in db.execute(
        """
        SELECT r.observed, r.payload, c.generated, c.space_received, s.generated, s.source,
               s.fill_status, d.generated, d.fleet_received, d.payload
        FROM drive_on_replays r
        LEFT JOIN outlook_clocks c ON c.observed=r.observed
        LEFT JOIN shadow_collection s ON s.observed=r.observed
        LEFT JOIN dock_arrival_shadow d ON d.observed=r.observed
        WHERE artifact='outlook' AND r.observed>=?
        ORDER BY r.observed
        """,
        (floor(since),),
    ):
        try:
            outlook = json.loads(zlib.decompress(body))
            clock = (
                epoch(outlook.get("generated_at"))
                if isinstance(outlook, dict) and outlook.get("now") == issue
                else None
            )
        except (ValueError, zlib.error):
            clock = None
        if (
            clock is not None
            and int(clock) == issue
            and clock < since
            and archived == clock
            and (generated is None or generated == clock)
        ):
            continue
        if source is not None and source != expected_source:
            counts["other_source"] += 1
            continue
        counts["archived_issues"] += 1
        if (
            clock is None
            or int(clock) != issue
            or clock != archived
            or clock != generated
        ):
            counts["unverified_issue"] += 1
            continue
        slots = roster_slots(outlook, issue)
        if slots is None:
            counts["unverified_issue"] += 1
            continue
        if fill not in (
            "completed",
            "missing_space_receipt",
            "stale_space_receipt",
            "write_failed",
        ):
            counts["unverified_issue"] += 1
            continue
        if fill != "write_failed":
            expected_status = "completed"
            if space_receipt is None:
                expected_status = "missing_space_receipt"
            elif not 0 <= clock - space_receipt <= 180:
                expected_status = "stale_space_receipt"
            if expected_status != fill:
                counts["unverified_issue"] += 1
                continue
        counts[f"fill_{fill}"] += 1
        timing = fill_comparisons(db, slots, issue, clock, space_receipt)
        if timing is None:
            counts["fill_payload_invalid"] += 1
        else:
            counts["fill_timing_comparisons"] += timing
        if (
            dock_generation != clock
            or fleet_receipt is None
            or not 0 <= clock - fleet_receipt <= 180
        ):
            counts["dock_missing"] += 1
        else:
            number = dock_comparisons(dock, slots, clock, fleet_receipt)
            if number is None:
                counts["dock_payload_invalid"] += 1
            else:
                counts["dock_monitored"] += 1
                counts["dock_with_comparison"] += number > 0

    ready = bool(counts["fill_completed"] and counts["dock_monitored"]) and not any(
        counts[key]
        for key in (
            "unverified_issue",
            "fill_write_failed",
            "dock_missing",
            "fill_payload_invalid",
            "dock_payload_invalid",
        )
    )
    return dict(ready=ready, tracking_available=True, counts=counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument(
        "--since",
        type=epoch,
        required=True,
        help="Exact activation timestamp with UTC offset",
    )
    parser.add_argument(
        "--source", choices=("collector", "replay"), default="collector"
    )
    parser.add_argument(
        "--check", action="store_true", help="Fail when collection cannot be verified"
    )
    args = parser.parse_args()
    if args.since is None:
        parser.error("--since needs an ISO 8601 timestamp with UTC offset")
    with closing(
        sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("BEGIN")
        report = audit(db, args.since, args.source)
    print(json.dumps({"source": args.source, **report}, indent=2))
    if args.check and not report["ready"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
