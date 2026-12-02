"""Dated WSDOT timetables for the two tracked routes."""

import logging
from datetime import datetime, time, timedelta

from .config import ROUTES
from .drive_on import read_replay_artifact
from .replay import PT, current_time
from .utils import as_utc
from .wsdot_client import get_schedule_for_date


def timetable_rows(schedules):
    return [
        {
            "origin": direction.departing_terminal_id,
            "destination": direction.arriving_terminal_id,
            "scheduled": int(as_utc(sailing.scheduled_departure).timestamp()),
            **(
                {
                    "scheduled_arrival": int(
                        as_utc(sailing.scheduled_arrival).timestamp()
                    )
                }
                if sailing.scheduled_arrival
                and as_utc(sailing.scheduled_arrival)
                > as_utc(sailing.scheduled_departure)
                else {}
            ),
            "vessel": sailing.vessel_name,
        }
        for directions in schedules
        for direction in directions
        for sailing in direction.times
        if sailing.scheduled_departure
    ]


def yesterday_rows(day, conn):
    start = datetime.combine(day, time(3), PT)
    end = start + timedelta(days=1)
    archived = (
        read_replay_artifact(conn, "timetable", int(end.timestamp()) - 1)
        if conn
        else None
    )
    rows = (archived or {}).get("days", {}).get(day.isoformat())
    if rows is None:
        rows = []
        for route in ROUTES:
            try:
                rows.extend(
                    timetable_rows([get_schedule_for_date(route["route_id"], day)])
                )
            except (OSError, RuntimeError):
                logging.getLogger(__name__).warning(
                    "No dated schedule available for route %s on %s",
                    route["route_id"],
                    day,
                )
    if rows and conn:
        events = {
            (a, b, int(datetime.fromisoformat(scheduled).timestamp()), vessel): int(
                datetime.fromisoformat(actual).timestamp()
            )
            for a, b, scheduled, vessel, actual in conn.execute(
                """SELECT departing_terminal_id, arriving_terminal_id, scheduled_departure,
                          vessel_name, actual_departure FROM sailing_events
                   WHERE scheduled_departure >= ? AND scheduled_departure < ?""",
                (start.isoformat(), end.isoformat()),
            )
        }
        for row in rows:
            actual = events.get(
                (row["origin"], row["destination"], row["scheduled"], row["vessel"])
            )
            if actual is not None:
                row["actual_departure"] = actual
    return rows


def build_week(conn=None):
    today = (current_time().astimezone(PT) - timedelta(hours=3)).date()
    yesterday = today - timedelta(days=1)
    days = {yesterday.isoformat(): yesterday_rows(yesterday, conn)}
    for offset in range(7):
        day = today + timedelta(days=offset)
        days[day.isoformat()] = timetable_rows(
            get_schedule_for_date(route["route_id"], day) for route in ROUTES
        )
    return {"days": days}
