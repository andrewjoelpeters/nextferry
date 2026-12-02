import sqlite3
from contextlib import closing
from datetime import date, datetime

from backend.drive_on import save_replay
from scripts.prediction_scorecard import rate, score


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


def test_common_issue_uses_shared_truth_and_retains_coverage_penalties():
    day = date(2026, 12, 1)
    with closing(open_db()) as reference, closing(open_db()) as candidate:
        bainbridge = row(3, 7, "Tacoma")
        seattle = row(7, 3, "Wenatchee")
        edmonds = row(8, 12, "Spokane", "full", 0)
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

        assert result["slots"] == result["pairs"] == result["known_fill"] == 3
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
        save_replay(
            ref,
            "timetable",
            epoch("08:00:00"),
            {"days": {day.isoformat(): [row(8, 12, "Spokane")]}},
        )
        save(ref, "09:44:00")
        save(alt, "09:44:00")
        result = score(ref, alt, day, day)["groups"]["8-12"]
    assert result["slots"] == result["pairs"] == 1
    assert result["reference"]["departure_issued"] == 0
    assert result["targets"]["false_room"]["status"] == "insufficient_rate_evidence"


def test_zero_observed_errors_still_has_uncertainty():
    assert rate(0, 0) is None
    assert rate(0, 5)["wilson_95"][1] > 0.4
