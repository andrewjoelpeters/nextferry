import logging
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from math import ceil, floor
from typing import Literal

from backend.config import CROSSING_TIME_MINUTES, ROUTES

from .database import get_docked_since, get_previous_sailing_fullness
from .dwell_predictor import dwell_predictor
from .inbound_position import arrival_ceiling
from .replay import PT, current_time
from .serializers import (
    DirectionalSailing,
    DirectionalSchedule,
    EtaBoundedTrace,
    FlatPropagationTrace,
    PositionEtaShadow,
    RawDirectionalSchedule,
    RouteSchedule,
    Vessel,
)
from .utils import add_elapsed, as_utc, datetime_to_minutes
from .wsdot_client import get_schedule_today, get_vessel_positions

logger = logging.getLogger(__name__)


CACHED_DELAYS = {}

# Stores the most recent prediction for every sailing across all vessels.
# Keyed by vessel_id → dict with vessel info and list of sailing entries.
# Overwritten each cache cycle (~30s).
_last_predictions: dict[int, dict] = {}


def get_last_predictions() -> dict[int, dict]:
    return _last_predictions


# ---------------------------------------------------------------------------
# Delay caching
# ---------------------------------------------------------------------------


def _delay_service_day(when):
    local = when.astimezone(PT) if when.tzinfo else when.replace(tzinfo=PT)
    return (local - timedelta(hours=3)).date()


def update_cached_delay(vessel: Vessel, delay: timedelta):
    for route in vessel.route_name:
        if route not in CACHED_DELAYS:
            CACHED_DELAYS[route] = {}
        CACHED_DELAYS[route][vessel.vessel_position_num] = (
            vessel.vessel_id,
            vessel.scheduled_departure,
            vessel.departing_terminal_id,
            delay,
        )


def get_cached_delay(vessel: Vessel) -> timedelta | None:
    # some vessels don't have routes assigned
    if not vessel.route_name:
        return None

    route = vessel.route_name[0]
    entry = CACHED_DELAYS.get(route, {}).get(vessel.vessel_position_num)
    if entry:
        vessel_id, scheduled, origin, delay = entry
        if (
            vessel_id == vessel.vessel_id
            and origin == vessel.departing_terminal_id
            and (
                (
                    vessel.scheduled_departure is not None
                    and as_utc(scheduled) == as_utc(vessel.scheduled_departure)
                )
                or (
                    vessel.scheduled_departure is None
                    and _delay_service_day(scheduled)
                    == _delay_service_day(current_time())
                )
            )
        ):
            return delay
    return None


def get_vessels_with_delays(vessel_positions=None):
    if vessel_positions is None:
        vessel_positions = get_vessel_positions()
    now = as_utc(current_time())
    for v in vessel_positions:
        vessel_delay = (
            as_utc(v.left_dock) - as_utc(v.scheduled_departure)
            if not v.at_dock
            and v.scheduled_departure
            and v.left_dock
            and as_utc(v.left_dock) <= now
            else None
        )
        if vessel_delay is not None:
            logging.debug(
                f"Updating cache to show {vessel_delay} delay for {v.vessel_name}"
            )
            update_cached_delay(v, vessel_delay)
        else:
            vessel_delay = get_cached_delay(v)
            logging.debug(f"Got cached delay of {vessel_delay} for {v.vessel_name}")

        # A docked vessel cannot leave in the past or before the minimum turnaround.
        if v.at_dock and v.scheduled_departure:
            sched = as_utc(v.scheduled_departure)
            earliest = now
            route = _route_abbrev_for_terminal(v.departing_terminal_id)
            if v.eta and as_utc(v.eta) <= now and route in _TURNAROUND_FLOOR:
                ready = as_utc(v.eta) + timedelta(minutes=_TURNAROUND_FLOOR[route])
                if ready > now:
                    earliest = sched + timedelta(
                        minutes=ceil((ready - sched).total_seconds() / 60)
                    )
            if earliest > sched:
                vessel_delay = max(vessel_delay or timedelta(0), earliest - sched)

        v.delay = vessel_delay
    return vessel_positions


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _route_abbrev_for_terminal(terminal_id: int) -> str | None:
    """Look up route abbreviation by departing terminal ID."""
    for route in ROUTES:
        if terminal_id in route["terminals"]:
            return route["route_name"]
    return None


