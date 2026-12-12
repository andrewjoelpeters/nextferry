"""Score the frozen 15-minute drive-on forecasts on exact saved issues."""

import argparse
import json
import sqlite3
import zlib
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path

from backend.config import TRACKED_DIRECTIONS
from backend.delay_fill_shadow import (
    EARLY_WARNING_VERSION,
    LEAD_SECONDS,
    VERSION,
    early_fill_warning,
    shadow_points,
)
from backend.fill_timing_shadow import comparison, history_at
from backend.replay import PT
from backend.timetable_coverage import MAX_FORECAST_AGE
from scripts.check_publication_timing import epoch

MODELS = ("calendar", "space_trend", "vessel_risk")
POLICIES = ("saved", *MODELS)
THRESHOLD = 0.05
MAX_SPACE_RECEIPT_AGE = 180


def clock_ok(stamp, clock):
    return clock is not None and int(clock[0]) == stamp


def receipt_ok(clock):
    return clock[1] is not None and 0 <= clock[0] - clock[1] <= MAX_SPACE_RECEIPT_AGE


def positive_deck(row):
    deck = row.get("capacity")
    return deck is not None and deck > 0


def exact_count(row):
    return (
        row["availability"] == "reported"
        and positive_deck(row)
        and row.get("remaining") is not None
        and 0 <= row["remaining"] <= row["capacity"]
    )


def saved_issues(
    db,
    start,
    end,
    last_outcome,
    *,
    lead=LEAD_SECONDS,
    exact_generations=None,
    earliest_issue=None,
):
    timeline = []
    outlooks = {}
    clocks = {}
    slots = set()
    if earliest_issue is None:
        earliest_issue = start - lead - MAX_FORECAST_AGE
    for stamp, payload, generated, received in db.execute(
        """
        SELECT replay.observed, replay.payload, clocks.generated, clocks.space_received
        FROM drive_on_replays replay LEFT JOIN outlook_clocks clocks USING(observed)
        WHERE replay.artifact='outlook' AND replay.observed BETWEEN ? AND ?
        ORDER BY replay.observed
        """,
        (earliest_issue - MAX_SPACE_RECEIPT_AGE, last_outcome),
    ):
        archived = json.loads(zlib.decompress(payload))
        if archived.get("now") != stamp:
            raise ValueError(
                f"Saved outlook clock differs from its archive key at {stamp}"
            )
        if generated is not None and int(generated) != stamp:
            raise ValueError(
                f"Saved generation clock differs from its archive key at {stamp}"
            )
        if (
            exact_generations is not None
            and generated is not None
            and epoch(archived.get("generated_at")) == generated
        ):
            exact_generations.add(stamp)
        frames = defaultdict(list)
        for row in archived["sailings"]:
            slot = row["origin"], row["destination"], row["scheduled"]
            if slot[:2] in TRACKED_DIRECTIONS and start <= slot[2] < end:
                frames[slot].append(row)
                if stamp >= earliest_issue:
                    slots.add(slot)
        if stamp >= earliest_issue:
            for row in archived.get("today", ()):
                slot = row["origin"], row["destination"], row["scheduled"]
                if slot[:2] in TRACKED_DIRECTIONS and start <= slot[2] < end:
                    slots.add(slot)
        timeline.append(stamp)
        outlooks[stamp] = frames
        clocks[stamp] = (generated, received) if generated is not None else None
    return timeline, outlooks, clocks, slots


def latest_as_of(timeline, clocks, cutoff):
    index = bisect_right(timeline, cutoff) - 1
    if (
        index >= 0
        and clock_ok(timeline[index], clocks[timeline[index]])
        and clocks[timeline[index]][0] > cutoff
    ):
        index -= 1  # The fractional clock proves this same-second issue was future.
    if index >= 0 and cutoff - timeline[index] <= MAX_FORECAST_AGE:
        return timeline[index]
    return None


