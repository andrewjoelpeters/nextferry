"""Tests for the static live-data collector."""

import json

import pytest

from backend import replay
from backend.collector import R2Publisher, collect_once, write_local
from backend.database import get_snapshot_count, init_db
from backend.next_sailings import CACHED_DELAYS, _last_predictions
from tests.scenarios import scenario_at_dock_overdue


class FakeR2Client:
    def __init__(self):
        self.objects = {}

    def put_object(self, **kwargs):
        self.objects[kwargs["Key"]] = kwargs


@pytest.fixture
def replay_collector(tmp_path, isolated_db_path, monkeypatch):
    scenario_path = tmp_path / "scenario.json"
    scenario_path.write_text(json.dumps(scenario_at_dock_overdue()))

    monkeypatch.setenv("NEXTFERRY_SCENARIO", str(scenario_path))
    replay.activate_replay(str(scenario_path))
    monkeypatch.setattr(
        "backend.database.get_db_path",
        lambda: isolated_db_path / "ferry.db",
    )
    init_db()

    yield scenario_path

    replay._replay_time = None
    replay._scenario_data = None
    CACHED_DELAYS.clear()
    _last_predictions.clear()


@pytest.fixture
def artifacts(replay_collector):
    return collect_once(persist_history=False)


def test_collect_once_builds_live_artifacts(artifacts, replay_collector):
    vessels = artifacts["ferry-data.json"]
    html = artifacts["next-sailings.html"]
    meta = artifacts["meta.json"]

    assert len(vessels) == 2
    assert any(v["VesselName"] == "Walla Walla" for v in vessels)
    assert "Walla Walla" in html
    assert "Last updated:" in html
    assert meta["vessel_count"] == 2
    assert meta["route_count"] == 2
    assert (
        meta["generated_at"] == json.loads(replay_collector.read_text())["captured_at"]
    )


@pytest.mark.parametrize("missing_field", [False, True])
@pytest.mark.parametrize("recover_poll", [False, True])
def test_missing_drive_up_count_keeps_other_reports_available(
    replay_collector, missing_field, recover_poll, monkeypatch
):
    from contextlib import closing
    from datetime import UTC, datetime

    from backend.database import get_connection
    from tests.scenarios import _ms_date

    baseline = collect_once(persist_history=False)["outlook.json"]
    first = baseline["sailings"][0]
    second = next(
        row for row in baseline["sailings"] if row["origin"] != first["origin"]
    )

    def terminal(row, count):
        arrival = {
            "TerminalID": row["destination"],
            "TerminalName": "Destination",
            "DriveUpSpaceCount": count,
            "DisplayDriveUpSpace": True,
            "ReservableSpaceCount": None,
            "MaxSpaceCount": 100,
        }
        if count is None and missing_field:
            arrival.pop("DriveUpSpaceCount")
        return {
            "TerminalID": row["origin"],
            "TerminalName": "Origin",
            "DepartingSpaces": [
                {
                    "Departure": _ms_date(
                        datetime.fromtimestamp(row["scheduled"], UTC)
                    ),
                    "IsCancelled": False,
                    "VesselID": 1,
                    "VesselName": row["vessel"],
                    "MaxSpaceCount": 100,
                    "SpaceForArrivalTerminals": [arrival],
                }
            ],
        }

    terminal_data = [
        terminal(first, None),
        terminal(second, 0),
    ]
    if recover_poll:
        from unittest.mock import Mock, patch

        from backend import collector, wsdot_client

        response = Mock()
        response.json.return_value = terminal_data
        fetch = Mock(side_effect=[wsdot_client.requests.Timeout(), response])
        monkeypatch.setattr(wsdot_client, "APIAccessCode", "test-key")
        monkeypatch.setattr(wsdot_client.requests, "get", fetch)

        def request_space():
            with patch.object(wsdot_client, "get_replay_time", return_value=None):
                return wsdot_client.get_sailing_space()

        monkeypatch.setattr(collector, "get_sailing_space", request_space)
    else:
        replay._scenario_data["sailing_space"] = terminal_data
    outlook = collect_once()["outlook.json"]
    assert outlook["terminal_space_received_at"] == outlook["now"]
    published = outlook["sailings"]
    if recover_poll:
        assert fetch.call_count == 2
    by_slot = {(row["origin"], row["scheduled"]): row for row in published}
    unknown = by_slot[first["origin"], first["scheduled"]]
    full = by_slot[second["origin"], second["scheduled"]]
    assert (unknown["availability"], unknown["state"], unknown["remaining"]) == (
        "withheld",
        "unknown",
        None,
    )
    assert (full["availability"], full["state"], full["remaining"]) == (
        "reported",
        "full",
        0,
    )
    with closing(get_connection()) as db:
        rows = db.execute(
            "SELECT departing_terminal_id, drive_up_space_count FROM sailing_space_snapshots"
        ).fetchall()
    assert [tuple(row) for row in rows] == [(second["origin"], 0)]


