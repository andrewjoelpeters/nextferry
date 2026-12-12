import json
from contextlib import closing
from datetime import UTC, datetime
from itertools import product

import pytest

from backend.database import get_connection, init_db
from backend.delay_fill_shadow import (
    EARLY_WARNING_VERSION,
    VERSION,
    early_fill_warning,
    record_delay_fill,
    shadow_points,
)
from backend.drive_on import save_replay
from scripts.score_vessel_fill_shadow import (
    early_warning_counts,
    fill_evidence,
    new_group,
    score,
    tally,
    unresolved_sensitivity,
)

BASE = 1796191200
A, B = 12, 8
VESSEL = "Spokane"


def iso(stamp):
    return datetime.fromtimestamp(stamp, UTC).isoformat()


def row(stamp, scheduled, remaining, state="space", vessel=VESSEL, capacity=100):
    return dict(
        origin=A,
        destination=B,
        scheduled=scheduled,
        vessel=vessel,
        observed=stamp,
        capacity=capacity,
        remaining=remaining,
        state=state,
        availability="reported",
    )


def archive(
    db,
    generated,
    rows=(),
    *,
    received=None,
    record_clock=True,
    today=(),
    payload_clock=None,
):
    stamp = int(generated)
    payload = {"now": stamp, "sailings": rows, "today": today}
    if payload_clock is not None:
        payload["generated_at"] = iso(payload_clock)
    save_replay(db, "outlook", stamp, payload)
    if record_clock:
        db.execute(
            "INSERT INTO outlook_clocks VALUES (?,?,?)", (stamp, generated, received)
        )


def shadow(db, generated, receipt, outlook, vessel_risk, **extra_inputs):
    db.execute(
        """INSERT INTO delay_fill_shadow VALUES(
            ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
        )""",
        (
            int(generated),
            A,
            B,
            outlook["scheduled"],
            VESSEL,
            VERSION,
            generated,
            receipt,
            receipt - 1,
            outlook["state"],
            "space",
            0.03,
            0.04,
            vessel_risk,
            "target_dock",
            None,
            json.dumps(
                {key: outlook[key] for key in ("remaining", "capacity")} | extra_inputs
            ),
        ),
    )


def departure(db, scheduled, actual):
    db.execute(
        """INSERT INTO sailing_events (
            vessel_id,vessel_name,departing_terminal_id,arriving_terminal_id,
            scheduled_departure,actual_departure,delay_minutes,day_of_week,hour_of_day
        ) VALUES(1,?,?,?,?,?,0,0,0)""",
        (VESSEL, A, B, iso(scheduled), iso(actual)),
    )


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "history.db")
    init_db()
    with closing(get_connection()) as conn:
        yield conn


def test_fixed_policies_share_outcomes_and_expose_unpaired_rider_room_calls(db):
    for offset, final, saved_state, risk in (
        (1800, 0, "space", 0.20),
        (3600, 7, "unknown", 0.01),
    ):
        scheduled = BASE + offset
        issued = scheduled - 960
        initial = row(issued, scheduled, 60, saved_state)
        archive(db, issued + 0.5, [initial], received=issued - 2)
        shadow(db, issued + 0.5, issued - 2, initial, risk)
        for interval, count in ((300, 30), (600, 15), (900, final)):
            t = issued + interval
            archive(db, t + 0.25, [row(t, scheduled, count)], received=t - 3)
        departure(db, scheduled, issued + 945.5)
    unpaired = BASE + 5400
    issued = unpaired - 940
    archive(db, issued + 0.1, [row(issued, unpaired, 20)], received=issued - 1)

    report = score(db, BASE, BASE + 7200)
    result = report["total"]
    assert result["coverage"]["paired"] == result["resolved"] == 2
    assert result["coverage"]["all_saved_room_calls"] == 2
    assert result["saved_room_without_pair"] == 1
    bounds = report["unresolved_outcome_sensitivity"]
    assert bounds["saved_room_without_pair"] == 1
    assert bounds["target_margin_bounds"] == [-0.1, -0.1]
    assert (
        bounds["paired_rate_only_result"] == "within_target_under_all_label_assignments"
    )
    assert result["policies"]["saved"]["false_room"] == 1
    assert result["policies"]["vessel_risk"]["false_room"] == 0
    assert (
        result["policies"]["vessel_risk"]["room_calls"]
        == result["policies"]["saved"]["room_calls"]
        == 1
    )
    assert result["disagreement"]["saved_only_false_room"] == 1
    assert result["disagreement"]["vessel_only_room"] == 1
    assert result["brier"]["vessel_risk"] == pytest.approx(0.32005)


