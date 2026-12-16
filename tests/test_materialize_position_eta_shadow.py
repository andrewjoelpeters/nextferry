import json
import sqlite3
import zlib
from contextlib import closing

import pytest

from backend.inbound_position import POSITION_SHADOW_VERSION
from scripts.materialize_position_eta_shadow import materialize


def test_position_shadow_archive_preserves_exact_issues_and_changes_only_departure(
    tmp_path,
):
    reference = tmp_path / "reference.db"
    candidate = tmp_path / "candidate.db"
    row = dict(
        scheduled=2000,
        departure=2200,
        state="filling",
        fill=2100,
        position_eta_shadow=dict(departure=2050, version=POSITION_SHADOW_VERSION),
    )
    different_version = dict(
        row, position_eta_shadow=dict(departure=2050, version="old")
    )
    past_departure = dict(
        row, position_eta_shadow=dict(departure=900, version=POSITION_SHADOW_VERSION)
    )
    cancelled = dict(row, state="cancelled")
    original = dict(
        now=1000, sailings=[row, different_version, past_departure, cancelled]
    )
    unchanged = zlib.compress(
        json.dumps(dict(now=1010, sailings=[different_version])).encode()
    )
    with closing(sqlite3.connect(reference)) as db:
        db.execute("CREATE TABLE drive_on_replays (artifact, observed, payload)")
        db.executemany(
            "INSERT INTO drive_on_replays VALUES ('outlook', ?, ?)",
            [(1000, zlib.compress(json.dumps(original).encode())), (1010, unchanged)],
        )
        db.commit()
    assert materialize(reference, candidate) == {"outlooks": 2, "changed_rows": 1}
    with closing(sqlite3.connect(candidate)) as db:
        (stamp, saved), (other, untouched) = db.execute(
            "SELECT observed,payload FROM drive_on_replays ORDER BY observed"
        ).fetchall()
    assert (stamp, other) == (1000, 1010)
    assert untouched == unchanged
    assert json.loads(zlib.decompress(saved)) == dict(
        original,
        sailings=[
            dict(row, departure=2050),
            different_version,
            past_departure,
            cancelled,
        ],
    )
    with pytest.raises(FileExistsError):
        materialize(reference, candidate)

    invalid = tmp_path / "invalid.db"
    with closing(sqlite3.connect(reference)) as db:
        db.execute("UPDATE drive_on_replays SET observed=1020 WHERE observed=1010")
        db.commit()
    with pytest.raises(ValueError, match="Outlook clock does not match"):
        materialize(reference, invalid)
    assert not invalid.exists()