def test_failed_terminal_space_poll_publishes_a_null_receipt(
    replay_collector, monkeypatch
):
    def fail():
        raise RuntimeError("WSF terminal-space poll failed")

    monkeypatch.setattr("backend.collector.get_sailing_space", fail)
    outlook = collect_once(persist_history=False)["outlook.json"]
    assert outlook["terminal_space_received_at"] is None
    assert outlook["sailings"]
    assert all(row["availability"] == "missing" for row in outlook["sailings"])


def test_write_local_writes_all_objects(artifacts, tmp_path):
    output_dir = tmp_path / "live"

    write_local(artifacts, output_dir)

    assert (output_dir / "ferry-data.json").is_file()
    assert (output_dir / "next-sailings.html").is_file()
    assert (output_dir / "meta.json").is_file()
    assert "Walla Walla" in (output_dir / "next-sailings.html").read_text()


def test_r2_publisher_uploads_live_objects(artifacts):
    client = FakeR2Client()
    publisher = R2Publisher(bucket="test-bucket", prefix="live", client=client)

    publisher.publish(artifacts)

    assert set(client.objects) == {
        "live/ferry-data.json",
        "live/next-sailings.html",
        "live/meta.json",
        "live/outlook.json",
    }
    assert client.objects["live/next-sailings.html"]["ContentType"] == (
        "text/html; charset=utf-8"
    )


def test_collect_once_persists_history(replay_collector):
    collect_once(persist_history=True)

    assert get_snapshot_count() == 2


def test_vessel_history_keeps_feed_clock_and_receipt_before_schedule_fetch(
    replay_collector, monkeypatch
):
    from contextlib import closing
    from datetime import timedelta

    from backend import collector
    from backend.database import get_connection

    received = replay.current_time()
    reported = received - timedelta(seconds=47, milliseconds=500)
    first, second = replay.get_scenario_data()["vessels"]
    first["TimeStamp"] = f"/Date({int(reported.timestamp() * 1000)}{reported:%z})/"
    second["TimeStamp"] = None
    clock = received
    fetch_schedule = collector.get_schedule_today
    enrich_positions = collector.get_vessels_with_delays

    def delayed_enrichment(positions):
        nonlocal clock
        clock += timedelta(seconds=100)
        return enrich_positions(positions)

    def delayed_schedule(route, *, now):
        nonlocal clock
        clock += timedelta(seconds=20)
        return fetch_schedule(route, now=now)

    monkeypatch.setattr(collector, "current_time", lambda: clock)
    monkeypatch.setattr(collector, "get_vessels_with_delays", delayed_enrichment)
    monkeypatch.setattr(collector, "get_schedule_today", delayed_schedule)
    artifacts = collect_once()
    assert artifacts["meta.json"]["generated_at"] == clock.isoformat()
    assert artifacts["outlook.json"]["generated_at"] == clock.isoformat()
    assert artifacts["outlook.json"]["now"] == int(clock.timestamp())
    assert clock > received
    with closing(get_connection()) as db:
        clocks = {
            name: (source, receipt)
            for name, source, receipt in db.execute(
                """SELECT vessel_name,position_reported_at,position_received_at
                   FROM vessel_snapshots"""
            )
        }
    assert clocks[first["VesselName"]] == (reported.isoformat(), received.isoformat())
    assert clocks[second["VesselName"]] == (None, received.isoformat())


def test_position_clock_migration_preserves_existing_history(tmp_path, monkeypatch):
    from contextlib import closing

    from backend import database

    monkeypatch.setattr(database, "get_db_path", lambda: tmp_path / "legacy.db")
    database.init_db()
    with closing(database.get_connection()) as db:
        db.execute("ALTER TABLE vessel_snapshots DROP COLUMN position_received_at")
        db.execute("ALTER TABLE vessel_snapshots DROP COLUMN position_reported_at")
        db.execute("""INSERT INTO vessel_snapshots
            (collected_at,vessel_id,vessel_name,in_service,at_dock,latitude)
            VALUES ('2026-11-28T22:00:00-08:00',1,'Spokane',1,1,47.8)""")
        db.commit()
    database.init_db()
    database.init_db()
    database.insert_vessel_snapshots_batch(
        [
            (
                "2026-11-28T22:01:00-08:00",
                2,
                "Tacoma",
                None,
                3,
                "Bainbridge",
                7,
                "Seattle",
                47.6,
                -122.5,
                0,
                None,
                1,
                1,
                None,
                None,
                None,
                None,
            )
        ]
    )
    with closing(database.get_connection()) as db:
        rows = db.execute("""SELECT vessel_name,latitude,position_reported_at,position_received_at
                             FROM vessel_snapshots ORDER BY vessel_id""").fetchall()
    assert list(map(tuple, rows)) == [
        ("Spokane", 47.8, None, None),
        ("Tacoma", 47.6, None, None),
    ]


