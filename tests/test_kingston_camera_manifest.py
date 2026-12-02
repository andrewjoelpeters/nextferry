import hashlib
import sqlite3
from contextlib import closing
from datetime import date, datetime

import pytest

from backend.drive_on import save_replay
from backend.queue_cameras import UNAVAILABLE_FRAME
from scripts.kingston_camera_manifest import (
    apply_labels,
    capture_interval,
    export_images,
    join_fill,
    manifest,
)


def epoch(value):
    return int(datetime.fromisoformat(value).timestamp())


def test_manifest_keeps_forecast_and_outcome_images_on_separate_clocks():
    with (
        closing(sqlite3.connect(":memory:")) as history,
        closing(sqlite3.connect(":memory:")) as cameras,
    ):
        history.execute("""
            CREATE TABLE vessel_snapshots (
                departing_terminal_id, arriving_terminal_id, scheduled_departure,
                vessel_name, left_dock, collected_at, in_service, at_dock
            )
        """)
        history.executemany(
            "INSERT INTO vessel_snapshots VALUES (12, 8, ?, ?, ?, '2026-11-30T03:20:00-08:00', 1, 0)",
            [
                ("2026-11-29T10:00:00-08:00", "A", "2026-11-29T10:12:30-08:00"),
                ("2026-11-29T10:10:00-08:00", "B", "2026-11-29T10:16:00-08:00"),
                ("2026-11-29T11:00:00-08:00", "A", "2026-11-29T11:15:00-08:00"),
                ("2026-11-29T11:00:00-08:00", "B", "2026-11-29T11:16:00-08:00"),
                ("2026-11-29T11:15:00-08:00", "A", "2026-11-29T11:15:00-08:00"),
                ("2026-11-29T11:20:00-08:00", "A", "2026-11-29T11:19:00"),
                ("2026-11-30T02:59:00-08:00", "B", "2026-11-30T03:05:00-08:00"),
                ("2026-11-30T03:00:00-08:00", "A", "2026-11-30T03:09:00-08:00"),
            ],
        )
        cameras.executescript("""
            CREATE TABLE frames(digest TEXT PRIMARY KEY, jpeg BLOB);
            CREATE TABLE camera_polls(camera TEXT, received_at INTEGER, digest TEXT);
        """)
        polls = [
            ("lindvog", "09:23:59", "cached"),
            ("lindvog", "09:24:00", "cached"),
            ("lindvog", "09:29:00", "issue"),
            ("lindvog", "09:30:00", "cached"),
            ("lindvog", "09:30:01", "too_late"),
            ("lindvog", "10:14:29", "too_early"),
            ("lindvog", "10:14:30", "too_early"),
            ("lindvog", "10:15:59", "outcome"),
            ("lindvog", "10:16:00", "next_sailing"),
            ("terminal", "10:14:30", "no_blob"),
            ("barber", "09:30:00", UNAVAILABLE_FRAME),
            ("barber", "10:15:00", None),
            ("toll_booths", "10:16:00", "next_sailing"),
        ]
        cameras.executemany(
            "INSERT INTO camera_polls VALUES (?, ?, ?)",
            [
                (camera, epoch(f"2026-11-29T{stamp}-08:00"), digest)
                for camera, stamp, digest in polls
            ],
        )
        cameras.executemany(
            "INSERT INTO frames VALUES (?, X'FF')",
            [(digest,) for digest in {row[2] for row in polls} - {"no_blob", None}],
        )
        result = manifest(history, cameras, date(2026, 11, 29))

    assert result["ambiguous_observed_slots"] == 2
    first, second, last = result["departures"]
    assert (first["vessel"], second["vessel"], last["vessel"]) == ("A", "B", "B")
    assert first["issue"]["lindvog"]["digest"] == "issue"
    assert first["outcome"]["lindvog"]["digest"] == "outcome"
    assert first["issue"]["barber"] == {"state": "no_new_image"}
    assert first["outcome"]["barber"] == {"state": "no_new_image"}
    assert first["outcome"]["terminal"] == {"state": "no_new_image"}
    assert first["outcome"]["toll_booths"] == {"state": "no_poll"}
    assert result["paired_views"] == {
        "barber": 0,
        "lindvog": 1,
        "toll_booths": 0,
        "terminal": 0,
        "ferry_sign_east": 0,
        "ferry_sign_west": 0,
    }
    assert result["coverage"]["outcome"]["lindvog"] == {"review": 1, "no_poll": 2}


def test_export_writes_only_selected_images(tmp_path):
    jpeg = b"sample-binary-image"
    digest = hashlib.sha256(jpeg).hexdigest()
    report = {
        "departures": [
            {
                "issue": {"lindvog": {"state": "review", "digest": digest}},
                "outcome": {"lindvog": {"state": "no_new_image"}},
            }
        ]
    }
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE frames(digest TEXT PRIMARY KEY, jpeg BLOB)")
        db.executemany(
            "INSERT INTO frames VALUES (?, ?)", [(digest, jpeg), ("unused", b"other")]
        )
        directory = tmp_path / "review"
        export_images(db, report, directory)

    assert list(directory.iterdir()) == [directory / f"{digest}.jpg"]
    assert (directory / f"{digest}.jpg").read_bytes() == jpeg


def test_capture_minute_must_fit_the_window_and_precede_receipt():
    window = [epoch("2026-11-29T10:14:30-08:00"), epoch("2026-11-29T10:19:29-08:00")]
    receipt = epoch("2026-11-29T10:15:20-08:00")
    assert capture_interval("2026-11-29T10:14-08:00", receipt, window) is None
    assert capture_interval("2026-11-29T10:15", receipt, window) is None
    assert capture_interval("2026-11-29T10:15-07:00", receipt, window) is None
    assert capture_interval("2026-11-29T10:16-08:00", receipt, window) is None
    assert capture_interval("2026-11-29T10:15-08:00", receipt, window) == (
        epoch("2026-11-29T10:15:00-08:00"),
        receipt,
    )


