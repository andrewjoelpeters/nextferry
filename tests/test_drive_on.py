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
        vessel_at_dock=True,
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
            vessel_id=37,
            is_cancelled=False,
            space_for_arrival_terminals=[arrival],
        )
        terminals = [S(terminal_id=3, departing_spaces=[boat])]
        result = build_outlook(conn, routes, terminals, t)
        record_outlook(conn, result)
    now = int(dep.timestamp()) + 300
    late = build_outlook(conn, routes, [], now)[0]
    assert late["remaining"] is None and late["state"] == "unknown"
    assert "dock_observed" not in late
    sailing.vessel_observed_at = datetime.fromtimestamp(now - 60, dep.tzinfo)
    assert build_outlook(conn, routes, [], now)[0]["dock_observed"] == now - 60
    assert "dock_observed" not in build_outlook(conn, routes, [], now + 121)[0]
    assert late["points"][-1] == (t, n)
    arrival.display_drive_up_space = False
    arrival.drive_up_space_count = 0
    hidden = build_outlook(conn, routes, terminals, now)[0]
    assert hidden["remaining"] is None and hidden["availability"] == "withheld"
    shadow_row = build_outlook(conn, routes, [], int(dep.timestamp()) + 600)[0]
    assert shadow_row["dock_candidate"] == shadow_row["departure"] + 120
    record_outlook(conn, [shadow_row])
    assert (
        conn.execute("SELECT candidate-departure FROM dock_dwell_shadow").fetchone()[0]
        == 120
    )
    from scripts.backtest_overdue_dock import prospective

    assert prospective(conn)[0]["resolved"] == 0
    conn.execute(
        """INSERT INTO sailing_events(vessel_id,vessel_name,departing_terminal_id,
        arriving_terminal_id,scheduled_departure,actual_departure,delay_minutes,
        day_of_week,hour_of_day) VALUES(37,'Wenatchee',3,7,?,?,22,0,15)""",
        (
            dep.isoformat(),
            datetime.fromtimestamp(int(dep.timestamp()) + 1320, dep.tzinfo).isoformat(),
        ),
    )
    scored = prospective(conn)[0]
    assert (
        scored["resolved"] == 1
        and scored["published_mae"] == 12
        and scored["candidate_mae"] == 10
    )
    earlier = datetime.fromtimestamp(int(dep.timestamp()) + 500, dep.tzinfo)
    conn.execute("UPDATE sailing_events SET actual_departure=?", (earlier.isoformat(),))
    assert prospective(conn)[0]["stale_dock_polls"] == 1
    record_outlook(
        conn, [dict(shadow_row, vessel="Tacoma", observed=int(dep.timestamp()) + 550)]
    )
    scored = next(r for r in prospective(conn) if r["issued"] == 2)
    assert scored["resolved"] == 0
    sailing.vessel_at_dock = False
    underway = build_outlook(conn, routes, [], int(dep.timestamp()) + 600)[0]
    assert "dock_observed" not in underway
    assert "dock_candidate" not in underway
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
    empty = score(conn, since=ts + 86400)
    assert empty["sailings"] == empty["already_full"] == empty["abstained"] == 0
    assert empty["issued_fraction"] is None
    stats = score(conn)
    assert (
        stats["scored"] == 1
        and stats["false_reassurance"] == 1
        and stats["unresolved"] == 1
    )
    assert stats["departure_mae_minutes"] == 1
    assert stats["departure_issued"] == stats["departure_samples"] == 2
    for seconds, expected in [(120, 0), (121, 2)]:
        conn.execute(
            "UPDATE drive_on_history SET departure=scheduled+360+?", (seconds,)
        )
        assert score(conn)["departure_late_over_2"] == expected
    conn.execute("UPDATE drive_on_history SET departure=scheduled+300")

    conn.execute(
        "UPDATE drive_on_history SET state='tight',fill=departure+60 WHERE state='space'"
    )
    sensitive = score(conn)
    assert sensitive["conditional_issued"] == 2 and sensitive["conditional_scored"] == 1
    assert sensitive["conditional_reached_projection_full"] == 1
    assert sensitive["conditional_zero_by_original_estimate"] == 1
    conn.execute(
        "UPDATE drive_on_history SET state='space',fill=NULL WHERE state='tight'"
    )

    assert stats["issued_fraction"] == 1 and stats["scored_fraction"] == 0.5
    assert stats["false_room_fraction"] == 1 and stats["false_full_fraction"] is None
    assert stats["departure_bias_minutes"] == -1
    for seconds, late, early in [(600, 0, 0), (601, 2, 0), (-600, 0, 0), (-601, 0, 2)]:
        conn.execute(
            "UPDATE drive_on_history SET departure=scheduled+360+?", (seconds,)
        )
        tails = score(conn)
        assert (tails["departure_late_over_10"], tails["departure_early_over_10"]) == (
            late,
            early,
        )
    # Two boats with the same name/assignment can leave contradictory event
    # records. Neither record can decide whether this forecast was eligible.
    for reverse in ("OFF", "ON"):
        conn.execute("PRAGMA reverse_unordered_selects=" + reverse)
        conn.execute(
            """INSERT INTO sailing_events(vessel_id,vessel_name,departing_terminal_id,
            arriving_terminal_id,scheduled_departure,actual_departure,delay_minutes,day_of_week,hour_of_day)
            VALUES(99,'Wenatchee',3,7,?,?,-20,0,15)""",
            (d.isoformat(), (d - timedelta(minutes=20)).isoformat()),
        )
        conflicted = score(conn)
        assert conflicted["eligible"] == 2 and conflicted["unresolved"] == 2
        assert conflicted["departure_issued"] == 2
        assert conflicted["departure_samples"] == 1
        conn.execute("DELETE FROM sailing_events WHERE vessel_id=99")
    conn.execute("PRAGMA reverse_unordered_selects=OFF")
    # An intervening reassignment invalidates the otherwise apparent full outcome.
    record_outlook(conn, [dict(past, vessel="Tacoma", observed=ts - 600, remaining=80)])
    swapped = score(conn)
    assert swapped.get("scored", 0) == 0 and swapped["unresolved"] == 2
    assert swapped["departure_samples"] == 1
    conn.execute(
        "UPDATE sailing_events SET actual_departure=? WHERE scheduled_departure=?",
        ((d - timedelta(minutes=15)).isoformat(), d.isoformat()),
    )
    early = score(conn)
    assert early["departed_by_cutoff"] == 1 and early["eligible"] == 2
    conn.execute("UPDATE drive_on_history SET state='cancelled'")
    cancelled = score(conn)
    assert cancelled["departure_issued"] == cancelled["departure_samples"] == 0
    assert early["issued_fraction"] == 0.5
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


