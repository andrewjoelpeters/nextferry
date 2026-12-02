from datetime import UTC, datetime

import pytest

from scripts.score_public_predictions import score

SLOT = {"origin": 12, "destination": 8, "scheduled": 1900}


def iso(stamp):
    return datetime.fromtimestamp(stamp, UTC).isoformat()


def poll(generated, received, count, *, fleet=(), vessel="A"):
    return {
        "outlook": {
            "started": received - 1,
            "received": received,
            "data": {
                "now": int(generated),
                "generated_at": iso(generated),
                "today": [SLOT],
                "sailings": [
                    dict(
                        SLOT,
                        observed=int(generated),
                        vessel=vessel,
                        departure=1120,
                        state="space",
                        remaining=count,
                        capacity=100,
                        availability="reported",
                    )
                ],
            },
        },
        "fleet": {"received": received + 0.5, "data": fleet},
    }


def movement(vessel="A", actual=1100):
    return {
        "VesselID": 1 if vessel == "A" else 2,
        "DepartingTerminalID": 12,
        "ArrivingTerminalID": 8,
        "VesselName": vessel,
        "InService": True,
        "AtDock": False,
        "ScheduledDeparture": iso(SLOT["scheduled"]),
        "LeftDock": iso(actual) if actual is not None else None,
        "TimeStamp": iso(1135),
    }


@pytest.mark.parametrize(
    ("zero", "label"),
    [
        (poll(1080, 1090, 0), "zero_seen_before_departure"),
        (poll(1000.125, 1001, 0), "zero_seen_before_departure"),
        (poll(1080, 1100, 0), "unknown"),
        (poll(999, 1001, 0), "unknown"),
        (poll(1080, 1090, 0, vessel="B"), "assignment_conflict"),
    ],
)
def test_public_scores_only_the_information_received_by_cutoff(zero, label):
    trace = [
        poll(960, 970, 40),
        poll(1000.1, 1000.25, 20),
        zero,
        poll(1140, 1145, 0, fleet=[movement()]),
    ]
    result = score(trace, 15)
    assert result["departure_coverage"] == {"scored": 1}
    assert result["estimate_over_10_minutes_after_actual"] == {
        "outlook": 0,
        "schedule": 1,
    }
    assert result["fill_observations"] == {label: 1}
    assert result["room_calls_with_observed_zero"] == (
        1 if label == "zero_seen_before_departure" else 0
    )
    row = result["sailings"][0]
    assert row["received"] == 970
    assert row["remaining"] == 40
    assert row["forecast_error_seconds"] == 20
    assert row["schedule_error_seconds"] == 800


def test_ambiguous_clocks_or_other_vessels_cannot_score_the_forecast():
    initial = poll(960, 970, 40)
    fleet = poll(1140, 1145, 0, fleet=[movement(), movement(actual=1101)])
    assert score([initial, fleet], 15)["departure_coverage"] == {
        "ambiguous_departure": 1
    }
    fleet["fleet"]["data"] = [movement("B")]
    assert score([initial, fleet], 15)["departure_coverage"] == {
        "assignment_conflict": 1
    }


def test_failed_read_stays_in_coverage_and_never_uses_the_later_board():
    failed = {"outlook": {"started": 990, "received": 995, "data": None}, "fleet": {}}
    trace = [failed, poll(1000, 1001, 10)]
    assert score(trace, 15)["departure_coverage"] == {"no_recent_outlook": 1}


@pytest.mark.parametrize(
    "competing_row",
    [
        movement("B", actual=None),
        dict(movement(), VesselID=2),
        dict(movement(), ScheduledDeparture=iso(1920)),
    ],
)
def test_missing_clock_duplicate_identity_or_aliased_slot_remain_ambiguous(
    competing_row,
):
    trace = [
        poll(960, 970, 40),
        poll(1140, 1145, 0, fleet=[movement(), competing_row]),
    ]
    assert score(trace, 15)["departure_coverage"] == {"ambiguous_departure": 1}


def test_stale_vessel_timestamp_cannot_label_a_departure():
    trace = [poll(960, 970, 40), poll(1330, 1340, 0, fleet=[movement()])]
    assert score(trace, 15)["departure_coverage"] == {"no_departure_evidence": 1}


def test_a_withheld_deck_size_change_prevents_a_later_zero_label():
    withheld = poll(1040, 1045, None)
    withheld["outlook"]["data"]["sailings"][0].update(
        capacity=120, availability="withheld"
    )
    trace = [
        poll(960, 970, 40),
        withheld,
        poll(1080, 1090, 0),
        poll(1140, 1145, 0, fleet=[movement()]),
    ]
    assert score(trace, 15)["fill_observations"] == {"assignment_conflict": 1}