# ---------------------------------------------------------------------------
# Schedule grouping
# ---------------------------------------------------------------------------


def get_route_vessels(vessel_positions: list[Vessel], route_config):
    return [v for v in vessel_positions if route_config["route_name"] in v.route_name]


def get_route_schedule_by_boat(
    schedules: list[RawDirectionalSchedule],
) -> dict[int, list[DirectionalSailing]]:
    schedule_by_boat = defaultdict(list)
    for directional_schedule in schedules:
        for sailing in directional_schedule.times:
            if sailing.scheduled_departure is None:
                continue
            schedule_by_boat[sailing.vessel_position_num].append(
                DirectionalSailing(
                    departing_terminal_name=directional_schedule.departing_terminal_name,
                    arriving_terminal_name=directional_schedule.arriving_terminal_name,
                    departing_terminal_id=directional_schedule.departing_terminal_id,
                    arriving_terminal_id=directional_schedule.arriving_terminal_id,
                    scheduled_departure=sailing.scheduled_departure,
                    scheduled_arrival=sailing.scheduled_arrival,
                    vessel_name=sailing.vessel_name,
                    vessel_position_num=sailing.vessel_position_num,
                )
            )
    for sailings in schedule_by_boat.values():
        sailings.sort(key=lambda x: as_utc(x.scheduled_departure))

    return schedule_by_boat


# ---------------------------------------------------------------------------
# Delay prediction
# ---------------------------------------------------------------------------

# Turnaround time bounds (minutes) from experiments 27-34
_TURNAROUND_FLOOR = {"sea-bi": 9.3, "ed-king": 14.8}  # p10: fastest 10%
_TURNAROUND_CEILING = {"sea-bi": 22.0, "ed-king": 26.0}  # p75
_CEILING_THRESHOLD = 4  # boats recover from ≤4 min delays
_ETA_FALLBACK_RESERVE_MINUTES = 6


def _inbound_eta_fallback(reported, left, now, route):
    """Reject an extreme ETA even after an observed crossing runs long."""
    if left is None:
        return None
    usual = timedelta(minutes=CROSSING_TIME_MINUTES[route])
    departed = as_utc(left)
    now_clock = as_utc(now)
    expected = max(departed + usual, now_clock)
    if departed <= now_clock and as_utc(reported) > expected + usual:
        fallback = expected + timedelta(minutes=_ETA_FALLBACK_RESERVE_MINUTES)
        return fallback.astimezone(left.tzinfo or PT)
    return None


# Median dock dwell (min) by route: clean daytime sailings, Nov 22-Dec 2 2026
# (n=938 from sailing_events + vessel_snapshots). Used by the chain floor below.
DWELL_MEDIAN_MINUTES = {"sea-bi": 16.4, "ed-king": 20.6}
# Fallback dwell quantiles (min) when the trained dwell model is unavailable.
# p10 reuses the turnaround floors above; p90 from the same Nov 22-Dec 2 sample.
DWELL_P10_MINUTES = dict(_TURNAROUND_FLOOR)
DWELL_P90_MINUTES = {"sea-bi": 23.9, "ed-king": 27.6}