def _capacity_sailing(epoch, vessel="Wenatchee"):
    from backend.replay import PT

    return S(
        scheduled_departure=datetime.fromtimestamp(epoch, PT),
        vessel_name=vessel,
        departed=False,
        vessel_at_dock=True,
        delay_in_minutes=0,
    )


def _capacity_routes(*sailings):
    return [
        S(
            schedules=[
                S(departing_terminal_id=3, arriving_terminal_id=7, times=sailings)
            ]
        )
    ]


def _capacity_terminal(sailing, remaining, *, vessel_id=37, cancelled=False):
    arrival = S(
        terminal_id=7,
        terminal_name="Seattle",
        drive_up_space_count=remaining,
        display_drive_up_space=True,
        max_space_count=197,
        reservable_space_count=None,
    )
    return S(
        terminal_id=3,
        terminal_name="Bainbridge",
        departing_spaces=[
            S(
                departure=sailing.scheduled_departure,
                vessel_id=vessel_id,
                vessel_name=sailing.vessel_name,
                is_cancelled=cancelled,
                space_for_arrival_terminals=[arrival],
            )
        ],
    )


def test_wenatchee_midnight_space_belongs_to_its_own_sailing(tmp_path, monkeypatch):
    """Archived Nov 28, 2026: WSDOT withdrew the 22:30 count and continued publishing midnight."""
    from backend.database import get_departed_sailing_space
    from backend.sailing_space import build_sailing_space_lookup

    monkeypatch.setattr(
        "backend.database.get_db_path", lambda: tmp_path / "midnight.db"
    )
    init_db()
    late, midnight = _capacity_sailing(1795933800), _capacity_sailing(1795939200)
    routes = _capacity_routes(late, midnight)
    with get_connection() as conn:
        for t, sailing, n in [
            (1795933891, late, 160),
            (1795933950, late, 160),
            (1795934891, midnight, 188),
            (1795934940, midnight, 188),
        ]:
            feed = [_capacity_terminal(sailing, n)]
            rows = build_outlook(conn, routes, feed, t)
            record_outlook(conn, rows)
    assert rows[0]["remaining"] is None and rows[0]["points"][-1] == (1795933950, 160)
    assert rows[1]["remaining"] == 188 and rows[1]["points"] == [
        (1795934891, 188),
        (1795934940, 188),
    ]
    assert rows[0]["service_day"] == rows[1]["service_day"]
    assert list(build_sailing_space_lookup(feed)) == [(3, 7, 1795939200, "Wenatchee")]
    last_report = get_departed_sailing_space(
        3,
        late.scheduled_departure.isoformat(),
        arriving_terminal_id=7,
        vessel_name="Wenatchee",
        actual_departure=datetime.fromtimestamp(
            1795934000, late.scheduled_departure.tzinfo
        ),
    )
    assert last_report == {
        "max_space_count": 197,
        "drive_up_space_count": 160,
        "observed": 1795933950,
    }


