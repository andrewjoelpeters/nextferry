import logging
from datetime import datetime, timedelta
from typing import Literal, NotRequired, TypedDict
from zoneinfo import ZoneInfo

from .config import ROUTES
from .database import get_departed_sailing_space
from .fill_predictor import fill_predictor
from .replay import PT, current_time
from .serializers import EtaBoundedTrace, RouteSchedule
from .utils import format_delay_text, format_time_until, string_format_time

logger = logging.getLogger(__name__)


def _get_route_abbrev(departing_terminal_id: int) -> str:
    """Look up route abbreviation from departing terminal ID."""
    for route in ROUTES:
        if departing_terminal_id in route["terminals"]:
            return route["route_name"]
    return "unknown"


class SailingEvent(TypedDict):
    label: str
    time: str
    kind: Literal["observed", "departure-event", ""]
    source: NotRequired[str]


def _event(action, terminal, time, kind="") -> SailingEvent:
    return {
        "label": f"{action} {terminal}" if terminal else action,
        "time": time,
        "kind": kind,
    }


def _observed(stamp):
    if stamp and stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=PT)
    return stamp if stamp and stamp <= current_time() else None


def _sailing_events(sailing, schedule, info, departure) -> list[SailingEvent]:
    origin, dest = schedule.departing_terminal_name, schedule.arriving_terminal_name
    inbound = sailing.inbound_vessel_name and not sailing.departed
    at_dock = sailing.inbound_vessel_at_dock if inbound else sailing.vessel_at_dock
    left = _observed(
        sailing.inbound_vessel_left_dock if inbound else sailing.vessel_left_dock
    )
    prior_origin = sailing.inbound_vessel_from_terminal if inbound else origin
    events: list[SailingEvent] = []

    if at_dock:
        if inbound:
            docked = _observed(sailing.inbound_vessel_docked_at)
            dock_time = string_format_time(docked) if docked else ""
        else:
            dock_time = info.get("docked_at", "")
            if dock_time and (duration := info.get("docked_duration")):
                dock_time += f" ({duration} ago)"
        if dock_time or inbound:
            events.append(_event("Docked", prior_origin, dock_time, "observed"))
        if inbound and sailing.inbound_vessel_scheduled_departure:
            delay = sailing.inbound_vessel_delay_minutes or 0
            stamp = sailing.inbound_vessel_scheduled_departure + timedelta(
                minutes=delay
            )
            prefix = "Est." if delay else "Scheduled"
            events.append(
                _event("Departs", prior_origin, f"{prefix} {string_format_time(stamp)}")
            )
    elif left or (inbound and at_dock is False):
        text = string_format_time(left) if left else ""
        if left and not inbound and (delay := info.get("departure_delay")):
            text += f" ({delay})"
        events.append(_event("Departed", prior_origin, text, "observed"))

    if inbound or sailing.departed:
        trace = sailing.inbound_prediction_trace if inbound else None
        if isinstance(trace, EtaBoundedTrace):
            eta, source = trace.predicted_arrival, trace.arrival_source
        else:
            eta = sailing.inbound_vessel_eta if inbound else sailing.vessel_eta
            source = "wsdot_eta"
        if eta and eta.tzinfo is None:
            eta = eta.replace(tzinfo=PT)
        # At dock the vessel feed's ETA describes the preceding crossing.
        # An upcoming arrival for a docked vessel must come from its next-leg trace.
        if (
            eta
            and (not at_dock or isinstance(trace, EtaBoundedTrace))
            and (not left or eta > left)
            and eta >= current_time()
        ):
            arrival = _event(
                "Arrives",
                origin if inbound else dest,
                f"Est. {string_format_time(eta)}",
            )
            arrival["source"] = source
            events.append(arrival)

    if not sailing.departed and sailing.scheduled_departure:
        prefix = "Est." if sailing.delay_in_minutes else "Scheduled"
        events.append(
            _event("Departs", origin, f"{prefix} {departure}", "departure-event")
        )
        if (
            not inbound
            and at_dock is None
            and not sailing.delay_in_minutes
            and sailing.scheduled_arrival
            and sailing.scheduled_arrival > sailing.scheduled_departure
        ):
            events.append(
                _event(
                    "Arrives",
                    dest,
                    f"Scheduled {string_format_time(sailing.scheduled_arrival)}",
                )
            )
    return events