def predict_eta_bounded_delay(
    current_delay_minutes: float,
    eta: datetime,
    scheduled_departure: datetime,
    route_abbrev: str,
    arriving_terminal_name: str = "",
    *,
    arrival_source: Literal["wsdot_eta", "estimated_crossing"] = "wsdot_eta",
) -> EtaBoundedTrace | None:
    """Predict next-sailing delay using ETA + turnaround bounds.

    Floor: earliest departure = ETA + fastest turnaround (p10).
    Ceiling: a long layover can absorb a delay entirely. For larger delays,
    cap the carried delay at ETA + slow turnaround (p75).
    Returns None for unknown routes (caller falls back to flat).
    """
    p10 = _TURNAROUND_FLOOR.get(route_abbrev)
    p75 = _TURNAROUND_CEILING.get(route_abbrev)
    if p10 is None or p75 is None:
        return None

    arrival_clock = as_utc(eta)
    schedule_clock = as_utc(scheduled_departure)

    # Predictions are published in whole minutes. Rounding a minimum down
    # would send riders an estimate earlier than the turnaround model permits.
    floor_delay = max(
        0,
        ceil(
            (arrival_clock + timedelta(minutes=p10) - schedule_clock).total_seconds()
            / 60
        ),
    )
    ceiling_delay = max(
        0,
        floor(
            (arrival_clock + timedelta(minutes=p75) - schedule_clock).total_seconds()
            / 60
        ),
    )
    delay_minutes = round(current_delay_minutes)
    if delay_minutes < floor_delay:
        delay_minutes = floor_delay
        turnaround_used, turnaround_source = p10, "p10_floor"
    elif delay_minutes > ceiling_delay and (
        current_delay_minutes > _CEILING_THRESHOLD or ceiling_delay == 0
    ):
        delay_minutes = max(floor_delay, ceiling_delay)
        turnaround_used, turnaround_source = p75, "p75_ceiling"
    else:
        projected = schedule_clock + timedelta(minutes=delay_minutes)
        turnaround_used = (projected - arrival_clock).total_seconds() / 60
        turnaround_source = (
            "scheduled"
            if arrival_source == "estimated_crossing" and not delay_minutes
            else "observed_delay"
        )

    return EtaBoundedTrace(
        current_delay_minutes=current_delay_minutes,
        predicted_arrival=eta,
        arrival_source=arrival_source,
        arriving_terminal_name=arriving_terminal_name,
        turnaround_minutes=turnaround_used,
        turnaround_source=turnaround_source,
        predicted_departure=add_elapsed(
            scheduled_departure, timedelta(minutes=delay_minutes)
        ),
        delay_minutes=delay_minutes,
    )


def propigate_delays(
    delay: timedelta | None,
    sailings: list[DirectionalSailing],
    vessel_id: int | None = None,
    vessel_name: str | None = None,
    reason: str = "en_route_delay",
) -> list[DirectionalSailing]:
    """Apply flat delay propagation to all sailings."""
    if delay is None:
        return sailings

    delay_minutes = datetime_to_minutes(delay)

    for sailing in sailings:
        sailing.delay_in_minutes = delay_minutes
        sailing.prediction_trace = FlatPropagationTrace(
            reason=reason,
            current_delay_minutes=delay_minutes,
            predicted_departure=(
                add_elapsed(
                    sailing.scheduled_departure, timedelta(minutes=delay_minutes)
                )
                if sailing.scheduled_departure
                else None
            ),
            delay_minutes=delay_minutes,
        )

    return sailings


