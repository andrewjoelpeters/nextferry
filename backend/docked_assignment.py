"""Record possible Kingston vessel assignment ambiguity alongside saved forecasts."""

from collections import Counter

from .departure_positions import _epoch
from .drive_on import save_replay
from .inbound_position import distance

ARTIFACT = "kingston-assignment-shadow"
ORIGIN, DESTINATION = 12, 8
MIN_OVERDUE_SECONDS = 300


def assignment_shadow(sailings, positions, received, generated):
    if not 0 < received <= generated:
        return None
    identities = Counter(vessel.vessel_id for vessel in positions)
    docked = []
    for vessel in positions:
        source = _epoch(vessel.timestamp)
        if (
            identities[vessel.vessel_id] == 1
            and vessel._unique_fleet_identity is not False
            and vessel.vessel_name
            and vessel.in_service
            and vessel.at_dock
            and vessel.departing_terminal_id == ORIGIN
            and "ed-king" in vessel.route_name
            and source is not None
            and source <= received <= generated <= source + 180
            and vessel.latitude is not None
            and vessel.longitude is not None
            and distance(vessel.latitude, vessel.longitude, ORIGIN) <= 500
        ):
            docked.append((vessel, source))

    candidates = [
        (vessel, source)
        for vessel, source in docked
        if vessel.scheduled_departure is None and vessel.arriving_terminal_id is None
    ]
    slot_counts = Counter(
        row["scheduled"]
        for row in sailings
        if (row["origin"], row["destination"]) == (ORIGIN, DESTINATION)
    )
    eligible = 0
    flags = []
    for row in sailings:
        if (
            (row["origin"], row["destination"]) != (ORIGIN, DESTINATION)
            or slot_counts[row["scheduled"]] != 1
            or row["observed"] != int(generated)
            or row["state"] == "cancelled"
            or row["availability"] in ("reassigned", "ambiguous")
            or received - row["scheduled"] < MIN_OVERDUE_SECONDS
        ):
            continue
        matching = [
            (vessel, source)
            for vessel, source in docked
            if vessel.vessel_name == row["vessel"]
            and vessel.arriving_terminal_id == DESTINATION
            and _epoch(vessel.scheduled_departure) == row["scheduled"]
        ]
        if len(matching) != 1:
            continue
        eligible += 1
        if len(candidates) != 1:
            continue
        listed, listed_source = matching[0]
        other, other_source = candidates[0]
        if listed.vessel_name == other.vessel_name:
            continue
        flags.append(
            dict(
                scheduled=row["scheduled"],
                published_vessel=listed.vessel_name,
                published_departure=row["departure"],
                listed_vessel_id=listed.vessel_id,
                listed_source=listed_source,
                unassigned_vessel=other.vessel_name,
                unassigned_vessel_id=other.vessel_id,
                unassigned_source=other_source,
            )
        )
    return dict(
        generated=generated, fleet_received=received, eligible=eligible, flags=flags
    )


def record_docked_assignment(conn, outlook, positions, received, generated):
    payload = assignment_shadow(outlook["sailings"], positions, received, generated)
    if payload is not None:
        save_replay(conn, ARTIFACT, outlook["now"], payload)
