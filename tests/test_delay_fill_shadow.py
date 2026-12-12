import json
from contextlib import closing
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from backend.database import get_connection, init_db
from backend.delay_fill_shadow import (
    EARLY_WARNING_VERSION,
    VERSION,
    early_fill_warning,
    frozen_model,
    record_delay_fill,
    shadow_points,
    tree_probability,
)
from backend.drive_on import forecast_with_evidence


def test_frozen_model_reproduces_an_archived_vessel_score():
    vector = (8, 147 / 186, True, 5, 1, 16.383333333333333, 6, 1.065)
    vessel = (2, 23.12333333492279)
    model = frozen_model()

    assert tree_probability(
        model["space_and_vessel"], vector + vessel
    ) == pytest.approx(0.09241427725516535, abs=1e-12)
    assert tree_probability(model["space_trend"], vector) == pytest.approx(
        0.002196505810686683, abs=1e-12
    )


def outlook(when=1780000000):
    return dict(
        origin=12,
        destination=8,
        scheduled=when + 930,
        vessel="Spokane",
        observed=when,
        departure=when + 1100,
        remaining=31,
        capacity=186,
        state="space",
        fill=None,
        version="test",
        availability="reported",
        points=[(when - 601, 45), (when - 301, 38), (when, 31)],
        breaks=[],
    )


def inbound(when):
    def stamp(t):
        return datetime.fromtimestamp(t, UTC)

    return SimpleNamespace(
        vessel_name="Spokane",
        timestamp=stamp(when - 25),
        departing_terminal_id=8,
        arriving_terminal_id=12,
        scheduled_departure=stamp(when - 1800),
        in_service=True,
        at_dock=False,
        eta=stamp(when + 900),
        left_dock=stamp(when - 900),
    )


def test_shadow_sampling_respects_outlook_breaks_and_revisions():
    row = outlook(1000)
    row["points"] = [(300, 47), (600, 41), (750, 35), (950, 40), (1000, 31)]
    assert shadow_points(row, 997) == [(997, 31)]
    row["points"] = [(300, 47), (600, 41), (750, 40), (950, 35), (1000, 31)]
    assert shadow_points(row, 997) == [(300, 47), (600, 41), (997, 31)]
    row["breaks"] = [750]
    assert shadow_points(row, 997) == [(997, 31)]


def test_shadow_checks_precise_cutoff_and_logs_immutable_exact_pairs(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "ferry.db")
    init_db()
    row = outlook()
    when = row["observed"]
    boat = inbound(when)
    with closing(get_connection()) as db, db:
        record_delay_fill(db, [row, row], [boat], when - 8, when - 5, when + 0.2)
        record_delay_fill(
            db,
            [dict(row, scheduled=when + 900)],
            [boat],
            when - 8,
            when - 5,
            when + 0.2,
        )
        assert db.execute("SELECT COUNT(*) FROM delay_fill_shadow").fetchone()[0] == 0

        record_delay_fill(db, [row], [boat], when - 8, when - 5, when + 0.2)
        record_delay_fill(
            db, [dict(row, state="filling")], [boat], when - 8, when - 5, when + 0.2
        )
        (saved,) = db.execute("SELECT * FROM delay_fill_shadow").fetchall()
        assert saved["version"] == VERSION
        assert saved["phase"] == "inbound_eta"
        assert saved["additional_minutes"] > 0
        assert saved["space_received"] == when - 5
        assert saved["generated"] == when + 0.2
        assert saved["forecast_state"] == "space"
        assert all(
            0 <= saved[key] <= 1 for key in ("calendar", "space_trend", "vessel_risk")
        )
        assert json.loads(saved["inputs"])["remaining"] == row["remaining"]


def test_duplicate_or_stale_fleet_data_is_not_a_vessel_assignment(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "ferry.db")
    init_db()
    for i, duplicate in enumerate((False, True)):
        row = outlook(1780000000 + i * 60)
        when = row["observed"]
        boat = inbound(when)
        if not duplicate:
            boat.timestamp = datetime.fromtimestamp(when - 500, UTC)
        fleet = [boat, boat] if duplicate else [boat]
        with closing(get_connection()) as db, db:
            record_delay_fill(db, [row], fleet, when - 8, when - 5, when + 0.2)
            saved = db.execute(
                "SELECT phase,additional_minutes FROM delay_fill_shadow WHERE observed=?",
                (when,),
            ).fetchone()
            assert tuple(saved) == ("unknown", None)


def prior_history(row, stamps=None):
    slot = row["origin"], row["destination"], row["scheduled"]
    return {
        stamp: (stamp, {slot: [dict(row, observed=stamp, remaining=count)]})
        for stamp, count in row["points"][:-1]
        if stamps is None or stamp in stamps
    }


