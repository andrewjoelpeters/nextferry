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
    [
        sample(1020),
        sample(1020, report(0, display=False)),
        sample(1020, report(None)),
        sample(1020, failure=True),
    ],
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


def test_only_zero_received_strictly_after_cutoff_counts():
    at_cutoff = score_terminal_space(trace(sample(1000, report(0), start=1000)), 15)
    after_cutoff = score_terminal_space(trace(sample(1001, report(0), start=1000)), 15)
    assert at_cutoff["room_calls_with_terminal_zero"] == 0
    assert after_cutoff["room_calls_with_terminal_zero"] == 1


def test_terminal_space_retained_after_departure_does_not_extend_coverage():
    polls = trace(
        sample(1010, report(72)),
        sample(1120, report(59)),
        sample(1160, report(59)),
    )
    result = score_terminal_space(polls, 15)
    assert evidence(result) == {
        "status": "positive_through_near_departure_read",
        "last_positive_received": 1010,
        "last_positive_count": 72,
    }
    assert result["room_calls_with_terminal_zero"] == 0


def test_legacy_capture_still_scores_departure_without_raw_space_evidence():
    result = score_terminal_space(trace(), 15)
    assert result["departure_coverage"] == {"scored": 1}
    assert evidence(result) == {"status": "no_terminal_space_capture"}


def test_overlapping_or_tied_reads_do_not_prove_a_reopening_or_a_bracket():
    tied = [sample(1020, report(0), start=1015), sample(1020, report(12), start=1015)]
    overlapping = [
        sample(1020, report(0), start=1015),
        sample(1030, report(12), start=1018),
    ]
    instantaneous = [sample(1020, report(count), start=1020) for count in (12, 0)]
    for samples in (tied, tied[::-1], overlapping, instantaneous, instantaneous[::-1]):
        result = score_terminal_space(trace(sample(1005, report(20)), *samples), 15)
        assert evidence(result) == {
            "status": "zero_seen_before_departure",
            "first_zero_received": 1020,
            "positive_seen_after_zero": False,
        }


def test_fractional_fleet_assignment_does_not_certify_a_different_slot():
    polls = trace(sample(1010, report(12)), sample(1030, report(0)))
    polls[-1]["fleet"]["data"][0]["ScheduledDeparture"] = "1970-01-01T00:31:40.500Z"
    result = score_terminal_space(polls, 15)
    assert result["departure_coverage"] == {"no_departure_evidence": 1}
    assert evidence(result) == {"status": "fleet_capture_ends_before_schedule"}


@pytest.mark.parametrize("bad_departure", [42, True, {}])
def test_unparseable_raw_departure_breaks_coverage_without_aborting(bad_departure):
    broken = dict(report(5), Departure=bad_departure)
    result = score_terminal_space(
        trace(sample(1010, report(12)), sample(1020, broken), sample(1030, report(0))),
        15,
    )
    assert result["terminal_space_polls"] == 3
    assert result["usable_terminal_space_polls"] == 2
    assert evidence(result)["status"] == "zero_seen_before_departure"
    assert "observed_transition" not in evidence(result)


def test_zero_already_visible_on_selected_board_is_attributed_to_that_board():
    polls = trace(sample(1010, report(0)))
    polls[0]["outlook"]["data"]["sailings"][0].update(remaining=0, state="full")
    result = score_terminal_space(polls, 15)
    assert evidence(result) == {"status": "board_already_zero_at_cutoff"}


@pytest.mark.parametrize("missing", [False, True])
def test_withheld_count_on_other_sailing_preserves_valid_zero_and_bracket(missing):
    other_sailing = dict(report(None), Departure="/Date(2000000-0800)/")
    if missing:
        del other_sailing["SpaceForArrivalTerminals"][0]["DriveUpSpaceCount"]
    result = score_terminal_space(
        trace(sample(1010, report(12)), sample(1030, report(0), other_sailing)), 15
    )
    assert result["usable_terminal_space_polls"] == 2
    assert evidence(result)["observed_transition"] == [1010, 1030]


def test_capture_ending_before_schedule_is_separate_from_no_usable_outcome():
    initial = poll(960, 970, 40)
    later = sample(1030, report(30))
    later["fleet"]["data"] = []
    result = score_terminal_space([initial, later], 15)
    assert evidence(result) == {"status": "fleet_capture_ends_before_schedule"}
    after_schedule = poll(SLOT["scheduled"], SLOT["scheduled"] + 1, 40, fleet=[])
    result = score_terminal_space([initial, later, after_schedule], 15)
    assert evidence(result) == {"status": "no_scored_departure_with_reported_deck"}
