from copy import deepcopy

from scripts.score_paired_public_drive_on import score
from tests.test_score_public_predictions import SLOT, poll
from tests.test_score_public_terminal_space import report, sample, trace

SLOT_KEY = SLOT["origin"], SLOT["destination"], SLOT["scheduled"]


def paired(*samples, candidate=None, opening=40):
    reference = trace(*samples)
    if candidate is None:
        candidate = deepcopy(reference)
    raw = [row for row in samples if "terminal_space" in row]
    if opening is not None:
        raw.insert(0, sample(970, report(opening)))
    return score(reference, candidate, {SLOT_KEY}, raw, [15])["leads"][15]


def test_shared_zero_scores_room_and_timing_on_same_sailing():
    samples = [sample(1010, report(12)), sample(1030, report(0))]
    candidate = trace(*samples, state="filling", fill=1025)
    result = paired(*samples, candidate=candidate)
    [case] = result["sailings"]
    assert case["truth"]["observed_transition"] == [1010, 1030]
    assert case["forecasts"]["reference"]["state"] == "space"
    assert case["forecasts"]["candidate"]["point_vs_observed_transition"] == "inside"
    assert result["summary"]["reference"]["room_calls_with_observed_zero"] == 1
    assert result["summary"]["candidate"]["fill_point_inside"] == 1
    assert result["summary"]["shared_resolved"] == 1
    assert result["summary"]["shared_resolved_room"] == 0


def test_omitting_forecast_and_timetable_does_not_drop_independent_outcome():
    raw = [sample(1010, report(0))]
    candidate = trace(*raw)
    for frame in candidate:
        frame["outlook"]["data"]["today"] = []
        frame["outlook"]["data"]["sailings"] = []
    result = paired(*raw, candidate=candidate)
    assert result["summary"]["sailings"] == 1
    assert result["summary"]["outcomes"] == {"zero_seen_before_departure": 1}
    assert result["summary"]["reference"]["room_calls_resolved"] == 1
    assert result["summary"]["candidate"] == {"slot_absent_at_cutoff": 1}
    assert result["summary"]["shared_resolved"] == 0


def test_zero_already_seen_before_cutoff_counts_against_room():
    result = paired(sample(1010, report(15)), opening=0)
    [case] = result["sailings"]
    assert case["truth"]["status"] == "zero_at_cutoff"
    assert case["truth"]["positive_seen_after_zero"]
    assert result["summary"]["reference"]["room_calls_with_observed_zero"] == 1


def test_positive_through_near_departure_requires_a_cutoff_read():
    samples = [sample(1010, report(12)), sample(1090, report(3))]
    missing = paired(*samples, opening=None)["summary"]
    assert missing["outcomes"] == {"insufficient_terminal_space_coverage": 1}
    assert missing["reference"]["issued"] == 1
    covered = paired(*samples)["summary"]
    assert covered["outcomes"] == {"positive_through_near_departure_read": 1}
    assert covered["reference"]["room_calls_resolved"] == 1


def test_raw_assignment_change_invalidates_outcome_for_both_forecasts():
    result = paired(sample(1010, report(0)), sample(1050, report(10, vessel_id=2)))
    assert result["summary"]["outcomes"] == {"assignment_conflict": 1}
    assert result["summary"]["shared_resolved"] == 0


def test_prediction_after_cutoff_does_not_count_even_with_observed_outcome():
    later = poll(1001, 1002, 40)
    result = paired(
        sample(1010, report(0)),
        candidate=[later],
    )
    assert result["summary"]["outcomes"] == {"zero_seen_before_departure": 1}
    assert result["summary"]["candidate"] == {"no_recent_outlook": 1}


def test_request_straddling_the_cutoff_breaks_positive_coverage():
    sample_at_cutoff = sample(1001, report(0), start=999)
    samples = [sample_at_cutoff, sample(1010, report(12)), sample(1090, report(3))]
    assert paired(*samples)["summary"]["outcomes"] == {
        "insufficient_terminal_space_coverage": 1
    }


def test_malformed_terminal_departure_clock_cannot_supply_zero():
    bad = report(0)
    bad["Departure"] += "invalid"
    result = paired(sample(1010, bad))
    assert result["summary"]["outcomes"] == {"insufficient_terminal_space_coverage": 1}