def test_new_early_warning_keeps_resolved_and_unresolved_outcomes_distinct(db):
    for offset, final in ((1800, 0), (3600, 7), (5400, None)):
        scheduled = BASE + offset
        issued = scheduled - 960
        initial = row(issued, scheduled, 48, "unknown")
        reason = "outside_room_forecast_window"
        initial.update(
            departure=scheduled,
            evidence={"reason": reason},
            points=[
                (issued - 902, 100),
                (issued - 602, 88),
                (issued - 302, 68),
                (issued, 48),
            ],
            breaks=[],
        )
        points = shadow_points(initial, issued - 2)
        warning = early_fill_warning(points, issued - 2, scheduled, reason)
        assert warning
        archive(db, issued + 0.5, [initial], received=issued - 2)
        shadow(
            db,
            issued + 0.5,
            issued - 2,
            initial,
            0.05,
            points=points,
            early_fill_warning={
                "version": EARLY_WARNING_VERSION,
                "warning": warning,
            },
        )
        assert early_warning_counts(
            {
                "points": [list(point) for point in points],
                "early_fill_warning": {
                    "version": EARLY_WARNING_VERSION,
                    "warning": {"fill": scheduled - 130},
                },
            },
            initial,
            issued - 2,
            "reported_zero",
        ) == {"lineage_mismatch": 1}
        assert early_warning_counts(
            {"early_fill_warning": {"version": EARLY_WARNING_VERSION}},
            initial,
            issued - 2,
            "reported_zero",
        ) == {"lineage_mismatch": 1}
        if final is not None:
            for interval, count in ((300, 30), (600, 15), (900, final)):
                t = issued + interval
                archive(db, t + 0.25, [row(t, scheduled, count)], received=t - 3)
            departure(db, scheduled, issued + 945.5)

    result = score(db, BASE, BASE + 7200)["total"]
    assert result["early_fill_warning"] == dict(
        evaluated=3, added=3, reported_zero=1, observed_space=1, unresolved=1
    )
    assert result["policies"]["saved"]["room_calls"] == 0


def test_proven_future_issue_does_not_replace_valid_earlier_outlook(db):
    scheduled = BASE + 1800
    cutoff = scheduled - 900
    issued = cutoff - 30
    initial = row(issued, scheduled, 32)
    archive(db, issued + 0.2, [initial], received=issued - 1)
    shadow(db, issued + 0.2, issued - 1, initial, 0.03)
    archive(db, cutoff + 0.7, [], received=cutoff + 0.2)
    departure(db, scheduled, scheduled + 50)
    report = score(db, BASE, BASE + 7200)["total"]
    assert report["coverage"]["paired"] == 1


def test_unknown_cutoff_second_and_manifest_absence_are_audited_separately(db):
    scheduled = BASE + 1800
    cutoff = scheduled - 900
    initial = row(cutoff - 30, scheduled, 32)
    archive(db, cutoff - 29.8, [initial], received=cutoff - 31)
    shadow(db, cutoff - 29.8, cutoff - 31, initial, 0.03)
    roster = {"origin": A, "destination": B, "scheduled": scheduled + 120}
    archive(
        db, cutoff, [row(cutoff, scheduled, 20)], record_clock=False, today=[roster]
    )

    report = score(db, BASE, BASE + 7200)["total"]
    assert report["coverage"]["ambiguous_issue_second"] == 1
    assert report["coverage"]["no_exact_outlook_row"] == 1
    assert report["coverage"]["slots"] == 2
    assert report["resolved"] == 0