def test_poll_interval_follows_service_across_midnight():
    from datetime import datetime, timedelta
    from types import SimpleNamespace

    from backend.collector import poll_interval
    from backend.config import ROUTES
    from backend.replay import PT

    now = datetime(2026, 11, 27, 23, 50, tzinfo=PT)
    departure = SimpleNamespace(scheduled_departure=now + timedelta(minutes=45))
    schedules = {
        route["route_id"]: [
            SimpleNamespace(departing_terminal_id=t, times=[departure])
            for t in route["terminals"]
        ]
        for route in ROUTES
    }

    def interval(at, vessels):
        return poll_interval(at, vessels, schedules, at)

    assert interval(now, []) == 600
    assert interval(now + timedelta(minutes=33), []) == 120
    assert interval(now + timedelta(minutes=35), []) == 60
    assert interval(now + timedelta(minutes=50), []) == 60

    late = SimpleNamespace(route_name=["ed-king"], at_dock=False)
    assert interval(now + timedelta(hours=2), [late]) == 60
    late.route_name = ["muk-cl"]
    assert interval(now, [late]) == 60
    late.route_name = []
    assert interval(now, [late]) == 60
    late.route_name = ["ed-king"]
    late.at_dock = True
    late.scheduled_departure = now
    late.left_dock = None
    assert interval(now + timedelta(hours=2), [late]) == 60

    # The current timetable ends before the next service day's first trip.
    assert interval(now.replace(hour=2, minute=48), []) == 120
    before_rollover = now.replace(hour=2, minute=59, second=59)
    assert (
        poll_interval(
            before_rollover + timedelta(seconds=2), [], schedules, before_rollover
        )
        == 60
    )
    schedules[6] = []
    assert interval(now, []) == 60


def test_history_uses_elapsed_time_through_idle_and_active_polls(monkeypatch, tmp_path):
    from backend import collector

    elapsed = 0
    attempts = []
    intervals = iter([600, 60, 60, 60, 60, 60, 60])

    def cycle(
        due,
        interval_override,
        *,
        persist_departure_positions,
        release_sha,
        dock_arrival,
        position_history,
    ):
        attempts.append((elapsed, due, persist_departure_positions))
        return (
            {
                "meta.json": {"route_count": 2, "vessel_count": 1},
                "outlook.json": {"sailings": [], "now": 0},
            },
            next(intervals),
            due,
            ([], 0, None, 0, None),
        )

    def sleep(seconds):
        nonlocal elapsed
        elapsed += seconds
        if elapsed > 900:
            raise StopIteration

    monkeypatch.delenv("NEXTFERRY_SCENARIO", raising=False)
    monkeypatch.setattr(collector, "build_week", lambda _: {"days": {}})
    monkeypatch.setattr(collector, "record_outlook", lambda *_: None)
    monkeypatch.setattr(collector, "save_replay", lambda *_: None)
    monkeypatch.setattr(collector, "archive_bulletins", lambda *_: None)
    monkeypatch.setattr(collector, "archive_cameras", lambda *_: None)
    monkeypatch.setattr(collector, "archive_service_posts", lambda *_: None)
    monkeypatch.setenv("RAILWAY_VOLUME_MOUNT_PATH", str(tmp_path))
    monkeypatch.setattr(collector, "_collect_cycle", cycle)
    monkeypatch.setattr(collector, "write_local", lambda *_: None)
    monkeypatch.setattr(collector, "extract_sailing_events", lambda: None)
    monkeypatch.setattr(collector.time, "monotonic", lambda: elapsed)
    monkeypatch.setattr(collector.time, "sleep", sleep)
    with pytest.raises(StopIteration):
        collector.main(["--no-upload"])
    assert [seconds for seconds, due, _ in attempts if due] == [0, 600, 900]
    assert all(archive for _, _, archive in attempts)


def test_forecast_fragment_expires_with_configured_cadence(replay_collector):
    from backend.collector import _collect_cycle

    artifacts, interval, _, _ = _collect_cycle(False, interval_override=27)
    outlook = artifacts["outlook.json"]
    assert interval == outlook["interval"] == 27
    assert f'data-snapshot-time="{outlook["now"]}"' in artifacts["next-sailings.html"]
    assert (
        f'data-generated-at="{outlook["generated_at"]}"'
        in artifacts["next-sailings.html"]
    )
    assert "data-release-sha" not in artifacts["next-sailings.html"]
    assert 'data-poll-seconds="27"' in artifacts["next-sailings.html"]