def _format_vessel_status(sailing) -> dict:
    """Build display info for the vessel's live status on the current sailing."""
    if sailing.vessel_at_dock is None:
        return {}

    def fmt_time(dt):
        return dt.strftime("%I:%M %p").lstrip("0") if dt else None

    if sailing.vessel_at_dock:
        # Vessel is at dock — boarding/unloading
        result = {"vessel_status": "At dock", "vessel_status_key": "at_dock"}
        # Use WSDOT eta (precise arrival time) if available,
        # fall back to DB snapshot docked_since (within 30s accuracy)
        dock_time = _observed(sailing.vessel_eta) or _observed(
            sailing.vessel_docked_since
        )
        if dock_time:
            result["docked_at"] = fmt_time(dock_time)
            now = current_time()
            if dock_time.tzinfo is None:
                dock_time = dock_time.replace(tzinfo=ZoneInfo("America/Los_Angeles"))
            minutes_docked = int((now - dock_time).total_seconds() / 60)
            if minutes_docked >= 0:
                if minutes_docked < 60:
                    result["docked_duration"] = f"{minutes_docked}m"
                else:
                    hours = minutes_docked // 60
                    mins = minutes_docked % 60
                    result["docked_duration"] = f"{hours}h {mins}m"
        delay = (
            sailing.delay_in_minutes
            if sailing.delay_in_minutes
            else sailing.vessel_delay_minutes
        )
        if sailing.scheduled_departure:
            result["departure_time_label"] = "Est." if delay else "Scheduled"
            if delay:
                predicted = sailing.scheduled_departure + timedelta(minutes=delay)
                result["predicted_departure"] = fmt_time(predicted)
                # Check if vessel is overdue (10+ min past predicted departure)
                now = current_time()
                if predicted.tzinfo is None:
                    predicted = predicted.replace(
                        tzinfo=ZoneInfo("America/Los_Angeles")
                    )
                minutes_overdue = int((now - predicted).total_seconds() / 60)
                if minutes_overdue >= 10:
                    result["overdue"] = True
                    result["minutes_overdue"] = minutes_overdue
            else:
                # No delay info — show scheduled departure as expected time
                result["predicted_departure"] = fmt_time(sailing.scheduled_departure)
        return result
    else:
        # Vessel is en route — crossing toward this terminal
        result = {"vessel_status": "Underway", "vessel_status_key": "en_route"}
        if sailing.vessel_delay_minutes is not None:
            dm = sailing.vessel_delay_minutes
            if dm > 0:
                result["departure_delay"] = f"{dm} min late"
            elif dm < 0:
                result["departure_delay"] = f"{abs(dm)} min early"
            else:
                result["departure_delay"] = "on time"
        return result


def _space_outlook(row, delayed):
    """Keep a reported count, estimate and historical reading distinguishable."""

    def clock(stamp):
        return datetime.fromtimestamp(stamp, PT).strftime("%I:%M %p").lstrip("0")

    state, points = row["state"], row.get("points", [])
    label = ""
    detail = ""
    historical = row["remaining"] is None
    if state == "cancelled":
        label = "Cancelled"
    elif historical:
        if points:
            stamp, count = points[-1]
            label = "Current car space unknown"
            detail = f"Last reported: {count} car space{'s' if count != 1 else ''} at {clock(stamp)}"
        elif delayed or row.get("availability") == "withheld":
            label = "Current car space unknown"
    elif state == "filling" and row["fill"]:
        label = "Est. full " + clock(row["fill"])
    elif state == "space":
        label = "Space likely at departure"
    elif state == "full":
        label = "Reported full"

    if not historical and points:
        stamp, count = points[-1]
        detail = (
            f"WSDOT · {count} car space{'s' if count != 1 else ''} at {clock(stamp)}"
        )
        start, first_count = stamp, count
        breaks = set(row.get("breaks", []))
        for t, n in reversed(points[:-1]):
            if start in breaks or start - t > 420 or stamp - t > 1800:
                break
            start, first_count = t, n
        if first_count != count:
            detail += f" ({first_count} at {clock(start)})"
    chart = None
    if len(points) >= 2:
        chart = {
            "points": points,
            "breaks": row.get("breaks", []),
            "state": state,
            "fill": row.get("fill"),
            "departure": row.get("departure", row["scheduled"]),
        }
    return {"label": label, "history": historical, "detail": detail, "chart": chart}


