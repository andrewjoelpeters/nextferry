from datetime import datetime, timedelta
from typing import Literal, NotRequired, TypedDict

from .database import get_departed_sailing_space
from .replay import PT, current_time
from .serializers import EtaBoundedTrace, RouteSchedule
from .utils import (
    add_elapsed,
    as_utc,
    format_delay_text,
    format_time_until,
    string_format_time,
)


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


def _fmt_duration(minutes: int) -> str:
    if minutes < 60:
        return f"{minutes}m"
    return f"{minutes // 60}h {minutes % 60}m"


def _fmt_confidence_range(low, high) -> str | None:
    """'earliest 3:50 PM – latest 4:20 PM' for optional confidence display."""
    if not low or not high:
        return None

    def fmt(dt):
        return dt.strftime("%I:%M %p").lstrip("0")

    return f"earliest {fmt(low)} – latest {fmt(high)}"


def _docked_minutes(docked_since) -> int | None:
    """Minutes between docked_since and now, or None if unknown/future."""
    docked = _observed(docked_since) if not isinstance(docked_since, str) else None
    if (
        docked is None
        and docked_since is not None
        and not isinstance(docked_since, str)
    ):
        return None
    if docked is None:
        return None
    mins = int((as_utc(current_time()) - as_utc(docked)).total_seconds() / 60)
    return mins if mins >= 0 else None


