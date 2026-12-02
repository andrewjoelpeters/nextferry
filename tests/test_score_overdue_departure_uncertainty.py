import sqlite3
from contextlib import closing

from scripts.score_overdue_departure_uncertainty import archive_exposure, tally


def decision(expected):
    return dict(
        minute=70,
        board=[
            dict(vessel="A", scheduled=0, state="docked", estimate=70),
            dict(vessel="B", scheduled=65, state="inbound", estimate=84),
        ],
        expected=expected,
    )


def test_same_public_issue_can_support_opposite_orders():
    independent = tally(decision(dict(A=160, B=80)), 60)
    shared = tally(decision(dict(A=160, B=175)), 60)
    assert independent["withheld"] == shared["withheld"] == 1
    assert independent["alternate_repairs_identity"] == 1
    assert shared["alternate_breaks_identity"] == 1
    assert shared["alternate_over_ten_early"] == 1


def test_rule_requires_overdue_imminent_docked_forecast():
    row = decision(dict(A=76, B=85))
    counts = tally(row, 60)
    assert counts["withheld_correct_next_within_ten"] == 1
    assert tally(row, 120)["withheld"] == 0
    row["board"][0]["estimate"] = 74
    assert tally(row, 60)["withheld"] == 0
    row["board"][0].update(estimate=70, state="inbound")
    assert tally(row, 60)["withheld"] == 0


def test_archive_exposure_counts_assignments_once_and_keeps_contradictory_clocks():
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE vessel_snapshots (
                departing_terminal_id, arriving_terminal_id, vessel_name,
                scheduled_departure, collected_at, at_dock, in_service
            );
            CREATE TABLE sailing_events (
                departing_terminal_id, arriving_terminal_id, vessel_name,
                scheduled_departure, actual_departure
            );
            INSERT INTO vessel_snapshots VALUES
                (7,3,'A','2025-12-01T09:00:00-08:00','2025-12-01T09:45:00-08:00',1,1),
                (7,3,'A','2025-12-01T09:00:00-08:00','2025-12-01T10:10:00-08:00',1,1),
                (7,3,'B','2025-12-01T09:00:00-08:00','2025-12-01T11:30:00-08:00',1,1),
                (7,3,'C','2025-12-01T09:00:00','2025-12-01T11:40:00',1,1);
            INSERT INTO sailing_events VALUES
                (7,3,'A','2025-12-01T09:00:00-08:00','2025-12-01T09:55:00-08:00');
        """)
        first, second, third = archive_exposure(db)
    assert first["assigned_docked_trips"] == 2
    assert first["departure_clock_within_next_ten_minutes"] == 1
    assert second["departure_clock_at_or_before_dock_poll"] == 1
    assert third["assigned_docked_trips"] == third["no_unique_departure_clock"] == 1


def test_archive_exposure_preserves_fractional_and_ambiguous_evidence():
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE vessel_snapshots (
                departing_terminal_id, arriving_terminal_id, vessel_name,
                scheduled_departure, collected_at, at_dock, in_service
            );
            CREATE TABLE sailing_events (
                departing_terminal_id, arriving_terminal_id, vessel_name,
                scheduled_departure, actual_departure
            );
        """)
        db.executemany(
            "INSERT INTO vessel_snapshots VALUES(7,3,?,?,?,1,1)",
            [
                (name, "2025-12-01T09:00:00-08:00", "2025-12-01T10:00:00.100-08:00")
                for name in "ABCD"
            ],
        )
        db.executemany(
            "INSERT INTO sailing_events VALUES(7,3,?,?,?)",
            [
                (name, "2025-12-01T09:00:00-08:00", "2025-12-01T10:00:00.500-08:00")
                for name in "ABCD"
            ]
            + [
                ("B", "2025-12-01T09:00:00-08:00", "2025-12-01T10:00:00.800-08:00"),
                ("C", "2025-12-01T09:00:00", "2025-12-01T10:00:00.500-08:00"),
                ("D", "2025-12-01T09:00:00-08:00", None),
            ],
        )
        sixty = archive_exposure(db)[1]
    assert sixty["assigned_docked_trips"] == 4
    assert sixty["departure_clock_within_next_ten_minutes"] == 1
    assert sixty["no_unique_departure_clock"] == 3
