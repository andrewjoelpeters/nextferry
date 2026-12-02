from datetime import date, datetime

import pytest

from backend.replay import PT
from scripts.benchmark_fare_demand import fit
from scripts.benchmark_fare_fill_signal import compare_fill


def sample(period, day, filled):
    scheduled = datetime.fromisoformat(f"{day}T09:00:00").replace(tzinfo=PT)
    return {
        "period": period,
        "day": day,
        "origin": 12,
        "scheduled": scheduled.timestamp(),
        "space": [12, 0.3, False, 3, 0, 15, 4, 1.5],
        "vessel_context": [0, None],
        "widened": "space",
        "filled": filled,
    }


def test_fill_comparison_excludes_embargo_and_keeps_unresolved_holdouts():
    profiles = {12: fit([(date(2025, 6, day), "09:00", 60) for day in (2, 3, 4, 5)])}
    samples = [
        sample("winter", "2025-12-25", True),
        sample("winter", "2025-12-26", False),
        sample("winter", "2025-12-30", True),
        sample("winter", "2026-01-06", True),
        sample("winter", "2026-01-07", None),
        sample("summer", "2026-06-22", False),
        sample("summer", "2026-06-23", None),
    ]
    result = compare_fill(samples, profiles, date(2025, 6, 30))

    assert (result["training_resolved"], result["training_reported_zero"]) == (2, 1)
    for block in result["test_blocks"].values():
        assert (block["eligible"], block["resolved"], block["exact_fare_group"]) == (
            2,
            1,
            2,
        )
        assert {values["brier"] for values in block["models"].values()} == {0.25}


def test_fill_comparison_refuses_fare_dates_overlapping_fill_samples():
    profiles = {12: fit([(date(2025, 6, 2), "09:00", 60)])}
    samples = [sample("winter", "2025-06-30", True)]
    with pytest.raises(ValueError, match="precede"):
        compare_fill(samples, profiles, date(2025, 6, 30))


def test_fill_comparison_rejects_duplicate_or_misdated_samples():
    profiles = {12: fit([(date(2025, 6, 2), "09:00", 60)])}
    entry = sample("winter", "2025-12-25", True)
    with pytest.raises(ValueError, match="Duplicate"):
        compare_fill([entry, entry], profiles, date(2025, 6, 30))

    with pytest.raises(ValueError, match="inconsistent period or service day"):
        compare_fill([dict(entry, day="2025-12-24")], profiles, date(2025, 6, 30))
