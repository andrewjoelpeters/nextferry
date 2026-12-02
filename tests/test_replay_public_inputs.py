from datetime import datetime

import pytest

from backend.replay import PT
from scripts.replay_public_inputs import scenarios


def receipt(received, data):
    return {"started": received - 0.1, "received": received, "data": data}


def header(at):
    return {"schedule_receipts": {"5": receipt(at - 1, {}), "6": receipt(at, {})}}


def poll(at, *, fleet=(), space=()):
    return {
        "vessels_wsf": receipt(at, fleet),
        "terminal_space": receipt(at + 0.1, space),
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
