"""Compare public WSF delay advice with a reconstructed vessel forecast."""

import argparse
import json
import re
import sqlite3
from bisect import bisect_right
from collections import Counter, defaultdict
from contextlib import closing
from datetime import UTC, datetime
from math import ceil
from pathlib import Path

from backend.config import CROSSING_TIME_MINUTES
from backend.next_sailings import (
    _TURNAROUND_FLOOR,
    _delay_service_day,
    predict_eta_bounded_delay,
)
from backend.replay import PT
from backend.service_post_history import POST_PREFIX, indexed_millis, linked_bulletin

DIRECTIONS = {
    (3, 7): "sea-bi",
    (7, 3): "sea-bi",
    (8, 12): "ed-king",
    (12, 8): "ed-king",
}
ROUTE_NAMES = {"sea/bi": "sea-bi", "edm/king": "ed-king"}
HEADER = re.compile(r"^(sea/bi|edm/king)\s*-\s*(?:update\s*-\s*)?(.*)$")
DELAY = re.compile(
    r"(.+?) (?:is |are )?running (?:an? estimated )?(\d+)"
    r"(?:\s*(?:-|–|to)\s*(\d+))? (?:minutes?|mins) behind schedule\.?"
)
RECOVERY = re.compile(r"(.+?) (?:is |are )?back on schedule\.?")
MODELS = ("telemetry", "notice_midpoint", "bounded_blend", "named_upper_cap")


def decode(text):
    title = text.casefold().removesuffix("read full alert").strip()
    header = HEADER.fullmatch(title)
    if not header:
        return None
    route, body = ROUTE_NAMES[header[1]], header[2]
    match = DELAY.fullmatch(body) or RECOVERY.fullmatch(body)
    if not match:
        return route, None, None
    subject = re.sub(r"^#[12]\s+", "", match[1])
    if subject in {"vessels", "both vessels"}:
        subject = "route"
    if not subject or subject in {"vessel", "the vessel"} or match.re == RECOVERY:
        return route, subject, None
    low, high = int(match[2]), int(match[3] or match[2])
    return route, subject, (low, high) if 0 < low <= high <= 180 else None


def notices(files):
    by_route = defaultdict(dict)
    for path in files:
        for line in path.read_text().splitlines():
            item = json.loads(line)
            if not item["uri"].startswith(POST_PREFIX):
                continue
            decoded = decode(item["record"]["text"])
            if decoded:
                route, subject, bounds = decoded
                issue = indexed_millis(item["indexedAt"])
                bulletin = linked_bulletin(item["record"])
                row = issue, subject, bounds, bulletin
                saved = by_route[route].setdefault(item["uri"], row)
                if saved != row:
                    raise ValueError(f"Conflicting public post {item['uri']}")
    return {
        route: sorted(rows.values(), key=lambda x: x[0])
        for route, rows in by_route.items()
    }


def epoch(value):
    if not value:
        return None
    dt = datetime.fromisoformat(value)
    return dt.timestamp() if dt.utcoffset() is not None else None


