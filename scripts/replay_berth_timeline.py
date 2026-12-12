"""Replay seeded berth disruptions through the normal live collector."""

import argparse
import json
from collections import Counter, defaultdict
from itertools import product
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from unittest.mock import patch

from backend import next_sailings, replay
from backend.collector import collect_once
from backend.config import CROSSING_TIME_MINUTES, ROUTES
from backend.database import init_db
from scripts.stress_route_forecasts import instant
from tests.scenarios import _BI, _ED, _KING, _SEA, _make_sailing, _ms_date, _vessel

DIRECTIONS = (
    (_SEA, _BI, "sea-bi"),
    (_BI, _SEA, "sea-bi"),
    (_ED, _KING, "ed-king"),
    (_KING, _ED, "ed-king"),
)
DELAYS = (0, 15, 45, 120, 240)


def timetable(route_id, origin, dest, return_slot):
    def direction(a, b, times):
        return {
            "DepartingTerminalID": a["id"],
            "DepartingTerminalName": a["name"],
            "ArrivingTerminalID": b["id"],
            "ArrivingTerminalName": b["name"],
            "SailingNotes": "",
            "Times": times,
        }

    return {
        "ScheduleName": "Synthetic berth timeline",
        "TerminalCombos": [
            direction(
                origin,
                dest,
                [
                    _make_sailing(instant(0), "A", 1, 1, [route_id]),
                    _make_sailing(instant(return_slot), "B", 2, 2, [route_id]),
                ],
            ),
            direction(dest, origin, [_make_sailing(instant(0), "B", 2, 2, [route_id])]),
        ],
    }


def timeline(origin, dest, route, delay, shared, seed):
    rng = Random(seed)
    nominal = CROSSING_TIME_MINUTES[route]
    travel = nominal + rng.randint(-2, 4)
    turn = rng.randint(10, 19) if route == "sea-bi" else rng.randint(15, 25)
    arrival = max(travel, delay + 2) if shared else travel
    return_slot = nominal + 15
    returning = max(return_slot, arrival + turn)
    route_id = next(
        config["route_id"] for config in ROUTES if config["route_name"] == route
    )
    schedules = {str(route_id): timetable(route_id, origin, dest, return_slot)}

    def observation(name, a, b, docked, slot, left=None, eta=None):
        number = 1 if name == "A" else 2
        return _vessel(
            number,
            name,
            number,
            a,
            b,
            None,
            None,
            None,
            None,
            docked,
            left,
            eta,
            slot,
            route,
        )

    def outbound(minute, name, slot, operation, dock_time=None):
        if minute >= operation + nominal:
            # The itinerary ends here. Report a boat at the opposite terminal
            # without inventing an assignment for its next voyage.
            return observation(name, dest, origin, True, None)
        at_origin = minute < operation
        return observation(
            name,
            origin,
            dest,
            at_origin,
            instant(slot),
            left=None if at_origin else instant(operation),
            eta=dock_time if at_origin else None,
        )

    transition = {
        1,
        nominal - 1,
        nominal + 1,
        max(1, delay - 1),
        delay + 1,
        arrival - 1,
        arrival + 1,
        returning - 1,
        returning + 1,
        max(delay, returning) + 1,
    }
    fixed_grid = set(range(15, 301, 15))
    for minute in sorted(transition | fixed_grid):
        a = outbound(minute, "A", 0, delay)
        if minute < arrival:
            b = observation(
                "B",
                dest,
                origin,
                False,
                instant(0),
                left=instant(0),
                eta=instant(nominal) if minute < nominal else None,
            )
            phase = "berth_wait" if minute >= travel else "crossing"
        else:
            b = outbound(minute, "B", return_slot, returning, instant(arrival))
            if minute < returning:
                phase = "turnaround"
            elif minute < returning + nominal:
                phase = "return_underway"
            else:
                phase = "return_arrived"
        now = instant(minute)
        for vessel in (a, b):
            vessel["TimeStamp"] = _ms_date(now)
        yield (
            minute,
            phase,
            {"A": delay, "B": returning},
            {"vessels": [a, b], "schedules": schedules, "sailing_space": []},
            tuple(
                name
                for name, grid in (
                    ("transition", transition),
                    ("fixed_grid", fixed_grid),
                )
                if minute in grid
            ),
        )


