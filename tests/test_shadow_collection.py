import sqlite3
from contextlib import closing
from datetime import UTC, datetime

import pytest

from backend import collector, database
from backend.dock_arrival_shadow import DockArrivalShadow
from backend.drive_on import save_replay
from scripts.check_shadow_collection import audit

BASE = 1796230000


def save(clock, space, *, simulated=False, source="collector", dock_enabled=True):
    dock = DockArrivalShadow() if dock_enabled else None
    if dock:
        dock.observe([], clock - 3)
    outlook = {
        "now": int(clock),
        "generated_at": datetime.fromtimestamp(clock, UTC).isoformat(),
        "sailings": [],
    }
    collector.archive_prediction_issue(
        outlook,
        ([], clock - 3, space, clock),
        dock_arrival=dock,
        simulated=simulated,
        source=source,
    )


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "get_db_path", lambda: tmp_path / "collector.db")
    database.init_db()
    with closing(database.get_connection()) as conn:
        yield conn


def test_no_comparisons_can_still_have_verified_collection(db):
    save(BASE + 0.1, BASE - 2)
    save(BASE + 1.2, None)
    save(BASE + 2.2, BASE - 300)
    report = audit(db, BASE, "collector")
    assert report["ready"]
    assert report["counts"] == {
        "archived_issues": 3,
        "fill_completed": 1,
        "fill_missing_space_receipt": 1,
        "dock_monitored": 3,
        "fill_stale_space_receipt": 1,
        "fill_timing_comparisons": 0,
        "dock_with_comparison": 0,
    }
    assert not audit(db, BASE + 1, "collector")["ready"]


def test_failed_writer_explicitly_disagrees_with_dock_success(db, monkeypatch):
    def fail(*_):
        raise RuntimeError("simulated write error")

    monkeypatch.setattr(collector, "record_delay_fill", fail)
    save(BASE, BASE - 1)
    report = audit(db, BASE, "collector")
    assert not report["ready"]
    assert (
        report["counts"]["fill_write_failed"] == report["counts"]["dock_monitored"] == 1
    )


def test_replay_is_filtered_and_simulated_replacement_clears_evidence(db):
    save(BASE + 0.1, BASE - 2, source="replay")
    assert audit(db, BASE, "replay")["ready"]
    assert audit(db, BASE, "collector")["counts"] == {"other_source": 1}
    assert not audit(db, BASE + 0.2, "replay")["ready"]

    save(BASE + 0.4, BASE - 2, simulated=True)
    assert audit(db, BASE, "collector")["counts"] == {
        "archived_issues": 1,
        "unverified_issue": 1,
    }


def test_missing_or_replaced_evidence_is_visible(db):
    save(BASE + 0.2, BASE - 2, dock_enabled=False)
    assert audit(db, BASE, "collector")["counts"]["dock_missing"] == 1
    save(BASE + 0.4, BASE - 2)
    save_replay(
        db,
        "outlook",
        BASE,
        {
            "now": BASE,
            "generated_at": datetime.fromtimestamp(BASE + 0.6, UTC).isoformat(),
            "sailings": [],
        },
    )
    assert audit(db, BASE, "collector")["counts"]["unverified_issue"] == 1


def test_older_exports_report_absent_tracking():
    with sqlite3.connect(":memory:") as db:
        assert audit(db, BASE, "collector") == {
            "ready": False,
            "tracking_available": False,
            "counts": {},
        }


@pytest.mark.parametrize(
    ("payload", "ready"),
    [
        ("garbled", False),
        ("{}", False),
        ('[{"version":"bogus"}]', False),
        ("[ ]", True),
    ],
)
def test_dock_payload_requires_a_valid_list(db, payload, ready):
    save(BASE, BASE - 1)
    db.execute("UPDATE dock_arrival_shadow SET payload=?", (payload,))
    report = audit(db, BASE, "collector")
    assert report["ready"] is ready
    assert report["counts"].get("dock_with_comparison", 0) == 0


def test_saved_outlook_needs_a_sailing_roster(db):
    save(BASE, BASE - 1)
    save_replay(
        db,
        "outlook",
        BASE,
        {"now": BASE, "generated_at": datetime.fromtimestamp(BASE, UTC).isoformat()},
    )
    assert audit(db, BASE, "collector")["counts"]["unverified_issue"] == 1
