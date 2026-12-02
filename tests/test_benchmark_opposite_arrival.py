import sqlite3
from contextlib import closing
from datetime import datetime

from scripts.benchmark_opposite_arrival import replay, return_cases


def clock(hm):
    return f"2026-01-05T{hm}:00-08:00"


def epoch(hm):
    return int(datetime.fromisoformat(clock(hm)).timestamp())


def vessel_history(db):
    db.execute("""
        CREATE TABLE vessel_snapshots (
            collected_at, vessel_id, departing_terminal_id, arriving_terminal_id,
            at_dock, scheduled_departure, eta, left_dock, vessel_name, in_service
        )
    """)


def test_uses_same_poll_opposite_boat_and_brackets_first_dock():
    with closing(sqlite3.connect(":memory:")) as db:
        vessel_history(db)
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
                    "2026-01-05T10:04:50-08:00",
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
                    "2026-01-05T10:04:50-08:00",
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
                    "2026-01-05T10:04:50-08:00",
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
        assert case[-3:] == (4, epoch("10:45"), epoch("10:47"))
        db.execute(
            "INSERT INTO sailing_space_snapshots VALUES (12, 8, ?, ?, 'A')",
            ("2026-01-05T10:20:00.000001-08:00", clock("10:50")),
        )
        assert list(return_cases(db, [arrival, arrival])) == [case]
        db.execute(
            "INSERT INTO vessel_snapshots VALUES (?, 1, 12, 8, 0, ?, NULL, ?, 'A', 1)",
            (clock("10:39"), clock("10:37"), clock("10:38")),
        )
        assert list(return_cases(db, [arrival])) == []
        db.execute(
            "DELETE FROM vessel_snapshots WHERE collected_at=?", (clock("10:39"),)
        )

        db.execute(
            "INSERT INTO sailing_space_snapshots VALUES (3, 7, ?, ?, 'C')",
            (clock("10:20"), clock("10:40")),
        )
        assert list(return_cases(db, [arrival])) == []

        db.executemany(
            "INSERT INTO vessel_snapshots VALUES (?, 3, ?, ?, 1, ?, NULL, NULL, 'C', 1)",
            [
                (clock("10:20"), 8, 12, clock("10:37")),
                (clock("10:20"), 12, 8, clock("10:50")),
            ],
        )
        assert list(replay(db)) == []


def test_later_reappearance_cannot_invalidate_a_training_bracket():
    with closing(sqlite3.connect(":memory:")) as db:
        vessel_history(db)

        def add_batch(day):
            db.executemany(
                "INSERT INTO vessel_snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
                [
                    (
                        f"{day}T10:20:00-08:00",
                        1,
                        8,
                        12,
                        0,
                        "2025-12-28T10:00:00-08:00",
                        f"{day}T10:27:00-08:00",
                        "2025-12-28T10:04:50-08:00",
                        "A",
                    ),
                    (
                        f"{day}T10:20:00-08:00",
                        2,
                        12,
                        8,
                        1,
                        f"{day}T10:14:00-08:00",
                        None,
                        None,
                        "B",
                    ),
                    (
                        f"{day}T10:24:00-08:00",
                        1,
                        12,
                        8,
                        1,
                        f"{day}T10:45:00-08:00",
                        None,
                        None,
                        "A",
                    ),
                ],
            )

        add_batch("2025-12-28")
        [training] = list(replay(db))
        assert training[-1] is not None
        add_batch("2026-01-06")
        assert list(replay(db)) == [training]
