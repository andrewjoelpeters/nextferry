from datetime import UTC, datetime

import pytest

from scripts.score_public_next_departure import paired_replays, score


def stamp(value):
    return datetime.fromtimestamp(value, UTC).isoformat()


def vessel(name, scheduled, actual, timestamp):
    return {
        "VesselID": 1 if name == "A" else 2,
        "VesselName": name,
        "DepartingTerminalID": 12,
        "ArrivingTerminalID": 8,
        "InService": True,
        "AtDock": actual is None,
        "ScheduledDeparture": stamp(scheduled),
        "LeftDock": stamp(actual) if actual else None,
        "TimeStamp": stamp(timestamp),
    }


def poll(now, receipt, rows, fleet):
    return {
        "outlook": {
            "started": receipt - 0.5,
            "received": receipt,
            "data": {
                "now": now,
                "sailings": [
                    {
                        "origin": 12,
                        "destination": 8,
                        "observed": now,
                        "vessel": name,
                        "scheduled": scheduled,
                        "departure": estimate,
                        "state": "unknown",
                        "availability": "reported",
                    }
                    for name, scheduled, estimate in rows
                ],
            },
        },
        "fleet": {"received": receipt + 0.2, "data": fleet},
    }


def reversal(*, gap=False, missing=False, estimates=(1040, 1020)):
    board = [("A", 720, estimates[0]), ("B", 960, estimates[1])]
    docked = [vessel("A", 720, None, 880), vessel("B", 960, None, 880)]
    underway = [vessel("B", 960, 1010, 1120)]
    if not missing:
        underway.append(vessel("A", 720, 1110, 1120))
    polls = [
        poll(889, 895, board, docked),
        # A board generated just before the decision but received too late.
        poll(899, 900.3, [("A", 720, 980), ("B", 960, 1080)], docked),
        poll(1120, 1125, [], underway),
    ]
    if not gap:
        polls.insert(2, poll(978, 980, board, docked))
    return polls


def kingston(result):
    return next(row for row in result["decisions"] if row["direction"] == "12-8")


def test_delayed_first_slot_can_leave_after_the_next_boat():
    result = score(reversal())
    decision = kingston(result)
    assert decision["decision"] == 900
    assert decision["board_received"] == 895
    assert decision["truth"] == {
        "status": "observed_next",
        "scheduled": 960,
        "vessel": "B",
        "actual": 1010,
    }
    assert decision["forecasts"]["outlook"]["vessel"] == "B"
    assert decision["forecasts"]["schedule_order"]["vessel"] == "A"
    assert result["summary"]["paired_decisions"] == 1
    assert result["directions"]["12-8"]["outlook"]["wrong_vessel"] == 0
    assert result["directions"]["12-8"]["schedule_order"]["wrong_vessel"] == 1


def test_an_earlier_plausible_sailing_without_a_clock_leaves_order_unresolved():
    result = score(reversal(missing=True))
    assert kingston(result)["truth"]["status"] == "possible_unobserved_competitor"
    assert result["summary"]["paired_decisions"] == 0


def test_a_timetable_competitor_missing_from_outlook_cannot_be_scored_away():
    polls = reversal(missing=True)
    first = polls[0]["outlook"]["data"]
    first["sailings"] = first["sailings"][1:]
    first["today"] = [{"origin": 12, "destination": 8, "scheduled": 920}]

    assert kingston(score(polls))["truth"]["status"] == "possible_unobserved_competitor"


def test_an_unknown_underway_competitor_blocks_an_omitted_earlier_sailing():
    polls = reversal(missing=True)
    first = polls[0]["outlook"]["data"]
    first["sailings"] = first["sailings"][1:]
    polls[2]["fleet"]["data"].append(dict(vessel("A", 720, None, 975), AtDock=False))

    assert kingston(score(polls))["truth"]["status"] == "possible_unobserved_competitor"


def test_first_underway_report_after_the_known_departure_cannot_exclude_a_rival():
    polls = reversal(missing=True)
    first = polls[0]["outlook"]["data"]
    first["sailings"] = first["sailings"][1:]
    polls[-1]["fleet"]["data"].append(dict(vessel("A", 720, None, 1040), AtDock=False))

    assert kingston(score(polls))["truth"]["status"] == "possible_unobserved_competitor"

    # A later docked position proves this rival was still there after B left.
    polls.insert(-1, poll(1020, 1025, [], [vessel("A", 720, None, 1015)]))
    assert kingston(score(polls))["truth"]["status"] == "observed_next"


