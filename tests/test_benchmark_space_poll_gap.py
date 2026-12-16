import sqlite3
from contextlib import closing
from datetime import UTC, datetime

from scripts.benchmark_space_poll_gap import compare_drop, observed_outcome, score


def test_one_dropped_read_keeps_the_latest_real_count():
    points = [(stamp, 65 - index) for index, stamp in enumerate(range(600, 1081, 60))]
    scores = compare_drop(points, 1380, 1)
    assert scores == {
        "intact": ("space", None),
        "reset": ("unknown", None),
        "bridge": ("space", None),
    }
    assert compare_drop([*points[:-1], (1140, 55)], 1380, 1) is None


def test_poll_gap_outcome_uses_strict_clocks_and_requires_the_same_deck():
    valid = [(1080, {("A", 15, 100)}), (1140, {("A", 10, 100)})]
    later_zero = (1200, {("A", 0, 100)})
    assignment = {("A", 1260)}
    assert (
        observed_outcome([*valid, later_zero], 1080, assignment, "A", 100, 1080)
        == "later_zero"
    )
    assert (
        observed_outcome([*valid, later_zero], 1080, {("A", 1200)}, "A", 100, 1080)
        == "positive_near_departure"
    )
    assert (
        observed_outcome(
            [(1080, {("A", 0, 100)}), *valid[1:]], 1080, {("A", 1200)}, "A", 100, 1080
        )
        == "positive_near_departure"
    )
    assert (
        observed_outcome(
            [*valid, later_zero], 1080, {("A", 1260), ("B", 1250)}, "A", 100, 1080
        )
        == "unresolved"
    )
    assert (
        observed_outcome(
            [*valid, (1200, {("A", 0, 101)})], 1080, assignment, "A", 100, 1080
        )
        == "unresolved"
    )


def test_archive_keeps_subsecond_cutoff_and_departure_order():
    def stamp(seconds):
        return datetime.fromtimestamp(seconds, UTC).isoformat()

    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE sailing_events (departing_terminal_id, arriving_terminal_id,
                scheduled_departure, vessel_name, actual_departure);
            CREATE TABLE sailing_space_snapshots (departing_terminal_id, arriving_terminal_id,
                departure_time, collected_at, vessel_name, drive_up_space_count, max_space_count);
        """)
        db.execute(
            "INSERT INTO sailing_events VALUES (12,8,?,'A',?)",
            (stamp(1380), stamp(1080.7)),
        )
        db.executemany(
            "INSERT INTO sailing_space_snapshots VALUES (12,8,?,?,'A',?,100)",
            [(stamp(1380), stamp(t), 65) for t in range(600, 1021, 60)]
            + [(stamp(1380), stamp(1080.8), 0)],
        )
        assert score(db, 0, 2000)[1]["all"]["unresolved"] == 1
        db.execute("UPDATE sailing_events SET actual_departure=?", (stamp(1080.9),))
        assert score(db, 0, 2000)[1]["all"]["later_zero"] == 1
        db.execute("UPDATE sailing_events SET actual_departure='1970-01-01T00:18:00.9'")
        assert score(db, 0, 2000)[1]["all"]["unresolved"] == 1

        db.execute("UPDATE sailing_events SET actual_departure=?", (stamp(1220),))
        db.execute("DELETE FROM sailing_space_snapshots WHERE drive_up_space_count=0")
        db.executemany(
            "INSERT INTO sailing_space_snapshots VALUES (12,8,?,?,'A',20,100)",
            [(stamp(1380), stamp(t)) for t in (1130, 1190)],
        )
        assert score(db, 0, 2000)[1]["all"]["positive_near_departure"] == 1
        db.execute(
            "INSERT INTO sailing_space_snapshots VALUES (12,8,?,?,'B',20,100)",
            (stamp(2100), stamp(1160)),
        )
        narrow = score(db, 0, 2000)[1]["all"]
        wide = score(db, 0, 2200)[1]["all"]
        assert narrow == wide
        assert narrow["unresolved"] == 1

        db.execute("DELETE FROM sailing_space_snapshots")
        db.execute(
            "INSERT INTO sailing_space_snapshots VALUES (12,8,?,?,'A',20,100)",
            (stamp(1380), stamp(-10000)),
        )
        assert not score(db, 1300, 1400)[1]


def test_missing_count_breaks_positive_coverage_but_preserves_a_zero():
    assignment = {("A", 1260)}
    for missing in ([], {("A", None, 100)}):
        frames = [(1110, missing), (1140, {("A", 20, 100)}), (1200, {("A", 10, 100)})]
        assert (
            observed_outcome(frames, 1080, assignment, "A", 100, 1080) == "unresolved"
        )
        frames[1] = (1140, {("A", 0, 100)})
        assert (
            observed_outcome(frames, 1080, assignment, "A", 100, 1080) == "later_zero"
        )
