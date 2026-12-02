from datetime import date

from scripts.benchmark_demand_history import benchmark


def test_frozen_history_excludes_embargo_and_test_labels():
    start = date(2026, 1, 5)
    key = (3, 7, False, 4, "unknown", "unknown")
    training = (date(2025, 12, 15), *key, True)
    embargo = (date(2026, 1, 2), *key, False)
    test = (start, *key, False)
    unresolved = (start, *key, None)
    result = benchmark([test, embargo, training, unresolved], start)
    assert result["training_labels"] == 1
    assert result["available"] == 2 and result["resolved"] == 1
    assert result == benchmark([training, embargo], start, [unresolved, test])
    assert result == benchmark(iter([test, embargo, training, unresolved]), start)
    doubled = benchmark([training, embargo], start, [test, test])
    assert result["brier"] == doubled["brier"]


def test_missing_count_censors_open_but_preserves_a_confirmed_zero():
    import sqlite3

    from scripts.benchmark_demand_history import examples

    db = sqlite3.connect(":memory:")
    db.executescript("""
        CREATE TABLE vessel_snapshots(departing_terminal_id,arriving_terminal_id,
            scheduled_departure,vessel_name,left_dock,collected_at,in_service,at_dock);
        CREATE TABLE sailing_space_snapshots(departing_terminal_id,arriving_terminal_id,
            departure_time,collected_at,vessel_name,drive_up_space_count,max_space_count);
        INSERT INTO vessel_snapshots VALUES(3,7,'2026-01-06T15:00Z','A',
            '2026-01-06T15:00Z','2026-01-06T15:04Z',1,0);
        """)
    for minute, count in [(55, 10), (56, None), (57, 0), (58, None), (59, 2)]:
        db.execute(
            "INSERT INTO sailing_space_snapshots VALUES(3,7,'2026-01-06T15:00Z',?,'A',?,100)",
            (f"2026-01-06T14:{minute}Z", count),
        )
    # A preceding slot observed before the cutoff provides context. A closer
    # scheduled slot visible only in a later receipt cannot replace it.
    db.execute(
        "INSERT INTO sailing_space_snapshots VALUES(3,7,'2026-01-06T14:15Z','2026-01-06T14:15Z','A',0,100)"
    )
    [target] = list(examples(db, 5, date(2026, 1, 5)))
    assert target[-2:] == ("zero", True)
    db.execute(
        "INSERT INTO sailing_space_snapshots VALUES(3,7,'2026-01-06T14:35Z','2026-01-06T14:56Z','A',80,100)"
    )
    assert list(examples(db, 5, date(2026, 1, 5))) == [target]
    assert list(examples(db, 5, date(2026, 1, 5)))[0][-1] is True
    db.execute(
        "UPDATE sailing_space_snapshots SET drive_up_space_count=2 WHERE drive_up_space_count=0"
    )
    assert list(examples(db, 5, date(2026, 1, 5)))[0][-1] is None
    db.close()


def test_previous_sailing_uses_only_the_latest_available_receipt():
    from scripts.benchmark_demand_history import previous_space

    frames = [(170, {("A", 40, 100)}), (210, {("A", 0, 100)})]
    assert previous_space((160, frames), 200) == "positive"
    assert previous_space((160, frames), 210) == "zero"
    assert previous_space((160, frames), 5000) == "unknown"
    assert previous_space((210, frames), 200) == "unknown"
    assert previous_space((160, frames + [(220, {("A", None, 100)})]), 220) == "unknown"