def test_duplicate_conflicting_and_reassigned_reports_do_not_leak(
    tmp_path, monkeypatch
):
    from backend.data_collector import flatten_sailing_space
    from backend.sailing_space import build_sailing_space_lookup

    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "swap.db")
    init_db()
    sailing, replacement = (
        _capacity_sailing(1800000000),
        _capacity_sailing(1800000000, "Tacoma"),
    )
    now = 1800000000 - 600
    routes = _capacity_routes(sailing)
    count = _capacity_terminal(sailing, 0)
    with get_connection() as conn:
        for conflict in [
            _capacity_terminal(sailing, 18),
            _capacity_terminal(sailing, 0, cancelled=True),
            _capacity_terminal(sailing, 0, vessel_id=99),
            _capacity_terminal(replacement, 17),
        ]:
            for feed in [[count, conflict, count], [conflict, count]]:
                assert not build_sailing_space_lookup(feed)
                assert not flatten_sailing_space(feed)
                ambiguous = build_outlook(conn, routes, feed, now)[0]
                assert ambiguous["availability"] == "ambiguous"
                assert ambiguous["remaining"] is None and not ambiguous["points"]
        duplicates = [count, count]
        assert len(flatten_sailing_space(duplicates)) == 1
        full = build_outlook(conn, routes, duplicates, now)
        assert full[0]["state"] == "full"
        record_outlook(conn, full)
        during_swap = build_outlook(
            conn,
            _capacity_routes(replacement),
            [_capacity_terminal(replacement, 19)],
            now + 30,
        )
        record_outlook(conn, during_swap)
        restored = build_outlook(conn, routes, [], now + 60)[0]
        assert not restored["points"]
        record_outlook(conn, build_outlook(conn, routes, [count], now + 90))
        record_outlook(
            conn,
            build_outlook(
                conn, routes, [count, _capacity_terminal(sailing, 18)], now + 120
            ),
        )
        assert not build_outlook(conn, routes, [], now + 150)[0]["points"]