def test_collector_publishes_running_release_sha(replay_collector, tmp_path):
    import subprocess
    from pathlib import Path

    from backend import collector

    output = tmp_path / "release"
    collector.main(
        ["--once", "--no-history", "--no-upload", "--output-dir", str(output)]
    )
    meta = json.loads((output / "meta.json").read_text())
    expected = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parents[1], text=True
    ).strip()
    assert meta["release_sha"] == expected
    outlook = json.loads((output / "outlook.json").read_text())
    assert outlook["release_sha"] == expected
    html = (output / "next-sailings.html").read_text()
    assert f'data-release-sha="{expected}"' in html
    assert f'data-generated-at="{outlook["generated_at"]}"' in html


def test_history_extraction_resumes_after_failures_without_rescanning(
    tmp_path, monkeypatch
):
    import sqlite3
    from contextlib import closing

    from backend import database

    monkeypatch.setattr(database, "get_db_path", lambda: tmp_path / "ferry.db")
    database.init_db()
    with closing(database.get_connection()) as db:

        def add(hour):
            stamp = f"2026-11-28T{hour}:00:00-08:00"
            db.execute(
                """INSERT INTO vessel_snapshots
                (collected_at,vessel_id,vessel_name,in_service,at_dock,scheduled_departure,left_dock)
                VALUES (?,1,'Wenatchee',1,0,?,?)""",
                (stamp, stamp, stamp),
            )
            db.commit()

        add(20)
        database.extract_sailing_events()
        assert db.execute("SELECT COUNT(*) FROM sailing_events").fetchone()[0] == 1
        add(21)
        # A docked vessel can still carry its previous LeftDock. A timestamp
        # ahead of the observation is also insufficient evidence of departure.
        db.execute("""INSERT INTO vessel_snapshots
            (collected_at,vessel_id,vessel_name,in_service,at_dock,scheduled_departure,left_dock)
            VALUES ('2026-11-28T22:00',1,'Wenatchee',1,1,'2026-11-28T22:30','2026-11-28T21:00'),
                   ('2026-11-28T23:00',1,'Wenatchee',1,0,'2026-11-28T23:15','2026-11-28T23:20')""")
        db.execute("""CREATE TRIGGER interrupt_checkpoint BEFORE INSERT ON sailing_event_progress
                      BEGIN SELECT RAISE(ABORT, 'interrupt'); END""")
        db.commit()
        with pytest.raises(sqlite3.IntegrityError, match="interrupt"):
            database.extract_sailing_events()
        assert (
            db.execute(
                "SELECT last_snapshot_id FROM sailing_event_progress"
            ).fetchone()[0]
            == 1
        )
        assert db.execute("SELECT COUNT(*) FROM sailing_events").fetchone()[0] == 1
        db.execute("DROP TRIGGER interrupt_checkpoint")
        # A trigger would also run on an ignored insert; fail if the old batch is replayed.
        db.execute("""CREATE TRIGGER detect_rescan BEFORE INSERT ON sailing_events
                      WHEN new.scheduled_departure LIKE '%T20:%'
                      BEGIN SELECT RAISE(ABORT, 'reprocessed old snapshot'); END""")
        db.commit()
        database.extract_sailing_events()
        database.extract_sailing_events()
        assert db.execute("SELECT COUNT(*) FROM sailing_events").fetchone()[0] == 2


def test_departed_kingston_trip_still_heads_public_space_feed(replay_collector):
    from pathlib import Path

    scenario = Path(__file__).parent / "fixtures" / "kingston-2026-11-29.json"
    replay.activate_replay(str(scenario))
    first_space = replay.get_scenario_data()["sailing_space"][0]["DepartingSpaces"][0]
    assert first_space["VesselName"] == "Walla Walla"
    assert first_space["Departure"] == "/Date(1795987800000-0800)/"
    assert first_space["SpaceForArrivalTerminals"][0]["DriveUpSpaceCount"] == 0
    artifacts = collect_once(persist_history=False)
    outlook = [r for r in artifacts["outlook.json"]["sailings"] if r["origin"] == 12]
    assert all(r["scheduled"] != 1795987800 for r in outlook)
    assert (outlook[0]["vessel"], outlook[0]["scheduled"], outlook[0]["remaining"]) == (
        "Spokane",
        1795991400,
        158,
    )

    terminal = (
        artifacts["next-sailings.html"]
        .split('data-departing="Kingston">')[1]
        .split('class="terminal-card"', 1)[0]
    )
    departed, upcoming = terminal.split("<details ")[1:3]
    assert 'data-vessel="Walla Walla"' in departed and "Departed 1:33 PM" in departed
    assert 'data-vessel="Spokane"' in upcoming and "158 spaces left" in upcoming


