"""Join WSDOT space reports to the scheduled departure, never its delayed ETA."""

import logging

from .serializers import TerminalSpace
from .utils import as_utc
from .wsdot_client import get_sailing_space

logger = logging.getLogger(__name__)

SpaceLookup = dict[tuple[int, int, int, str], dict]


def space_reports(terminals):
    """None marks conflicting observations for the same direction and instant."""
    reports = {}
    signatures = {}
    for terminal in terminals:
        for boat in terminal.departing_spaces:
            if not boat.departure:
                continue
            for arrival in boat.space_for_arrival_terminals:
                key = (
                    terminal.terminal_id,
                    arrival.terminal_id,
                    int(as_utc(boat.departure).timestamp()),
                )
                signature = (
                    boat.vessel_name,
                    boat.vessel_id,
                    boat.is_cancelled,
                    arrival.display_drive_up_space,
                    arrival.max_space_count,
                    arrival.drive_up_space_count,
                )
                if key not in signatures:
                    signatures[key] = signature
                    reports[key] = (terminal, boat, arrival)
                elif signatures[key] != signature:
                    reports[key] = None
    return reports


def reported_count(boat, arrival):
    count = arrival.drive_up_space_count
    if (
        not boat.is_cancelled
        and arrival.display_drive_up_space
        and count is not None
        and 0 <= count <= arrival.max_space_count
        and arrival.max_space_count > 0
    ):
        return count
    return None


def build_sailing_space_lookup(terminals: list[TerminalSpace]) -> SpaceLookup:
    lookup = {}
    for slot, report in space_reports(terminals).items():
        if report:
            _, boat, arrival = report
            count = reported_count(boat, arrival)
            if count is not None:
                lookup[(*slot, boat.vessel_name)] = {
                    "drive_up_space_count": count,
                    "max_space_count": arrival.max_space_count,
                }
    return lookup


def get_sailing_space_lookup() -> SpaceLookup:
    try:
        return build_sailing_space_lookup(get_sailing_space())
    except Exception as e:
        logger.warning(f"Failed to fetch sailing space: {e}")
        return {}
