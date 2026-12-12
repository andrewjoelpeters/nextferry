import logging
import os
from collections import Counter

import requests
from dotenv import load_dotenv

from .replay import get_replay_time, get_scenario_data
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


def get_schedule_today(route_id) -> list[RawDirectionalSchedule]:
    if get_replay_time():
        data = get_scenario_data()["schedules"].get(str(route_id))
    else:
        data = _get_wsdot(f"schedule/rest/scheduletoday/{route_id}/false")
        logger.debug(f"Got Schedule from WSDOT with length {len(data)}")

    if not data:
        return []
    schedule = RawRouteSchedule(**data)
    return schedule.terminal_combos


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
