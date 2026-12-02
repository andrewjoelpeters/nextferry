import sqlite3
from contextlib import closing
from datetime import date, datetime

import pytest

from backend.drive_on import (
    VERSION,
    forecast_with_evidence,
    read_replay_artifact,
    save_replay,
)
from scripts.replay_earlier_room_candidate import build


def fixture(issue, origin=3, destination=7, lead=17):
    schedule = issue + lead * 60
    points = [(issue - 600, 160), (issue - 300, 158), (issue, 156)]
    state, fill, evidence = forecast_with_evidence(points, issue, schedule)
    return dict(
        origin=origin,
        destination=destination,
        scheduled=schedule,
        vessel="Tacoma",
        observed=issue,
        departure=schedule,
        remaining=156,
        capacity=186,
        state=state,
        fill=fill,
        availability="reported",
        version=VERSION,
        points=points,
        evidence=evidence,
    )


def epoch(clock):
    return int(datetime.fromisoformat(f"2026-12-01T{clock}-08:00").timestamp())


def create(path):
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE drive_on_replays(artifact,observed,payload,PRIMARY KEY(artifact,observed))"
    )
    return db


def test_replay_preserves_issue_and_changes_only_supported_rows(tmp_path, monkeypatch):
    source, target = tmp_path / "source.db", tmp_path / "candidate.db"
    day = date(2026, 12, 1)
    issue = epoch("09:43:00")
    next_poll = epoch("09:48:00")
    old = fixture(issue)
    repeated = fixture(issue, 7, 3)
    early = fixture(issue, 8, 12, lead=25)
    monkeypatch.setattr(
        "scripts.replay_earlier_room_candidate.read_model", lambda _: {(): (0, 1000)}
    )
    with closing(create(source)) as db, db:
        save_replay(
            db,
            "outlook",
            issue,
            {"now": issue, "sailings": [old, repeated, repeated, early]},
        )
        save_replay(db, "outlook", next_poll, {"now": next_poll, "sailings": []})
        save_replay(db, "timetable", issue, {"days": {}})

    stats = build(source, target, day, day)
    assert stats["outlooks"] == 2
    assert stats["changed_outlooks"] == stats["eligible"] == stats["guarded_room"] == 1
    with (
        closing(sqlite3.connect(source)) as src,
        closing(sqlite3.connect(target)) as out,
    ):
        assert out.execute(
            "SELECT artifact,observed FROM drive_on_replays ORDER BY observed"
        ).fetchall() == [
            ("outlook", issue),
            ("outlook", next_poll),
        ]
        original = read_replay_artifact(src, "outlook", issue)
        updated = read_replay_artifact(out, "outlook", issue)
        assert original["sailings"][0]["state"] == "unknown"
        assert updated["now"] == original["now"] == issue
        assert updated["sailings"][1:] == original["sailings"][1:]
        promoted = updated["sailings"][0]
        assert promoted.pop("state") == "space"
        assert promoted.pop("room_shadow")["basis"] == "room_at_recent_rate"
        assert promoted == {
            key: value
            for key, value in original["sailings"][0].items()
            if key != "state"
        }
        assert read_replay_artifact(src, "outlook", next_poll) == read_replay_artifact(
            out, "outlook", next_poll
        )
    with pytest.raises(FileExistsError):
        build(source, target, day, day)


def test_invalid_outlook_clock_leaves_no_partial_output(tmp_path):
    source, target = tmp_path / "source.db", tmp_path / "candidate.db"
    day = date(2026, 12, 1)
    issue = epoch("09:43:00")
    with closing(create(source)) as db, db:
        save_replay(db, "outlook", issue - 60, {"now": issue - 60, "sailings": []})
        save_replay(db, "outlook", issue, {"now": issue + 1, "sailings": []})
    with pytest.raises(ValueError, match="Outlook payload clock"):
        build(source, target, day, day)
    assert not target.exists()


@pytest.mark.parametrize(
    ("publication_offset", "observation_offset", "expected"),
    [(360, 360, None), (0, 360, "unknown"), (0, 0, "zero")],
)
def test_prior_slot_clock_at_service_boundary(
    tmp_path, monkeypatch, publication_offset, observation_offset, expected
):
    source, target = tmp_path / "source.db", tmp_path / "candidate.db"
    day = date(2026, 12, 1)
    receipt = epoch("02:38:00")
    issue = epoch("02:43:00")
    prior = dict(
        fixture(receipt, lead=-5),
        observed=receipt + observation_offset,
        remaining=0,
        state="full",
    )
    monkeypatch.setattr(
        "scripts.replay_earlier_room_candidate.read_model", lambda _: {(): (0, 1000)}
    )
    with closing(create(source)) as db, db:
        save_replay(
            db,
            "outlook",
            receipt,
            {"now": receipt + publication_offset, "sailings": [prior]},
        )
        save_replay(db, "outlook", issue, {"now": issue, "sailings": [fixture(issue)]})

    if expected is None:
        with pytest.raises(ValueError, match="Outlook payload clock"):
            build(source, target, day, day)
        assert not target.exists()
    else:
        assert build(source, target, day, day)["guarded_room"] == 1
        with closing(sqlite3.connect(target)) as db:
            row = read_replay_artifact(db, "outlook", issue)["sailings"][0]
            assert row["room_shadow"]["previous_slot"] == expected
