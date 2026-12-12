"""Inspect Kingston vessel-ambiguity coverage in a read-only collector export."""

import argparse
import json
import sqlite3
import zlib
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path

from backend.docked_assignment import ARTIFACT, DESTINATION, ORIGIN
from backend.replay import PT
from scripts.check_publication_timing import epoch


def inspect(db, start, end):
    days = defaultdict(
        lambda: Counter(
            saved_issues=0,
            missing_shadow=0,
            unverified_shadow=0,
            covered_issues=0,
            eligible_forecasts=0,
            flags=0,
        )
    )
    flags = []
    for issue, saved, generated, evidence in db.execute(
        """SELECT board.observed, board.payload, clocks.generated, shadow.payload
           FROM drive_on_replays board
           LEFT JOIN outlook_clocks clocks ON clocks.observed=board.observed
           LEFT JOIN drive_on_replays shadow ON shadow.artifact=? AND shadow.observed=board.observed
           WHERE board.artifact='outlook' AND board.observed>=? AND board.observed<?
           ORDER BY board.observed""",
        (ARTIFACT, start, end),
    ):
        day = (
            (datetime.fromtimestamp(issue, PT) - timedelta(hours=3)).date().isoformat()
        )
        counts = days[day]
        counts["saved_issues"] += 1
        if evidence is None:
            counts["missing_shadow"] += 1
            continue
        archived = json.loads(zlib.decompress(evidence))
        outlook = json.loads(zlib.decompress(saved))
        received = archived.get("fleet_received")
        rows = Counter(
            (row["scheduled"], row["vessel"], row["departure"])
            for row in outlook["sailings"]
            if (row["origin"], row["destination"]) == (ORIGIN, DESTINATION)
            and row["observed"] == issue
        )
        if (
            generated is None
            or generated != archived["generated"]
            or outlook["now"] != issue
            or epoch(outlook.get("generated_at")) != generated
            or type(received) not in (int, float)
            or not 0 < received <= generated
            or any(
                type(source) not in (int, float)
                or not 0 < source <= received <= generated <= source + 180
                for flag in archived["flags"]
                for source in (flag.get("listed_source"), flag.get("unassigned_source"))
            )
            or any(
                rows[
                    flag["scheduled"],
                    flag["published_vessel"],
                    flag["published_departure"],
                ]
                != 1
                for flag in archived["flags"]
            )
        ):
            counts["unverified_shadow"] += 1
            continue
        counts["covered_issues"] += 1
        counts["eligible_forecasts"] += archived["eligible"]
        counts["flags"] += len(archived["flags"])
        flags.extend(
            dict(day=day, issue=issue, generated=generated, **flag)
            for flag in archived["flags"]
        )
    return dict(by_day=dict(days), flags=flags)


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
        print(json.dumps(inspect(db, start, end), indent=2))


if __name__ == "__main__":
    main()
