import json
from datetime import datetime

import pytest

from backend.replay import PT
from scripts.audit_fill_with_departure_windows import assess, audit, supported_windows


def observed(stamp, remaining, capacity=100):
    return stamp, remaining, capacity, "reported"


def missing(stamp):
    return stamp, None, None, "missing"


HISTORY = [observed(100, 70), observed(400, 50), observed(700, 30)]
CUTOFF = 750
SCHEDULED = 1650


def test_same_deck_zero_survives_a_missing_response():
    frames = [*HISTORY, missing(800), observed(989, 0), missing(1010)]

    assert assess(frames, CUTOFF, SCHEDULED, 990, 1250) == ("reported_zero", "filling")


def test_zero_can_straddle_the_departure_and_capture_second():
    frames = [*HISTORY, observed(990, 0)]
    for lower, upper in ((990, 1250), (900, 990), (990.5, 1250)):
        assert (
            assess(frames, CUTOFF, SCHEDULED, lower, upper)[0] == "departure_sensitive"
        )
    assert assess(frames, CUTOFF, SCHEDULED, 990, 1250.125)[0] == "departure_sensitive"
    assert assess(frames, CUTOFF, SCHEDULED, 991, 1250)[0] == "reported_zero"
    assert assess(frames, CUTOFF, SCHEDULED, 900, 989)[0] == "insufficient_coverage"


@pytest.mark.parametrize(
    "change", [(800, None, None, "reassigned"), observed(800, 25, 90)]
)
def test_later_zero_cannot_cross_a_vessel_or_deck_change(change):
    frames = [*HISTORY, change, observed(900, 0)]
    assert assess(frames, CUTOFF, SCHEDULED, 1000, 1250)[0] == "interrupted_history"


def test_space_requires_covering_every_instant_in_the_window():
    frames = [*HISTORY, observed(800, 25), observed(860, 20), observed(930, 18)]
    assert assess(frames, CUTOFF, SCHEDULED, 810, 1000)[0] == "observed_space"
    assert assess(frames, CUTOFF, SCHEDULED, 810, 1021)[0] == "departure_sensitive"
    assert assess(frames, CUTOFF, SCHEDULED, 810, 900)[0] == "observed_space"
    assert assess([*frames[:5], missing(875)], CUTOFF, SCHEDULED, 876, 880)[0] == (
        "interrupted_history"
    )


def test_report_after_cutoff_does_not_become_a_forecast_input():
    frames = [*HISTORY[:2], observed(CUTOFF, 0)]
    assert assess(frames, CUTOFF, SCHEDULED, 900, 1200) == ("no_timely_count", None)

    frames = [*HISTORY, observed(CUTOFF, 0)]
    assert assess(frames, CUTOFF, SCHEDULED, 900, 1200) == (
        "uncertain_issue_receipt",
        "filling",
    )
    assert assess(
        [*HISTORY, observed(CUTOFF + 1, 0)], CUTOFF, SCHEDULED, 900, 1200
    ) == ("reported_zero", "filling")


def test_capture_join_keeps_empty_polls_and_reports_point_sensitivity(tmp_path):
    slot = datetime(2025, 12, 9, 15, tzinfo=PT)
    scheduled = slot.timestamp()
    window = dict(
        origin=12,
        destination=8,
        vessel="Spokane",
        scheduled=scheduled,
        docked_at=scheduled + 10,
        outbound_at=scheduled + 120,
    )
    for offset, count in [(-1700, 15), (-1300, 10), (-940, 5), (-850, None), (40, 0)]:
        observed_at = datetime.fromtimestamp(scheduled + offset, PT)
        path = tmp_path / f"sailing_space_{observed_at:%Y%m%d_%H%M%S}.jsonl"
        row = dict(
            DepartingTerminalID=12,
            ArrivingTerminalID=8,
            DepartureTime=slot.isoformat(),
            VesselName="Spokane",
            DriveUpSpaceCount=count,
            MaxSpaceCount=100,
        )
        path.write_text(json.dumps(row) + "\n" if count is not None else "")

    result = audit([window], tmp_path)

    assert result["assignments"] == 1
    assert result["cases"][0]["outcomes"][15] == dict(
        window="departure_sensitive",
        point="reported_zero",
        forecast="filling",
    )
    assert result["leads"][15]["point_only"] == 1


def test_only_position_supported_indexed_clocks_can_be_used_for_validation(tmp_path):
    source = tmp_path / "movement.jsonl"
    rows = [
        dict(status="supported_clock", actual=250, position_clocks=[200, 300, 400]),
        dict(status="supported_clock", actual=350, position_clocks=[200, 300, 400]),
        dict(
            status="clock_near_position_bracket",
            actual=350,
            position_clocks=[200, 300, 400],
        ),
    ]
    source.write_text("".join(json.dumps(row) + "\n" for row in rows))
    assert list(supported_windows(source)) == [
        dict(rows[0], docked_at=200, outbound_at=300)
    ]


def test_starting_count_must_be_fresh_at_earliest_possible_receipt():
    assert (
        assess(
            [observed(CUTOFF - 180, 10), observed(800, 0)], CUTOFF, SCHEDULED, 900, 1200
        )[0]
        == "reported_zero"
    )
    assert (
        assess(
            [observed(CUTOFF - 181, 10), observed(800, 0)], CUTOFF, SCHEDULED, 900, 1200
        )[0]
        == "no_timely_count"
    )
