"""Score a public observer capture at a fixed scheduled decision cutoff."""

import argparse
import json
import re
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from backend.config import TRACKED_DIRECTIONS
from backend.timetable_coverage import MAX_FORECAST_AGE
from backend.utils import parse_ms_date
from scripts.capture_wsf_departure_history import history_departures
from scripts.check_publication_timing import epoch
from scripts.score_vessel_fill_shadow import exact_count

MAX_POSITION_AGE = 180


def slot_key(row):
    if not isinstance(row, dict):
        return None
    direction = row.get("origin"), row.get("destination")
    scheduled = row.get("scheduled")
    if all(type(terminal) is int for terminal in direction) and (
        direction in TRACKED_DIRECTIONS and type(scheduled) is int
    ):
        return *direction, scheduled
    return None


def public_boards(polls):
    for poll in sorted(polls, key=lambda poll: poll["outlook"]["received"]):
        response = poll["outlook"]
        payload = response.get("data")
        if not isinstance(payload, dict) or not isinstance(
            payload.get("sailings"), list
        ):
            continue
        issue = payload.get("now")
        received = response["received"]
        if type(issue) is not int or issue > received:
            continue
        generated = issue
        if "generated_at" in payload:
            generated = epoch(payload["generated_at"])
            # ISO generation clocks have microsecond precision. A replay
            # generation at the raw receipt may round up on serialization.
            if (
                generated is None
                or int(generated) != issue
                or generated > round(received, 6)
            ):
                continue
        schedule = payload.get("today")
        slots = (
            {slot for row in schedule if (slot := slot_key(row))}
            if isinstance(schedule, list)
            else set()
        )
        rows = defaultdict(list)
        for row in payload["sailings"]:
            slot = slot_key(row)
            if slot:
                rows[slot].append(row)
        yield received, generated, issue, slots, rows


def fleet_epoch(value):
    """Read clocks from both raw WSF and the public NextFerry fleet JSON."""
    if not isinstance(value, str):
        return None
    if not value.startswith("/Date("):
        return epoch(value)
    if not re.fullmatch(
        r"/Date\([0-9]+(?:[+-](?:[01][0-9]|2[0-3])[0-5][0-9])?\)/", value
    ):
        return None
    try:
        parsed = parse_ms_date(value)
    except (ValueError, OverflowError, OSError):
        return None
    return parsed.timestamp() if isinstance(parsed, datetime) else None


def departure_clocks(polls, history=()):
    events = defaultdict(set)
    live_ids = {}
    owners = defaultdict(set)
    positions = defaultdict(lambda: defaultdict(set))
    slots_by_departure = defaultdict(set)
    slots_by_named_departure = defaultdict(set)
    history_departure_keys = set()
    conflicts = set()
    for poll in polls:
        fleet = poll["fleet"]
        for row in fleet.get("data") or ():
            if not isinstance(row, dict):
                continue
            direction = row.get("DepartingTerminalID"), row.get("ArrivingTerminalID")
            if (
                any(type(terminal) is not int for terminal in direction)
                or direction not in TRACKED_DIRECTIONS
                or row.get("InService") is not True
                or type(row.get("AtDock")) is not bool
                or type(row.get("VesselID")) is not int
                or not isinstance(row.get("VesselName"), str)
                or not row.get("VesselName")
            ):
                continue
            scheduled = fleet_epoch(row.get("ScheduledDeparture"))
            # The published timetable keys name whole seconds.
            if scheduled is None or not scheduled.is_integer():
                continue
            slot = *direction, int(scheduled)
            identity = row["VesselID"], row["VesselName"]
            docked = row["AtDock"]
            if not docked:
                owners[slot].add(identity)
            actual = fleet_epoch(row.get("LeftDock"))
            observed = fleet_epoch(row.get("TimeStamp"))
            if (
                observed is None
                or not 0 <= fleet["received"] - observed <= MAX_POSITION_AGE
            ):
                continue
            positions[slot][identity].add((observed, docked))
            if not docked and actual is not None and actual <= observed:
                events[slot].add((row["VesselName"], actual))
                live_ids[slot, row["VesselName"], actual] = row["VesselID"]
                slots_by_departure[row["VesselID"], actual].add(slot)
                slots_by_named_departure[row["VesselName"], actual].add(slot)
    # WSF's Vessel History IDs differ from its live fleet IDs, and sometimes
    # change between sailings for the same named vessel.
    for slot, name, actual in history_departures(history):
        names = {owner for _, owner in owners[slot]}
        contradicted = any(
            (docked and observed >= actual) or (not docked and observed < actual)
            for (_, observed_name), samples in positions[slot].items()
            if observed_name == name
            for observed, docked in samples
        )
        if (names and name not in names) or contradicted:
            conflicts.add(slot)
        events[slot].add((name, actual))
        key = name, actual
        history_departure_keys.add(key)
        slots_by_named_departure[key].add(slot)
    for key in history_departure_keys:
        slots = slots_by_named_departure[key]
        if len(slots) > 1:
            conflicts.update(slots)
    conflicts.update(slot for slot, identities in owners.items() if len(identities) > 1)
    for slots in slots_by_departure.values():
        if len(slots) > 1:
            conflicts.update(slots)
    return events, conflicts, positions, live_ids


