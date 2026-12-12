from contextlib import closing

import pytest

from backend.database import get_connection, init_db
from backend.drive_on import VERSION
from scripts.score_space_poll_recovery import score
from tests.test_score_vessel_fill_shadow import BASE, archive, departure, row


def add_gap(conn, recovered, scheduled, *, known_failure=True, recovered_capacity=100):
    prior = recovered - 120
    points = [[t, 70] for t in range(prior - 360, prior + 1, 60)]
    earlier = dict(row(prior, scheduled, 70), version=VERSION)
    missing = dict(
        row(recovered - 60, scheduled, None, "unknown"),
        version=VERSION,
        availability="missing",
    )
    current = dict(
        row(recovered, scheduled, 67, "unknown", capacity=recovered_capacity),
        version=VERSION,
        breaks=[recovered],
        points=[*points, [recovered, 67]],
        departure=scheduled,
        fill=None,
    )
    archive(conn, prior + 0.2, [earlier], received=prior - 1)
    archive(conn, recovered - 59.8, [missing], record_clock=known_failure)
    archive(conn, recovered + 0.2, [current], received=recovered - 1)


@pytest.mark.parametrize(
    ("count", "outcome"), [(0, "reported_zero"), (48, "observed_space")]
)
def test_exact_recovery_scorer_checks_later_raw_outcomes(
    tmp_path, monkeypatch, count, outcome
):
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "history.db")
    init_db()
    with closing(get_connection()) as conn:
        recovered = BASE + 1800
        scheduled = recovered + 300
        add_gap(conn, recovered, scheduled)
        for offset in range(60, 301, 60):
            t = recovered + offset
            archive(
                conn,
                t + 0.2,
                [row(t, scheduled, count if offset == 300 else 60)],
                received=t - 1,
            )
        departure(conn, scheduled, scheduled + 10)
        result = score(conn, BASE, BASE + 7200)
    assert result["coverage"]["archive_window_confirmed_failed_polls"] == 1
    assert result["total"]["recovered_room_calls"] == 1
    [decision] = result["decisions"]
    assert decision["recovery_issue"] == recovered + 0.2
    assert decision["saved"] == ("unknown", None)
    assert decision["recovered"] == ("space", None)
    assert decision["outcome"] == outcome


@pytest.mark.parametrize(("known_failure", "capacity"), [(False, 100), (True, 120)])
def test_unknown_failure_and_deck_change_do_not_bridge(
    tmp_path, monkeypatch, known_failure, capacity
):
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "history.db")
    init_db()
    with closing(get_connection()) as conn:
        recovered = BASE + 1800
        add_gap(
            conn,
            recovered,
            recovered + 540,
            known_failure=known_failure,
            recovered_capacity=capacity,
        )
        result = score(conn, BASE, BASE + 7200)
    assert result["coverage"]["archive_window_confirmed_failed_polls"] == int(
        known_failure
    )
    assert result["total"]["paired_sailings"] == 0


def test_recovery_before_service_day_stays_in_target_sailing_cohort(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "history.db")
    init_db()
    with closing(get_connection()) as conn:
        scheduled = BASE + 300
        recovered = scheduled - 45 * 60
        add_gap(conn, recovered, scheduled)
        narrow = score(conn, BASE, BASE + 7200)
        wide = score(conn, BASE - 24 * 3600, BASE + 7200)
    assert narrow["decisions"] == wide["decisions"]
    [decision] = narrow["decisions"]
    assert decision["recovery_issue"] == recovered + 0.2


def test_empty_unknown_and_successful_archives_have_distinct_coverage(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "history.db")
    init_db()
    with closing(get_connection()) as conn:
        empty = score(conn, BASE, BASE + 7200)["coverage"]
        archive(conn, BASE + 60.2, record_clock=False)
        unknown = score(conn, BASE, BASE + 7200)["coverage"]
        archive(conn, BASE + 120.2, received=BASE + 118)
        mixed = score(conn, BASE, BASE + 7200)["coverage"]
    assert empty["archive_window_saved_issues"] == 0
    assert unknown["archive_window_unverified_issues"] == 1
    assert unknown["archive_window_verified_successful_polls"] == 0
    assert mixed["archive_window_verified_successful_polls"] == 1
    assert mixed["archive_window_unverified_issues"] == 1
    assert mixed["archive_window_confirmed_failed_polls"] == 0
