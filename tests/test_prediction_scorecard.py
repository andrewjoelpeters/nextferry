import sqlite3
from contextlib import closing
from datetime import date, datetime

from backend.drive_on import save_replay
from scripts.prediction_scorecard import fill_evidence, rate, score, summarize


def epoch(clock):
    return int(datetime.fromisoformat(f"2026-12-01T{clock}-08:00").timestamp())


def open_db():
    db = sqlite3.connect(":memory:")
    db.executescript("""
        CREATE TABLE drive_on_replays(artifact,observed,payload,PRIMARY KEY(artifact,observed));
        CREATE TABLE sailing_events(
            departing_terminal_id,arriving_terminal_id,scheduled_departure,vessel_name,actual_departure
        );
    """)
    return db


def row(origin, destination, vessel, state="space", remaining=6):
    return dict(
        origin=origin,
        destination=destination,
        vessel=vessel,
        state=state,
        scheduled=epoch("10:00:00"),
        departure=epoch("10:22:00"),
        availability="reported",
        remaining=remaining,
        capacity=186,
    )


def save(db, clock, *rows):
    issue = epoch(clock)
    save_replay(db, "outlook", issue, {"now": issue, "sailings": rows})


def timetable(db, day, *rows):
    save_replay(db, "timetable", epoch("02:45:00"), {"days": {day.isoformat(): rows}})


def test_common_issue_uses_shared_truth_and_retains_coverage_penalties():
    day = date(2026, 12, 1)
    with closing(open_db()) as reference, closing(open_db()) as candidate:
        bainbridge = row(3, 7, "Tacoma")
        seattle = row(7, 3, "Wenatchee")
        edmonds = row(8, 12, "Spokane", "full", 0)
        timetable(
            reference, day, bainbridge, seattle, edmonds, row(12, 8, "Walla Walla")
        )
        save(reference, "09:44:00", bainbridge, seattle, edmonds)
        save(
            candidate,
            "09:44:00",
            dict(bainbridge, state="tight", departure=epoch("10:02:00")),
            dict(seattle, vessel="Tacoma"),
            dict(edmonds, state="space"),
        )
        for moment in ("09:51:00", "09:58:00", "10:02:00"):
            save(
                reference, moment, dict(bainbridge, state="full", remaining=0), seattle
            )
        reference.executemany(
            "INSERT INTO sailing_events VALUES (?,?,?,?,?)",
            [
                (
                    3,
                    7,
                    "2026-12-01T10:00:00-08:00",
                    "Tacoma",
                    "2026-12-01T10:02:00-08:00",
                ),
                (
                    7,
                    3,
                    "2026-12-01T10:00:00-08:00",
                    "Wenatchee",
                    "2026-12-01T10:03:00-08:00",
                ),
                (
                    8,
                    12,
                    "2026-12-01T10:00:00-08:00",
                    "Spokane",
                    "2026-12-01T10:03:00-08:00",
                ),
            ],
        )
        result = score(reference, candidate, day, day)["groups"]["all"]

        assert result["slots"] == result["pairs"] == 4
        assert result["known_fill"] == 3
        assert result["candidate"]["wrong_vessel"] == 1
        assert result["candidate"]["false_room"] == 1  # Reference saw zero at issue.
        assert result["reference"]["false_room"] == 1
        assert result["targets"]["late_departure"]["reference"]["resolved"] == 2
        assert result["targets"]["late_departure"]["candidate"]["errors"] == 1
        assert result["targets"]["late_departure"]["status"] == "coverage_dropped"
        assert result["targets"]["false_room"]["status"] == "coverage_dropped"

        save(candidate, "09:45:00", bainbridge)
        assert score(reference, candidate, day, day)["groups"]["all"]["pairs"] == 0


