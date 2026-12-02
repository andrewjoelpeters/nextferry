import json
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

from backend import collector
from backend.database import get_connection, init_db
from backend.docked_assignment import ARTIFACT, assignment_shadow
from backend.drive_on import VERSION, read_replay_artifact, save_replay
from backend.serializers import Vessel
from scripts.inspect_docked_assignment_shadow import inspect

FIXTURE = (
    Path(__file__).with_name("fixtures") / "kingston-docked-vessels-2025-11-25.json"
)


def case(index):
    record = json.loads(FIXTURE.read_text())[index]
    time = datetime.fromisoformat(record["received"])
    received = time.timestamp()
    positions = [Vessel.model_validate(row) for row in record["vessels"]]
    scheduled = int(positions[0].scheduled_departure.timestamp())
    published = dict(
        origin=12,
        destination=8,
        scheduled=scheduled,
        observed=int(received),
        departure=int(received) // 60 * 60,
        vessel="Puyallup",
        state="unknown",
        availability="missing",
        capacity=None,
        remaining=None,
        fill=None,
        version=VERSION,
    )
    return received, positions, published


@pytest.mark.parametrize("index", [0, 1])
def test_archived_kingston_snapshots_flag_assignment_uncertainty(index):
    received, positions, row = case(index)
    result = assignment_shadow([row], positions, received, received + 0.75)
    assert result["eligible"] == 1
    [flag] = result["flags"]
    assert (flag["listed_vessel_id"], flag["unassigned_vessel_id"]) == (25, 30)
    assert flag["published_departure"] == row["departure"]
    assert not assignment_shadow([row, row], positions, received, received + 0.75)[
        "flags"
    ]
    assert not assignment_shadow(
        [dict(row, state="cancelled")], positions, received, received + 0.75
    )["flags"]
    assert not assignment_shadow(
        [row], [*positions, positions[1]], received, received + 0.75
    )["flags"]
    assert not assignment_shadow([row], positions, received, received + 181)["flags"]


def test_shadow_lives_with_exact_outlook_and_is_removed_on_same_second_failure(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("NEXTFERRY_SCENARIO", raising=False)
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "ferry.db")
    received, positions, row = case(0)
    issue = int(received)
    outlook = {
        "now": issue,
        "generated_at": datetime.fromtimestamp(received + 0.25, UTC).isoformat(),
        "sailings": [row],
    }
    next_outlook = {
        "now": issue,
        "generated_at": datetime.fromtimestamp(received + 0.75, UTC).isoformat(),
        "sailings": [],
    }
    versions = iter([(outlook, received + 0.25), (next_outlook, received + 0.75)])

    def cycle(*_, **__):
        data, generated = next(versions)
        return (
            {"outlook.json": data, "meta.json": {"route_count": 1, "vessel_count": 2}},
            60,
            False,
            (positions, received, None, generated),
        )

    monkeypatch.setattr(collector, "_collect_cycle", cycle)
    destination = tmp_path / "out"
    args = ["--once", "--no-upload", "--output-dir", str(destination)]
    collector.main(args)
    assert (destination / "outlook.json").read_text() == json.dumps(
        outlook, separators=(",", ":")
    )
    assert not (destination / f"{ARTIFACT}.json").exists()
    with closing(get_connection()) as db:
        [flag] = read_replay_artifact(db, ARTIFACT, issue)["flags"]
        assert flag["unassigned_vessel"] == "Spokane"
        assert len(inspect(db, issue, issue + 1)["flags"]) == 1

    def fail_midwrite(conn, *args):
        original(conn, *args)
        raise RuntimeError("controlled shadow failure")

    original = collector.record_docked_assignment
    monkeypatch.setattr(collector, "record_docked_assignment", fail_midwrite)
    collector.main(args)
    with closing(get_connection()) as db:
        assert read_replay_artifact(db, ARTIFACT, issue) is None
        assert read_replay_artifact(db, "outlook", issue) == next_outlook
        result = inspect(db, issue, issue + 1)
    assert result["by_day"]["2025-11-25"]["missing_shadow"] == 1


def test_inspector_distinguishes_coverage_with_zero_flags_from_a_stale_pair(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "ferry.db")
    init_db()
    issue = int(case(0)[0])
    generated = issue + 0.5
    payload = {
        "now": issue,
        "generated_at": datetime.fromtimestamp(generated, UTC).isoformat(),
        "sailings": [],
    }
    with closing(get_connection()) as db:
        save_replay(db, "outlook", issue, payload)
        db.execute("INSERT INTO outlook_clocks VALUES (?,?,NULL)", (issue, generated))
        save_replay(
            db, ARTIFACT, issue, {"generated": generated, "eligible": 0, "flags": []}
        )
        [covered] = inspect(db, issue, issue + 1)["by_day"].values()
        assert covered["covered_issues"] == 1 and covered["flags"] == 0
        payload["generated_at"] = datetime.fromtimestamp(
            generated + 0.25, UTC
        ).isoformat()
        save_replay(db, "outlook", issue, payload)
        [stale] = inspect(db, issue, issue + 1)["by_day"].values()
    assert stale["unverified_shadow"] == 1 and stale["covered_issues"] == 0
