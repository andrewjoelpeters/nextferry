import json
from dataclasses import replace
from pathlib import Path

import pytest

from backend.service_suspensions import Suspension, suspension_for
from scripts.replay_service_suspension import instant, replay


def test_public_final_sailing_and_directional_restart():
    path = Path(__file__).parent / "fixtures/wsf-kingston-suspension-decision.json"
    case = json.loads(path.read_text())
    before = replay(case, instant("2026-10-05T06:51:00-07:00"))
    after = replay(case, instant("2026-10-05T06:53:00-07:00"))
    assert [r["suppressed"] for r in before] == [
        False,
        False,
        False,
        True,
        False,
        False,
        True,
        False,
    ]
    assert [r["suppressed"] for r in after] == [
        False,
        True,
        False,
        True,
        False,
        False,
        True,
        False,
    ]
    assert after[1]["source"].endswith("3mx52timyg324")


def test_later_restoration_changes_only_its_direction_and_only_when_known():
    final = instant("2026-10-05T07:10:00-07:00")
    resume = instant("2026-10-06T08:40:00-07:00")
    earlier = instant("2026-10-05T06:53:00-07:00")
    later = instant("2026-10-06T08:05:00-07:00")
    initial = Suspension(
        "example",
        8,
        12,
        final,
        instant("2026-10-06T12:00:00-07:00"),
        earlier,
        "initial",
    )
    revision = replace(initial, known_at=later, end_exclusive=resume, source="revision")
    windows = [revision, initial]
    assert suspension_for(windows, 8, 12, resume, earlier) == initial
    assert suspension_for(windows, 8, 12, resume, later) is None
    assert suspension_for(windows, 12, 8, resume, earlier) is None
    assert suspension_for(windows, 8, 12, final, earlier) is None
    amended = replace(initial, known_at=later, last_allowed=resume)
    assert suspension_for([initial, amended], 8, 12, resume, earlier) == initial
    assert suspension_for([initial, amended], 8, 12, resume, later) is None
    with pytest.raises(ValueError, match="Conflicting suspension revisions"):
        suspension_for([revision, amended], 8, 12, resume, later)


def test_archive_requires_receipt_exact_revision_and_explicit_route(
    tmp_path, monkeypatch
):
    import sqlite3
    from contextlib import closing
    from datetime import timedelta

    from backend import bulletin_history
    from scripts.replay_service_suspension import archive_decisions, bulletin_digest

    cutoff = instant("2026-10-05T06:53:00-07:00")
    path = Path(__file__).parent / "fixtures/wsf-kingston-suspension-decision.json"
    case = json.loads(path.read_text())
    bulletin = dict(BulletinID=4, AffectedRouteIDs=[6], AlertFullTitle="Final sailing")
    unrelated = dict(bulletin, AffectedRouteIDs=[5])
    all_routes = dict(bulletin, AllRoutesFlag=True)
    revised = dict(bulletin, AlertFullTitle="Service restored")
    case["windows"][0].update(bulletin_id=4, bulletin_sha256=bulletin_digest(bulletin))
    case["named_cancellations"] = [
        dict(
            case["slots"][0],
            known_at="2026-10-05T06:54:00-07:00",
            source="named example",
            bulletin_id=4,
            bulletin_sha256=bulletin_digest(bulletin),
        )
    ]
    wrong_route = dict(
        case,
        windows=[
            dict(case["windows"][0], bulletin_sha256=bulletin_digest(unrelated)),
        ],
    )
    systemwide = dict(
        case,
        windows=[
            dict(case["windows"][0], bulletin_sha256=bulletin_digest(all_routes)),
        ],
    )
    now_ms = int(cutoff.timestamp() * 1000)
    clock = iter(
        [
            (now_ms + i) * 1_000_000
            for i in (0, 1000, 2000, 3000, 900000, 901000, 902000)
        ]
    )
    monkeypatch.setattr(bulletin_history, "time_ns", lambda: next(clock))
    payloads = iter(
        [
            [unrelated],
            [bulletin],
            [revised],
            [bulletin],
            [],
            [all_routes],
            [bulletin, revised],
        ]
    )
    monkeypatch.setattr(bulletin_history, "fetch_bulletins", lambda: next(payloads))
    archive = tmp_path / "alerts.db"
    for _ in range(7):
        bulletin_history.archive_bulletins(archive)
    with closing(sqlite3.connect(archive)) as db:
        audits = [
            archive_decisions(db, case, cutoff + timedelta(seconds=i))
            for i in (-1, 0, 1, 2, 3, 900, 901, 902)
        ]
        assert archive_decisions(db, wrong_route, cutoff)["matched_windows"] == 0
        without_digest = dict(
            case,
            named_cancellations=[
                dict(case["named_cancellations"][0], bulletin_sha256=None)
            ],
        )
        digest_audit = archive_decisions(
            db, without_digest, cutoff + timedelta(seconds=1)
        )
        assert digest_audit["matched_named_cancellations"] == 0
        assert not digest_audit["decisions"][0]["suppressed"]
        assert (
            archive_decisions(db, systemwide, cutoff + timedelta(seconds=901))[
                "matched_windows"
            ]
            == 0
        )
        assert archive_decisions(db, case, cutoff + timedelta(seconds=603))[
            "decisions"
        ][1]["suppressed"]
        stale = archive_decisions(
            db, case, cutoff + timedelta(seconds=603, milliseconds=1)
        )

    assert [r["archive_status"] for r in audits] == ["no_poll"] + ["fresh"] * 7
    assert [r["matched_windows"] for r in audits] == [0, 0, 1, 0, 1, 0, 0, 0]
    assert [r["matched_named_cancellations"] for r in audits] == [
        0,
        0,
        1,
        0,
        1,
        0,
        0,
        0,
    ]
    assert [r["decisions"][0]["suppressed"] for r in audits] == [
        False,
        False,
        True,
        False,
        True,
        False,
        False,
        False,
    ]
    assert [r["decisions"][1]["suppressed"] for r in audits] == [
        False,
        False,
        True,
        False,
        True,
        False,
        False,
        False,
    ]
    assert stale["archive_status"] == "stale"
    assert not stale["decisions"][1]["suppressed"]


