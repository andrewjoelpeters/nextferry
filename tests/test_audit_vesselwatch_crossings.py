import sqlite3
from contextlib import closing
from datetime import datetime

from backend.replay import PT
from scripts.audit_vesselwatch_crossings import audit, export_minutes, near_one_terminal


def test_export_minutes_cross_midnight_and_keep_both_possible_folds():
    scheduled = datetime(2025, 11, 25, 23, 55)
    assert export_minutes(scheduled, "00:25") == {
        datetime(2025, 11, 26, 0, 25, tzinfo=PT).timestamp()
    }
    assert len(export_minutes(datetime(2025, 11, 2, 0, 50), "01:20")) == 2


def test_audit_keeps_motion_and_live_assignment_as_separate_evidence(tmp_path):
    start = datetime(2025, 11, 25, 21, 30, tzinfo=PT)
    scheduled = start.replace(minute=40)
    actual = scheduled.replace(hour=22, minute=18)
    watch = tmp_path / "watch.csv"
    watch.write_text(
        "Vessel,Departing,Arriving,Scheduled Depart,Actual Depart,Date\nSpokane,Kingston,Edmonds,21:40,22:18,11/25/2025\n"
    )
    motion = actual.timestamp()
    crossing = [
        (motion, 12),
        (motion + 60, None),
        (motion + 420, None),
        (motion + 600, None),
        (motion + 720, 8),
    ]
    near_kingston = [(motion + step, 12) for step in range(-60, 781, 60)]
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE sailing_events (departing_terminal_id, arriving_terminal_id,
                scheduled_departure, vessel_name, actual_departure);
            CREATE TABLE vessel_snapshots (departing_terminal_id, arriving_terminal_id,
                scheduled_departure, vessel_name, collected_at, in_service, at_dock);
        """)
        db.execute(
            "INSERT INTO vessel_snapshots VALUES (12,8,?,'Puyallup',?,1,1)",
            (scheduled.isoformat(), actual.replace(minute=13).isoformat()),
        )
        tracks = {"SPOKANE": crossing, "PUYALLUP": near_kingston}
        result = audit(
            db, [watch], tracks, "Spokane", start, start.replace(hour=23), "Puyallup"
        )
        for name, schedule_clock, actual_clock in (
            ("Spokane", scheduled.replace(tzinfo=None).isoformat(), actual.isoformat()),
            ("Spokane", scheduled.isoformat(), actual.replace(tzinfo=None).isoformat()),
            (None, scheduled.isoformat(), actual.isoformat()),
        ):
            db.execute(
                "INSERT INTO sailing_events VALUES (12,8,?,?,?)",
                (schedule_clock, name, actual_clock),
            )
            ambiguous = audit(
                db, [watch], tracks, "Spokane", start, start.replace(hour=23)
            )
            assert ambiguous["counts"]["indexed_unresolved_slot"] == 1
            assert ambiguous["counts"]["no_indexed_row"] == 0
            assert ambiguous["counts"]["missing_index_with_unique_crossing"] == 0
            db.execute("DELETE FROM sailing_events")

        watch.write_text(
            watch.read_text() + "Spokane,Kingston,Edmonds,21:29,22:18,11/25/2025\n"
        )
        competing = audit(db, [watch], tracks, "Spokane", start, start.replace(hour=23))
        assert competing["counts"]["export_rows"] == 1
        assert competing["counts"]["shared_crossing"] == 1
        assert competing["counts"]["unique_crossing"] == 0

        watch.write_text(
            "Vessel,Departing,Arriving,Scheduled Depart,Actual Depart,Date\n"
            "Spokane,Kingston,Edmonds,01:30,02:20,11/02/2025\n"
            "Spokane,Kingston,Edmonds,02:15,02:20,11/02/2025\n"
        )
        autumn = datetime(2025, 11, 2, 0, 30, tzinfo=PT)
        new_motion = autumn.replace(hour=2, minute=20).timestamp()
        autumn_track = {
            "SPOKANE": [(new_motion + t - motion, area) for t, area in crossing]
        }
        repeated_hour = audit(
            db, [watch], autumn_track, "Spokane", autumn, autumn.replace(hour=4)
        )
        assert repeated_hour["excluded_exports"]["ambiguous_scheduled_clock"] == 1
        assert repeated_hour["counts"]["export_rows"] == 1
        assert repeated_hour["counts"]["shared_crossing"] == 1
        assert repeated_hour["counts"]["unique_crossing"] == 0

    assert result["counts"]["missing_index_with_unique_crossing"] == 1
    assert result["counts"]["different_docked_vessel"] == 1
    [record] = result["rows"]
    assert record["other_vessel_near_terminal_during_crossing"] == 12
    assert "Puyallup" in record["docked_reports_before_export_minute"]
    assert (
        near_one_terminal(near_kingston[:2] + near_kingston[-2:], motion, motion + 720)
        is None
    )