def test_alert_targets_only_immediate_inbound_return(replay_collector):
    from tests.scenarios import scenario_en_route_delayed

    replay_collector.write_text(json.dumps(scenario_en_route_delayed()))
    replay.activate_replay(str(replay_collector))
    artifacts = collect_once(persist_history=False)
    trips = artifacts["meta.json"]["alert_trips"]
    active = [(trip, row) for trip, row in trips.items() if row["eta"]]
    assert len(active) == 1
    trip, row = active[0]
    assert trip.startswith("3-7-")
    assert row["vessel"] == "Walla Walla"
    assert f'data-trip="{trip}"' in artifacts["next-sailings.html"]
    assert any(
        other != trip and item["vessel"] == row["vessel"] and not item["eta"]
        for other, item in trips.items()
    )


def test_arrival_reminder_distinguishes_boarding_dock_from_previous_terminal(
    replay_collector,
):
    from tests.scenarios import scenario_at_dock_overdue

    replay_collector.write_text(json.dumps(scenario_at_dock_overdue()))
    replay.activate_replay(str(replay_collector))
    trips = collect_once(persist_history=False)["meta.json"]["alert_trips"].values()
    assert any(
        row["state"] == "docked" and row["terminal"] == "Seattle" for row in trips
    )
    assert any(
        row["state"] == "waiting" and row["terminal"] == "Bainbridge Island"
        for row in trips
    )


def test_push_identity_survives_restart(replay_collector):
    from backend.arrival_alerts import public_key, signing_key

    assert public_key(signing_key()) == public_key(signing_key())


def test_alert_retry_expiry_and_late_reassigned_sailing(monkeypatch):
    from io import BytesIO
    from types import SimpleNamespace
    from unittest.mock import Mock

    from backend.arrival_alerts import dispatch

    # Forty minutes past the published departure, the replacement vessel is inbound.
    now = 1800000000
    trip = f"3-7-{now - 40 * 60}"
    name = f"private-alerts/live/{trip}/handle"
    body = json.dumps({"minutes": 10, "subscription": {}}).encode()
    client = Mock()
    objects = [{"Key": name, "Size": len(body)}]
    client.get_paginator.return_value.paginate.return_value = [{"Contents": objects}]
    client.get_object.side_effect = lambda **kwargs: {
        "Body": BytesIO(body),
        "ETag": "v1",
    }
    publisher = SimpleNamespace(client=client, prefix="live", bucket="test")
    sailing = {
        "vessel": "Replacement",
        "destination": "Seattle",
        "terminal": "Bainbridge Island",
        "eta": now + 601,
    }
    meta = {"alert_trips": {trip: sailing}}
    sender = Mock(side_effect=[OSError("offline"), None])
    monkeypatch.setattr("backend.arrival_alerts.webpush", sender)
    dispatch(publisher, None, meta, lambda: now)
    sender.assert_not_called()
    sailing["eta"] = now + 300
    dispatch(publisher, None, meta, lambda: now)
    client.put_object.assert_not_called()
    dispatch(publisher, None, meta, lambda: now)
    options = sender.call_args.kwargs
    assert options["ttl"] == 300
    assert (
        json.loads(options["data"])["title"]
        == "Replacement approaching Bainbridge Island"
    )
    assert "sailing to Seattle" in json.loads(options["data"])["body"]
    assert "at the dock at" in json.loads(options["data"])["body"]
    client.put_object.assert_called_once_with(
        Bucket="test", Key=name, Body=b"", IfMatch="v1"
    )
    # Arrival registrations keep their original meaning after docking.
    sailing.update(state="ended", departed_at=now - 30, eta=None)
    dispatch(publisher, None, meta, lambda: now)
    assert sender.call_count == 2
    body = json.dumps({"kind": "departure", "minutes": 10, "subscription": {}}).encode()
    sender.side_effect = None
    dispatch(publisher, None, meta, lambda: now)
    departure = sender.call_args.kwargs
    assert sender.call_count == 3
    assert json.loads(departure["data"])["title"] == "Departed Bainbridge Island"
    assert departure["ttl"] == 270
    dispatch(publisher, None, meta, lambda: now + 300)
    assert sender.call_count == 3
    objects[0]["Size"] = 0
    dispatch(publisher, None, meta, lambda: now)
    assert sender.call_count == 3
    dispatch(publisher, None, meta, lambda: now + 86400)
    client.delete_object.assert_called_once_with(Bucket="test", Key=name)


def test_departure_positions_capture_successful_poll_even_if_schedule_fails(
    replay_collector, monkeypatch
):
    from contextlib import closing
    from datetime import timedelta

    from backend import collector
    from backend.database import get_connection

    received = replay.current_time()
    fixture = replay.get_scenario_data()["vessels"][0]
    fixture["TimeStamp"] = (received - timedelta(milliseconds=250)).isoformat()

    def fail(_, *, now):
        raise RuntimeError("schedule unavailable")

    monkeypatch.setattr(collector, "get_schedule_today", fail)
    with pytest.raises(RuntimeError, match="schedule unavailable"):
        collector._collect_cycle(False, persist_departure_positions=True)

    with closing(get_connection()) as db:
        row = db.execute(
            "SELECT received_at, reported_at FROM departure_positions WHERE vessel_id = ?",
            (fixture["VesselID"],),
        ).fetchone()
        assert tuple(row) == (received.timestamp(), received.timestamp() - 0.25)
    assert get_snapshot_count() == 0


