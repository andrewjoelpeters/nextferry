import json
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from backend import collector, wsdot_client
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


@pytest.mark.parametrize("failure", ["write_rollback", "future_receipt"])
def test_shadow_lives_with_exact_outlook_and_is_removed_on_same_second_failure(
    tmp_path, monkeypatch, failure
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
            (
                positions,
                generated + 0.1
                if data is next_outlook and failure == "future_receipt"
                else received,
                None,
                generated,
            ),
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
        shadow = read_replay_artifact(db, ARTIFACT, issue)
        shadow["flags"][0]["unassigned_source"] = received + 1
        save_replay(db, ARTIFACT, issue, shadow)
        assert (
            inspect(db, issue, issue + 1)["by_day"]["2025-11-25"]["unverified_shadow"]
            == 1
        )

    def fail_midwrite(conn, *args):
        original(conn, *args)
        raise RuntimeError("controlled shadow failure")

    original = collector.record_docked_assignment
    if failure == "write_rollback":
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
        shadow = {"generated": generated, "eligible": 0, "flags": []}
        save_replay(db, ARTIFACT, issue, shadow)
        [no_receipt] = inspect(db, issue, issue + 1)["by_day"].values()
        assert no_receipt["unverified_shadow"] == 1
        shadow["fleet_received"] = generated - 0.1
        save_replay(db, ARTIFACT, issue, shadow)
        [covered] = inspect(db, issue, issue + 1)["by_day"].values()
        assert covered["covered_issues"] == 1 and covered["flags"] == 0
        payload["generated_at"] = datetime.fromtimestamp(
            generated + 0.25, UTC
        ).isoformat()
        save_replay(db, "outlook", issue, payload)
        [stale] = inspect(db, issue, issue + 1)["by_day"].values()
    assert stale["unverified_shadow"] == 1 and stale["covered_issues"] == 0


@pytest.mark.parametrize("duplicate_index", [0, 1])
def test_live_client_preserves_ambiguity_from_filtered_inactive_report(
    monkeypatch, duplicate_index
):
    records = json.loads(FIXTURE.read_text())[0]["vessels"]
    conflict = {**records[duplicate_index], "InService": False}
    monkeypatch.setattr(wsdot_client, "APIAccessCode", "example")
    monkeypatch.setattr(wsdot_client, "get_replay_time", lambda: None)
    response = Mock(ok=True)
    response.json.return_value = [*records, conflict]
    monkeypatch.setattr(wsdot_client.requests, "get", Mock(return_value=response))
    positions = collector.get_vessel_positions()
    assert [boat.vessel_id for boat in positions] == [25, 30]
    assert all(
        "_source_identity_ambiguous" not in boat.model_dump() for boat in positions
    )
    received, _, row = case(0)
    assert assignment_shadow([row], positions, received, received + 0.25)["flags"] == []