def _apply_chain_dwell_floor(
    sailings, vessel, route_abbrev, docked_since, now=None, dwell_quantiles=None
):
    """Raise delays via a dwell-chain floor, only while the vessel is still docked.

    Flat propagation copies the vessel's *elapsed* overdue minutes while its current
    sailing has not departed yet, understating its final delay (the delay is still
    growing). In that state only, simulate the remaining chain:

        pred_dep(current) = max(scheduled, docked_since + median_dwell, now)
        pred_dep(next)    = max(scheduled, pred_dep(current) + crossing + median_dwell)

    and take the delay as a floor over flat propagation for the first two sailings.
    En-route vessels are untouched: their flat delay already encodes the actual
    crossing, and backtests show ETA+median-dwell chaining is worse there.
    """
    if not sailings or vessel is None or not vessel.at_dock:
        return sailings
    dwell = DWELL_MEDIAN_MINUTES.get(route_abbrev)
    dwell_p10 = DWELL_P10_MINUTES.get(route_abbrev)
    dwell_p90 = DWELL_P90_MINUTES.get(route_abbrev)
    if dwell_quantiles:
        dwell = dwell_quantiles.get("p50", dwell)
        dwell_p10 = dwell_quantiles.get("p10", dwell_p10)
        dwell_p90 = dwell_quantiles.get("p90", dwell_p90)
    crossing = CROSSING_TIME_MINUTES.get(route_abbrev)
    if (
        dwell is None
        or dwell_p10 is None
        or dwell_p90 is None
        or crossing is None
        or docked_since is None
    ):
        return sailings
    if not vessel.scheduled_departure or not sailings[0].scheduled_departure:
        return sailings
    if sailings[0].scheduled_departure != vessel.scheduled_departure:
        return sailings
    if docked_since.tzinfo is None:
        docked_since = docked_since.replace(tzinfo=PT)
    now = now or current_time()
    pred_dep = max(
        vessel.scheduled_departure, docked_since + timedelta(minutes=dwell), now
    )
    conf_low = max(
        vessel.scheduled_departure, docked_since + timedelta(minutes=dwell_p10), now
    )
    conf_high = max(
        vessel.scheduled_departure,
        docked_since + timedelta(minutes=dwell_p90),
        pred_dep,
    )
    for i, sailing in enumerate(sailings[:2]):
        if not sailing.scheduled_departure or sailing.departed:
            break
        if i > 0:
            pred_dep = max(
                sailing.scheduled_departure,
                pred_dep + timedelta(minutes=crossing + dwell),
            )
            conf_low = max(
                sailing.scheduled_departure,
                conf_low + timedelta(minutes=crossing + dwell_p10),
            )
            conf_high = max(
                sailing.scheduled_departure,
                conf_high + timedelta(minutes=crossing + dwell_p90),
                pred_dep,
            )
        chain_delay = round(
            (pred_dep - sailing.scheduled_departure).total_seconds() / 60
        )
        # The single headline departure stays the p50-based chain estimate; the
        # p10/p90 band is stored alongside for optional display only.
        sailing.departure_confidence_low = conf_low
        sailing.departure_confidence_high = conf_high
        if sailing.delay_in_minutes is None or chain_delay > sailing.delay_in_minutes:
            sailing.delay_in_minutes = chain_delay
            if sailing.prediction_trace is not None:
                sailing.prediction_trace.delay_minutes = chain_delay
                sailing.prediction_trace.current_delay_minutes = chain_delay
                sailing.prediction_trace.predicted_departure = pred_dep
    return sailings


# ---------------------------------------------------------------------------
# Sailing selection & vessel state annotation
# ---------------------------------------------------------------------------


