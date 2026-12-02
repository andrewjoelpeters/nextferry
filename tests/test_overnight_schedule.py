import json
from datetime import date, datetime
from pathlib import Path

import pytest

from backend import replay
from backend.collector import collect_once
from backend.database import init_db
from backend.utils import parse_ms_date
from backend.wsdot_client import get_schedule_today


@pytest.fixture
def overnight(monkeypatch, tmp_path):
    path = Path(__file__).parent / "fixtures/overnight-2026-12-02.json"
    data = json.loads(path.read_text())
    monkeypatch.setattr(replay, "_scenario_data", data)
    monkeypatch.setattr(
        replay, "_replay_time", datetime.fromisoformat(data["captured_at"])
    )
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "ferry.db")
    monkeypatch.setattr("backend.next_sailings.CACHED_DELAYS", {})
    monkeypatch.setattr("backend.next_sailings._last_predictions", {})
    return data


def test_collector_retains_overnight_forecasts_and_morning_cards(overnight):
    init_db()
    artifacts = collect_once(persist_history=False)
    outlook = artifacts["outlook.json"]
    local_times = [
        (
            row["origin"],
            datetime.fromtimestamp(row["scheduled"], replay.PT).strftime("%H:%M"),
            row["vessel"],
        )
        for row in outlook["sailings"]
    ]
    assert local_times == [(3, "00:55", "Tacoma"), (7, "01:35", "Tacoma")]
    assert outlook["day"] == "2026-12-01"
    assert len(outlook["today"]) == 5
    assert all(row["vessel"] == "Tacoma" for row in outlook["today"])
    assert all(
        row["remaining"] is None and row["state"] == "unknown"
        for row in outlook["sailings"]
    )
    board = artifacts["next-sailings.html"]
    for scheduled in ("00:15", "00:55", "01:35", "04:45", "05:30"):
        assert f'data-departure="2026-12-02T{scheduled}:00-08:00"' in board


def test_live_schedule_assignment_takes_precedence_on_exact_overlap(overnight):
    prior = overnight["dated_schedules"]["2026-12-01"]["5"]["TerminalCombos"]
    current = overnight["schedules"]["5"]["TerminalCombos"]
    old_row = next(
        row
        for d in prior
        if d["DepartingTerminalID"] == 3
        for row in d["Times"]
        if parse_ms_date(row["DepartingTime"]).strftime("%H:%M") == "00:55"
    )
    direction = next(d for d in current if d["DepartingTerminalID"] == 3)
    direction["Times"].insert(0, dict(old_row, VesselName="Wenatchee"))

    merged = get_schedule_today(5)
    matching = [
        trip
        for d in merged
        if d.departing_terminal_id == 3
        for trip in d.times
        if trip.scheduled_departure == parse_ms_date(old_row["DepartingTime"])
    ]
    assert [trip.vessel_name for trip in matching] == ["Wenatchee"]


def test_dated_fetch_failure_keeps_morning_and_daytime_avoids_extra_fetch(
    overnight, monkeypatch
):
    calls = []

    def unavailable(route, day):
        calls.append((route, day))
        raise RuntimeError("dated schedule unavailable")

    monkeypatch.setattr("backend.wsdot_client.get_schedule_for_date", unavailable)
    early = get_schedule_today(5)
    assert calls == [(5, date(2026, 12, 1))]
    assert len([trip for d in early for trip in d.times]) == 7

    daytime = get_schedule_today(5, now=datetime(2026, 12, 2, 3, tzinfo=replay.PT))
    assert daytime == early
    assert calls == [(5, date(2026, 12, 1))]
