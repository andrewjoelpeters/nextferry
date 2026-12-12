import json
from contextlib import closing
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from backend import collector
from backend.database import get_connection
from backend.drive_on import read_replay_artifact
from backend.inbound_position import TERMINALS


def vessel(source, direction, scheduled, docked, coords, speed, *, left=None):
    origin, destination = direction
    return SimpleNamespace(
        vessel_id=1,
        vessel_name="Wenatchee",
        timestamp=datetime.fromtimestamp(source, UTC),
        departing_terminal_id=origin,
        arriving_terminal_id=destination,
        scheduled_departure=datetime.fromtimestamp(scheduled, UTC),
        left_dock=datetime.fromtimestamp(left, UTC) if left is not None else None,
        at_dock=docked,
        latitude=coords[0],
        longitude=coords[1],
        speed=speed,
        in_service=True,
    )


@pytest.mark.parametrize(
    "mode", ["normal", "failed_write", "future_receipt", "omitted_vessel"]
)
def test_collector_saves_private_witnesses_on_the_same_issue(
    tmp_path, monkeypatch, mode
):
    frames = [
        (2430, vessel(2420, (7, 3), 2500, True, TERMINALS[7], 0)),
        (3290, vessel(3280, (7, 3), 2500, False, (47.61, -122.44), 18, left=2520)),
        (4000, vessel(3990, (3, 7), 1000, True, TERMINALS[3], 0)),
    ]
    if mode == "omitted_vessel":
        frames.insert(2, (3600, None))
    observations = iter(frames)
    call = dict(
        origin=3,
        destination=7,
        scheduled=1000,
        vessel="Wenatchee",
        observed=4000,
        departure=4000,
        state="unknown",
        availability="missing",
        remaining=None,
        capacity=None,
        version="test",
        fill=None,
    )
    saved = {"now": 4000, "sailings": [call]}

    def collect(*args, **kwargs):
        observed, report = next(observations)
        received = observed + int(observed == 4000 and mode == "future_receipt")
        outlook = saved if observed == 4000 else {"now": observed, "sailings": []}
        return (
            {
                "outlook.json": outlook,
                "meta.json": {"vessel_count": 1, "route_count": 1},
            },
            60,
            False,
            ([report] if report is not None else [], received, None, observed + 0.25),
        )

    def pause(_):
        if (tmp_path / "out" / "outlook.json").exists():
            current = json.loads((tmp_path / "out" / "outlook.json").read_text())
            if current["now"] == 4000:
                raise StopIteration

    monkeypatch.delenv("NEXTFERRY_SCENARIO", raising=False)
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "ferry.db")
    monkeypatch.setattr(collector, "get_db_path", lambda: tmp_path / "ferry.db")
    monkeypatch.setattr(collector, "_collect_cycle", collect)
    monkeypatch.setattr(collector, "build_week", lambda _: {"days": {}})
    for name in ("archive_bulletins", "archive_cameras", "archive_service_posts"):
        monkeypatch.setattr(collector, name, lambda _: None)
    monkeypatch.setattr(collector.time, "sleep", pause)
    if mode == "failed_write":
        record = collector.record_stale_assignment_flags

        def fail_after_write(*args):
            record(*args)
            if args[-1] > 4000:
                raise RuntimeError("simulated shadow write failure")

        monkeypatch.setattr(
            collector, "record_stale_assignment_flags", fail_after_write
        )
    with pytest.raises(StopIteration):
        collector.main(
            ["--interval", "1", "--no-upload", "--output-dir", str(tmp_path / "out")]
        )

    assert json.loads((tmp_path / "out" / "outlook.json").read_text()) == saved
    with closing(get_connection()) as db:
        assert read_replay_artifact(db, "outlook", 4000) == saved
        rows = db.execute(
            """SELECT generated, fleet_received, position_reported, reverse_dock,
                      reverse_underway, reverse_dock_received, reverse_underway_received,
                      reverse_scheduled, reverse_left_dock FROM stale_assignment_shadow"""
        ).fetchall()
        assert [tuple(row) for row in rows] == (
            [(4000.25, 4000, 3990, 2420, 3280, 2430, 3290, 2500, 2520)]
            if mode == "normal"
            else []
        )
