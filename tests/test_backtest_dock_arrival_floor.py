import pytest

from scripts.backtest_dock_arrival_floor import compare, inbound_arrival_floor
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