def test_initial_receipt_conflict_is_not_a_pair(db):
    scheduled = BASE + 1800
    issued = scheduled - 960
    archive(db, issued - 3 + 0.1, [row(issued - 3, scheduled, 0)], received=issued - 6)
    initial = row(issued, scheduled, 30)
    archive(db, issued + 0.1, [initial], received=issued - 6)
    shadow(db, issued + 0.1, issued - 6, initial, 0.1)

    report = score(db, BASE, BASE + 3600)["total"]
    assert report["coverage"]["conflicting_starting_receipt"] == 1
    assert report["saved_room_without_pair"] == 1


def evidence(items, actual):
    timeline = list(items)
    clocks = {key: value[0] for key, value in items.items()}
    series = {
        key: [row(key, 600, value[1])]
        for key, value in items.items()
        if value[1] is not None
    }
    return fill_evidence(
        series, timeline, clocks, timeline[0], timeline[0], actual, VESSEL, 100
    )


def test_exact_fraction_later_than_actual_is_not_a_fill():
    future = {100: ((100.3, 99.2), 40), 200: ((200.9, 200.8), 0)}
    assert evidence(future, 200.5) == "insufficient_space_evidence"
    assert evidence(future, 200.95) == "reported_zero"


def test_receipt_repeats_never_refresh_open_and_missing_can_still_allow_zero():
    items = {
        100: ((100.3, 99.2), 40),
        160: ((160.4, 159.2), 20),
        246: ((246.1, 159.2), 20),
    }
    assert evidence(items, 250) == "insufficient_space_evidence"
    assert evidence(items, 248) == "observed_space"
    items[246] = ((246.1, None), None)
    items[250] = ((250.1, 250.0), 0)
    assert evidence(items, 251) == "reported_zero"
    items[251] = ((251.2, 250.0), 3)
    assert evidence(items, 252) == "receipt_conflict"


def test_bad_copy_of_a_zero_receipt_does_not_leave_the_zero_certified():
    initial = row(100, 600, 40)
    zero = row(200, 600, 0)
    withheld = dict(row(205, 600, None), availability="withheld")
    frames = {100: [initial], 200: [zero], 205: [withheld]}
    clocks = {100: (100.2, 97), 200: (200.2, 198), 205: (205.2, 198)}
    assert (
        fill_evidence(frames, sorted(frames), clocks, 100, 100, 210, VESSEL, 100)
        == "receipt_conflict"
    )


@pytest.mark.parametrize(
    ("receipt", "expected"),
    [
        (98, "zero_received_by_cutoff"),
        (110, "zero_received_by_cutoff"),
        (111, "reported_zero"),
    ],
)
def test_later_generation_is_not_enough_to_place_zero_after_cutoff(receipt, expected):
    frames = {100: [row(100, 600, 40)], 112: [row(112, 600, 0)]}
    clocks = {100: (100.5, 95), 112: (112.5, receipt)}
    assert (
        fill_evidence(frames, sorted(frames), clocks, 100, 110, 300, VESSEL, 100)
        == expected
    )


@pytest.mark.parametrize("bare_schedule", (False, True))
def test_competing_vessel_is_an_assignment_conflict_even_without_its_clock(
    db, bare_schedule
):
    from backend.replay import PT

    scheduled = BASE + 1800
    issued = scheduled - 960
    initial = row(issued, scheduled, 32)
    archive(db, issued + 0.2, [initial], received=issued - 1)
    shadow(db, issued + 0.2, issued - 1, initial, 0.03)
    archive(
        db,
        scheduled - 10 + 0.5,
        [row(scheduled - 10, scheduled, 0)],
        received=scheduled - 11,
    )
    departure(db, scheduled, scheduled + 50)
    rival = datetime.fromtimestamp(scheduled, PT)
    if bare_schedule:
        rival = rival.replace(tzinfo=None)
    db.execute(
        """INSERT INTO sailing_events (
            vessel_id,vessel_name,departing_terminal_id,arriving_terminal_id,
            scheduled_departure,actual_departure,delay_minutes,day_of_week,hour_of_day
        ) VALUES(2,'Relief',?,?,?,?,0,0,0)""",
        (A, B, rival.isoformat(), "2026-12-01T23:00:00"),
    )

    report = score(db, BASE, BASE + 7200)["total"]
    assert report["coverage"]["paired"] == 1
    assert report["labels"] == {"no_unique_departure": 1}


