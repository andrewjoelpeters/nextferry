from collections import defaultdict
from datetime import datetime
from itertools import pairwise

import pytest

from backend.utils import parse_ms_date
from tests.scenarios import (
    scenario_at_dock_overdue,
    scenario_en_route_delayed,
    scenario_just_departed,
    scenario_multi_route,
    scenario_normal_ops,
    scenario_null_fields,
)

TERMINALS = {"Bainbridge Island": 3, "Seattle": 7, "Edmonds": 8, "Kingston": 12}


@pytest.mark.parametrize(
    "scenario",
    [
        scenario_at_dock_overdue,
        scenario_en_route_delayed,
        scenario_just_departed,
        scenario_multi_route,
        scenario_normal_ops,
        scenario_null_fields,
    ],
)
def test_replay_assignments_and_vessel_chronology(scenario):
    raw = scenario()
    captured = datetime.fromisoformat(raw["captured_at"])
    boats = {boat["VesselID"]: boat for boat in raw["vessels"]}
    trips = defaultdict(list)
    for route, schedule in raw["schedules"].items():
        for direction in schedule["TerminalCombos"]:
            origin = direction["DepartingTerminalID"]
            destination = direction["ArrivingTerminalID"]
            assert {origin, destination} == {5: {3, 7}, 6: {8, 12}}[route]
            assert origin == TERMINALS[direction["DepartingTerminalName"]]
            assert destination == TERMINALS[direction["ArrivingTerminalName"]]
            times = direction["Times"]
            departures = [parse_ms_date(trip["DepartingTime"]) for trip in times]
            assert departures == sorted(set(departures))
            for dep, trip in zip(departures, times, strict=True):
                boat = boats[trip["VesselID"]]
                assert (trip["VesselName"], trip["VesselPositionNum"]) == (
                    boat["VesselName"],
                    boat["VesselPositionNum"],
                )
                arr = parse_ms_date(trip["ArrivingTime"])
                assert dep < arr
                trips[trip["VesselID"]].append((dep, arr, origin, destination))
    for vid, boat in boats.items():
        assert parse_ms_date(boat["TimeStamp"]) == captured
        assert boat["DepartingTerminalID"] == TERMINALS[boat["DepartingTerminalName"]]
        assert boat["ArrivingTerminalID"] == TERMINALS[boat["ArrivingTerminalName"]]
        schedule = sorted(trips[vid])
        for previous, following in pairwise(schedule):
            assert previous[3] == following[2]
            assert previous[1] < following[0]
        dep = parse_ms_date(boat["ScheduledDeparture"])
        if dep is None:
            assert (
                scenario is scenario_null_fields and boat["VesselName"] == "Walla Walla"
            )
            assert (
                not boat["AtDock"] and boat["LeftDock"] is None and boat["Eta"] is None
            )
            continue
        idx = next(i for i, trip in enumerate(schedule) if trip[0] == dep)
        assert schedule[idx][2:] == (
            boat["DepartingTerminalID"],
            boat["ArrivingTerminalID"],
        )
        eta = parse_ms_date(boat["Eta"])
        if boat["AtDock"]:
            assert boat["LeftDock"] is None and boat["Speed"] == 0
            assert idx > 0 and schedule[idx - 1][1] <= eta <= captured
            assert idx + 1 == len(schedule) or schedule[idx + 1][0] > captured
        else:
            assert parse_ms_date(boat["LeftDock"]) <= captured < eta
            assert boat["Speed"] > 0
