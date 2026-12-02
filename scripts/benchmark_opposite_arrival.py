"""Test whether the opposite boat improves WSF's near-terminal arrival ETA."""

import argparse
import json
import sqlite3
from bisect import bisect_right
from collections import defaultdict, namedtuple
from contextlib import closing
from datetime import datetime
from itertools import groupby
from math import ceil
from pathlib import Path
from statistics import mean, median

from backend.config import TRACKED_DIRECTIONS
from backend.next_sailings import predict_eta_bounded_delay
from backend.replay import PT

TRAIN_END = int(datetime(2025, 12, 29, 3, tzinfo=PT).timestamp())
TEST_START = int(datetime(2026, 1, 5, 3, tzinfo=PT).timestamp())
Poll = namedtuple(
    "Poll", "received vessel origin destination dock scheduled eta left name"
)


def offset_epoch(value):
    try:
        stamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return stamp.timestamp() if stamp.utcoffset() is not None else None


def crossing(poll):
    if (
        poll
        and not poll.dock
        and poll.scheduled
        and poll.left
        and poll.scheduled - 300 <= poll.left <= poll.received
    ):
        return (poll.vessel, poll.origin, poll.destination, poll.scheduled, poll.left)
    return None


def replay(db):
    db.create_function("offset_epoch", 1, offset_epoch, deterministic=True)
    polls = db.execute("""
        SELECT offset_epoch(collected_at), vessel_id, departing_terminal_id,
               arriving_terminal_id, at_dock, offset_epoch(scheduled_departure),
               offset_epoch(eta), offset_epoch(left_dock), vessel_name
        FROM vessel_snapshots WHERE in_service ORDER BY 1
    """)
    latest = {}
    candidates = {}
    lefts = defaultdict(set)
    arrivals = defaultdict(set)
    for stamp, rows in groupby(polls, key=lambda row: row[0]):
        if stamp is None:
            continue
        by_vessel = defaultdict(set)
        for row in rows:
            by_vessel[row[1]].add(Poll(*row))
        batch = {
            v: next(iter(choices))
            for v, choices in by_vessel.items()
            if len(choices) == 1
        }
        ambiguous_routes = {
            tuple(sorted((poll.origin, poll.destination)))
            for choices in by_vessel.values()
            if len(choices) > 1
            for poll in choices
            if (poll.origin, poll.destination) in TRACKED_DIRECTIONS
        }
        by_route = defaultdict(list)
        docked = defaultdict(set)
        for poll in batch.values():
            direction = (poll.origin, poll.destination)
            if direction not in TRACKED_DIRECTIONS:
                continue
            by_route[tuple(sorted(direction))].append(poll)
            if poll.dock:
                docked[poll.origin].add(poll.vessel)
        for poll in batch.values():
            pair = (poll.origin, poll.destination)
            if pair not in TRACKED_DIRECTIONS:
                continue
            if poll.dock:
                prior = latest.get(poll.vessel)
                key = crossing(prior)
                if (
                    key
                    and (prior.origin, prior.destination) == pair[::-1]
                    and 0 < stamp - prior.received <= 360
                    and (key[3] >= TRAIN_END or stamp < TRAIN_END)
                ):
                    arrivals[key].add(
                        (prior.received, stamp, frozenset(docked[poll.origin]))
                    )
                continue

            key = crossing(poll)
            if key and (stamp < TRAIN_END or key[3] >= TRAIN_END):
                lefts[key[:4]].add(key[-1])
            route_key = tuple(sorted(pair))
            route = by_route[route_key]
            if (
                not key
                or route_key in ambiguous_routes
                or key[:4] in candidates
                or not poll.eta
                or not 120 <= poll.eta - stamp <= 600
            ):
                continue
            opposite = [p for p in route if (p.origin, p.destination) == pair[::-1]]
            if len(route) != 2 or len(opposite) != 1:
                continue
            other = opposite[0]
            if not other.scheduled or (not other.dock and not crossing(other)):
                continue
            late = (stamp if other.dock else other.left) - other.scheduled >= 300
            candidates[key[:4]] = (
                key,
                poll.received,
                poll.eta,
                poll.name,
                other.vessel,
                late,
                bool(other.dock),
            )
        # Ambiguous rows invalidate the previous state for this vessel.
        latest.update((v, batch.get(v)) for v in by_vessel)
    for key, issue, eta, name, other, late, occupied in candidates.values():
        values = arrivals[key]
        bracket = next(iter(values)) if len(values) == 1 else None
        if not bracket or issue > bracket[0] or len(lefts[key[:4]]) != 1:
            yield key, issue, eta, late, occupied, name, None
            continue
        low, high, at_terminal = bracket
        yield key, issue, eta, late, occupied, name, (low, high, other in at_terminal)


