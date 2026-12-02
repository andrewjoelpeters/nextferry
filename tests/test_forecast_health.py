from datetime import date, timedelta

from scripts.forecast_health import load_days, render


def test_missing_history_is_not_zero(tmp_path):
    days = load_days(tmp_path, date(2026, 11, 28))
    html, alerts = render(days)
    assert len(alerts) == 3 and "0/28 days measured" in html and "No score" in html


def test_monitor_compares_costly_errors_only_at_matching_lead(tmp_path):
    days = load_days(tmp_path, date(2026, 11, 28))
    last = max(days)
    for day in days:
        if last - day <= timedelta(days=7):
            days[day] = {
                lead: dict(
                    eligible=14,
                    fill_time_issued=0,
                    fill_time_bracketed=0,
                    fill_time_forecast_early=0,
                    fill_time_forecast_late=0,
                    fill_time_median_minimum_error_minutes=None,
                    fill_time_median_bracket_minutes=None,
                    conditional_issued=3,
                    conditional_scored=2,
                    scored_fraction=12 / 14,
                    false_room_fraction=0,
                    departure_mae_minutes=1,
                    scored=12,
                    departure_samples=10,
                    predicted_space=10,
                    false_reassurance=int(day == last and lead == 15),
                    departure_late_over_10=0,
                )
                for lead in (5, 15, 30)
            }
    html, alerts = render(days)
    assert "<td>2 / 3</td>" in html
    assert len(alerts) == 1 and "15-minute false room rate 10.0%" in alerts[0]
    for leads in days.values():
        for row in leads.values():
            row.update(
                source="published",
                timetable_slots=2,
                timetable_issued=0,
                timetable_no_recent_publication=0,
                timetable_no_recent_row=2,
                timetable_direction_minutes=5760,
                timetable_possible_direction_minutes=5760,
            )
    days[last][15]["timetable_direction_minutes"] = 0
    _, no_timetable = render(days)
    assert any(
        "No dated timetable evidence at 15-minute" in warning
        for warning in no_timetable
    )
    assert not any(
        "No dated timetable evidence at 5-minute" in warning for warning in no_timetable
    )
    days[last][5].update(fill_time_bracketed=1, fill_time_issued=1)
    _, incomplete = render(days)
    assert any("fill_time_median_bracket_minutes" in warning for warning in incomplete)


def test_incomplete_legacy_report_is_flagged(tmp_path):
    days = load_days(tmp_path, date(2026, 11, 28))
    days[max(days)][15] = {"departure_samples": 29, "scored": 23, "predicted_space": 20}
    html, alerts = render(days)
    assert any("lacks required measurements" in x for x in alerts)
    assert "insufficient data" in html


def test_combined_exports_do_not_hide_duplicate_lead(tmp_path):
    import pytest

    (tmp_path / "2026-11-28.json").write_text(
        '[{"lead_minutes":15,"source":"candidate"},{"lead_minutes":15,"source":"published"}]'
    )
    with pytest.raises(ValueError, match="Duplicate lead"):
        load_days(tmp_path, date(2026, 11, 28))


def test_shadow_view_uses_matching_service_dates_and_resolved_polls(
    tmp_path, monkeypatch
):
    import sqlite3
    from datetime import datetime

    from backend import database
    from backend.replay import PT
    from scripts.forecast_health import load_shadow, shadow_section

    path = tmp_path / "collector.db"
    monkeypatch.setattr(database, "get_db_path", lambda: path)
    days = load_days(tmp_path, date(2026, 11, 1))
    database.init_db()
    start = datetime(2026, 10, 5, 3, tzinfo=PT)
    end = datetime(2026, 11, 2, 3, tzinfo=PT)
    with sqlite3.connect(path) as conn:
        for stamp in (
            int(start.timestamp()) - 1,
            int(start.timestamp()),
            int(end.timestamp()) - 1,
            int(end.timestamp()),
        ):
            conn.execute(
                """INSERT INTO dock_dwell_shadow VALUES(7,3,?,'Tacoma',?,?,?,'remaining-dwell-v1')""",
                (stamp, stamp + 60, stamp + 60, stamp + 180),
            )
        stamp = int(start.timestamp())
        conn.execute(
            """INSERT INTO dock_dwell_shadow VALUES(7,3,?,'Tacoma',?,?,?,'remaining-dwell-v1')""",
            (stamp, stamp + 360, stamp + 360, stamp + 480),
        )
        conn.execute(
            "INSERT INTO inbound_dwell_shadow VALUES(7,3,?,'Tacoma',?,?,'inbound-dwell-v1')",
            (stamp, stamp + 60, stamp + 360),
        )
        conn.execute(
            """INSERT INTO sailing_events(vessel_id,vessel_name,departing_terminal_id,
            arriving_terminal_id,scheduled_departure,actual_departure,delay_minutes,day_of_week,hour_of_day)
            VALUES(1,'Tacoma',7,3,?,?,5,1,3)""",
            (start.isoformat(), (start + timedelta(minutes=5)).isoformat()),
        )
    rows = {row["version"]: row for row in load_shadow(path, days)}
    assert (
        rows["remaining-dwell-v1"]["issued"] == 3
        and rows["inbound-dwell-v1"]["issued"] == 1
    )
    assert rows["remaining-dwell-v1"]["resolved"] == 2
    assert rows["remaining-dwell-v1"]["stale_dock_polls"] == 1
    inbound = rows["inbound-dwell-v1"]
    assert inbound["resolved"] == 1 and (
        inbound["published_mae"],
        inbound["matched_fixed_mae"],
        inbound["candidate_mae"],
    ) == (4, 2, 1)
    html, _ = render(days, list(rows.values()))
    assert "Seattle → Bainbridge" in html and "Inbound dwell" in html
    assert "Already departed at issue" in html
    assert "No saved shadow forecasts" in shadow_section([])