def test_matching_space_reports_during_repeated_pacific_hour():
    from backend.replay import PT
    from backend.sailing_space import build_sailing_space_lookup

    # The two 01:30 departures on the fall DST change are an hour apart.
    first = datetime(2026, 11, 1, 1, 30, tzinfo=PT)
    earlier, later = (
        _capacity_sailing(int(first.replace(fold=fold).timestamp())) for fold in (0, 1)
    )
    counts = build_sailing_space_lookup(
        [_capacity_terminal(earlier, 1), _capacity_terminal(later, 0)]
    )
    assert {
        slot[2]: report["drive_up_space_count"] for slot, report in counts.items()
    } == {
        int(earlier.scheduled_departure.timestamp()): 1,
        int(later.scheduled_departure.timestamp()): 0,
    }


def test_overdue_archive_uses_pacific_for_bare_polls(tmp_path, monkeypatch):
    from scripts.backtest_overdue_dock import samples

    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "dock.db")
    init_db()
    conn = get_connection()
    conn.execute("""INSERT INTO sailing_events(vessel_id,vessel_name,departing_terminal_id,
      arriving_terminal_id,scheduled_departure,actual_departure,delay_minutes,day_of_week,hour_of_day)
      VALUES(1,'A',3,7,'2026-07-01T09:45:00-07:00','2026-07-01T10:02:00-07:00',17,3,9)""")
    conn.execute("""INSERT INTO vessel_snapshots(vessel_id,vessel_name,departing_terminal_id,arriving_terminal_id,
      scheduled_departure,collected_at,route_abbrev,in_service,at_dock)
      VALUES(1,'A',3,7,'2026-07-01T09:45:00-07:00','2026-07-01T10:00:31','sea-bi',1,1)""")
    _, _, _, clock, actual = next(samples(conn))
    assert actual - clock == 120
    conn.close()


def test_fill_explanation_uses_only_observations_in_current_loading_window():
    from backend.drive_on import forecast_with_evidence

    points = [(0, 1), (300, 40), (600, 25), (900, 10)]
    state, fill, evidence = forecast_with_evidence(points, 900, 1800)
    assert (state, fill) == ("filling", 1100)
    assert evidence == {
        "reason": "depletes_before_departure",
        "first_observed": 300,
        "last_observed": 900,
        "readings": 3,
        "departure": 1800,
        "spaces_per_minute": 3,
    }
    assert forecast_with_evidence(points, 1100, 1800)[2] == {
        "reason": "no_fresh_reading"
    }


def test_near_zero_after_departure_is_a_conditional_forecast():
    from backend.drive_on import forecast_with_evidence

    # Three observations imply one space per minute and a zero at t=1500.
    points = [(0, 25), (300, 20), (600, 15)]
    assert forecast_with_evidence(points, 600, 1200) == (
        "tight",
        1500,
        dict(
            first_observed=0,
            last_observed=600,
            readings=3,
            departure=1200,
            spaces_per_minute=1,
            reason="sensitive_to_departure",
        ),
    )
    assert forecast(points, 600, 1199)[0] == "space"
    assert forecast(points, 600, 1500)[0] == "filling"


def test_time_to_fill_is_bracketed_only_on_contiguous_valid_deck_readings():
    from backend.drive_on_evaluation import fill_bracket

    assert fill_bracket([(160, 3, 10), (220, 0, 10)], 100, 220, 10) == (160, 220)
    assert fill_bracket([(520, 0, 10)], 100, 520, 10) == (100, 520)
    assert fill_bracket([(521, 0, 10)], 100, 521, 10) is None
    for invalid in [(130, None, 10), (130, 11, 10), (130, 3, 20)]:
        assert fill_bracket([invalid, (160, 0, 10)], 100, 160, 10) is None


