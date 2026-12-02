"""Score keeping a drive-on history across one confirmed failed WSF poll."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path

from backend.drive_on import OUTLOOK_HORIZON_SECONDS, VERSION, forecast
from backend.replay import PT
from scripts.score_vessel_fill_shadow import (
    exact_count,
    fill_evidence,
    receipt_ok,
    recorded_departures,
    saved_issues,
)


def isolated_failure(before, gap, recovered):
    return (
        before is not None
        and recovered is not None
        and receipt_ok(before)
        and receipt_ok(recovered)
        and 45 <= gap[0] - before[0] <= 90
        and 45 <= recovered[0] - gap[0] <= 90
        and gap[0] < recovered[1]
    )


def paired_forecast(before, gap, recovered, stamps):
    if any(len(rows) != 1 for rows in (before, gap, recovered)):
        return None
    earlier, missing, current = before[0], gap[0], recovered[0]
    if (
        not current.get("vessel")
        or any(
            row.get("observed") != stamp
            or row.get("version") != VERSION
            or row.get("vessel") != current["vessel"]
            or row.get("capacity") != current.get("capacity")
            or row.get("state") == "cancelled"
            for row, stamp in zip((earlier, missing, current), stamps, strict=True)
        )
        or missing.get("availability") != "missing"
        or missing.get("remaining") is not None
        or not exact_count(earlier)
        or not exact_count(current)
        or current["remaining"] <= 0
    ):
        return None
    before_issue, _, issue = stamps
    breaks, points = current.get("breaks", ()), current.get("points", ())
    departure = current.get("departure")
    if (
        not breaks
        or breaks[-1] != issue
        or type(departure) is not int
        or points[-2:]
        != [[before_issue, earlier["remaining"]], [issue, current["remaining"]]]
    ):
        return None
    saved = current["state"], current["fill"]
    if forecast(points[-1:], issue, departure) != saved:
        return None
    previous_break = breaks[-2] if len(breaks) > 1 else 0
    bridged = forecast(
        [point for point in points if point[0] >= previous_break], issue, departure
    )
    return saved, bridged


def score(db, start, end):
    last_outcome = db.execute(
        """SELECT MAX(unixepoch(actual_departure)) FROM sailing_events
           WHERE unixepoch(scheduled_departure) BETWEEN ? AND ?""",
        (start - 9 * 3600, end + 9 * 3600),
    ).fetchone()[0]
    earliest_issue = start - OUTLOOK_HORIZON_SECONDS - 2 * 90
    last_issue = max(end, last_outcome or 0)
    timeline, outlooks, clocks, slots = saved_issues(
        db, start, end, last_issue, earliest_issue=earliest_issue
    )
    series = defaultdict(dict)
    for issue, frames in outlooks.items():
        for slot, rows in frames.items():
            series[slot][issue] = rows
    actuals = recorded_departures(db, slots, start, end)
    owners = defaultdict(set)
    for (*slot, vessel), records in actuals.items():
        if records:
            owners[tuple(slot)].add(vessel)

    failed_polls = sum(
        clock is not None and clock[1] is None for clock in clocks.values()
    )
    successful_polls = sum(
        clock is not None and receipt_ok(clock) for clock in clocks.values()
    )
    coverage = Counter(
        archive_window_saved_issues=len(timeline),
        archive_window_verified_successful_polls=successful_polls,
        archive_window_confirmed_failed_polls=failed_polls,
        archive_window_unverified_issues=len(timeline)
        - successful_polls
        - failed_polls,
        isolated_failed_polls=0,
        rows_after_isolated_failure=0,
        ineligible_rows=0,
        later_pair_for_same_sailing=0,
    )
    decisions = []
    seen = set()
    for before, gap, issue in zip(timeline, timeline[1:], timeline[2:], strict=False):
        failed = clocks[gap]
        if failed is None or failed[1] is not None:
            continue
        if not isolated_failure(clocks[before], failed, clocks[issue]):
            continue
        coverage["isolated_failed_polls"] += 1
        stamps = before, gap, issue
        for slot, current in outlooks[issue].items():
            coverage["rows_after_isolated_failure"] += 1
            previous, missing = (outlooks[t].get(slot, ()) for t in (before, gap))
            pair = paired_forecast(previous, missing, current, stamps)
            if pair is None:
                coverage["ineligible_rows"] += 1
                continue
            if slot in seen:
                coverage["later_pair_for_same_sailing"] += 1
                continue
            seen.add(slot)
            vessel = current[0]["vessel"]
            departures = actuals.get((*slot, vessel), ())
            actual = next(iter(departures)) if len(departures) == 1 else None
            decision_clock = clocks[issue][0]
            if actual is None or owners.get(slot) != {vessel}:
                outcome = "no_unique_departure"
            elif actual <= decision_clock:
                outcome = "departed_by_recovery"
            else:
                outcome = fill_evidence(
                    series[slot],
                    timeline,
                    clocks,
                    issue,
                    decision_clock,
                    actual,
                    vessel,
                    current[0]["capacity"],
                )
            decisions.append(
                dict(
                    slot=slot,
                    vessel=vessel,
                    failed_issue=failed[0],
                    recovery_issue=decision_clock,
                    saved=pair[0],
                    recovered=pair[1],
                    outcome=outcome,
                )
            )
    return dict(
        archive_issue_window={"start": earliest_issue, "through": last_issue},
        coverage=coverage,
        total=summarize(decisions),
        decisions=decisions,
    )


def summarize(decisions):
    added_room = [
        row
        for row in decisions
        if row["recovered"][0] == "space" and row["saved"][0] != "space"
    ]
    return dict(
        paired_sailings=len(decisions),
        changed_forecasts=sum(row["saved"] != row["recovered"] for row in decisions),
        recovered_room_calls=len(added_room),
        recovered_room_outcomes=Counter(row["outcome"] for row in added_room),
        paired_outcomes=Counter(row["outcome"] for row in decisions),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--start", required=True, type=date.fromisoformat)
    parser.add_argument("--through", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    if args.through < args.start:
        parser.error("--through must be on or after --start")
    start = datetime.combine(args.start, time(3), PT).timestamp()
    end = datetime.combine(args.through + timedelta(days=1), time(3), PT).timestamp()
    with closing(
        sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("BEGIN")
        print(json.dumps(score(db, start, end), indent=2))


if __name__ == "__main__":
    main()
