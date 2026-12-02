"""Compare next recorded departures at fixed wall-clock decision times."""

import argparse
import json
import sqlite3
from bisect import bisect_right
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from math import isfinite
from pathlib import Path

from backend.config import TRACKED_DIRECTIONS
from backend.replay import PT
from backend.timetable_coverage import latest_outlook, load_outlooks

STEP = 5 * 60
HORIZON = 4 * 3600
DELAY_BANDS = ((7200, "120m_or_more"), (1800, "30m_to_120m"), (0, "under_30m"))
POSITION_GROUPS = (
    "next_clock_supported_before_departure_bracket",
    "decision_inside_next_departure_bracket",
    "next_clock_near_position_bracket",
    "next_clock_conflicts_with_positions",
    "next_clock_lacks_position_evidence",
)
METRICS = (
    "issued",
    "no_rankable_forecast",
    "ambiguous_order",
    "loading_order_eligible",
    "loading_order_changed",
    "estimate_before_decision",
    "already_departed",
    "scored",
    "wrong_next_sailing",
    "wrong_next_vessel",
    "late_over_10",
    "early_over_10",
    "absolute_error_seconds",
)


def possible_epochs(value):
    clock = datetime.fromisoformat(value)
    if clock.utcoffset() is not None:
        return {clock.timestamp()}
    # Old collector exports used bare Pacific clocks. At a clock change,
    # keep both possibilities so the event can't make a competing one seem first.
    return {clock.replace(tzinfo=PT, fold=fold).timestamp() for fold in (0, 1)}


def departure_history(db, start, end):
    operations = defaultdict(set)
    choices = defaultdict(set)
    for a, b, scheduled, vessel, actual in db.execute(
        """SELECT departing_terminal_id, arriving_terminal_id,
                  scheduled_departure, vessel_name, actual_departure
           FROM sailing_events
           WHERE unixepoch(actual_departure) BETWEEN ? AND ?
              OR unixepoch(scheduled_departure) BETWEEN ? AND ?""",
        # SQLite interprets bare Pacific text as UTC in the query.
        (
            start - HORIZON - 9 * 3600,
            end + HORIZON,
            start - HORIZON - 9 * 3600,
            end + HORIZON,
        ),
    ):
        if (a, b) not in TRACKED_DIRECTIONS:
            continue
        stamps = possible_epochs(actual)
        for slot in possible_epochs(scheduled):
            operations[a, b, slot].update((vessel, stamp) for stamp in stamps)
            for stamp in stamps:
                if start < stamp <= end + HORIZON:
                    choices[a, b].add((stamp, slot, vessel))
    return operations, {
        direction: sorted(rows, key=lambda row: row[0])
        for direction, rows in choices.items()
    }


def unambiguous(row, active):
    return (
        row["vessel"]
        and row["availability"] not in ("ambiguous", "reassigned")
        and sum(other["departure"] == row["departure"] for other in active) == 1
        and sum(other["scheduled"] == row["scheduled"] for other in active) == 1
    )


def observed_depletion(row, frames, issue, decision):
    points = row.get("points", ())
    if row["availability"] != "reported" or len(points) < 2:
        return False
    (previous, count), (last, remaining) = points[-2:]
    capacity = row.get("capacity")
    receipt = row.get("space_received_at", decision + 1)
    if (
        last != issue
        or row.get("observed") != issue
        or previous >= last
        or last in row.get("breaks", ())
        or remaining != row.get("remaining")
        or not capacity
        or not 0 <= remaining < count <= capacity
        or not 0 <= decision - receipt <= 90
        or receipt > issue
    ):
        return False
    earlier = [
        candidate
        for candidate in frames.get(previous, ())
        if all(candidate[k] == row[k] for k in ("origin", "destination", "scheduled"))
    ]
    if len(earlier) != 1:
        return False
    prior = earlier[0]
    prior_receipt = prior.get("space_received_at", previous + 1)
    return (
        prior["vessel"] == row["vessel"]
        and prior["state"] != "cancelled"
        and prior["availability"] == "reported"
        and prior.get("observed") == previous
        and prior.get("remaining") == count
        and prior.get("capacity") == capacity
        and 0 <= previous - prior_receipt <= 90
        and 0 < receipt - prior_receipt <= 420
    )


