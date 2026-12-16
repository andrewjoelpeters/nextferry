"""Retain public vessel observations for departure audits."""

from collections import defaultdict

from .config import ROUTES, TRACKED_DIRECTIONS

TRACKED_ROUTES = {route["route_name"] for route in ROUTES}
RETENTION_MINUTES = 90 * 24 * 60


def _epoch(clock):
    return (
        clock.timestamp()
        if clock is not None and clock.utcoffset() is not None
        else None
    )


def record_departure_positions(conn, vessels, received_at):
    received = received_at.timestamp()
    minute = int(received // 60)
    reports = defaultdict(set)
    tracked = set()
    ambiguous_ids = set()
    for vessel in vessels:
        if not vessel.in_service:
            continue
        if vessel._unique_fleet_identity is False:
            ambiguous_ids.add(vessel.vessel_id)
        direction = vessel.departing_terminal_id, vessel.arriving_terminal_id
        if direction in TRACKED_DIRECTIONS or TRACKED_ROUTES.intersection(
            vessel.route_name
        ):
            tracked.add(vessel.vessel_id)
        reports[vessel.vessel_id].add(
            (
                _epoch(vessel.timestamp),
                *direction,
                _epoch(vessel.scheduled_departure),
                _epoch(vessel.left_dock),
                vessel.at_dock,
                vessel.latitude,
                vessel.longitude,
            )
        )

    rows = []
    for vessel_id in tracked:
        samples = reports[vessel_id]
        ambiguous = vessel_id in ambiguous_ids or len(samples) != 1
        report = (None,) * 8 if ambiguous else next(iter(samples))
        rows.append((minute, vessel_id, received, ambiguous, *report))
    conn.executemany(
        """
        INSERT OR IGNORE INTO departure_positions (
            poll_minute, vessel_id, received_at, ambiguous, reported_at, origin,
            destination, scheduled, left_dock, at_dock, latitude, longitude
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    conn.execute(
        "DELETE FROM departure_positions WHERE poll_minute < ?",
        (minute - RETENTION_MINUTES,),
    )
