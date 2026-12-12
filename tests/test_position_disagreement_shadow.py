from collections import deque
from datetime import datetime, timedelta

import pytest

from backend import collector, display_processing, next_sailings, utils
from backend.database import init_db
from backend.replay import PT
from backend.serializers import RawDeparture, RawDirectionalSchedule
from tests.test_next_sailings import _dt_to_wsdot, _make_vessel


def test_collector_builds_shadow_from_same_position_receipts_and_keeps_rider_output(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "ferry.db")
    init_db()
    issued = datetime(2025, 12, 17, 9, 20, tzinfo=PT)
    current = issued
    assigned = issued - timedelta(minutes=45)
    scheduled = issued + timedelta(minutes=15)
    vessel = _make_vessel(scheduled_departure=assigned, route="ed-king", name="Spokane")
    vessel.departing_terminal_id, vessel.arriving_terminal_id = 12, 8

    def schedule(origin, destination, stamp):
        return RawDirectionalSchedule(
            DepartingTerminalID=origin,
            DepartingTerminalName=str(origin),
            ArrivingTerminalID=destination,
            ArrivingTerminalName=str(destination),
            SailingNotes="",
            Times=[
                RawDeparture(
                    DepartingTime=_dt_to_wsdot(stamp),
                    VesselName="Spokane",
                    VesselPositionNum=1,
                )
            ],
        )

    schedules = [schedule(12, 8, assigned), schedule(8, 12, scheduled)]
    monkeypatch.setattr(collector, "get_vessel_positions", lambda: [vessel])
    monkeypatch.setattr(collector, "get_sailing_space", list)
    monkeypatch.setattr(
        collector,
        "get_schedule_today",
        lambda route, *, now: schedules if route == 6 else [],
    )
    for module in (collector, next_sailings, display_processing, utils):
        monkeypatch.setattr(module, "current_time", lambda: current)

    history = deque(maxlen=4)
    for minutes, lat, lon, docked in [
        (-10, 47.81250, -122.39900, False),
        (-5, 47.81323, -122.38505, True),
        (0, 47.79512, -122.49490, False),
    ]:
        current = issued + timedelta(minutes=minutes)
        vessel.timestamp = current - timedelta(seconds=5)
        vessel.latitude, vessel.longitude = lat, lon
        vessel.at_dock = docked
        vessel.speed = 0 if docked else 14
        vessel.left_dock = None
        if minutes == 0:
            vessel.left_dock = current - timedelta(seconds=90)
        artifacts, _, _, observations = collector._collect_cycle(
            False, position_history=history
        )

    shadows = observations[-1]
    assert len(shadows) == 1
    proposed = shadows[0]
    assert proposed["departure"] == int(scheduled.timestamp())
    assert proposed["baseline"] > proposed["departure"]
    published, _, _, _ = collector._collect_cycle(False)
    assert artifacts == published
    assert all(
        "position_disagreement" not in str(value) for value in artifacts.values()
    )

    # No history across ambiguous or unavailable polls.
    history[-2] = None
    current = issued + timedelta(minutes=1)
    _, _, _, observations = collector._collect_cycle(False, position_history=history)
    assert observations[-1] == []


def test_private_candidates_are_archived_and_same_second_replacement_clears_them(
    tmp_path, monkeypatch
):
    import json
    from contextlib import closing

    from backend.database import get_connection
    from backend.drive_on import read_replay_artifact
    from backend.position_disagreement_shadow import ARTIFACT, VERSION

    when = 1765992000
    artifact = {"now": when, "sailings": []}
    proposal = dict(origin=8, destination=12, scheduled=when + 900, vessel="Spokane")
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "ferry.db")
    monkeypatch.delenv("NEXTFERRY_SCENARIO", raising=False)
    proposed = iter(([proposal], None))
    generated = iter((when + 0.1, when + 0.7))

    def cycle(*args, **kwargs):
        return (
            {
                "outlook.json": artifact,
                "meta.json": {"route_count": 2, "vessel_count": 1},
            },
            60,
            False,
            ([], when - 3, None, next(generated), next(proposed)),
        )

    monkeypatch.setattr(collector, "_collect_cycle", cycle)
    output = tmp_path / "live"
    args = ["--once", "--no-upload", "--output-dir", str(output)]
    collector.main(args)
    with closing(get_connection()) as conn:
        assert read_replay_artifact(conn, ARTIFACT, when) == dict(
            generated=when + 0.1,
            receipt=when - 3,
            version=VERSION,
            candidates=[proposal],
        )
    assert json.loads((output / "outlook.json").read_text()) == artifact
    assert not (output / f"{ARTIFACT}.json").exists()
    collector.main(args)
    with closing(get_connection()) as conn:
        assert read_replay_artifact(conn, ARTIFACT, when) is None
        assert read_replay_artifact(conn, "outlook", when) == artifact


@pytest.mark.parametrize("failure", ("observe", "future_receipt", "backwards_receipt"))
def test_bad_receipt_does_not_count_as_a_completed_shadow(
    tmp_path, monkeypatch, failure
):
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "ferry.db")
    init_db()
    issued = datetime(2025, 12, 17, 9, 20, tzinfo=PT)
    history = deque(maxlen=4)
    received = issued
    if failure == "future_receipt":
        received += timedelta(seconds=10)
    elif failure == "backwards_receipt":
        history.append(((received + timedelta(seconds=10)).timestamp(), {}))
    times = iter((received, issued, issued, issued))
    monkeypatch.setattr(collector, "current_time", lambda: next(times))
    monkeypatch.setattr(collector, "get_vessel_positions", list)
    monkeypatch.setattr(collector, "get_sailing_space", list)
    monkeypatch.setattr(collector, "get_schedule_today", lambda _, *, now: [])
    if failure == "observe":

        def fail(*args):
            raise RuntimeError("unable to capture positions")

        monkeypatch.setattr(collector.position_disagreement_shadow, "observe", fail)
    _, _, _, observations = collector._collect_cycle(False, position_history=history)
    assert observations[-1] is None
    assert history[-1] is None
