import json
import sqlite3

from backend import bulletin_history as bh


def test_as_of_revisions_outages_and_retraction(tmp_path, monkeypatch):
    path = tmp_path / "bulletins.db"
    moments = iter(range(100, 105))
    monkeypatch.setattr(bh, "time_ns", lambda: next(moments) * 1_000_000)
    responses = iter(
        [
            [{"BulletinID": 1, "text": "delay"}],
            [{"BulletinID": 1, "text": "delay"}],
            None,
            [{"BulletinID": 1, "text": "restored"}],
            [],
        ]
    )

    def fetch():
        result = next(responses)
        if result is None:
            raise ValueError()
        return result

    monkeypatch.setattr(bh, "fetch_bulletins", fetch)
    for _ in range(5):
        bh.archive_bulletins(path)
    with sqlite3.connect(path) as conn:
        assert bh.bulletins_at(conn, 99) is None
        stamp, payload = bh.bulletins_at(conn, 102)
        assert stamp == 101 and json.loads(payload)[0]["text"] == "delay"
        assert json.loads(bh.bulletins_at(conn, 103)[1])[0]["text"] == "restored"
        assert json.loads(bh.bulletins_at(conn, 104)[1]) == []
        assert (
            conn.execute("SELECT count(*) FROM bulletin_revisions").fetchone()[0] == 3
        )


def test_route_scope_errors_do_not_retract_a_bulletin(tmp_path, monkeypatch):
    from unittest.mock import Mock

    local = {"BulletinID": 1, "AffectedRouteIDs": [5]}
    general = {"BulletinID": 2, "AllRoutesFlag": True, "AffectedRouteIDs": None}
    unrelated = {"BulletinID": 3, "AffectedRouteIDs": [99]}
    response = Mock()
    response.json.side_effect = [
        [general, unrelated, local],
        [dict(local, AffectedRouteIDs="5")],
        [dict(local, AllRoutesFlag="false")],
        [],
    ]
    moments = iter(range(10, 14))
    monkeypatch.setattr(bh, "time_ns", lambda: next(moments) * 1_000_000)
    monkeypatch.setattr(bh.requests, "get", lambda *args, **kwargs: response)
    path = tmp_path / "wsf.db"
    for _ in range(4):
        bh.archive_bulletins(path)
    with sqlite3.connect(path) as db:
        stamp, payload = bh.bulletins_at(db, 12)
        assert stamp == 10 and json.loads(payload) == [local, general]
        assert json.loads(bh.bulletins_at(db, 13)[1]) == []


def test_live_archive_rejects_conflicting_ids_and_keeps_identical_copies_once(
    tmp_path, monkeypatch
):
    from unittest.mock import Mock

    alert = dict(BulletinID=9, AffectedRouteIDs=[6], AlertFullTitle="Cancelled")
    response = Mock()
    response.json.side_effect = [
        [alert, dict(alert)],
        [alert, dict(alert, AlertFullTitle="Service restored")],
    ]
    clocks = iter([5_000_000, 6_000_000])
    monkeypatch.setattr(bh, "time_ns", lambda: next(clocks))
    monkeypatch.setattr(bh.requests, "get", lambda *args, **kwargs: response)
    path = tmp_path / "wsf.db"
    bh.archive_bulletins(path)
    bh.archive_bulletins(path)
    with sqlite3.connect(path) as db:
        receipt, payload = bh.bulletins_at(db, 6)
        assert receipt == 5 and json.loads(payload) == [alert]
        assert db.execute(
            "SELECT * FROM bulletin_polls ORDER BY received_ms"
        ).fetchall() == [(5, 5), (6, None)]


