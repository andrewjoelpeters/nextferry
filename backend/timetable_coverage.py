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


def iter_outlooks(conn, start, end, *, verify_issue_clock=False):
    for stamp, payload in conn.execute(
        """SELECT observed,payload FROM drive_on_replays WHERE artifact='outlook'
           AND observed BETWEEN ? AND ? ORDER BY observed""",
        (start - MAX_FORECAST_AGE, end),
    ):
        outlook = json.loads(zlib.decompress(payload))
        if verify_issue_clock and outlook.get("now") != stamp:
            raise ValueError(
                f"Outlook payload clock differs from its issue key at {stamp}"
            )
        yield stamp, outlook["sailings"]


def load_outlooks(conn, start, end, *, verify_issue_clock=False):
    return dict(iter_outlooks(conn, start, end, verify_issue_clock=verify_issue_clock))


def latest_outlook(publications, cutoff):
    i = bisect_right(publications, cutoff) - 1
    if i >= 0 and cutoff - publications[i] <= MAX_FORECAST_AGE:
        return publications[i]
    return None


def dated_revisions(conn, start, end, max_lead):
    day = datetime.fromtimestamp(start, PT).date().isoformat()
    receipts = []
    revisions = []
    slots = set()
    direction_counts = []
    for stamp, payload in conn.execute(
        """SELECT observed,payload FROM drive_on_replays WHERE artifact='timetable'
           AND observed BETWEEN ? AND ? ORDER BY observed""",
        (start - 60 * max_lead - MAX_TIMETABLE_AGE, end),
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

    return receipts, revisions, slots, direction_counts


def coverage(conn, start, end, leads=(5, 15, 30), *, outlooks=None):
    receipts, revisions, slots, direction_counts = dated_revisions(
        conn, start, end, max(leads)
    )

    def revision_index(cutoff):
        i = bisect_right(receipts, cutoff) - 1
        if i >= 0 and cutoff - receipts[i] <= MAX_TIMETABLE_AGE:
            return i
        return None

    if outlooks is None:
        outlooks = load_outlooks(conn, start - 60 * max(leads), end)
    publications = sorted(outlooks)
    reports = defaultdict(list)
    for stamp, rows in outlooks.items():
        for row in rows:
            reports[stamp, row["origin"], row["destination"], row["scheduled"]].append(
                row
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
            latest = reports.get((publication, *key))
            if len(vessels) != 1 or not all(vessels):
                category = "assignment_uncertain"
            elif publication is None:
                category = "no_recent_publication"
            elif not latest:
                category = "no_recent_row"
            else:
                row = latest[0]
                vessel, state, availability = (
                    row["vessel"],
                    row["state"],
                    row["availability"],
                )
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
