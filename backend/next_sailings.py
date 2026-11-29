import logging
from collections import defaultdict
from datetime import datetime, timedelta
from math import ceil, floor
from typing import Literal
from zoneinfo import ZoneInfo

from backend.config import CROSSING_TIME_MINUTES, ROUTES

from .database import get_docked_since
from .replay import PT, current_time
from .serializers import (
    DirectionalSailing,
    DirectionalSchedule,
    EtaBoundedTrace,
    FlatPropagationTrace,
    RawDirectionalSchedule,
    RouteSchedule,
    Vessel,
    _fmt,
)
from .utils import datetime_to_minutes, minutes_since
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
            _delay_service_day(vessel.scheduled_departure),
            delay,
        )


def get_cached_delay(vessel: Vessel) -> timedelta | None:
    # some vessels don't have routes assigned
    if not vessel.route_name:
        return None

    route = vessel.route_name[0]
    entry = CACHED_DELAYS.get(route, {}).get(vessel.vessel_position_num)
    if entry:
        vessel_id, service_day, delay = entry
        if vessel_id == vessel.vessel_id and service_day == _delay_service_day(
            vessel.scheduled_departure or current_time()
        ):
            return delay
    return None


def get_vessels_with_delays():
    vessel_positions = get_vessel_positions()
    for v in vessel_positions:
        vessel_delay = (
            v.left_dock - v.scheduled_departure
            if v.scheduled_departure and v.left_dock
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

        # If vessel is at dock and past scheduled departure, compute real-time delay
        if v.at_dock and v.scheduled_departure and not v.left_dock:
            now = current_time()
            if v.scheduled_departure.tzinfo is None:
                sched = v.scheduled_departure.replace(
                    tzinfo=ZoneInfo("America/Los_Angeles")
                )
            else:
                sched = v.scheduled_departure
            minutes_past = (now - sched).total_seconds() / 60
            if minutes_past > 0:
                overdue_delay = timedelta(minutes=minutes_past)
                if vessel_delay is None or overdue_delay > vessel_delay:
                    vessel_delay = overdue_delay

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
        sailings.sort(key=lambda x: x.scheduled_departure)

    return schedule_by_boat


# ---------------------------------------------------------------------------
# Delay prediction
# ---------------------------------------------------------------------------

# Turnaround time bounds (minutes) from experiments 27-34
_TURNAROUND_FLOOR = {"sea-bi": 9.3, "ed-king": 14.8}  # p10: fastest 10%
_TURNAROUND_CEILING = {"sea-bi": 22.0, "ed-king": 26.0}  # p75
_CEILING_THRESHOLD = 4  # boats recover from ≤4 min delays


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
    Ceiling (delay > 4 min): cap at ETA + slow turnaround (p75).
    Returns None for unknown routes (caller falls back to flat).
    """
    p10 = _TURNAROUND_FLOOR.get(route_abbrev)
    p75 = _TURNAROUND_CEILING.get(route_abbrev)
    if p10 is None or p75 is None:
        return None

    # Predictions are published in whole minutes. Rounding a minimum down
    # would send riders an estimate earlier than the turnaround model permits.
    floor_delay = max(
        0,
        ceil((eta + timedelta(minutes=p10) - scheduled_departure).total_seconds() / 60),
    )
    ceiling_delay = max(
        0,
        floor(
            (eta + timedelta(minutes=p75) - scheduled_departure).total_seconds() / 60
        ),
    )
    delay_minutes = round(current_delay_minutes)
    if delay_minutes < floor_delay:
        delay_minutes = floor_delay
        turnaround_used, turnaround_source = p10, "p10_floor"
    elif (
        arrival_source == "wsdot_eta"
        and current_delay_minutes > _CEILING_THRESHOLD
        and delay_minutes > ceiling_delay
    ):
        delay_minutes = max(floor_delay, ceiling_delay)
        turnaround_used, turnaround_source = p75, "p75_ceiling"
    else:
        projected = scheduled_departure + timedelta(minutes=delay_minutes)
        turnaround_used = (projected - eta).total_seconds() / 60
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
        predicted_departure=scheduled_departure + timedelta(minutes=delay_minutes),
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
                sailing.scheduled_departure + timedelta(minutes=delay_minutes)
                if sailing.scheduled_departure
                else None
            ),
            delay_minutes=delay_minutes,
        )

    return sailings


# ---------------------------------------------------------------------------
# Sailing selection & vessel state annotation
# ---------------------------------------------------------------------------


def _filter_next_sailings(
    sailings: list[DirectionalSailing],
    vessel: Vessel | None,
) -> list[DirectionalSailing]:
    """Select upcoming sailings based on vessel state.

    - No vessel data or no scheduled departure: all future sailings.
    - At dock: current sailing (by scheduled departure) and later.
    - En route: just-departed sailing (if within 30 min) plus future sailings.
    """
    now = current_time()

    if not vessel or not vessel.scheduled_departure:
        return [s for s in sailings if s.scheduled_departure > now]

    if vessel.at_dock:
        return [
            s for s in sailings if s.scheduled_departure >= vessel.scheduled_departure
        ]

    # En route: include the just-departed sailing so users can see it's in transit
    future = [s for s in sailings if s.scheduled_departure > vessel.scheduled_departure]
    for s in sailings:
        if s.scheduled_departure == vessel.scheduled_departure:
            if minutes_since(s.scheduled_departure) <= 30:
                departed = s.model_copy()
                departed.departed = True
                future.insert(0, departed)
            break

    return future


def _annotate_with_vessel_state(
    sailing: DirectionalSailing,
    vessel: Vessel,
) -> None:
    """Attach live vessel state to the first sailing.

    The live position belongs to the assigned vessel's actual sailing. An
    underway boat cannot supply its outbound ETA to a later sailing from the
    same origin, even if the vessel name and schedule position still match.
    """
    if (
        sailing.vessel_name != vessel.vessel_name
        or sailing.departing_terminal_id != vessel.departing_terminal_id
        or (not vessel.at_dock and not sailing.departed)
    ):
        return

    sailing.vessel_at_dock = vessel.at_dock
    sailing.vessel_left_dock = vessel.left_dock
    sailing.vessel_eta = vessel.eta
    if vessel.at_dock and vessel.eta is None and vessel.scheduled_departure:
        docked_since = get_docked_since(
            vessel.vessel_id, vessel.scheduled_departure.isoformat()
        )
        if docked_since:
            sailing.vessel_docked_since = docked_since
    if vessel.delay:
        sailing.vessel_delay_minutes = datetime_to_minutes(vessel.delay)


# ---------------------------------------------------------------------------
# Core orchestration
# ---------------------------------------------------------------------------


def get_next_sailings_by_boat(
    schedule_by_boat: dict[int, list[DirectionalSailing]], route_vessels: list[Vessel]
) -> dict[int, list[DirectionalSailing]]:
    vessels_by_position = {v.vessel_position_num: v for v in route_vessels}
    result = {}

    for position_num, sailings in schedule_by_boat.items():
        vessel = vessels_by_position.get(position_num)
        next_sailings = _filter_next_sailings(sailings, vessel)

        # Step 1: flat-propagate current delay to all sailings
        next_sailings = propigate_delays(
            vessel.delay if vessel else None,
            next_sailings,
            vessel_id=vessel.vessel_id if vessel else None,
            vessel_name=vessel.vessel_name if vessel else None,
            reason="at_dock_delay" if vessel and vessel.at_dock else "en_route_delay",
        )

        # Annotate first sailing with live vessel state
        if next_sailings and vessel:
            _annotate_with_vessel_state(next_sailings[0], vessel)

        upcoming = next((s for s in next_sailings if not s.departed), None)

        # Annotate the first opposite-direction sailing with info about the
        # immediately preceding sailing (the vessel heading toward that terminal).
        # Works for both at-dock (waiting to depart) and en-route (crossing).
        if vessel:
            # Find the vessel's own first sailing to get its predicted delay
            vessel_first_delay = None
            if next_sailings and next_sailings[0].delay_in_minutes is not None:
                first = next_sailings[0]
                if first.departing_terminal_id == vessel.departing_terminal_id:
                    vessel_first_delay = first.delay_in_minutes

            for s in next_sailings:
                if (
                    not s.departed
                    and s.vessel_name == vessel.vessel_name
                    and s.departing_terminal_id == vessel.arriving_terminal_id
                    and s.arriving_terminal_id == vessel.departing_terminal_id
                    and (vessel.at_dock or s is upcoming)
                ):
                    s.inbound_vessel_name = vessel.vessel_name
                    s.inbound_vessel_at_dock = vessel.at_dock
                    s.inbound_vessel_from_terminal = vessel.departing_terminal_name
                    if vessel.at_dock:
                        docked_at = vessel.eta or next_sailings[0].vessel_docked_since
                        if docked_at and docked_at <= current_time():
                            s.inbound_vessel_docked_at = docked_at
                        s.inbound_vessel_scheduled_departure = (
                            vessel.scheduled_departure
                        )
                        s.inbound_vessel_delay_minutes = vessel_first_delay
                        # Build an EtaBoundedTrace for the inbound vessel's estimated
                        # arrival (vessel still at dock — no WSDOT ETA yet).
                        route_abbrev = _route_abbrev_for_terminal(
                            vessel.departing_terminal_id
                        )
                        crossing = (
                            CROSSING_TIME_MINUTES.get(route_abbrev)
                            if route_abbrev
                            else None
                        )
                        if (
                            crossing
                            and route_abbrev
                            and vessel.scheduled_departure
                            and s.scheduled_departure
                        ):
                            inbound_dep = vessel.scheduled_departure + timedelta(
                                minutes=vessel_first_delay or 0
                            )
                            carried_delay = s.delay_in_minutes or 0
                            trace = predict_eta_bounded_delay(
                                carried_delay,
                                inbound_dep + timedelta(minutes=crossing),
                                s.scheduled_departure,
                                route_abbrev,
                                s.departing_terminal_name,
                                arrival_source="estimated_crossing",
                            )
                            s.inbound_prediction_trace = trace
                            if trace and trace.delay_minutes != carried_delay:
                                s.delay_in_minutes = trace.delay_minutes
                                s.prediction_trace = trace
                    else:
                        s.inbound_vessel_left_dock = vessel.left_dock
                        if vessel.eta and (
                            not vessel.left_dock or vessel.eta >= vessel.left_dock
                        ):
                            s.inbound_vessel_eta = vessel.eta
                            route_abbrev = _route_abbrev_for_terminal(
                                s.departing_terminal_id
                            )
                            flat_delay = s.delay_in_minutes or 0
                            if route_abbrev and s.scheduled_departure:
                                trace = predict_eta_bounded_delay(
                                    flat_delay,
                                    vessel.eta,
                                    s.scheduled_departure,
                                    route_abbrev,
                                    s.departing_terminal_name,
                                )
                                if trace:
                                    s.inbound_prediction_trace = trace
                                    # Enforce the minimum dwell; keep earlier recovery as advisory.
                                    if trace.delay_minutes > flat_delay:
                                        s.delay_in_minutes = trace.delay_minutes
                                        s.prediction_trace = trace
                                    elif trace.delay_minutes < flat_delay:
                                        s.wsdot_note = (
                                            f"WSDOT ETA suggests departure at {_fmt(trace.predicted_departure)} "
                                            f"(+{trace.delay_minutes} min), but observed delay suggests "
                                            f"{flat_delay} min delay."
                                        )
                    break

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
                    key=lambda x: x.scheduled_departure,
                ),
            )
        )

    direction_schedules.sort(key=lambda ds: ds.departing_terminal_name)
    return direction_schedules


def get_next_sailings_for_route(
    vessel_positions, route_config, route_schedule=None
) -> list[DirectionalSailing]:
    if route_schedule is None:
        route_schedule = get_schedule_today(route_config["route_id"])
    route_vessels = get_route_vessels(vessel_positions, route_config)
    schedule_by_boat = get_route_schedule_by_boat(route_schedule)
    next_sailings_by_boat = get_next_sailings_by_boat(schedule_by_boat, route_vessels)
    directional_sailings = get_directional_schedules(next_sailings_by_boat)
    for direction in directional_sailings:
        logger.info(
            f"Got {len(direction.times)} upcoming sailings for {direction.departing_terminal_name} to {direction.arriving_terminal_name}"
        )
    return directional_sailings


def get_next_sailings(
    vessel_positions: list[Vessel] | None = None,
    schedules_by_route=None,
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
        )
        all_next_sailings.append(
            RouteSchedule(
                route_name=[route.get("name")],
                route_id=route.get("route_id"),
                schedules=next_sailings,
            )
        )

    return all_next_sailings