def fit(rows):
    buckets = defaultdict(list)
    for key, issue, eta, late, occupied, _, bracket in rows:
        if bracket and max(issue, key[3], bracket[1]) < TRAIN_END:
            residual = (bracket[0] + bracket[1]) / 2 - eta
            direction = key[1:3]
            for bucket in (
                (direction,),
                (direction, "late", late),
                (direction, "dock", occupied),
            ):
                buckets[bucket].append(residual)
    return {
        bucket: median(values)
        for bucket, values in buckets.items()
        if len(values) >= 30
    }


def score(rows, offsets):
    cohorts = defaultdict(list)
    for key, issue, eta, late, dock, _, bracket in rows:
        if issue >= TEST_START:
            direction = key[1:3]
            for cohort in ("all", "occupied" if dock else "clear"):
                cohorts[direction, cohort].append((issue, eta, late, dock, bracket))

    def errors(issues, choices, index):
        overshoot = []
        for issue, eta, late, dock, (low, high, _) in issues:
            predicted = max(issue, eta + choices[(False, late, dock)[index]])
            overshoot.append((predicted - min(high, max(low, predicted))) / 60)
        if not overshoot:
            return None
        absolute = sorted(map(abs, overshoot))
        return {
            "mean_miss_min": round(mean(absolute), 2),
            "p90_miss_min": round(absolute[ceil(0.9 * len(absolute)) - 1], 2),
            "early_over_5": sum(e < -5 for e in overshoot),
            "late_over_5": sum(e > 5 for e in overshoot),
        }

    results = []
    for (direction, cohort), eligible in sorted(cohorts.items()):
        paired = [row for row in eligible if row[-1]]
        base = offsets.get((direction,), 0)
        results.append(
            {
                "direction": direction,
                "cohort": cohort,
                "eligible": len(eligible),
                "paired": len(paired),
                "other_reported_docked_at_arrival": sum(r[-1][2] for r in paired),
                "mean_bracket_min": round(
                    mean((r[-1][1] - r[-1][0]) / 60 for r in paired), 2
                )
                if paired
                else None,
                "wsf_eta": errors(paired, {False: 0}, 0),
                "direction_eta": errors(paired, {False: base}, 0),
                "opposite_late": errors(
                    paired,
                    {
                        flag: offsets.get((direction, "late", flag), base)
                        for flag in (False, True)
                    },
                    1,
                ),
                "target_occupied": errors(
                    paired,
                    {
                        flag: offsets.get((direction, "dock", flag), base)
                        for flag in (False, True)
                    },
                    2,
                ),
            }
        )
    return results


