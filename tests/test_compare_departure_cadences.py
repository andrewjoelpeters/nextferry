import sqlite3
from contextlib import closing
from datetime import UTC, datetime

from scripts.audit_docked_departures import TERMINALS
from scripts.compare_departure_cadences import (
    compare,
    movement_at,
    read_rows,
    stream,
    summarize,
)

ORIGIN, DEST = 7, 3
LAT, LON = TERMINALS[ORIGIN]


def iso(stamp):
    return datetime.fromtimestamp(stamp, UTC).isoformat()


def report(vessel, t, slot, west=0, *, docked=False, blocked=False, source=None):
    return (
        vessel,
        t,
        t if source is None else source,
        ORIGIN,
        DEST,
        slot,
        docked,
        LAT,
        LON - west,
        blocked,
    )


def test_explicit_conflict_breaks_the_track_even_if_age_order_would_misplace_it():
    rows = [
        report(1, 100, 80, docked=True, source=98),
        report(1, 180, 80, blocked=True),
        report(1, 200, 80, 0.014, source=169),
        report(1, 260, 80, 0.025),
    ]
    tracks, health, _ = stream(rows, minute=True)
    assert health["blocked_rows"] == 1
    assert movement_at(tracks[1], (ORIGIN, DEST, 80), 115) == (
        "insufficient_position_evidence",
        None,
    )


def test_competing_versions_of_the_same_source_are_not_a_witness():
    rows = [
        report(1, 100, 80, docked=True),
        report(1, 175, 80, 0.014),
        report(1, 179, 80, 0.014, docked=True, source=175),
        report(1, 240, 80, 0.025),
    ]
    tracks, health, _ = stream(rows, minute=True)
    assert health["conflicting_source_clock"] == 1
    assert movement_at(tracks[1], (ORIGIN, DEST, 80), 125)[1] is None


