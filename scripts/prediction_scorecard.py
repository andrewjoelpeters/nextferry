"""Compare two forecasters at the same saved WSF issue and shared outcome."""

import argparse
import json
import sqlite3
from bisect import bisect_right
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from math import sqrt
from pathlib import Path

from backend.config import TRACKED_DIRECTIONS
from backend.replay import PT
from backend.timetable_coverage import (
    MAX_TIMETABLE_AGE,
    dated_revisions,
    latest_outlook,
    load_outlooks,
)
from scripts.score_fill_risk_shadow import observed_fill, recorded_departures
from scripts.score_next_departure import load_movement, sailing_late_margin

LEAD = 15
MODELS = ("reference", "candidate")
COVERAGE = (
    "departure_issued",
    "departure_resolved",
    "fill_issued",
    "fill_resolved",
    "room_issued",
    "room_resolved",
)
ERRORS = (
    "late_over_10",
    "early_over_10",
    "wrong_vessel",
    "false_room",
    "false_full",
    "cancelled_but_operated",
    "departure_listed_after_departure",
)


def by_slot(outlooks, start, end):
    slots = defaultdict(lambda: defaultdict(list))
    for issue, rows in outlooks.items():
        for row in rows:
            a, b, scheduled = row["origin"], row["destination"], row["scheduled"]
            if (a, b) in TRACKED_DIRECTIONS and start <= scheduled < end:
                slots[a, b, scheduled][issue].append(row)
    return slots


def known_operation(departures):
    if len(departures) == 1:
        vessel, stamp = next(iter(departures))
        if vessel and stamp is not None:
            return vessel, stamp
    return None, None


def tally_model(counts, rows, vessel, actual, filled, *, departed):
    if len(rows) != 1 or rows[0]["availability"] in ("ambiguous", "reassigned"):
        return
    row = rows[0]
    state = row["state"]
    if departed:
        counts["departure_listed_after_departure"] += (
            state != "cancelled" and row["departure"] is not None
        )
        return
    if state == "cancelled":
        counts["cancelled_but_operated"] += actual is not None
        return
    if not row["vessel"]:
        return
    correct_vessel = actual is not None and row["vessel"] == vessel
    if row["departure"] is not None:
        counts["departure_issued"] += 1
        if correct_vessel:
            counts["departure_resolved"] += 1
            error = row["departure"] - actual
            counts["late_over_10"] += error > 600
            counts["early_over_10"] += error < -600
        elif actual is not None:
            counts["wrong_vessel"] += 1
    if state in ("space", "tight", "filling"):
        counts["fill_issued"] += 1
        counts["room_issued"] += state == "space"
        if correct_vessel and filled is not None:
            counts["fill_resolved"] += 1
            counts["room_resolved"] += state == "space"
            counts["false_room"] += state == "space" and filled
            counts["false_full"] += state == "filling" and not filled


def fill_evidence(reports, publications, issue, actual, vessel):
    rows = reports.get(issue, [])
    if len(rows) == 1:
        row = rows[0]
        remaining, capacity = row["remaining"], row["capacity"]
        if (
            row["vessel"] == vessel
            and row["availability"] == "reported"
            and row["state"] != "cancelled"
            and capacity
            and remaining is not None
            and 0 <= remaining <= capacity
        ):
            return remaining == 0 or observed_fill(
                reports, publications, issue, actual, vessel, capacity
            )

    # A later observed zero can settle the outcome even when the issue had no
    # usable count. A continuously open result still requires that initial count.
    for stamp in publications[
        bisect_right(publications, issue) : bisect_right(publications, actual)
    ]:
        rows = reports.get(stamp)
        if not rows:
            continue
        if len(rows) != 1:
            return None
        row = rows[0]
        if (
            row["vessel"] != vessel
            or row["state"] == "cancelled"
            or row["availability"] in ("ambiguous", "reassigned")
        ):
            return None
        count, capacity = row["remaining"], row["capacity"]
        if (
            row["availability"] == "reported"
            and capacity
            and count is not None
            and 0 <= count <= capacity
        ):
            result = observed_fill(
                reports, publications, issue, actual, vessel, capacity
            )
            return True if result is True else None
    return None