def return_cases(db, arrivals):
    """Join the latest public return sailing available by issue, then its outcome."""
    db.create_function("offset_epoch", 1, offset_epoch, deterministic=True)
    frames = defaultdict(lambda: defaultdict(set))
    for a, b, stamp, scheduled, name in db.execute("""
        SELECT departing_terminal_id, arriving_terminal_id, offset_epoch(collected_at),
            offset_epoch(departure_time), vessel_name FROM sailing_space_snapshots
        """):
        if stamp is not None:
            frame = frames[stamp]
            if (a, b) in TRACKED_DIRECTIONS and scheduled is not None:
                frame[a, b].add((scheduled, name))
    stamps = sorted(frames)
    outcomes = defaultdict(set)
    movements = defaultdict(set)
    for vessel, a, b, scheduled, actual in db.execute("""
        SELECT vessel_id, departing_terminal_id, arriving_terminal_id,
            offset_epoch(scheduled_departure), offset_epoch(left_dock)
        FROM vessel_snapshots WHERE in_service AND NOT at_dock
        AND offset_epoch(left_dock) <= offset_epoch(collected_at)
        """):
        movements[vessel].add(actual)
        if (a, b) in TRACKED_DIRECTIONS:
            outcomes[vessel, a, b, scheduled].add(actual)
    movements = {vessel: sorted(times) for vessel, times in movements.items()}

    seen = set()
    for key, issue, eta, late, occupied, name, bracket in arrivals:
        if issue < TEST_START:
            continue
        vessel, a, b, inbound_schedule, departed = key
        i = bisect_right(stamps, issue)
        if not i or issue - stamps[i - 1] > 360:
            continue
        frame = frames[stamps[i - 1]].get((b, a), ())
        slots = [
            scheduled
            for scheduled, boat in frame
            if boat == name and inbound_schedule < scheduled <= issue + 7200
        ]
        if not slots:
            continue
        scheduled = min(slots)
        slot = (b, a, scheduled)
        if slot in seen or sum(t == scheduled for t, _ in frame) != 1:
            continue
        actuals = outcomes[vessel, b, a, scheduled]
        actual = next(iter(actuals)) if len(actuals) == 1 else None
        times = movements.get(vessel, ())
        i = bisect_right(times, departed)
        if actual and i < len(times) and times[i] < actual:
            continue
        seen.add(slot)
        if not bracket or not actual or actual < bracket[1]:
            actual = None
        yield (
            (b, a),
            eta,
            issue,
            late,
            occupied,
            (departed - inbound_schedule) // 60,
            scheduled,
            actual,
        )


def score_returns(cases, offsets):
    cohorts = defaultdict(list)
    for case in cases:
        direction, _, _, _, occupied, *_ = case
        cohorts[direction, "all"].append(case)
        if occupied:
            cohorts[direction, "occupied"].append(case)

    result = []
    for (direction, cohort), cases in sorted(cohorts.items()):
        inbound = direction[::-1]
        base = offsets.get((inbound,), 0)
        route = "sea-bi" if direction[0] in (3, 7) else "ed-king"
        measured = defaultdict(list)
        for _, eta, issue, late, occupied, delay, scheduled, actual in cases:
            if actual is None:
                continue
            for model, offset in (
                ("wsf_eta", 0),
                ("direction_eta", base),
                ("opposite_late", offsets.get((inbound, "late", late), base)),
                ("target_occupied", offsets.get((inbound, "dock", occupied), base)),
            ):
                prediction = predict_eta_bounded_delay(
                    delay,
                    datetime.fromtimestamp(max(issue, eta + offset), PT),
                    datetime.fromtimestamp(scheduled, PT),
                    route,
                )
                measured[model].append(
                    (prediction.predicted_departure.timestamp() - actual) / 60
                )
        result.append(
            {
                "direction": direction,
                "cohort": cohort,
                "eligible": len(cases),
                "paired": len(measured["wsf_eta"]),
                "models": {
                    model: {
                        "mae": round(mean(map(abs, errors)), 2),
                        "early_over_5": sum(e < -5 for e in errors),
                        "late_over_2": sum(e > 2 for e in errors),
                    }
                    for model, errors in measured.items()
                    if errors
                },
            }
        )
    return result


def evaluate(path, offsets, rows):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return {
            "arrivals": score(rows, offsets),
            "returns": score_returns(return_cases(db, rows), offsets),
        }


def load(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return list(replay(db))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("winter", type=Path)
    parser.add_argument("--holdout", type=Path)
    args = parser.parse_args()
    winter = load(args.winter)
    offsets = fit(winter)
    result = {"winter": evaluate(args.winter, offsets, winter)}
    if args.holdout:
        result["holdout"] = evaluate(args.holdout, offsets, load(args.holdout))
    print(json.dumps(result, indent=2))
