import sqlite3
from contextlib import closing

import pytest

from backend.drive_on import save_replay
from scripts.compare_published_fill_cadences import (
    AMBIGUOUS,
    Space,
    conflicting_receipts,
    outcome_window,
    score,
    valid_count,
)

SLOT = (12, 8, 5230)
VESSEL = "Spokane"


def observed(receipt, remaining, *, vessel=VESSEL, capacity=100):
    return Space(vessel, "space", "reported", remaining, capacity, receipt)


def publication(db, issue, *frames):
    rows = [
        dict(
            origin=SLOT[0],
            destination=SLOT[1],
            scheduled=SLOT[2],
            observed=issue,
            vessel=frame.vessel,
            state=frame.state,
            availability=frame.availability,
            remaining=frame.remaining,
            capacity=frame.capacity,
            space_received_at=frame.receipt,
        )
        for frame in frames
    ]
    save_replay(db, "outlook", issue, {"now": issue, "sailings": rows})


@pytest.fixture
def archive():
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("""
            CREATE TABLE drive_on_replays (artifact, observed, payload,
            PRIMARY KEY(artifact, observed))
        """)
        yield db


def test_same_published_room_call_can_be_resolved_only_by_narrower_window(archive):
    publication(archive, 4320, observed(4317, 20))
    publication(archive, 4515, observed(4512, 0))

    report = score(archive, [(SLOT, VESSEL, (4520, 4530), (4500, 4600))])

    assert report["predictions"][15]["issued"] == 1
    assert report["predictions"][15]["minute_only"] == 1
    assert report["predictions"][15]["shared_room_forecasts"] == 0
    assert report["outcomes"][15]["minute"] == {"reported_zero": 1}
    assert report["outcomes"][15]["five_minute"] == {"departure_sensitive": 1}


def test_shared_errors_require_same_label_and_overlapping_windows(archive):
    publication(archive, 4320, observed(4317, 20))
    publication(archive, 4515, observed(4512, 0))

    shared = score(archive, [(SLOT, VESSEL, (4520, 4550), (4530, 4600))])
    assert shared["predictions"][15]["shared_false_room"] == 1
    assert shared["predictions"][15]["shared_room_forecasts"] == 1

    disjoint = score(archive, [(SLOT, VESSEL, (4520, 4530), (4540, 4600))])
    assert disjoint["predictions"][15]["agree_on_fill_but_disjoint_departures"] == 1
    assert disjoint["predictions"][15]["shared_room_forecasts"] == 0


def test_latest_issue_without_slot_must_not_fall_back(archive):
    publication(archive, 4270, observed(4260, 20))
    publication(archive, 4320)

    report = score(archive, [(SLOT, VESSEL, (4500, 4550), (4500, 4550))])
    assert report["predictions"][15]["no_exact_forecast_assignment"] == 1


def test_duplicate_published_slot_is_a_barrier_for_later_zero(archive):
    publication(archive, 4320, observed(4317, 20))
    publication(archive, 4500, observed(4498, 15), observed(4498, 15, vessel="Relief"))
    publication(archive, 4515, observed(4512, 0))

    report = score(archive, [(SLOT, VESSEL, (4520, 4550), (4530, 4600))])
    assert report["outcomes"][15]["minute"] == {"interrupted_history": 1}
    assert report["outcomes"][15]["five_minute"] == {"interrupted_history": 1}


def test_exact_publication_and_receipt_bound_positive_coverage():
    initial = observed(100, 20)
    frames = [(150, observed(140, 15)), (220, observed(140, 15))]
    assert outcome_window((155, 230), 100, initial, frames, set()) == "observed_space"
    assert (
        outcome_window((155, 231), 100, initial, frames, set()) == "departure_sensitive"
    )
    assert (
        outcome_window((145, 170), 100, initial, frames, set()) == "departure_sensitive"
    )
    assert (
        outcome_window((155, 170), 100, initial, [(150, observed(20, 15))], set())
        == "interrupted_history"
    )


