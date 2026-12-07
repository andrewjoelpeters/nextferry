from backend import replay
from backend.database import init_db
from scripts import replay_berth_timeline
from scripts.replay_berth_timeline import run_case, timeline
from scripts.stress_route_forecasts import instant
from tests.scenarios import _BI, _SEA


def test_shared_berth_changes_hidden_order_before_it_changes_the_feed():
    independent = list(timeline(_SEA, _BI, "sea-bi", 240, False, 2))
    blocked = list(timeline(_SEA, _BI, "sea-bi", 240, True, 2))
    assert independent[0][0] == blocked[0][0] == 1
    assert independent[0][3] == blocked[0][3]
    assert independent[0][2]["B"] < independent[0][2]["A"]
    assert blocked[0][2]["A"] < blocked[0][2]["B"]

    waiting = [
        (minute, scenario)
        for minute, phase, _, scenario, _ in blocked
        if phase == "berth_wait"
    ]
    assert waiting
    for _, scenario in waiting:
        _, inbound = scenario["vessels"]
        assert not inbound["AtDock"]
        assert inbound["DepartingTerminalID"] == _BI["id"]
        assert inbound["Eta"] is None

    # The outbound boat has left by the time its berth can accept the inbound boat.
    turned = [
        (minute, scenario)
        for minute, phase, _, scenario, _ in blocked
        if phase == "turnaround"
    ]
    assert turned
    for minute, scenario in turned:
        assert minute > 240
        assert not scenario["vessels"][0]["AtDock"]
        assert scenario["vessels"][1]["AtDock"]
        assert scenario["vessels"][1]["DepartingTerminalID"] == _SEA["id"]

    finished = [
        scenario
        for _, phase, _, scenario, _ in independent
        if phase == "return_arrived"
    ]
    assert finished
    for scenario in finished:
        returning = scenario["vessels"][1]
        assert returning["AtDock"]
        assert returning["DepartingTerminalID"] == _BI["id"]
        assert returning["ScheduledDeparture"] is None


def test_collector_clears_completed_sailings_after_a_four_hour_hold(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        "backend.database.get_db_path", lambda: tmp_path / "forecast.db"
    )
    init_db()
    observed = []
    collect_once = replay_berth_timeline.collect_once

    def record_poll(**kwargs):
        observed.append((replay.current_time() - instant(0)).total_seconds() / 60)
        return collect_once(**kwargs)

    monkeypatch.setattr(replay_berth_timeline, "collect_once", record_poll)
    trace = list(run_case(_SEA, _BI, "sea-bi", 240, True, 2, sample="fixed_grid"))
    independent = list(
        run_case(_SEA, _BI, "sea-bi", 240, False, 2, sample="fixed_grid")
    )
    grid = list(range(15, 301, 15))
    assert observed == grid * 2
    assert trace[0]["expected"].keys() == {"A", "B"}
    assert trace[0]["first_on_board"] == independent[0]["first_on_board"]
    assert trace[0]["estimates"] == independent[0]["estimates"]
    assert (
        [row["minute"] for row in trace]
        == [row["minute"] for row in independent]
        == grid
    )
    assert next(row["phase"] for row in trace if row["minute"] == 120) == "berth_wait"
    assert (
        next(row["phase"] for row in independent if row["minute"] == 120)
        == "return_arrived"
    )
    assert any(row["phase"] == "berth_wait" for row in trace)
    edge = list(run_case(_SEA, _BI, "sea-bi", 240, True, 2, sample="transition"))
    independent_edge = list(
        run_case(_SEA, _BI, "sea-bi", 240, False, 2, sample="transition")
    )
    assert edge[0]["first_on_board"] == independent_edge[0]["first_on_board"]
    assert edge[0]["estimates"] == independent_edge[0]["estimates"]
    assert any(
        row["phase"] == "turnaround" and row["expected"].keys() == {"B"} for row in edge
    )
    assert trace[-1]["phase"] == "return_arrived"
    assert trace[-1]["expected"] == trace[-1]["estimates"] == {}
