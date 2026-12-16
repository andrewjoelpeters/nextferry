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


def test_wenatchee_late_night_board_and_timetable_use_the_same_three_assignments(
    tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient

    from backend import next_sailings, replay
    from scripts.replay_app import preview_app

    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "history.db")
    monkeypatch.setattr(replay, "_scenario_data", None)
    monkeypatch.setattr(replay, "_replay_time", None)
    monkeypatch.setattr(next_sailings, "CACHED_DELAYS", {})
    monkeypatch.setattr(next_sailings, "_last_predictions", {})
    monkeypatch.setenv("RAILWAY_VOLUME_MOUNT_PATH", str(tmp_path))
    monkeypatch.setenv("NEXTFERRY_LIVE_DIR", str(tmp_path))
    client = TestClient(preview_app(tmp_path))
    home = client.get("/?replay=wenatchee").text
    assert 'value="wenatchee" selected' in home
    assert "Reconstructed from the 10:49 PM Pacific snapshot" in home
    assert 'value="wenatchee" selected' in client.get("/drive-on").text
    now = datetime(2026, 11, 28, 22, 49, tzinfo=replay.PT)
    midnight = datetime(2026, 11, 29, tzinfo=replay.PT)
    expected = [now.replace(minute=30), midnight, midnight.replace(hour=1, minute=25)]
    outlook = client.get("/live/outlook.json").json()
    assert outlook["now"] == int(now.timestamp())
    timetable = client.get("/live/timetable.json").json()["days"]
    assert list(timetable) == [outlook["day"]] == ["2026-11-28"]
    assert timetable[outlook["day"]] == outlook["today"]
    rows = [r for r in outlook["sailings"] if r["origin"] == 3]
    assert [r["scheduled"] for r in rows] == [int(s.timestamp()) for s in expected]
    assert [r["remaining"] for r in rows] == [None, 188, 197]
    assert rows[0]["points"] == [
        [int(now.replace(minute=22, second=1).timestamp()), 177],
        [int(now.replace(minute=32, second=30).timestamp()), 160],
    ]
    assert [r["departure"] - r["scheduled"] for r in rows] == [
        34 * 60,
        34 * 60,
        39 * 60,
    ]

    board = (
        client.get("/next-sailings")
        .text.split('data-departing="Bainbridge Island">', 1)[1]
        .split('data-departing="Seattle">', 1)[0]
    )
    cards = board.split('data-vessel="Wenatchee"')[1:]
    assert len(cards) == 3
    for card, dep, row in zip(cards, expected, rows, strict=True):
        assert f'data-departure="{dep.isoformat()}"' in card
        assert (
            datetime.fromtimestamp(row["departure"], replay.PT).strftime(
                "Est. %-I:%M %p"
            )
            in card
        )
    assert "160 spaces at 10:32 PM" in cards[0]
    assert "data-live-space" not in cards[0].split("</summary>", 1)[0]
    assert "188 spaces left" in cards[1] and "197 spaces left" in cards[2]
    vessel = client.get("/ferry-data").json()[0]
    assert datetime.fromisoformat(vessel["LeftDock"]) == now.replace(
        minute=19, second=45
    )
    assert datetime.fromisoformat(vessel["Eta"]) == now.replace(minute=52)
