import json
import sqlite3
from contextlib import closing
from datetime import date, datetime

import pytest

from backend.drive_on import save_replay
from backend.replay import PT
from scripts.score_next_departure import (
    POSITION_GROUPS,
    load_movement,
    sailing_late_margin,
    score,
    service_start,
)

DAY = date(2026, 11, 29)
START = service_start(DAY)


def archive():
    db = sqlite3.connect(":memory:")
    db.executescript("""
        CREATE TABLE drive_on_replays(
            artifact, observed, payload, PRIMARY KEY (artifact, observed)
        );
        CREATE TABLE sailing_events(
            departing_terminal_id, arriving_terminal_id, scheduled_departure,
            vessel_name, actual_departure
        );
    """)
    return db


def event(db, scheduled, time, vessel):
    db.execute(
        "INSERT INTO sailing_events VALUES (3,7,?,?,?)",
        (
            datetime.fromtimestamp(START + scheduled, PT).isoformat(),
            vessel,
            datetime.fromtimestamp(START + time, PT).isoformat(),
        ),
    )


def row(scheduled, estimate, vessel, state="unknown"):
    return dict(
        origin=3,
        destination=7,
        scheduled=START + scheduled,
        departure=START + estimate,
        vessel=vessel,
        state=state,
        availability="missing",
    )


def outlook(db, offset, rows):
    issue = START + offset
    save_replay(db, "outlook", issue, {"now": issue, "sailings": rows})


def test_scores_vessel_order_and_clock_on_shared_issues_during_long_delay():
    with closing(archive()) as ref, closing(archive()) as candidate:
        event(ref, -10800, 300, "Delayed")
        event(ref, 600, 750, "Following")
        rows = [row(600, 1000, "Following"), row(-10800, 1400, "Delayed")]
        improved = [row(600, 750, "Following"), row(-10800, 360, "Delayed")]
        outlook(ref, 0, rows)
        outlook(candidate, 0, improved)
        # At the 03:05 decision the recorded 03:05 boat has already left;
        # the candidate has an older issue and cannot be paired with this one.
        outlook(ref, 300, rows)
        report = score(ref, candidate, DAY, DAY)

    overall = report["groups"]["3-7"]
    late = report["groups"]["120m_or_more"]
    assert overall["known_next"] == 3
    assert overall["paired_issues"] == late["shared_scored"] == 1
    assert late["shared_sailings"] == 1
    assert late["reference"]["wrong_next_vessel"] == 1
    assert late["reference"]["late_over_10"] == 1
    assert late["candidate"]["wrong_next_vessel"] == 0
    assert late["candidate"]["absolute_error_seconds"] == 60
    assert report["groups"]["next_two_within_15m"]["shared_scored"] == 1
    (example,) = report["examples"][DAY.isoformat()]
    assert example["issue"] == example["decision"] == START
    assert example["recorded"] == (START + 300, START - 10800, "Delayed")
    assert example["flags"]["reference"] == ["wrong_next_sailing", "late_over_10"]
    assert example["flags"]["candidate"] == []


def test_does_not_skip_ambiguous_earliest_event_or_score_through_a_cancellation():
    with closing(archive()) as ref, closing(archive()) as candidate:
        event(ref, 100, 200, "First")
        event(ref, 100, 1000, "Conflicting assignment")
        event(ref, 400, 500, "Following")
        rows = [row(100, 200, "First", "cancelled"), row(400, 500, "Following")]
        for db in (ref, candidate):
            outlook(db, 0, rows)
        report = score(ref, candidate, DAY, DAY)

    counts = report["groups"]["3-7"]
    assert counts["ambiguous_next"] == 3
    assert counts["known_next"] == 1
    assert counts["reference"]["issued"] == 2
    assert counts["reference"]["scored"] == 1
    assert counts["reference"]["wrong_next_sailing"] == 0


