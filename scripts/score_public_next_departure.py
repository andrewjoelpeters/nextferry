"""Compare the next ferry implied by a public outlook with observed departures."""

import argparse
import json
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from math import ceil
from pathlib import Path

from backend.config import TRACKED_DIRECTIONS
from backend.replay import PT
from backend.timetable_coverage import MAX_FORECAST_AGE
from scripts.check_publication_timing import epoch
from scripts.score_public_predictions import (
    MAX_POSITION_AGE,
    departure_clocks,
    fleet_epoch,
    public_boards,
)

STEP = 5 * 60
OUTCOME_HORIZON = 4 * 3600


def active_rows(board, direction):
    _, _, issue, _, rows = board
    return [
        row
        for slot, candidates in rows.items()
        if slot[:2] == direction
        for row in candidates
        if row.get("state") != "cancelled" and row.get("observed") == issue
    ]


def first_forecast(rows, clock):
    if not rows:
        return {"status": "no_rankable_forecast"}
    if any(type(row.get(clock)) is not int for row in rows):
        return {"status": "ambiguous_order"}
    first = min(rows, key=lambda row: row[clock])
    if (
        not first.get("vessel")
        or first.get("availability") in ("ambiguous", "reassigned")
        or sum(row[clock] == first[clock] for row in rows) != 1
        or sum(row["scheduled"] == first["scheduled"] for row in rows) != 1
    ):
        return {"status": "ambiguous_order"}
    return {
        "status": "issued",
        "estimate": first[clock],
        "scheduled": first["scheduled"],
        "vessel": first["vessel"],
    }


def competing_slots(direction, minute, rows, schedule, positions, *, waiting=False):
    rivals = {
        slot: slot[2]
        for slot in schedule
        if slot[:2] == direction and slot[2] >= minute
    }
    for row in rows:
        slot = *direction, row["scheduled"]
        estimate = row.get("departure")
        rankable = min(row["scheduled"], estimate) if type(estimate) is int else minute
        rivals[slot] = min(rivals.get(slot, rankable), rankable)
    for slot, vessels in positions.items():
        if slot[:2] != direction:
            continue
        for samples in vessels.values():
            first_underway = min(
                (stamp for stamp, docked in samples if not docked and stamp >= minute),
                default=None,
            )
            if first_underway is None:
                if waiting:
                    last_docked = max(
                        (
                            stamp
                            for stamp, docked in samples
                            if docked
                            and minute - MAX_POSITION_AGE
                            <= stamp
                            <= minute + OUTCOME_HORIZON
                        ),
                        default=None,
                    )
                    if last_docked is not None:
                        earliest = max(minute, last_docked)
                        rivals[slot] = min(rivals.get(slot, earliest), earliest)
                continue
            # An underway observation gives an upper bound on when it left.
            last_docked = max(
                (
                    stamp
                    for stamp, docked in samples
                    if docked and stamp < first_underway
                ),
                default=minute,
            )
            rivals[slot] = min(rivals.get(slot, last_docked), last_docked)
    return rivals


def observed_next(direction, minute, rivals, departures, operations, conflicts, fleet):
    candidates, clocks = departures.get(direction, ([], []))
    index = bisect_right(clocks, minute)
    if index == len(clocks) or clocks[index] - minute > OUTCOME_HORIZON:
        return {"status": "no_observed_next"}
    actual, slot, vessel = candidates[index]
    if (
        clocks[index : index + 2] == [actual, actual]
        or slot in conflicts
        or len(operations[slot]) != 1
    ):
        return {"status": "ambiguous_next"}
    begin = bisect_right(fleet, minute) - 1
    end = bisect_left(fleet, actual)
    if (
        begin < 0
        or end >= len(fleet)
        or any(
            stop - start > MAX_POSITION_AGE
            for start, stop in zip(
                fleet[begin:end], fleet[begin + 1 : end + 1], strict=True
            )
        )
    ):
        return {"status": "fleet_coverage_gap"}
    if any(
        earliest <= actual
        and (rival in conflicts or len(operations.get(rival, ())) != 1)
        for rival, earliest in rivals.items()
    ):
        return {"status": "possible_unobserved_competitor"}
    return {
        "status": "observed_next",
        "actual": actual,
        "scheduled": slot[2],
        "vessel": vessel,
    }


def fleet_receipts(polls):
    routes = defaultdict(set)
    for poll in polls:
        fleet = poll["fleet"]
        for vessel in fleet.get("data") or ():
            if not isinstance(vessel, dict):
                continue
            direction = (
                vessel.get("DepartingTerminalID"),
                vessel.get("ArrivingTerminalID"),
            )
            if (
                any(type(terminal) is not int for terminal in direction)
                or direction not in TRACKED_DIRECTIONS
                or vessel.get("InService") is not True
            ):
                continue
            timestamp = fleet_epoch(vessel.get("TimeStamp"))
            if (
                timestamp is not None
                and 0 <= fleet["received"] - timestamp <= MAX_POSITION_AGE
            ):
                routes[tuple(sorted(direction))].add(fleet["received"])
    return {route: sorted(receipts) for route, receipts in routes.items()}


