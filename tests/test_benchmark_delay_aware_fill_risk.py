from datetime import date

import numpy as np
import pytest

from scripts.benchmark_delay_aware_fill_risk import Example, fit, score, vessel_context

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

    phase, slack = vessel_context(polls, sorted(polls), SLOT, "Tacoma", ISSUE)
    assert phase == 3
    assert slack == pytest.approx(4.3)

    phase, slack = vessel_context(
        {ISSUE - 361: polls[ISSUE - 10]}, [ISSUE - 361], SLOT, "Tacoma", ISSUE
    )
    assert phase == 0 and np.isnan(slack)


def test_missing_or_conflicting_latest_vessel_cannot_use_an_older_candidate():
    polls = {ISSUE - 20: {"Tacoma": (7, 3, SLOT[2], 1, 1, None, None)}, ISSUE - 10: {}}
    phase, delay = vessel_context(polls, sorted(polls), SLOT, "Tacoma", ISSUE)
    assert phase == 0 and np.isnan(delay)


def test_vessel_phase_distinguishes_terminal_and_bad_inbound_clock():
    for reading, expected in [
        ((7, 3, SLOT[2], 1, 1, None, None), 1),
        ((8, 12, SLOT[2], 1, 1, None, None), 0),
        ((3, 7, 1500, 1, 0, ISSUE + 500, ISSUE + 1), 0),
        ((3, 7, 1500, 1, 0, ISSUE + 9000, ISSUE - 60), 4),
        ((3, 7, 1500, 1, 1, None, None), 2),
    ]:
        polls = {ISSUE - 5: {"Tacoma": reading}}
        assert (
            vessel_context(polls, sorted(polls), SLOT, "Tacoma", ISSUE)[0] == expected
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