def test_zero_requires_the_exact_vessel_and_a_publication_before_the_entire_window():
    initial = observed(100, 20)
    frames = [(140, None), (160, observed(130, 0))]
    assert outcome_window((161, 200), 100, initial, frames, set()) == "reported_zero"
    assert (
        outcome_window((160.5, 200), 100, initial, frames, set())
        == "departure_sensitive"
    )
    for barrier in (
        AMBIGUOUS,
        observed(135, 30, vessel="Relief"),
        observed(135, 5, capacity=90),
    ):
        assert outcome_window(
            (161, 200), 100, initial, [(140, barrier), *frames[1:]], set()
        ) == ("interrupted_history")


def test_conflicting_copies_of_a_receipt_cannot_certify_fill():
    initial = observed(100, 20)
    frames = [(130, observed(125, 0)), (170, observed(125, 4))]
    conflicts = conflicting_receipts([(100, initial), *frames])
    assert conflicts == {125}
    assert (
        outcome_window((155, 190), 100, initial, frames, conflicts)
        == "interrupted_history"
    )


def test_receipt_age_respects_the_full_issue_second():
    assert valid_count(500, observed(321, 20))
    assert not valid_count(500, observed(320, 20))
    assert not valid_count(500, observed(501, 20))


def test_missing_receipt_does_not_create_truth_from_a_published_call(archive):
    publication(archive, 4320, observed(None, 20))
    publication(archive, 4515, observed(4512, 0))
    report = score(archive, [(SLOT, VESSEL, (4520, 4550), (4520, 4550))])
    assert report["predictions"][15]["issued"] == 1
    assert report["predictions"][15]["no_verifiable_issue_count"] == 1
    assert not report["outcomes"][15]["minute"]


@pytest.mark.parametrize(
    "earlier", [observed(4298, 0), observed(4298, 20, vessel="Relief")]
)
def test_earlier_copy_can_disprove_the_same_starting_receipt(archive, earlier):
    publication(archive, 4300, earlier)
    publication(archive, 4320, observed(4298, 20))
    publication(archive, 4515, observed(4512, 0))

    report = score(archive, [(SLOT, VESSEL, (4520, 4550), (4520, 4550))])
    assert report["predictions"][15]["issued"] == 1
    assert report["predictions"][15]["unverifiable_issue_receipt_conflict"] == 1
    assert not report["outcomes"][15]["minute"]


def test_conflicting_copy_after_shorter_window_still_invalidates_both(archive):
    publication(archive, 4320, observed(4317, 20))
    publication(archive, 4515, observed(4512, 0))
    publication(archive, 4550, observed(4512, 2))

    report = score(archive, [(SLOT, VESSEL, (4520, 4525), (4520, 4600))])
    assert report["outcomes"][15]["minute"] == {"interrupted_history": 1}
    assert report["outcomes"][15]["five_minute"] == {"interrupted_history": 1}


def test_nonpositive_deck_breaks_positive_coverage_but_not_later_known_zero():
    initial = observed(100, 20)
    withheld = Space(VESSEL, "unknown", "withheld", None, -1, None)
    frames = [(135, observed(134, 10)), (140, withheld), (160, observed(159, 0))]
    assert outcome_window((161, 180), 100, initial, frames, set()) == "reported_zero"
    assert (
        outcome_window((150, 155), 100, initial, frames, set()) == "interrupted_history"
    )


def test_starting_receipt_conflict_can_predate_the_forecast_search_horizon(archive):
    publication(archive, 2925, observed(2920, 0))
    publication(archive, 3070, observed(2920, 20))
    publication(archive, 4515, observed(4512, 0))

    report = score(archive, [(SLOT, VESSEL, (4520, 4550), (4520, 4550))])
    assert report["predictions"][30]["unverifiable_issue_receipt_conflict"] == 1
