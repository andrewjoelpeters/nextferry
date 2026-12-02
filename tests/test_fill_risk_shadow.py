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