@pytest.mark.parametrize(
    ("extra_candidate_calls", "expected"),
    [
        (0, "depends_on_unresolved_outcomes"),
        (40, "within_target_under_all_label_assignments"),
    ],
)
def test_unresolved_bounds_match_every_possible_completion(
    extra_candidate_calls, expected
):
    # The shared unknown can favor either side depending on the call denominators.
    unknown = [(True, True), (True, False), (False, True), (False, False)]
    known = [(True, False, True), (False, True, False)] + [
        (False, True, False)
    ] * extra_candidate_calls
    group = new_group()
    for saved, candidate, filled in [*known, *((*call, None) for call in unknown)]:
        label = {True: "reported_zero", False: "observed_space"}.get(filled, "missing")
        group["counts"]["all_saved_room_calls"] += saved
        tally(group, {"saved": saved, "vessel_risk": candidate}, (0, 0, 0), label)

    margins = []
    for outcomes in product((False, True), repeat=len(unknown)):
        resolved = known + [
            (*call, filled) for call, filled in zip(unknown, outcomes, strict=True)
        ]
        saved_rate = sum(s and f for s, _, f in resolved) / sum(
            s for s, _, _ in resolved
        )
        candidate_rate = sum(c and f for _, c, f in resolved) / sum(
            c for _, c, _ in resolved
        )
        margins.append(candidate_rate - saved_rate / 10)

    result = unresolved_sensitivity(group)
    assert result["target_margin_bounds"] == pytest.approx([min(margins), max(margins)])
    assert result["unresolved_room_calls"] == dict(both=1, saved_only=1, vessel_only=1)
    assert result["candidate_has_at_least_baseline_paired_room_calls"]
    assert result["paired_rate_only_result"] == expected


def test_missing_baseline_room_calls_or_errors_cannot_establish_a_reduction():
    group = new_group()
    tally(group, {"saved": False, "vessel_risk": True}, (0, 0, 0), "observed_space")
    result = unresolved_sensitivity(group)
    assert result["target_margin_bounds"] is None
    assert result["paired_rate_only_result"] == "no_room_calls_for_one_or_both_policies"

    tally(group, {"saved": True, "vessel_risk": True}, (0, 0, 0), "observed_space")
    group["counts"]["all_saved_room_calls"] += 1
    result = unresolved_sensitivity(group)
    assert result["target_margin_bounds"] == [0, 0]
    assert result["paired_rate_only_result"] == "no_observed_baseline_error"

    tally(group, {"saved": True, "vessel_risk": True}, (0, 0, 0), "reported_zero")
    group["counts"]["all_saved_room_calls"] += 1
    result = unresolved_sensitivity(group)
    assert result["target_margin_bounds"][0] > 0
    assert (
        result["paired_rate_only_result"] == "above_target_under_all_label_assignments"
    )


def test_a_lower_paired_rate_does_not_imply_retained_room_coverage():
    group = new_group()
    group["counts"]["all_saved_room_calls"] = 100
    for index in range(100):
        tally(
            group,
            {"saved": True, "vessel_risk": index == 1},
            (0, 0, 0),
            "reported_zero" if index == 0 else "observed_space",
        )
    result = unresolved_sensitivity(group)
    assert result["target_margin_bounds"] == [-0.001, -0.001]
    assert (
        result["paired_rate_only_result"] == "within_target_under_all_label_assignments"
    )
    assert result["candidate_has_at_least_baseline_paired_room_calls"] is False