def earlier_conflict(series, timeline, clocks, issue, row):
    receipt = clocks[issue][1]
    for stamp in timeline[
        bisect_left(timeline, int(receipt)) : bisect_left(timeline, issue)
    ]:
        clock = clocks[stamp]
        if not clock_ok(stamp, clock) or not receipt_ok(clock) or clock[1] != receipt:
            continue
        previous = series.get(stamp, ())
        if not previous:
            continue
        if (
            len(previous) != 1
            or previous[0].get("observed") != stamp
            or not exact_count(previous[0])
            or any(
                row[key] != previous[0][key]
                for key in ("vessel", "remaining", "capacity")
            )
        ):
            return True
    return False


def fill_evidence(series, timeline, clocks, issue, cutoff, actual, vessel, capacity):
    return fill_result(
        series, timeline, clocks, issue, cutoff, actual, vessel, capacity
    )[0]


def fill_result(
    series,
    timeline,
    clocks,
    issue,
    cutoff,
    actual,
    vessel,
    capacity,
    *,
    exact_generations=None,
    prior_sources=(),
):
    """Score an indexed departure using generation availability and actual receipts."""
    at = bisect_right(timeline, issue)
    last_receipt = clocks[issue][1]
    initial_receipt = last_receipt
    last_count = series[issue][0]["remaining"]
    seen_counts = dict(prior_sources)
    seen_counts[initial_receipt] = last_count
    readings = []
    zero_by_cutoff = False
    always_open = True
    first_bracket = None
    for j in range(at, bisect_right(timeline, actual)):
        stamp = timeline[j]
        clock = clocks[stamp]
        if clock is not None and clock[0] >= actual:
            break
        if clock is None and stamp + 1 > actual:
            always_open = False
            break
        if exact_generations is not None and stamp not in exact_generations:
            always_open = False
            continue
        rows = series.get(stamp, ())
        if len(rows) > 1:
            return "assignment_conflict", None
        if rows:
            row = rows[0]
            if (
                row["vessel"] != vessel
                or row["state"] == "cancelled"
                or row["availability"] in ("reassigned", "ambiguous")
                or (positive_deck(row) and row["capacity"] != capacity)
            ):
                return "assignment_conflict", None
        if (
            not rows
            or row.get("observed") != stamp
            or not clock_ok(stamp, clock)
            or not receipt_ok(clock)
        ):
            always_open = False
            continue
        receipt = clock[1]
        count = row["remaining"] if exact_count(row) else None
        if seen_counts.setdefault(receipt, count) != count:
            return "receipt_conflict", None
        if count is None:
            always_open = False
            continue
        if receipt <= last_receipt:
            if receipt < last_receipt:
                always_open = False
            continue
        always_open &= receipt - last_receipt <= 420
        if count == 0 and receipt > cutoff and always_open and 0 not in readings:
            first_bracket = (last_receipt, receipt)
        last_receipt = receipt
        if receipt > cutoff:
            readings.append(count)
        elif count == 0:
            zero_by_cutoff = True
    if zero_by_cutoff:
        return "zero_received_by_cutoff", None
    if 0 in readings:
        return "reported_zero", first_bracket
    if always_open and readings and actual - last_receipt <= 90:
        return "observed_space", None
    return "insufficient_space_evidence", None


