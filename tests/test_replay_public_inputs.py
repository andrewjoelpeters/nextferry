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
    replayed = replay_artifacts(
        tmp_path / "scenario.json",
        raw,
        receipt(now - 15, raw["vessels"]),
        receipt(now - 5, []),
        False,
    )
    assert forecast.call_args.kwargs["vessel_received_at"].timestamp() == now - 15
    assert replayed["outlook.json"]["now"] == int(now)
    assert cycles[0][1:] == (now - 15, now - 5, now)
