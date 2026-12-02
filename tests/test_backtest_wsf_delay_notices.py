import sqlite3
from contextlib import closing

from scripts.backtest_wsf_delay_notices import compare, decode, epoch


def test_decodes_vessel_and_route_reports_and_abstains_on_recovery():
    assert decode("Edm/King - #1 Spokane is Running 15-20 Minutes Behind Schedule") == (
        "ed-king",
        "spokane",
        (15, 20),
    )
    assert decode(
        "Sea/BI - Update - Both Vessels running an estimated 20 to 35 minutes behind schedule"
    ) == ("sea-bi", "route", (20, 35))
    assert decode("Edm/King- #1 Vessel is back on schedule Read full alert") == (
        "ed-king",
        "vessel",
        None,
    )
    assert (
        decode("Edm/King - #1 Spokane running 30-20 minutes behind schedule")[2] is None
    )


def test_alert_cutoff_and_authoritative_assignment(tmp_path):
    with closing(sqlite3.connect(tmp_path / "test.db")) as db:
        db.executescript("""
            CREATE TABLE vessel_snapshots(
              vessel_name,collected_at,at_dock,departing_terminal_id,arriving_terminal_id,
              scheduled_departure,left_dock,eta,in_service
            );
            CREATE TABLE sailing_space_snapshots(
              departing_terminal_id,arriving_terminal_id,departure_time,vessel_name,collected_at
            );
            CREATE TABLE sailing_events(
              departing_terminal_id,arriving_terminal_id,scheduled_departure,vessel_name,actual_departure
            );
            INSERT INTO vessel_snapshots VALUES(
              'Spokane','2026-06-22T06:09:00-07:00',1,12,8,
              '2026-06-22T06:25:00-07:00',NULL,NULL,1
            );
            INSERT INTO sailing_events VALUES(
              12,8,'2026-06-22T06:25:00-07:00','Spokane','2026-06-22T06:28:00-07:00'
            );
        """)
        cutoff = int(epoch("2026-06-22T06:10:00-07:00") * 1000)
        first = (cutoff - 3000, "spokane", (30, 40), 1200)
        recovered = (cutoff + 1, "spokane", None, 1200)
        result = compare(db, {"ed-king": [first, recovered]})
        assert result["groups"]["named"]["telemetry"]["resolved"] == 1
        assert result["groups"]["named"]["notice_midpoint"]["late_over_10"] == 1
        assert result["groups"]["named"]["bounded_blend"]["late_over_10"] == 0
        assert (
            compare(db, {"ed-king": [first, (cutoff, *recovered[1:])]})["groups"][
                "all"
            ]["telemetry"]["resolved"]
            == 0
        )
        db.execute("""INSERT INTO sailing_space_snapshots
                   VALUES(12,8,'2026-06-22T06:25:00-07:00','Walla Walla','2026-06-22T06:09:30-07:00')""")
        assert (
            compare(db, {"ed-king": [first]})["groups"]["all"]["telemetry"]["resolved"]
            == 0
        )