def recorded_departures(db, slots, start, end, *, aliases=None):
    outcomes = defaultdict(set)
    local_slots = defaultdict(list)
    for origin, destination, scheduled in slots:
        wall = datetime.fromtimestamp(scheduled, PT).replace(tzinfo=None)
        local_slots[origin, destination, wall].append(scheduled)
    for origin, destination, scheduled, vessel, actual in db.execute(
        """SELECT departing_terminal_id, arriving_terminal_id,
                  scheduled_departure, vessel_name, actual_departure
           FROM sailing_events
           WHERE unixepoch(scheduled_departure) BETWEEN ? AND ?""",
        (start - 9 * 3600, end + 9 * 3600),
    ):
        scheduled = datetime.fromisoformat(scheduled)
        if scheduled.utcoffset() is None:
            for stamp in local_slots[origin, destination, scheduled]:
                outcomes[origin, destination, stamp, vessel].add(None)
            continue
        key = origin, destination, int(scheduled.timestamp())
        if key in slots:
            outcomes[*key, vessel].add(epoch(actual))
    if aliases is not None:
        trusted = {
            (vessel, stamp)
            for (*_, vessel), stamps in outcomes.items()
            for stamp in stamps
            if stamp is not None
        }
        if trusted:
            stamps = [stamp for _, stamp in trusted]
            for origin, destination, scheduled, vessel, actual in db.execute(
                """SELECT departing_terminal_id, arriving_terminal_id,
                          scheduled_departure, vessel_name, actual_departure
                   FROM sailing_events
                   WHERE unixepoch(actual_departure) BETWEEN ? AND ?""",
                (int(min(stamps)), int(max(stamps))),
            ):
                actual_clock = epoch(actual)
                if (vessel, actual_clock) in trusted:
                    aliases[vessel, actual_clock].add(
                        (origin, destination, epoch(scheduled))
                    )
    return outcomes


def raw_departures(db, slots):
    """Use coherent underway reports to flag a conflicting indexed clock."""
    reports = defaultdict(set)
    columns = {row[1] for row in db.execute("PRAGMA table_info(vessel_snapshots)")}
    if not slots or not columns:
        return reports
    clock_columns = (
        "position_reported_at, position_received_at"
        if {"position_reported_at", "position_received_at"} <= columns
        else "NULL, NULL"
    )
    times = [slot[2] for slot in slots]
    for (
        origin,
        destination,
        owner,
        departure,
        event,
        saved,
        observed,
        received,
    ) in db.execute(
        f"""
        SELECT departing_terminal_id, arriving_terminal_id, vessel_name,
               scheduled_departure, left_dock, collected_at, {clock_columns}
        FROM vessel_snapshots
        WHERE unixepoch(scheduled_departure) BETWEEN ? AND ? AND in_service AND NOT at_dock
        """,
        (min(times), max(times)),
    ):
        slot = origin, destination, epoch(departure)
        receipt = epoch(received if received is not None else saved)
        if slot not in slots or receipt is None:
            continue
        actual = epoch(event)
        if observed is None:
            # Old archives cannot prove source freshness. A coherent, conflicting
            # clock can still veto the label, never supply a missing outcome.
            if actual is not None and actual <= receipt:
                reports[slot].add((owner, actual))
            continue
        reported = epoch(observed)
        if reported is None or not 0 <= receipt - reported <= 180:
            continue
        reports[slot].add(
            (owner, actual if actual is not None and actual <= reported else None)
        )
    return reports


