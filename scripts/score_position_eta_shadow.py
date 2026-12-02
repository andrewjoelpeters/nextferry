"""Score saved position-based departure forecasts at the 15-minute rider cutoff."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path

from backend.replay import PT
from scripts.materialize_position_eta_shadow import position_departure
from scripts.score_vessel_fill_shadow import (
    clock_ok,
    latest_as_of,
    recorded_departures,
    saved_issues,
)

LEAD = 15 * 60


def score(db, start, end):
    timeline, outlooks, clocks, slots = saved_issues(db, start, end, end)
    operations = defaultdict(set)
    for (*slot, vessel), stamps in recorded_departures(db, slots, start, end).items():
        operations[tuple(slot)].update((vessel, stamp) for stamp in stamps)

    total = Counter()
    by_day, by_direction = defaultdict(Counter), defaultdict(Counter)
    for slot in sorted(slots):
        origin, destination, scheduled = slot
        day = (datetime.fromtimestamp(scheduled, PT) - timedelta(hours=3)).date()
        tally = slot_counts(slot, timeline, outlooks, clocks, operations[slot])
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


def slot_counts(slot, timeline, outlooks, clocks, operations):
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
    alternate = position_departure(row, issue)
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
    counts["saved_over_10m_late"] = int(baseline_error > 600)
    counts["candidate_over_10m_late"] = int(candidate_error > 600)
    counts["saved_over_5m_early"] = int(baseline_error < -300)
    counts["candidate_over_5m_early"] = int(candidate_error < -300)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--through", type=date.fromisoformat, required=True)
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
        report = score(db, start, end)
    print(json.dumps(report, indent=2))
    if args.check and not report["by_day"].get(args.through.isoformat(), {}).get(
        "scored"
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
