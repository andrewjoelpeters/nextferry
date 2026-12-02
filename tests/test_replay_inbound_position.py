import json
from collections import Counter

import pytest

from scripts.replay_inbound_position import count_window, movement_windows


def test_late_correction_can_depend_on_where_the_boat_left_in_its_window():
    stats = Counter()
    count_window(stats, (700, 850), 600, 1400, 1080, 750.5)
    assert stats["recorded_corrections_with_window"] == 1
    assert stats["possible_corrections"] == 1
    assert stats["certain_corrections"] == 0
    assert stats["possible_new_early5"] == 0

    count_window(stats, (700, 799.99), 600, 1400, 1080, 750.5)
    assert stats["certain_corrections"] == 1


def test_cutoff_and_early_thresholds_are_strict():
    stats = Counter()
    count_window(stats, (700, 800), 700, 1400, 1000, 750.5)
    assert stats["supported"] == 0
    assert stats["recorded_corrections_without_window"] == 1

    count_window(stats, (700, 800), 600, 800, 400, 750.5)
    assert stats["recorded_new_early5_with_window"] == 1
    assert stats["possible_new_early5"] == 1
    assert stats["certain_new_early5"] == 0


def test_audit_windows_join_fractional_clocks_and_reject_conflicts(tmp_path):
    row = dict(
        origin=3,
        destination=7,
        scheduled=600,
        vessel="Tacoma",
        actual=750.5,
        position_clocks=[700, 800, 900],
        status="supported_clock",
    )
    sidecar = tmp_path / "movement.jsonl"
    sidecar.write_text(json.dumps(row) + "\n")
    assert movement_windows(sidecar) == {(3, 7, 600, "Tacoma", 750.5): (700, 800)}
    sidecar.write_text(
        json.dumps(row)
        + "\n"
        + json.dumps(dict(row, position_clocks=[705, 800, 900]))
        + "\n"
    )
    with pytest.raises(ValueError, match="Conflicting supported departure windows"):
        movement_windows(sidecar)
