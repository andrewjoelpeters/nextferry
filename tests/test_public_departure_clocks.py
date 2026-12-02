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


def test_export_clock_never_selects_the_only_favorable_outcome():
    from scripts.audit_export_only_space import joined_outcome

    frames = [
        (t, {("puyallup", n, 100)})
        for t, n in [(100, 8), (400, 6), (700, 4), (900, 3), (1020, 0)]
    ]
    # One candidate precedes the first zero and another follows it.
    assert (
        joined_outcome(frames, "puyallup", 700, 1100, {940, 1060})[0]
        == "departure_sensitive"
    )
    assert (
        joined_outcome(frames, "puyallup", 700, 1100, {1040, 1060})[0]
        == "reported_zero"
    )
    assert joined_outcome(frames, "puyallup", 700, 1100, {680, 1060}) == (
        "possibly_departed",
        None,
    )
    swapped = frames[:4] + [(1020, {("tacoma", 0, 100)})]
    assert (
        joined_outcome(swapped, "puyallup", 700, 1100, {1040, 1060})[0]
        == "interrupted_history"
    )


def test_conflicting_export_only_slot_never_enters_space_cohort(tmp_path):
    from scripts.audit_export_only_space import audit

    path = tmp_path / "wsf.csv"
    path.write_text(
        "Vessel,Departing,Arriving,Scheduled Depart,Actual Depart,Date\n"
        "Puyallup,Kingston,Edmonds,12:45,12:47,11/29/2026\n"
        "Puyallup,Kingston,Edmonds,12:45,12:50,11/29/2026\n"
    )
    with sqlite3.connect(":memory:") as db:
        db.executescript("""
            CREATE TABLE sailing_events(departing_terminal_id,arriving_terminal_id,scheduled_departure,vessel_name);
            CREATE TABLE vessel_snapshots(departing_terminal_id,arriving_terminal_id,scheduled_departure,
                vessel_name,vessel_id,left_dock,in_service,at_dock,collected_at);
            CREATE TABLE sailing_space_snapshots(departing_terminal_id,arriving_terminal_id,departure_time,
                collected_at,vessel_name,drive_up_space_count,max_space_count);
            INSERT INTO sailing_space_snapshots VALUES(12,8,'2026-11-29T12:45:00-08:00',
                '2026-11-29T12:40:00-08:00','Puyallup',8,100);
        """)
        result = audit(db, [path], "Puyallup", date(2026, 11, 29), date(2026, 11, 29))
    assert result["export_only_slots"] == result["with_valid_count"] == 0
    assert result["excluded_conflicting_export_only_slots"] == 1


def test_vesselwatch_uses_colman_for_seattle(tmp_path):
    from scripts.compare_departure_history import read_exports

    path = tmp_path / "Puyallup.csv"
    path.write_text(
        "Vessel,Departing,Arriving,Scheduled Depart,Actual Depart,Date\n"
        "Puyallup,Colman,Bainbridge,22:40,22:47,10/24/2026\n"
        "Puyallup,Bainbridge,Colman,20:10,20:09,10/24/2026\n"
    )
    day = date(2026, 10, 24)
    records, excluded = read_exports([path], "Puyallup", day, day)
    assert {pair: clocks for (pair, _), clocks in records.items()} == {
        (7, 3): {"22:47"},
        (3, 7): {"20:09"},
    }
    assert not excluded
