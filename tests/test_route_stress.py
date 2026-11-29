from scripts.stress_route_forecasts import run_case
from tests.scenarios import _BI, _SEA


def test_isolated_delay_only_blocks_other_boat_in_shared_slip_world():
    # The same public snapshot admits two different next boats.
    separate = run_case(_SEA, _BI, "sea-bi", 240, False, 2, 5)
    shared = run_case(_SEA, _BI, "sea-bi", 240, True, 2, 5)
    assert separate["wrong_next_boat"] and not shared["wrong_next_boat"]
    assert abs(separate["return_error"]) < 15
    assert shared["return_error"] < -180


def test_available_berth_and_departed_boat_match_control():
    assert run_case(_SEA, _BI, "sea-bi", 0, False, 2, 5) == run_case(
        _SEA, _BI, "sea-bi", 0, True, 2, 5
    )
