import json

import pytest

from scripts.backtest_dock_arrival_floor import (
    compare,
    frame,
    inbound_arrival_floor,
    previous_fleet_receipts,
    resolved_departures,
)
from scripts.check_publication_timing import epoch

PREVIOUS = {
    "VesselID": 36,
    "VesselName": "Walla Walla",
    "AtDock": False,
    "DepartingTerminalID": 7,
    "ArrivingTerminalID": 3,
    "Latitude": 47.620892,
    "Longitude": -122.499512,
    "TimeStamp": "2025-08-17T20:37:32-07:00",
    "LeftDock": "2025-08-17T20:10:57-07:00",
    "Speed": 13.3,
}
CURRENT = {
    "VesselID": 36,
    "VesselName": "Walla Walla",
    "AtDock": True,
    "DepartingTerminalID": 3,
    "ArrivingTerminalID": 7,
    "Latitude": 47.622453,
    "Longitude": -122.509137,
    "TimeStamp": "2025-08-17T20:42:32-07:00",
}
PREVIOUS_RECEIPT = epoch("2025-08-17T20:37:44-07:00")
DOCK_RECEIPT = epoch("2025-08-17T20:42:44-07:00")
SCHEDULED = epoch("2025-08-17T20:10:00-07:00")


def test_observed_inbound_position_replaces_the_current_minute_with_turnaround():
    arrival = inbound_arrival_floor(
        PREVIOUS, CURRENT, PREVIOUS_RECEIPT, DOCK_RECEIPT, (3, 7), "sea-bi"
    )
    assert arrival > epoch(PREVIOUS["TimeStamp"])
    assert arrival < epoch(CURRENT["TimeStamp"])
    baseline, candidate = compare(DOCK_RECEIPT, SCHEDULED, None, arrival, "sea-bi")
    assert baseline == epoch("2025-08-17T20:42:00-07:00")
    assert candidate == epoch("2025-08-17T20:48:00-07:00")
    existing_eta = epoch("2025-08-17T20:42:00-07:00")
    stricter, candidate = compare(
        DOCK_RECEIPT, SCHEDULED, existing_eta, arrival, "sea-bi"
    )
    assert stricter == candidate
    assert stricter > baseline


@pytest.mark.parametrize(
    ("prior", "dock"),
    [
        ({"TimeStamp": "2025-08-17T20:37:45-07:00"}, {}),
        ({"TimeStamp": "2025-08-17T20:32:00-07:00"}, {}),
        ({"Speed": 0}, {}),
        ({"Latitude": 47.622558, "Longitude": -122.509842}, {}),
        ({"ArrivingTerminalID": 12}, {}),
        ({}, {"VesselID": 37}),
        ({}, {"Latitude": 47.602527, "Longitude": -122.339414}),
        ({}, {"TimeStamp": "2025-08-17T20:42:45-07:00"}),
    ],
)
def test_bad_positions_cannot_move_the_current_estimate(prior, dock):
    assert (
        inbound_arrival_floor(
            dict(PREVIOUS, **prior),
            dict(CURRENT, **dock),
            PREVIOUS_RECEIPT,
            DOCK_RECEIPT,
            (3, 7),
            "sea-bi",
        )
        is None
    )


def test_poll_without_the_vessel_interrupts_the_witness(tmp_path):
    prior = "vessels_20250817_203744.jsonl"
    missing = "vessels_20250817_204000.jsonl"
    dock = "vessels_20250817_204244.jsonl"
    for filename in (prior, missing, dock, "vessels_20251102_013000.jsonl"):
        (tmp_path / filename).touch()
    clock = epoch("2025-08-17T20:40:00-07:00")
    assert previous_fleet_receipts(tmp_path) == {
        clock: PREVIOUS_RECEIPT,
        DOCK_RECEIPT: clock,
    }

    # An inactive row with the same ID still makes the raw report ambiguous.
    raw = [dict(PREVIOUS, InService=True), dict(PREVIOUS, InService=False)]
    (tmp_path / prior).write_text("\n".join(map(json.dumps, raw)))
    assert frame(tmp_path, PREVIOUS_RECEIPT, 36, "Walla Walla") is None


def test_only_distinct_slots_with_one_owner_and_one_actual_are_scorable():
    clocks = {
        (3, 7, 100, "A"): {800},
        (3, 7, 200, "A"): {800},
        (3, 7, 300, "A"): {900},
        (3, 7, 300, "B"): {950},
        (3, 7, 400, "A"): {1000, 1010},
        (3, 7, 500, "A"): {1100},
    }
    resolved, ambiguous = resolved_departures(clocks)
    assert resolved == {(3, 7, 500, "A"): 1100}
    assert ambiguous == {(3, 7, slot) for slot in (100, 200, 300, 400)}