def horizon_forecast(direction, scheduled, issue, poll):
    received, at_dock, origin, destination, assigned, left, eta = poll
    if not 0 <= issue - received <= 360 or assigned is None:
        return None
    route = DIRECTIONS[direction]
    turnaround = _TURNAROUND_FLOOR[route] * 60
    if (origin, destination) == direction and assigned == scheduled and at_dock:
        floor = max(scheduled, eta + turnaround) if eta and eta <= issue else scheduled
        baseline = scheduled + 60 * ceil((floor - scheduled) / 60)
        return baseline, baseline
    if (origin, destination) != direction[::-1] or not 0 < scheduled - assigned <= 7200:
        return None
    if _delay_service_day(datetime.fromtimestamp(assigned, UTC)) != _delay_service_day(
        datetime.fromtimestamp(scheduled, UTC)
    ):
        return None
    if at_dock:
        ready = eta + turnaround if eta and eta <= issue else issue
        if ready > issue:
            ready = assigned + 60 * ceil((ready - assigned) / 60)
        departed = max(issue, assigned, ready)
        arrival = departed + CROSSING_TIME_MINUTES[route] * 60
    elif left is not None and assigned - 300 <= left <= received:
        departed = left
        arrival = (
            eta
            if eta and eta > left and eta >= issue
            else max(issue, left + CROSSING_TIME_MINUTES[route] * 60)
        )
    else:
        return None
    trace = predict_eta_bounded_delay(
        int((departed - assigned) // 60),
        datetime.fromtimestamp(arrival, UTC),
        datetime.fromtimestamp(scheduled, UTC),
        route,
    )
    floor = scheduled + 60 * max(0, ceil((arrival + turnaround - scheduled) / 60))
    return trace.predicted_departure.timestamp(), floor


def read_history(db):
    fleet = defaultdict(dict)
    spaces = defaultdict(lambda: defaultdict(set))
    slots = set()
    for vessel, received, docked, a, b, assigned, left, eta, active in db.execute(
        """SELECT vessel_name,collected_at,at_dock,departing_terminal_id,arriving_terminal_id,
                  scheduled_departure,left_dock,eta,in_service FROM vessel_snapshots"""
    ):
        if (clock := epoch(received)) is None:
            continue
        row = (
            (clock, docked, a, b, epoch(assigned), epoch(left), epoch(eta))
            if active and (a, b) in DIRECTIONS
            else None
        )
        poll = fleet[clock]
        if poll.setdefault(vessel, row) != row:
            poll[vessel] = None
        if row and docked and row[4] is not None:
            slots.add((a, b, row[4]))
    for a, b, scheduled, vessel, receipt in db.execute(
        """SELECT departing_terminal_id,arriving_terminal_id,departure_time,vessel_name,
                  collected_at FROM sailing_space_snapshots"""
    ):
        if (
            (a, b) in DIRECTIONS
            and (slot := epoch(scheduled)) is not None
            and (clock := epoch(receipt)) is not None
        ):
            spaces[clock][a, b, slot].add(vessel)
            slots.add((a, b, slot))
    actuals = defaultdict(set)
    movements = defaultdict(list)
    for a, b, scheduled, vessel, actual in db.execute(
        """SELECT departing_terminal_id,arriving_terminal_id,scheduled_departure,
                  vessel_name,actual_departure FROM sailing_events"""
    ):
        if not scheduled:
            continue
        clock = datetime.fromisoformat(scheduled)
        if clock.utcoffset() is None:
            for fold in (0, 1):
                slot = clock.replace(tzinfo=PT, fold=fold).timestamp()
                actuals[a, b, slot].add((vessel, None))
            continue
        slot = a, b, clock.timestamp()
        departure = epoch(actual)
        actuals[slot].add((vessel, departure))
        if departure is not None:
            movements[vessel].append((departure, slot))
    return slots, fleet, spaces, actuals, movements


def latest(clocks, cutoff):
    i = bisect_right(clocks, cutoff)
    return clocks[i - 1] if i else None


def compare(db, alerts):
    slots, fleet, spaces, actuals, movements = read_history(db)
    fleet_times = sorted(fleet)
    space_times = sorted(spaces)
    alert_clocks = {route: [row[0] for row in rows] for route, rows in alerts.items()}
    groups = {
        name: {model: Counter() for model in MODELS}
        for name in ("all", "named", "route")
    }
    eligibility = Counter()
    disagreement = defaultdict(Counter)
    service_days, bulletins = set(), set()
    for a, b, scheduled in sorted(slots):
        cutoff = scheduled - 15 * 60
        route = DIRECTIONS[a, b]
        index = bisect_right(alert_clocks.get(route, ()), cutoff * 1000)
        if not index:
            continue
        indexed, subject, bounds, bulletin = alerts[route][index - 1]
        if (
            bounds is None
            or cutoff * 1000 - indexed > 45 * 60 * 1000
            or (index > 1 and alerts[route][index - 2][0] == indexed)
        ):
            continue
        eligibility["slots_near_scoped_notice"] += 1
        slot = a, b, scheduled
        stamp = latest(fleet_times, cutoff)
        if stamp is None or cutoff - stamp > 360:
            continue
        fleet_poll = fleet[stamp]
        space_stamp = latest(space_times, cutoff)
        space_poll = (
            spaces[space_stamp]
            if space_stamp is not None and cutoff - space_stamp <= 600
            else {}
        )
        assignments = set(space_poll.get(slot, ()))
        assignments.update(
            name
            for name, poll in fleet_poll.items()
            if poll and poll[1] and poll[2:5] == slot
        )
        if len(assignments) != 1:
            continue
        vessel = next(iter(assignments))
        if not vessel or (subject != "route" and subject != vessel.casefold()):
            continue
        eligibility["known_matching_assignment"] += 1
        poll = fleet_poll.get(vessel)
        if not poll:
            continue
        predicted = horizon_forecast((a, b), scheduled, cutoff, poll)
        if predicted is None:
            continue
        inbound = poll[2:4] == (b, a)
        if inbound and any(
            poll[4] < other[2] < scheduled and names == {vessel}
            for other, names in space_poll.items()
        ):
            eligibility["intervening_assignment"] += 1
            continue
        eligibility["telemetry_estimate_issued"] += 1
        outcomes = actuals.get(slot, ())
        if len(outcomes) != 1:
            eligibility["unresolved_or_reassigned"] += 1
            continue
        operated, actual = next(iter(outcomes))
        if vessel != operated or actual is None or actual <= cutoff:
            eligibility["unresolved_or_reassigned"] += 1
            continue
        if inbound and any(
            (poll[5] or stamp) < when < actual
            and movement not in (slot, (b, a, poll[4]))
            for when, movement in movements[vessel]
        ):
            eligibility["intervening_departure"] += 1
            continue
        baseline, floor = predicted
        low, high = bounds
        midpoint = scheduled + 30 * (low + high)
        service_days.add(datetime.fromtimestamp(scheduled, PT).date())
        if bulletin is not None:
            bulletins.add(bulletin)
        gap = "over_10m" if abs(midpoint - baseline) > 600 else "within_10m"
        error = baseline - actual
        disagreement[gap].update(
            sailings=1,
            telemetry_miss_over_10=abs(error) > 600,
            telemetry_late_over_10=error > 600,
            actual_delay_within_notice=scheduled + 60 * low
            <= actual
            <= scheduled + 60 * high,
        )
        models = (
            baseline,
            midpoint,
            max(floor, baseline + 60 * round((midpoint - baseline) / 240)),
            max(floor, min(baseline, scheduled + 60 * high))
            if subject != "route"
            else baseline,
        )
        for name in ("all", "route" if subject == "route" else "named"):
            for model, prediction in zip(MODELS, models, strict=True):
                error = prediction - actual
                groups[name][model].update(
                    resolved=1,
                    changed=prediction != baseline,
                    early_over_10=error < -600,
                    late_over_10=error > 600,
                    absolute_error_seconds=abs(error),
                )
    return {
        "eligibility": eligibility,
        "scored_calendar_dates": len(service_days),
        "linked_bulletins": len(bulletins),
        "groups": groups,
        "disagreement": disagreement,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("posts", nargs="+", type=Path)
    args = parser.parse_args()
    with closing(
        sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("BEGIN")
        print(json.dumps(compare(db, notices(args.posts)), indent=2))


if __name__ == "__main__":
    main()
