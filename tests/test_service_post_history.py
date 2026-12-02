import sqlite3
from contextlib import closing
from datetime import datetime
from types import SimpleNamespace

import pytest
import requests

from backend import service_post_history as history
from scripts.replay_service_posts import replay


def post(cid, index, *, author=history.ACCOUNT, text="WSF update"):
    return {
        "post": {
            "author": {"did": author},
            "uri": f"at://{author}/app.bsky.feed.post/abc",
            "cid": cid,
            "indexedAt": index,
            "record": {"createdAt": "2026-10-05T13:50:00Z", "text": text},
        }
    }


def epoch(clock):
    return int(
        datetime.fromisoformat("2026-10-05T" + clock + "+00:00").timestamp() * 1000
    )


def links(*urls):
    return [
        {
            "features": [
                {"$type": "app.bsky.richtext.facet#link", "uri": url} for url in urls
            ]
        }
    ]


def test_archive_uses_first_seen_and_index_times_for_each_post_revision(
    tmp_path, monkeypatch
):
    base = "2026-10-05T"
    first = post("first", base + "13:51:00Z")
    revision = post("revised", base + "13:56:00Z", text="Resumed service")
    for row in (first, revision):
        row["post"]["record"]["facets"] = links(
            "https://wsdot.com/ferries/schedule/bulletin.aspx#120525",
            "https://other.example/ferries/schedule/bulletin.aspx#120526",
        )
    feeds = iter([[first, first], [first, revision], [revision]])
    clocks = iter([epoch("13:53:00"), epoch("13:55:00"), epoch("13:57:00")])

    def fetch(_, *, params, timeout):
        assert params["actor"] == history.ACCOUNT
        return SimpleNamespace(
            raise_for_status=lambda: None, json=lambda: {"feed": next(feeds)}
        )

    monkeypatch.setattr(history.requests, "get", fetch)
    monkeypatch.setattr(history, "time_ns", lambda: next(clocks) * 1_000_000)
    path = tmp_path / "posts.db"
    for _ in range(3):
        history.archive_service_posts(path)

    with closing(sqlite3.connect(path)) as db:
        assert replay(db, 0, epoch("13:52:00"))["posts"] == []
        assert [p["cid"] for p in replay(db, 0, epoch("13:55:00"))["posts"]] == [
            "first"
        ]
        result = replay(db, epoch("13:56:00"), epoch("13:57:00"))
        assert len(result["posts"]) == 1
        revised = result["posts"][0]
        assert revised["text"] == "Resumed service"
        assert revised["bulletin_id"] == 120525
        assert revised["first_seen_ms"] == epoch("13:55:00")
        assert revised["available_ms"] == epoch("13:56:00")
        assert replay(db, 0, epoch("13:57:00"))["posts"][0]["first_seen_ms"] == epoch(
            "13:53:00"
        )


def test_reposts_foreign_authors_and_failed_polls_do_not_add_evidence(
    tmp_path, monkeypatch
):
    foreign = post("foreign", "2026-10-05T13:51:00Z", author="did:plc:other")
    repost = dict(
        post("repost", "2026-10-05T13:51:00Z"),
        reason={"$type": "app.bsky.feed.defs#reasonRepost"},
    )
    clocks = iter([epoch("13:53:00"), epoch("13:54:00")])

    def fetch(*args, **kwargs):
        return SimpleNamespace(
            raise_for_status=lambda: None, json=lambda: {"feed": [foreign, repost]}
        )

    def fail(*args, **kwargs):
        raise requests.Timeout()

    monkeypatch.setattr(history.requests, "get", fetch)
    monkeypatch.setattr(history, "time_ns", lambda: next(clocks) * 1_000_000)
    path = tmp_path / "posts.db"
    history.archive_service_posts(path)
    monkeypatch.setattr(history.requests, "get", fail)
    history.archive_service_posts(path)
    with closing(sqlite3.connect(path)) as db:
        result = replay(db, 0, epoch("13:54:00"))
        assert result["last_attempt_status"] == "failed"
        assert result["age_seconds"] == 60
        assert result["posts"] == []
        assert db.execute(
            "SELECT post_count FROM service_post_polls ORDER BY received_ms"
        ).fetchall() == [(0,), (None,)]


def test_multiple_official_links_leave_the_bulletin_id_unresolved():
    assert (
        history.linked_bulletin(
            {
                "facets": links(
                    "https://wsdot.com/ferries/schedule/bulletin.aspx#120525",
                    "https://wsdot.com/Ferries/Schedule/Bulletin.aspx#120526",
                )
            }
        )
        is None
    )


@pytest.mark.parametrize(
    "malformation", ["null_facet", "null_feature", "bad_uri", "duplicate"]
)
def test_malformed_feed_is_recorded_as_a_failed_poll(
    tmp_path, monkeypatch, malformation
):
    first = post("same", "2026-10-05T13:51:00Z")
    if malformation == "null_facet":
        first["post"]["record"]["facets"] = [None]
    elif malformation == "null_feature":
        first["post"]["record"]["facets"] = [{"features": [None]}]
    elif malformation == "bad_uri":
        first["post"]["uri"] += "/another"
    feed = [first]
    if malformation == "duplicate":
        feed.append(post("same", "2026-10-05T13:51:00Z", text="Contradiction"))
    monkeypatch.setattr(
        history.requests,
        "get",
        lambda *args, **kwargs: SimpleNamespace(
            raise_for_status=lambda: None, json=lambda: {"feed": feed}
        ),
    )
    received = epoch("13:53:00")
    monkeypatch.setattr(history, "time_ns", lambda: received * 1_000_000)
    path = tmp_path / "posts.db"
    history.archive_service_posts(path)
    with closing(sqlite3.connect(path)) as db:
        result = replay(db, 0, received)
    assert result["last_attempt_status"] == "failed"
    assert result["posts"] == []


def test_submicrosecond_index_clock_is_rounded_up_at_replay_cutoff(
    tmp_path, monkeypatch
):
    item = post("precise", "2026-10-05T13:53:00.000000999Z")
    monkeypatch.setattr(
        history.requests,
        "get",
        lambda *args, **kwargs: SimpleNamespace(
            raise_for_status=lambda: None, json=lambda: {"feed": [item]}
        ),
    )
    cutoff = epoch("13:53:00")
    monkeypatch.setattr(history, "time_ns", lambda: cutoff * 1_000_000)
    path = tmp_path / "posts.db"
    history.archive_service_posts(path)
    with closing(sqlite3.connect(path)) as db:
        assert replay(db, 0, cutoff)["posts"] == []
        seen = replay(db, 0, cutoff + 1)["posts"]
    assert seen[0]["available_ms"] == cutoff + 1
    assert seen[0]["indexed_at"] == "2026-10-05T13:53:00.000000999Z"
