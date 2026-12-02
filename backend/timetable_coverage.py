"""Compare the dated timetable available at forecast time with published drive-on calls."""

import json
import zlib
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime

from .config import TRACKED_DIRECTIONS
from .replay import PT

MAX_TIMETABLE_AGE = 24 * 3600
MAX_FORECAST_AGE = 360


def outlook_receipts(conn, start, end):
    return [
        row[0]
        for row in conn.execute(
            """SELECT observed FROM drive_on_replays WHERE artifact='outlook'
               AND observed BETWEEN ? AND ? ORDER BY observed""",
            (start - MAX_FORECAST_AGE, end),
        )
    ]


def latest_outlook(publications, cutoff):
    i = bisect_right(publications, cutoff) - 1
    if i >= 0 and cutoff - publications[i] <= MAX_FORECAST_AGE:
        return publications[i]
    return None


def coverage(conn, start, end, leads=(5, 15, 30)):
    day = datetime.fromtimestamp(start, PT).date().isoformat()
    receipts = []
    revisions = []
    slots = set()
    direction_counts = []
    for stamp, payload in conn.execute(
        """SELECT observed,payload FROM drive_on_replays WHERE artifact='timetable'
           AND observed BETWEEN ? AND ? ORDER BY observed""",
        (start - 60 * max(leads) - MAX_TIMETABLE_AGE, end),
    ):
        dated = json.loads(zlib.decompress(payload)).get("days", {}).get(day)
        revision = None
        if dated is not None:
            revision = defaultdict(set)
            for row in dated:
                a, b, scheduled = row["origin"], row["destination"], row["scheduled"]
                if (a, b) in TRACKED_DIRECTIONS and start <= scheduled < end:
                    revision[a, b, scheduled].add(row.get("vessel"))
            slots.update(revision)
        receipts.append(stamp)
        revisions.append(revision)
        direction_counts.append(len({key[:2] for key in revision}) if revision else 0)

    def revision_index(cutoff):
        i = bisect_right(receipts, cutoff) - 1
        if i >= 0 and cutoff - receipts[i] <= MAX_TIMETABLE_AGE:
            return i
        return None

    publications = outlook_receipts(conn, start - 60 * max(leads), end)
    reports = defaultdict(list)
    for (
        origin,
        destination,
        scheduled,
        observed,
        vessel,
        state,
        availability,
    ) in conn.execute(
        """SELECT origin,destination,scheduled,observed,vessel,state,availability
           FROM drive_on_history WHERE scheduled>=? AND scheduled<? ORDER BY observed""",
        (start, end),
    ):
        reports[origin, destination, scheduled].append(
            (observed, vessel, state, availability)
        )
    results = {}
    for lead in leads:
        counts = dict(
            timetable_slots=0,
            timetable_issued=0,
            timetable_no_recent_row=0,
            timetable_no_recent_publication=0,
            timetable_assignment_uncertain=0,
            timetable_reported_full=0,
            timetable_cancelled=0,
            timetable_abstained=0,
        )
        for key in slots:
            cutoff = key[2] - 60 * lead
            i = revision_index(cutoff)
            roster = revisions[i] if i is not None else None
            if roster is None or key not in roster:
                continue
            counts["timetable_slots"] += 1
            vessels = roster[key]
            publication = latest_outlook(publications, cutoff)
            latest = [row for row in reports[key] if row[0] == publication]
            if len(vessels) != 1 or not all(vessels):
                category = "assignment_uncertain"
            elif publication is None:
                category = "no_recent_publication"
            elif not latest:
                category = "no_recent_row"
            else:
                _, vessel, state, availability = latest[0]
                if (
                    len(latest) != 1
                    or vessel not in vessels
                    or availability in ("ambiguous", "reassigned")
                ):
                    category = "assignment_uncertain"
                elif state == "cancelled":
                    category = "cancelled"
                elif state == "full":
                    category = "reported_full"
                elif state in ("space", "tight", "filling"):
                    category = "issued"
                else:
                    category = "abstained"
            counts["timetable_" + category] += 1
        counts["timetable_direction_minutes"] = sum(
            direction_counts[i]
            for t in range(start, end, 60)
            if (i := revision_index(t - 60 * lead)) is not None
        )
        counts["timetable_possible_direction_minutes"] = len(TRACKED_DIRECTIONS) * (
            (end - start) // 60
        )
        results[lead] = counts
    return results