def score(db, start, end):
    last_outcome = db.execute(
        """
        SELECT MAX(unixepoch(actual_departure)) FROM sailing_events
        WHERE unixepoch(scheduled_departure) BETWEEN ? AND ?
        """,
        (start - 9 * 3600, end + 9 * 3600),
    ).fetchone()[0]
    exact_generations = set()
    timeline, outlooks, clocks, slots = saved_issues(
        db, start, end, max(end, last_outcome or 0), exact_generations=exact_generations
    )
    series = defaultdict(dict)
    for issue, frames in outlooks.items():
        for slot, rows in frames.items():
            series[slot][issue] = rows

    shadows = {}
    for (
        a,
        b,
        slot,
        vessel,
        observed,
        generated,
        received,
        state,
        widened,
        calendar,
        trend,
        risk,
        phase,
        inputs,
    ) in db.execute(
        """
        SELECT origin,destination,scheduled,vessel,observed,generated,space_received,
               forecast_state,widened_state,calendar,space_trend,vessel_risk,phase,inputs
        FROM delay_fill_shadow WHERE scheduled>=? AND scheduled<? AND version=?
        """,
        (start, end, VERSION),
    ):
        if (a, b) in TRACKED_DIRECTIONS:
            key = (a, b, slot)
            slots.add(key)
            shadows[*key, vessel, observed] = (
                generated,
                received,
                state,
                widened,
                (calendar, trend, risk),
                phase,
                json.loads(inputs),
            )
    aliases = defaultdict(set)
    actuals = recorded_departures(db, slots, start, end, aliases=aliases)
    raw_events = raw_departures(
        db, {key[:3] for key, entry in shadows.items() if entry[-1].get("fill_timing")}
    )
    owners = defaultdict(set)
    for (*slot, vessel), records in actuals.items():
        if records:
            owners[tuple(slot)].add(vessel)
    total = new_group()
    timing_history = lru_cache(maxsize=8)(lambda issue: history_at(db, issue))
    by_day = defaultdict(new_group)
    by_direction = defaultdict(new_group)
    for slot in sorted(slots):
        scheduled = slot[2]
        local = datetime.fromtimestamp(scheduled, PT)
        day = (local - timedelta(hours=3)).date().isoformat()
        groups = total, by_day[day], by_direction[f"{slot[0]}-{slot[1]}"]
        count(groups, "slots")
        cutoff = scheduled - LEAD_SECONDS
        issue = latest_as_of(timeline, clocks, cutoff)
        if issue is None:
            count(groups, "no_recent_outlook")
            continue
        rows = series[slot].get(issue, ())
        if len(rows) != 1 or rows[0].get("observed") != issue:
            count(groups, "no_exact_outlook_row")
            continue
        row = rows[0]
        vessel = row.get("vessel")
        saved_room = row["state"] == "space"
        timed = row["state"] == "filling" and type(row.get("fill")) is int
        if issue == cutoff and clocks[issue] is None:
            count(groups, "ambiguous_issue_second")
            continue
        if timed and (issue != cutoff or issue in exact_generations):
            for group in groups:
                group["fill_timing"]["issued"] += 1
        if saved_room:
            count(groups, "all_saved_room_calls")
        clock = clocks[issue]
        if (
            not vessel
            or row["state"] == "cancelled"
            or not exact_count(row)
            or row["remaining"] == 0
        ):
            count(groups, "ineligible_outlook")
            continue
        if not clock_ok(issue, clock) or not receipt_ok(clock):
            count(groups, "no_verified_issue_clock")
            continue
        pair = shadows.get((*slot, vessel, issue))
        if pair is None:
            count(groups, "missing_exact_shadow")
            continue
        generation, receipt, state, widened, probabilities, phase, inputs = pair
        if (
            (generation, receipt) != clock
            or state != row["state"]
            or inputs.get("remaining") != row["remaining"]
            or inputs.get("capacity") != row["capacity"]
            or any(not 0 <= p <= 1 for p in probabilities)
        ):
            count(groups, "shadow_lineage_mismatch")
            continue
        if earlier_conflict(series[slot], timeline, clocks, issue, row):
            count(groups, "conflicting_starting_receipt")
            continue
        count(groups, "paired")
        if phase == "unknown":
            count(groups, "unknown_vessel_phase")
        calls = dict(
            saved=saved_room,
            **{
                name: widened == "space" and p <= THRESHOLD
                for name, p in zip(MODELS, probabilities, strict=True)
            },
        )
        departures = actuals.get((*slot, vessel), ())
        actual = next(iter(departures)) if len(departures) == 1 else None
        if actual is None or owners.get(slot) != {vessel}:
            label = "no_unique_departure"
        elif actual <= cutoff:
            label = "departed_by_cutoff"
        else:
            label = fill_evidence(
                series[slot],
                timeline,
                clocks,
                issue,
                cutoff,
                actual,
                vessel,
                row["capacity"],
            )
        if timed:
            timing = inputs.get("fill_timing")
            if timing is not None and issue in exact_generations:
                if timing != comparison(row, timing_history(issue), receipt):
                    timing = None
            else:
                timing = None
            if timing is not None:
                if (
                    actual is None
                    or owners.get(slot) != {vessel}
                    or aliases[vessel, actual] != {slot}
                ):
                    timing_label, bracket = "no_unique_departure", None
                elif any(
                    owner != vessel or (clock is not None and clock != actual)
                    for owner, clock in raw_events[slot]
                ):
                    timing_label, bracket = "conflicting_raw_departure", None
                elif actual <= cutoff:
                    timing_label, bracket = "departed_by_cutoff", None
                else:
                    timing_label, bracket = fill_result(
                        series[slot],
                        timeline,
                        clocks,
                        issue,
                        cutoff,
                        actual,
                        vessel,
                        row["capacity"],
                        exact_generations=exact_generations,
                        prior_sources=timing["sources"],
                    )
                for group in groups:
                    tally_fill_timing(
                        group["fill_timing"], timing, timing_label, bracket
                    )
        early_counts = early_warning_counts(inputs, row, receipt, label)
        for group in groups:
            tally(group, calls, probabilities, label)
            group["early_fill_warning"].update(early_counts)
    return dict(
        version=VERSION,
        lead_minutes=LEAD_SECONDS // 60,
        threshold=THRESHOLD,
        total=finish(total),
        unresolved_outcome_sensitivity=unresolved_sensitivity(total),
        by_day={day: finish(group) for day, group in sorted(by_day.items())},
        by_direction={
            direction: finish(group)
            for direction, group in sorted(by_direction.items())
        },
    )