def test_position_slices_keep_the_same_recorded_order_and_shared_decisions():
    with closing(archive()) as db:
        event(db, 660, 750.5, "Spokane")
        event(db, 1260, 1350, "Next")
        outlook(db, 300, [row(660, 750, "Spokane")])
        outlook(db, 600, [row(660, 750, "Spokane")])
        audit = {
            (3, 7, START + 750.5, START + 660, "Spokane"): (
                "supported_clock",
                (START + 550, START + 800, START + 975),
            )
        }
        original = score(db, db, DAY, DAY)["groups"]
        sliced = score(db, db, DAY, DAY, movement=audit)["groups"]

    assert sliced["all"] == original["all"]
    supported, inside, near, disagrees, missing = [
        sliced[name] for name in POSITION_GROUPS
    ]
    assert supported["shared_scored"] == inside["shared_scored"] == 1
    assert missing["shared_reference"]["wrong_next_vessel"] == 1
    assert near["known_next"] == disagrees["known_next"] == 0
    assert (
        sum(sliced[key]["known_next"] for key in POSITION_GROUPS)
        == sliced["all"]["known_next"]
    )


def test_margin_uses_one_departure_clock_for_repeated_checks_of_the_same_sailing():
    with closing(archive()) as ref, closing(archive()) as candidate:
        event(ref, 660, 750.5, "Spokane")
        for issue, reference_estimate, candidate_estimate in (
            (300, 1360, 1340),
            (600, 1330, 1380),
        ):
            outlook(ref, issue, [row(660, reference_estimate, "Spokane")])
            outlook(candidate, issue, [row(660, candidate_estimate, "Spokane")])
        audit = {
            (3, 7, START + 750.5, START + 660, "Spokane"): (
                "supported_clock",
                (START + 700, START + 800, START + 975),
            )
        }
        report = score(ref, candidate, DAY, DAY, movement=audit)

    diagnostic = report["late_clock_sensitivity"]
    assert diagnostic == dict(
        target_rate_ratio=0.1,
        all_shared_scored_decisions=2,
        supported_before_bracket_decisions=2,
        supported_sailings=1,
        recorded_reference_late=1,
        recorded_candidate_late=1,
        conditional_target_margin_bounds=[0, 0.95],
    )


def test_margin_applies_strict_ten_minute_boundary_to_both_forecasts():
    # Both forecasts change classification at the same instant. There is no
    # intermediate state in which just one is late.
    assert sailing_late_margin(100, 200, [(800, 800)]) == (0, 9)
    assert sailing_late_margin(200, 300, [(800, 800)]) == (0, 0)
    assert sailing_late_margin(100, 199.99, [(800, 800)]) == (9, 9)


def test_invalid_supported_movement_bracket_is_rejected(tmp_path):
    path = tmp_path / "audit.jsonl"
    path.write_text(
        json.dumps(
            dict(
                origin=3,
                destination=7,
                actual=750,
                scheduled=660,
                vessel="Spokane",
                status="supported_clock",
                position_clocks=[700, 730, 975],
            )
        )
    )
    with pytest.raises(ValueError, match="Invalid supported departure bracket"):
        load_movement(path)


def test_rejects_an_outlook_with_a_future_payload_clock():
    with closing(archive()) as ref, closing(archive()) as candidate:
        save_replay(ref, "outlook", START, {"now": START + 300, "sailings": []})
        with pytest.raises(ValueError, match="Outlook payload clock"):
            score(ref, candidate, DAY, DAY)


def test_bare_pacific_events_are_used_and_can_conflict_with_zoned_events():
    with closing(archive()) as ref, closing(archive()) as candidate:
        ref.execute(
            "INSERT INTO sailing_events VALUES (3,7,?,?,?)",
            ("2026-11-29T03:04:00", "Legacy", "2026-11-29T03:05:00"),
        )
        event(ref, 500, 600, "Modern")
        for db in (ref, candidate):
            outlook(db, 0, [row(500, 600, "Modern")])
        counts = score(ref, candidate, DAY, DAY)["groups"]["3-7"]
        assert counts["reference"]["wrong_next_vessel"] == 1
        event(ref, 240, 301, "Conflicting")
        counts = score(ref, candidate, DAY, DAY)["groups"]["3-7"]
        assert counts["ambiguous_next"] == 2
        assert counts["shared_scored"] == 0


def test_legacy_fall_back_departure_does_not_resolve_either_fold():
    with closing(archive()) as ref, closing(archive()) as candidate:
        ref.execute(
            "INSERT INTO sailing_events VALUES (3,7,?,?,?)",
            ("2026-11-01T00:55:00", "Legacy", "2026-11-01T01:05:00"),
        )
        counts = score(ref, candidate, date(2026, 10, 31), date(2026, 10, 31))[
            "groups"
        ]["3-7"]
        assert counts["decisions"] == 300
        assert counts["ambiguous_next"] == 60
        assert counts["known_next"] == 0


