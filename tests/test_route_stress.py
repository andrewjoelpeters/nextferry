from scripts.stress_route_forecasts import run_case
from tests.scenarios import _BI, _SEA


def test_isolated_delay_only_blocks_other_boat_in_shared_slip_world():
    # The same public snapshot admits two different next boats.
    separate = run_case(_SEA, _BI, "sea-bi", 240, False, 2, 5)
    shared = run_case(_SEA, _BI, "sea-bi", 240, True, 2, 5)
    assert separate["predicted_next"] == shared["predicted_next"]
    assert separate["predicted_return"] == shared["predicted_return"]
    assert separate["actual_next"] == "B" and shared["actual_next"] == "A"
    assert shared["actual_return_minute"] >= 250
    assert separate["actual_return_minute"] < shared["actual_return_minute"]


def test_available_berth_and_departed_boat_match_control():
    assert run_case(_SEA, _BI, "sea-bi", 0, False, 2, 5) == run_case(
        _SEA, _BI, "sea-bi", 0, True, 2, 5
    )
