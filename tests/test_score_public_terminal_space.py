import pytest

from scripts.score_public_terminal_space import score_terminal_space
from tests.test_score_public_predictions import SLOT, movement, poll


def report(count, *, capacity=100, vessel_id=1, display=True, cancelled=False):
    arrival = {
        "TerminalID": SLOT["destination"],
        "TerminalName": "Edmonds",
        "MaxSpaceCount": capacity,
        "ReservableSpaceCount": 0,
        "DriveUpSpaceCount": count,
    }
    if display is not None:
        arrival["DisplayDriveUpSpace"] = display
    return {
        "Departure": f"/Date({SLOT['scheduled'] * 1000}-0800)/",
        "IsCancelled": cancelled,
        "VesselID": vessel_id,
        "VesselName": "A",
        "MaxSpaceCount": capacity,
        "SpaceForArrivalTerminals": [arrival],
    }


def sample(received, *reports, start=None, age=None, failure=False):
    raw = [
        {
            "TerminalID": SLOT["origin"],
            "TerminalName": "Kingston",
            "DepartingSpaces": list(reports),
        }
    ]
    row = poll(received - 4, received - 3, 40)
    row["terminal_space"] = {
        "started": received - 1 if start is None else start,
        "received": received,
        "data": None if failure else raw,
        "cache_age": age,
    }
    return row


def trace(*samples, state="space", fill=None, actual=1100):
    initial = poll(960, 970, 40)
    initial["outlook"]["data"]["sailings"][0].update(state=state, fill=fill)
    return [initial, *samples, poll(1140, 1145, 40, fleet=[movement(actual=actual)])]


def evidence(result):
    [sailing] = result["sailings"]
    return sailing["terminal_space_evidence"]


@pytest.mark.parametrize(
    ("point", "comparison"), [(1010, "early"), (1030, "inside"), (1040, "late")]
)
def test_raw_reports_bracket_the_first_zero_and_record_a_later_reopening(
    point, comparison
):
    polls = trace(
        sample(1010, report(12)),
        sample(1030, report(0)),
        sample(1070, report(3)),
        state="filling",
        fill=point,
    )
    result = score_terminal_space(polls, 15)
    assert result["sailings"][0]["fill_observation"] == "unknown"
    assert evidence(result) == {
        "status": "zero_seen_before_departure",
        "first_zero_received": 1030,
        "positive_seen_after_zero": True,
        "observed_transition": [1010, 1030],
        "point_vs_observed_transition": comparison,
    }
    assert result["fill_points_vs_observed_transitions"] == {comparison: 1}


@pytest.mark.parametrize(
    "middle",
    [sample(1020), sample(1020, report(0, display=False)), sample(1020, failure=True)],
)
def test_positive_to_zero_bracket_cannot_cross_an_omission_or_failure(middle):
    polls = trace(sample(1010, report(12)), middle, sample(1030, report(0)))
    result = score_terminal_space(polls, 15)
    assert evidence(result)["status"] == "zero_seen_before_departure"
    assert "observed_transition" not in evidence(result)
    assert result["room_calls_with_terminal_zero"] == 1


@pytest.mark.parametrize(
    "bad",
    [
        sample(1070, report(5, capacity=120)),
        sample(1070, report(5, vessel_id=2)),
        sample(1070, report(0, cancelled=True)),
        sample(1070, report(0), report(0, display=None)),
    ],
)
def test_later_ambiguous_or_different_deck_invalidates_the_earlier_zero(bad):
    result = score_terminal_space(trace(sample(1010, report(0)), bad), 15)
    assert evidence(result) == {"status": "assignment_conflict"}
    assert result["room_calls_with_terminal_zero"] == 0


def test_near_departure_positive_requires_an_unbroken_sequence_of_usable_reads():
    positive = score_terminal_space(
        trace(sample(1010, report(12)), sample(1099, report(3))), 15
    )
    assert evidence(positive) == {
        "status": "positive_through_near_departure_read",
        "last_positive_received": 1099,
        "last_positive_count": 3,
    }
    cached = score_terminal_space(
        trace(sample(1010, report(12)), sample(1099, report(3), age="30")), 15
    )
    assert evidence(cached) == {"status": "insufficient_terminal_space_coverage"}


def test_reads_overlapping_a_cutoff_or_departure_do_not_count_as_post_cutoff_zero():
    result = score_terminal_space(
        trace(sample(1002, report(0), start=999), sample(1100, report(0), start=1098)),
        15,
    )
    assert evidence(result) == {"status": "insufficient_terminal_space_coverage"}


def test_legacy_capture_still_scores_departure_without_raw_space_evidence():
    result = score_terminal_space(trace(), 15)
    assert result["departure_coverage"] == {"scored": 1}
    assert evidence(result) == {"status": "no_terminal_space_capture"}