def test_published_audit_counts_a_departure_on_a_would_be_hidden_slot(
    tmp_path, monkeypatch
):
    import sqlite3
    from contextlib import closing

    from backend import bulletin_history
    from backend.database import get_connection, init_db
    from backend.drive_on import save_replay
    from scripts.replay_service_suspension import audit_published, bulletin_digest

    cutoff = instant("2026-10-05T06:53:00-07:00")
    issue = int(cutoff.timestamp())
    path = Path(__file__).parent / "fixtures/wsf-kingston-suspension-decision.json"
    case = json.loads(path.read_text())
    bulletin = dict(BulletinID=4, AffectedRouteIDs=[6], AlertFullTitle="Final sailing")
    case["windows"][0].update(bulletin_id=4, bulletin_sha256=bulletin_digest(bulletin))
    # Discover this slot from the actual outlook instead of from fixture examples.
    scheduled = instant("2026-10-05T08:50:00-07:00")
    row = dict(
        origin=8,
        destination=12,
        scheduled=int(scheduled.timestamp()),
        vessel="Spokane",
        state="space",
    )
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "ferry.db")
    init_db()
    archive_path = tmp_path / "alerts.db"
    clock = iter([(issue * 1000 + offset) * 1_000_000 for offset in [-100, 100]])
    monkeypatch.setattr(bulletin_history, "time_ns", lambda: next(clock))
    monkeypatch.setattr(bulletin_history, "fetch_bulletins", lambda: [bulletin])
    bulletin_history.archive_bulletins(archive_path)
    with (
        closing(get_connection()) as history,
        closing(sqlite3.connect(archive_path)) as archive,
    ):
        save_replay(history, "outlook", issue, {"now": issue, "sailings": [row]})
        history.execute(
            """INSERT INTO sailing_events (vessel_id,vessel_name,departing_terminal_id,
               arriving_terminal_id,scheduled_departure,actual_departure,delay_minutes,
               day_of_week,hour_of_day) VALUES (36,'Walla Walla',8,12,?,?,0,0,8)""",
            (scheduled.isoformat(), scheduled.isoformat()),
        )
        later = instant("2026-10-05T06:53:01-07:00")
        with pytest.raises(ValueError, match="No exact published outlook"):
            audit_published(archive, history, case, later)
        monkeypatch.setattr(bulletin_history, "fetch_bulletins", lambda: [])
        bulletin_history.archive_bulletins(archive_path)
        result = audit_published(
            archive, history, case, instant("2026-10-05T06:53:00.500-07:00")
        )
        assert result["latest_success_ms"] == issue * 1000 - 100
        assert result["suppressed_count"] == 2
        assert result["counts"] == {
            "published_without_cancellation": 1,
            "without_published_outlook": 1,
            "unresolved": 1,
            "departed_after_issue": 1,
        }
        [conflict] = [
            d for d in result["decisions"] if d.get("outcome") == "departed_after_issue"
        ]
        assert conflict["published"] == [{"state": "space", "vessel": "Spokane"}]
        assert conflict["departure_evidence"] == [int(scheduled.timestamp())]
        history.execute(
            """INSERT INTO sailing_events (vessel_id,vessel_name,departing_terminal_id,
               arriving_terminal_id,scheduled_departure,actual_departure,delay_minutes,
               day_of_week,hour_of_day) VALUES (30,'Spokane',8,12,?,?,0,0,8)""",
            (scheduled.replace(tzinfo=None).isoformat(), "2026-10-05T09:09:00"),
        )
        unresolved = audit_published(archive, history, case, cutoff)
        assert unresolved["counts"]["unresolved_timestamp"] == 1
        assert "departed_after_issue" not in unresolved["counts"]


def test_public_schedule_reset_removes_only_the_named_slots():
    from scripts.replay_service_suspension import score_reviewed

    path = Path(__file__).parent / "fixtures/wsf-bainbridge-2026-10-24-reset.json"
    case = json.loads(path.read_text())
    report_time = instant(case["published_notices"][-1]["public_indexed_at"])
    before = replay(case, instant("2026-10-24T22:20:07.235-07:00"))
    after = replay(case, report_time)

    assert score_reviewed(before) == {
        "cancelled_still_eligible": 2,
        "cancelled_excluded": 0,
        "operated_still_eligible": 6,
        "operated_excluded": 0,
        "unresolved": 1,
    }
    assert score_reviewed(after) == {
        "cancelled_still_eligible": 0,
        "cancelled_excluded": 2,
        "operated_still_eligible": 6,
        "operated_excluded": 0,
        "unresolved": 1,
    }
    assert {row["origin"] for row in after if row["suppressed"]} == {3, 7}
    extra_slots = [
        {"origin": 8, "destination": 12, "scheduled": "2026-10-24T21:45:00-07:00"},
        {"origin": 3, "destination": 7, "scheduled": "2026-10-24T21:45:01-07:00"},
        {"origin": 3, "destination": 7, "scheduled": "2026-10-25T21:45:00-07:00"},
    ]
    untouched = replay(dict(case, slots=extra_slots), report_time)
    assert not any(row["suppressed"] for row in untouched)
    assert score_reviewed(untouched)["unresolved"] == 3
