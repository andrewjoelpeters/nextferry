import json
import sqlite3

import pytest

from scripts.index_public_archive import index


def test_archive_index_excludes_conflicting_departures_and_ambiguous_clock(tmp_path):
    directory = tmp_path / "captures"
    directory.mkdir()
    base = dict(
        VesselID=1,
        VesselName="test",
        DepartingTerminalID=7,
        ArrivingTerminalID=3,
        AtDock=False,
        InService=True,
        ScheduledDeparture="2025-11-02T08:00:00-08:00",
        LeftDock="2025-11-02T08:02:00-08:00",
        OpRouteAbbrev=["sea-bi"],
    )
    conflict = dict(base, VesselID=2)
    (directory / "vessels_20251102_080500.jsonl").write_text(
        "\n".join(
            map(
                json.dumps,
                [base, conflict, dict(conflict, LeftDock="2025-11-02T08:04:00-08:00")],
            )
        )
    )
    (directory / "vessels_20251102_013000.jsonl").write_text(json.dumps(base))
    space = dict(
        base,
        DepartureTime=base["ScheduledDeparture"],
        DriveUpSpaceCount=20,
        MaxSpaceCount=100,
    )
    (directory / "sailing_space_20251102_080500.jsonl").write_text(json.dumps(space))
    output = tmp_path / "output.db"
    counts = index(directory, output)
    assert counts["ambiguous_clock_files"] == 1 and counts["sailing_events"] == 1
    with sqlite3.connect(output) as db:
        assert db.execute("SELECT vessel_id FROM sailing_events").fetchall() == [(1,)]
    with pytest.raises(FileExistsError):
        index(directory, output)