def reported_count(row):
    return (
        type(row.get("remaining")) is int
        and type(row.get("capacity")) is int
        and "availability" in row
        and exact_count(row)
    )


def fill_observation(boards, times, slot, forecast, cutoff, actual):
    if not reported_count(forecast):
        return "no_reported_count_at_cutoff"
    if forecast["remaining"] == 0:
        return "already_zero"
    zero = False
    for received, generated, issue, _, rows in boards[
        bisect_right(times, cutoff) : bisect_right(times, actual)
    ]:
        if received >= actual:
            break
        matches = rows.get(slot, ())
        if len(matches) > 1:
            return "assignment_conflict"
        if not matches:
            continue
        row = matches[0]
        capacity = row.get("capacity")
        if (
            row.get("vessel") != forecast["vessel"]
            or row.get("state") == "cancelled"
            or row.get("availability") in ("ambiguous", "reassigned")
            or (
                type(capacity) is int
                and capacity > 0
                and capacity != forecast["capacity"]
            )
        ):
            return "assignment_conflict"
        # A late public read of a pre-cutoff issue cannot prove a new zero.
        if generated > cutoff and row.get("observed") == issue and reported_count(row):
            zero |= row["remaining"] == 0
    return "zero_seen_before_departure" if zero else "unknown"


def score(polls, lead, history=()):
    boards = list(public_boards(polls))
    times = [board[0] for board in boards]
    events, conflicting_slots, _, live_ids = departure_clocks(polls, history)
    results = []
    counts = Counter()
    start = min((poll["outlook"]["started"] for poll in polls), default=0)
    end = max((poll["outlook"]["received"] for poll in polls), default=0)
    for slot in sorted({slot for board in boards for slot in board[3]}):
        cutoff = slot[2] - lead * 60
        if not start <= cutoff <= end:
            continue
        row = dict(
            origin=slot[0], destination=slot[1], scheduled=slot[2], cutoff=cutoff
        )
        index = bisect_right(times, cutoff) - 1
        if index < 0 or cutoff - boards[index][1] > MAX_FORECAST_AGE:
            counts["no_recent_outlook"] += 1
            results.append(dict(row, status="no_recent_outlook"))
            continue
        received, generated, issue, schedule, rows = boards[index]
        forecasts = rows.get(slot, ())
        if slot not in schedule:
            status = "slot_absent_at_cutoff"
        elif len(forecasts) != 1 or forecasts[0].get("observed") != issue:
            status = "no_unique_forecast"
        else:
            forecast = forecasts[0]
            vessel, predicted = forecast.get("vessel"), forecast.get("departure")
            row.update(
                received=received,
                generated=generated,
                vessel=vessel,
                predicted_departure=predicted,
                state=forecast.get("state"),
                remaining=forecast.get("remaining"),
                capacity=forecast.get("capacity"),
                availability=forecast.get("availability"),
                predicted_fill=forecast.get("fill"),
            )
            matching_events = events[slot]
            if not vessel or type(predicted) is not int or row["state"] == "cancelled":
                status = "no_departure_estimate"
            elif slot in conflicting_slots or len(matching_events) > 1:
                status = "ambiguous_departure"
            elif not matching_events:
                status = "no_departure_evidence"
            else:
                actual_vessel, actual = next(iter(matching_events))
                if actual_vessel != vessel:
                    status = "assignment_conflict"
                elif actual <= cutoff:
                    status = "departed_by_cutoff"
                else:
                    status = "scored"
                    row.update(
                        actual_departure=actual,
                        vessel_id=live_ids.get((slot, actual_vessel, actual)),
                        forecast_error_seconds=predicted - actual,
                        schedule_error_seconds=slot[2] - actual,
                        fill_observation=fill_observation(
                            boards, times, slot, forecast, cutoff, actual
                        ),
                    )
        counts[status] += 1
        results.append(dict(row, status=status))
    scored = [row for row in results if row["status"] == "scored"]
    return {
        "lead_minutes": lead,
        "polls": len(polls),
        "usable_outlook_reads": len(boards),
        "departure_coverage": counts,
        "estimate_over_10_minutes_after_actual": {
            "outlook": sum(row["forecast_error_seconds"] > 600 for row in scored),
            "schedule": sum(row["schedule_error_seconds"] > 600 for row in scored),
        },
        "fill_observations": Counter(row["fill_observation"] for row in scored),
        "scored_departures_with_room_calls": sum(
            row["state"] == "space" for row in scored
        ),
        "room_calls_with_observed_zero": sum(
            row["state"] == "space"
            and row["fill_observation"] == "zero_seen_before_departure"
            for row in scored
        ),
        "sailings": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--lead", type=int, choices=(5, 15, 30), default=15)
    parser.add_argument(
        "--wsf-history", type=Path, help="Optional Vessel History receipts"
    )
    args = parser.parse_args()
    with args.capture.open() as source:
        polls = [json.loads(line) for line in source if line.strip()]
    if len({poll["source"] for poll in polls}) > 1:
        parser.error("Use a capture from one public endpoint")
    history = []
    if args.wsf_history:
        with args.wsf_history.open() as source:
            history = [json.loads(line) for line in source if line.strip()]
    print(json.dumps(score(polls, args.lead, history), indent=2))


if __name__ == "__main__":
    main()