def test_vessel_fill_health_renders_real_paired_counts_and_direction_details(
    tmp_path, monkeypatch
):
    from contextlib import closing
    from datetime import datetime

    from backend.database import get_connection, init_db
    from backend.replay import PT
    from scripts.vessel_fill_health import load_vessel_fill
    from tests.test_score_vessel_fill_shadow import (
        BASE,
        archive,
        departure,
        row,
        shadow,
    )

    path = tmp_path / "ferry.db"
    monkeypatch.setattr("backend.database.get_db_path", lambda: path)
    init_db()
    scheduled = BASE + 1800
    issue = scheduled - 960
    initial = row(issue, scheduled, 20)
    later = scheduled - 10
    unpaired = scheduled + 1800
    unpaired_issue = unpaired - 1259
    with closing(get_connection()) as db, db:
        archive(db, issue + 0.2, [initial], received=issue - 1)
        shadow(db, issue + 0.2, issue - 1, initial, 0.2)
        archive(db, later + 0.2, [row(later, scheduled, 0)], received=later - 1)
        departure(db, scheduled, scheduled + 60)
        # The issue is in the decision window, but its receipt is too old for shadow.
        archive(
            db,
            unpaired_issue + 0.2,
            [row(unpaired_issue, unpaired, 20)],
            received=unpaired_issue - 2,
        )
    day = datetime.fromtimestamp(scheduled, PT).date()
    days = load_days(tmp_path, day)

    report = load_vessel_fill(path, days)
    html, warnings = render(days, vessel_fill=report)

    assert "1 paired forecast" in html and "1/28 days paired" in html
    assert "1 / 1" in html and "100.0%" in html
    assert "No resolved room calls" in html and "0 / 1" in html
    assert "Kingston → Edmonds" in html and "Daily pairing and outcomes" in html
    assert 'scope="row">Vessel-aware' in html
    assert "1 / 1 · 1 issued" in html and "No resolved calls · 0 issued" in html
    assert "Saved room calls without a matching shadow score · 1" in html
    assert not any("vessel-aware" in warning for warning in warnings)


def test_vessel_fill_latest_pair_gap_warns_and_no_data_stays_missing(
    tmp_path, monkeypatch
):
    from contextlib import closing

    from backend.database import get_connection, init_db
    from scripts.vessel_fill_health import load_vessel_fill
    from tests.test_score_vessel_fill_shadow import BASE, archive, row

    path = tmp_path / "ferry.db"
    path.touch()
    days = load_days(tmp_path, date(2026, 12, 1))
    missing_html, warnings = render(days, vessel_fill=load_vessel_fill(path, days))
    assert "lacks the tables needed" in missing_html
    assert any("pair saved outlooks" in warning for warning in warnings)

    monkeypatch.setattr("backend.database.get_db_path", lambda: path)
    init_db()
    scheduled = BASE + 1800
    issue = scheduled - 960
    with closing(get_connection()) as db, db:
        archive(db, issue + 0.2, [row(issue, scheduled, 20)], received=issue - 1)
    html, warnings = render(days, vessel_fill=load_vessel_fill(path, days))
    assert "No paired forecasts in this date range" in html
    assert "Saved room calls without a matching shadow score · 1" in html
    assert any(
        "No paired vessel-aware fill forecasts on 2026-12-01" in warning
        for warning in warnings
    )
    assert 'class="fill-comparison"' not in html


