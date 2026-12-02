from contextlib import closing

from backend.database import get_connection, init_db
from backend.drive_on import record_outlook
from backend.fill_risk_shadow import (
    features,
    frozen_counts,
    probabilities,
    record_fill_risk,
)


def test_shadow_saves_paired_predictions_from_information_available_at_issue(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "shadow.db")
    init_db()
    stamp = 1795990000
    row = dict(
        origin=12,
        destination=8,
        scheduled=stamp + 1800,
        vessel="Spokane",
        observed=stamp,
        remaining=5,
        capacity=186,
        departure=stamp + 1800,
        state="unknown",
        fill=None,
        version="test",
        availability="reported",
    )
    previous = dict(
        row, scheduled=stamp - 1200, observed=stamp - 60, remaining=0, state="full"
    )
    unobserved = dict(previous, scheduled=stamp - 300, observed=stamp + 1, remaining=60)
    with closing(get_connection()) as db:
        record_outlook(db, [previous, unobserved, row])
        record_fill_risk(
            db,
            [
                row,
                row,
                dict(row, observed=stamp + 1),
                dict(row, vessel="Tacoma", remaining=0),
            ],
        )
        [(baseline, candidate, preceding)] = db.execute(
            "SELECT baseline,candidate,preceding FROM fill_risk_shadow"
        )
        _, key = features(12, row["scheduled"], 5, 186)
        assert (baseline, candidate) == probabilities(frozen_counts(), key, "zero")
        assert preceding == "zero"
        db.execute("DELETE FROM fill_risk_shadow")
        db.execute("DELETE FROM drive_on_history WHERE observed < ?", (stamp,))
        record_fill_risk(db, [row])
        [(baseline, candidate, preceding)] = db.execute(
            "SELECT baseline,candidate,preceding FROM fill_risk_shadow"
        )
        assert baseline == candidate and preceding == "unknown"


def test_shadow_scoring_uses_whole_outlooks_and_common_resolved_outcomes(
    tmp_path, monkeypatch
):
    from datetime import datetime, timedelta

    from backend.drive_on import save_replay
    from backend.replay import PT
    from scripts.score_fill_risk_shadow import score

    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "score.db")
    init_db()
    first = datetime(2026, 12, 1, 9, tzinfo=PT)
    with closing(get_connection()) as db:
        for index, case in enumerate(
            (
                "open",
                "full",
                "withdrawn",
                "ambiguous",
                "missing_pair",
                "left_early",
                "unknown_deck",
            )
        ):
            scheduled = first + timedelta(hours=index * 2)
            departure = int(scheduled.timestamp())
            issue = departure - 1800
            row = dict(
                origin=12,
                destination=8,
                scheduled=departure,
                vessel="Spokane",
                remaining=48,
                capacity=186,
                departure=departure,
                state="space",
                fill=None,
                version="test",
                availability="reported",
            )
            early = dict(row, observed=issue - 60, remaining=8)
            record_outlook(db, [early])
            record_fill_risk(db, [early])
            save_replay(
                db, "outlook", issue - 60, {"now": issue - 60, "sailings": [early]}
            )
            current = dict(row, observed=issue)
            if case == "withdrawn":
                save_replay(db, "outlook", issue, {"now": issue, "sailings": []})
                continue
            if case != "left_early":
                save_replay(db, "outlook", issue, {"now": issue, "sailings": [current]})
                pair_input = (
                    dict(current, remaining=5) if case == "missing_pair" else current
                )
                record_fill_risk(db, [pair_input])

            for offset in (-1500, -1200, -900, -600, -300, -30):
                stamp = departure + offset
                later = dict(row, observed=stamp)
                if offset == -30 and case == "full":
                    later.update(remaining=0, state="full")
                if offset == -30 and case == "unknown_deck":
                    later.update(remaining=0, capacity=None, state="full")
                if offset == -600 and case == "ambiguous":
                    later["vessel"] = "Walla Walla"
                save_replay(db, "outlook", stamp, {"now": stamp, "sailings": [later]})

            db.execute(
                """INSERT INTO sailing_events (vessel_id,vessel_name,departing_terminal_id,
                   arriving_terminal_id,scheduled_departure,actual_departure,delay_minutes,
                   day_of_week,hour_of_day) VALUES (30,'Spokane',12,8,?,?,0,1,9)""",
                (
                    scheduled.isoformat(),
                    (scheduled - timedelta(seconds=1830)).isoformat()
                    if case == "left_early"
                    else scheduled.isoformat(),
                ),
            )

        direction = next(r for r in score(db, first.date()) if r["origin"] == 12)
    assert direction["slots"] == 7
    assert direction["absent_from_outlook"] == direction["no_matching_pair"] == 1
    assert direction["paired"] == 5 and direction["resolved"] == 2
    assert direction["unresolved"] == 3 and direction["reported_zero"] == 1
    assert direction["departed_by_cutoff"] == 1
    _, key = features(12, int(first.timestamp()), 48, 186)
    baseline, _ = probabilities(frozen_counts(), key, "unknown")
    second = first + timedelta(hours=2)
    _, key = features(12, int(second.timestamp()), 48, 186)
    baseline_later, _ = probabilities(frozen_counts(), key, "unknown")
    expected = round((baseline**2 + (baseline_later - 1) ** 2) / 2, 5)
    assert direction["brier"] == {"calendar": expected, "preceding": expected}
