import sqlite3
from datetime import UTC, datetime

from backend.drive_on_evaluation import score
from scripts.backtest_fill_windows import horizon, measure


def test_window_can_overlap_without_capturing_the_observed_fill_interval():
    case = ((12, 8, 2000, "Spokane"), 1000, 1010, 1100, 1200)
    covered = measure([case], (-60, 190))
    assert covered["entire_bracket"] == covered["intersects_bracket"] == 1
    assert covered["median_width_minutes"] == 3.33

    partial = measure([case], (-60, 100))
    assert partial["intersects_bracket"] == 1
    assert partial["entire_bracket"] == 0

    early = measure([case], (-60, 90))
    assert early["entirely_early"] == 1
    assert early["intersects_bracket"] == 0


def test_adaptive_window_uses_information_available_at_issue():
    reported_now = ((12, 8, 2000, "Spokane"), 1000, 1000, 1100, 1200)
    future = ((12, 8, 2000, "Spokane"), 1000, 1600, 1650, 1700)
    assert horizon(reported_now) == 0
    assert horizon(future) == 2
    stats = measure([reported_now, future], (-100, 50), {0: (-100, 200)})
    assert stats["entire_bracket"] == 1
    assert stats["entirely_early"] == 1
    assert measure([], (-60, 60))["median_width_minutes"] is None


def test_training_cannot_use_departure_receipts_after_freeze():
    db = sqlite3.connect(":memory:")
    db.executescript("""
        CREATE TABLE sailing_space_snapshots (
            departing_terminal_id, arriving_terminal_id, departure_time, vessel_name,
            collected_at, drive_up_space_count, max_space_count
        );
        CREATE TABLE sailing_events (
            departing_terminal_id, arriving_terminal_id, scheduled_departure,
            vessel_name, actual_departure
        );
        CREATE TABLE vessel_snapshots (
            departing_terminal_id, arriving_terminal_id, scheduled_departure,
            vessel_name, left_dock, collected_at, in_service, at_dock
        );
    """)

    def stamp(seconds):
        return datetime.fromtimestamp(seconds, UTC).isoformat()

    sailing = (12, 8, stamp(2000), "Spokane")
    actual = stamp(1950)
    db.executemany(
        "INSERT INTO sailing_space_snapshots VALUES (?, ?, ?, ?, ?, ?, 100)",
        [
            (*sailing, stamp(t), n)
            for t, n in ((1100, 20), (1400, 10), (1700, 5), (1820, 0))
        ],
    )
    db.execute("INSERT INTO sailing_events VALUES (?, ?, ?, ?, ?)", (*sailing, actual))
    db.execute(
        "INSERT INTO vessel_snapshots VALUES (?, ?, ?, ?, ?, ?, 1, 0)",
        (*sailing, actual, stamp(2010)),
    )
    assert score(db, 5, source="archive")["fill_time_bracketed"] == 1
    assert (
        score(db, 5, source="archive", archive_received_before=2010)[
            "fill_time_bracketed"
        ]
        == 0
    )
    db.execute(
        "INSERT INTO vessel_snapshots VALUES (?, ?, ?, ?, ?, ?, 1, 0)",
        (*sailing, actual, stamp(2009)),
    )
    db.execute(
        "INSERT INTO vessel_snapshots VALUES (?, ?, ?, ?, ?, ?, 1, 0)",
        (*sailing, stamp(1960), stamp(2011)),
    )
    cases = []
    stats = score(
        db, 5, source="archive", archive_received_before=2010, fill_cases=cases
    )
    assert stats["fill_time_bracketed"] == 1
    assert cases[0][-2:] == (1700, 1820)
    assert (
        score(db, 5, source="archive", archive_received_before=2012)[
            "fill_time_bracketed"
        ]
        == 0
    )
