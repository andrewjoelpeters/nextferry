import sqlite3
from contextlib import closing

import pytest

from scripts.backtest_wsf_delay_notices import compare, decode, epoch, horizon_forecast

ISSUE = epoch("2026-06-22T06:10:00-07:00")
NOTICE = (int(ISSUE * 1000) - 3000, "spokane", (30, 40), 1200)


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


@pytest.fixture
def history():
    with closing(sqlite3.connect(":memory:")) as db:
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
        yield db


def test_alert_cutoff_and_authoritative_assignment(history):
    cutoff = int(ISSUE * 1000)
    recovered = (cutoff + 1, "spokane", None, 1200)
    result = compare(history, {"ed-king": [NOTICE, recovered]})
    assert result["groups"]["named"]["telemetry"]["resolved"] == 1
    assert result["groups"]["named"]["notice_midpoint"]["late_over_10"] == 1
    assert result["groups"]["named"]["bounded_blend"]["late_over_10"] == 0
    assert (
        compare(history, {"ed-king": [NOTICE, (cutoff, *recovered[1:])]})["groups"][
            "all"
        ]["telemetry"]["resolved"]
        == 0
    )
    history.execute("""INSERT INTO sailing_space_snapshots
                    VALUES(12,8,'2026-06-22T06:25:00-07:00','Walla Walla','2026-06-22T06:09:30-07:00')""")
    assert (
        compare(history, {"ed-king": [NOTICE]})["groups"]["all"]["telemetry"][
            "resolved"
        ]
        == 0
    )


@pytest.mark.parametrize(
    "conflict", ["off_route", "legacy_event", "new_space_poll", "intervening_movement"]
)
def test_as_of_frames_and_conflicting_outcomes_invalidate_pairs(history, conflict):
    if conflict in ("new_space_poll", "intervening_movement"):
        history.execute("""UPDATE vessel_snapshots SET at_dock=0,
            departing_terminal_id=8,arriving_terminal_id=12,
            scheduled_departure='2026-06-22T05:25:00-07:00',
            left_dock='2026-06-22T06:00:00-07:00',eta='2026-06-22T06:21:00-07:00'""")
        history.execute("""INSERT INTO sailing_space_snapshots
            VALUES(12,8,'2026-06-22T06:25:00-07:00','Spokane','2026-06-22T06:08:30-07:00')""")
    assert (
        compare(history, {"ed-king": [NOTICE]})["groups"]["all"]["telemetry"][
            "resolved"
        ]
        == 1
    )
    if conflict == "off_route":
        history.execute("""INSERT INTO vessel_snapshots VALUES(
            'Spokane','2026-06-22T06:09:30-07:00',0,NULL,NULL,NULL,NULL,NULL,0)""")
    elif conflict == "legacy_event":
        history.execute("""INSERT INTO sailing_events
            VALUES(12,8,'2026-06-22T06:25:00','Walla Walla','2026-06-22T06:30:00')""")
    elif conflict == "new_space_poll":
        history.execute("""INSERT INTO sailing_space_snapshots
            VALUES(10,11,'2026-06-22T07:00:00-07:00','Walla Walla','2026-06-22T06:09:30-07:00')""")
    else:
        history.execute("""INSERT INTO sailing_events
            VALUES(8,12,'2026-06-22T06:00:00-07:00','Spokane','2026-06-22T06:14:00-07:00')""")
    assert (
        compare(history, {"ed-king": [NOTICE]})["groups"]["all"]["telemetry"][
            "resolved"
        ]
        == 0
    )


def test_inbound_docked_readiness_rounds_up_before_crossing():
    scheduled = epoch("2026-06-22T06:25:00-07:00")
    poll = (
        ISSUE,
        True,
        8,
        12,
        epoch("2026-06-22T05:50:00-07:00"),
        None,
        epoch("2026-06-22T05:59:13-07:00"),
    )
    eta, floor = horizon_forecast((12, 8), scheduled, ISSUE, poll)
    assert eta == floor == epoch("2026-06-22T06:55:00-07:00")