def test_aligned_comparison_keeps_missing_and_outside_assignments_visible():
    minute_rows = [
        report(1, -1080, -1100, docked=True),  # Common extent markers.
        report(1, 370, 390, docked=True),
        report(1, 440, 390, 0.014),
        report(1, 520, 390, 0.025),
        report(2, 740, 790, docked=True),
        report(2, 830, 790, 0.014),
        report(2, 900, 790, 0.025),
        report(1, 2200, 2190, docked=True),
    ]
    sparse_rows = [
        report(1, -1080, -1100, docked=True),
        report(1, 220, 390, docked=True),
        report(1, 520, 390, 0.025),
        report(1, 745, 390, 0.050),
        report(1, 2200, 2190, docked=True),
    ]
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE departure_positions (
                poll_minute, vessel_id, received_at, reported_at, origin, destination,
                scheduled, at_dock, latitude, longitude, ambiguous
            );
            CREATE TABLE vessel_snapshots (
                vessel_id, position_received_at, position_reported_at,
                departing_terminal_id, arriving_terminal_id, scheduled_departure,
                at_dock, latitude, longitude, in_service
            );
            CREATE TABLE sailing_events (
                vessel_id, vessel_name, departing_terminal_id, arriving_terminal_id,
                scheduled_departure, actual_departure
            );
        """)
        db.executemany(
            "INSERT INTO departure_positions VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [(row[1] // 60, *row) for row in minute_rows],
        )
        db.executemany(
            "INSERT INTO vessel_snapshots VALUES (?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    boat,
                    iso(received),
                    iso(reported),
                    a,
                    b,
                    iso(slot),
                    docked,
                    lat,
                    lon,
                    not blocked,
                )
                for boat, received, reported, a, b, slot, docked, lat, lon, blocked in sparse_rows
            ],
        )
        db.executemany(
            "INSERT INTO sailing_events VALUES (?,'Tacoma',7,3,?,?)",
            [
                (boat, iso(slot), iso(actual))
                for boat, slot, actual in [
                    (1, 390, 400),
                    (2, 790, 800),
                    (3, 890, 900),
                    (4, 1190, 1200),
                    (5, 900, 950),
                    (5, 900, 9999),
                ]
            ],
        )
        departures = []
        result = compare(db, 0, 1300, departures=departures)
        assert departures == [
            ((7, 3, 390.0), "Tacoma", (370, 440), (220, 520)),
            ((7, 3, 790.0), "Tacoma", (740, 830), None),
            ((7, 3, 890.0), "Tacoma", None, None),
        ]
        assert result["cohort"] == {
            "indexed_assignments": 5,
            "outside_shared_window": 1,
            "conflicting_or_unplaced_clock": 1,
        }
        assert result["total"]["compared"] == 3
        assert result["total"]["brackets"] == dict(
            both=1, minute_only=1, five_minute_only=0, neither=1
        )
        assert result["total"]["shared_overlapping_width_seconds"] == dict(
            compared=1,
            minute_median=70,
            five_minute_median=300,
            median_paired_reduction=230,
            narrower=1,
            unchanged=0,
            wider=0,
        )


def test_late_conflicting_copy_invalidates_an_older_witness():
    rows = [
        report(1, 100, 80, docked=True),
        report(1, 175, 80, 0.014),
        report(1, 240, 80, 0.025),
        report(1, 260, 80, docked=True, source=175),
    ]
    tracks, health, _ = stream(rows, minute=True)
    assert health["conflicting_source_clock"] == 1
    assert health["source_clock_reversed"] == 1
    assert movement_at(tracks[1], (ORIGIN, DEST, 80), 125)[1] is None


def test_a_dock_report_for_a_different_slot_cannot_start_a_bracket():
    tracks, _, _ = stream(
        [
            report(1, 100, 79, docked=True),
            report(1, 175, 80, 0.014),
            report(1, 240, 80, 0.025),
        ],
        minute=True,
    )
    assert movement_at(tracks[1], (ORIGIN, DEST, 80), 125)[1] is None


def test_disagreeing_intervals_cannot_supply_a_width_gain():
    result = summarize(
        [
            (("supported_clock", (20, 80)), ("supported_clock", (10, 170))),
            (
                ("supported_clock", (220, 260)),
                ("movement_outside_clock_bracket", (280, 600)),
            ),
        ]
    )
    assert result["brackets"]["both"] == 2
    assert result["disjoint_brackets"] == 1
    assert result["shared_overlapping_width_seconds"]["median_paired_reduction"] == 100


def test_unassigned_copy_taints_matching_source_in_either_receipt_order():
    dock = report(1, 100, 80, docked=True)
    unassigned = report(1, 100, None, docked=True)
    for first, second in ((dock, unassigned), (unassigned, dock)):
        later_same_source = (second[0], 105, *second[2:])
        tracks, health, _ = stream(
            [
                first,
                later_same_source,
                report(1, 175, 80, 0.014),
                report(1, 240, 80, 0.025),
            ],
            minute=True,
        )
        assert health["conflicting_source_clock"] == 1
        assert movement_at(tracks[1], (ORIGIN, DEST, 80), 125)[1] is None


def test_inactive_sparse_copy_taints_matching_source_in_either_receipt_order():
    active = report(1, 240, 80, 0.025)
    inactive = report(1, 240, 80, 0.025, blocked=True)
    for first, second in ((active, inactive), (inactive, active)):
        later_same_source = (second[0], 300, *second[2:])
        rows = [
            report(1, 100, 80, docked=True),
            report(1, 175, 80, 0.014),
            first,
            later_same_source,
        ]
        tracks, health, _ = stream(
            [
                (
                    vessel,
                    iso(receipt),
                    iso(source),
                    a,
                    b,
                    iso(slot),
                    docked,
                    lat,
                    lon,
                    blocked,
                )
                for vessel, receipt, source, a, b, slot, docked, lat, lon, blocked in rows
            ],
            minute=False,
        )
        assert health["conflicting_source_clock"] == 1
        assert health["blocked_rows"] == 1
        assert movement_at(tracks[1], (ORIGIN, DEST, 80), 125)[1] is None


def test_sparse_receipt_cutoff_keeps_fractional_seconds():
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("""
            CREATE TABLE vessel_snapshots (
                vessel_id, position_received_at, position_reported_at,
                departing_terminal_id, arriving_terminal_id, scheduled_departure,
                at_dock, latitude, longitude, in_service
            )
        """)
        db.executemany(
            "INSERT INTO vessel_snapshots (vessel_id, position_received_at) VALUES (1,?)",
            [(iso(second),) for second in (100.0, 100.125, 101.125, 101.375)],
        )

        assert [row[1] for row in read_rows(db, 100.125, 101.25, minute=False)] == [
            iso(100.125),
            iso(101.125),
        ]