def summarize(rows, models):
    paired = [
        row
        for row in rows
        if row["truth"]["status"] == "observed_next"
        and all(model["status"] == "issued" for model in row["forecasts"].values())
    ]
    counts = {
        "decisions": len(rows),
        "truth_coverage": Counter(row["truth"]["status"] for row in rows),
        "paired_decisions": len(paired),
        "distinct_paired_sailings": len(
            {(row["direction"], row["truth"]["scheduled"]) for row in paired}
        ),
    }
    for name in models:
        selected = Counter(row["forecasts"][name]["status"] for row in rows)
        selected["issued_with_observed_next"] = sum(
            row["truth"]["status"] == "observed_next"
            and row["forecasts"][name]["status"] == "issued"
            for row in rows
        )
        for row in paired:
            truth, model = row["truth"], row["forecasts"][name]
            error = model["estimate"] - truth["actual"]
            selected.update(
                wrong_sailing=(model["scheduled"], model["vessel"])
                != (truth["scheduled"], truth["vessel"]),
                wrong_vessel=model["vessel"] != truth["vessel"],
                estimate_over_10_minutes_after_actual=error > 600,
                estimate_over_10_minutes_before_actual=error < -600,
                sum_absolute_error_seconds=abs(error),
            )
        counts[name] = selected
    return counts


def fresh_board(boards, times, minute):
    index = bisect_right(times, minute) - 1
    if index >= 0 and minute - boards[index][1] <= MAX_FORECAST_AGE:
        return boards[index]
    return None


def score(polls, history=(), *, candidate=None, timetable=None):
    boards = list(public_boards(polls))
    times = [board[0] for board in boards]
    comparison = candidate is not None
    if comparison and timetable is None:
        raise ValueError("Paired scoring requires the independent WSF timetable")
    models = ("reference", "candidate") if comparison else ("outlook", "schedule_order")
    alternate = list(public_boards(candidate)) if comparison else []
    alternate_times = [board[0] for board in alternate]
    operations, conflicts, positions, _ = departure_clocks(polls, history)
    by_direction = defaultdict(list)
    for slot, events in operations.items():
        by_direction[slot[:2]].extend(
            (actual, slot, vessel) for vessel, actual in events
        )
    departures = {}
    for direction, candidates in by_direction.items():
        candidates.sort()
        departures[direction] = candidates, [item[0] for item in candidates]
    fleet = fleet_receipts(polls)
    start = min((poll["outlook"]["started"] for poll in polls), default=0)
    end = max((poll["outlook"]["received"] for poll in polls), default=-1)
    decisions = []
    for minute in range(ceil(start / STEP) * STEP, int(end) + 1, STEP):
        board = fresh_board(boards, times, minute)
        other = fresh_board(alternate, alternate_times, minute)
        for direction in sorted(TRACKED_DIRECTIONS):
            rows = active_rows(board, direction) if board else []
            board_received = board[0] if board else None
            if comparison:
                other_rows = active_rows(other, direction) if other else []
                forecasts = {
                    name: (
                        first_forecast(selected, "departure")
                        if frame
                        else {"status": "no_recent_outlook"}
                    )
                    for name, frame, selected in zip(
                        models, (board, other), (rows, other_rows), strict=True
                    )
                }
                board_received = {
                    name: frame[0] if frame else None
                    for name, frame in zip(models, (board, other), strict=True)
                }
                schedule = timetable
                rows = []
            elif board:
                _, _, issue, timetable, forecast_rows = board
                cancelled = {
                    slot
                    for slot, candidates in forecast_rows.items()
                    if all(
                        row.get("state") == "cancelled" and row.get("observed") == issue
                        for row in candidates
                    )
                }
                schedule = timetable - cancelled
                forecasts = {
                    "outlook": first_forecast(rows, "departure"),
                    "schedule_order": first_forecast(rows, "scheduled"),
                }
            else:
                schedule = ()
                forecasts = dict.fromkeys(models, {"status": "no_recent_outlook"})
            decisions.append(
                {
                    "decision": minute,
                    "direction": f"{direction[0]}-{direction[1]}",
                    "board_received": board_received,
                    "forecasts": forecasts,
                    "truth": observed_next(
                        direction,
                        minute,
                        competing_slots(
                            direction,
                            minute,
                            rows,
                            schedule,
                            positions,
                            waiting=comparison,
                        ),
                        departures,
                        operations,
                        conflicts,
                        fleet.get(tuple(sorted(direction)), []),
                    ),
                }
            )
    return {
        "decision_interval_seconds": STEP,
        **(
            {
                "usable_outlook_reads": dict(
                    zip(models, (len(boards), len(alternate)), strict=True)
                )
            }
            if comparison
            else {}
        ),
        "summary": summarize(decisions, models),
        "directions": {
            f"{a}-{b}": summarize(
                [row for row in decisions if row["direction"] == f"{a}-{b}"], models
            )
            for a, b in sorted(TRACKED_DIRECTIONS)
        },
        "decisions": decisions,
    }


