"""Score observed WSF terminal space against the exact public NextFerry board."""

import argparse
import json
from collections import Counter
from math import isfinite
from pathlib import Path

from pydantic import ValidationError

from backend.config import TRACKED_DIRECTIONS
from backend.sailing_space import reported_count as terminal_count
from backend.sailing_space import space_reports
from backend.serializers import TerminalSpace
from scripts.score_public_predictions import fleet_epoch, reported_count, score

MAX_GAP_SECONDS = 120
TRACKED_ORIGINS = {origin for origin, _ in TRACKED_DIRECTIONS}


def terminal_reports(response):
    data = response.get("data")
    if (
        not isinstance(data, list)
        or response.get("cache_age") not in (None, "0")
        or response.get("http_status") not in (None, 200)
    ):
        return None
    terminals = []
    for raw in data:
        if not isinstance(raw, dict) or type(raw.get("TerminalID")) is not int:
            return None
        if raw["TerminalID"] not in TRACKED_ORIGINS:
            continue
        boats = raw.get("DepartingSpaces")
        if not isinstance(boats, list) or any(
            not isinstance(boat, dict)
            or (
                boat.get("Departure") is not None
                and fleet_epoch(boat["Departure"]) is None
            )
            for boat in boats
        ):
            return None
        try:
            terminal = TerminalSpace.model_validate(raw, strict=True)
        except (ValidationError, TypeError, OverflowError, OSError):
            return None
        if any(
            boat.departure is not None
            and (boat.departure.utcoffset() is None or boat.departure.microsecond)
            for boat in terminal.departing_spaces
        ):
            return None
        for boat in terminal.departing_spaces:
            for arrival in boat.space_for_arrival_terminals:
                # A default in the rider app is not affirmative evidence of display.
                if "display_drive_up_space" not in arrival.model_fields_set:
                    arrival.display_drive_up_space = False
        terminals.append(terminal)
    return space_reports(terminals)


def clock(value):
    return type(value) in (int, float) and isfinite(value)


def terminal_frames(polls):
    frames = []
    for poll in polls:
        response = poll.get("terminal_space")
        if response is None:
            continue
        started, received = response.get("started"), response.get("received")
        if clock(started) and clock(received) and 0 < started <= received:
            frames.append((received, started, terminal_reports(response)))
    frames.sort(key=lambda frame: frame[1])
    marked = []
    latest_receipt = float("-inf")
    for index, (received, started, reports) in enumerate(frames):
        overlaps = started <= latest_receipt or (
            index + 1 < len(frames) and frames[index + 1][1] <= received
        )
        marked.append((received, started, reports, overlaps))
        latest_receipt = max(latest_receipt, received)
    return sorted(marked, key=lambda frame: frame[:2])


def observed_space(sailing, frames):
    if sailing["status"] != "scored" or not reported_count(sailing):
        return dict(status="no_scored_departure_with_reported_deck")
    if sailing["fill_observation"] == "assignment_conflict":
        return dict(status="assignment_conflict")
    if sailing["remaining"] == 0:
        return dict(status="board_already_zero_at_cutoff")

    slot = sailing["origin"], sailing["destination"], sailing["scheduled"]
    evidence, _ = raw_space_evidence(
        slot,
        sailing["cutoff"],
        sailing["actual_departure"],
        (sailing["vessel_id"], sailing["vessel"]),
        frames,
        capacity=sailing["capacity"],
    )
    comparison = point_vs_transition(
        sailing["state"], sailing["predicted_fill"], evidence
    )
    if comparison:
        evidence["point_vs_observed_transition"] = comparison
    return evidence


def point_vs_transition(state, predicted, evidence):
    interval = evidence.get("observed_transition")
    if interval is None or state != "filling" or type(predicted) is not int:
        return None
    before, after = interval
    return "early" if predicted <= before else "late" if predicted > after else "inside"


