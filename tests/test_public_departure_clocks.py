import sqlite3
from datetime import date

from scripts.compare_departure_history import compare


def test_public_history_matches_assignment_and_keeps_conflicts_unknown(tmp_path):
    csv = tmp_path / "wsf.csv"
    csv.write_text(
        "Vessel, Departing, Arriving, Scheduled Depart, Actual Depart, Date \n"
        "WallaWalla,Kingston,Edmonds,12:45,12:47,11/29/2026,\n"
        "WallaWalla,Kingston,Edmonds,13:30,13:33,11/29/2026,\n"
        "WallaWalla,Kingston,Edmonds,13:30,13:35,11/29/2026,\n"
        "WallaWalla,Kingston,Edmonds,01:30,01:32,11/01/2026,\n"
        "WallaWalla,Edmonds,Kingston,12:45,12:50,11/29/2026,\n"
        "WallaWalla,Kingston,Edmonds,23:30,01:20,11/01/2026,\n"
        "WallaWalla,Kingston,Edmonds,23:30,01:25,11/01/2026,\n"
        "WallaWalla,Kingston,,12:45,12:47,11/29/2026,\nWallaWalla,Edmonds\n"
    )
    with sqlite3.connect(":memory:") as db:
        db.execute(
            "create table sailing_events(vessel_name,departing_terminal_id,arriving_terminal_id,scheduled_departure,actual_departure)"
        )
        db.executemany(
            "insert into sailing_events values('Walla Walla',12,8,?,?)",
            [
                ("2026-11-29T12:45:00-08:00", "2026-11-29T12:47:27-08:00"),
                ("2026-11-29T13:30:00-08:00", "2026-11-29T13:35:17-08:00"),
            ],
        )
        report = compare(
            db, [csv, csv], "Walla Walla", date(2026, 11, 1), date(2026, 11, 29)
        )
    assert report["comparisons"] == {
        "same_actual_clock_text": 1,
        "conflicting_clocks": 2,
        "export_only": 1,
    }
    assert report["excluded_export_rows"] == {
        "truncated_row": 2,
        "ambiguous_scheduled_clock": 2,
        "unknown_or_untracked_direction": 2,
    }
    assert report["export_actual_clock_ambiguous_on_scheduled_date"] == 1
    assert report["disagreements"][0]["archive"] == []
    assert report["disagreements"][1]["export"] == ["13:33", "13:35"]
