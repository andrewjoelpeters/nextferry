from datetime import datetime
from types import SimpleNamespace as S

from backend.database import get_connection, init_db
from backend.drive_on import build_outlook, forecast, outcome, record_outlook


def test_forecast_decline_stable_swap_and_late():
    assert forecast([(0, 30), (300, 20), (600, 10)], 600, 1400) == ("filling", 900)
    assert forecast([(0, 70), (300, 70), (600, 70)], 600, 1400) == ("space", None)
    assert forecast([(0, 70), (300, 70), (600, 70)], 600, 3600) == ("unknown", None)
    assert forecast([(0, 30), (300, 20), (600, 50)], 600, 1400) == ("unknown", None)
    assert forecast([(0, 0)], 600, 1400) == ("unknown", None)
    assert forecast([(0, 30), (300, 20), (600, 10)], 600, 590) == ("unknown", None)


def test_outcome_requires_positive_coverage_through_actual_departure():
    assert outcome([(900, 6)], 800, 1900) == (None, None)
    assert outcome([(900, 6), (1100, 0)], 800, 1900) == (True, 1100)
    assert outcome([(900, 6), (1100, 4)], 800, 1150) == (False, None)
    assert outcome([(900, 6), (2000, 4)], 800, 2050) == (None, None)


def test_real_late_boat_replay_keeps_last_valid_observation(tmp_path, monkeypatch):
    import json
    from pathlib import Path

    fixture = json.loads(
        (Path(__file__).parent / "fixtures/wenatchee-2026-06-21.json").read_text()
    )
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "replay.db")
    init_db()
    conn = get_connection()
    dep = datetime.fromisoformat(fixture["scheduled"])
    sailing = S(
        scheduled_departure=dep,
        vessel_name="Wenatchee",
        delay_in_minutes=10,
        departed=False,
    )
    routes = [
        S(
            schedules=[
                S(departing_terminal_id=3, arriving_terminal_id=7, times=[sailing])
            ]
        )
    ]
    for stamp, n, cap in fixture["observations"]:
        if n < 0:
            continue
        t = int(datetime.fromisoformat(stamp).timestamp())
        arrival = S(
            terminal_id=7,
            display_drive_up_space=True,
            drive_up_space_count=n,
            max_space_count=cap,
        )
        boat = S(
            departure=dep,
            vessel_name="Wenatchee",
            is_cancelled=False,
            space_for_arrival_terminals=[arrival],
        )
        terminals = [S(terminal_id=3, departing_spaces=[boat])]
        result = build_outlook(conn, routes, terminals, t)
        record_outlook(conn, result)
    now = int(dep.timestamp()) + 300
    late = build_outlook(conn, routes, [], now)[0]
    assert late["remaining"] is None and late["state"] == "unknown"
    assert late["points"][-1] == (t, n)
    arrival.display_drive_up_space = False
    arrival.drive_up_space_count = 0
    hidden = build_outlook(conn, routes, terminals, now)[0]
    assert hidden["remaining"] is None and hidden["availability"] == "withheld"
    sailing.vessel_name = "Tacoma"
    assert build_outlook(conn, routes, terminals, now)[0]["points"] == []
    conn.close()


def test_replay_uses_only_published_revisions_available_at_the_time(
    tmp_path, monkeypatch
):
    from backend.drive_on import load_replay, save_replay

    monkeypatch.setattr(
        "backend.database.get_db_path", lambda: tmp_path / "recorded.db"
    )
    init_db()
    conn = get_connection()
    save_replay(conn, "timetable", 20, {"days": {"old": []}})
    save_replay(conn, "outlook", 25, {"now": 25})
    save_replay(conn, "timetable", 30, {"days": {"new": []}})
    assert load_replay(conn, 28) == {"live": {"now": 25}, "week": {"old": []}}
    conn.close()


def test_week_uses_pacific_service_date_before_3am(monkeypatch):
    from backend import timetable
    from backend.replay import PT

    calls = []
    monkeypatch.setattr(
        timetable, "current_time", lambda: datetime(2026, 11, 29, 1, 15, tzinfo=PT)
    )

    def lookup(route, date):
        calls.append((route, date))
        return []

    monkeypatch.setattr(timetable, "get_schedule_for_date", lookup)
    days = timetable.build_week()["days"]
    assert (
        list(days)[:2] == ["2026-11-27", "2026-11-28"]
        and list(days)[-1] == "2026-12-04"
    )
    assert len(calls) == 16