def cases(reference, candidate, day, movement=None):
    boundary = datetime.combine(day, time(3), PT)
    start, end = (
        int(boundary.timestamp()),
        int((boundary + timedelta(days=1)).timestamp()),
    )
    reference_at = load_outlooks(reference, start - 86400, end + 86400)
    candidate_at = load_outlooks(candidate, start - 86400, end)
    publications = list(reference_at)
    alternatives = list(candidate_at)
    trusted = by_slot(reference_at, start, end)
    alternate = by_slot(candidate_at, start, end)
    dates, revisions, timetable_slots, _ = dated_revisions(reference, start, end, LEAD)
    forecast_slots = {
        slot
        for source in (trusted, alternate)
        for slot, frames in source.items()
        if min(frames) <= slot[2] - 60 * LEAD
    }

    def roster_index(cutoff):
        i = bisect_right(dates, cutoff) - 1
        if (
            i >= 0
            and cutoff - dates[i] <= MAX_TIMETABLE_AGE
            and revisions[i] is not None
        ):
            return i
        return None

    direction_sets = [
        {slot[:2] for slot in roster} if roster else set() for roster in revisions
    ]
    snapshot_minutes = 0
    dated_minutes = Counter()
    for minute in range(start, end, 60):
        idx = roster_index(minute - 60 * LEAD)
        if idx is not None:
            snapshot_minutes += 1
            dated_minutes.update(direction_sets[idx])
    dated_slots = {
        slot
        for slot in timetable_slots
        if (idx := roster_index(slot[2] - 60 * LEAD)) is not None
        and slot in revisions[idx]
    }
    slots = forecast_slots | dated_slots
    actuals = defaultdict(set)
    for (a, b, scheduled, vessel), stamps in recorded_departures(
        reference, slots, start, end, fractional=True
    ).items():
        actuals[a, b, scheduled].update((vessel, stamp) for stamp in stamps)
    results = []
    for slot in sorted(slots):
        cutoff = slot[2] - 60 * LEAD
        issue = latest_outlook(publications, cutoff)
        candidate_issue = latest_outlook(alternatives, cutoff)
        if issue is None or candidate_issue != issue:
            results.append((slot, slot in dated_slots, None))
            continue
        truth_rows = trusted[slot].get(issue, [])
        vessel, actual = known_operation(actuals[slot])
        departed = actual is not None and actual <= cutoff
        filled = (
            fill_evidence(trusted[slot], publications, issue, actual, vessel)
            if actual is not None and not departed
            else None
        )
        comparison = {
            "known_departure": actual is not None and not departed,
            "departed_by_cutoff": departed,
            "known_fill": filled is not None,
        }
        candidate_rows = alternate[slot].get(issue, [])
        for model, rows in (("reference", truth_rows), ("candidate", candidate_rows)):
            counts = Counter()
            tally_model(counts, rows, vessel, actual, filled, departed=departed)
            comparison[model] = counts
        if movement is not None and all(
            comparison[model]["departure_resolved"] for model in MODELS
        ):
            status, clocks = movement.get(
                (*slot[:2], actual, slot[2], vessel), (None, ())
            )
            if status == "supported_clock" and cutoff < clocks[0]:
                comparison["late_clock_margin"] = sailing_late_margin(
                    clocks[0],
                    clocks[1],
                    [(truth_rows[0]["departure"], candidate_rows[0]["departure"])],
                )
        results.append((slot, slot in dated_slots, comparison))
    return snapshot_minutes, dated_minutes, (end - start) // 60, results


def rate(errors, total):
    if not total:
        return None
    p = errors / total
    z = 1.96
    denominator = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    half_width = z * sqrt((p * (1 - p) + z * z / (4 * total)) / total) / denominator
    return {
        "errors": errors,
        "resolved": total,
        "rate": p,
        "wilson_95": [max(0, center - half_width), min(1, center + half_width)],
    }


def summarize(summary):
    reference, candidate = (summary[name] for name in MODELS)
    routes = (
        ("late_departure", ("departure_issued", "departure_resolved")),
        (
            "false_room",
            ("fill_issued", "fill_resolved", "room_issued", "room_resolved"),
        ),
    )
    metrics = {}
    for name, coverage in routes:
        if name == "late_departure":
            support = summary["shared_departure_outcomes"]
            old = rate(summary["shared_reference_late_over_10"], support)
            new = rate(summary["shared_candidate_late_over_10"], support)
        else:
            old, new = (
                rate(counts["false_room"], counts["room_resolved"])
                for counts in (reference, candidate)
            )
        reduction = new["rate"] / old["rate"] if new and old and old["rate"] else None
        incomplete = (
            summary["dated_direction_minutes"] < summary["possible_direction_minutes"]
        )
        unpaired = summary["pairs"] != summary["slots"]
        if incomplete:
            status = "incomplete_timetable"
        elif unpaired:
            status = "unpaired_issues"
        elif any(candidate[key] < reference[key] for key in coverage):
            status = "coverage_dropped"
        elif reduction is None:
            status = "insufficient_rate_evidence"
        elif 10 * new["errors"] * old["resolved"] <= old["errors"] * new["resolved"]:
            status = "point_target_met"
        else:
            status = "point_target_not_met"
        metrics[name] = {
            "reference": old,
            "candidate": new,
            "candidate_over_reference": reduction,
            "status": status,
            "unpaired_slots": summary["slots"] - summary["pairs"],
            "coverage_dropped": [
                key for key in coverage if candidate[key] < reference[key]
            ],
        }
    return metrics


