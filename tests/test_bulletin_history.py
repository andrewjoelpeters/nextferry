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
