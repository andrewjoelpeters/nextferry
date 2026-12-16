import sqlite3

from scripts.audit_wait_notice_outcomes import label


def test_wait_label_uses_only_the_observed_assignment_through_departure():
    with sqlite3.connect(":memory:") as db:
        db.executescript("""
            CREATE TABLE sailing_space_snapshots (
                departing_terminal_id,arriving_terminal_id,departure_time,collected_at,
                vessel_name,max_space_count,drive_up_space_count);
            CREATE TABLE sailing_events (departing_terminal_id,arriving_terminal_id,
                scheduled_departure,vessel_name,actual_departure);
        """)
        prefix = "2025-08-10T16:"

        def at(minute):
            return f"{prefix}{minute}:00-07:00"

        notice = dict(
            terminal="kingston",
            scheduled_departure=at("40"),
            post_created_at=at("35"),
            space_collected_at=at("34"),
            drive_up_spaces="67",
            max_spaces="186",
        )

        def record(minute, count, boat="Spokane"):
            db.execute(
                "INSERT INTO sailing_space_snapshots VALUES (12,8,?,?,?,?,?)",
                (at("40"), at(minute), boat, 186, count),
            )

        record("34", 67)
        db.execute(
            "INSERT INTO sailing_events VALUES (12,8,?,?,?)",
            (at("40"), "Spokane", at("40")),
        )
        assert label(db, dict(notice, drive_up_spaces="0")) == "ambiguous"
        record("41", 0)
        assert label(db, notice) == "unknown_coverage"
        record("39", 3)
        assert label(db, notice) == "observed_space"
        record("36", None)
        assert label(db, notice) == "unknown_coverage"
        record("40", 0)
        assert label(db, notice) == "later_zero"
        record("37", 2, "Walla Walla")
        assert label(db, notice) == "ambiguous"
