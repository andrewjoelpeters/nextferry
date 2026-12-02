import logging
import os
from datetime import timedelta

import requests
from dotenv import load_dotenv

from .replay import PT, current_time, get_replay_time, get_scenario_data
from .serializers import RawDirectionalSchedule, RawRouteSchedule, TerminalSpace, Vessel

logger = logging.getLogger(__name__)

load_dotenv()
APIAccessCode = os.getenv("WSDOT_API_KEY")


def get_vessel_positions() -> list[Vessel]:
    if get_replay_time():
        data = get_scenario_data()["vessels"]
    else:
        if not APIAccessCode:
            raise Exception("WSDOT_API_KEY environment variable is not set")

        url = f"https://www.wsdot.wa.gov/ferries/api/vessels/rest/vessellocations?apiaccesscode={APIAccessCode}"

        try:
            response = requests.get(url)

            if not response.ok:
                raise Exception(
                    f"HTTP error! status: {response.status_code}, response: {response.text}, url: {url}"
                )

            data = response.json()
            logger.info(f"Successfully got {len(data)} vessels from WSDOT API")

        except requests.exceptions.RequestException as e:
            raise Exception(f"Request failed: {str(e)}") from e

    return [Vessel(**ferry) for ferry in data if ferry.get("InService")]


def get_schedule_today(route_id, *, now=None) -> list[RawDirectionalSchedule]:
    local = (now or current_time()).astimezone(PT)
    if get_replay_time():
        data = get_scenario_data()["schedules"].get(str(route_id))
    else:
        url = f"https://www.wsdot.wa.gov/ferries/api/schedule/rest/scheduletoday/{route_id}/false?apiaccesscode={APIAccessCode}"
        response = requests.get(url)

        if not response.ok:
            raise Exception(f"HTTP error! status: {response.status_code}")

        data = response.json()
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
    else:
        url = f"https://www.wsdot.wa.gov/ferries/api/terminals/rest/terminalsailingspace?apiaccesscode={APIAccessCode}"
        response = requests.get(url)

        if not response.ok:
            raise Exception(f"HTTP error! status: {response.status_code}")

        data = response.json()

    return [TerminalSpace(**terminal) for terminal in data]


def get_schedule_for_date(route_id, day):
    if get_replay_time():
        data = (
            get_scenario_data()
            .get("dated_schedules", {})
            .get(day.isoformat(), {})
            .get(str(route_id))
        )
    else:
        url = f"https://www.wsdot.wa.gov/ferries/api/schedule/rest/schedule/{day.isoformat()}/{route_id}"
        response = requests.get(url, params={"apiaccesscode": APIAccessCode}, timeout=8)
        if not response.ok:
            raise RuntimeError(
                f"Dated schedule returned HTTP {response.status_code} for {day}"
            )
        data = response.json()
    return RawRouteSchedule(**data).terminal_combos if data else []
