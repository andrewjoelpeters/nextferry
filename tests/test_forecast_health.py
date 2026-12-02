from datetime import date, timedelta

from scripts.forecast_health import load_days, render


def test_missing_history_is_not_zero(tmp_path):
    days = load_days(tmp_path, date(2026, 11, 28))
    html, alerts = render(days)
    assert len(alerts) == 3 and "0/28 days measured" in html and "No score" in html


def test_paired_comparison_uses_shared_denominator_and_leaves_gaps(tmp_path):
    end = date(2026, 11, 28)
    days = load_days(tmp_path, end)
    day = dict(
        decisions=100,
        paired_issues=49,
        shared_scored=40,
        known_next=80,
        shared_sailings=8,
        shared_reference=dict(scored=40, wrong_next_sailing=8, late_over_10=4),
        shared_candidate=dict(scored=40, wrong_next_sailing=2, late_over_10=0),
    )
    report = dict(
        truth="next_recorded_departure",
        daily={(end - timedelta(days=2)).isoformat(): day, end.isoformat(): day},
    )
    html, alerts = render(days, next_departure=report)
    assert "Which ferry leaves next?" in html
    assert "40 of 80 decisions" in html
    assert "2 of 28 service days scored" in html
    assert "20.0% of 40 shared decisions" in html
    assert "5.0% of 40 shared decisions" in html
    assert "M45.00,15.00 M430.00,15.00" in html
    assert "<td>8 / 2</td>" in html and "<td>4 / 0</td>" in html
    assert html.count('<td colspan="5">No report</td>') == 26
    assert all("No shared next-departure outcomes" not in warning for warning in alerts)
    del report["daily"][end.isoformat()]
    html, alerts = render(days, next_departure=report)
    assert f"No shared next-departure outcomes for {end}." in alerts
    assert "Latest scored day 2026-11-26" in html
    report["daily"][end.isoformat()] = dict(
        day,
        shared_scored=0,
        shared_sailings=0,
        shared_reference=dict(scored=0, wrong_next_sailing=0, late_over_10=0),
        shared_candidate=dict(scored=0, wrong_next_sailing=0, late_over_10=0),
    )
    html, _ = render(days, next_departure=report)
    assert html.count('<td colspan="5">No report</td>') == 26
    assert "<td>No shared scores</td>" in html


def test_paired_examples_preserve_fractional_clock_and_escape_vessel(tmp_path):
    end = date(2026, 11, 28)
    days = load_days(tmp_path, end)
    sample = dict(scored=1, wrong_next_sailing=1, late_over_10=0)
    report = dict(
        truth="next_recorded_departure",
        loading_order_shadow=True,
        daily={
            end.isoformat(): dict(
                decisions=1,
                paired_issues=1,
                shared_scored=1,
                known_next=1,
                shared_sailings=1,
                shared_reference=sample,
                shared_candidate=sample,
            )
        },
        examples={
            end.isoformat(): [
                dict(
                    direction=[3, 7],
                    decision=1795979400,
                    issue=1795979399,
                    recorded=(1795980000.5, 1795979950, "<Vessel>"),
                    reference=(1795980002, 1795979960, "Tacoma"),
                    candidate=(1795980003, 1795979960, "Tacoma"),
                    flags=dict(reference=["wrong_next_sailing"], candidate=[]),
                )
            ]
        },
    )
    html, _ = render(days, next_departure=report)
    assert "<summary>Bainbridge to Seattle" in html
    assert ".5 AM PST" in html and "&lt;Vessel&gt;" in html
    assert html.count('<text x="237.5" y="141" text-anchor="middle">Nov 28</text>') == 2
    assert "Loading-order shadow" in html
    report["daily"][end.isoformat()]["shared_candidate"] = dict(sample, scored=0)
    import pytest

    with pytest.raises(ValueError, match="Invalid paired departure counts"):
        render(days, next_departure=report)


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
            row.update(departure_issued=14, departure_late_over_2=0)
    days[last][15]["departure_late_over_2"] = 2
    with_departure, warnings = render(days)
    assert "<td>10 / 14</td><td>2 / 10</td><td>0 / 10</td>" in with_departure
    assert any("15-minute departure misses (>2 min) rate 20.0%" in w for w in warnings)
    assert not any(
        w.startswith("5-minute departure misses (>2 min) rate") for w in warnings
    )
    days[last][15].update(
        score_scope="latest_outlook",
        outlook_missing_at_cutoff=3,
        assignment_absent_from_outlook=4,
    )
    scoped, warnings = render(days)
    assert "<td>Latest outlook</td><td>3</td><td>4</td>" in scoped
    assert not any(
        w.startswith("15-minute departure misses (>2 min) rate") for w in warnings
    )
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
    del days[last][15]["departure_issued"]
    days[last][15]["departure_late_over_2"] = None
    _, unavailable = render(days)
    assert any(
        "departure_issued, departure_late_over_2" in warning for warning in unavailable
    )
    assert not any(
        "15-minute departure misses (>2 min) rate" in warning for warning in unavailable
    )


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


