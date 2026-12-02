"""Write the earlier room candidate at the original outlook issue times."""

import argparse
import json
import os
import sqlite3
import zlib
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.config import TRACKED_DIRECTIONS
from backend.drive_on import VERSION
from backend.replay import PT
from scripts.score_earlier_room import (
    LEAD,
    MAX_ISSUE_AGE,
    MODEL_VERSION,
    RISK_LIMIT,
    positive_outlook,
    previous_at,
    read_model,
    room_candidate,
    saved_outlooks,
)


def slot(row):
    return row["origin"], row["destination"], row["scheduled"]


def rewrite(reference, candidate, first, last):
    start = int(datetime.combine(first, time(3), PT).timestamp())
    end = int(datetime.combine(last + timedelta(days=1), time(3), PT).timestamp())
    counts = read_model(first)
    lookback = start - LEAD - MAX_ISSUE_AGE - 90 * 60
    by_slot, _ = saved_outlooks(reference, lookback, end, lookback - 3 * 3600)
    schedules = defaultdict(list)
    for a, b, scheduled in sorted(by_slot):
        schedules[a, b].append(scheduled)

    candidate.execute("""
        CREATE TABLE drive_on_replays (
            artifact TEXT, observed INTEGER, payload BLOB NOT NULL,
            PRIMARY KEY(artifact, observed)
        ) WITHOUT ROWID
    """)
    stats = Counter(
        outlooks=0,
        changed_outlooks=0,
        eligible=0,
        incomplete_trace=0,
        widened_room=0,
        guarded_room=0,
    )
    for issue, packed in reference.execute(
        "SELECT observed, payload FROM drive_on_replays WHERE artifact='outlook' ORDER BY observed"
    ):
        stats["outlooks"] += 1
        if start - LEAD - MAX_ISSUE_AGE <= issue < end - LEAD:
            outlook = json.loads(zlib.decompress(packed))
            if outlook["now"] != issue:
                raise ValueError(
                    f"Outlook payload clock differs from its issue key at {issue}"
                )
            rows = outlook["sailings"]
            occurrences = Counter(map(slot, rows))
            changed = False
            for i, row in enumerate(rows):
                a, b, scheduled = slot(row)
                direction = a, b
                if (
                    direction not in TRACKED_DIRECTIONS
                    or not start <= scheduled < end
                    or not LEAD <= scheduled - issue <= LEAD + MAX_ISSUE_AGE
                    or occurrences[a, b, scheduled] != 1
                    or row.get("version") != VERSION
                    or not positive_outlook(row)
                ):
                    continue
                stats["eligible"] += 1
                previous = previous_at(by_slot, schedules[direction], direction, issue)
                extension, risk = room_candidate(row, issue, counts, previous)
                stats["incomplete_trace"] += extension == "incomplete_trace"
                stats["widened_room"] += extension == "new_room"
                if risk is not None and risk <= RISK_LIMIT:
                    rows[i] = dict(
                        row,
                        state="space",
                        room_shadow={
                            "model": MODEL_VERSION,
                            "reported_zero_risk": risk,
                            "previous_slot": previous,
                            "basis": "room_at_recent_rate",
                        },
                    )
                    stats["guarded_room"] += 1
                    changed = True
            if changed:
                packed = zlib.compress(
                    json.dumps(outlook, separators=(",", ":")).encode(), 1
                )
                stats["changed_outlooks"] += 1
        candidate.execute(
            "INSERT INTO drive_on_replays VALUES ('outlook', ?, ?)", (issue, packed)
        )
    return dict(stats)


def build(reference, output, first, last):
    if last < first:
        raise ValueError("The last service date precedes the first")
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(dir=output.parent, prefix=".nextferry-room-") as folder:
        staged = Path(folder) / "candidate.db"
        with (
            closing(
                sqlite3.connect(reference.resolve().as_uri() + "?mode=ro", uri=True)
            ) as source,
            closing(sqlite3.connect(staged)) as target,
        ):
            source.execute("BEGIN")
            with target:
                stats = rewrite(source, target, first, last)
        os.link(staged, output)
    return {
        "model": MODEL_VERSION,
        "from": first.isoformat(),
        "through": last.isoformat(),
        **stats,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--through", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            build(args.reference, args.candidate, args.start, args.through), indent=2
        )
    )


if __name__ == "__main__":
    main()