def test_departure_positions_keep_minutes_separate_from_five_minute_history(
    replay_collector, monkeypatch
):
    from contextlib import closing
    from datetime import timedelta

    from backend import collector
    from backend.database import get_connection

    received = replay.current_time()
    fixture = replay.get_scenario_data()["vessels"][0]
    clock = received
    polls = 0
    fetch_positions = collector.get_vessel_positions

    def fetch():
        nonlocal polls
        polls += 1
        return fetch_positions()

    monkeypatch.setattr(collector, "current_time", lambda: clock)
    monkeypatch.setattr(collector, "get_vessel_positions", fetch)
    collector._collect_cycle(True, persist_departure_positions=True)
    clock += timedelta(minutes=1)
    fixture["AtDock"] = False
    fixture["LeftDock"] = received.isoformat()
    collector._collect_cycle(False, persist_departure_positions=True)

    with closing(get_connection()) as db:
        rows = db.execute(
            """SELECT received_at, at_dock, left_dock FROM departure_positions
               WHERE vessel_id = ? ORDER BY poll_minute""",
            (fixture["VesselID"],),
        ).fetchall()
        assert [tuple(row) for row in rows] == [
            (received.timestamp(), 1, None),
            (clock.timestamp(), 0, received.timestamp()),
        ]
    assert get_snapshot_count() == 2
    assert polls == 2


def test_departure_positions_respect_route_deduplication_and_retention(
    replay_collector,
):
    from contextlib import closing
    from datetime import timedelta

    from backend.database import get_connection
    from backend.departure_positions import record_departure_positions
    from backend.wsdot_client import get_vessel_positions

    wall = replay.current_time().replace(second=0, microsecond=0)
    vessel = get_vessel_positions()[0].model_copy(update={"timestamp": None})
    other = vessel.model_copy(
        update={"vessel_id": 999, "route_name": [], "departing_terminal_id": 999}
    )
    with closing(get_connection()) as db, db:
        record_departure_positions(db, [vessel], wall - timedelta(days=91))
        record_departure_positions(db, [vessel, other], wall)
        record_departure_positions(db, [vessel], wall + timedelta(seconds=5))
        rows = db.execute(
            "SELECT vessel_id, received_at, reported_at FROM departure_positions"
        ).fetchall()
        assert [tuple(row) for row in rows] == [
            (vessel.vessel_id, wall.timestamp(), None)
        ]


def test_departure_archive_failure_leaves_rider_artifacts_intact(
    replay_collector, monkeypatch
):
    from backend import collector

    before, _, _, _ = collector._collect_cycle(False)

    def fail(*_):
        raise OSError("archive write failed")

    monkeypatch.setattr(collector, "record_departure_positions", fail)
    after, _, written, _ = collector._collect_cycle(
        False, persist_departure_positions=True
    )
    assert after == before
    assert not written


def test_departure_positions_do_not_record_replay(replay_collector):
    from contextlib import closing

    from backend.database import get_connection

    collect_once()
    with closing(get_connection()) as db:
        assert db.execute("SELECT COUNT(*) FROM departure_positions").fetchone()[0] == 0


def test_competing_rows_are_a_barrier_in_either_order(replay_collector):
    from contextlib import closing
    from datetime import timedelta

    from backend.database import get_connection
    from backend.departure_positions import record_departure_positions
    from backend.wsdot_client import get_vessel_positions

    wall = replay.current_time().replace(second=0, microsecond=0)
    first = get_vessel_positions()[0]
    second = first.model_copy(update={"at_dock": not first.at_dock})
    elsewhere = first.model_copy(
        update={
            "route_name": [],
            "departing_terminal_id": 999,
            "arriving_terminal_id": None,
        }
    )
    with closing(get_connection()) as db, db:
        record_departure_positions(db, [first, second], wall)
        record_departure_positions(db, [first], wall + timedelta(seconds=10))
        record_departure_positions(db, [second, first], wall + timedelta(minutes=1))
        record_departure_positions(db, [first, first], wall + timedelta(minutes=2))
        record_departure_positions(
            db, [first, second], wall + timedelta(minutes=2, seconds=10)
        )
        record_departure_positions(db, [elsewhere, first], wall + timedelta(minutes=3))
        rows = db.execute(
            """SELECT ambiguous, reported_at, origin, at_dock, latitude
               FROM departure_positions ORDER BY poll_minute"""
        ).fetchall()
        assert [tuple(row) for row in rows] == [
            (1, None, None, None, None),
            (1, None, None, None, None),
            (
                0,
                first.timestamp.timestamp(),
                first.departing_terminal_id,
                first.at_dock,
                first.latitude,
            ),
            (1, None, None, None, None),
        ]


