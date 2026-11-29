"""Dated WSDOT timetables for the two tracked routes."""

from datetime import timedelta

from .config import ROUTES
from .replay import PT, current_time
from .wsdot_client import get_schedule_for_date


def timetable_rows(schedules):
    return [
        {
            "origin": direction.departing_terminal_id,
            "destination": direction.arriving_terminal_id,
            "scheduled": int(sailing.scheduled_departure.timestamp()),
            "vessel": sailing.vessel_name,
        }
        for directions in schedules
        for direction in directions
        for sailing in direction.times
        if sailing.scheduled_departure
    ]


def build_week():
    today = (current_time().astimezone(PT) - timedelta(hours=3)).date()
    days = {}
    for offset in range(7):
        day = today + timedelta(days=offset)
        days[day.isoformat()] = timetable_rows(
            get_schedule_for_date(route["route_id"], day) for route in ROUTES
        )
    return {"days": days}
