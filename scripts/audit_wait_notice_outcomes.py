"""Check whether the next scheduled deck reported zero after a WSF wait notice."""

import argparse
import csv
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
from pathlib import Path

from backend.drive_on import outcome


def label(db, notice):
    scheduled = notice["scheduled_departure"]
    if not scheduled:
        return "unpaired"

    origin, dest = {"kingston": (12, 8), "edmonds": (8, 12)}[notice["terminal"]]
    key = (origin, dest, scheduled)
    observed = notice["space_collected_at"]
    rows = db.execute(
        """SELECT collected_at,vessel_name,max_space_count,drive_up_space_count
           FROM sailing_space_snapshots WHERE departing_terminal_id=?
           AND arriving_terminal_id=? AND departure_time=? AND collected_at>=?
           ORDER BY collected_at""",
        (*key, observed),
    ).fetchall()
    first = datetime.fromisoformat(observed).timestamp()
    cutoff = datetime.fromisoformat(notice["post_created_at"]).timestamp()
    initial = {(v, c, n) for stamp, v, c, n in rows if stamp == observed}
    if (
        len(initial) != 1
        or not 0 <= cutoff - first <= 600
        or cutoff >= datetime.fromisoformat(scheduled).timestamp()
    ):
        return "ambiguous"
    vessel, capacity, initial_count = initial.pop()
    if (
        not vessel
        or not capacity
        or initial_count is None
        or not 0 <= initial_count <= capacity
        or capacity != int(notice["max_spaces"])
        or initial_count != int(notice["drive_up_spaces"])
        or any(
            first < datetime.fromisoformat(stamp).timestamp() <= cutoff
            for stamp, *_ in rows
        )
    ):
        return "ambiguous"
    if initial_count == 0:
        return "already_zero"
    departures = {
        r[0]
        for r in db.execute(
            """SELECT actual_departure FROM sailing_events WHERE departing_terminal_id=?
           AND arriving_terminal_id=? AND scheduled_departure=? AND vessel_name=?""",
            (*key, vessel),
        )
    }
    if len(departures) != 1 or None in departures:
        return "unknown_departure"
    actual = datetime.fromisoformat(departures.pop()).timestamp()
    if actual <= cutoff:
        return "departed_by_notice"
    points = defaultdict(set)
    missing_count = False
    for stamp, boat, deck, count in rows:
        t = datetime.fromisoformat(stamp).timestamp()
        if t > actual:
            continue
        if boat != vessel or deck != capacity:
            return "ambiguous"
        if count is None or not 0 <= count <= deck:
            missing_count = True
            continue
        points[t].add(count)
    if any(len(values) != 1 for values in points.values()):
        return "ambiguous"
    filled, _ = outcome(
        [(t, next(iter(values))) for t, values in sorted(points.items())], first, actual
    )
    if missing_count and not filled:
        return "unknown_coverage"
    return {True: "later_zero", False: "observed_space", None: "unknown_coverage"}[
        filled
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("notices", type=Path)
    args = parser.parse_args()
    with (
        closing(
            sqlite3.connect(args.archive.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db,
        args.notices.open() as f,
    ):
        counts = Counter(
            (r["terminal"], r["notice"], label(db, r)) for r in csv.DictReader(f)
        )
    for key, count in sorted(counts.items()):
        print(*key, count, sep="\t")
