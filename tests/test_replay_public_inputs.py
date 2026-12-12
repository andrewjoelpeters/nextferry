import json
from datetime import datetime
from unittest.mock import Mock

import pytest

from backend import collector, replay
from backend.database import init_db
from backend.replay import PT
from scripts.replay_public_inputs import main, replay_artifacts, scenarios
from tests.scenarios import _ms_date, scenario_en_route_delayed


def receipt(received, data):
    return {"started": received - 0.1, "received": received, "data": data}


def header(at):
    return {"schedule_receipts": {"5": receipt(at - 1, {}), "6": receipt(at, {})}}


def poll(at, *, fleet=(), space=()):
    return {
        "vessels_wsf": receipt(at, fleet),
        "terminal_space": receipt(at + 0.2, space),
    }


def test_replay_uses_the_last_input_and_keeps_a_failed_count_unknown():
    at = datetime(2025, 11, 25, 23, 59, tzinfo=PT).timestamp()
    [result] = scenarios(
        header(at), [poll(at + 120, fleet=[{"VesselID": 30}], space=None)]
    )
    fleet, space, scenario = result
    assert (
        datetime.fromisoformat(scenario["captured_at"]).timestamp() == space["received"]
    )
    assert scenario["vessels"] == fleet["data"]
    assert scenario["sailing_space"] == []


def test_replay_rejects_future_schedules_and_service_day_rollover():
    at = datetime(2025, 11, 25, 2, 59, tzinfo=PT).timestamp()
    with pytest.raises(ValueError, match="unavailable"):
        list(scenarios(header(at), [poll(at - 1)]))
    with pytest.raises(ValueError, match="service day"):
        list(scenarios(header(at), [poll(at + 120)]))


def test_replay_rejects_a_repeated_issue_second():
    at = datetime(2025, 11, 25, 10, tzinfo=PT).timestamp()
    with pytest.raises(ValueError, match="distinct"):
        list(scenarios(header(at), [poll(at + 1), poll(at + 1.25)]))


def test_clocked_capture_keeps_schedule_and_live_receipts_separate(monkeypatch):
    from scripts import capture_scenario

    requests = []

    def fetch_json(url, *, expected, params=None):
        requests.append((url, expected, params))
        return receipt(10 + len(requests), expected())

    monkeypatch.setattr(capture_scenario, "API_KEY", "example")
    monkeypatch.setattr(capture_scenario, "fetch_json", fetch_json)
    monkeypatch.setattr(capture_scenario, "fetch", lambda *_: receipt(12.1, {}))
    schedule, inputs = capture_scenario.capture_window(1, 30, "https://example.org")
    assert set(schedule["schedule_receipts"]) == {"5", "6"}
    assert inputs["vessels_wsf"]["received"] < inputs["terminal_space"]["received"]
    assert inputs["fleet"]["received"] != inputs["vessels_wsf"]["received"]
    assert requests[2] == ("https://example.org/ferry-data", list, None)
    assert all(
        call[2] == {"apiaccesscode": "example"}
        for call in requests
        if "wsdot.wa.gov" in call[0]
    )


def test_schedule_receipts_cannot_straddle_the_service_day():
    at = datetime(2025, 11, 25, 3, tzinfo=PT).timestamp()
    split = header(at + 400)
    split["schedule_receipts"]["5"] = receipt(at - 5, {})
    with pytest.raises(ValueError, match="Schedule receipts span"):
        list(scenarios(split, [poll(at + 420)]))
    split["schedule_receipts"]["5"] = {
        "started": at - 0.01,
        "received": at + 10,
        "data": {},
    }
    with pytest.raises(ValueError, match="Schedule receipts span"):
        list(scenarios(split, [poll(at + 420)]))


def test_failed_fleet_replay_preserves_a_terminal_zero(tmp_path, monkeypatch, capsys):
    at = datetime(2025, 11, 25, 10, tzinfo=PT).timestamp()
    source = tmp_path / "receipts.ndjson"
    source.write_text(
        json.dumps(header(at))
        + "\n"
        + json.dumps(poll(at + 45, fleet=None, space=[{"DriveUpSpaceCount": 0}]))
        + "\n"
    )
    monkeypatch.setattr("sys.argv", ["replay_public_inputs", str(source)])
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "replay.db")
    main()
    saved = json.loads(capsys.readouterr().out)
    assert saved["outlook"]["data"] is None
    assert saved["fleet"]["data"] is None
    assert saved["terminal_space"]["data"] == [{"DriveUpSpaceCount": 0}]


