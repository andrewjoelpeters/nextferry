import sqlite3
from contextlib import closing
from datetime import datetime

from scripts.benchmark_opposite_arrival import replay, return_cases


def clock(hm):
    return f"2026-01-05T{hm}:00-08:00"


def epoch(hm):
    return int(datetime.fromisoformat(clock(hm)).timestamp())


def test_uses_same_poll_opposite_boat_and_brackets_first_dock():
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("""
            CREATE TABLE vessel_snapshots (
                collected_at, vessel_id, departing_terminal_id, arriving_terminal_id,
                at_dock, scheduled_departure, eta, left_dock, vessel_name, in_service
            )
        """)
        db.executemany(
            "INSERT INTO vessel_snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
            [
                (
                    clock("10:19"),
                    1,
                    8,
                    12,
                    0,
                    clock("10:00"),
                    clock("10:27"),
                    clock("10:02"),
                    "A",
                ),
                (
                    clock("10:20"),
                    1,
                    8,
                    12,
                    0,
                    clock("10:00"),
                    clock("10:27"),
                    clock("10:02"),
                    "A",
                ),
                (clock("10:20"), 2, 12, 8, 1, clock("10:14"), None, None, "B"),
                (
                    clock("10:25"),
                    1,
                    8,
                    12,
                    0,
                    clock("10:00"),
                    clock("10:27"),
                    clock("10:02"),
                    "A",
                ),
                (clock("10:30"), 1, 12, 8, 1, clock("10:45"), None, None, "A"),
                (clock("10:30"), 2, 12, 8, 1, clock("10:14"), None, None, "B"),
                (
                    clock("10:35"),
                    2,
                    12,
                    8,
                    0,
                    clock("10:14"),
                    None,
                    clock("10:31"),
                    "B",
                ),
                (
                    clock("10:49"),
                    1,
                    12,
                    8,
                    0,
                    clock("10:45"),
                    None,
                    clock("10:47"),
                    "A",
                ),
            ],
        )
        [arrival] = list(replay(db))
        assert arrival[1:] == (
            epoch("10:20"),
            epoch("10:27"),
            True,
            True,
            "A",
            (epoch("10:25"), epoch("10:30"), True),
        )
        db.execute("""
            CREATE TABLE sailing_space_snapshots (
                departing_terminal_id, arriving_terminal_id, collected_at, departure_time, vessel_name
            )
        """)
        db.execute(
            "INSERT INTO sailing_space_snapshots VALUES (12, 8, ?, ?, 'A')",
            (clock("10:19"), clock("10:45")),
        )
        db.execute(
            "INSERT INTO sailing_space_snapshots VALUES (12, 8, ?, ?, 'A')",
            (clock("10:21"), clock("10:55")),
        )
        [case] = list(return_cases(db, [arrival]))
        assert case[-2:] == (epoch("10:45"), epoch("10:47"))

        db.execute(
            "INSERT INTO sailing_space_snapshots VALUES (3, 7, ?, ?, 'C')",
            (clock("10:20"), clock("10:40")),
        )
        assert list(return_cases(db, [arrival])) == []