def test_dated_slot_preserves_denominator_when_both_forecasts_omit_it():
    day = date(2026, 12, 1)
    with closing(open_db()) as ref, closing(open_db()) as alt:
        timetable(ref, day, row(8, 12, "Spokane"))
        save(ref, "09:44:00")
        save(alt, "09:44:00")
        result = score(ref, alt, day, day)["groups"]["8-12"]
    assert result["slots"] == result["pairs"] == 1
    assert result["reference"]["departure_issued"] == 0
    assert result["targets"]["false_room"]["status"] == "insufficient_rate_evidence"


def test_zero_observed_errors_still_has_uncertainty():
    assert rate(0, 0) is None
    assert rate(0, 5)["wilson_95"][1] > 0.4


def test_clock_sensitivity_at_release_cutoff_preserves_fractional_departures():
    day = date(2026, 12, 1)
    reference_row = row(3, 7, "Tacoma")
    other_row = row(7, 3, "Wenatchee")
    schedule = epoch("10:00:00")
    movement = {
        (3, 7, epoch("10:12:00") + 0.5, schedule, "Tacoma"): (
            "supported_clock",
            (epoch("10:11:50"), epoch("10:12:20"), epoch("10:14:00")),
        ),
        (7, 3, epoch("09:45:00") + 0.25, schedule, "Wenatchee"): (
            "supported_clock",
            (epoch("09:45:00"), epoch("09:46:00"), epoch("09:48:00")),
        ),
    }
    with closing(open_db()) as ref, closing(open_db()) as alt:
        save(ref, "09:44:00", reference_row, other_row)
        save(
            alt, "09:44:00", dict(reference_row, departure=epoch("10:22:10")), other_row
        )
        ref.executemany(
            "INSERT INTO sailing_events VALUES (?,?, '2026-12-01T10:00:00-08:00', ?, ?)",
            [
                (3, 7, "Tacoma", "2026-12-01T10:12:00.5-08:00"),
                (7, 3, "Wenatchee", "2026-12-01T09:45:00.25-08:00"),
            ],
        )
        ordinary = score(ref, alt, day, day)["groups"]
        groups = score(ref, alt, day, day, movement=movement)["groups"]

    overall = groups["all"]["late_clock_sensitivity"]
    assert overall == dict(
        target_rate_ratio=0.1,
        shared_resolved=2,
        supported_before_bracket=1,
        recorded_reference_late=0,
        recorded_candidate_late=1,
        conditional_target_margin_bounds=[0, 1],
    )
    assert groups["3-7"]["late_clock_sensitivity"]["supported_before_bracket"] == 1
    assert (
        groups["7-3"]["late_clock_sensitivity"]["conditional_target_margin_bounds"]
        is None
    )
    assert "late_clock_sensitivity" not in ordinary["all"]
    assert ordinary["all"]["targets"] == groups["all"]["targets"]


def test_withdrawn_overnight_slot_and_missing_day_still_count():
    day = date(2026, 12, 1)
    after = date(2026, 12, 2)
    with closing(open_db()) as ref, closing(open_db()) as alt:
        early_slot = dict(row(8, 12, "Spokane"), scheduled=epoch("03:05:00"))
        timetable(ref, day)
        save(ref, "00:50:00", early_slot)
        save(ref, "02:50:00")
        save(alt, "02:50:00")
        result = score(ref, alt, day, after)
    assert result["daily_pairing"][str(day)] == {
        "slots": 1,
        "pairs": 1,
        "dated_slots": 0,
        "dated_snapshot_minutes": 1440,
        "dated_by_direction": {"3-7": 0, "7-3": 0, "8-12": 0, "12-8": 0},
        "service_minutes": 1440,
    }
    assert result["daily_pairing"][str(after)]["dated_snapshot_minutes"] == 0
    assert (
        result["groups"]["all"]["targets"]["late_departure"]["status"]
        == "incomplete_timetable"
    )