def test_collectors_use_saved_fleet_receipt_and_later_generation(tmp_path, monkeypatch):
    raw = scenario_en_route_delayed()
    generation = datetime.fromisoformat(raw["captured_at"])
    now = generation.timestamp()
    raw["vessels"][0]["TimeStamp"] = _ms_date(generation)
    raw["schedules"] = {str(k): v for k, v in raw["schedules"].items()}
    raw["sailing_space"] = []
    monkeypatch.setattr(replay, "_replay_time", None)
    monkeypatch.setattr(replay, "_scenario_data", None)
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "replay.db")
    init_db()
    forecast = Mock(wraps=collector.get_next_sailings)
    cycles = []
    original = collector._collect_cycle

    def tracked_cycle(*args, **kwargs):
        result = original(*args, **kwargs)
        cycles.append(result[3])
        return result

    monkeypatch.setattr(collector, "get_next_sailings", forecast)
    monkeypatch.setattr(collector, "_collect_cycle", tracked_cycle)
    replayed, _ = replay_artifacts(
        tmp_path / "scenario.json",
        raw,
        receipt(now - 15, raw["vessels"]),
        receipt(now - 5, []),
        False,
    )
    assert forecast.call_args.kwargs["vessel_received_at"].timestamp() == now - 15
    assert replayed["outlook.json"]["now"] == int(now)
    assert cycles[0][1:4] == (now - 15, now - 5, now)


def combined_capture(start):
    from datetime import timedelta

    from tests.scenarios import _BI, _ED, _KING, _SEA, _make_sailing, _scenario, _vessel

    def at(minutes):
        return start + timedelta(minutes=minutes)

    def route(origin, destination, dep, vessel, vessel_id, route_id):
        return {
            "DepartingTerminalID": origin["id"],
            "DepartingTerminalName": origin["name"],
            "ArrivingTerminalID": destination["id"],
            "ArrivingTerminalName": destination["name"],
            "SailingNotes": "",
            "Times": [_make_sailing(dep, vessel, 1, vessel_id, [route_id])],
        }

    day = header(at(-20).timestamp())
    day["schedule_receipts"]["5"]["data"] = {
        "ScheduleName": "Combined replay",
        "TerminalCombos": [
            route(_SEA, _BI, at(-38), "Tacoma", 32, 5),
            route(_BI, _SEA, at(0), "Tacoma", 32, 5),
        ],
    }
    day["schedule_receipts"]["6"]["data"] = {
        "ScheduleName": "Combined replay",
        "TerminalCombos": [route(_KING, _ED, at(31), "Spokane", 30, 6)],
    }
    rows = [day]
    for minute, spaces in (
        (-15, 100),
        (-10, 91),
        (-5, 82),
        (0, 70),
        (5, 60),
        (10, 50),
        (15, 31),
        (20, 26),
        (25, 14),
        (30, 0),
        (35, 0),
    ):
        if minute < 15:
            tacoma = _vessel(
                32,
                "Tacoma",
                1,
                _SEA,
                _BI,
                47.62109,
                -122.499347,
                9.2,
                None,
                False,
                at(-17),
                None,
                at(-38),
                "sea-bi",
            )
        else:
            tacoma = _vessel(
                32,
                "Tacoma",
                1,
                _BI,
                _SEA,
                47.622447,
                -122.509073,
                0.1,
                None,
                minute < 25,
                None if minute < 25 else at(22),
                None,
                at(0),
                "sea-bi",
            )
        spokane = _vessel(
            30,
            "Spokane",
            1,
            _KING,
            _ED,
            47.795129,
            -122.494933,
            0.1,
            None,
            minute < 35,
            None if minute < 35 else at(34),
            None,
            at(31),
            "ed-king",
        )
        fleet = _scenario([tacoma, spokane], now=at(minute))["vessels"]
        terminal = {
            "TerminalID": _KING["id"],
            "TerminalName": _KING["name"],
            "DepartingSpaces": [
                {
                    "Departure": _ms_date(at(31)),
                    "IsCancelled": False,
                    "VesselID": 30,
                    "VesselName": "Spokane",
                    "MaxSpaceCount": 100,
                    "SpaceForArrivalTerminals": [
                        {
                            "TerminalID": _ED["id"],
                            "TerminalName": _ED["name"],
                            "ReservableSpaceCount": 0,
                            "DriveUpSpaceCount": spaces,
                            "MaxSpaceCount": 100,
                            "DisplayDriveUpSpace": True,
                        }
                    ],
                }
            ],
        }
        # Separate source receipts by fifteen seconds.
        request = poll(at(minute).timestamp(), fleet=fleet, space=[terminal])
        request["terminal_space"]["received"] = at(minute).timestamp() + 15
        rows.append(request)
    return rows


