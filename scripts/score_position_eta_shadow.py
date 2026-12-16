"""Score saved position-based departure forecasts at the 15-minute rider cutoff."""

import argparse
import json
import sqlite3
import zlib
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path

from backend.position_disagreement_shadow import ARTIFACT, VERSION
from backend.replay import PT
from scripts.materialize_position_eta_shadow import position_departure
from scripts.score_vessel_fill_shadow import (
    clock_ok,
    latest_as_of,
    recorded_departures,
    saved_issues,
)

LEAD = 15 * 60


def score(db, start, end, *, disagreement=False):
    timeline, outlooks, clocks, slots = saved_issues(db, start, end, end)
    shadows = {}
    if disagreement:
        for issue, payload in db.execute(
            """SELECT observed, payload FROM drive_on_replays
            WHERE artifact=? AND observed BETWEEN ? AND ?""",
            (ARTIFACT, timeline[0] if timeline else start, end),
        ):
            shadow = json.loads(zlib.decompress(payload))
            receipt = shadow.get("receipt")
            if (
                clocks.get(issue) is not None
                and shadow.get("generated") == clocks[issue][0]
                and shadow.get("version") == VERSION
                and isinstance(receipt, (int, float))
                and 0 <= clocks[issue][0] - receipt <= 180
            ):
                shadows[issue] = receipt, shadow["candidates"]
    operations = defaultdict(set)
    for (*slot, vessel), stamps in recorded_departures(db, slots, start, end).items():
        operations[tuple(slot)].update((vessel, stamp) for stamp in stamps)

    total = Counter()
    by_day, by_direction = defaultdict(Counter), defaultdict(Counter)
    for slot in sorted(slots):
        origin, destination, scheduled = slot
        day = (datetime.fromtimestamp(scheduled, PT) - timedelta(hours=3)).date()
        tally = slot_counts(
            slot,
            timeline,
            outlooks,
            clocks,
            operations[slot],
            shadows=shadows if disagreement else None,
        )
        for group in (
            total,
            by_day[day.isoformat()],
            by_direction[f"{origin}-{destination}"],
        ):
            group.update(tally)
    return dict(
        lead_minutes=LEAD // 60,
        total=total,
        by_day=dict(by_day),
        by_direction=dict(by_direction),
    )


def slot_counts(slot, timeline, outlooks, clocks, operations, *, shadows=None):
    cutoff = slot[2] - LEAD
    counts = Counter(slots=1)
    issue = latest_as_of(timeline, clocks, cutoff)
    if issue is None:
        counts["no_recent_outlook"] = 1
        return counts
    if not clock_ok(issue, clocks[issue]):
        counts["no_exact_generation_clock"] = 1
        return counts
    rows = outlooks[issue].get(slot, ())
    if len(rows) != 1 or rows[0].get("observed") != issue:
        counts["no_exact_row"] = 1
        return counts
    row = rows[0]
    baseline = row["departure"]
    if (
        baseline is None
        or not row["vessel"]
        or row["state"] == "cancelled"
        or row["availability"] in ("ambiguous", "reassigned")
    ):
        counts["no_eligible_departure_estimate"] = 1
        return counts
    counts["issued"] = 1
    if shadows is None:
        alternate = position_departure(row, issue)
    else:
        if issue not in shadows:
            counts["no_shadow_issue"] = 1
            return counts
        counts["shadow_issues"] = 1
        receipt, proposals = shadows[issue]
        matches = [
            candidate
            for candidate in proposals
            if (
                candidate["origin"],
                candidate["destination"],
                candidate["scheduled"],
                candidate["vessel"],
            )
            == (*slot, row["vessel"])
        ]
        alternate = None
        if len(matches) == 1:
            item = matches[0]
            departure = item["departure"]
            if (
                item["baseline"] == baseline
                and type(departure) is int
                and max(slot[2], clocks[issue][0]) <= departure < baseline
                and item["reported_at"] <= receipt
                and 0 <= clocks[issue][0] - item["reported_at"] <= 180
            ):
                alternate = departure
        if matches and alternate is None:
            counts["invalid_shadow"] = 1
            return counts
    counts["changed"] = int(alternate is not None)
    candidate = baseline if alternate is None else alternate
    vessel, actual = next(iter(operations)) if len(operations) == 1 else (None, None)
    if actual is None:
        counts["unresolved_departure"] = 1
        return counts
    if vessel != row["vessel"] or actual <= cutoff:
        counts["wrong_vessel"] = int(vessel != row["vessel"])
        counts["already_left_at_cutoff"] = int(actual <= cutoff)
        return counts
    counts["scored"] = 1
    counts["scored_changed"] = counts["changed"]
    baseline_error, candidate_error = baseline - actual, candidate - actual
    for estimate, error in (("saved", baseline_error), ("candidate", candidate_error)):
        for metric, missed in (
            ("over_10m_late", error > 600),
            ("over_5m_early", error < -300),
        ):
            counts[f"{estimate}_{metric}"] = int(missed)
            if shadows is not None and alternate is not None:
                counts[f"{estimate}_changed_{metric}"] = int(missed)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--through", type=date.fromisoformat, required=True)
    parser.add_argument(
        "--position-disagreement",
        action="store_true",
        help="Score the private position-disagreement candidate",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Require a scored departure on the last requested day",
    )
    args = parser.parse_args()
    if args.through < args.start:
        parser.error("--through must be on or after --start")
    start = datetime.combine(args.start, time(3), PT).timestamp()
    end = datetime.combine(args.through + timedelta(days=1), time(3), PT).timestamp()
    with closing(
        sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("BEGIN")
        report = score(db, start, end, disagreement=args.position_disagreement)
    print(json.dumps(report, indent=2))
    if args.check and not report["by_day"].get(args.through.isoformat(), {}).get(
        "scored"
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
