"""Check whether both private prediction collectors ran after activation."""

import argparse
import json
import sqlite3
import zlib
from collections import Counter
from contextlib import closing
from math import floor
from pathlib import Path

from scripts.check_publication_timing import epoch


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
        fill_comparisons,
    ) in db.execute(
        """
        SELECT r.observed, r.payload, c.generated, c.space_received, s.generated, s.source,
               s.fill_status, d.generated, d.fleet_received, d.payload,
               (SELECT COUNT(*) FROM delay_fill_shadow f
                WHERE f.observed=r.observed AND f.generated=c.generated
                  AND f.space_received=c.space_received
                  AND CASE WHEN json_valid(f.inputs)
                    THEN json_type(f.inputs, '$.fill_timing')='object' ELSE 0 END)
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
        counts["fill_timing_comparisons"] += fill_comparisons
        if (
            dock_generation != clock
            or fleet_receipt is None
            or not 0 <= clock - fleet_receipt <= 180
        ):
            counts["dock_missing"] += 1
        else:
            counts["dock_monitored"] += 1
            counts["dock_with_comparison"] += dock != "[]"

    ready = bool(counts["fill_completed"] and counts["dock_monitored"]) and not any(
        counts[key] for key in ("unverified_issue", "fill_write_failed", "dock_missing")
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