def _predict_return(
    previous, following, route, now, vessel=None, vessel_received_at=None
):
    """Predict the next turn from the preceding trip's departure and crossing."""
    delay = previous.delay_in_minutes or 0
    departure = add_elapsed(previous.scheduled_departure, timedelta(minutes=delay))
    if previous.vessel_at_dock:
        departure = max(departure, now, key=as_utc)
    elif previous.vessel_left_dock:
        departure = previous.vessel_left_dock
    crossing = (
        as_utc(previous.scheduled_arrival) - as_utc(previous.scheduled_departure)
        if previous.scheduled_arrival
        and as_utc(previous.scheduled_arrival) > as_utc(previous.scheduled_departure)
        else timedelta(minutes=CROSSING_TIME_MINUTES[route])
    )
    eta, source = add_elapsed(departure, crossing), "estimated_crossing"
    rejected_wsdot_eta = None

    # Only the actual trip's immediate return can refer to the live vessel.
    live = previous.vessel_at_dock is not None
    if live:
        following.inbound_vessel_name = previous.vessel_name
        following.inbound_vessel_from_terminal = previous.departing_terminal_name
        following.inbound_vessel_at_dock = previous.vessel_at_dock
        if previous.vessel_at_dock:
            following.inbound_vessel_docked_at = (
                previous.vessel_eta
                if previous.vessel_eta and as_utc(previous.vessel_eta) <= as_utc(now)
                else previous.vessel_docked_since
            )
            following.inbound_vessel_scheduled_departure = previous.scheduled_departure
            following.inbound_vessel_delay_minutes = previous.delay_in_minutes
            if route in DWELL_MEDIAN_MINUTES:
                following.inbound_vessel_expected_dwell_minutes = round(
                    DWELL_MEDIAN_MINUTES[route]
                )
            following.inbound_departure_confidence_low = getattr(
                previous, "departure_confidence_low", None
            )
            following.inbound_departure_confidence_high = getattr(
                previous, "departure_confidence_high", None
            )
        else:
            following.inbound_vessel_left_dock = previous.vessel_left_dock
            if (
                previous.vessel_eta
                and as_utc(previous.vessel_eta) >= as_utc(now)
                and as_utc(previous.vessel_eta) > as_utc(departure)
            ):
                fallback = _inbound_eta_fallback(
                    previous.vessel_eta, previous.vessel_left_dock, now, route
                )
                if fallback is None:
                    eta, source = previous.vessel_eta, "wsdot_eta"
                    following.inbound_vessel_eta = eta
                else:
                    eta = fallback
                    rejected_wsdot_eta = as_utc(previous.vessel_eta).astimezone(PT)
                    following.inbound_vessel_eta = None
            else:
                eta = max(eta, now, key=as_utc)

    trace = predict_eta_bounded_delay(
        delay,
        eta,
        following.scheduled_departure,
        route,
        following.departing_terminal_name,
        arrival_source=source,
    )
    if trace:
        trace.rejected_wsdot_eta = rejected_wsdot_eta
        if (
            vessel
            and vessel.timestamp
            and vessel.timestamp.utcoffset() is not None
            and source == "wsdot_eta"
        ):
            ceiling = arrival_ceiling(
                (previous.departing_terminal_id, previous.arriving_terminal_id),
                (vessel.latitude, vessel.longitude),
                vessel.speed,
                vessel.timestamp.timestamp(),
                as_utc(previous.vessel_left_dock).timestamp()
                if previous.vessel_left_dock
                else None,
                as_utc(vessel_received_at).timestamp()
                if vessel_received_at is not None
                else None,
                as_utc(now).timestamp(),
                CROSSING_TIME_MINUTES[route] * 60,
            )
            if ceiling is not None and ceiling < as_utc(eta).timestamp():
                alternate = predict_eta_bounded_delay(
                    delay,
                    datetime.fromtimestamp(ceiling, UTC),
                    following.scheduled_departure,
                    route,
                    arrival_source="estimated_crossing",
                )
                if alternate and alternate.delay_minutes < trace.delay_minutes:
                    trace.position_eta_shadow = PositionEtaShadow(
                        reported_at=vessel.timestamp,
                        arrival=alternate.predicted_arrival,
                        departure=alternate.predicted_departure,
                    )
        following.delay_in_minutes = trace.delay_minutes
        following.prediction_trace = trace
        if live and (
            previous.vessel_at_dock or source == "wsdot_eta" or rejected_wsdot_eta
        ):
            following.inbound_prediction_trace = trace


