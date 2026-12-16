"""Collect private alternate forecasts beside the exact saved rider outlook."""

from collections import defaultdict
from datetime import UTC, datetime
from math import isfinite

from .config import TRACKED_DIRECTIONS
from .next_sailings import _route_abbrev_for_terminal, predict_eta_bounded_delay
from .position_disagreement import Frame, disagreement_arrival
from .serializers import EtaBoundedTrace

ARTIFACT = "position_disagreement_shadow"
VERSION = "position-disagreement-v1"


def observe(vessels, receipt):
    by_id = defaultdict(list)
    for vessel in vessels:
        by_id[vessel.vessel_id].append(vessel)
    frames = {}
    for identity, rows in by_id.items():
        if len(rows) != 1:
            continue
        vessel = rows[0]
        direction = vessel.departing_terminal_id, vessel.arriving_terminal_id
        source = vessel.timestamp
        scheduled = vessel.scheduled_departure
        coords = vessel.latitude, vessel.longitude, vessel.speed
        if (
            not vessel.in_service
            or direction not in TRACKED_DIRECTIONS
            or source is None
            or source.utcoffset() is None
            or not 0 <= receipt - source.timestamp() <= 180
            or scheduled is None
            or scheduled.utcoffset() is None
            or not all(v is not None and isfinite(v) for v in coords)
        ):
            continue
        frames[identity] = Frame(
            source.timestamp(),
            *coords,
            (*direction, scheduled.timestamp()),
            vessel.at_dock,
        )
    return frames


def candidates(routes, rows, vessels, history, generated):
    by_name = defaultdict(list)
    for vessel in vessels:
        by_name[vessel.vessel_name].append(vessel)
    outlook = {
        (row["origin"], row["destination"], row["scheduled"], row["vessel"]): row
        for row in rows
        if row["state"] != "cancelled"
        and row["availability"] not in ("ambiguous", "reassigned")
    }
    changes = []
    for route in routes:
        for direction in route.schedules:
            origin, destination = (
                direction.departing_terminal_id,
                direction.arriving_terminal_id,
            )
            for trip in direction.times:
                live = by_name.get(trip.inbound_vessel_name, ())
                if (
                    len(live) != 1
                    or trip.inbound_vessel_name != trip.vessel_name
                    or not isinstance(trip.prediction_trace, EtaBoundedTrace)
                    or not trip.scheduled_departure
                    or trip.departed
                ):
                    continue
                vessel = live[0]
                identity = vessel.vessel_id
                latest = history[-1].get(identity)
                key = (
                    origin,
                    destination,
                    int(trip.scheduled_departure.timestamp()),
                    trip.vessel_name,
                )
                row = outlook.get(key)
                if (
                    row is None
                    or latest is None
                    or latest.assignment[:2] != (destination, origin)
                    or latest.assignment[2] >= key[2]
                    or not 0 <= generated - latest.source <= 180
                ):
                    continue
                prior = [poll.get(identity) for poll in list(history)[:-1]]
                arrival = disagreement_arrival(latest.assignment, prior, latest)
                if arrival is None:
                    continue
                left = vessel.left_dock
                delay = 0
                if (
                    left
                    and left.utcoffset() is not None
                    and left.timestamp() <= prior[-1].source
                ):
                    delay = max(0, (left.timestamp() - latest.assignment[2]) // 60)
                estimate = predict_eta_bounded_delay(
                    delay,
                    datetime.fromtimestamp(arrival, UTC),
                    trip.scheduled_departure,
                    _route_abbrev_for_terminal(origin),
                )
                departure = int(estimate.predicted_departure.timestamp())
                if max(key[2], generated) <= departure < row["departure"]:
                    changes.append(
                        dict(
                            origin=origin,
                            destination=destination,
                            scheduled=key[2],
                            vessel=trip.vessel_name,
                            baseline=row["departure"],
                            departure=departure,
                            reported_at=latest.source,
                            arrival=arrival,
                        )
                    )
    return changes