def loading_order(first, second, active, issue):
    return (
        all(
            0 <= issue - row.get("dock_observed", issue + 1) <= 180
            for row in (first, second)
        )
        and first["vessel"] != second["vessel"]
        and unambiguous(second, active)
        and min(first["scheduled"], second["scheduled"]) < issue
        and max(first["scheduled"], second["scheduled"]) <= issue + 1200
        and second["departure"] - first["departure"] <= 300
    )


def first_forecast(frames, issue, direction, *, loading_decision=None):
    active = sorted(
        (
            row
            for row in frames[issue]
            if (row["origin"], row["destination"]) == direction
            and row["state"] != "cancelled"
            and row["departure"] is not None
        ),
        key=lambda row: row["departure"],
    )
    if not active:
        return None, Counter(no_rankable_forecast=1)
    first = active[0]
    if not unambiguous(first, active):
        return None, Counter(ambiguous_order=1)
    counts = Counter(issued=1)
    if loading_decision is not None and len(active) >= 2:
        second = active[1]
        if loading_order(first, second, active, issue):
            counts["loading_order_eligible"] += 1
            if observed_depletion(
                second, frames, issue, loading_decision
            ) and not observed_depletion(first, frames, issue, loading_decision):
                first = second
                counts["loading_order_changed"] += 1
    return (first["departure"], first["scheduled"], first["vessel"]), counts


def model_counts(forecast, counts, truth, minute, operated):
    if forecast is None:
        return counts
    estimate, scheduled, vessel = forecast
    counts["estimate_before_decision"] += estimate < minute
    if len(operated) == 1:
        observed_vessel, stamp = next(iter(operated))
        counts["already_departed"] += observed_vessel == vessel and stamp <= minute
    if truth is not None:
        actual, actual_slot, actual_vessel = truth
        error = estimate - actual
        counts.update(
            scored=1,
            wrong_next_sailing=(scheduled, vessel) != (actual_slot, actual_vessel),
            wrong_next_vessel=vessel != actual_vessel,
            late_over_10=error > 600,
            early_over_10=error < -600,
            absolute_error_seconds=abs(error),
        )
    return counts


def group():
    return dict(
        decisions=0,
        paired_issues=0,
        no_observed_next=0,
        ambiguous_next=0,
        known_next=0,
        shared_scored=0,
        shared_sailings=set(),
        **{
            name: Counter(dict.fromkeys(METRICS, 0))
            for name in (
                "reference",
                "candidate",
                "shared_reference",
                "shared_candidate",
            )
        },
    )


def tally(groups, paired, truth_status, results, sailing):
    for counts in groups:
        counts["decisions"] += 1
        counts[truth_status] += 1
        if not paired:
            continue
        counts["paired_issues"] += 1
        shared = all(model["scored"] for model in results.values())
        counts["shared_scored"] += shared
        if shared:
            counts["shared_sailings"].add(sailing)
        for name, model in results.items():
            counts[name].update(model)
            if shared:
                counts[f"shared_{name}"].update(model)


def service_start(day):
    return int(datetime.combine(day, time(3), PT).timestamp())


def collect_example(examples, direction, truth, decision, issue, forecasts, results):
    flags = {
        name: [
            key
            for key in ("wrong_next_sailing", "late_over_10", "already_departed")
            if counts[key]
        ]
        for name, counts in results.items()
    }
    if not any(flags.values()):
        return
    key = direction, truth[1], truth[2]
    rank = (
        bool(flags["candidate"]) and not flags["reference"],
        len(flags["candidate"]),
        len(flags["reference"]),
        decision,
    )
    if key not in examples or rank > examples[key][0]:
        examples[key] = (
            rank,
            dict(
                direction=direction,
                decision=decision,
                issue=issue,
                recorded=truth,
                reference=forecasts["reference"],
                candidate=forecasts["candidate"],
                flags=flags,
            ),
        )


