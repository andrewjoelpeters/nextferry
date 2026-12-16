"""A conservative position-based ceiling for an underway arrival estimate."""

from math import cos, hypot, radians

from .config import TRACKED_DIRECTIONS

# WSDOT Terminal Design Manual, Appendix X.
TERMINALS = {
    3: (47.622558, -122.509842),
    7: (47.602527, -122.339414),
    8: (47.813234, -122.385059),
    12: (47.795129, -122.494933),
}
POSITION_SHADOW_VERSION = "position-ceiling-v1"


def distance(lat, lon, terminal):
    destination_lat, destination_lon = TERMINALS[terminal]
    return 111_200 * hypot(
        lat - destination_lat, (lon - destination_lon) * cos(radians(destination_lat))
    )


def arrival_ceiling(
    direction, coordinates, speed, observed, left, received, now, crossing
):
    """Return the latest position-model arrival, in epoch seconds."""
    if (
        observed is None
        or left is None
        or received is None
        or not left <= observed <= received <= now <= observed + 180
        or speed is None
        or not 8 <= speed <= 29
    ):
        return None
    origin, destination = direction
    lat, lon = coordinates
    if direction not in TRACKED_DIRECTIONS or lat is None or lon is None:
        return None
    leg = distance(*TERMINALS[origin], destination)
    travelled = distance(lat, lon, origin)
    remaining = distance(lat, lon, destination)
    if not (
        800 <= travelled <= 500 + 18 * (observed - left)
        and remaining <= leg
        and travelled + remaining <= leg + 1500
    ):
        return None

    # Allocate five minutes for terminal approach, then allow five minutes
    # beyond the position estimate before proposing any change.
    approach = 5 * 60
    return max(now, observed + approach + (crossing - approach) * remaining / leg) + 300