def _predict_assigned_sailings(sailings, vessel, vessel_received_at=None):
    """Attach telemetry only to its assigned trip and immediate return.

    Subsequent, contiguous trips can inherit a timing constraint. Each trip's
    crossing and scheduled layover determine how much delay survives its turn.
    """
    now = current_time()
    now_clock = as_utc(now)
    current_index = next(
        (
            i
            for i, trip in enumerate(sailings)
            if vessel
            and vessel.in_service
            and vessel.scheduled_departure
            and trip.scheduled_departure
            and as_utc(trip.scheduled_departure) == as_utc(vessel.scheduled_departure)
            and trip.vessel_name == vessel.vessel_name
            and trip.departing_terminal_id == vessel.departing_terminal_id
            and trip.arriving_terminal_id == vessel.arriving_terminal_id
        ),
        None,
    )
    if current_index is None:
        return [
            s
            for s in sailings
            if s.scheduled_departure and as_utc(s.scheduled_departure) > now_clock
        ]

    # The schedule may be reused with updated vessel observations on the next poll.
    trips = [trip.model_copy() for trip in sailings[current_index:]]
    current = trips[0]
    current.live_vessel_id = vessel.vessel_id
    current.departed = not vessel.at_dock
    current.vessel_at_dock = vessel.at_dock
    current.vessel_left_dock = (
        vessel.left_dock
        if current.departed
        and vessel.left_dock
        and as_utc(vessel.left_dock) <= now_clock
        else None
    )
    current.vessel_eta = vessel.eta
    if vessel.at_dock and (not vessel.eta or as_utc(vessel.eta) > now_clock):
        current.vessel_docked_since = get_docked_since(
            vessel.vessel_id, vessel.scheduled_departure.isoformat()
        )
    if vessel.delay is not None:
        current.vessel_delay_minutes = datetime_to_minutes(vessel.delay)
        propigate_delays(
            vessel.delay,
            [current],
            reason="at_dock_delay" if vessel.at_dock else "en_route_delay",
        )
    if vessel.at_dock and vessel.route_name:
        expected = DWELL_MEDIAN_MINUTES.get(vessel.route_name[0])
        if expected is not None:
            current.vessel_expected_dwell_minutes = round(expected)

    route = _route_abbrev_for_terminal(current.departing_terminal_id)
    if route and route in CROSSING_TIME_MINUTES:
        for previous, following in pairwise(trips):
            if previous is not current and not previous.delay_in_minutes:
                break
            if (
                following.vessel_name != vessel.vessel_name
                or previous.arriving_terminal_id != following.departing_terminal_id
                or previous.departing_terminal_id != following.arriving_terminal_id
                or not following.scheduled_departure
                or as_utc(following.scheduled_departure)
                <= as_utc(previous.scheduled_departure)
                or (
                    previous.scheduled_arrival
                    and as_utc(previous.scheduled_arrival)
                    > as_utc(following.scheduled_departure)
                )
                or _delay_service_day(previous.scheduled_departure)
                != _delay_service_day(following.scheduled_departure)
            ):
                break
            _predict_return(
                previous,
                following,
                route,
                now,
                vessel if previous is current else None,
                vessel_received_at,
            )

    if current.departed:
        last_departure = current.vessel_left_dock or current.scheduled_departure
        if (
            not timedelta(0)
            <= now_clock - as_utc(last_departure)
            <= timedelta(minutes=30)
        ):
            return trips[1:]
    return trips


def get_next_sailings_by_boat(
    schedule_by_boat: dict[int, list[DirectionalSailing]],
    route_vessels: list[Vessel],
    *,
    vessel_received_at=None,
) -> dict[int, list[DirectionalSailing]]:
    # A relief handoff can briefly put two active boats in the same position.
    # Feed ordering cannot tell us which one owns the schedule.
    vessels_by_position: dict[int, Vessel | None] = {}
    for candidate in route_vessels:
        if candidate.in_service:
            position = candidate.vessel_position_num
            vessels_by_position[position] = (
                None if position in vessels_by_position else candidate
            )
    result = {}

    for position_num, sailings in schedule_by_boat.items():
        vessel = vessels_by_position.get(position_num)
        next_sailings = _predict_assigned_sailings(sailings, vessel, vessel_received_at)
        # Dwell-chain floor (PR #228): while the vessel is still docked for its
        # current sailing, that sailing's delay is only elapsed overdue time and
        # understates its final delay. Floor it (and the return) with a
        # docked_since + median-dwell chain estimate.
        if vessel and vessel.at_dock and vessel.scheduled_departure and next_sailings:
            route_abbrev = _route_abbrev_for_terminal(vessel.departing_terminal_id)
            docked_since = get_docked_since(
                vessel.vessel_id, vessel.scheduled_departure.isoformat()
            )
            if route_abbrev:
                try:
                    inbound_fullness = get_previous_sailing_fullness(
                        vessel.departing_terminal_id,
                        vessel.scheduled_departure.isoformat(),
                    )
                except Exception:
                    inbound_fullness = None
                try:
                    dwell_quantiles = dwell_predictor.predict(
                        sailing_departure=vessel.scheduled_departure,
                        departing_terminal_id=vessel.departing_terminal_id,
                        arriving_terminal_id=vessel.arriving_terminal_id,
                        route_abbrev=route_abbrev,
                        inbound_fullness=inbound_fullness,
                    )
                except Exception:
                    dwell_quantiles = None
                if dwell_quantiles:
                    # Keep the module-level expected dwell (used for the long-dock
                    # flag) in sync with the trained p50 for this route.
                    DWELL_MEDIAN_MINUTES[route_abbrev] = dwell_quantiles["p50"]
            next_sailings = _apply_chain_dwell_floor(
                next_sailings,
                vessel,
                route_abbrev,
                docked_since,
                dwell_quantiles=dwell_quantiles,
            )

        # Populate debug predictions from sailing traces for this vessel
        if vessel:
            vessel_entry: dict = {
                "vessel_id": vessel.vessel_id,
                "vessel_name": vessel.vessel_name,
                "sailings": [],
            }
            for s in next_sailings:
                if s.prediction_trace is not None:
                    vessel_entry["sailings"].append(
                        {
                            "scheduled_departure": (
                                s.scheduled_departure.isoformat()
                                if s.scheduled_departure
                                else None
                            ),
                            "departing": s.departing_terminal_name,
                            "arriving": s.arriving_terminal_name,
                            "delay": s.delay_in_minutes,
                            "trace": s.prediction_trace.model_dump(),
                        }
                    )
            _last_predictions[vessel.vessel_id] = vessel_entry

        result[position_num] = next_sailings

    return result


