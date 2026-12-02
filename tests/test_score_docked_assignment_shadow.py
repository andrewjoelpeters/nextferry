import json
from contextlib import closing
from datetime import UTC, date, datetime

from backend.database import get_connection, init_db
from backend.docked_assignment import ARTIFACT
from backend.drive_on import save_replay
from backend.replay import PT
from scripts.score_docked_assignment_shadow import compare, score
from scripts.vesselwatch_outcomes import export_outcomes


def archive(db, scheduled, generated, departure, name="Puyallup"):
    issue = int(generated)
    payload = dict(
        now=issue,
        generated_at=datetime.fromtimestamp(generated, UTC).isoformat(),
        sailings=[
            dict(
                observed=issue,
                origin=12,
                destination=8,
                scheduled=scheduled,
                departure=departure,
                vessel=name,
            )
        ],
    )
    save_replay(db, "outlook", issue, payload)
    db.execute("INSERT INTO outlook_clocks VALUES (?,?,NULL)", (issue, generated))
    save_replay(
        db,
        ARTIFACT,
        issue,
        dict(
            generated=generated,
            fleet_received=generated - 1,
            eligible=1,
            flags=[
                dict(
                    scheduled=scheduled,
                    published_vessel=name,
                    unassigned_vessel="Spokane",
                    published_departure=departure,
                    listed_source=generated - 10,
                    unassigned_source=generated - 15,
                )
            ],
        ),
    )


def test_score_keeps_first_flag_for_sailing_after_service_day_boundary(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "ferry.db")
    init_db()
    end_day = date(2025, 11, 25)
    scheduled = datetime(2025, 11, 26, 2, 58, tzinfo=PT).timestamp()
    first = scheduled + 360.4
    earlier_forecast = int(first) - 10
    watch = tmp_path / "watch.csv"
    watch.write_text(
        "Vessel,Departing,Arriving,Scheduled Depart,Actual Depart,Date\n"
        "Spokane,Kingston,Edmonds,02:58,03:15,11/26/2025\n"
    )
    with closing(get_connection()) as db:
        archive(db, scheduled, first, earlier_forecast)
        archive(db, scheduled, first + 600, int(first) + 650, name="Walla Walla")
        result = score(db, [watch], end_day, end_day)
        broad = score(db, [watch], end_day, date(2025, 11, 26))
    assert result["rows"] == broad["rows"]
    [row] = result["rows"]
    assert row["generated"] == first
    assert row["published_vessel"] == "Puyallup"
    assert result["totals"]["future_unassigned_vessel"] == 1
    assert result["totals"]["saved_definitely_over_10_minutes_early"] == 1
    assert (
        json.loads(json.dumps(result))["coverage_by_issue_day"]["2025-11-26"]["flags"]
        == 2
    )


def test_compare_uses_whole_departure_minute_for_time_claims():
    flag = dict(
        published_vessel="Puyallup",
        unassigned_vessel="Spokane",
        generated=1000.2,
        published_departure=461,
    )
    matches = {("puyallup", 1060)}
    assert compare(flag, matches, False)["timing"] == "future"
    assert not compare(flag, matches, False)["saved_definitely_over_10_minutes_early"]
    assert (
        compare(dict(flag, generated=1060.1), matches, False)["timing"]
        == "minute_overlap"
    )
    assert compare(dict(flag, generated=1120), matches, False)["timing"] == "elapsed"
    assert compare(flag, matches, True) == {"timing": "unresolved_export"}


def test_outcomes_keep_partial_competitors_and_adjacent_export_claims(tmp_path):
    watch = tmp_path / "watch.csv"
    watch.write_text(
        "Vessel,Departing,Arriving,Scheduled Depart,Actual Depart,Date\n"
        "Spokane,Kingston,Edmonds,23:55,00:10,11/25/2025\n"
        "Spokane,Kingston,Edmonds,00:05,00:10,11/26/2025\n"
        "Puyallup,Kingston,Edmonds,00:05,,11/26/2025\n"
    )
    day = date(2025, 11, 26)
    matches, shared = export_outcomes([watch], day, day)
    [slot] = matches
    assert shared == {slot}
    assert ("puyallup", None) in matches[slot]


def test_anonymous_vessel_is_unresolved_with_or_without_a_named_competitor(tmp_path):
    watch = tmp_path / "watch.csv"
    header = "Vessel,Departing,Arriving,Scheduled Depart,Actual Depart,Date\n"
    named = "Spokane,Kingston,Edmonds,21:40,22:18,11/25/2025\n"
    anonymous = ",Kingston,Edmonds,21:40,22:19,11/25/2025\n"
    day = date(2025, 11, 25)
    for body in (anonymous, named + anonymous, anonymous + named):
        watch.write_text(header + body)
        outcomes, shared = export_outcomes([watch], day, day)
        [slot] = outcomes
        assert ("", None) in outcomes[slot]
        assert (
            compare({}, outcomes[slot], slot in shared)["timing"] == "unresolved_export"
        )
