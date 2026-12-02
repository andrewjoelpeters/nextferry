import sqlite3
from contextlib import closing
from datetime import datetime

import pytest

from backend.drive_on_evaluation import score
from backend.replay import PT
from scripts.score_fill_risk_shadow import observed_fill


@pytest.mark.parametrize(
    "interruption,final_count,clock_label",
    [
        ("none", 3, "open"),
        ("omitted", 3, "unknown"),
        ("withheld", 3, "unknown"),
        ("invalid", 3, "unknown"),
        ("omitted", 0, "full_without_bracket"),
        ("withheld", 0, "full_without_bracket"),
        ("invalid_capacity", 0, "full_without_bracket"),
        ("invalid_capacity", 3, "unknown"),
        ("different_deck", 0, "unknown"),
    ],
)
def test_fill_outcomes_require_continuity_on_the_same_deck(
    interruption, final_count, clock_label
):
    def iso(stamp):
        return datetime.fromtimestamp(stamp, PT).isoformat()

    scheduled = int(datetime(2026, 1, 3, 13, tzinfo=PT).timestamp())
    issue = scheduled - 900
    base = dict(
        origin=3,
        destination=7,
        vessel="Tacoma",
        scheduled=scheduled,
        departure=scheduled,
        state="filling" if final_count == 0 else "space",
        availability="reported",
        remaining=10,
        capacity=100,
        fill=scheduled - 120 if final_count == 0 else None,
    )
    between = dict(base, remaining=9)
    if interruption == "withheld":
        between = dict(between, remaining=None, availability="withheld")
    elif interruption == "invalid":
        between = dict(between, remaining=105)
    elif interruption == "invalid_capacity":
        between = dict(between, remaining=0, capacity=0)
    elif interruption == "different_deck":
        between = dict(between, remaining=0, capacity=150)

    outlooks = {
        issue: [base],
        issue + 150: [] if interruption == "omitted" else [between],
        issue + 300: [dict(base, remaining=8)],
        issue + 600: [dict(base, remaining=5)],
        issue + 900: [dict(base, remaining=final_count)],
    }
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("""
            CREATE TABLE sailing_events (
                departing_terminal_id, arriving_terminal_id, scheduled_departure,
                vessel_name, actual_departure
            )
        """)
        db.execute(
            "INSERT INTO sailing_events VALUES (3,7,?,'Tacoma',?)",
            (iso(scheduled), iso(scheduled + 20)),
        )
        report = score(db, outlooks=outlooks)

    assert report["issued_fraction"] == 1
    assert report["departure_samples"] == 1
    assert report["observed_space"] == (clock_label == "open")
    assert report["observed_full"] == (clock_label == "full_without_bracket")
    assert report["unresolved"] == (clock_label == "unknown")
    assert report["fill_time_bracketed"] == 0
    assert (
        observed_fill(outlooks, sorted(outlooks), issue, scheduled + 20, "Tacoma", 100)
        is {"open": False, "full_without_bracket": True, "unknown": None}[clock_label]
    )


def test_archive_reconstruction_resets_the_trend_after_an_invalid_reading():
    scheduled = int(datetime(2026, 1, 3, 13, tzinfo=PT).timestamp())
    issue = scheduled - 900

    def iso(stamp):
        return datetime.fromtimestamp(stamp, PT).isoformat()

    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE sailing_events (
                departing_terminal_id, arriving_terminal_id, scheduled_departure,
                vessel_name, actual_departure
            );
            CREATE TABLE sailing_space_snapshots (
                departing_terminal_id, arriving_terminal_id, departure_time, vessel_name,
                collected_at, drive_up_space_count, max_space_count
            );
        """)
        db.execute(
            "INSERT INTO sailing_events VALUES (3,7,?,'Tacoma',?)",
            (iso(scheduled), iso(scheduled + 20)),
        )
        db.executemany(
            "INSERT INTO sailing_space_snapshots VALUES (3,7,?,'Tacoma',?,?,100)",
            [
                (iso(scheduled), iso(issue + offset), count)
                for offset, count in [(-600, 30), (-300, 20), (-90, 101), (0, 10)]
            ],
        )
        report = score(db, source="archive")
    assert report["abstained"] == 1
    assert report["fill_time_issued"] == 0
