import sqlite3
from types import SimpleNamespace

import pytest

from backend import queue_cameras as cams


@pytest.fixture
def available_camera_disk(monkeypatch):
    monkeypatch.setattr(
        cams.shutil, "disk_usage", lambda _: SimpleNamespace(free=cams.MIN_FREE_BYTES)
    )


def test_poll_history_keeps_missing_and_repeated_images(
    tmp_path, monkeypatch, available_camera_disk
):
    path = tmp_path / "camera.db"
    now = 10000
    monkeypatch.setattr(cams.time, "time", lambda: now)
    monkeypatch.setattr(cams, "CAMERAS", {"road": "road", "dock": "dock"})

    def fetch(camera):
        if camera == "dock":
            raise ValueError("unavailable")
        return b"image"

    monkeypatch.setattr(cams, "fetch_frame", fetch)
    cams.archive_cameras(path)
    now += 300
    cams.archive_cameras(path)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM frames").fetchone() == (1,)
        assert db.execute(
            "SELECT count(*),count(digest) FROM camera_polls"
        ).fetchone() == (4, 2)
        now += cams.RETENTION_SECONDS + 1
        monkeypatch.setattr(cams, "fetch_frame", lambda camera: b"new")
        cams.archive_cameras(path)
        assert db.execute("SELECT jpeg FROM frames").fetchall() == [(b"new",)]
        assert db.execute("SELECT count(*) FROM camera_polls").fetchone() == (2,)


def test_disk_reserve_suspends_collection_and_recovers(tmp_path, monkeypatch):
    free = 1
    monkeypatch.setattr(cams.shutil, "disk_usage", lambda _: SimpleNamespace(free=free))
    monkeypatch.setattr(cams, "fetch_frame", lambda _: b"frame")
    path = tmp_path / "archive.db"
    cams.archive_cameras(path)
    assert not path.exists()
    free = cams.MIN_FREE_BYTES * 2
    cams.archive_cameras(path)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM camera_polls").fetchone() == (6,)


def test_official_outage_image_does_not_count_as_a_road_observation(
    tmp_path, monkeypatch, available_camera_disk
):
    import hashlib

    monkeypatch.setattr(cams, "fetch_frame", lambda _: b"test outage card")
    monkeypatch.setattr(
        cams, "UNAVAILABLE_FRAME", hashlib.sha256(b"test outage card").hexdigest()
    )
    path = tmp_path / "archive.db"
    cams.archive_cameras(path)
    with sqlite3.connect(path) as db:
        assert db.execute(
            "SELECT count(*),count(digest) FROM camera_polls"
        ).fetchone() == (6, 0)
        assert db.execute("SELECT count(*) FROM frames").fetchone() == (0,)


def test_contact_sheet_distinguishes_receipt_from_departure_minute():
    from datetime import UTC, datetime

    from scripts.review_queue_frames import contact_sheet

    with sqlite3.connect(":memory:") as db:
        db.executescript("""
            CREATE TABLE frames(digest,jpeg);
            CREATE TABLE camera_polls(camera,received_at,digest);
            INSERT INTO frames VALUES('one',x'0102');
            INSERT INTO camera_polls VALUES
              ('terminal',599,'one'),('terminal',600,'one'),('terminal',659,'one'),
              ('terminal',660,NULL),('terminal',960,'one');
        """)
        sheet = contact_sheet(db, datetime.fromtimestamp(600, UTC))
    assert "Dec 31, 1969 04:09:59 PM PST" in sheet
    assert sheet.count("data:image/jpeg") == 1
    assert sheet.count("Repeat of an earlier image") == 2
    assert sheet.count("before departure minute") == 1
    assert sheet.count("during departure minute") == 2
    assert sheet.count("after departure minute") == 1
    assert sheet.count("Camera unavailable") == 1
    assert sheet.count("No polls within this window") == 5


def test_sign_camera_endpoints_use_their_published_paths(
    tmp_path, monkeypatch, available_camera_disk
):
    from io import BytesIO

    seen = []

    def fetch(url, *, timeout):
        seen.append(url)
        return BytesIO(b"\xff\xd8" + url.encode() + b"\xff\xd9")

    monkeypatch.setattr(cams, "urlopen", fetch)
    path = tmp_path / "archive.db"
    cams.archive_cameras(path)
    assert "https://images.wsdot.wa.gov/wsf/kingston/fse/fse.jpg" in seen
    assert "https://images.wsdot.wa.gov/wsf/kingston/fsw/fsw.jpg" in seen
    with sqlite3.connect(path) as db:
        assert db.execute(
            "SELECT camera,count(digest) FROM camera_polls WHERE camera LIKE 'ferry_sign_%' GROUP BY camera ORDER BY camera"
        ).fetchall() == [
            ("ferry_sign_east", 1),
            ("ferry_sign_west", 1),
        ]


def test_receipts_show_both_sides_of_pacific_fall_back():
    from datetime import datetime

    from scripts.review_queue_frames import contact_sheet

    departure = datetime.fromisoformat("2026-11-01T01:01:00-08:00")
    start = int(departure.timestamp())
    with sqlite3.connect(":memory:") as db:
        db.executescript(
            "CREATE TABLE frames(digest,jpeg); CREATE TABLE camera_polls(camera,received_at,digest);"
        )
        db.executemany(
            "INSERT INTO camera_polls VALUES ('terminal',?,NULL)",
            [(start - 120,), (start + 60,)],
        )
        sheet = contact_sheet(db, departure)
    assert "Nov 01, 2026 01:59:00 AM PDT · before" in sheet
    assert "Nov 01, 2026 01:02:00 AM PST · after" in sheet