@pytest.mark.parametrize(
    "defect",
    (
        None,
        "missing_slot",
        "payload_clock",
        "cutoff_zero",
        "alias",
        "alias_naive",
        "raw_conflict",
        "receipt_repriced",
        "no_cutoff_clock",
    ),
)
def test_fill_timing_pairs_the_real_shadow_and_exact_bracket(db, defect):
    from scripts.vessel_fill_health import fill_timing_section

    issued = BASE + 840
    scheduled = issued + 930
    initial = dict(
        row(issued, scheduled, 31, "filling"),
        departure=issued + 1100,
        fill=issued + 1000,
        points=[
            (issued - 900, 70),
            (issued - 600, 60),
            (issued - 300, 50),
            (issued, 31),
        ],
        breaks=[],
    )
    if defect == "receipt_repriced":
        initial["points"].insert(-1, (issued - 60, 37))
    for t, count in initial["points"][:-1]:
        archive(
            db,
            t + 0.1,
            [row(t, scheduled, count)],
            received=t - 1,
            payload_clock=t + 0.1,
        )
    archive(
        db,
        issued + 0.2,
        [initial],
        received=issued - 3,
        payload_clock=issued + (0.4 if defect == "payload_clock" else 0.2),
    )
    record_delay_fill(db, [initial], [], issued - 5, issued - 3, issued + 0.2)
    payload = json.loads(
        db.execute("SELECT inputs FROM delay_fill_shadow").fetchone()[0]
    )
    timing = payload["fill_timing"]
    assert timing["baseline"] == initial["fill"]
    assert timing["candidate"] < timing["baseline"]
    assert "fill_timing" not in initial
    if defect == "no_cutoff_clock":
        cutoff = scheduled - 900
        archive(db, cutoff, [dict(initial, observed=cutoff)], record_clock=False)
    zero = issued + 916
    followups = [(issued + 300, 21), (issued + 650, 8), (zero, 0)]
    if defect == "cutoff_zero":
        followups.insert(0, (issued + 31, 0))
    if defect == "missing_slot":
        followups.insert(1, (issued + 500, None))
    if defect == "receipt_repriced":
        followups.insert(0, (issued + 65, 36))
    for stamp, count in followups:
        rows = [] if count is None else [row(stamp, scheduled, count)]
        receipt = (
            scheduled - 900
            if defect == "cutoff_zero" and stamp == issued + 31
            else stamp - 1
        )
        if defect == "receipt_repriced" and stamp == issued + 65:
            receipt = issued - 61
        archive(db, stamp + 0.2, rows, received=receipt, payload_clock=stamp + 0.2)
    actual = scheduled + 120
    departure(db, scheduled, actual)
    if defect in ("alias", "alias_naive"):
        db.execute(
            """INSERT INTO sailing_events (vessel_id,vessel_name,departing_terminal_id,
                arriving_terminal_id,scheduled_departure,actual_departure,delay_minutes,day_of_week,hour_of_day)
               VALUES(1,?,1,10,?,?,0,0,0)""",
            (
                VESSEL,
                iso(scheduled + 20 * 3600)
                if defect == "alias"
                else iso(scheduled + 20 * 3600)[:-6],
                iso(actual),
            ),
        )
    if defect == "raw_conflict":
        db.execute(
            """INSERT INTO vessel_snapshots (vessel_id,vessel_name,departing_terminal_id,
               arriving_terminal_id,in_service,at_dock,scheduled_departure,left_dock,
               collected_at,position_reported_at,position_received_at)
               VALUES(1,?,12,8,1,0,?,?,?,?,?)""",
            (
                VESSEL,
                iso(scheduled),
                iso(actual + 15),
                iso(actual + 31),
                iso(actual + 30),
                iso(actual + 31),
            ),
        )
    stats = score(db, BASE, BASE + 7200)["total"]["fill_timing"]
    if defect == "no_cutoff_clock":
        assert stats == {}
        return
    assert stats["issued"] == 1
    if defect == "payload_clock":
        assert stats.get("paired", 0) == 0
        return
    assert stats["paired"] == 1
    if defect:
        assert stats.get("bracketed", 0) == 0
        assert (
            stats[
                {
                    "missing_slot": "zero_without_bracket",
                    "cutoff_zero": "zero_received_by_cutoff",
                    "alias": "no_unique_departure",
                    "alias_naive": "no_unique_departure",
                    "raw_conflict": "conflicting_raw_departure",
                    "receipt_repriced": "receipt_conflict",
                }[defect]
            ]
            == 1
        )
        return
    assert stats["bracketed"] == stats["avoided_late"] == 1
    assert stats["baseline_error_seconds"] == 85
    assert stats["candidate_error_seconds"] == 0
    assert "1 / 1 timed forecasts paired" in fill_timing_section(stats)
    assert "1 late estimates avoided" in fill_timing_section(stats)
