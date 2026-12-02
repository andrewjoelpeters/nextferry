import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime

import numpy as np
import pytest

from scripts.benchmark_delay_aware_fill_risk import (
    Example,
    fit,
    fit_timing,
    score,
    vessel_context,
)
from scripts.benchmark_demand_history import examples

TIMING = {
    "sea-bi": {"crossing_seconds": 2100, "fast_turn_seconds": 558},
    "ed-king": {"crossing_seconds": 1500, "fast_turn_seconds": 888},
}

ISSUE = 2000
SLOT = (7, 3, 3000)


def test_fleet_context_uses_only_a_fresh_receipt_strictly_before_forecast():
    inbound = (3, 7, 1500, 1, 0, 2700, 1600)
    origin = (7, 3, SLOT[2], 1, 1, None, None)
    polls = {
        ISSUE - 10: {"Tacoma": inbound},
        ISSUE: {"Tacoma": origin},
        ISSUE + 1: {"Tacoma": origin},
    }

    phase, slack = vessel_context(polls, sorted(polls), SLOT, "Tacoma", ISSUE, TIMING)
    assert phase == 3
    assert slack == pytest.approx(4.3)

    phase, slack = vessel_context(
        {ISSUE - 361: polls[ISSUE - 10]}, [ISSUE - 361], SLOT, "Tacoma", ISSUE, TIMING
    )
    assert phase == 0 and np.isnan(slack)


def test_missing_or_conflicting_latest_vessel_cannot_use_an_older_candidate():
    polls = {ISSUE - 20: {"Tacoma": (7, 3, SLOT[2], 1, 1, None, None)}, ISSUE - 10: {}}
    phase, delay = vessel_context(polls, sorted(polls), SLOT, "Tacoma", ISSUE, TIMING)
    assert phase == 0 and np.isnan(delay)


def test_vessel_phase_distinguishes_terminal_and_bad_inbound_clock():
    for reading, expected in [
        ((7, 3, SLOT[2], 1, 1, None, None), 1),
        ((8, 12, SLOT[2], 1, 1, None, None), 0),
        ((3, 7, 1500, 1, 0, ISSUE + 500, ISSUE + 1), 0),
        ((3, 7, 1500, 1, 0, ISSUE + 500, ISSUE - 2), 0),
        ((3, 7, 1500, 1, 0, ISSUE + 9000, ISSUE - 60), 4),
        ((3, 7, 1500, 1, 1, None, None), 2),
    ]:
        polls = {ISSUE - 5: {"Tacoma": reading}}
        assert (
            vessel_context(polls, sorted(polls), SLOT, "Tacoma", ISSUE, TIMING)[0]
            == expected
        )


def sample(day, slot, label, widened="space", risk=0.1):
    a, _, _ = slot
    return Example(
        (day, a, 0, False, 0, "space", "unknown", label),
        slot,
        "Tacoma",
        widened,
        (risk,),
        (0, np.nan),
    )


def test_training_rejects_an_outcome_class_supplied_only_after_embargo():
    before = date(2025, 11, 1)
    late = date(2025, 12, 31)
    rows = [
        sample(before, SLOT, False),
        sample(late, SLOT, True),
        sample(before, SLOT, None),
    ]
    with pytest.raises(ValueError, match="resolved open and full"):
        fit(rows, date(2025, 12, 29))


def test_matched_coverage_is_per_direction_and_leaves_unresolved_in_denominator(
    monkeypatch,
):
    from scripts import benchmark_delay_aware_fill_risk as benchmark

    class FixedModel:
        def predict_proba(self, features):
            return np.array([(1 - row[0], row[0]) for row in features])

    day = date(2026, 1, 5)
    rows = [
        sample(day, (7, 3, 2000), True, risk=0.2),
        sample(day, (7, 3, 3000), False, risk=0.01),
        sample(day, (8, 12, 2500), None, risk=0.001),
        sample(day, (8, 12, 3200), False, widened="filling", risk=0.01),
    ]
    monkeypatch.setattr(
        benchmark,
        "probabilities",
        lambda counts, key, prev: (0.0, 0.03 if key[0] == 7 else 0.10),
    )

    result = score(rows, {}, (FixedModel(), FixedModel()))

    assert result["assignments"] == 4
    assert result["resolved"] == 3
    for policy in result["results"].values():
        assert policy["matched"]["room_calls"] == 2
        assert policy["matched"]["false_room"] == 1
        assert policy["matched_by_direction"]["8-12"]["room_calls"] == 0
    assert result["results"]["space_and_vessel"]["fixed"]["resolved_room_calls"] == 1


def test_route_timing_uses_only_pre_embargo_receipts():
    polls = {}
    for i in range(41):
        start = i * 5000 + 100
        departure = start + (1100 if i < 40 else 2500)
        for stamp, action in [
            (start + 700, "inbound"),
            (start + 900, "dock"),
            (departure + 40, "outbound"),
        ]:
            poll = {}
            for vessel, a, b in (("Tacoma", 7, 3), ("Spokane", 12, 8)):
                poll[vessel] = {
                    "inbound": (b, a, start, 1, 0, None, start),
                    "dock": (a, b, start + 1000, 1, 1, None, None),
                    "outbound": (a, b, start + 1000, 1, 0, None, departure),
                }[action]
            polls[stamp] = poll

    timing = fit_timing(polls, 200050)
    for route in timing.values():
        assert route == {
            "crossing_seconds": 800,
            "crossing_samples": 40,
            "fast_turn_seconds": 300,
            "turn_samples": 40,
        }
    with pytest.raises(ValueError, match="Insufficient pre-embargo"):
        fit_timing(polls, 5000)


@pytest.mark.parametrize("uncertain_boundary", ("cutoff", "departure"))
def test_boundary_seconds_cannot_supply_features_or_truth(uncertain_boundary):
    def iso(t):
        return datetime.fromtimestamp(t, UTC).isoformat()

    scheduled = 1765249200
    cutoff = scheduled - 900
    actual = scheduled + 120
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE vessel_snapshots (
                departing_terminal_id, arriving_terminal_id, scheduled_departure,
                vessel_name, left_dock, collected_at, in_service, at_dock
            );
            CREATE TABLE sailing_space_snapshots (
                departing_terminal_id, arriving_terminal_id, departure_time, collected_at,
                vessel_name, drive_up_space_count, max_space_count
            );
        """)
        db.execute(
            "INSERT INTO vessel_snapshots VALUES(7,3,?,'Tacoma',?,?,1,0)",
            (iso(scheduled), iso(actual), iso(actual + 30)),
        )
        zero = cutoff + 0.25 if uncertain_boundary == "cutoff" else actual + 0.25
        db.executemany(
            "INSERT INTO sailing_space_snapshots VALUES(7,3,?,?,'Tacoma',?,100)",
            [
                (iso(scheduled), iso(t), count)
                for t, count in ((cutoff - 60, 20), (zero, 0))
            ],
        )
        (row,) = examples(
            db, 15, date(2025, 12, 1), include_issue=True, strict_receipts=True
        )
        assert row[-1] == cutoff - 60
        assert row[-2] is None