def test_route_replay_correction_outage_scope_change_and_recovery(
    tmp_path, monkeypatch
):
    from scripts.replay_bulletins import replay

    path = tmp_path / "archive.db"
    times = iter(range(100, 106))
    monkeypatch.setattr(bh, "time_ns", lambda: next(times) * 1_000_000)
    initial = dict(
        BulletinID=5,
        AffectedRouteIDs=[5],
        AlertFullTitle="High tide",
        BulletinText="<p>Walk-ons use car deck.</p>",
    )
    recovery = dict(
        initial,
        AlertFullTitle="Loading resumed",
        BulletinText="Regular loading has resumed.",
    )
    updates = iter(
        [[initial], None, [recovery], [dict(recovery, AffectedRouteIDs=[6])], [], []]
    )

    def fetch():
        result = next(updates)
        if result is None:
            raise ValueError()
        return result

    monkeypatch.setattr(bh, "fetch_bulletins", fetch)
    for _ in range(6):
        bh.archive_bulletins(path)
    with sqlite3.connect(path) as db:
        assert replay(db, 5, 98, 99)["snapshot"] is None
        stale = replay(db, 5, 99, 101)
        assert (
            stale["last_attempt_status"] == "failed"
            and stale["snapshot"][5]["title"] == "High tide"
        )
        assert stale["age_seconds"] == 0.001
        changed = replay(db, 5, 100, 103)
        assert [r["change"] for r in changed["changes"]] == [
            "revised",
            "left_route_feed",
        ]
        assert changed["changes"][0]["before"]["body"] == "Walk-ons use car deck."
        assert changed["changes"][0]["after"]["title"] == "Loading resumed"
        assert changed["snapshot"] == {}
        assert [r["change"] for r in replay(db, 6, 100, 105)["changes"]] == [
            "appeared",
            "left_route_feed",
        ]
        assert replay(db, 5, 104, 105)["age_seconds"] == 0


def test_communication_only_correction_preserves_source_and_inline_time(
    tmp_path, monkeypatch
):
    from scripts.replay_bulletins import replay

    path = tmp_path / "communication.db"
    times = iter([100, 101])
    monkeypatch.setattr(bh, "time_ns", lambda: next(times) * 1_000_000)
    first = dict(
        BulletinID=7,
        AllRoutesFlag=True,
        AlertFullTitle="5:<b>05</b> departure",
        CommunicationText="No service",
    )
    updates = iter([[first], [dict(first, CommunicationText="Service resumed")]])
    monkeypatch.setattr(bh, "fetch_bulletins", lambda: next(updates))
    bh.archive_bulletins(path)
    bh.archive_bulletins(path)
    with sqlite3.connect(path) as db:
        [change] = replay(db, 5, 100, 101)["changes"]
    assert change["after"]["title"] == "5:05 departure"
    assert change["before"]["source"]["CommunicationText"] == "No service"
    assert change["after"]["source"]["CommunicationText"] == "Service resumed"


def test_edmonds_kingston_wait_evidence_is_scoped_to_the_notice():
    from scripts.replay_bulletins import route_messages

    def parse(title, route=6, affected=(6,)):
        payload = json.dumps(
            [
                dict(
                    BulletinID=1,
                    AllRoutesFlag=True,
                    AffectedRouteIDs=affected,
                    AlertFullTitle=title,
                )
            ]
        )
        return route_messages(payload, route)[1]["driver_wait"]

    title = "Edm/King -Update: Kingston Terminal Status - 3 Hour Wait, No WSP Boarding Pass Required"
    assert parse(title) == dict(
        terminal="kingston",
        status="wait",
        estimated_hours=3,
        wsp_boarding_pass_required=False,
    )
    assert parse(title.replace("No WSP", "WSP"))["wsp_boarding_pass_required"] is True
    assert parse(
        "Edm/King - No Extended Wait for Drivers Departing the Edmonds terminal"
    ) == dict(terminal="edmonds", status="cleared", estimated_hours=None)
    assert parse(title, route=5) is None
    assert parse(title, affected=()) is None
    assert (
        parse(
            "Edm/King - Edmonds & Kingston Terminal Status - Two Hour Wait for Drivers"
        )
        is None
    )
    assert parse("Edm/King - Kingston Terminal Status - 1 Hour Wait tomorrow") is None