def test_inbound_dwell_records_only_an_asof_return_and_scores_the_saved_pair(
    tmp_path, monkeypatch
):
    from backend.inbound_dwell import features
    from backend.replay import PT
    from scripts.backtest_overdue_dock import prospective

    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "inbound.db")
    init_db()
    conn = get_connection()
    now = int(datetime(2026, 7, 3, 15, tzinfo=PT).timestamp())

    def stamp(t):
        return datetime.fromtimestamp(t, PT).isoformat()

    row = dict(
        origin=7,
        destination=3,
        scheduled=now - 300,
        vessel="Tacoma",
        observed=now,
        departure=now,
        version="test",
        state="unknown",
        remaining=None,
        capacity=None,
        fill=None,
        availability="missing",
        dock_candidate=now + 120,
        dock_vessel_id=11,
    )
    assert (
        features(7, 3, now - 300, now, (7, 3, now - 3000, now - 2000, now - 600))
        is None
    )
    assert (
        features(7, 3, now - 300, now, (3, 7, now - 3000, now - 2000, now + 5)) is None
    )
    for seconds in (-600, 60):
        conn.execute(
            """INSERT INTO vessel_snapshots
          (vessel_id,vessel_name,in_service,at_dock,departing_terminal_id,arriving_terminal_id,
           scheduled_departure,left_dock,collected_at) VALUES(11,'Tacoma',1,0,3,7,?,?,?)""",
            (
                stamp(now - 3300),
                stamp(now - 2100 if seconds < 0 else now - 200),
                stamp(now + seconds),
            ),
        )
    record_outlook(conn, [row])
    record_outlook(conn, [row])
    [saved] = conn.execute("SELECT candidate FROM inbound_dwell_shadow").fetchall()
    assert saved[0] == now + 8 * 60
    conn.execute(
        """INSERT INTO sailing_events(vessel_id,vessel_name,departing_terminal_id,
        arriving_terminal_id,scheduled_departure,actual_departure,delay_minutes,day_of_week,hour_of_day)
        VALUES(11,'Tacoma',7,3,?,?,12,0,15)""",
        (stamp(now - 300), stamp(now + 420)),
    )
    scored = {r["version"]: r for r in prospective(conn)}
    assert scored["inbound-dwell-v1"]["candidate_mae"] == 1
    assert scored["remaining-dwell-v1"]["candidate_mae"] == 5
    assert scored["inbound-dwell-v1"]["matched_fixed_mae"] == 5
    from backend.inbound_dwell import live_candidate
    from scripts.benchmark_inbound_dwell import observations

    def replay_band():
        return [r[4] for r in observations(conn) if r[2] == now]

    conn.execute(
        """INSERT INTO vessel_snapshots
        (vessel_id,vessel_name,in_service,at_dock,route_abbrev,departing_terminal_id,arriving_terminal_id,
         scheduled_departure,collected_at) VALUES(11,'Tacoma',1,1,'sea-bi',7,3,?,?)""",
        (stamp(now - 300), stamp(now)),
    )
    assert replay_band() == [("sea-bi", 0, 2)]
    # An unzoned receipt is ambiguous in the legacy archive.
    conn.execute(
        """INSERT INTO vessel_snapshots
        (vessel_id,vessel_name,in_service,at_dock,departing_terminal_id,arriving_terminal_id,
         scheduled_departure,left_dock,collected_at) VALUES(11,'Tacoma',1,0,7,3,?,?,?)""",
        (
            stamp(now - 3300),
            stamp(now - 2100),
            datetime.fromtimestamp(now - 100, PT).replace(tzinfo=None).isoformat(),
        ),
    )
    assert replay_band() == [("sea-bi", 0, 2)] and live_candidate(conn, row) == saved[0]
    # Another record sharing the latest receipt second makes its order indeterminate.
    conn.execute(
        """INSERT INTO vessel_snapshots
        (vessel_id,vessel_name,in_service,at_dock,departing_terminal_id,arriving_terminal_id,
         scheduled_departure,left_dock,collected_at) VALUES(11,'Tacoma',1,0,3,7,?,?,?)""",
        (
            stamp(now - 3300),
            stamp(now - 2100),
            datetime.fromtimestamp(now - 600, PT)
            .replace(microsecond=500000)
            .isoformat(),
        ),
    )
    assert replay_band() == [None] and live_candidate(conn, row) is None
    conn.execute("DROP TABLE inbound_dwell_shadow")
    assert len(prospective(conn)) == 1
    conn.close()


