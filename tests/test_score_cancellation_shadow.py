import json
import sqlite3
from contextlib import closing
from datetime import date, datetime

from backend import bulletin_history
from backend.database import get_connection, init_db
from backend.drive_on import save_replay
from scripts import score_cancellation_shadow
from scripts.score_cancellation_shadow import named_slots, score, shadow_at

RESET = "Sea/BI - Schedule reset due to late vessels, 9:45 pm sailings cancelled"
TIE_UP = "Edm/King - #1 Walla Walla early tie-up cancels King 2:30pm, Edm 3:15 pm"


def stamp(clock):
    return int(datetime.fromisoformat(f"2026-10-24T{clock}-07:00").timestamp())


def alert(number, route, title, time):
    return {
        "BulletinID": number,
        "AffectedRouteIDs": [route],
        "AllRoutesFlag": False,
        "AlertFullTitle": title,
        "PublishDate": f"/Date({time * 1000}-0700)/",
    }


def test_decodes_only_the_observed_exact_slot_formats():
    issue = stamp("22:21:00")
    row = alert(119199, 5, RESET, stamp("22:20:07"))
    named = list(named_slots(json.dumps([row]), issue * 1000, issue))
    assert [slot for slot, _ in named] == [
        (3, 7, stamp("21:45:00")),
        (7, 3, stamp("21:45:00")),
    ]
    assert all(row["named_vessel"] is None for _, row in named)
    for unsupported in (
        [row, row],
        [dict(row, AffectedRouteIDs=[6])],
        [dict(row, AllRoutesFlag=True)],
        [dict(row, AlertFullTitle=RESET.replace("pm", "am"))],
        [dict(row, AlertFullTitle=RESET + " tomorrow")],
        [dict(row, AlertFullTitle="Sea/BI - Both vessels running 30 minutes late")],
        [dict(row, PublishDate="yesterday")],
        [dict(row, PublishDate=f"/Date({(issue + 1) * 1000}-0700)/")],
        [dict(row, PublishDate=f"/Date({(issue - 86400) * 1000}-0700)/")],
    ):
        assert list(named_slots(json.dumps(unsupported), issue * 1000, issue)) == []


def test_daily_shadow_joins_exact_receipts_outlooks_and_any_operating_boat(
    tmp_path, monkeypatch
):
    first = stamp("14:45:08")
    king_slot = stamp("14:30:00")
    ed_slot = stamp("15:15:00")
    bulletin = alert(107, 6, TIE_UP, first - 3)
    values = iter([(first * 1000 + 1) * 1_000_000, (first + 300) * 1_000_000_000])
    data = iter([[bulletin], []])
    monkeypatch.setattr(bulletin_history, "time_ns", lambda: next(values))
    monkeypatch.setattr(bulletin_history, "fetch_bulletins", lambda: next(data))
    archive_path = tmp_path / "alerts.db"
    bulletin_history.archive_bulletins(archive_path)
    bulletin_history.archive_bulletins(archive_path)

    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "ferry.db")
    init_db()
    with (
        closing(get_connection()) as history,
        closing(sqlite3.connect(archive_path)) as archive,
    ):
        for seconds, availability in (
            (0, "reported"),
            (1, "reported"),
            (100, "reported"),
            (101, "reassigned"),
            (102, "ambiguous"),
            (300, "reported"),
            (901, "reported"),
        ):
            issue = first + seconds
            save_replay(
                history,
                "outlook",
                issue,
                {
                    "now": issue,
                    "sailings": [
                        {
                            "origin": 12,
                            "destination": 8,
                            "scheduled": king_slot,
                            "vessel": "Walla Walla",
                            "state": "space"
                            if availability == "reported"
                            else "unknown",
                            "availability": availability,
                        },
                        {
                            "origin": 8,
                            "destination": 12,
                            "scheduled": ed_slot,
                            "vessel": "Spokane",
                            "state": "space",
                        },
                    ],
                },
            )
        history.execute(
            """INSERT INTO sailing_events (vessel_id,vessel_name,departing_terminal_id,
               arriving_terminal_id,scheduled_departure,actual_departure,delay_minutes,
               day_of_week,hour_of_day) VALUES (30,'Spokane',12,8,?,?,20,5,14)""",
            ("2026-10-24T14:30:00-07:00", "2026-10-24T14:50:00-07:00"),
        )
        original_audit = score_cancellation_shadow.audit_published
        audits = []

        def counted_audit(*args):
            audits.append(args[-1])
            return original_audit(*args)

        monkeypatch.setattr(score_cancellation_shadow, "audit_published", counted_audit)
        result = score(archive, history, date(2026, 10, 24))
        assert [int(cutoff.timestamp()) for cutoff in audits] == [first + 1]

        assert result["saved_outlooks"] == 7
        assert result["alert_coverage_by_issue"] == {
            "missing_alert_poll": 1,
            "fresh": 5,
            "stale_alert_poll": 1,
        }
        assert result["named_slot_issue_counts"] == {
            "different_vessel": 4,
            "ambiguous": 2,
            "would_exclude": 2,
        }
        assert result["distinct_slots_by_status"] == {
            "different_vessel": 1,
            "ambiguous": 1,
            "would_exclude": 1,
        }
        assert result["first_proposal_outcomes"] == {"departed_after_issue": 1}
        [suggestion] = result["first_proposals"]
        assert suggestion["issue"] == first + 1
        assert suggestion["departure_evidence"] == [stamp("14:50:00")]
        assert shadow_at(archive, history, first + 300) == ("fresh", [])
        for seconds, availability in ((101, "reassigned"), (102, "ambiguous")):
            _, checks = shadow_at(archive, history, first + seconds)
            [unmatched] = [check for check in checks if check["state"] == "ambiguous"]
            assert unmatched["published"][0]["availability"] == availability