def test_position_disagreement_health_counts_only_changed_resolved_forecasts(
    tmp_path, monkeypatch
):
    from contextlib import closing
    from datetime import datetime

    from backend.database import get_connection, init_db
    from backend.drive_on import save_replay
    from backend.position_disagreement_shadow import ARTIFACT, VERSION
    from backend.replay import PT
    from scripts.position_disagreement_health import load_position_disagreement
    from tests.test_score_vessel_fill_shadow import archive, departure, row

    last = date(2026, 11, 29)
    starts = datetime(2026, 11, 29, 10, tzinfo=PT).timestamp()
    path = tmp_path / "collector.db"
    monkeypatch.setattr("backend.database.get_db_path", lambda: path)
    init_db()

    with closing(get_connection()) as db, db:
        for idx, change in enumerate(("changed", "unresolved", "missing", "empty")):
            scheduled = int(starts + idx * 3600)
            issue = scheduled - 975
            saved = dict(row(issue, scheduled, 30), departure=scheduled + 960)
            archive(db, issue + 0.25, [saved])
            if change != "unresolved":
                departure(db, scheduled, scheduled + 120)
            if change == "missing":
                continue
            proposed = (
                [
                    {
                        **{
                            key: saved[key]
                            for key in ("origin", "destination", "scheduled", "vessel")
                        },
                        "baseline": saved["departure"],
                        "departure": scheduled,
                        "reported_at": issue - 3,
                    }
                ]
                if change != "empty"
                else []
            )
            save_replay(
                db,
                ARTIFACT,
                issue,
                dict(
                    generated=issue + 0.25,
                    receipt=issue - 1,
                    version=VERSION,
                    candidates=proposed,
                ),
            )

    days = load_days(tmp_path, last)
    report = load_position_disagreement(path, days)
    counts = report["total"]
    assert counts["issued"] == 4
    assert counts["shadow_issues"] == 3
    assert counts["changed"] == 2
    assert counts["scored_changed"] == 1
    assert counts["saved_over_10m_late"] == 2
    assert counts["saved_changed_over_10m_late"] == 1
    assert counts["candidate_changed_over_10m_late"] == 0

    html, warnings = render(days, position_disagreement=report)
    assert "1 of 2 changed forecasts have a recorded departure" in html
    assert "2026-11-29 · 3 / 4" in html
    assert any(
        "shadow issues missing on 2026-11-29 · 1" in warning for warning in warnings
    )
    assert "Kingston → Edmonds" in html
    assert "100.0%" in html and "0.0%" in html


def test_position_disagreement_distinguishes_zero_changes_and_missing_history(tmp_path):
    from scripts.position_disagreement_health import position_disagreement_section

    last = date(2026, 11, 29)
    days = load_days(tmp_path, last)
    latest = dict(issued=2, shadow_issues=2, scored=2)
    report = dict(
        by_day={str(last): latest}, by_direction={}, total=latest, lead_minutes=15
    )
    html, warnings = position_disagreement_section(report, days)
    assert warnings == []
    assert "The shadow offered no earlier estimates during this period" in html
    assert "Errors on resolved changed forecasts" not in html
    assert "2026-11-29 · 2 / 2" in html
    assert "2026-11-28 · No eligible saved departures" in html

    latest = dict(issued=2, no_shadow_issue=2)
    report.update(by_day={str(last): latest}, total=latest)
    html, warnings = position_disagreement_section(report, days)
    assert warnings == [
        "No matching position-disagreement shadow issues on 2026-11-29."
    ]
    assert 'title="2026-11-29 · 0 / 2" style="height:0.0000%"' in html


def test_position_disagreement_does_not_describe_invalid_or_partial_period_as_healthy_zero(
    tmp_path,
):
    from scripts.position_disagreement_health import position_disagreement_section

    last = date(2026, 11, 29)
    days = load_days(tmp_path, last)
    invalid = dict(issued=1, shadow_issues=1, invalid_shadow=1)
    report = dict(
        by_day={str(last): invalid}, by_direction={}, total=invalid, lead_minutes=15
    )
    html, warnings = position_disagreement_section(report, days)
    assert "No usable shadow pairs during this period." in html
    assert "offered no earlier estimates during this period" not in html
    assert any("Invalid position-disagreement pairs" in warning for warning in warnings)

    good = dict(issued=1, shadow_issues=1, scored=1)
    report.update(
        by_day={str(last): good, str(last - timedelta(days=1)): invalid},
        total=dict(
            issued=3, shadow_issues=2, invalid_shadow=1, no_shadow_issue=1, scored=1
        ),
    )
    html, warnings = position_disagreement_section(report, days)
    assert warnings == []
    assert "No earlier estimates in the usable pairs." in html
    assert "Eligible departures without a usable pair · 2." in html
    assert "offered no earlier estimates during this period" not in html