def test_fill_timing_short_fit_restarts_when_the_saved_board_omitted_the_slot():
    from backend.fill_timing_shadow import comparison

    when = 1800
    row = dict(
        outlook(when),
        state="filling",
        fill=when + 900,
        points=[(when - 900, 75), (when - 600, 64), (when - 300, 49), (when, 31)],
    )
    history = prior_history(row)
    assert comparison(row, history, when)["candidate"] < row["fill"]
    history[when - 450] = (when - 450, {})
    after_gap = comparison(row, history, when)
    assert after_gap["short_point"] is None
    assert after_gap["candidate"] == row["fill"]
    assert comparison(dict(row, breaks=[when - 300]), history, when) == after_gap


def test_fill_timing_does_not_treat_a_truncated_short_window_as_complete():
    from backend.fill_timing_shadow import comparison

    when = 1800
    points = [(when - 20 * (29 - i), 60 - i) for i in range(30)]
    row = dict(outlook(when), state="filling", fill=when + 900, points=points)
    history = prior_history(row)
    assert comparison(row, history, when) is None
    assert comparison(dict(row, breaks=[when - 500]), history, when) is not None


@pytest.mark.parametrize("replacement", ("omitted", "repriced", "repeated"))
def test_fill_timing_rejects_stale_points_and_deduplicates_receipts(replacement):
    from backend.fill_timing_shadow import comparison

    when = 1800
    row = dict(
        outlook(when),
        state="filling",
        fill=when + 900,
        points=[(when - 360, 60), (when - 330, 50), (when, 31)],
    )
    history = prior_history(row)
    assert comparison(row, history, when)["readings"] == 3
    _, by_slot = history[when - 330]
    if replacement == "omitted":
        history[when - 330] = (when - 330, {})
    elif replacement == "repriced":
        next(iter(by_slot.values()))[0]["remaining"] = 32
    else:
        prior = next(iter(by_slot.values()))[0]
        prior["remaining"] = 60
        row["points"][1] = (when - 330, 60)
        history[when - 330] = (when - 360, by_slot)
        assert comparison(row, history, when)["readings"] == 2
    assert comparison(row, history, when)["short_point"] is None


@pytest.mark.parametrize("intervening", (False, True))
def test_fill_timing_uses_neither_copy_of_a_disputed_raw_receipt(intervening):
    from backend.fill_timing_shadow import comparison

    when = 1800
    row = dict(
        outlook(when),
        state="filling",
        fill=2600,
        remaining=30,
        points=[(1200, 61), (1260, 60), (1500, 45), (1800, 30)],
    )
    if intervening:
        row["points"].insert(1, (1230, 60))
    history = prior_history(row)
    history[1200] = (1170, history[1200][1])
    history[1260] = (1170, history[1260][1])
    result = comparison(row, history, 1799)
    assert result["readings"] == 2
    assert result["candidate"] == row["fill"]


def test_fill_timing_skips_pair_when_current_receipt_has_a_disputed_count():
    from backend.fill_timing_shadow import comparison

    when = 1800
    row = dict(
        outlook(when),
        state="filling",
        fill=2600,
        remaining=30,
        points=[(1470, 61), (1600, 45), (1795, 31), (1800, 30)],
    )
    assert comparison(row, prior_history(row), 1795) is None


def test_early_fill_shadow_adds_only_a_warning_after_sustained_acceleration(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "ferry.db")
    init_db()
    row = outlook()
    issue = row["observed"]
    points = [
        (issue + elapsed, count)
        for elapsed, count in (
            (-1800, 100),
            (-1500, 100),
            (-1200, 100),
            (-900, 100),
            (-600, 88),
            (-300, 68),
            (0, 48),
        )
    ]
    state, _, evidence = forecast_with_evidence(points, issue, row["departure"])
    assert state == "unknown"
    assert early_fill_warning(points, issue, issue + 901, evidence["reason"])
    assert (
        early_fill_warning(points, issue, issue + 901, "insufficient_history") is None
    )
    assert early_fill_warning(points, issue, issue + 1261, evidence["reason"]) is None
    slower = [(stamp, count + 4) for stamp, count in points]
    assert early_fill_warning(slower, issue, issue + 901, evidence["reason"]) is None
    row.update(state=state, remaining=48, points=points, evidence=evidence)
    unchanged = json.dumps(row)
    with closing(get_connection()) as db, db:
        record_delay_fill(db, [row], [], issue - 5, issue, issue + 0.5)
        (raw,) = db.execute("SELECT inputs FROM delay_fill_shadow").fetchone()
    saved = json.loads(raw)["early_fill_warning"]
    assert saved["version"] == EARLY_WARNING_VERSION
    assert saved["warning"]["fill"] == issue + 771
    assert saved["warning"]["evidence"]["readings"] == 4
    assert json.dumps(row) == unchanged
