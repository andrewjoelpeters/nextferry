import sqlite3
from contextlib import closing
from datetime import datetime, timedelta

from backend.replay import PT
from scripts.audit_departure_movement import Position
from scripts.audit_docked_departures import TERMINALS
from scripts.audit_missing_departure_windows import audit, export_status, tracks

SCHEDULED = datetime(2026, 1, 3, 23, 55, tzinfo=PT)
SLOT = (7, 3, SCHEDULED.timestamp())
LATITUDE, LONGITUDE = TERMINALS[7]


def report(minutes, west=0, *, docked=False, slot=SLOT):
    return Position(
        SCHEDULED.timestamp() + 60 * minutes,
        slot,
        docked,
        LATITUDE,
        LONGITUDE - west,
    )


def test_windows_need_exact_continuous_assignment_and_no_return():
    dock = report(5, docked=True)
    start = report(10, 0.015)
    next_position = report(15, 0.030)
    assert list(tracks({1: [dock, start, next_position]})) == [
        ((1, *SLOT), dock.stamp, start.stamp)
    ]

    # Other assignments should not lend a docked report, and a conflicting
    # observation in the position sequence breaks the movement witness.
    for samples in (
        [dock._replace(assignment=(7, 3, 100)), start, next_position],
        [dock, report(7, slot=()), start, next_position],
        [dock, start, next_position, report(18, docked=True)],
        [dock, start, next_position, report(17, slot=()), report(18, docked=True)],
        [dock, start, next_position, report(17, slot=()), report(30, docked=True)],
    ):
        assert list(tracks({1: samples})) == []


def test_printed_departure_minute_can_cross_midnight_but_cannot_pick_a_fold():
    assert (
        export_status(
            {"00:03"}, SCHEDULED.timestamp(), report(5).stamp, report(10).stamp
        )
        == "overlapping_export_minute"
    )
    assert (
        export_status(
            {"00:06"}, SCHEDULED.timestamp(), report(5).stamp, report(10).stamp
        )
        == "disputed_export_minute"
    )
    fallback = datetime(2025, 11, 2, 1, 25, tzinfo=PT).timestamp()
    assert (
        export_status({"01:32"}, fallback, fallback, fallback + 420)
        == "unplaced_export_clock"
    )


def test_nonexistent_local_clock_cannot_be_placed_in_departure_audit():
    spring = datetime(2026, 3, 8, 6, 45, tzinfo=PT).timestamp()
    assert (
        export_status({"02:30"}, spring, spring + 300, spring + 600)
        == "unplaced_export_clock"
    )


def test_conflicting_raw_clocks_remain_evidence_without_creating_an_index_label(
    tmp_path,
):
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE sailing_events(
                vessel_id, vessel_name, departing_terminal_id, arriving_terminal_id,
                scheduled_departure, actual_departure
            );
            CREATE TABLE vessel_snapshots(
                vessel_id, vessel_name, departing_terminal_id, arriving_terminal_id,
                scheduled_departure, left_dock, collected_at, in_service, at_dock
            );
        """)
        for minutes in (8, 14):
            db.execute(
                "INSERT INTO vessel_snapshots VALUES (1,'Tacoma',7,3,?,?,?,1,0)",
                (
                    SCHEDULED.isoformat(),
                    (SCHEDULED + timedelta(minutes=minutes)).isoformat(),
                    (SCHEDULED + timedelta(minutes=20)).isoformat(),
                ),
            )
        csv = tmp_path / "history.csv"
        csv.write_text(
            "Vessel,Departing,Arriving,Scheduled Depart,Actual Depart,Date\n"
            "Tacoma,Seattle,Bainbridge Island,23:55,00:03,01/03/2026\n"
        )

        results = audit(
            db,
            {1: [report(5, docked=True), report(10, 0.015), report(15, 0.030)]},
            [csv],
        )
        (case,) = results["missing"]
        assert case["status"] == "overlapping_export_minute"
        assert case["reported_clocks"] == [report(8).stamp, report(14).stamp]
        assert case["reported_clocks_inside"] == [report(8).stamp]
        assert results["counts"]["missing_with_unique_clock_inside"] == 1
        assert case["outbound_at"] == report(10).stamp
        assert not db.execute("SELECT * FROM sailing_events").fetchall()

        db.execute(
            "INSERT INTO sailing_events VALUES (2,'Relief',7,3,?,?)",
            (SCHEDULED.replace(tzinfo=None).isoformat(), SCHEDULED.isoformat()),
        )
        result = audit(
            db,
            {1: [report(5, docked=True), report(10, 0.015), report(15, 0.030)]},
        )
        assert result["missing"] == []
        assert result["counts"]["slot_indexed_to_another_vessel"] == 1
