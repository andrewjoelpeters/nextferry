import json
import sqlite3
from datetime import datetime, timedelta

import pytest

from backend import collector, database, replay
from backend.dock_arrival_shadow import DockArrivalShadow
from backend.drive_on import read_replay_artifact, save_replay
from scripts.forecast_health import load_days, render
from scripts.score_dock_arrival_shadow import outcome_evidence, score
from tests.scenarios import _BI, _SEA, _make_sailing


def clock(value):
    return datetime.fromisoformat(f"2026-01-22T{value}-08:00")


SLOT = clock("00:55:00")
ACTUAL = clock("01:39:14")
BEFORE = clock("01:28:04")
DOCK = clock("01:33:04")


def vessel(departing, arriving, **changes):
    return {
        "VesselID": 32,
        "VesselName": "Tacoma",
        "VesselPositionNum": 1,
        "DepartingTerminalID": departing["id"],
        "DepartingTerminalName": departing["name"],
        "DepartingTerminalAbbrev": departing["abbrev"],
        "ArrivingTerminalID": arriving["id"],
        "ArrivingTerminalName": arriving["name"],
        "ArrivingTerminalAbbrev": arriving["abbrev"],
        "Heading": None,
        "OpRouteAbbrev": ["sea-bi"],
        "InService": True,
        "AtDock": True,
        "ScheduledDeparture": SLOT.isoformat(),
        "Eta": None,
        "LeftDock": None,
        "Latitude": 47.622447,
        "Longitude": -122.509073,
        "Speed": 0.1,
        "TimeStamp": clock("01:32:43").isoformat(),
        **changes,
    }


def schedule(origin, destination, departure):
    return {
        "DepartingTerminalID": origin["id"],
        "DepartingTerminalName": origin["name"],
        "ArrivingTerminalID": destination["id"],
        "ArrivingTerminalName": destination["name"],
        "SailingNotes": "",
        "Times": [_make_sailing(departure, "Tacoma", 1, 32, [5])],
    }


class IdleExecutor:
    def __init__(self, **_):
        pass

    def submit(self, *_):
        return self

    def done(self):
        return False


