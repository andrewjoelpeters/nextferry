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
    approach = Frame(1700, 47.8125, -122.399, 12, assignment, False)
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
    assert candidate_departure(case, [approach, dock], newest) == (
        scheduled if eligible else None
    )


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
