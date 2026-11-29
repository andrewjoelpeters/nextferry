import sqlite3

from backend import queue_cameras as cams


def test_poll_history_keeps_missing_and_repeated_images(tmp_path, monkeypatch):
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
    from types import SimpleNamespace

    free = 1
    monkeypatch.setattr(cams.shutil, "disk_usage", lambda _: SimpleNamespace(free=free))
    monkeypatch.setattr(cams, "fetch_frame", lambda _: b"frame")
    path = tmp_path / "archive.db"
    cams.archive_cameras(path)
    assert not path.exists()
    free = cams.MIN_FREE_BYTES * 2
    cams.archive_cameras(path)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM camera_polls").fetchone() == (4,)


def test_official_outage_image_does_not_count_as_a_road_observation(
    tmp_path, monkeypatch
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
        ).fetchone() == (4, 0)
        assert db.execute("SELECT count(*) FROM frames").fetchone() == (0,)