def _observed(stamp):
    if stamp and stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=PT)
    return stamp if stamp and as_utc(stamp) <= as_utc(current_time()) else None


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
            docked_mins = _docked_minutes(sailing.inbound_vessel_docked_at)
            expected_dwell = getattr(
                sailing, "inbound_vessel_expected_dwell_minutes", None
            )
            if docked_mins is not None:
                dock_time = (
                    f"{dock_time} ({_fmt_duration(docked_mins)} ago)"
                    if dock_time
                    else f"docked {_fmt_duration(docked_mins)}"
                )
            if (
                docked_mins is not None
                and expected_dwell
                and docked_mins > expected_dwell + 10
            ):
                dock_time += (
                    f" — longer than a typical turn (~{expected_dwell}m)"
                    if dock_time
                    else f"Docked {_fmt_duration(docked_mins)} — longer than a typical turn (~{expected_dwell}m)"
                )
            conf_range = _fmt_confidence_range(
                getattr(sailing, "inbound_departure_confidence_low", None),
                getattr(sailing, "inbound_departure_confidence_high", None),
            )
            if conf_range:
                dock_time += (
                    f" · typical range {conf_range}" if dock_time else conf_range
                )
        else:
            dock_time = info.get("docked_at", "")
            if dock_time and (duration := info.get("docked_duration")):
                dock_time += f" ({duration} ago)"
        if dock_time or inbound:
            events.append(_event("Docked", prior_origin, dock_time, "observed"))
        if inbound and sailing.inbound_vessel_scheduled_departure:
            delay = sailing.inbound_vessel_delay_minutes or 0
            stamp = add_elapsed(
                sailing.inbound_vessel_scheduled_departure, timedelta(minutes=delay)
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
            and (not left or as_utc(eta) > as_utc(left))
            and as_utc(eta) >= as_utc(current_time())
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
            and as_utc(sailing.scheduled_arrival) > as_utc(sailing.scheduled_departure)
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
        return string_format_time(dt) if dt else None

    if sailing.vessel_at_dock:
        # Vessel is at dock — boarding/unloading
        result = {"vessel_status": "At dock", "vessel_status_key": "at_dock"}
        expected_dwell = getattr(sailing, "vessel_expected_dwell_minutes", None)
        if expected_dwell:
            result["expected_dwell_minutes"] = expected_dwell
        conf_low = getattr(sailing, "departure_confidence_low", None)
        conf_high = getattr(sailing, "departure_confidence_high", None)
        if conf_low:
            result["departure_confidence_low_dt"] = conf_low
        if conf_high:
            result["departure_confidence_high_dt"] = conf_high
        # Use WSDOT eta (precise arrival time) if available,
        # fall back to DB snapshot docked_since (within 30s accuracy)
        dock_time = _observed(sailing.vessel_eta) or _observed(
            sailing.vessel_docked_since
        )
        minutes_docked = None
        if dock_time:
            result["docked_at"] = fmt_time(dock_time)
            minutes_docked = _docked_minutes(dock_time)
            if minutes_docked is not None:
                result["docked_duration"] = _fmt_duration(minutes_docked)
        delay = (
            sailing.delay_in_minutes
            if sailing.delay_in_minutes
            else sailing.vessel_delay_minutes
        )
        if sailing.scheduled_departure:
            result["departure_time_label"] = "Est." if delay else "Scheduled"
            predicted = None
            if delay:
                predicted = add_elapsed(
                    sailing.scheduled_departure, timedelta(minutes=delay)
                )
                result["predicted_departure"] = fmt_time(predicted)
            # Overdue = docked much longer than a typical turn. The legacy check
            # (now > predicted + 10m) can never fire while delay tracks elapsed
            # overdue time, since predicted departure then equals now.
            if (
                expected_dwell
                and minutes_docked is not None
                and minutes_docked > expected_dwell + 10
            ):
                result["overdue"] = True
                result["minutes_overdue"] = minutes_docked - expected_dwell
            elif predicted is not None and not expected_dwell:
                now = current_time()
                minutes_overdue = int(
                    (as_utc(now) - as_utc(predicted)).total_seconds() / 60
                )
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
    last_report = ""
    if points:
        stamp, count = points[-1]
        last_report = (
            f"Last report · {count} space{'s' if count != 1 else ''} at {clock(stamp)}"
        )
    if state == "cancelled":
        label = "Cancelled"
    elif historical:
        if points:
            label = "Current car space unknown"
            detail = last_report
        elif delayed or row.get("availability") == "withheld":
            label = "Current car space unknown"
    elif state == "filling" and row["fill"]:
        label = "Est. full " + clock(row["fill"])
    elif state == "tight":
        label = "Little room for delay"
    elif state == "space":
        label = "Space likely at departure"
    elif state == "full":
        label = "Reported full"

    if not historical and points:
        detail = f"Reported at {clock(points[-1][0])}"
    chart = None
    if len(points) >= 2:
        chart = {
            "points": points,
            "breaks": row.get("breaks", []),
            "state": state,
            "evidence": row.get("evidence"),
            "fill": row.get("fill"),
            "departure": row.get("departure", row["scheduled"]),
        }
    return {
        "label": label,
        "history": historical,
        "detail": detail,
        "last_report": last_report,
        "chart": chart,
    }


def _departure_estimate(sailing):
    if sailing.scheduled_departure is None:
        return None
    if isinstance(sailing.prediction_trace, EtaBoundedTrace):
        return sailing.prediction_trace.predicted_departure
    return add_elapsed(
        sailing.scheduled_departure, timedelta(minutes=sailing.delay_in_minutes or 0)
    )


def _departure_order(sailing):
    estimate = _departure_estimate(sailing)
    if estimate is None:
        return float("inf")
    return as_utc(estimate).timestamp()


def process_routes_for_display(
    routes_data: list[RouteSchedule],
    space_lookup: dict[tuple[int, int, int, str], dict] | None = None,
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

            departed = [(s, None) for s in schedule.times if s.departed]
            operating, cancellations = [], []
            upcoming = sorted(
                (s for s in schedule.times if not s.departed), key=_departure_order
            )
            for index, sailing in enumerate(upcoming):
                signal = (
                    signals.get(
                        (
                            schedule.departing_terminal_id,
                            schedule.arriving_terminal_id,
                            int(as_utc(sailing.scheduled_departure).timestamp()),
                            sailing.vessel_name,
                        )
                    )
                    if sailing.scheduled_departure
                    else None
                )
                if signal is not None and signal["state"] == "cancelled":
                    # Keep notices the original three-row selection would show.
                    if index < 3:
                        cancellations.append((sailing, signal))
                elif len(operating) < 3:
                    operating.append((sailing, signal))
                if index >= 2 and len(operating) == 3:
                    break

            for sailing, signal in departed + operating + cancellations:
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

                space_outlook = (
                    _space_outlook(signal, (sailing.delay_in_minutes or 0) > 0)
                    if signal
                    else None
                )
                # Look up drive-up capacity
                capacity = None
                if sailing.departed and sailing.scheduled_departure:
                    space_info = get_departed_sailing_space(
                        schedule.departing_terminal_id,
                        sailing.scheduled_departure.isoformat(),
                        arriving_terminal_id=schedule.arriving_terminal_id,
                        vessel_name=sailing.vessel_name,
                        actual_departure=actual_departure,
                    )
                    if space_info:
                        capacity = {
                            "spaces": space_info["drive_up_space_count"],
                            "total": space_info["max_space_count"],
                            "reported_at": string_format_time(
                                datetime.fromtimestamp(space_info["observed"], PT)
                            ),
                        }
                elif signal:
                    if signal["remaining"] is not None:
                        capacity = {
                            "spaces": signal["remaining"],
                            "total": signal.get("capacity"),
                        }
                elif space_lookup and sailing.scheduled_departure:
                    space_info = space_lookup.get(
                        (
                            schedule.departing_terminal_id,
                            schedule.arriving_terminal_id,
                            int(as_utc(sailing.scheduled_departure).timestamp()),
                            sailing.vessel_name,
                        )
                    )
                    if space_info:
                        capacity = {
                            "spaces": space_info["drive_up_space_count"],
                            "total": space_info["max_space_count"],
                        }

                # Build display_time: arrow notation for delays
                scheduled_time_str = (
                    string_format_time(sailing.scheduled_departure)
                    if sailing.scheduled_departure
                    else "N/A"
                )
                estimated_time_str = (
                    string_format_time(estimated_departure)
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
                    "alert_trip": (
                        f"{schedule.departing_terminal_id}-{schedule.arriving_terminal_id}-{int(as_utc(sailing.scheduled_departure).timestamp())}"
                        if sailing.scheduled_departure
                        else None
                    ),
                    "alert_state": (
                        "ended"
                        if cancelled or sailing.departed
                        else "docked"
                        if sailing.vessel_at_dock
                        else "inbound"
                        if inbound_arrival and sailing.inbound_vessel_eta
                        else "waiting"
                    ),
                    "actual_departure": int(actual_departure.timestamp())
                    if sailing.departed and actual_departure and not cancelled
                    else None,
                    "alert_eta": int(as_utc(sailing.inbound_vessel_eta).timestamp())
                    if inbound_arrival and sailing.inbound_vessel_eta
                    else None,
                    "cancelled": cancelled,
                    "capacity": capacity,
                    "space_outlook": space_outlook,
                    "departing_terminal_name": schedule.departing_terminal_name,
                    "scheduled_departure_iso": (
                        (
                            sailing.scheduled_departure
                            if sailing.scheduled_departure.tzinfo is not None
                            else sailing.scheduled_departure.replace(tzinfo=PT)
                        ).isoformat()
                        if sailing.scheduled_departure
                        else ""
                    ),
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
