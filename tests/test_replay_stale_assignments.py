from backend.inbound_position import TERMINALS
from scripts.replay_stale_assignments import Position, return_witness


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


def test_a_long_hold_with_stationary_vessel_does_not_trigger_the_warning():
    old = Position(9000, 8990, (12, 8), 1000, None, True, TERMINALS[12], 0)
    previous = old._replace(received=8700, source=8690)
    assert return_witness(old, [previous]) is None
