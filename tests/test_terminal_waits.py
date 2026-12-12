import sqlite3
from contextlib import closing
from datetime import datetime, timedelta

from backend import bulletin_history
from backend.replay import PT
from backend.terminal_waits import load_waits, waits_at

WAIT = "Edm/King - Kingston Terminal Status - 3 Hour Wait, WSP Boarding Pass Required"
CLEAR = "Edm/King - No Extended Wait for Drivers Departing Kingston"


def notice(at, title=WAIT, bulletin=4, routes=(6,)):
    return {
        "BulletinID": bulletin,
        "AffectedRouteIDs": list(routes),
        "AlertFullTitle": title,
        "PublishDate": f"/Date({round(at.timestamp() * 1000)}{at:%z})/",
    }


def save(path, monkeypatch, received, rows):
    monkeypatch.setattr(
        bulletin_history,
        "time_ns",
        lambda: round(received.timestamp() * 1000) * 1_000_000,
    )
    monkeypatch.setattr(bulletin_history, "fetch_bulletins", lambda: rows)
    bulletin_history.archive_bulletins(path)


def test_wait_replay_respects_receipt_scope_withdrawal_and_freshness(
    tmp_path, monkeypatch
):
    path = tmp_path / "wsf-bulletins.db"
    issue = datetime(2025, 8, 10, 16, 21, tzinfo=PT)
    minute = timedelta(minutes=1)
    positive = notice(issue - minute)
    wrong_route = notice(issue - minute, bulletin=5, routes=(5,))
    future_date = notice(issue + minute, bulletin=7)
    save(path, monkeypatch, issue, [positive, wrong_route, future_date])
    save(
        path,
        monkeypatch,
        issue + minute * 30,
        [positive, notice(issue + minute * 29, CLEAR, bulletin=8)],
    )
    save(path, monkeypatch, issue + minute * 31, [])
    with closing(sqlite3.connect(path)) as db:
        assert waits_at(db, issue - minute) == {}
        wait = waits_at(db, issue)["12"]
        assert wait == {
            "terminal": "kingston",
            "status": "wait",
            "estimated_hours": 3,
            "wsp_boarding_pass_required": True,
            "bulletin_id": 4,
            "published_at": (issue - minute).isoformat(),
            "received_at": issue.isoformat(),
        }
        assert waits_at(db, issue + minute * 16) == {}
        assert waits_at(db, issue + minute * 30)["12"]["estimated_hours"] is None
        assert waits_at(db, issue + minute * 30)["12"]["status"] == "cleared"
        assert waits_at(db, issue + minute * 31) == {}


def test_wait_does_not_use_an_older_estimate_after_an_unsupported_update(
    tmp_path, monkeypatch
):
    path = tmp_path / "wsf-bulletins.db"
    issue = datetime(2025, 8, 10, 16, 21, tzinfo=PT)
    earlier = issue - timedelta(minutes=2)
    old = notice(earlier)
    unsupported = "Edm/King - Kingston Terminal Status - Ninety minute wait"
    save(path, monkeypatch, issue, [old, notice(issue, unsupported, bulletin=7)])
    assert load_waits(path, issue) == {}
    later = issue + timedelta(minutes=1)
    save(path, monkeypatch, later, [old, notice(issue, CLEAR), notice(issue, WAIT)])
    assert load_waits(path, later) == {}
    next_day = issue + timedelta(days=1)
    save(path, monkeypatch, next_day, [old])
    assert load_waits(path, next_day) == {}
    assert load_waits(tmp_path / "missing.db", issue) == {}


def test_unrecognized_clearance_or_bad_date_cannot_revive_old_wait(
    tmp_path, monkeypatch
):
    path = tmp_path / "wsf-bulletins.db"
    issue = datetime(2025, 8, 10, 16, 21, tzinfo=PT)
    old = notice(issue - timedelta(minutes=2))
    newer = notice(issue, CLEAR, bulletin=7)
    replacements = [
        dict(newer, AlertFullTitle="Edm/King - No extended vehicle wait at Kingston"),
        dict(newer, AlertFullTitle="Edm/King - No extended waits at Kingston"),
        dict(
            newer, AlertFullTitle="Edm/King - Vehicle queues have cleared at Kingston"
        ),
        dict(newer, AlertFullTitle="Edm/King - No extended waits at either terminal"),
        dict(
            newer,
            AlertFullTitle="Edm/King - Kingston and Edmonds terminal status - no extended wait at either terminal",
        ),
        dict(newer, PublishDate="n/a"),
        dict(newer, PublishDate=newer["PublishDate"] + "garbage"),
    ]
    for offset, update in enumerate(replacements):
        receipt = issue + timedelta(seconds=offset)
        save(path, monkeypatch, receipt, [old, update])
        assert load_waits(path, receipt) == {}

    # A malformed unrecognized notice leaves a different terminal's estimate intact.
    received = issue + timedelta(seconds=len(replacements))
    save(
        path,
        monkeypatch,
        received,
        [
            old,
            dict(
                newer,
                AlertFullTitle="Edm/King - Edmonds queue cleared",
                PublishDate="n/a",
            ),
        ],
    )
    assert load_waits(path, received)["12"]["estimated_hours"] == 3


def test_latest_notice_is_ordered_by_absolute_time_during_clock_change(
    tmp_path, monkeypatch
):
    path = tmp_path / "wsf-bulletins.db"
    wait = datetime(2026, 11, 1, 1, 55, tzinfo=PT)
    clear = datetime(2026, 11, 1, 1, 5, tzinfo=PT, fold=1)
    receipt = datetime(2026, 11, 1, 1, 7, tzinfo=PT, fold=1)
    save(path, monkeypatch, receipt, [notice(wait), notice(clear, CLEAR, bulletin=8)])
    assert load_waits(path, receipt)["12"]["status"] == "cleared"