def _departure_estimate(sailing):
    if sailing.scheduled_departure is None:
        return None
    return sailing.scheduled_departure + timedelta(
        minutes=sailing.delay_in_minutes or 0
    )


def _departure_order(sailing):
    estimate = _departure_estimate(sailing)
    if estimate is None:
        return float("inf")
    return (estimate if estimate.tzinfo else estimate.replace(tzinfo=PT)).timestamp()


def process_routes_for_display(
    routes_data: list[RouteSchedule],
    space_lookup: dict[tuple[int, int, str, str], dict] | None = None,
    outlook=(),
):
    signals = {
        (r["origin"], r["destination"], r["scheduled"], r["vessel"]): r for r in outlook
    }
    processed_routes = []
    for route in routes_data:
        processed_schedules = []

        for schedule in route.schedules:
            processed_sailings = []

            # Show departed sailings + next 3 upcoming
            departed = [s for s in schedule.times if s.departed]
            upcoming = sorted(
                (s for s in schedule.times if not s.departed), key=_departure_order
            )[:3]
            visible_sailings = departed + upcoming

            for sailing in visible_sailings:
                estimated_departure = _departure_estimate(sailing)

                actual_departure = _observed(sailing.vessel_left_dock)
                time_until, base_status = format_time_until(
                    actual_departure if sailing.departed else estimated_departure,
                    departed=sailing.departed,
                )
                if sailing.departed and not actual_departure:
                    time_until, base_status = "Departed", "status-departed"
                elif not sailing.departed and base_status == "status-departed":
                    if sailing.vessel_at_dock:
                        time_until, base_status = "Loading", "status-delayed"
                    else:
                        time_until, base_status = (
                            "Departure unconfirmed",
                            "status-unknown",
                        )

                # Delay info
                delay_text, delay_status = format_delay_text(sailing.delay_in_minutes)

                # Final status prioritizes delay status if there is a delay
                final_status = delay_status if sailing.delay_in_minutes else base_status

                signal = (
                    signals.get(
                        (
                            schedule.departing_terminal_id,
                            schedule.arriving_terminal_id,
                            int(sailing.scheduled_departure.timestamp()),
                            sailing.vessel_name,
                        )
                    )
                    if sailing.scheduled_departure and not sailing.departed
                    else None
                )
                space_outlook = (
                    _space_outlook(signal, (sailing.delay_in_minutes or 0) > 0)
                    if signal
                    else None
                )
                # Look up drive-up capacity
                capacity = None
                if sailing.departed and sailing.scheduled_departure:
                    # For departed sailings, get actual space from DB snapshots
                    departure_iso = sailing.scheduled_departure.isoformat()
                    space_info = get_departed_sailing_space(
                        schedule.departing_terminal_id,
                        departure_iso,
                        arriving_terminal_id=schedule.arriving_terminal_id,
                        vessel_name=sailing.vessel_name,
                    )
                    if space_info and space_info["max_space_count"] > 0:
                        cars_on_board = max(
                            0,
                            min(
                                space_info["max_space_count"],
                                space_info["max_space_count"]
                                - space_info["drive_up_space_count"],
                            ),
                        )
                        pct = max(
                            0,
                            min(
                                100,
                                int(
                                    cars_on_board / space_info["max_space_count"] * 100
                                ),
                            ),
                        )
                        capacity = {
                            "spaces": space_info["drive_up_space_count"],
                            "total": space_info["max_space_count"],
                            "cars_on_board": cars_on_board,
                            "percent": pct,
                        }
                elif signal:
                    count, total = signal["remaining"], signal.get("capacity")
                    if count is not None:
                        capacity = {"spaces": count, "total": total}
                        if total:
                            capacity["percent"] = round(100 * (1 - count / total))
                elif space_lookup and sailing.scheduled_departure:
                    time_key = sailing.scheduled_departure.strftime("%Y-%m-%d %H:%M")
                    space_info = space_lookup.get(
                        (
                            schedule.departing_terminal_id,
                            schedule.arriving_terminal_id,
                            time_key,
                            sailing.vessel_name,
                        )
                    )
                    if space_info and space_info["max_space_count"] > 0:
                        fill_pct = max(
                            0,
                            min(
                                100,
                                int(
                                    (
                                        space_info["max_space_count"]
                                        - space_info["drive_up_space_count"]
                                    )
                                    / space_info["max_space_count"]
                                    * 100
                                ),
                            ),
                        )
                        capacity = {
                            "spaces": space_info["drive_up_space_count"],
                            "total": space_info["max_space_count"],
                            "percent": fill_pct,
                        }

                # Fill risk prediction (skip for departed sailings — show actual data instead)
                fill_risk = None
                if (
                    not sailing.departed
                    and fill_predictor.is_trained
                    and sailing.scheduled_departure
                ):
                    try:
                        fill_risk = fill_predictor.predict(
                            route_abbrev=_get_route_abbrev(
                                schedule.departing_terminal_id
                            ),
                            departing_terminal_id=schedule.departing_terminal_id,
                            day_of_week=sailing.scheduled_departure.weekday(),
                            hour_of_day=sailing.scheduled_departure.hour,
                        )
                    except Exception as e:
                        logger.debug(f"Fill risk prediction failed: {e}")

                # Build display_time: arrow notation for delays
                scheduled_time_str = (
                    sailing.scheduled_departure.strftime("%I:%M %p").lstrip("0")
                    if sailing.scheduled_departure
                    else "N/A"
                )
                estimated_time_str = (
                    estimated_departure.strftime("%I:%M %p").lstrip("0")
                    if estimated_departure
                    else "N/A"
                )
                departed_time_str = (
                    string_format_time(actual_departure) if actual_departure else None
                )
                has_delay = (
                    sailing.delay_in_minutes is not None
                    and sailing.delay_in_minutes != 0
                )
                delay_minutes = sailing.delay_in_minutes or 0
                if has_delay:
                    display_time = f"{scheduled_time_str} → {estimated_time_str}"
                    # HTML version with styled spans for scheduled (faded) vs estimated (bold)
                    display_time_html = (
                        f'<span class="scheduled-part">{scheduled_time_str}</span>'
                        f' <span class="arrow-part">→</span> '
                        f'<span class="estimated-part">Est. {estimated_time_str}</span>'
                    )
                else:
                    display_time = scheduled_time_str
                    display_time_html = scheduled_time_str

                cancelled = signal is not None and signal["state"] == "cancelled"
                vessel_info = {} if cancelled else _format_vessel_status(sailing)
                events = (
                    []
                    if cancelled
                    else _sailing_events(
                        sailing, schedule, vessel_info, estimated_time_str
                    )
                )
                inbound_arrival = next(
                    (
                        event
                        for event in events
                        if event.get("source")
                        and sailing.inbound_vessel_at_dock is False
                    ),
                    None,
                )

                sailing_data = {
                    "time_until": time_until,
                    "scheduled_time": scheduled_time_str,
                    "estimated_departure": estimated_time_str,
                    "departed_display_time": departed_time_str,
                    "display_time": display_time,
                    "display_time_html": display_time_html,
                    "delay_minutes": delay_minutes,
                    "delay_text": delay_text,
                    "vessel_name": sailing.vessel_name,
                    "status_class": final_status,
                    "departed": sailing.departed,
                    "has_delay": has_delay,
                    "vessel_info": vessel_info,
                    "events": events,
                    "inbound_arrival": inbound_arrival,
                    "cancelled": cancelled,
                    "capacity": capacity,
                    "space_outlook": space_outlook,
                    "departing_terminal_name": schedule.departing_terminal_name,
                    "scheduled_departure_iso": (
                        sailing.scheduled_departure.isoformat()
                        if sailing.scheduled_departure
                        else ""
                    ),
                    "fill_risk": fill_risk,
                    "prediction_trace": (
                        sailing.prediction_trace.model_dump()
                        if sailing.prediction_trace
                        else None
                    ),
                }

                processed_sailings.append(sailing_data)

            processed_schedules.append(
                {
                    "departing_terminal_name": schedule.departing_terminal_name,
                    "arriving_terminal_name": schedule.arriving_terminal_name,
                    "departing_terminal_id": schedule.departing_terminal_id,
                    "direction_header": f"{schedule.departing_terminal_name} → {schedule.arriving_terminal_name}",
                    "sailings": processed_sailings,
                }
            )

        # Sort schedules so western terminals (left button) come first,
        # eastern terminals (right button) come second.
        EAST_TERMINALS = {"Seattle", "Edmonds"}
        processed_schedules.sort(
            key=lambda s: s["departing_terminal_name"] in EAST_TERMINALS
        )

        processed_routes.append(
            {
                "route_name": " - ".join(route.route_name),
                "schedules": processed_schedules,
            }
        )

    return processed_routes