def test_daily_score_uses_the_latest_complete_outlook_at_each_cutoff(
    tmp_path, monkeypatch
):
    import json
    from contextlib import closing
    from datetime import timedelta

    from backend.drive_on import save_replay
    from backend.drive_on_evaluation import daily_report, score
    from backend.replay import PT

    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "scores.db")
    init_db()
    scheduled = datetime(2026, 11, 29, 15, tzinfo=PT)
    dep = int(scheduled.timestamp())
    earlier, latest = dep - 960, dep - 900
    base = dict(
        origin=3,
        destination=7,
        vessel="Wenatchee",
        scheduled=dep,
        remaining=15,
        capacity=197,
        departure=dep,
        state="space",
        fill=None,
        version="test",
        availability="reported",
    )
    first = dict(base, observed=earlier)
    with closing(get_connection()) as db:
        record_outlook(db, [first])
        save_replay(db, "outlook", earlier, {"now": earlier, "sailings": [first]})
        # A replaced replay in the same second can leave a history row behind.
        record_outlook(db, [dict(base, observed=latest)])
        save_replay(db, "outlook", latest, {"now": latest, "sailings": []})
        # This restoration arrived after the requested 15-minute cutoff.
        restored = dict(base, observed=latest + 1)
        record_outlook(db, [restored])
        save_replay(
            db, "outlook", latest + 1, {"now": latest + 1, "sailings": [restored]}
        )
        assert score(db)["departure_issued"] == 1
        assert score(db, lead=16, outlooks={earlier: [first]})["departure_issued"] == 1

        second = scheduled + timedelta(hours=1)
        next_dep = int(second.timestamp())
        next_row = dict(base, scheduled=next_dep, departure=next_dep + 60)
        save_replay(
            db,
            "timetable",
            earlier,
            {
                "days": {"2026-11-29": [base, next_row]},
            },
        )
        for offset in (-900, -600, -300, -30):
            stamp = next_dep + offset
            row = dict(next_row, observed=stamp)
            stale = dict(row, departure=next_dep + 600)
            if offset == -600:
                stale.update(state="full", remaining=0)
            record_outlook(db, [stale])
            save_replay(db, "outlook", stamp, {"now": stamp, "sailings": [row]})
        db.execute(
            """INSERT INTO sailing_events(vessel_id,vessel_name,departing_terminal_id,
            arriving_terminal_id,scheduled_departure,actual_departure,delay_minutes,
            day_of_week,hour_of_day) VALUES(1,'Wenatchee',3,7,?,?,0,0,16)""",
            (second.isoformat(), second.isoformat()),
        )
        daily_report(db, scheduled + timedelta(days=1), tmp_path)
        rows = {
            r["lead_minutes"]: r
            for r in json.loads((tmp_path / "2026-11-29.json").read_text())
        }
        assert rows[15]["score_scope"] == "latest_outlook"
        assert rows[15]["assignment_absent_from_outlook"] == 1
        assert rows[15]["departure_issued"] == 1
        assert rows[15]["departure_mae_minutes"] == 1
        assert rows[15]["observed_space"] == 1 and rows[15]["false_reassurance"] == 0
        assert rows[15]["timetable_issued"] == rows[15]["timetable_no_recent_row"] == 1
        assert rows[30]["outlook_missing_at_cutoff"] == 2
        assert rows[30]["departure_issued"] == 0
