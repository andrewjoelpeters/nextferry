import json
import sqlite3
from datetime import datetime, timedelta

import pytest

from backend.replay import PT
from scripts.audit_loading_order import compare, departure_records
from tests.scenarios import _vessel


@pytest.fixture
def dock_replay(tmp_path):
    def wall(hour, minute, second=0):
        return datetime(2026, 1, 3, hour, minute, second, tzinfo=PT)

    def capture(kind, time, rows):
        path = tmp_path / f"{kind}_{time:%Y%m%d_%H%M%S}.jsonl"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    origin = dict(id=12, name="Kingston", abbrev="kin")
    destination = dict(id=8, name="Edmonds", abbrev="edm")
    assignments = [("Puyallup", wall(5, 0)), ("Spokane", wall(5, 25))]
    received = wall(5, 24)
    vessels = []
    with sqlite3.connect(":memory:") as db:
        db.executescript("""
            CREATE TABLE vessel_snapshots (
                collected_at, departing_terminal_id, arriving_terminal_id,
                vessel_name, scheduled_departure, at_dock, in_service
            );
            CREATE TABLE sailing_events (
                departing_terminal_id, arriving_terminal_id, vessel_name,
                scheduled_departure, actual_departure
            );
        """)
        for position, (name, scheduled) in enumerate(assignments, start=1):
            db.execute(
                "INSERT INTO vessel_snapshots VALUES (?, 12, 8, ?, ?, 1, 1)",
                (received.isoformat(), name, scheduled.isoformat()),
            )
            boat = _vessel(
                position,
                name,
                position,
                origin,
                destination,
                47.79513,
                -122.49493,
                0,
                0,
                True,
                None,
                None,
                scheduled,
                "ed-king",
            )
            boat["TimeStamp"] = (received - timedelta(seconds=1)).isoformat()
            vessels.append(boat)
        capture("vessels", received, vessels)
        for time, remaining in [(wall(5, 19), 45), (wall(5, 24, 2), 5)]:
            capture(
                "sailing_space",
                time,
                [
                    dict(
                        DepartingTerminalID=12,
                        ArrivingTerminalID=8,
                        DepartureTime=slot.isoformat(),
                        VesselName=name,
                        DriveUpSpaceCount=count,
                        MaxSpaceCount=100,
                    )
                    for (name, slot), count in zip(
                        assignments, [10, remaining], strict=True
                    )
                ],
            )
        db.executemany(
            "INSERT INTO sailing_events VALUES (12, 8, ?, ?, ?)",
            [
                (name, slot.isoformat(), actual.isoformat())
                for (name, slot), actual in zip(
                    assignments, [wall(5, 40), wall(5, 28)], strict=True
                )
            ],
        )
        yield db, wall, capture
    db.close()


def test_order_uses_receipts_available_at_reconstructed_issue(dock_replay, tmp_path):
    db, wall, _ = dock_replay
    result = compare(db, tmp_path)

    assert result["counts"]["corrected"] == 1
    assert result["changed"][0]["issue"] == wall(5, 24, 2).timestamp()
    assert result["changed"][0]["recorded_first"] == "Spokane"

    strict = compare(db, tmp_path, strict_fleet_cutoff=True)
    assert strict["counts"]["missing_fresh_space_pair"] == 1
    assert strict["changed"] == []


def test_order_needs_both_future_departures_to_score(dock_replay, tmp_path):
    db, _, _ = dock_replay
    db.execute("DELETE FROM sailing_events WHERE vessel_name = 'Puyallup'")
    result = compare(db, tmp_path)

    assert result["counts"]["changed_without_pair_outcome"] == 1
    assert result["counts"]["corrected"] == 0
    assert result["counts"]["regressed"] == 0


def test_empty_space_capture_breaks_the_pair(dock_replay, tmp_path):
    db, wall, capture = dock_replay
    capture("sailing_space", wall(5, 24, 1), [])

    assert compare(db, tmp_path)["changed"] == []


def test_bare_slot_cannot_hide_a_competing_departure(dock_replay, tmp_path):
    db, wall, _ = dock_replay
    db.execute(
        "INSERT INTO sailing_events VALUES (12, 8, ?, ?, ?)",
        ("Relief", "2026-01-03T05:25:00", wall(5, 30).isoformat()),
    )
    result = compare(db, tmp_path)

    assert result["counts"]["changed_without_pair_outcome"] == 1
    assert result["counts"]["corrected"] == 0


def test_source_clock_after_issue_cannot_make_pair_credible(dock_replay, tmp_path):
    db, wall, capture = dock_replay
    receipt = wall(5, 24)
    original = tmp_path / "vessels_20260103_052400.jsonl"
    vessels = [json.loads(row) for row in original.read_text().splitlines()]
    vessels[0]["TimeStamp"] = (receipt + timedelta(milliseconds=500)).isoformat()
    capture("vessels", receipt, vessels)
    capture("sailing_space", receipt, [])

    result = compare(db, tmp_path, strict_fleet_cutoff=True)

    assert result["counts"]["missing_credible_dock_pair"] == 1
    assert result["counts"]["reference_with_pair_outcome"] == 0


def test_repeated_hour_slot_cannot_certify_either_fold(dock_replay):
    db, _, _ = dock_replay
    db.execute(
        "INSERT INTO sailing_events VALUES (12, 8, ?, ?, ?)",
        ("Spokane", "2025-11-02T01:25:00", "2025-11-02T01:33:00-07:00"),
    )

    records = departure_records(db)

    for fold in (0, 1):
        slot = datetime(2025, 11, 2, 1, 25, tzinfo=PT, fold=fold)
        assert records[12, 8, slot.timestamp()] == {("Spokane", None)}
