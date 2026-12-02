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


@pytest.mark.parametrize("fail_shadow", [False, True])
def test_collector_saves_private_witnesses_on_the_same_issue(
    tmp_path, monkeypatch, fail_shadow
):
    observations = iter(
        (
            (2430, vessel(2420, (7, 3), 2500, True, TERMINALS[7], 0)),
            (3290, vessel(3280, (7, 3), 2500, False, (47.61, -122.44), 18, left=2520)),
            (4000, vessel(3990, (3, 7), 1000, True, TERMINALS[3], 0)),
        )
    )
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
        outlook = saved if observed == 4000 else {"now": observed, "sailings": []}
        return (
            {
                "outlook.json": outlook,
                "meta.json": {"vessel_count": 1, "route_count": 1},
            },
            60,
            False,
            ([report], observed, None, observed + 0.25),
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
    if fail_shadow:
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
            "SELECT generated,fleet_received,position_reported,reverse_dock,reverse_underway FROM stale_assignment_shadow"
        ).fetchall()
        assert [tuple(row) for row in rows] == (
            [] if fail_shadow else [(4000.25, 4000, 3990, 2420, 3280)]
        )
