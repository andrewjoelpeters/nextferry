import sqlite3
from contextlib import closing

from backend.inbound_position import TERMINALS
from backend.stale_assignment_shadow import Position, return_witness
from scripts.replay_stale_assignments import iso, summarize


def test_warns_only_after_a_witnessed_reverse_crossing():
    old = Position(4000, 3990, (3, 7), 1000, None, True, TERMINALS[3], 0)
    opposite = Position(2430, 2420, (7, 3), 2500, None, True, TERMINALS[7], 0)
    returning = Position(3290, 3280, (7, 3), 2500, 2520, False, (47.61, -122.44), 18)
    assert return_witness(old, [opposite, returning]) == (opposite, returning)

    assert return_witness(old, [returning]) is None
    assert return_witness(old, [opposite, returning._replace(received=4001)]) is None
    assert return_witness(old, [opposite, returning._replace(scheduled=1000)]) is None
    assert return_witness(old, [opposite, returning._replace(left=3279)]) is None
    assert return_witness(old._replace(scheduled=3900), [opposite, returning]) is None
    assert (
        return_witness(
            old, [opposite, returning, opposite._replace(received=3970, source=3960)]
        )
        is None
    )
    assert (
        return_witness(
            old,
            [opposite, returning, returning._replace(received=3400, scheduled=3600)],
        )
        is None
    )
    assert return_witness(
        old, [opposite, returning, returning._replace(received=3400)]
    ) == (opposite, returning)


def test_a_long_hold_with_stationary_vessel_does_not_trigger_the_warning():
    old = Position(9000, 8990, (12, 8), 1000, None, True, TERMINALS[12], 0)
    previous = old._replace(received=8700, source=8690)
    assert return_witness(old, [previous]) is None


def test_later_position_can_refute_an_earlier_reverse_crossing_witness():
    old = Position(4000, 3990, (3, 7), 1000, None, True, TERMINALS[3], 0)
    opposite = Position(2430, 2420, (7, 3), 2500, None, True, TERMINALS[7], 0)
    returning = Position(3290, 3280, (7, 3), 2500, 2520, False, (47.61, -122.44), 18)
    later = returning._replace(received=3970, source=3960)
    assert return_witness(old, [opposite, returning, later]) is None
    approach = later._replace(coords=TERMINALS[3], speed=1)
    assert return_witness(old, [opposite, returning, approach]) == (opposite, returning)


def test_conflicting_local_departure_does_not_validate_a_replacement():
    old = Position(4000, 3990, (3, 7), 1000, None, True, TERMINALS[3], 0)
    slot = (3, 7, 1000, "Wenatchee")
    flagged = {slot: (old, (old, old))}
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("""CREATE TABLE sailing_events (
            departing_terminal_id, arriving_terminal_id, vessel_name,
            scheduled_departure, actual_departure
        )""")
        db.execute(
            "INSERT INTO sailing_events VALUES (3, 7, 'Relief', ?, ?)",
            (iso(1000), iso(2000)),
        )
        assert summarize(db, {slot}, flagged)["outcomes"] == {
            "replacement_recorded_as_departed": 1
        }
        db.execute(
            "INSERT INTO sailing_events VALUES (3, 7, 'Wenatchee', ?, ?)",
            (iso(1000)[:-6], iso(2000)),
        )
        assert summarize(db, {slot}, flagged)["outcomes"] == {"unresolved": 1}