@pytest.mark.parametrize(
    "failure", (None, "duplicate", "missing", "storage", "outcome_duplicate")
)
def test_collector_saves_pair_without_changing_rider_estimate(
    tmp_path, monkeypatch, failure
):
    db_path, output = tmp_path / "ferry.db", tmp_path / "out"
    monkeypatch.setattr(database, "get_db_path", lambda: db_path)
    monkeypatch.setattr(collector, "ThreadPoolExecutor", IdleExecutor)
    monkeypatch.delenv("NEXTFERRY_SCENARIO", raising=False)
    inbound = vessel(
        _SEA,
        _BI,
        AtDock=False,
        Latitude=47.62109,
        Longitude=-122.499347,
        Speed=9.2,
        ScheduledDeparture=clock("00:15:00").isoformat(),
        LeftDock=clock("01:00:29").isoformat(),
        Eta=clock("01:32:00").isoformat(),
        TimeStamp=clock("01:27:52").isoformat(),
    )
    preceding = [inbound]
    if failure == "duplicate":
        preceding.append(dict(inbound, InService=False))
    reports = [(BEFORE, preceding)]
    if failure == "missing":
        reports.append((clock("01:30:00"), []))
    reports.extend(
        (
            (DOCK, [vessel(_BI, _SEA)]),
            (
                clock("01:38:04"),
                [vessel(_BI, _SEA, TimeStamp=clock("01:37:52").isoformat())],
            ),
            (
                clock("01:43:05"),
                [
                    vessel(
                        _BI,
                        _SEA,
                        AtDock=False,
                        LeftDock=ACTUAL.isoformat(),
                        TimeStamp=clock("01:42:35").isoformat(),
                    )
                ],
            ),
        )
    )
    if failure == "outcome_duplicate":
        underway = reports[-1][1]
        underway.append(dict(underway[0], InService=False, AtDock=True, LeftDock=None))
    if failure == "storage":
        original = DockArrivalShadow.record

        def record_then_fail(self, conn, outlook, generated):
            original(self, conn, outlook, generated)
            if outlook["now"] == int(DOCK.timestamp()):
                raise RuntimeError("test shadow savepoint")

        monkeypatch.setattr(DockArrivalShadow, "record", record_then_fail)

    steps = iter(reports)

    def advance(*_):
        now, positions = next(steps)
        monkeypatch.setattr(replay, "_replay_time", now)
        monkeypatch.setattr(
            replay,
            "_scenario_data",
            {
                "vessels": positions,
                "schedules": {
                    "5": {
                        "ScheduleName": "Replay",
                        "TerminalCombos": [
                            schedule(_SEA, _BI, clock("00:15:00")),
                            schedule(_BI, _SEA, SLOT),
                        ],
                    }
                },
                "sailing_space": [],
            },
        )

    advance()
    monkeypatch.setattr(collector.time, "sleep", advance)
    with pytest.raises(StopIteration):
        collector.main(["--no-upload", "--interval", "1", "--output-dir", str(output)])
    issue = int(DOCK.timestamp())
    start, end = clock("00:00:00").timestamp(), clock("23:59:00").timestamp()
    with sqlite3.connect(db_path) as db:
        outlook = read_replay_artifact(db, "outlook", issue)
        assert [
            r["departure"]
            for r in outlook["sailings"]
            if r["scheduled"] == SLOT.timestamp()
        ] == [clock("01:33:00").timestamp()]
        assert all("arrival_floor" not in r for r in outlook["sailings"])
        assert "dock-arrival-floor" not in (output / "ferry-data.json").read_text()
        assert "_unique_fleet_identity" not in (output / "ferry-data.json").read_text()
        scored = score(db, start, end)
        shadow = db.execute(
            "SELECT payload FROM dock_arrival_shadow WHERE observed=?", (issue,)
        ).fetchone()
        if failure == "outcome_duplicate":
            assert scored["total"] == {"issued": 1, "unresolved": 1}
            assert db.execute(
                "SELECT ambiguous FROM departure_positions WHERE poll_minute=?",
                (int(clock("01:43:05").timestamp() // 60),),
            ).fetchone() == (1,)
            return
        if failure:
            assert scored["total"] == {}
            assert scored["coverage"]["monitored_issues"] == len(reports) - (
                failure == "storage"
            )
            assert shadow == (("[]",) if failure != "storage" else None)
            return

        [pair] = json.loads(shadow[0])
        assert pair["candidate"] == clock("01:38:00").timestamp()
        assert scored["coverage"]["monitored_issues"] == len(reports)
        assert scored["total"]["scored"] == 1
        assert scored["total"]["baseline_abs_seconds"] == 374
        assert scored["total"]["candidate_abs_seconds"] == 74
        days = load_days(tmp_path, clock("01:00:00").date())
        page, _ = render(days, dock_arrival=scored)
        assert "Dock arrival shadow" in page
        assert "6.2 → 1.2" in page
        assert "4 / 4 archived issues monitored" in page

        for when in (DOCK, BEFORE):
            stamp = int(when.timestamp())
            saved = read_replay_artifact(db, "outlook", stamp)
            modified = dict(
                saved, generated_at=(when + timedelta(milliseconds=400)).isoformat()
            )
            save_replay(db, "outlook", stamp, modified)
            mismatched = score(db, start, end)
            assert mismatched["coverage"]["monitored_issues"] == 3
            assert mismatched["coverage"]["archive_mismatch"] == 1
            assert bool(mismatched["total"]) == (when != DOCK)
            save_replay(db, "outlook", stamp, saved)

        # A later capture must not reuse a departure clock for a different slot.
        db.execute(
            """INSERT INTO departure_positions
            (poll_minute, vessel_id, received_at, ambiguous, reported_at, origin,
             destination, scheduled, left_dock, at_dock)
            VALUES (?,32,?,0,?,3,7,?,?,0)""",
            (
                int(clock("01:44:00").timestamp() // 60),
                clock("01:44:00").timestamp(),
                clock("01:44:00").timestamp(),
                clock("01:35:00").timestamp(),
                ACTUAL.timestamp(),
            ),
        )
        bounded = outcome_evidence(
            db, {(3, 7, SLOT.timestamp())}, start, clock("01:44:00").timestamp()
        )
        assert bounded[3][32, ACTUAL.timestamp()] == {(3, 7, SLOT.timestamp())}
        conflicting = score(db, start, end)
        assert conflicting["total"] == {"issued": 1, "ambiguous": 1}


def test_reversed_generation_clock_discards_the_preceding_fleet():
    shadow = DockArrivalShadow()
    shadow.observe([], BEFORE.timestamp())
    assert not shadow.valid_generation(BEFORE.timestamp() - 0.001)
    assert shadow.received is None
    assert not shadow.previous