def new_group():
    return dict(
        counts=Counter(),
        labels=Counter(),
        squared=Counter(),
        policies={name: Counter() for name in POLICIES},
        disagreement=Counter(),
        unresolved_room_overlap=Counter(),
        fill_timing=Counter(),
        early_fill_warning=Counter(),
    )


def count(groups, name):
    for group in groups:
        group["counts"][name] += 1


def early_warning_counts(inputs, row, receipt, label):
    early = inputs.get("early_fill_warning")
    if early is None:
        return {}
    departure = row.get("departure")
    if not isinstance(early, dict) or (
        early.get("version") != EARLY_WARNING_VERSION
        or "warning" not in early
        or type(departure) is not int
        or "points" not in row
        or "breaks" not in row
    ):
        return {"lineage_mismatch": 1}
    points = shadow_points(row, int(receipt))
    warning = None
    if row["state"] == "unknown":
        warning = early_fill_warning(
            points, int(receipt), departure, row.get("evidence", {}).get("reason")
        )
    if (
        inputs.get("points") != [list(point) for point in points]
        or early["warning"] != warning
    ):
        return {"lineage_mismatch": 1}
    if warning is None:
        return {"evaluated": 1}
    outcome = label if label in ("reported_zero", "observed_space") else "unresolved"
    return {"evaluated": 1, "added": 1, outcome: 1}


def tally(group, calls, probabilities, label):
    group["labels"][label] += 1
    resolved = label in ("reported_zero", "observed_space")
    filled = label == "reported_zero"
    if resolved:
        for name, p in zip(MODELS, probabilities, strict=True):
            group["squared"][name] += (p - filled) ** 2
    else:
        group["unresolved_room_overlap"][calls["saved"], calls["vessel_risk"]] += 1
    for name, call in calls.items():
        policy = group["policies"][name]
        policy["room_calls"] += call
        policy["resolved_room"] += call and resolved
        policy["false_room"] += call and filled
        policy["known_open_without_room"] += not call and label == "observed_space"
    differences = group["disagreement"]
    differences["vessel_only_room"] += calls["vessel_risk"] and not calls["saved"]
    differences["saved_only_room"] += calls["saved"] and not calls["vessel_risk"]
    differences["vessel_only_false_room"] += (
        filled and calls["vessel_risk"] and not calls["saved"]
    )
    differences["saved_only_false_room"] += (
        filled and calls["saved"] and not calls["vessel_risk"]
    )