def test_public_evidence_distinguishes_poll_failures_and_repeated_observations(
    tmp_path,
):
    import sqlite3
    from contextlib import closing
    from datetime import datetime

    from backend.replay import PT
    from scripts.forecast_health import load_public_feeds

    day = date(2026, 10, 31)
    start = int(datetime(2026, 10, 31, 3, tzinfo=PT).timestamp())
    with closing(sqlite3.connect(tmp_path / "wsf-bulletins.db")) as db, db:
        db.execute("CREATE TABLE bulletin_polls(received_ms, revision_ms)")
        db.executemany(
            "INSERT INTO bulletin_polls VALUES (?, ?)",
            [
                (start * 1000, 1),
                ((start + 300) * 1000, 1),
                ((start + 600) * 1000, None),
                ((start + 90000) * 1000, 2),
            ],
        )
    with closing(sqlite3.connect(tmp_path / "kingston-cameras.db")) as db, db:
        db.execute("CREATE TABLE camera_polls(camera, received_at, digest)")
        db.executemany(
            "INSERT INTO camera_polls VALUES (?, ?, ?)",
            [
                ("lindvog", start + 10, "jpeg"),
                ("lindvog", start + 310, "jpeg"),
                ("barber", start + 12, None),
                ("terminal", start - 1, "outside"),
            ],
        )
        db.executemany(
            "INSERT INTO camera_polls VALUES (?, ?, ?)",
            [
                ("toll_booths", stamp, "repeated")
                for stamp in reversed(range(start, start + 90000, 300))
            ],
        )
    feeds = load_public_feeds(tmp_path, day)
    assert feeds["WSF alert feed"] == dict(
        polls=3,
        failures=1,
        distinct=1,
        last_success=start + 300,
        repeated_minutes=None,
        gap_minutes=1495,
    )
    assert feeds["Camera · lindvog"]["distinct"] == 1
    assert feeds["Camera · toll booths"]["gap_minutes"] == 5
    assert feeds["Camera · toll booths"]["repeated_minutes"] == 1495
    assert feeds["Camera · barber"]["last_success"] is None
    assert feeds["Camera · terminal"]["polls"] == 0
    html, warnings = render(load_days(tmp_path, day), public_feeds=feeds)
    assert "Distinct revisions or images" in html
    assert "<td>5.0</td><td>1495.0</td>" in html
    assert "Camera · terminal: no archived polls" in html
    assert any("1495.0 minutes without a successful receipt" in w for w in warnings)
    assert any("same image bytes received over 1495.0 minutes" in w for w in warnings)
    feeds["WSF alert feed"]["gap_minutes"] = 10.01
    _, warnings = render(load_days(tmp_path, day), public_feeds=feeds)
    assert not any("WSF alert feed" in w for w in warnings)
