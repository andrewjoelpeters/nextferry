"""Retain public vessel observations for departure audits."""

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
    conn.executemany(
        """
        INSERT OR IGNORE INTO departure_positions (
            poll_minute, vessel_id, received_at, reported_at, origin, destination,
            scheduled, left_dock, at_dock, latitude, longitude
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            (
                minute,
                vessel.vessel_id,
                received,
                _epoch(vessel.timestamp),
                vessel.departing_terminal_id,
                vessel.arriving_terminal_id,
                _epoch(vessel.scheduled_departure),
                _epoch(vessel.left_dock),
                vessel.at_dock,
                vessel.latitude,
                vessel.longitude,
            )
            for vessel in vessels
            if vessel.in_service
            and (
                TRACKED_ROUTES.intersection(vessel.route_name)
                or (vessel.departing_terminal_id, vessel.arriving_terminal_id)
                in TRACKED_DIRECTIONS
            )
        ),
    )
    conn.execute(
        "DELETE FROM departure_positions WHERE poll_minute < ?",
        (minute - RETENTION_MINUTES,),
    )