@pytest.mark.parametrize("fail_shadow", (False, True))
def test_vessel_aware_fill_scores_follow_saved_outlook_and_are_private(
    tmp_path, monkeypatch, fail_shadow
):
    from contextlib import closing

    from backend import collector
    from backend.database import get_connection
    from backend.drive_on import read_replay_artifact
    from tests.test_delay_fill_shadow import inbound, outlook

    monkeypatch.delenv("NEXTFERRY_SCENARIO", raising=False)
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "ferry.db")
    row = outlook()
    when = row["observed"]
    saved = {"now": when, "sailings": [row]}
    artifacts = {
        "outlook.json": saved,
        "meta.json": {"route_count": 1, "vessel_count": 1},
    }
    clocks = ([inbound(when)], when - 8, when - 5, when + 0.2, None)
    monkeypatch.setattr(
        collector, "_collect_cycle", lambda *_, **__: (artifacts, 60, False, clocks)
    )

    if fail_shadow:
        write_shadow = collector.record_delay_fill

        def write_then_fail(*args):
            write_shadow(*args)
            raise RuntimeError("simulated write failure")

        monkeypatch.setattr(collector, "record_delay_fill", write_then_fail)

    output = tmp_path / "out"
    collector.main(["--once", "--no-upload", "--output-dir", str(output)])
    assert json.loads((output / "outlook.json").read_text()) == json.loads(
        json.dumps(saved)
    )
    assert {p.name for p in output.iterdir()} == {"outlook.json", "meta.json"}
    with closing(get_connection()) as db:
        assert read_replay_artifact(db, "outlook", when) == json.loads(
            json.dumps(saved)
        )
        assert db.execute("SELECT COUNT(*) FROM delay_fill_shadow").fetchone()[
            0
        ] == int(not fail_shadow)


def test_shadow_uses_existing_api_calls_and_keeps_receipt_order(
    replay_collector, monkeypatch
):
    from datetime import timedelta

    from backend import collector

    now = replay.current_time()
    clocks = iter(now + timedelta(seconds=n) for n in (1, 3, 5, 9))
    calls = []
    get_positions = collector.get_vessel_positions
    get_space = collector.get_sailing_space

    def positions():
        calls.append("vessel")
        return get_positions()

    def space():
        calls.append("space")
        return get_space()

    monkeypatch.setattr(collector, "current_time", lambda: next(clocks))
    monkeypatch.setattr(collector, "get_vessel_positions", positions)
    monkeypatch.setattr(collector, "get_sailing_space", space)

    artifacts, _, _, (fleet, fleet_receipt, space_receipt, generation, disagreement) = (
        collector._collect_cycle(False)
    )

    assert calls == ["vessel", "space"]
    assert len(fleet) == artifacts["meta.json"]["vessel_count"]
    assert (fleet_receipt, space_receipt, generation) == tuple(
        now.timestamp() + n for n in (1, 3, 9)
    )
    assert "delay_fill_shadow" not in artifacts["outlook.json"]


@pytest.mark.parametrize("replacement", ("new_count", "missing_slot", "failed_score"))
def test_same_second_replacement_never_inherits_old_vessel_score(
    tmp_path, monkeypatch, replacement
):
    from contextlib import closing

    from backend import collector
    from backend.database import get_connection
    from backend.drive_on import read_replay_artifact
    from tests.test_delay_fill_shadow import inbound, outlook

    monkeypatch.delenv("NEXTFERRY_SCENARIO", raising=False)
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "ferry.db")
    original = outlook()
    when = original["observed"]
    rows = (
        [dict(original, remaining=47, state="tight")]
        if replacement != "missing_slot"
        else []
    )
    next_outlook = {"now": when, "sailings": rows}
    receptions = iter(
        (
            ({"now": when, "sailings": [original]}, when + 0.2),
            (next_outlook, when + 0.6),
        )
    )

    def cycle(*_, **__):
        saved, generated = next(receptions)
        return (
            {"outlook.json": saved, "meta.json": {"route_count": 1, "vessel_count": 1}},
            60,
            False,
            ([inbound(when)], when - 8, when - 5, generated, None),
        )

    monkeypatch.setattr(collector, "_collect_cycle", cycle)
    args = ["--once", "--no-upload", "--output-dir", str(tmp_path / "out")]
    collector.main(args)
    with closing(get_connection()) as db:
        assert (
            db.execute("SELECT forecast_state FROM delay_fill_shadow").fetchone()[0]
            == "space"
        )

    if replacement == "failed_score":

        def fail(*_):
            raise RuntimeError("simulated replacement failure")

        monkeypatch.setattr(collector, "record_delay_fill", fail)

    collector.main(args)
    with closing(get_connection()) as db:
        assert read_replay_artifact(db, "outlook", when) == json.loads(
            json.dumps(next_outlook)
        )
        assert tuple(
            db.execute(
                "SELECT generated, space_received FROM outlook_clocks WHERE observed=?",
                (when,),
            ).fetchone()
        ) == (when + 0.6, when - 5)
        scores = db.execute(
            "SELECT forecast_state,generated FROM delay_fill_shadow"
        ).fetchall()
        assert [tuple(row) for row in scores] == (
            [("tight", when + 0.6)] if replacement == "new_count" else []
        )


