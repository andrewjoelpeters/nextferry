"""Detect physically inconsistent inbound position updates."""

from math import cos, hypot, radians
from typing import NamedTuple

from .inbound_position import distance

# Match the speed allowance in the existing position-ETA shadow.
SPEED_LIMIT = 18
TERMINAL_RADIUS = 500


class Frame(NamedTuple):
    source: float
    lat: float
    lon: float
    speed: float
    assignment: tuple
    docked: bool


def plausible_hop(older, newer):
    metres = 111_200 * hypot(
        newer.lat - older.lat,
        (newer.lon - older.lon) * cos(radians(older.lat)),
    )
    return metres <= TERMINAL_RADIUS + SPEED_LIMIT * (newer.source - older.source)


def comparable(older, newer):
    return (
        older is not None
        and older.assignment == newer.assignment
        and 0 < newer.source - older.source <= 420
    )


def disagreement_arrival(assignment, prior_frames, latest):
    """Estimate from two compatible past positions when the latest one jumps."""
    destination = assignment[1]
    if latest is None or len(prior_frames) < 2:
        return None
    evidence = prior_frames[-1]
    if evidence is None:
        return None
    gap = latest.source - evidence.source
    if (
        latest.assignment != assignment
        or evidence.assignment != latest.assignment
        or not 0 < gap <= 420
        or plausible_hop(evidence, latest)
    ):
        return None
    remaining = distance(evidence.lat, evidence.lon, destination)
    if remaining > 3000:
        return None
    older = prior_frames[-2]
    if not comparable(older, evidence):
        return None
    if not plausible_hop(older, evidence):
        # Discard one isolated impossible spike only when both neighbouring
        # hops fail and the observations on either side agree.
        earlier = prior_frames[-3] if len(prior_frames) >= 3 else None
        if (
            not comparable(earlier, older)
            or plausible_hop(earlier, older)
            or not plausible_hop(earlier, evidence)
        ):
            return None
        older = earlier
    previous_distance = distance(older.lat, older.lon, destination)
    if not (
        previous_distance > remaining + 500
        or max(previous_distance, remaining) <= TERMINAL_RADIUS
    ):
        return None

    # A docked observation can bound arrival directly. Otherwise allow five
    # minutes for the approach plus remaining distance at six metres per second.
    arrival = evidence.source
    if not (
        evidence.docked and 0 <= evidence.speed <= 3 and remaining <= TERMINAL_RADIUS
    ):
        arrival += 300 + remaining / 6
    return arrival
