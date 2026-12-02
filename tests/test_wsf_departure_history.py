from datetime import UTC, datetime

import pytest
import requests

from scripts import capture_wsf_departure_history
from scripts.score_public_next_departure import score as score_next
from scripts.score_public_predictions import score
from tests.scenarios import _ms_date
from tests.test_score_public_next_departure import kingston, reversal
from tests.test_score_public_predictions import movement, poll


def history(*trips, **receipt):
    return [
        {
            "vessel": "A",
            "start": "1969-12-31",
            "end": "1969-12-31",
            "started": 3000,
            "received": 3001,
            "http_status": 200,
            "data": [
                {
                    "Vessel": "A",
                    "VesselId": 1077,
                    "Departing": "Kingston",
                    "Arriving": "Edmonds",
                    "ScheduledDepart": _ms_date(datetime.fromtimestamp(slot, UTC)),
                    "ActualDepart": _ms_date(datetime.fromtimestamp(actual, UTC)),
                }
                for slot, actual in trips
            ],
            **receipt,
        }
    ]


def test_history_resolves_missing_live_clock_and_preserves_fractional_time():
    history_only = [
        poll(960, 970, 40),
        poll(1140, 1145, 38, fleet=[movement(actual=None)]),
    ]
    assert score(history_only, 15)["departure_coverage"] == {"no_departure_evidence": 1}
    results = score(history_only, 15, history((1900, 1100.125)))
    assert results["departure_coverage"] == {"scored": 1}
    assert results["sailings"][0]["forecast_error_seconds"] == 19.875


def test_matching_sources_agree_and_disagreements_remain_unscored():
    live = [poll(960, 970, 40), poll(1140, 1145, 38, fleet=[movement()])]
    assert score(live, 15, history((1900, 1100))) == score(live, 15)
    assert score(live, 15, history((1900, 1101)))["departure_coverage"] == {
        "ambiguous_departure": 1
    }
    assert score(live, 15, history((1900, 1100), (1930, 1100)))[
        "departure_coverage"
    ] == {"ambiguous_departure": 1}


@pytest.mark.parametrize(
    "changes",
    [{"AtDock": True}, {"VesselName": "B"}],
)
def test_history_cannot_override_conflicting_live_positions(changes):
    row = dict(movement(actual=None), **changes)
    live = [poll(960, 970, 40), poll(1140, 1145, 38, fleet=[row])]
    assert score(live, 15, history((1900, 1100)))["departure_coverage"] == {
        "ambiguous_departure": 1
    }


def test_agreeing_departure_clocks_cannot_hide_a_fresh_docked_contradiction():
    fleet = [movement(), dict(movement(actual=None), AtDock=True)]
    live = [poll(960, 970, 40), poll(1140, 1145, 38, fleet=fleet)]
    assert score(live, 15)["departure_coverage"] == {"scored": 1}
    assert score(live, 15, history((1900, 1100)))["departure_coverage"] == {
        "ambiguous_departure": 1
    }


def test_invalid_history_neither_creates_a_clock_nor_changes_live_evidence():
    live = [poll(960, 970, 40), poll(1140, 1145, 38, fleet=[movement()])]
    invalid = [
        *history((1900, 1101), http_status=403),
        *history((1900, 1101), start="1970-01-01", end="1970-01-01"),
        *history((1900, 3100)),
        *history((1900, 1101), vessel="B"),
    ]
    assert score(live, 15, invalid) == score(live, 15)


def test_history_can_resolve_second_boat_but_never_certifies_an_outage():
    nearby = reversal(missing=True)
    result = score_next(nearby, history((720, 1110)))
    assert kingston(result)["truth"]["vessel"] == "B"
    gap = score_next(reversal(gap=True, missing=True), history((720, 1110)))
    assert kingston(gap)["truth"]["status"] == "fleet_coverage_gap"


def test_fractional_schedule_does_not_alias_a_whole_second_slot():
    board = poll(960, 970, 40)
    missing = poll(1140, 1145, 38, fleet=[movement(actual=None)])
    fractional_history = history((1900.75, 1100))
    assert score([board, missing], 15, fractional_history)["departure_coverage"] == {
        "no_departure_evidence": 1
    }

    row = movement(actual=1099)
    row["ScheduledDeparture"] = datetime.fromtimestamp(1900.75, UTC).isoformat()
    fractional_live = poll(1140, 1145, 38, fleet=[row])
    assert score([board, fractional_live], 15)["departure_coverage"] == {
        "no_departure_evidence": 1
    }
    combined = score([board, fractional_live], 15, history((1900, 1100)))
    assert combined["departure_coverage"] == {"scored": 1}
    assert combined["sailings"][0]["actual_departure"] == 1100


def test_failed_capture_records_status_without_request_url_or_credential(monkeypatch):
    def failed_request(url, **kwargs):
        assert url.endswith("/A%20Boat/2026-12-01/2026-12-02")
        raise requests.ConnectionError("includes private access code")

    monkeypatch.setattr(capture_wsf_departure_history.requests, "get", failed_request)
    result = capture_wsf_departure_history.capture("A Boat", "2026-12-01", "2026-12-02")
    assert result["error"] == "ConnectionError"
    assert result["data"] is None
    assert result["started"] <= result["received"]
    assert "private" not in str(result)


def test_public_history_uses_walla_walla_alias_in_request_and_result(monkeypatch):
    receipt = history((1900, 1100), vessel="Walla Walla")[0]
    row = dict(receipt["data"][0], Vessel="WallaWalla")
    receipt["data"] = [row]

    class Response:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return [row]

    def request(url, **kwargs):
        assert "/WallaWalla/" in url
        return Response()

    monkeypatch.setattr(capture_wsf_departure_history.requests, "get", request)
    result = capture_wsf_departure_history.capture(
        "Walla Walla", "1969-12-31", "1969-12-31"
    )
    assert result["data"] == [row]
    assert list(capture_wsf_departure_history.history_departures([receipt])) == [
        ((12, 8, 1900), "Walla Walla", 1100.0)
    ]
