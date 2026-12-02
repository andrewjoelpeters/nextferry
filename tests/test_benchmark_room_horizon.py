from datetime import date

import pytest

from backend.drive_on import forecast_with_evidence
from scripts import benchmark_room_horizon
from scripts.benchmark_room_horizon import FORECAST_WINDOW, score


def test_extended_window_keeps_the_existing_delay_buffer():
    slow = [(-600, 32), (-300, 31), (0, 30)]
    near_fill = [(-600, 30), (-300, 25), (0, 20)]
    for points, expected in ((slow, "space"), (near_fill, "tight")):
        current = forecast_with_evidence(points, 0, 16 * 60)
        extended = forecast_with_evidence(
            points, 0, 16 * 60, room_window_seconds=FORECAST_WINDOW
        )
        assert current[0] == "unknown"
        assert current[2]["reason"] == "outside_room_forecast_window"
        assert extended[0] == expected


def test_room_calls_preserve_unknown_labels_and_do_not_override_tight_cases():
    day = date(2026, 1, 5)
    counts = {key: (0, 1000) for key in ((), (3,), (3, 5), (3, 5, False, 3))}
    samples = [
        (day, 3, 5, False, 3, "unknown", "unknown", None, "space"),
        (day, 3, 5, False, 3, "unknown", "unknown", True, "space"),
        (day, 3, 5, False, 3, "unknown", "unknown", False, "tight"),
    ]
    result = score(samples, counts, day)["all"]
    safe = "risk_at_most_0.05"
    assert result["eligible"] == 3
    assert result[f"{safe}_calls"] == 2
    assert result[f"{safe}_resolved"] == 1
    assert result[f"{safe}_false_room"] == 1
    assert result[f"{safe}_observed_open_left_out"] == 1


def test_comparison_requires_resolved_training_data(monkeypatch):
    day = date(2026, 1, 5)
    no_labels_before_cutoff = [
        (date(2025, 12, 20), 3, 5, False, 3, "space", "unknown", None, "space"),
        (day, 3, 5, False, 3, "space", "unknown", False, "space"),
    ]
    monkeypatch.setattr(
        benchmark_room_horizon, "read", lambda *_: no_labels_before_cutoff
    )
    with pytest.raises(
        ValueError, match="No resolved training examples at the 5-minute lead"
    ):
        benchmark_room_horizon.compare(None, day)