def test_candidate_only_room_can_fail_against_a_later_zero():
    day = date(2026, 12, 1)
    with closing(open_db()) as reference, closing(open_db()) as candidate:
        ferry = row(3, 7, "Tacoma")
        early = row(7, 3, "Wenatchee")
        timetable(reference, day, ferry, early)
        save(reference, "09:44:00", early)
        save(candidate, "09:44:00", ferry, early)
        save(reference, "09:57:00", dict(ferry, state="full", remaining=0))
        reference.executemany(
            "INSERT INTO sailing_events VALUES (?,?,?,?,?)",
            [
                (
                    3,
                    7,
                    "2026-12-01T10:00:00-08:00",
                    "Tacoma",
                    "2026-12-01T10:03:00-08:00",
                ),
                (
                    7,
                    3,
                    "2026-12-01T10:00:00-08:00",
                    "Wenatchee",
                    "2026-12-01T09:44:30-08:00",
                ),
            ],
        )
        result = score(reference, candidate, day, day)["groups"]["all"]
    assert result["known_fill"] == 1
    assert result["candidate"]["false_room"] == 1
    assert result["departed_by_cutoff"] == 1
    assert result["candidate"]["departure_listed_after_departure"] == 1
    assert result["candidate"]["departure_resolved"] == 1


def test_direct_zero_requires_consistent_assignment_and_known_capacity():
    issue, first, last, actual = 1000, 1300, 1600, 1650
    zero = row(3, 7, "Tacoma", "full", 0)
    assert (
        fill_evidence({last: [zero]}, [issue, first, last], issue, actual, "Tacoma")
        is True
    )
    assert (
        fill_evidence(
            {last: [dict(zero, capacity=None)]},
            [issue, first, last],
            issue,
            actual,
            "Tacoma",
        )
        is None
    )
    reports = {first: [row(3, 7, "Other boat")], last: [zero]}
    assert fill_evidence(reports, [issue, first, last], issue, actual, "Tacoma") is None


def test_exact_tenfold_threshold_is_inclusive_and_requires_coverage():
    model = {
        "departure_issued": 200,
        "departure_resolved": 200,
        "fill_issued": 200,
        "fill_resolved": 200,
        "room_issued": 200,
        "room_resolved": 200,
    }
    data = {
        "slots": 200,
        "pairs": 200,
        "dated_direction_minutes": 1440,
        "possible_direction_minutes": 1440,
        "shared_departure_outcomes": 200,
        "shared_reference_late_over_10": 30,
        "shared_candidate_late_over_10": 3,
        "reference": dict(model, false_room=30),
        "candidate": dict(model, false_room=3),
    }
    assert {v["status"] for v in summarize(data).values()} == {"point_target_met"}
    data["candidate"]["room_issued"] -= 1
    assert summarize(data)["false_room"]["status"] == "coverage_dropped"


def test_partial_dated_roster_cannot_unlock_network_goal():
    day = date(2026, 12, 1)
    with closing(open_db()) as reference, closing(open_db()) as candidate:
        tacoma = row(3, 7, "Tacoma")
        timetable(reference, day, tacoma)
        save(reference, "09:44:00", tacoma)
        save(candidate, "09:44:00", dict(tacoma, departure=epoch("10:02:00")))
        reference.execute(
            "INSERT INTO sailing_events VALUES (?,?,?,?,?)",
            (
                3,
                7,
                "2026-12-01T10:00:00-08:00",
                "Tacoma",
                "2026-12-01T10:02:00-08:00",
            ),
        )
        result = score(reference, candidate, day, day)["groups"]
    assert result["all"]["dated_snapshot_minutes"] == 1440
    assert result["all"]["dated_direction_minutes"] == 1440
    assert result["all"]["possible_direction_minutes"] == 5760
    assert (
        result["all"]["targets"]["late_departure"]["status"] == "incomplete_timetable"
    )
    assert result["3-7"]["targets"]["late_departure"]["status"] == "point_target_met"
    assert result["8-12"]["dated_direction_minutes"] == 0
