import sqlite3
from contextlib import closing
from datetime import datetime

import pytest

from scripts.replay_inbound_eta_guard import Case
from scripts.replay_position_disagreement import Frame, candidate_departure


@pytest.mark.parametrize(
    ("change", "eligible"),
    [
        ("none", True),
        ("confirmed_hold", False),
        ("future_prior", False),
        ("other_assignment", False),
        ("no_matching_approach", False),
        ("too_long_between_fixes", False),
        ("isolated_spike", True),
        ("unavailable_middle_poll", False),
        ("reassignment_between_matching_frames", False),
    ],
)
def test_position_disagreement_requires_recent_coherent_inbound_progress(
    change, eligible
):
    assigned, cutoff, scheduled = 1000, 2800, 3700
    poll = (2640, False, 12, 8, assigned, 2500, None)
    case = Case(
        scheduled,
        assigned,
        2500,
        5500,
        None,
        "ed-king",
        None,
        "Spokane",
        (8, 12),
        poll,
    )
    assignment = (12, 8, assigned)
    approach = Frame(
        1680 if change == "isolated_spike" else 1980,
        47.8125,
        -122.399,
        12,
        assignment,
        False,
    )
    dock = Frame(2280, 47.81323, -122.38505, 0, assignment, True)
    newest = Frame(2580, 47.79512, -122.4949, 14, assignment, False)
    if change == "confirmed_hold":
        newest = Frame(2580, dock.lat, dock.lon, 0, assignment, True)
    if change == "future_prior":
        dock = dock._replace(source=cutoff + 1)
    if change == "other_assignment":
        newest = newest._replace(assignment=(12, 8, assigned + 60))
    if change == "no_matching_approach":
        approach = approach._replace(assignment=(12, 8, None))
    if change == "too_long_between_fixes":
        dock = dock._replace(source=2100)
    prior = [approach, dock]
    if change == "isolated_spike":
        prior.insert(1, newest._replace(source=1980))
    if change == "unavailable_middle_poll":
        prior.insert(1, None)
    if change == "reassignment_between_matching_frames":
        prior.insert(1, approach._replace(source=2120, assignment=(8, 12, 1800)))
    assert candidate_departure(case, prior, newest) == (scheduled if eligible else None)


@pytest.mark.parametrize(
    ("track", "expected"),
    [
        ([(100, 8), (160, None), (600, None), (760, 12)], [(100, 160, 760)]),
        ([(100, 8), (290, None), (700, None), (890, 12)], []),
        ([(100, 8), (160, None), (500, 8), (650, 12)], []),
        ([(100, 8), (160, None), (400, "conflict"), (760, 12)], []),
        ([(100, 8), (160, None), (650, None), (760, 12)], []),
    ],
)
def test_ais_window_needs_a_tight_exit_and_a_confirmed_crossing(track, expected):
    from scripts.audit_position_disagreement_ais import exit_windows

    assert exit_windows(track, 8, 12, earliest=30, latest=500) == expected


def test_ais_audit_rejects_a_crossing_when_an_unchanged_slot_can_claim_it():
    from scripts.audit_position_disagreement_ais import audit

    candidate = dict(
        vessel="Spokane",
        direction=(8, 12),
        scheduled=800,
        issue=300,
        baseline=1800,
        candidate=950,
        actual=1020,
    )
    tracks = {
        "SPOKANE": [(1000, 8), (1060, None), (1450, None), (1550, None), (1700, 12)]
    }
    assert len(list(audit([candidate], tracks, {}))) == 1
    slots = {("SPOKANE", 8, 12): {800, 1200}}
    assert list(audit([candidate], tracks, slots)) == []


def test_slot_index_includes_only_live_vessel_assignments_and_pacific_folds():
    from scripts.audit_position_disagreement_ais import reference_slots

    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE sailing_events (
                vessel_name, departing_terminal_id, arriving_terminal_id, scheduled_departure
            );
            CREATE TABLE sailing_space_snapshots (
                vessel_name, departing_terminal_id, arriving_terminal_id, departure_time
            );
            CREATE TABLE vessel_snapshots (
                vessel_name, departing_terminal_id, arriving_terminal_id, scheduled_departure, in_service
            );
            INSERT INTO vessel_snapshots VALUES
                ('Spokane', 8, 12, '2026-11-01T01:30:00', 1),
                ('Spokane', 8, 12, '2026-11-01T01:40:00-08:00', 0),
                ('Spokane', 8, 12, '2026-03-08T02:30:00', 1);
        """)
        assert reference_slots(db) == {
            ("SPOKANE", 8, 12): {
                datetime.fromisoformat("2026-11-01T01:30:00-07:00").timestamp(),
                datetime.fromisoformat("2026-11-01T01:30:00-08:00").timestamp(),
            }
        }
