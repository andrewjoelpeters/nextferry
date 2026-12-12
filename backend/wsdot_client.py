import logging
import os
from collections import Counter
from datetime import timedelta

import requests
from dotenv import load_dotenv

from .replay import PT, current_time, get_replay_time, get_scenario_data
from .serializers import RawDirectionalSchedule, RawRouteSchedule, TerminalSpace, Vessel

logger = logging.getLogger(__name__)

load_dotenv()
APIAccessCode = os.getenv("WSDOT_API_KEY")


WSDOT_TIMEOUT = (3, 8)
WSDOT_ROOT = "https://www.wsdot.wa.gov/ferries/api"


def _get_wsdot(path):
    if not APIAccessCode:
        raise RuntimeError("WSDOT_API_KEY environment variable is not set")

    for attempt in range(2):
        try:
            response = requests.get(
                f"{WSDOT_ROOT}/{path}",
                params={"apiaccesscode": APIAccessCode},
                timeout=WSDOT_TIMEOUT,
            )
        except (requests.Timeout, requests.ConnectionError) as exc:
            if attempt == 0:
                logger.warning("WSDOT %s: %s; retrying", path, type(exc).__name__)
                continue
            raise RuntimeError(f"WSDOT {path}: {type(exc).__name__}") from None
        except requests.RequestException as exc:
            raise RuntimeError(f"WSDOT {path}: {type(exc).__name__}") from None

        if response.ok:
            return response.json()
        if attempt == 0 and response.status_code in (502, 503, 504):
            logger.warning("WSDOT %s: HTTP %d; retrying", path, response.status_code)
            continue
        raise RuntimeError(f"WSDOT {path}: HTTP {response.status_code}")


def get_vessel_positions() -> list[Vessel]:
    if get_replay_time():
        data = get_scenario_data()["vessels"]
    else:
        data = _get_wsdot("vessels/rest/vessellocations")
        logger.info("Successfully got %d vessels from WSDOT API", len(data))

    ids = Counter(str(row.get("VesselID")) for row in data)
    names = Counter(str(row.get("VesselName")) for row in data)
    vessels = [Vessel(**ferry) for ferry in data if ferry.get("InService")]
    for vessel in vessels:
        vessel._unique_fleet_identity = (
            ids[str(vessel.vessel_id)] == names[vessel.vessel_name] == 1
        )
    return vessels


def get_schedule_today(route_id, *, now=None) -> list[RawDirectionalSchedule]:
    local = (now or current_time()).astimezone(PT)
    if get_replay_time():
        data = get_scenario_data()["schedules"].get(str(route_id))
    else:
        data = _get_wsdot(f"schedule/rest/scheduletoday/{route_id}/false")
        logger.debug(f"Got Schedule from WSDOT with length {len(data)}")

    directions = RawRouteSchedule(**data).terminal_combos if data else []
    if local.hour >= 3:
        return directions

    # ScheduleToday can roll at midnight while the previous service day still
    # has operating sailings. Keep both those trips and the morning schedule.
    boundary = local.replace(hour=3, minute=0, second=0, microsecond=0)
    previous_day = (boundary - timedelta(days=1)).date()
    try:
        previous = get_schedule_for_date(route_id, previous_day)
    except (requests.RequestException, RuntimeError, ValueError) as exc:
        logger.warning(
            "Overnight schedule unavailable for route %s (%s)",
            route_id,
            type(exc).__name__,
        )
        return directions

    start = (boundary - timedelta(days=1)).timestamp()
    end = boundary.timestamp()
    by_direction = {
        (d.departing_terminal_id, d.arriving_terminal_id): d for d in directions
    }
    for earlier in previous:
        key = earlier.departing_terminal_id, earlier.arriving_terminal_id
        newer = by_direction.get(key)
        times = newer.times if newer else []
        seen = {
            trip.scheduled_departure.timestamp()
            for trip in times
            if trip.scheduled_departure
            and trip.scheduled_departure.utcoffset() is not None
        }
        candidates = {}
        conflicts = set()
        for trip in earlier.times:
            departure = trip.scheduled_departure
            if departure is None or departure.utcoffset() is None:
                continue
            stamp = departure.timestamp()
            if not start <= stamp < end or stamp in seen:
                continue
            if candidates.setdefault(stamp, trip) != trip:
                conflicts.add(stamp)
        overnight = [
            trip for stamp, trip in candidates.items() if stamp not in conflicts
        ]
        if overnight:
            by_direction[key] = (newer or earlier).model_copy(
                update={"times": overnight + times}
            )
    return list(by_direction.values())


def get_sailing_space():
    if get_replay_time():
        data = get_scenario_data().get("sailing_space", [])
        return [TerminalSpace(**terminal) for terminal in data]

    if not APIAccessCode:
        raise RuntimeError("WSDOT_API_KEY environment variable is not set")

    url = f"{WSDOT_ROOT}/terminals/rest/terminalsailingspace"
    for attempt in range(2):
        try:
            response = requests.get(
                url, params={"apiaccesscode": APIAccessCode}, timeout=WSDOT_TIMEOUT
            )
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, list):
                raise ValueError("Unexpected terminal-space response")
            terminals = [TerminalSpace(**terminal) for terminal in data]
        except requests.HTTPError as exc:
            response = exc.response
            status = response.status_code if response is not None else None
            reason = f"HTTP {status}" if status is not None else "HTTP error"
            if (
                status is None
                or not 500 <= status < 600
                or "Retry-After" in response.headers
            ):
                raise RuntimeError(
                    f"WSF terminal-space poll failed ({reason})"
                ) from None
        except (requests.RequestException, ValueError, TypeError) as exc:
            reason = type(exc).__name__
        else:
            if attempt:
                logger.info("WSF terminal-space poll recovered on retry")
            return terminals
        if not attempt:
            logger.warning("Retrying WSF terminal-space poll (%s)", reason)
    raise RuntimeError(f"WSF terminal-space poll failed ({reason})")


def get_schedule_for_date(route_id, day):
    if get_replay_time():
        data = (
            get_scenario_data()
            .get("dated_schedules", {})
            .get(day.isoformat(), {})
            .get(str(route_id))
        )
    else:
        data = _get_wsdot(f"schedule/rest/schedule/{day.isoformat()}/{route_id}")
    return RawRouteSchedule(**data).terminal_combos if data else []