@pytest.mark.parametrize("clocks", ("wsdot", "naive_space", "naive_schedule"))
@pytest.mark.parametrize("cancelled_count", (0, 1, 2, 3, 4, 6))
def test_schedule_reset_keeps_the_next_operating_ferry_on_the_board(
    replay_collector, cancelled_count, clocks
):
    import re

    from backend.utils import parse_ms_date
    from tests.scenarios import scenario_schedule_reset

    raw = scenario_schedule_reset(cancelled_count)
    replay.get_scenario_data().update(raw)
    trips = raw["schedules"]["5"]["TerminalCombos"][0]["Times"]
    departures = [parse_ms_date(trip["DepartingTime"]) for trip in trips]
    if clocks == "naive_space":
        for report, departure in zip(
            raw["sailing_space"][0]["DepartingSpaces"], departures, strict=True
        ):
            report["Departure"] = departure.replace(tzinfo=None).isoformat()
    if clocks == "naive_schedule":
        for trip, departure in zip(trips, departures, strict=True):
            trip["DepartingTime"] = departure.replace(tzinfo=None).isoformat()

    def key(stamp):
        return f"7-3-{int(stamp.timestamp())}"

    artifacts = collect_once(persist_history=False)
    alert_states = artifacts["meta.json"]["alert_trips"]
    expected_operating = departures[cancelled_count : cancelled_count + 3]
    old_notices = departures[: min(cancelled_count, 3)]
    assert list(alert_states) == [
        key(stamp) for stamp in expected_operating + old_notices
    ]
    assert all(
        alert_states[key(stamp)]["state"] != "ended" for stamp in expected_operating
    )
    assert all(alert_states[key(stamp)]["state"] == "ended" for stamp in old_notices)
    html = artifacts["next-sailings.html"]
    assert html.count("openAlertPicker(this)") == len(expected_operating)
    assert html.count(">Cancelled</span>") == len(old_notices)
    assert re.findall(r'data-trip="([^"]+)"', html) == list(alert_states)
    assert re.findall(r'data-departure="([^"]+)"', html) == [
        stamp.isoformat() for stamp in expected_operating + old_notices
    ]
    assert [row["scheduled"] for row in artifacts["outlook.json"]["today"]] == [
        int(stamp.timestamp()) for stamp in departures
    ]
    if cancelled_count == 3:
        # A new report clears the cancellation for the 2:55 p.m. sailing.
        raw["sailing_space"][0]["DepartingSpaces"][2]["IsCancelled"] = False
        restored = collect_once(persist_history=False)
        assert next(iter(restored["meta.json"]["alert_trips"])) == key(departures[2])
        assert (
            restored["meta.json"]["alert_trips"][key(departures[2])]["state"] != "ended"
        )

        # Conflicting feed rows leave the older assignment unresolved.
        records = raw["sailing_space"][0]["DepartingSpaces"]
        records.append(dict(records[0], IsCancelled=False))
        conflict = collect_once(persist_history=False)
        assert (
            conflict["meta.json"]["alert_trips"][key(departures[0])]["state"]
            == "docked"
        )
    if cancelled_count == 6:
        # A confirmed cancellation can still matter beyond the fill horizon.
        statuses = {
            row["scheduled"]: row["state"]
            for row in artifacts["outlook.json"]["sailings"]
        }
        assert statuses[int(departures[-1].timestamp())] == "cancelled"


def test_collector_publishes_wsf_wait_in_the_outlook(replay_collector, monkeypatch):
    from datetime import timedelta

    from backend import collector
    from backend.database import get_db_path
    from tests.test_terminal_waits import notice, save

    monkeypatch.setattr(collector, "get_db_path", get_db_path)
    issue = replay.get_replay_time()
    save(
        get_db_path().parent / "wsf-bulletins.db",
        monkeypatch,
        issue,
        [notice(issue - timedelta(minutes=1))],
    )
    outlook = collect_once(persist_history=False)["outlook.json"]
    assert list(outlook["terminal_waits"]) == ["12"]
    assert outlook["terminal_waits"]["12"]["estimated_hours"] == 3