def test_fractional_departure_immediately_after_cutoff_is_still_next():
    with closing(archive()) as ref, closing(archive()) as candidate:
        event(ref, 0, 0.5, "First")
        for db in (ref, candidate):
            outlook(db, 0, [row(0, 0, "First")])
        counts = score(ref, candidate, DAY, DAY)["groups"]["3-7"]
    assert counts["shared_scored"] == 1
    assert counts["shared_reference"]["already_departed"] == 0
    assert counts["reference"]["already_departed"] == 1  # The next query still saw it.
    assert counts["reference"]["absolute_error_seconds"] == 0.5


@pytest.mark.parametrize("other", [row(200, 300, "Tie"), row(100, 400, "Duplicate")])
def test_forecast_conflict_does_not_fall_through_to_another_boat(other):
    with closing(archive()) as ref, closing(archive()) as candidate:
        event(ref, 100, 300, "First")
        first = row(100, 300, "First")
        outlook(ref, 0, [first, other])
        outlook(candidate, 0, [first])
        counts = score(ref, candidate, DAY, DAY)["groups"]["3-7"]
        assert counts["reference"]["ambiguous_order"] == 2
        assert counts["candidate"]["scored"] == 1
        assert counts["shared_scored"] == 0


@pytest.mark.parametrize(
    "invalid",
    [
        None,
        "split",
        "future",
        "no_dock",
        "stale_dock",
        "both_loading",
        "slow_schedule",
        "missing_prior",
        "prior_count_changed",
        "long_receipt_gap",
    ],
)
def test_shadow_ranks_recent_loading_on_the_same_issue(invalid):
    issue, decision = 12265, 12300
    points = [(START + issue - 303, 87), (START + issue, 64)]
    first = dict(row(9000, 12240, "Overdue"), dock_observed=START + issue - 60)
    second = dict(
        row(decision, decision, "Loading"),
        dock_observed=START + issue - 60,
        availability="reported",
        remaining=64,
        capacity=186,
        points=points,
        observed=START + issue,
        space_received_at=START + issue - 3,
    )
    prior = dict(
        second, remaining=87, observed=points[0][0], space_received_at=points[0][0] - 3
    )
    prior_rows = [prior]
    if invalid == "split":
        second["breaks"] = [START + issue]
    elif invalid == "future":
        second["points"] = [points[0], (START + issue + 1, 64)]
    elif invalid == "no_dock":
        second.pop("dock_observed")
    elif invalid == "stale_dock":
        second["dock_observed"] = START + issue - 181
    elif invalid == "both_loading":
        first.update(
            availability="reported",
            remaining=64,
            capacity=186,
            points=points,
            observed=second["observed"],
            space_received_at=second["space_received_at"],
        )
        prior_rows.append(
            dict(prior, scheduled=first["scheduled"], vessel=first["vessel"])
        )
    elif invalid == "slow_schedule":
        second["space_received_at"] = START + issue - 100
    elif invalid == "missing_prior":
        prior.pop("space_received_at")
    elif invalid == "prior_count_changed":
        prior["remaining"] = 88
    elif invalid == "long_receipt_gap":
        # Both receipts are fresh at their respective issues, but the receipt
        # gap exceeds seven minutes despite bounded generation skew.
        earlier_issue = issue - 350
        second["points"] = [(START + earlier_issue, 87), points[1]]
        prior.update(
            observed=START + earlier_issue, space_received_at=START + earlier_issue - 90
        )
    with closing(archive()) as ref:
        event(ref, 9000, 12663, "Overdue")
        event(ref, decision, 12517, "Loading")
        outlook(ref, prior["observed"] - START, prior_rows)
        outlook(ref, issue, [first, second])
        report = score(ref, ref, DAY, DAY, loading_shadow=True)
    eligible = report["groups"]["loading_order_eligible"]
    assert eligible["paired_issues"] == (
        0 if invalid in ("no_dock", "stale_dock") else 1
    )
    changed = report["groups"]["loading_order_changed"]
    assert changed["shared_scored"] == (1 if invalid is None else 0)
    if invalid is None:
        assert changed["shared_reference"]["wrong_next_vessel"] == 1
        assert changed["shared_candidate"]["wrong_next_vessel"] == 0
        assert changed["shared_candidate"]["absolute_error_seconds"] == 217
