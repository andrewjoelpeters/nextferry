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


def tally_model(counts, rows, vessel, actual, filled):
    if len(rows) != 1 or rows[0]["availability"] in ("ambiguous", "reassigned"):
        return
    row = rows[0]
    state = row["state"]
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


def cases(reference, candidate, day):
    boundary = datetime.combine(day, time(3), PT)
    start, end = (
        int(boundary.timestamp()),
        int((boundary + timedelta(days=1)).timestamp()),
    )
    reference_at = load_outlooks(reference, start - 60 * LEAD, end + 86400)
    candidate_at = load_outlooks(candidate, start - 60 * LEAD, end)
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
    slots = set()
    for slot in forecast_slots | timetable_slots:
        cutoff = slot[2] - 60 * LEAD
        i = bisect_right(dates, cutoff) - 1
        on_roster = (
            i >= 0
            and cutoff - dates[i] <= MAX_TIMETABLE_AGE
            and revisions[i] is not None
            and slot in revisions[i]
        )
        if on_roster or slot in forecast_slots:
            slots.add(slot)
    actuals = defaultdict(set)
    for (a, b, scheduled, vessel), stamps in recorded_departures(
        reference, slots, start, end
    ).items():
        actuals[a, b, scheduled].update((vessel, stamp) for stamp in stamps)
    for slot in sorted(slots):
        cutoff = slot[2] - 60 * LEAD
        issue = latest_outlook(publications, cutoff)
        candidate_issue = latest_outlook(alternatives, cutoff)
        if issue is None or candidate_issue != issue:
            yield slot, None
            continue
        truth_rows = trusted[slot].get(issue, [])
        vessel, actual = known_operation(actuals[slot])
        filled = None
        if actual is not None and actual > cutoff and len(truth_rows) == 1:
            row = truth_rows[0]
            remaining, capacity = row["remaining"], row["capacity"]
            if (
                row["vessel"] == vessel
                and row["availability"] == "reported"
                and row["state"] != "cancelled"
                and capacity
                and remaining is not None
                and 0 <= remaining <= capacity
            ):
                filled = remaining == 0 or observed_fill(
                    trusted[slot], publications, issue, actual, vessel, capacity
                )
        comparison = {
            "known_departure": actual is not None,
            "known_fill": filled is not None,
        }
        for model, rows in (
            ("reference", truth_rows),
            ("candidate", alternate[slot].get(issue, [])),
        ):
            counts = Counter()
            tally_model(counts, rows, vessel, actual, filled)
            comparison[model] = counts
        yield slot, comparison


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
        if summary["pairs"] != summary["slots"]:
            status = "unpaired_issues"
        elif any(candidate[key] < reference[key] for key in coverage):
            status = "coverage_dropped"
        elif reduction is None:
            status = "insufficient_rate_evidence"
        elif reduction <= 0.10:
            status = "point_target_met"
        else:
            status = "point_target_not_met"
        metrics[name] = {
            "reference": old,
            "candidate": new,
            "candidate_over_reference": reduction,
            "status": status,
            "coverage_dropped": [
                key for key in coverage if candidate[key] < reference[key]
            ],
        }
    return metrics


def score(reference, candidate, first, last):
    groups = {
        key: dict(
            slots=0,
            pairs=0,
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
    daily = {}
    for offset in range((last - first).days + 1):
        day = first + timedelta(days=offset)
        day_counts = Counter(dict(slots=0, pairs=0))
        for (a, b, _), pair in cases(reference, candidate, day):
            day_counts["slots"] += 1
            day_counts["pairs"] += pair is not None
            for group in (groups["all"], groups[f"{a}-{b}"]):
                group["slots"] += 1
                if pair is None:
                    continue
                group["pairs"] += 1
                group["known_departures"] += pair["known_departure"]
                group["known_fill"] += pair["known_fill"]
                if all(pair[model]["departure_resolved"] for model in MODELS):
                    group["shared_departure_outcomes"] += 1
                    for model in MODELS:
                        group[f"shared_{model}_late_over_10"] += pair[model][
                            "late_over_10"
                        ]
                group["shared_room_outcomes"] += all(
                    pair[model]["room_resolved"] for model in MODELS
                )
                for model in MODELS:
                    group[model].update(pair[model])
        daily[day.isoformat()] = day_counts
    for group in groups.values():
        group["targets"] = summarize(group)
    return {"lead_minutes": LEAD, "daily_pairing": daily, "groups": groups}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--through", type=date.fromisoformat, required=True)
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
        result = score(reference, candidate, args.start, args.through)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