def test_upstream_clear_requires_overlapping_capture_minutes():
    def stamp(clock):
        return epoch(f"2026-11-29T{clock}-08:00")

    samples = {
        "barber": {"state": "review", "digest": "a", "received_at": stamp("10:17:30")},
        "lindvog": {"state": "review", "digest": "b", "received_at": stamp("10:17:31")},
    }
    row = {
        "issue": dict.fromkeys(samples, {"state": "no_poll"}),
        "issue_window": [stamp("09:24:00"), stamp("09:30:00")],
        "outcome": samples,
        "outcome_window": [stamp("10:14:30"), stamp("10:19:30")],
    }
    report = {"departures": [row]}
    labels = {
        "barber/a": {"captured_minute": "2026-11-29T10:16-08:00", "band": "clear"},
        "lindvog/b": {"captured_minute": "2026-11-29T10:17-08:00", "band": "clear"},
    }

    apply_labels(report, labels)
    assert row["outcome_upstream"] == "unknown"
    labels["barber/a"]["captured_minute"] = labels["lindvog/b"]["captured_minute"]
    apply_labels(report, labels)
    assert row["outcome_upstream"] == "clear_in_both_views"
    labels["barber/a"]["band"] = "beyond"
    apply_labels(report, {"barber/a": labels["barber/a"]})
    assert row["outcome_upstream"] == "queue_visible"
    assert report["labeled_upstream"]["issue"] == {"unknown": 1}


def add_outlook(db, scheduled, observed, vessel, count, receipt):
    forecast = {
        "origin": 12,
        "destination": 8,
        "vessel": vessel,
        "scheduled": scheduled,
        "observed": observed,
        "availability": "reported",
        "remaining": count,
        "capacity": 100,
        "state": "observed",
    }
    save_replay(db, "outlook", observed, {"now": observed, "sailings": [forecast]})
    db.execute(
        "INSERT INTO outlook_clocks VALUES (?, ?, ?)",
        (observed, observed + 0.25, receipt),
    )


@pytest.fixture
def deck_db():
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE drive_on_replays(
                artifact, observed, payload, PRIMARY KEY(artifact, observed)
            );
            CREATE TABLE outlook_clocks(observed, generated, space_received);
        """)
        yield db


@pytest.mark.parametrize(
    ("issue_vessel", "zero_vessel", "zero_offset", "outcome"),
    [
        ("A", "A", 1000, "reported_zero"),
        ("A", "B", 1000, "assignment_conflict"),
        ("B", "A", 1000, "assignment_conflict"),
        ("A", "A", 1800, "insufficient_space_evidence"),
    ],
)
def test_join_fill_uses_the_same_cutoff_and_keeps_later_counts_out_of_inputs(
    deck_db, issue_vessel, zero_vessel, zero_offset, outcome
):
    scheduled = epoch("2026-11-29T10:00:00-08:00")
    cutoff = scheduled - 1800
    row = {
        "scheduled": scheduled,
        "cutoff": cutoff,
        "actual": scheduled,
        "vessel": "A",
        "issue_upstream": "queue_visible",
        "outcome_upstream": "clear_in_both_views",
    }
    report = {"departures": [row]}
    with closing(sqlite3.connect(":memory:")) as db:
        join_fill(report, db)
        assert not report["has_exact_outlook_tables"]
        assert report["deck_at_issue_coverage"] == {"no_recent_outlook": 1}

    for offset, vessel, remaining in (
        (-40, issue_vessel, 30),
        (zero_offset, zero_vessel, 0),
    ):
        observed = cutoff + offset
        add_outlook(deck_db, scheduled, observed, vessel, remaining, observed - 5)
    # A board generated later in the cutoff second cannot replace the deck at cutoff.
    save_replay(deck_db, "outlook", cutoff, {"now": cutoff, "sailings": []})
    deck_db.execute(
        "INSERT INTO outlook_clocks VALUES (?, ?, ?)",
        (cutoff, cutoff + 0.25, cutoff - 5),
    )
    join_fill(report, deck_db)

    assert report["has_exact_outlook_tables"]
    assert row["deck_at_issue"]["remaining"] == 30
    assert row["deck_at_issue"]["vessel"] == issue_vessel
    assert row["deck_at_issue"]["generated"] == cutoff - 39.75
    assert row["deck_outcome"] == outcome
    assert report["deck_outcomes_with_labeled_issue_queue"] == (
        {"reported_zero": 1} if outcome == "reported_zero" else {}
    )
    assert report["queue_outcomes_with_deck_and_labeled_issue_queue"] == (
        {"clear_in_both_views": 1} if issue_vessel == "A" else {}
    )


def test_first_eligible_board_rejects_a_receipt_conflict_before_lookback(deck_db):
    scheduled = epoch("2026-11-29T10:00:00-08:00")
    cutoff = scheduled - 1800
    earliest_issue = cutoff - 360
    receipt = earliest_issue - 120
    report = {
        "departures": [
            {
                "scheduled": scheduled,
                "cutoff": cutoff,
                "actual": scheduled,
                "vessel": "A",
            }
        ]
    }
    add_outlook(deck_db, scheduled, earliest_issue - 30, "A", 25, receipt)
    add_outlook(deck_db, scheduled, earliest_issue, "A", 30, receipt)
    join_fill(report, deck_db)

    assert report["deck_at_issue_coverage"] == {"conflicting_starting_receipt": 1}
    assert report["deck_outcome_coverage"] == {"no_issue_count": 1}