def load_movement(path):
    evidence = {}
    with path.open() as stream:
        for line in stream:
            row = json.loads(line)
            key = tuple(
                row[field]
                for field in ("origin", "destination", "actual", "scheduled", "vessel")
            )
            value = row["status"], row["position_clocks"]
            if value[0] == "supported_clock":
                clocks = value[1]
                if (
                    len(clocks) != 3
                    or not all(isfinite(stamp) for stamp in clocks)
                    or not clocks[0] <= row["actual"] <= clocks[1] < clocks[2]
                ):
                    raise ValueError(f"Invalid supported departure bracket for {key}")
            if key in evidence and value != evidence[key]:
                raise ValueError(f"Conflicting movement evidence for {key}")
            evidence[key] = value
    return evidence


def movement_group(evidence, direction, truth, minute):
    status, stamps = evidence.get((*direction, *truth), ("", ()))
    if status == "supported_clock":
        if minute < stamps[0]:
            return "next_clock_supported_before_departure_bracket"
        return "decision_inside_next_departure_bracket"
    if status == "clock_near_position_bracket":
        return "next_clock_near_position_bracket"
    if status in (
        "movement_outside_clock_bracket",
        "reported_at_origin_after_clock",
        "inconsistent_position_sequence",
    ):
        return "next_clock_conflicts_with_positions"
    return "next_clock_lacks_position_evidence"


def sailing_late_margin(lower, upper, estimates):
    # Ten times the candidate miss count minus the reference miss count.
    # An estimate ceases to count as late at exactly estimate minus ten minutes.
    changes = Counter()
    margin = 0
    for reference, candidate in estimates:
        for estimate, weight in ((reference, -1), (candidate, 10)):
            cutoff = estimate - 600
            if lower < cutoff:
                margin += weight
                if cutoff <= upper:
                    changes[cutoff] -= weight
    low = high = margin
    for cutoff in sorted(changes):
        margin += changes[cutoff]
        low, high = min(low, margin), max(high, margin)
    return low, high


def late_clock_sensitivity(movement, predictions, groups):
    low = high = 0
    for (direction, truth), estimates in predictions.items():
        _, (lower, upper, _) = movement[(*direction, *truth)]
        sailing_low, sailing_high = sailing_late_margin(lower, upper, estimates)
        low += sailing_low
        high += sailing_high
    sample = groups["next_clock_supported_before_departure_bracket"]
    decisions = sample["shared_scored"]
    return dict(
        target_rate_ratio=0.1,
        all_shared_scored_decisions=groups["all"]["shared_scored"],
        supported_before_bracket_decisions=decisions,
        supported_sailings=len(predictions),
        recorded_reference_late=sample["shared_reference"]["late_over_10"],
        recorded_candidate_late=sample["shared_candidate"]["late_over_10"],
        conditional_target_margin_bounds=[
            low / (10 * decisions),
            high / (10 * decisions),
        ]
        if decisions
        else None,
    )