def service_day(stamp):
    return (datetime.fromtimestamp(stamp, PT) - timedelta(hours=3)).date()


def wsf_timetable(receipts, first_poll, last_poll):
    if set(receipts) != {"5", "6"}:
        raise ValueError("Expected WSF schedule receipts for routes 5 and 6")
    day = service_day(first_poll)
    if service_day(last_poll) != day:
        raise ValueError("Paired replay must stay within one Pacific service day")
    slots = set()
    for response in receipts.values():
        started, received = response["started"], response["received"]
        if not 0 < started <= received <= first_poll or service_day(started) != day:
            raise ValueError(
                "WSF timetable must be received before replay on its service day"
            )
        for combo in response["data"]["TerminalCombos"]:
            direction = combo["DepartingTerminalID"], combo["ArrivingTerminalID"]
            if any(type(terminal) is not int for terminal in direction):
                raise ValueError("Invalid WSF timetable direction")
            if direction not in TRACKED_DIRECTIONS:
                continue
            for row in combo["Times"]:
                clock = fleet_epoch(row["DepartingTime"])
                if clock is None or not clock.is_integer():
                    raise ValueError("Invalid WSF scheduled departure clock")
                if service_day(clock) == day:
                    slots.add((*direction, int(clock)))
    if {slot[:2] for slot in slots} != set(TRACKED_DIRECTIONS):
        raise ValueError(
            "WSF timetable does not cover all tracked directions on the replay day"
        )
    return slots


def paired_replays(reference, candidate, raw_polls):
    """Verify both forecast streams align to the same input receipts."""
    streams = ([], [])
    last = 0
    for first, second, raw in zip(reference, candidate, raw_polls, strict=True):
        fleet, space = raw["vessels_wsf"], raw["terminal_space"]
        if (
            not last
            < fleet["started"]
            <= fleet["received"]
            <= space["started"]
            <= space["received"]
        ):
            raise ValueError("WSF capture receipts must advance")
        last = space["received"]
        for stream, poll in zip(streams, (first, second), strict=True):
            outlook = poll["outlook"]
            if (
                poll["source"] != "local-wsf-replay"
                or outlook["started"] != fleet["started"]
                or outlook["received"] != space["received"]
                or poll["fleet"]["started"] != fleet["started"]
                or poll["fleet"]["received"] != fleet["received"]
                or poll["terminal_space"] != space
            ):
                raise ValueError("Replay receipts do not match the shared WSF capture")
            payload = outlook["data"]
            if payload is not None and (
                not isinstance(payload, dict)
                or type(payload.get("now")) is not int
                or payload["now"] != int(last)
                or (
                    "generated_at" in payload
                    and epoch(payload["generated_at"]) != round(last, 6)
                )
            ):
                raise ValueError("Outlook generation does not match the replay receipt")
            stream.append(dict(outlook=outlook, fleet=fleet))
    return streams


def pair_capture(reference, candidate, inputs):
    if len(inputs) < 2 or "schedule_receipts" not in inputs[0]:
        raise ValueError("Expected a clocked WSF capture with schedule receipts")
    raw = inputs[1:]
    reference, candidate = paired_replays(reference, candidate, raw)
    timetable = wsf_timetable(
        inputs[0]["schedule_receipts"],
        reference[0]["fleet"]["started"],
        reference[-1]["outlook"]["received"],
    )
    return reference, candidate, timetable, raw


def read_ndjson(path):
    with path.open() as source:
        return [json.loads(line) for line in source if line.strip()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument(
        "--wsf-history", type=Path, help="Optional Vessel History receipts"
    )
    parser.add_argument("--candidate", type=Path, help="Candidate replay NDJSON")
    parser.add_argument("--wsf-inputs", type=Path, help="Shared original WSF capture")
    args = parser.parse_args()
    if bool(args.candidate) != bool(args.wsf_inputs):
        parser.error("--candidate and --wsf-inputs must be supplied together")
    polls = read_ndjson(args.capture)
    if len({poll["source"] for poll in polls}) > 1:
        parser.error("Use a capture from one public endpoint")
    history = read_ndjson(args.wsf_history) if args.wsf_history else []
    candidate = timetable = None
    if args.candidate:
        try:
            polls, candidate, timetable, _ = pair_capture(
                polls, read_ndjson(args.candidate), read_ndjson(args.wsf_inputs)
            )
        except (KeyError, TypeError, ValueError) as error:
            parser.error(str(error))
    print(
        json.dumps(
            score(polls, history, candidate=candidate, timetable=timetable), indent=2
        )
    )


if __name__ == "__main__":
    main()