def tally_fill_timing(counts, timing, label, bracket):
    baseline, candidate = timing["baseline"], timing["candidate"]
    counts.update(paired=1, changed=baseline != candidate)
    if bracket is None:
        reason = "zero_without_bracket" if label == "reported_zero" else label
        counts[reason] += 1
        return
    positive, zero = bracket
    counts.update(
        bracketed=1,
        bracketed_changed=baseline != candidate,
        baseline_error_seconds=max(positive - baseline, baseline - zero, 0),
        candidate_error_seconds=max(positive - candidate, candidate - zero, 0),
        baseline_late=baseline > zero,
        candidate_late=candidate > zero,
        baseline_over_five_late=baseline - zero > 300,
        candidate_over_five_late=candidate - zero > 300,
        introduced_late=baseline <= zero < candidate,
        avoided_late=candidate <= zero < baseline,
    )


def unresolved_sensitivity(group):
    saved = group["policies"]["saved"]
    candidate = group["policies"]["vessel_risk"]
    unresolved = group["unresolved_room_overlap"]
    baseline_calls = saved["room_calls"]
    candidate_calls = candidate["room_calls"]
    shared = unresolved[True, True]
    saved_only = unresolved[True, False]
    candidate_only = unresolved[False, True]
    gap = group["counts"]["all_saved_room_calls"] - baseline_calls
    comparison = dict(
        target_rate_ratio=0.1,
        candidate_has_at_least_baseline_paired_room_calls=candidate_calls
        >= baseline_calls,
        saved_room_without_pair=gap,
        unresolved_room_calls=dict(
            both=shared, saved_only=saved_only, vessel_only=candidate_only
        ),
        target_margin_bounds=None,
        paired_rate_only_result="no_room_calls_for_one_or_both_policies",
    )
    if not baseline_calls or not candidate_calls:
        return comparison

    # Target margin = candidate error rate minus one tenth of the baseline rate.
    # Work in integer units until division so a boundary exactly at target stays zero.
    baseline_weight = candidate_calls
    candidate_weight = 10 * baseline_calls
    known = (
        candidate["false_room"] * candidate_weight
        - saved["false_room"] * baseline_weight
    )
    shared_effect = shared * (candidate_weight - baseline_weight)
    low = known - saved_only * baseline_weight + min(0, shared_effect)
    high = known + candidate_only * candidate_weight + max(0, shared_effect)
    scale = 10 * baseline_calls * candidate_calls
    comparison["target_margin_bounds"] = [low / scale, high / scale]
    if high <= 0 and saved["false_room"]:
        comparison["paired_rate_only_result"] = (
            "within_target_under_all_label_assignments"
        )
    elif low > 0:
        comparison["paired_rate_only_result"] = (
            "above_target_under_all_label_assignments"
        )
    elif not saved["false_room"]:
        comparison["paired_rate_only_result"] = "no_observed_baseline_error"
    else:
        comparison["paired_rate_only_result"] = "depends_on_unresolved_outcomes"
    return comparison


def finish(group):
    resolved = group["labels"]["reported_zero"] + group["labels"]["observed_space"]
    counts = group["counts"]
    policies = group["policies"]
    return dict(
        coverage=counts,
        labels=group["labels"],
        resolved=resolved,
        policies={
            name: dict(
                room_calls=values["room_calls"],
                resolved_room=values["resolved_room"],
                false_room=values["false_room"],
                unresolved_room=values["room_calls"] - values["resolved_room"],
                known_open_without_room=values["known_open_without_room"],
                false_room_rate=(
                    values["false_room"] / values["resolved_room"]
                    if values["resolved_room"]
                    else None
                ),
            )
            for name, values in policies.items()
        },
        brier={
            name: round(group["squared"][name] / resolved, 6) if resolved else None
            for name in MODELS
        },
        disagreement=group["disagreement"],
        fill_timing=group["fill_timing"],
        early_fill_warning=group["early_fill_warning"],
        saved_room_without_pair=counts["all_saved_room_calls"]
        - policies["saved"]["room_calls"],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--through", type=date.fromisoformat, required=True)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Require a resolved pair on the last requested day",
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
        "resolved"
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
