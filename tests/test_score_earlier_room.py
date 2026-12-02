from contextlib import closing
from datetime import date, datetime

import pytest

from backend.database import get_connection, init_db
from backend.drive_on import VERSION, forecast_with_evidence, save_replay
from scripts.score_earlier_room import earlier_room, previous_at, read_model, score


def epoch(value):
    return int(datetime.fromisoformat(value).timestamp())


def room_issue(scheduled, issue, *, origin=8, destination=12, departure=None):
    departure = scheduled if departure is None else departure
    points = [(issue - 600, 150), (issue - 300, 148), (issue, 146)]
    state, fill, evidence = forecast_with_evidence(points, issue, departure)
    return dict(
        origin=origin,
        destination=destination,
        scheduled=scheduled,
        observed=issue,
        departure=departure,
        remaining=146,
        capacity=186,
        vessel="Spokane",
        state=state,
        fill=fill,
        availability="reported",
        version=VERSION,
        points=points,
        evidence=evidence,
    )


def test_extension_requires_the_complete_saved_trace_and_live_departure():
    scheduled = 5000
    issue = scheduled - 1000
    row = room_issue(scheduled, issue)
    assert earlier_room(row, issue) == "new_room"
    assert earlier_room(dict(row, evidence=None), issue) == "incomplete_trace"
    assert (
        earlier_room(dict(row, evidence={"reason": "insufficient_history"}), issue)
        == "no_extension"
    )
    assert (
        earlier_room(dict(row, points=row["points"][1:]), issue) == "incomplete_trace"
    )
    assert earlier_room(row, issue + 1) == "incomplete_trace"
    delayed = room_issue(scheduled, issue, departure=scheduled + 600)
    assert earlier_room(delayed, issue) == "no_extension"


def test_previous_slot_never_uses_a_future_report_or_an_older_valid_fallback():
    issue = 7200
    older = dict(room_issue(3600, 3600), observed=7000)
    nearer = dict(room_issue(5400, 5500), observed=7300)
    samples = {
        (8, 12, 3600): {7000: [older]},
        (8, 12, 5400): {
            7100: [dict(nearer, availability="reassigned", observed=7100)],
            7300: [nearer],
        },
        (8, 12, 6600): {7300: [nearer]},
    }
    assert previous_at(samples, [3600, 5400, 6600], (8, 12), issue) == "unknown"
    assert previous_at(samples, [3600, 5400, 6600], (8, 12), 7300) == "positive"


def test_saved_outlook_comparison_preserves_published_room_and_detects_zero(
    tmp_path, monkeypatch
):
    day = date(2026, 12, 1)
    scheduled = epoch("2026-12-01T10:00:00-08:00")
    issue = scheduled - 17 * 60
    early = room_issue(scheduled, issue)
    published = room_issue(
        scheduled, issue, origin=12, destination=8, departure=scheduled - 180
    )
    assert published["state"] == "space"
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "ferry.db")
    init_db()
    with closing(get_connection()) as db:
        empty = score(db, day, {})
        assert set(empty) == {"all", "3-7", "7-3", "8-12", "12-8"}
        assert all(
            values["eligible"] == values["guarded_policy_calls"] == 0
            for values in empty.values()
        )
        save_replay(
            db, "outlook", issue, {"now": issue, "sailings": [early, published]}
        )
        after_cutoff = scheduled - 14 * 60
        save_replay(db, "outlook", after_cutoff, {"now": after_cutoff, "sailings": []})
        zero = scheduled - 60
        save_replay(
            db,
            "outlook",
            zero,
            {"now": zero, "sailings": [dict(early, remaining=0, state="full")]},
        )
        db.execute(
            """INSERT INTO sailing_events
               (vessel_id,vessel_name,departing_terminal_id,arriving_terminal_id,scheduled_departure,
                actual_departure,delay_minutes,day_of_week,hour_of_day)
               VALUES (30,'Spokane',8,12,'2026-12-01T10:00:00-08:00','2026-12-01T10:04:00-08:00',4,1,10)"""
        )
        counts = {(): (0, 1000)}
        result = score(db, day, counts)["all"]
        assert result["published_calls"] == 1
        assert result["unguarded_additions_calls"] == 1
        assert result["guarded_additions_calls"] == 1
        assert result["guarded_additions_later_zero"] == 1
        assert result["guarded_additions_resolved"] == 1
        assert result["guarded_policy_calls"] == 2
        assert result["guarded_policy_later_zero"] == 1

        later_before_cutoff = scheduled - 16 * 60
        save_replay(
            db,
            "outlook",
            later_before_cutoff,
            {"now": later_before_cutoff, "sailings": [published]},
        )
        revised = score(db, day, counts)["all"]
        assert revised["guarded_additions_calls"] == 0
        assert revised["no_eligible_published_row"] == 1


def test_frozen_model_date_and_training_count():
    assert read_model(date(2026, 1, 5))[()][1] == 3156
    with pytest.raises(ValueError, match="Unsupported earlier-room model"):
        read_model(date(2025, 12, 31))