def raw_space_evidence(
    slot, cutoff, actual, identity, frames, *, capacity=None, opening=False
):
    """Use observed deck identity and counts to establish the terminal-space outcome."""
    previous_started = cutoff
    continuous = not opening
    last_positive = first_zero = later_zero = interval = None
    zero_at_cutoff = reopened = False
    prior = (
        next((frame for frame in reversed(frames) if frame[0] <= cutoff), None)
        if opening
        else None
    )
    if prior is not None and (cutoff - prior[1] > MAX_GAP_SECONDS or prior[3]):
        prior = None
    for frame in frames:
        received, started, reports, overlaps = frame
        at_cutoff = frame is prior
        if opening and started < cutoff < received < actual:
            continuous, last_positive = False, None
        if not at_cutoff and (started < cutoff or not cutoff < received < actual):
            continue
        if overlaps or received - previous_started > MAX_GAP_SECONDS:
            continuous, last_positive = False, None
        previous_started = started
        if reports is None or slot not in reports:
            continuous, last_positive = False, None
            continue
        report = reports[slot]
        if report is None:
            return dict(status="assignment_conflict"), None
        _, boat, arrival = report
        if (
            (boat.vessel_id, boat.vessel_name) != identity
            or (
                capacity is not None
                and arrival.max_space_count > 0
                and arrival.max_space_count != capacity
            )
            or boat.is_cancelled
        ):
            return dict(status="assignment_conflict"), None
        if capacity is None and arrival.max_space_count > 0:
            capacity = arrival.max_space_count
        count = terminal_count(boat, arrival)
        if count is None:
            continuous, last_positive = False, None
            continue
        if at_cutoff:
            continuous = True
            zero_at_cutoff = count == 0
        if count and not overlaps:
            last_positive = received, count
            reopened |= first_zero is not None and started > first_zero
        elif count == 0:
            if received > cutoff and later_zero is None:
                later_zero = received
            if first_zero is None:
                first_zero = received
                if last_positive is not None:
                    interval = [last_positive[0], received]

    if first_zero is not None:
        evidence = dict(
            status="zero_at_cutoff" if zero_at_cutoff else "zero_seen_before_departure",
            first_zero_received=first_zero,
            positive_seen_after_zero=reopened,
        )
        if opening and later_zero is not None:
            evidence["zero_after_cutoff_received"] = later_zero
        if interval is not None:
            evidence["observed_transition"] = interval
        return evidence, capacity
    if (
        continuous
        and last_positive is not None
        and (not opening or last_positive[0] > cutoff)
        and actual - previous_started <= MAX_GAP_SECONDS
    ):
        return dict(
            status="positive_through_near_departure_read",
            last_positive_received=last_positive[0],
            last_positive_count=last_positive[1],
        ), capacity
    return dict(status="insufficient_terminal_space_coverage"), capacity


def score_terminal_space(polls, lead):
    result = score(polls, lead)
    frames = terminal_frames(polls)
    last_fleet_receipt = max(
        (
            fleet["received"]
            for poll in polls
            if isinstance((fleet := poll["fleet"]).get("data"), list)
            and clock(fleet.get("received"))
        ),
        default=None,
    )
    coverage, timing = Counter(), Counter()
    room_calls_with_zero = board_zero_terminal_positive = 0
    for sailing in result["sailings"]:
        if not frames:
            evidence = dict(status="no_terminal_space_capture")
        elif (
            sailing["status"] == "no_departure_evidence"
            and last_fleet_receipt is not None
            and last_fleet_receipt < sailing["scheduled"]
        ):
            evidence = dict(status="fleet_capture_ends_before_schedule")
        else:
            evidence = observed_space(sailing, frames)
        sailing["terminal_space_evidence"] = evidence
        coverage[evidence["status"]] += 1
        if value := evidence.get("point_vs_observed_transition"):
            timing[value] += 1
        room_calls_with_zero += int(
            sailing.get("state") == "space"
            and evidence["status"] == "zero_seen_before_departure"
        )
        board_zero_terminal_positive += int(
            sailing.get("fill_observation") == "zero_seen_before_departure"
            and evidence["status"] == "positive_through_near_departure_read"
        )
    return dict(
        result,
        terminal_space_polls=len(frames),
        usable_terminal_space_polls=sum(frame[2] is not None for frame in frames),
        terminal_space_coverage=coverage,
        fill_points_vs_observed_transitions=timing,
        room_calls_with_terminal_zero=room_calls_with_zero,
        board_zero_with_terminal_positive=board_zero_terminal_positive,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--lead", type=int, choices=(5, 15, 30), default=15)
    args = parser.parse_args()
    with args.capture.open() as source:
        polls = [json.loads(line) for line in source if line.strip()]
    if len({poll["source"] for poll in polls}) > 1:
        parser.error("Use a capture from one public endpoint")
    print(json.dumps(score_terminal_space(polls, args.lead), indent=2))


if __name__ == "__main__":
    main()