def score(reference, candidate, first, last, *, loading_shadow=False, movement=None):
    start = service_start(first)
    end = service_start(last + timedelta(days=1))
    groups = {
        label: group()
        for label in (
            "all",
            *(f"{a}-{b}" for a, b in sorted(TRACKED_DIRECTIONS)),
            *(label for _, label in DELAY_BANDS),
            "next_two_within_15m",
            "loading_order_eligible",
            "loading_order_changed",
            *(POSITION_GROUPS if movement is not None else ()),
        )
    }
    operations, departures = departure_history(reference, start, end)
    daily = {}
    examples = {}
    bracket_predictions = defaultdict(list)
    for offset in range((last - first).days + 1):
        day = first + timedelta(days=offset)
        begin, finish = service_start(day), service_start(day + timedelta(days=1))
        history_start = begin - 420 if loading_shadow else begin
        archives = {
            "reference": load_outlooks(
                reference, history_start, finish, verify_issue_clock=True
            ),
            "candidate": load_outlooks(
                candidate, history_start, finish, verify_issue_clock=True
            ),
        }
        issues = {name: list(rows) for name, rows in archives.items()}
        daily[day.isoformat()] = group()
        day_examples = {}
        for direction in sorted(TRACKED_DIRECTIONS):
            choices = departures.get(direction, [])
            actual_times = [item[0] for item in choices]
            for minute in range(begin, finish, STEP):
                index = bisect_right(actual_times, minute)
                truth = None
                position = None
                status = "no_observed_next"
                buckets = [
                    groups["all"],
                    groups[f"{direction[0]}-{direction[1]}"],
                    daily[day.isoformat()],
                ]
                if index < len(choices) and actual_times[index] - minute <= HORIZON:
                    actual, scheduled, vessel = choices[index]
                    if (
                        not vessel
                        or len(operations[*direction, scheduled]) != 1
                        or actual_times[index : index + 2] == [actual, actual]
                    ):
                        status = "ambiguous_next"
                    else:
                        status = "known_next"
                        truth = actual, scheduled, vessel
                        if movement is not None:
                            position = movement_group(
                                movement, direction, truth, minute
                            )
                            buckets.append(groups[position])
                        band = next(
                            label
                            for floor, label in DELAY_BANDS
                            if max(0, actual - scheduled) >= floor
                        )
                        buckets.append(groups[band])
                        if index + 1 < len(choices):
                            following, slot, name = choices[index + 1]
                            if (
                                following - actual <= 900
                                and name
                                and len(operations[*direction, slot]) == 1
                                and actual_times[index + 1 : index + 3]
                                != [following, following]
                            ):
                                buckets.append(groups["next_two_within_15m"])
                issue = latest_outlook(issues["reference"], minute)
                paired = issue is not None and issue == latest_outlook(
                    issues["candidate"], minute
                )
                results = {}
                if paired:
                    forecasts = {}
                    for name, frames in archives.items():
                        forecast, counts = first_forecast(
                            frames,
                            issue,
                            direction,
                            loading_decision=minute
                            if loading_shadow
                            and name == "candidate"
                            and minute - issue <= 90
                            else None,
                        )
                        operated = (
                            operations.get((*direction, forecast[1]), ())
                            if forecast
                            else ()
                        )
                        results[name] = model_counts(
                            forecast, counts, truth, minute, operated
                        )
                        forecasts[name] = forecast
                    if all(model["scored"] for model in results.values()):
                        if position == POSITION_GROUPS[0]:
                            bracket_predictions[direction, truth].append(
                                (forecasts["reference"][0], forecasts["candidate"][0])
                            )
                        collect_example(
                            day_examples,
                            direction,
                            truth,
                            minute,
                            issue,
                            forecasts,
                            results,
                        )
                    for label in ("loading_order_eligible", "loading_order_changed"):
                        if results["candidate"][label]:
                            buckets.append(groups[label])
                tally(buckets, paired, status, results, (direction, truth))
        examples[day.isoformat()] = [
            example
            for _, example in sorted(
                day_examples.values(), key=lambda item: item[0], reverse=True
            )[:6]
        ]
    for counts in (*groups.values(), *daily.values()):
        counts["shared_sailings"] = len(counts["shared_sailings"])
    report = {
        "decision_interval_seconds": STEP,
        "outcome_horizon_seconds": HORIZON,
        "truth": "next_recorded_departure",
        "loading_order_shadow": loading_shadow,
        "groups": groups,
        "daily": daily,
        "examples": examples,
    }
    if movement is not None:
        report["late_clock_sensitivity"] = late_clock_sensitivity(
            movement, bracket_predictions, groups
        )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--through", type=date.fromisoformat, required=True)
    parser.add_argument("--loading-order-shadow", action="store_true")
    parser.add_argument(
        "--departure-movement", type=Path, help="Per-departure position evidence JSONL"
    )
    args = parser.parse_args()
    if args.through < args.start:
        parser.error("--through must be on or after --start")
    with (
        closing(
            sqlite3.connect(args.reference.resolve().as_uri() + "?mode=ro", uri=True)
        ) as reference,
        closing(
            sqlite3.connect(args.candidate.resolve().as_uri() + "?mode=ro", uri=True)
        ) as candidate,
    ):
        reference.execute("BEGIN")
        candidate.execute("BEGIN")
        result = score(
            reference,
            candidate,
            args.start,
            args.through,
            loading_shadow=args.loading_order_shadow,
            movement=load_movement(args.departure_movement)
            if args.departure_movement
            else None,
        )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