def test_yesterday_reuses_published_schedule_and_exact_observed_departure(
    tmp_path, monkeypatch
):
    from datetime import timedelta

    from backend import timetable
    from backend.drive_on import save_replay
    from backend.replay import PT

    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "history.db")
    init_db()
    now = datetime(2026, 11, 29, 4, tzinfo=PT)
    # An after-midnight departure is still on November 28's service schedule.
    dep = now.replace(hour=1)
    actual = dep + timedelta(minutes=8)
    scheduled = int(dep.timestamp())
    row = dict(origin=3, destination=7, scheduled=scheduled, vessel="Spokane")
    archived = [row, dict(row, vessel="Tacoma"), dict(row, origin=7, destination=3)]
    calls = []
    monkeypatch.setattr(timetable, "current_time", lambda: now)
    monkeypatch.setattr(
        timetable, "get_schedule_for_date", lambda route, day: calls.append(day) or []
    )
    conn = get_connection()
    save_replay(conn, "timetable", scheduled - 3600, {"days": {"2026-11-28": archived}})
    conn.execute(
        "INSERT INTO sailing_events(vessel_id,vessel_name,departing_terminal_id,arriving_terminal_id,scheduled_departure,actual_departure,delay_minutes,day_of_week,hour_of_day) VALUES(62,'Spokane',3,7,?,?,8,0,1)",
        (dep.isoformat(), actual.isoformat()),
    )
    days = timetable.build_week(conn)["days"]
    assert days["2026-11-28"] == [
        dict(row, actual_departure=int(actual.timestamp())),
        *archived[1:],
    ]
    assert len(calls) == 14 and min(calls) == now.date()
    conn.close()


def test_published_backtest_leaves_missing_outcomes_unscored(tmp_path, monkeypatch):
    from datetime import timedelta

    from backend.drive_on_evaluation import score
    from backend.replay import PT

    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "scores.db")
    init_db()
    conn = get_connection()
    dep = datetime(2026, 6, 21, 15, tzinfo=PT)
    for i in range(2):
        d = dep + timedelta(hours=i)
        ts = int(d.timestamp())
        base = dict(
            origin=3,
            destination=7,
            vessel="Wenatchee",
            scheduled=ts,
            capacity=197,
            departure=ts + 300,
            version="test",
        )
        past = dict(
            base,
            observed=ts - 900,
            state="space",
            remaining=5,
            fill=None,
            availability="reported",
        )
        future = dict(
            base,
            observed=ts - 300,
            state="full" if i else "unknown",
            remaining=0 if i else None,
            fill=None,
            availability="reported" if i else "missing",
        )
        record_outlook(conn, [past, future])
        conn.execute(
            "INSERT INTO sailing_events(vessel_id,vessel_name,departing_terminal_id,arriving_terminal_id,scheduled_departure,actual_departure,delay_minutes,day_of_week,hour_of_day) VALUES(?,?,?,?,?,?,6,0,15)",
            (
                1,
                "Wenatchee",
                3,
                7,
                d.isoformat(),
                (d + timedelta(minutes=6)).isoformat(),
            ),
        )
    stats = score(conn)
    assert (
        stats["scored"] == 1
        and stats["false_reassurance"] == 1
        and stats["unresolved"] == 1
    )
    assert stats["departure_mae_minutes"] == 1
    conn.close()


def test_drive_on_entry_uses_only_local_collector_artifacts(
    client, tmp_path, monkeypatch
):
    monkeypatch.setenv("NEXTFERRY_LIVE_DIR", str(tmp_path))
    assert client.get("/live/outlook.json").status_code == 503
    (tmp_path / "outlook.json").write_text('{"sailings":[]}')
    home = client.get("/").text
    assert 'id="sailings-link"' in home
    assert 'class="tab-button">Timetable' not in home
    planner = client.get("/drive-on").text
    assert 'aria-label="Full timetable"' in planner
    assert 'id="sailings-link" href="/"' in planner
    assert "← Upcoming sailings" not in planner
    assert 'id="map"' in client.get("/map").text
    assert client.get("/live/outlook.json").json() == {"sailings": []}
    assert client.get("/live/ferry.db").status_code == 404


def test_reacquiring_signal_breaks_chart_and_forecast():
    from backend.drive_on import observation_segments

    points, breaks, segment = observation_segments(
        [(0, 24, 100), (300, 16, 100), (600, None, 100), (660, 8, 100)], 100
    )
    assert breaks == [660]
    assert forecast(points[segment:], 660, 1200) == ("unknown", None)


def test_timetable_preserves_only_credible_published_arrivals():
    from backend.serializers import RawDeparture
    from backend.timetable import timetable_rows

    departure = "2026-11-28T23:50:00-08:00"
    next_day = "2026-11-29T00:25:00-08:00"
    for arrival in (
        next_day,
        "2026-11-29T08:25:00Z",
        None,
        departure,
        "bad",
        "/Date(-62135596800000)/",
        "2026-11-29T00:25:00",
    ):
        sailing = RawDeparture.model_validate(
            dict(
                DepartingTime=departure,
                ArrivingTime=arrival,
                VesselName="Spokane",
                VesselPositionNum=1,
            )
        )
        [row] = timetable_rows(
            [[S(departing_terminal_id=3, arriving_terminal_id=7, times=[sailing])]]
        )
        assert row["scheduled"] == int(datetime.fromisoformat(departure).timestamp())
        if arrival in (next_day, "2026-11-29T08:25:00Z"):
            assert sailing.scheduled_arrival.hour == 0
            assert row["scheduled_arrival"] == int(
                datetime.fromisoformat(next_day).timestamp()
            )
        else:
            assert "scheduled_arrival" not in row