def get_directional_schedules(
    next_sailings_by_boat: dict[int, list[DirectionalSailing]],
) -> list[DirectionalSchedule]:
    direction_groups = defaultdict(list)

    # Flatten all sailings from all vessels and group by direction
    for vessel_sailings in next_sailings_by_boat.values():
        for sailing in vessel_sailings:
            direction_meta = (
                sailing.departing_terminal_id,
                sailing.departing_terminal_name,
                sailing.arriving_terminal_id,
                sailing.arriving_terminal_name,
            )
            direction_groups[direction_meta].append(sailing)

    direction_schedules = []
    for direction_meta, sailings in direction_groups.items():
        departing_id, departing_name, arriving_id, arriving_name = direction_meta
        direction_schedules.append(
            DirectionalSchedule(
                departing_terminal_id=departing_id,
                departing_terminal_name=departing_name,
                arriving_terminal_id=arriving_id,
                arriving_terminal_name=arriving_name,
                times=sorted(
                    [sailing.to_route_sailing() for sailing in sailings],
                    key=lambda x: (
                        as_utc(x.scheduled_departure)
                        if x.scheduled_departure
                        else datetime.max.replace(tzinfo=UTC)
                    ),
                ),
            )
        )

    direction_schedules.sort(key=lambda ds: ds.departing_terminal_name)
    return direction_schedules


def get_next_sailings_for_route(
    vessel_positions, route_config, route_schedule=None, *, vessel_received_at=None
) -> list[DirectionalSailing]:
    if route_schedule is None:
        route_schedule = get_schedule_today(route_config["route_id"])
    route_vessels = get_route_vessels(vessel_positions, route_config)
    schedule_by_boat = get_route_schedule_by_boat(route_schedule)
    next_sailings_by_boat = get_next_sailings_by_boat(
        schedule_by_boat, route_vessels, vessel_received_at=vessel_received_at
    )
    directional_sailings = get_directional_schedules(next_sailings_by_boat)
    for direction in directional_sailings:
        logger.info(
            f"Got {len(direction.times)} upcoming sailings for {direction.departing_terminal_name} to {direction.arriving_terminal_name}"
        )
    return directional_sailings


def get_next_sailings(
    vessel_positions: list[Vessel] | None = None,
    schedules_by_route=None,
    *,
    vessel_received_at=None,
) -> list[RouteSchedule]:
    _last_predictions.clear()
    if vessel_positions is None:
        vessel_positions = get_vessels_with_delays()
    all_next_sailings = []
    for route in ROUTES:
        next_sailings = get_next_sailings_for_route(
            vessel_positions,
            route,
            schedules_by_route[route["route_id"]]
            if schedules_by_route is not None
            else None,
            vessel_received_at=vessel_received_at,
        )
        all_next_sailings.append(
            RouteSchedule(
                route_name=[route.get("name")],
                route_id=route.get("route_id"),
                schedules=next_sailings,
            )
        )

    return all_next_sailings
