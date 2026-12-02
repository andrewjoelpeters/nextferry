import json

from scripts.audit_departure_movement import Position, crosscheck, positions
from scripts.audit_docked_departures import TERMINALS

ASSIGNMENT = (7, 3, 100)
LATITUDE, LONGITUDE = TERMINALS[7]


def position(stamp, west=0, *, docked=False, assignment=ASSIGNMENT):
    return Position(stamp, assignment, docked, LATITUDE, LONGITUDE - west)


def test_uses_a_docked_observation_and_two_positions_moving_toward_destination():
    samples = [
        position(100, docked=True),
        position(400, 0.015),
        position(650, 0.030),
    ]
    assert crosscheck(samples, ASSIGNMENT, 200) == ("supported_clock", (100, 400, 650))
    assert crosscheck(samples, ASSIGNMENT, 99)[0] == "clock_near_position_bracket"
    assert crosscheck(samples, ASSIGNMENT, 30)[0] == "movement_outside_clock_bracket"
    assert (
        crosscheck(samples[:2], ASSIGNMENT, 200)[0] == "insufficient_position_evidence"
    )
    assert (
        crosscheck(
            [position(100, docked=True), position(110, 0.015), position(130, 0.030)],
            ASSIGNMENT,
            105,
        )[0]
        == "insufficient_position_evidence"
    )
    assert (
        crosscheck([*samples[:2], position(650, 0.013)], ASSIGNMENT, 200)[0]
        == "insufficient_position_evidence"
    )
    assert (
        crosscheck(
            [*samples[:2], position(650, 0.03, assignment=(7, 3, 200))],
            ASSIGNMENT,
            200,
        )[0]
        == "insufficient_position_evidence"
    )
    assert crosscheck([position(500, docked=True)], ASSIGNMENT, 200) == (
        "reported_at_origin_after_clock",
        (500,),
    )
    assert crosscheck([*samples, position(700, docked=True)], ASSIGNMENT, 200) == (
        "inconsistent_position_sequence",
        (100, 400, 650, 700),
    )
    assert (
        crosscheck([*samples, position(700, docked=True)], ASSIGNMENT, 800)[0]
        == "inconsistent_position_sequence"
    )


def test_speed_ceiling_uses_the_actual_distance_between_positions():
    # Radial growth of about 820 m passes the distance-from-terminal check.
    # The trip between the two points is over 1.6 km in 60 seconds.
    samples = [
        position(100, docked=True),
        Position(400, ASSIGNMENT, False, LATITUDE + 0.010, LONGITUDE - 0.014),
        Position(460, ASSIGNMENT, False, LATITUDE + 0.000, LONGITUDE - 0.030),
    ]
    assert crosscheck(samples, ASSIGNMENT, 200)[0] == "insufficient_position_evidence"


def test_loader_uses_fresh_source_clocks_and_marks_conflicts(tmp_path):
    base = dict(
        DepartingTerminalID=7,
        ArrivingTerminalID=3,
        InService=True,
        TimeStamp="2025-12-16T04:58:28.5-08:00",
        ScheduledDeparture="2025-12-16T05:30:00-08:00",
        Latitude=LATITUDE,
        Longitude=LONGITUDE,
        AtDock=True,
        VesselID=1,
    )
    for receipt, items in (
        ("045900", [base, dict(base, VesselID=2), dict(base, VesselID=4)]),
        (
            "050000",
            [
                base,
                dict(base, VesselID=2, AtDock=False),
                dict(base, VesselID=4, InService=False),
            ],
        ),
        ("050400", [dict(base, VesselID=3)]),
    ):
        (tmp_path / f"vessels_20251216_{receipt}.jsonl").write_text(
            "".join(json.dumps(row) + "\n" for row in items)
        )
    streams = positions(tmp_path)
    assert set(streams) == {1, 2, 4}
    assert len(streams[1]) == len(streams[2]) == 1
    assert streams[1][0].assignment[:2] == (7, 3)
    assert streams[1][0].stamp % 1 == 0.5
    assert streams[2][0].assignment == ()
    assert streams[4][0].assignment == ()
