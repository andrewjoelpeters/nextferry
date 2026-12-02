import hashlib
import sqlite3
from contextlib import closing
from datetime import date, datetime

from backend.queue_cameras import UNAVAILABLE_FRAME
from scripts.kingston_camera_manifest import export_images, manifest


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