def test_full_replay_records_both_private_predictions_without_changing_board(
    tmp_path, monkeypatch, capsys
):
    import sqlite3
    from contextlib import closing

    from scripts.check_shadow_collection import audit
    from scripts.score_dock_arrival_shadow import score as score_dock
    from scripts.score_vessel_fill_shadow import score as score_fill

    start = datetime(2026, 7, 2, 12, tzinfo=PT)
    source = tmp_path / "inputs.ndjson"
    source.write_text(
        "".join(json.dumps(row) + "\n" for row in combined_capture(start))
    )
    db_path = tmp_path / "shadows.db"

    def run(extra, artifacts):
        monkeypatch.setattr(
            "sys.argv",
            [
                "replay_public_inputs",
                str(source),
                "--artifacts-dir",
                str(artifacts),
                *extra,
            ],
        )
        main()
        return capsys.readouterr().out

    previous_clock = replay.get_replay_time()
    plain = run([], tmp_path / "plain")
    paired = run(["--shadow-db", str(db_path)], tmp_path / "paired")
    assert paired == plain
    assert replay.get_replay_time() == previous_clock
    for file in (tmp_path / "plain").rglob("*.html"):
        assert (
            file.read_bytes()
            == (tmp_path / "paired" / file.relative_to(tmp_path / "plain")).read_bytes()
        )

    t = start.timestamp()
    with closing(
        sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("delete",)
        space_clock = db.execute(
            "SELECT MIN(collected_at) FROM sailing_space_snapshots"
        ).fetchone()[0]
        fleet_write, fleet_receipt = db.execute(
            "SELECT collected_at, position_received_at FROM vessel_snapshots ORDER BY id LIMIT 1"
        ).fetchone()
        assert datetime.fromisoformat(space_clock).timestamp() == t - 900 + 15
        assert datetime.fromisoformat(fleet_write).timestamp() == t - 900 + 15
        assert datetime.fromisoformat(fleet_receipt).timestamp() == t - 900
        collection = audit(db, t - 1200, "replay")
        assert collection["ready"]
        assert collection["counts"]["dock_monitored"] == 11
        assert collection["counts"]["fill_completed"] == 11
        assert collection["counts"]["fill_timing_comparisons"] == 1
        assert not audit(db, t - 1200, "collector")["ready"]
        dock = score_dock(db, t - 1200, t + 3600)
        fill = score_fill(db, t - 1200, t + 3600)["total"]["fill_timing"]
        assert dock["coverage"]["monitored_issues"] == 11
        assert dock["total"]["scored"] == 1
        assert (
            dock["total"]["candidate_abs_seconds"]
            < dock["total"]["baseline_abs_seconds"]
        )
        assert fill["paired"] == fill["bracketed"] == fill["changed"] == 1
    with closing(sqlite3.connect(db_path)) as db:
        db.execute("SAVEPOINT corrupt_dock")
        db.execute(
            """UPDATE dock_arrival_shadow SET payload=json_remove(payload, '$[0].vessel_id')
               WHERE json_array_length(payload)>0"""
        )
        invalid = audit(db, t - 1200, "replay")
        assert not invalid["ready"]
        assert invalid["counts"]["dock_payload_invalid"] == 1
        assert invalid["counts"]["dock_with_comparison"] == 0
        db.execute("ROLLBACK TO corrupt_dock")
        db.execute("RELEASE corrupt_dock")
        db.execute(
            """UPDATE delay_fill_shadow SET inputs=json_remove(inputs, '$.fill_timing.sources')
               WHERE json_type(inputs, '$.fill_timing')='object'"""
        )
        invalid = audit(db, t - 1200, "replay")
        assert not invalid["ready"]
        assert invalid["counts"]["fill_payload_invalid"] == 1
        assert invalid["counts"]["fill_timing_comparisons"] == 0


def test_shadow_export_wont_overwrite_an_existing_database(tmp_path, monkeypatch):
    path = tmp_path / "existing.db"
    path.write_text("original")
    monkeypatch.setattr(
        "sys.argv",
        ["replay_public_inputs", str(tmp_path / "inputs"), "--shadow-db", str(path)],
    )
    with pytest.raises(SystemExit, match="2"):
        main()
    assert path.read_text() == "original"


def test_history_cadence_uses_start_and_retries_after_failed_write(
    tmp_path, monkeypatch, capsys
):
    from scripts import replay_public_inputs

    t = datetime(2026, 7, 2, 12, tzinfo=PT).timestamp()
    capture = [header(t - 10)]
    for offset, complete in ((0, 0.2), (299, 300.5), (302, 302.2), (310, 310.2)):
        frame = poll(t + offset, fleet=[])
        frame["terminal_space"]["received"] = t + complete
        capture.append(frame)
    source = tmp_path / "inputs.ndjson"
    source.write_text("".join(json.dumps(row) + "\n" for row in capture))
    monkeypatch.setattr("sys.argv", ["replay_public_inputs", str(source)])
    calls = []
    results = iter((True, False, False, True))

    def run(path, scenario, fleet, space, persist_history, **options):
        calls.append(persist_history)
        return {
            "outlook.json": {"now": int(space["received"]), "sailings": []},
            "ferry-data.json": [],
        }, next(results)

    monkeypatch.setattr(replay_public_inputs, "replay_artifacts", run)
    main()
    assert calls == [True, False, True, True]
    assert len(capsys.readouterr().out.splitlines()) == 4