def test_explicitly_cancelled_timetable_slot_does_not_require_a_departure_clock():
    polls = reversal(missing=True)
    first = polls[0]["outlook"]["data"]
    first["sailings"][0].update(scheduled=920, state="cancelled")
    first["today"] = [{"origin": 12, "destination": 8, "scheduled": 920}]

    decision = kingston(score(polls))
    assert decision["truth"]["status"] == "observed_next"
    assert decision["forecasts"]["outlook"]["vessel"] == "B"


def test_no_order_is_certified_across_a_fleet_outage():
    polls = reversal(gap=True)
    off_route = dict(
        vessel("A", 720, None, 975), DepartingTerminalID=3, ArrivingTerminalID=7
    )
    polls.insert(2, poll(978, 980, [], [off_route]))
    result = score(polls)
    assert kingston(result)["truth"]["status"] == "fleet_coverage_gap"
    assert result["summary"]["paired_decisions"] == 0


def test_equal_predicted_times_abstain_even_with_a_known_actual_order():
    result = score(reversal(estimates=(1020, 1020)))
    assert kingston(result)["truth"]["status"] == "observed_next"
    assert kingston(result)["forecasts"]["outlook"]["status"] == "ambiguous_order"
    assert result["summary"]["paired_decisions"] == 0


def test_paired_scores_use_one_departure_and_disclose_dropped_calls():
    reference = reversal(estimates=(980, 1080))
    candidate = reversal(estimates=(1040, 1020))
    result = score(reference, candidate=candidate, timetable={(12, 8, 960)})
    decision = kingston(result)
    assert decision["board_received"] == {"reference": 895, "candidate": 895}
    assert decision["truth"]["vessel"] == "B"
    assert decision["forecasts"]["reference"]["vessel"] == "A"
    assert decision["forecasts"]["candidate"]["vessel"] == "B"
    assert result["summary"]["reference"]["wrong_sailing"] == 1
    assert result["summary"]["candidate"]["wrong_sailing"] == 0

    candidate[0]["outlook"]["data"] = None
    result = score(reference, candidate=candidate, timetable={(12, 8, 960)})
    assert kingston(result)["truth"] == decision["truth"]
    assert result["summary"]["paired_decisions"] == 0
    assert result["summary"]["reference"]["issued_with_observed_next"] == 1
    assert result["summary"]["candidate"]["issued_with_observed_next"] == 0


def test_paired_truth_does_not_drop_a_timetable_slot_the_forecasts_cancel():
    reference, candidate = reversal(), reversal()
    for polls in (reference, candidate):
        polls[0]["outlook"]["data"]["sailings"][0]["state"] = "cancelled"
    result = score(
        reference, candidate=candidate, timetable={(12, 8, 920), (12, 8, 960)}
    )
    assert kingston(result)["truth"]["status"] == "possible_unobserved_competitor"


def test_paired_truth_checks_an_overdue_vessel_still_reported_at_dock():
    reference, candidate = reversal(missing=True), reversal(missing=True)
    for polls in (reference, candidate):
        polls[0]["outlook"]["data"]["sailings"].pop(0)
    result = score(reference, candidate=candidate, timetable={(12, 8, 960)})
    assert kingston(result)["truth"]["status"] == "possible_unobserved_competitor"


def test_replay_pair_joins_raw_wsf_clocks_and_rejects_different_receipts():
    reference, candidate = reversal(), reversal()
    raw = []
    for left, right in zip(reference, candidate, strict=True):
        receipt = left["outlook"]["received"]
        start = receipt - 0.5
        space = {"started": receipt - 0.1, "received": receipt, "data": []}
        fleet = {
            "started": start,
            "received": receipt - 0.2,
            "data": [row.copy() for row in left["fleet"]["data"]],
        }
        for row in fleet["data"]:
            for field in ("ScheduledDeparture", "LeftDock", "TimeStamp"):
                if row[field] is not None:
                    ms = int(datetime.fromisoformat(row[field]).timestamp() * 1000)
                    row[field] = f"/Date({ms}-0800)/"
        for poll in (left, right):
            poll.update(
                source="local-wsf-replay",
                terminal_space=space,
                fleet={"started": start, "received": receipt - 0.2, "data": []},
            )
        raw.append(dict(vessels_wsf=fleet, terminal_space=space))

    baseline, variant = paired_replays(reference, candidate, raw)
    result = score(baseline, candidate=variant, timetable={(12, 8, 960)})
    assert kingston(result)["truth"]["actual"] == 1010
    assert result["summary"]["paired_decisions"] == 1
    with pytest.raises(ValueError):
        paired_replays(reference, candidate[:-1], raw)
    candidate[-1]["terminal_space"] = dict(raw[-1]["terminal_space"], data=None)
    with pytest.raises(ValueError, match="do not match"):
        paired_replays(reference, candidate, raw)