def run_case(origin, dest, route, delay, shared, seed, *, sample, include_board=False):
    # Share one state cache across frames. Reset it before the next world.
    with (
        patch.object(next_sailings, "CACHED_DELAYS", {}),
        patch.object(
            next_sailings,
            "_last_predictions",
            {},
        ),
    ):
        for minute, phase, operations, scenario, samples in timeline(
            origin, dest, route, delay, shared, seed
        ):
            if sample not in samples:
                continue
            now = instant(minute)
            with (
                patch.object(replay, "_replay_time", now),
                patch.object(replay, "_scenario_data", scenario),
            ):
                artifacts = collect_once(persist_history=False)
            outlook = artifacts["outlook.json"]
            expected = {boat: t for boat, t in operations.items() if t > minute}
            forecasts = {
                row["vessel"]: row["departure"]
                for row in outlook["sailings"]
                if row["origin"] == origin["id"] and row["destination"] == dest["id"]
            }
            # The collector builds alert metadata in the order rendered on the board.
            prefix = f"{origin['id']}-{dest['id']}-"
            board_rows = [
                (key, row)
                for key, row in artifacts["meta.json"]["alert_trips"].items()
                if key.startswith(prefix) and row["state"] != "ended"
            ]
            board = [row["vessel"] for _, row in board_rows]
            if (
                outlook["now"] != now.timestamp()
                or forecasts.keys() - expected.keys()
                or sorted(board) != sorted(forecasts)
            ):
                raise AssertionError(
                    f"Unexpected collector issue, assignment or board order: {scenario}"
                )
            first = board[0] if board else None
            actual = min(expected.values(), default=None)
            error = None
            if first is not None and actual is not None:
                error = (forecasts[first] - instant(actual).timestamp()) / 60
            decision = dict(
                minute=minute,
                phase=phase,
                expected=expected,
                estimates={
                    boat: (stamp - instant(0).timestamp()) / 60
                    for boat, stamp in forecasts.items()
                },
                first_on_board=first,
                wrong=first is not None and expected[first] != actual,
                absent=actual is not None and first is None,
                error_minutes=error,
            )
            if include_board:
                decision["board"] = [
                    dict(
                        vessel=row["vessel"],
                        state=row["state"],
                        scheduled=(int(key.rsplit("-", 1)[-1]) - instant(0).timestamp())
                        / 60,
                        estimate=decision["estimates"][row["vessel"]],
                    )
                    for key, row in board_rows
                ]
            yield decision


def suite(seeds):
    totals = {"transition": defaultdict(Counter), "fixed_grid": defaultdict(Counter)}
    worst = {"transition": {}, "fixed_grid": {}}
    with (
        TemporaryDirectory() as directory,
        patch(
            "backend.database.get_db_path", return_value=Path(directory) / "replay.db"
        ),
    ):
        init_db()
        for (origin, dest, route), delay, shared, seed in product(
            DIRECTIONS, DELAYS, (False, True), range(seeds)
        ):
            for sample in totals:
                for decision in run_case(
                    origin, dest, route, delay, shared, seed, sample=sample
                ):
                    key = (
                        ("shared_berth" if shared else "independent_berths")
                        + "/"
                        + decision["phase"]
                    )
                    stats = totals[sample][key]
                    stats["decisions"] += 1
                    stats["next_available"] += bool(decision["expected"])
                    stats["no_forecast"] += decision["absent"]
                    stats["wrong_next"] += decision["wrong"]
                    error = decision["error_minutes"]
                    if error is None:
                        continue
                    stats["over_ten_early"] += error < -10
                    stats["over_ten_late"] += error > 10
                    previous = worst[sample].get(key)
                    if previous is None or abs(error) > abs(previous["error_minutes"]):
                        worst[sample][key] = dict(
                            origin=origin["id"], delay=delay, seed=seed, **decision
                        )
    return dict(
        synthetic=True,
        worlds=len(DIRECTIONS) * len(DELAYS) * 2 * seeds,
        slices=totals,
        largest_errors=worst,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=20)
    args = parser.parse_args()
    if args.seeds < 1:
        parser.error("--seeds must be positive")
    print(json.dumps(suite(args.seeds), indent=2))


if __name__ == "__main__":
    main()
