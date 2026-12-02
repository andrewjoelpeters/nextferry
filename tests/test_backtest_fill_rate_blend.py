import sqlite3
from datetime import UTC, datetime

import pytest

from backend.drive_on_evaluation import score
from scripts.backtest_fill_rate_blend import apply, errors, fit, short_points, summarize


def forecast(readings):
    return ((12, 8, 9000, "Spokane"), 7000, 7600, 7300, 7400, 9000, readings)


def test_short_rate_preserves_the_current_window_after_a_count_increase():
    case = forecast([(6100, 110), (6500, 80), (6600, 85), (7000, 25)])
    assert short_points(case) == {10: 7600, 15: 7600, 20: 7600}


def test_blend_limits_large_changes_and_can_avoid_new_late_points():
    case = forecast([(6300, 125), (6600, 65), (7000, 25)])
    short = short_points(case)
    assert apply(case, short, None) == case[2]
    assert apply(case, short, (15, 0.5, 5, False)) < case[2]
    assert apply(case, {15: 7000}, (15, 1, 2, True)) == 7480
    assert apply(case, {15: 8900}, (15, 1, 5, True)) == case[2]
    report = summarize([(case, short)], (15, 1, 5, True))
    assert report["avoided_late"] == 1
    assert report["introduced_late"] == 0
    assert errors(case, case[4]) == (0, 0)


def test_training_keeps_baseline_on_equal_interval_loss():
    case = forecast([(6300, 60), (6600, 40), (7000, 10)])
    assert fit([(case, dict.fromkeys((10, 15, 20), case[2]))]) is None


def timestamp(value):
    return datetime.fromtimestamp(value, UTC).isoformat()


def archived_cases(readings, *, extra_events=()):
    with sqlite3.connect(":memory:") as db:
        db.executescript("""
            CREATE TABLE sailing_events (
                departing_terminal_id, arriving_terminal_id, scheduled_departure,
                vessel_name, actual_departure
            );
            CREATE TABLE sailing_space_snapshots (
                departing_terminal_id, arriving_terminal_id, departure_time,
                vessel_name, collected_at, drive_up_space_count, max_space_count
            );
        """)
        db.execute(
            "INSERT INTO sailing_events VALUES (12, 8, ?, 'Spokane', ?)",
            (timestamp(2000), timestamp(1880)),
        )
        db.executemany(
            "INSERT INTO sailing_events VALUES (?, ?, ?, ?, ?)", extra_events
        )
        db.executemany(
            "INSERT INTO sailing_space_snapshots VALUES (12, 8, ?, 'Spokane', ?, ?, 60)",
            (
                (timestamp(scheduled), timestamp(stamp), count)
                for scheduled, stamp, count in readings
            ),
        )
        cases = []
        score(db, 5, source="archive", fill_rate_cases=cases)
    return cases


@pytest.mark.parametrize(
    ("zero", "eligible"), [(1700, False), (1701, True), (1880, False)]
)
def test_fill_rate_case_requires_zero_strictly_after_cutoff_and_before_departure(
    zero, eligible
):
    assert (
        bool(
            archived_cases(
                [(2000, 1100, 60), (2000, 1400, 40), (2000, 1690, 10), (2000, zero, 0)]
            )
        )
        is eligible
    )


@pytest.mark.parametrize(
    "barrier", [(2000, 1610, None), (2200, 1610, 45), (2200, 1750, 45)]
)
def test_withheld_count_or_known_slot_omission_breaks_trend_or_bracket(barrier):
    eligible = [
        (2000, 1020, 30),
        (2000, 1320, 20),
        (2000, 1620, 10),
        (2000, 1690, 6),
        (2000, 1800, 0),
    ]
    assert len(archived_cases(eligible)) == 1
    assert not archived_cases([*eligible, barrier])


@pytest.mark.parametrize("actual", [None, "1970-01-01T00:30:00"])
def test_competing_indexed_owner_can_veto_without_a_trusted_departure(actual):
    readings = [(2000, 1100, 60), (2000, 1400, 40), (2000, 1690, 10), (2000, 1800, 0)]
    assert not archived_cases(
        readings, extra_events=[(12, 8, timestamp(2000), "Other", actual)]
    )


def test_same_vessel_clock_on_another_route_makes_fill_outcome_ambiguous():
    readings = [(2000, 1100, 60), (2000, 1400, 40), (2000, 1690, 10), (2000, 1800, 0)]
    assert archived_cases(readings)
    assert not archived_cases(
        readings, extra_events=[(1, 10, timestamp(2100), "Spokane", timestamp(1880))]
    )