def score(reference, candidate, first, last, *, movement=None):
    groups = {
        key: dict(
            slots=0,
            pairs=0,
            dated_slots=0,
            dated_snapshot_minutes=0,
            dated_direction_minutes=0,
            possible_direction_minutes=0,
            departed_by_cutoff=0,
            known_departures=0,
            known_fill=0,
            shared_departure_outcomes=0,
            shared_reference_late_over_10=0,
            shared_candidate_late_over_10=0,
            shared_room_outcomes=0,
            reference=Counter(dict.fromkeys((*COVERAGE, *ERRORS), 0)),
            candidate=Counter(dict.fromkeys((*COVERAGE, *ERRORS), 0)),
        )
        for key in ("all", *(f"{a}-{b}" for a, b in sorted(TRACKED_DIRECTIONS)))
    }
    clock_counts = {key: Counter() for key in groups}
    daily = {}
    for offset in range((last - first).days + 1):
        day = first + timedelta(days=offset)
        snapshots, minutes, possible, rows = cases(reference, candidate, day, movement)
        daily_minutes = {
            f"{a}-{b}": minutes[a, b] for a, b in sorted(TRACKED_DIRECTIONS)
        }
        day_counts = dict(
            slots=0,
            pairs=0,
            dated_slots=0,
            dated_snapshot_minutes=snapshots,
            service_minutes=possible,
            dated_by_direction=daily_minutes,
        )
        groups["all"]["dated_snapshot_minutes"] += snapshots
        groups["all"]["dated_direction_minutes"] += sum(daily_minutes.values())
        groups["all"]["possible_direction_minutes"] += possible * len(daily_minutes)
        for direction, known in daily_minutes.items():
            groups[direction]["dated_snapshot_minutes"] += snapshots
            groups[direction]["dated_direction_minutes"] += known
            groups[direction]["possible_direction_minutes"] += possible
        for (a, b, _), dated, pair in rows:
            day_counts["slots"] += 1
            day_counts["pairs"] += pair is not None
            day_counts["dated_slots"] += dated
            for key in ("all", f"{a}-{b}"):
                group = groups[key]
                group["slots"] += 1
                group["dated_slots"] += dated
                if pair is None:
                    continue
                group["pairs"] += 1
                group["known_departures"] += pair["known_departure"]
                group["departed_by_cutoff"] += pair["departed_by_cutoff"]
                group["known_fill"] += pair["known_fill"]
                if all(pair[model]["departure_resolved"] for model in MODELS):
                    group["shared_departure_outcomes"] += 1
                    for model in MODELS:
                        group[f"shared_{model}_late_over_10"] += pair[model][
                            "late_over_10"
                        ]
                    if "late_clock_margin" in pair:
                        low, high = pair["late_clock_margin"]
                        clock_counts[key]["supported"] += 1
                        clock_counts[key]["low"] += low
                        clock_counts[key]["high"] += high
                        for model in MODELS:
                            clock_counts[key][model] += pair[model]["late_over_10"]
                group["shared_room_outcomes"] += all(
                    pair[model]["room_resolved"] for model in MODELS
                )
                for model in MODELS:
                    group[model].update(pair[model])
        daily[day.isoformat()] = day_counts
    for key, group in groups.items():
        group["targets"] = summarize(group)
        if movement is not None:
            counts = clock_counts[key]
            supported = counts["supported"]
            group["late_clock_sensitivity"] = dict(
                target_rate_ratio=0.1,
                shared_resolved=group["shared_departure_outcomes"],
                supported_before_bracket=supported,
                recorded_reference_late=counts["reference"],
                recorded_candidate_late=counts["candidate"],
                conditional_target_margin_bounds=[
                    counts["low"] / (10 * supported),
                    counts["high"] / (10 * supported),
                ]
                if supported
                else None,
            )
    return {"lead_minutes": LEAD, "daily_pairing": daily, "groups": groups}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--through", type=date.fromisoformat, required=True)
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
            movement=load_movement(args.departure_movement)
            if args.departure_movement
            else None,
        )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
