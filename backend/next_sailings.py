import logging
from collections import defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from backend.config import CROSSING_TIME_MINUTES, ROUTES

from .database import get_docked_since, get_previous_sailing_fullness
from .dwell_predictor import dwell_predictor
from .replay import current_time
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


def update_cached_delay(vessel: Vessel, delay: timedelta):
    for route in vessel.route_name:
        if route not in CACHED_DELAYS:
            CACHED_DELAYS[route] = {}
        CACHED_DELAYS[route][vessel.vessel_position_num] = delay


def get_cached_delay(vessel: Vessel) -> timedelta | None:
    # some vessels don't have routes assigned
    if not vessel.route_name:
        return None

    route = vessel.route_name[0]
    if route in CACHED_DELAYS:
        return CACHED_DELAYS[route].get(vessel.vessel_position_num, None)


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

    eta_floor = max(
        0.0,
        (eta + timedelta(minutes=p10) - scheduled_departure).total_seconds() / 60,
    )
    if current_delay_minutes > _CEILING_THRESHOLD:
        eta_ceiling = max(
            0.0,
            (eta + timedelta(minutes=p75) - scheduled_departure).total_seconds() / 60,
        )
        delay_minutes = round(max(eta_floor, min(current_delay_minutes, eta_ceiling)))
        turnaround_used = p75
        turnaround_source = "p75_ceiling"
    else:
        delay_minutes = round(max(current_delay_minutes, eta_floor))
        turnaround_used = p10
        turnaround_source = "p10_floor"

    return EtaBoundedTrace(
        current_delay_minutes=current_delay_minutes,
        predicted_arrival=eta,
        arrival_source="wsdot_eta",
        arriving_terminal_name=arriving_terminal_name,
        turnaround_minutes=turnaround_used,
        turnaround_source=turnaround_source,
        predicted_departure=eta + timedelta(minutes=turnaround_used),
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
        docked_since = docked_since.replace(tzinfo=ZoneInfo("America/Los_Angeles"))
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

    Only annotates if the vessel's direction matches this sailing's direction.
    At-dock vessels always match; en-route vessels must be heading toward this
    sailing's departing terminal (guards against the WSDOT null-field edge case
    where a vessel reports no direction data).

    Additionally, an en-route vessel with no timing evidence (LeftDock and ETA
    both null) is skipped unless the sailing is already flagged as departed.
    Without timing data we cannot confirm the vessel is on *this specific*
    sailing — it may be on an earlier untracked trip, which would cause a future
    scheduled sailing to be incorrectly displayed as "en route".
    """
    direction_matches = (
        vessel.at_dock or sailing.departing_terminal_id == vessel.departing_terminal_id
    )
    if not direction_matches:
        return

    if (
        not vessel.at_dock
        and not sailing.departed
        and vessel.left_dock is None
        and vessel.eta is None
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
    if vessel.at_dock and vessel.route_name:
        expected = DWELL_MEDIAN_MINUTES.get(vessel.route_name[0])
        if expected is not None:
            sailing.vessel_expected_dwell_minutes = round(expected)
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

        # Step 1b: while the vessel is still docked for its current sailing, its
        # flat delay is only the elapsed overdue time and understates the final
        # delay. Floor the first two sailings with a dwell-chain estimate.
        dwell_quantiles = None
        if vessel and vessel.at_dock and vessel.scheduled_departure:
            route_abbrev = vessel.route_name[0] if vessel.route_name else None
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

        # Annotate first sailing with live vessel state
        if next_sailings and vessel:
            _annotate_with_vessel_state(next_sailings[0], vessel)

        # Step 2: WSDOT ETA note for first opposite-terminal sailing
        # Flat propagation is always the default. When WSDOT ETA would predict
        # an earlier departure than flat propagation, surface it as a note
        # rather than overriding the prediction.
        if vessel and not vessel.at_dock and vessel.eta and vessel.delay is not None:
            delay_minutes = datetime_to_minutes(vessel.delay)
            for s in next_sailings:
                if (
                    not s.departed
                    and s.departing_terminal_id != vessel.departing_terminal_id
                    and s.scheduled_departure
                    and s.scheduled_departure >= vessel.eta
                ):
                    route_abbrev = _route_abbrev_for_terminal(s.departing_terminal_id)
                    if route_abbrev:
                        eta_trace = predict_eta_bounded_delay(
                            delay_minutes,
                            vessel.eta,
                            s.scheduled_departure,
                            route_abbrev,
                            arriving_terminal_name=s.departing_terminal_name,
                        )
                        if eta_trace is not None:
                            if eta_trace.delay_minutes < s.delay_in_minutes:
                                s.wsdot_note = (
                                    f"WSDOT expects departure at "
                                    f"{_fmt(eta_trace.predicted_departure)} "
                                    f"(+{eta_trace.delay_minutes} min), "
                                    f"but observed delay suggests "
                                    f"{s.delay_in_minutes} min delay."
                                )
                            s.inbound_prediction_trace = eta_trace
                    break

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
                    and s.departing_terminal_id != vessel.departing_terminal_id
                ):
                    s.inbound_vessel_name = vessel.vessel_name
                    s.inbound_vessel_at_dock = vessel.at_dock
                    s.inbound_vessel_from_terminal = vessel.departing_terminal_name
                    if vessel.at_dock:
                        s.inbound_vessel_scheduled_departure = (
                            vessel.scheduled_departure
                        )
                        s.inbound_vessel_delay_minutes = vessel_first_delay
                        if vessel.scheduled_departure:
                            s.inbound_vessel_docked_since = get_docked_since(
                                vessel.vessel_id, vessel.scheduled_departure.isoformat()
                            )
                        # Build an EtaBoundedTrace for the inbound vessel's estimated
                        # arrival (vessel still at dock — no WSDOT ETA yet).
                        route_abbrev = _route_abbrev_for_terminal(
                            vessel.departing_terminal_id
                        )
                        if route_abbrev and route_abbrev in DWELL_MEDIAN_MINUTES:
                            s.inbound_vessel_expected_dwell_minutes = round(
                                DWELL_MEDIAN_MINUTES[route_abbrev]
                            )
                        # Confidence band for the inbound vessel's current sailing:
                        # copy from its own first sailing when the chain floor set it.
                        if (
                            next_sailings
                            and next_sailings[0].departing_terminal_id
                            == vessel.departing_terminal_id
                        ):
                            s.inbound_departure_confidence_low = getattr(
                                next_sailings[0], "departure_confidence_low", None
                            )
                            s.inbound_departure_confidence_high = getattr(
                                next_sailings[0], "departure_confidence_high", None
                            )
                        crossing = (
                            CROSSING_TIME_MINUTES.get(route_abbrev)
                            if route_abbrev
                            else None
                        )
                        p10 = (
                            _TURNAROUND_FLOOR.get(route_abbrev)
                            if route_abbrev
                            else None
                        )
                        if crossing and p10 and vessel.scheduled_departure:
                            inbound_dep = vessel.scheduled_departure + timedelta(
                                minutes=vessel_first_delay
                                if vessel_first_delay is not None
                                else 0
                            )
                            est_arrival = inbound_dep + timedelta(minutes=crossing)
                            s.inbound_prediction_trace = EtaBoundedTrace(
                                current_delay_minutes=vessel_first_delay or 0,
                                predicted_arrival=est_arrival,
                                arrival_source="estimated_crossing",
                                arriving_terminal_name=s.departing_terminal_name,
                                turnaround_minutes=p10,
                                turnaround_source="p10_floor",
                                predicted_departure=est_arrival
                                + timedelta(minutes=p10),
                                delay_minutes=s.delay_in_minutes or 0,
                            )
                    else:
                        s.inbound_vessel_left_dock = vessel.left_dock
                        s.inbound_vessel_eta = vessel.eta
                        # inbound_prediction_trace was set in Step 2 above
                        # (the ETA-bounded trace computed for the WSDOT note)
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
    vessel_positions, route_config
) -> list[DirectionalSailing]:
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


def get_next_sailings() -> list[RouteSchedule]:
    _last_predictions.clear()
    vessel_positions = get_vessels_with_delays()
    all_next_sailings = []
    for route in ROUTES:
        next_sailings = get_next_sailings_for_route(vessel_positions, route)
        all_next_sailings.append(
            RouteSchedule(
                route_name=[route.get("name")],
                route_id=route.get("route_id"),
                schedules=next_sailings,
            )
        )

    return all_next_sailings
