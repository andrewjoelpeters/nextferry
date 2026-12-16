from datetime import datetime, timedelta

from backend import database
from backend.drive_on import record_outlook, save_replay
from backend.replay import PT
from backend.timetable_coverage import coverage


def test_coverage_respects_schedule_revision_and_whole_outlook_at_cutoff(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(database, "get_db_path", lambda: tmp_path / "collector.db")
    database.init_db()
    day = datetime(2026, 10, 31, 3, tzinfo=PT)
    start, end = int(day.timestamp()), int((day + timedelta(days=1)).timestamp())
    trip = dict(origin=7, destination=3, scheduled=start + 3600, vessel="Tacoma")
    other = dict(trip, scheduled=start + 5400)
    removed = dict(trip, scheduled=start + 7200)
    with database.get_connection() as db:

        def timetable(t, rows):
            save_replay(db, "timetable", t, {"days": {day.date().isoformat(): rows}})

        timetable(start - 3600, [trip, other, removed])
        timetable(start + 3000, [dict(trip, vessel="Spokane"), other])

        def publish(t, rows):
            save_replay(db, "outlook", t, {"sailings": rows})
            record_outlook(
                db,
                [
                    dict(
                        row,
                        observed=t,
                        departure=row["scheduled"],
                        remaining=8,
                        capacity=100,
                        version="test",
                        state="space",
                        availability="reported",
                        fill=None,
                    )
                    for row in rows
                ],
            )

        publish(start + 2700, [trip])
        publish(start + 3290, [dict(trip, vessel="Spokane")])
        publish(start + 3300, [])
        results = coverage(db, start, end)
    assert results[15]["timetable_issued"] == 1
    assert results[5]["timetable_slots"] == 2
    assert results[5]["timetable_no_recent_row"] == 1
    assert results[5]["timetable_no_recent_publication"] == 1
    assert results[5]["timetable_issued"] == 0
    assert results[5]["timetable_possible_direction_minutes"] == 4 * 1500
    assert 0 < results[5]["timetable_direction_minutes"] <= 1500
