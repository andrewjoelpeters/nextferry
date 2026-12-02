"""Compare the current dock estimate with the ferry's preceding crossing."""

import json
from collections import Counter
from math import ceil

from .config import CROSSING_TIME_MINUTES, TRACKED_DIRECTIONS
from .departure_positions import _epoch
from .inbound_position import arrival_ceiling, distance
from .next_sailings import _TURNAROUND_FLOOR, _route_abbrev_for_terminal

VERSION = "dock-arrival-floor-v1"


def inbound_floor(previous, current, before, now, route):
    origin, destination = current.departing_terminal_id, current.arriving_terminal_id
    inbound_clock, dock_clock = _epoch(previous.timestamp), _epoch(current.timestamp)
    scheduled = _epoch(current.scheduled_departure)
    if (
        not current.at_dock
        or previous.at_dock
        or previous.vessel_name != current.vessel_name
        or (previous.departing_terminal_id, previous.arriving_terminal_id)
        != (destination, origin)
        or route not in previous.route_name
        or route not in current.route_name
        or scheduled is None
        or not scheduled.is_integer()
        or scheduled > now
        or _epoch(previous.scheduled_departure) is None
        or inbound_clock is None
        or dock_clock is None
        or not 0 <= now - dock_clock <= 180
        or dock_clock <= inbound_clock
        or not 0 < now - before <= 360
    ):
        return None
    inbound = previous.latitude, previous.longitude
    dock = current.latitude, current.longitude
    if (
        None in dock
        or distance(*dock, origin) > 500
        or arrival_ceiling(
            (destination, origin),
            inbound,
            previous.speed,
            inbound_clock,
            _epoch(previous.left_dock),
            before,
            before,
            CROSSING_TIME_MINUTES[route] * 60,
        )
        is None
    ):
        return None
    outside = distance(*inbound, origin) - 500
    if outside <= 0:
        return None
    earliest = inbound_clock + outside / 18
    if earliest > dock_clock:
        return None
    return earliest


class DockArrivalShadow:
    def __init__(self):
        self.reset()

    def reset(self):
        self.previous = {}
        self.received = None
        self.witnesses = {}
        self.active = {}

    def observe(self, vessels, received):
        previous, before = self.previous, self.received
        self.previous = {
            v.vessel_id: v for v in vessels if v.in_service and v._unique_fleet_identity
        }
        self.received = received
        self.witnesses = {}
        self.active = {}
        if before is None:
            return
        for vessel_id, current in self.previous.items():
            direction = current.departing_terminal_id, current.arriving_terminal_id
            route = _route_abbrev_for_terminal(direction[0])
            inbound = previous.get(vessel_id)
            if direction not in TRACKED_DIRECTIONS or route is None or inbound is None:
                continue
            floor = inbound_floor(inbound, current, before, received, route)
            if floor is None:
                continue
            slot = *direction, int(current.scheduled_departure.timestamp())
            self.witnesses[*slot, current.vessel_name, vessel_id] = (
                route,
                floor,
                before,
                inbound.timestamp.timestamp(),
                current.timestamp.timestamp(),
            )

    def select(self, routes):
        if self.witnesses:
            self.active = {
                (
                    schedule.departing_terminal_id,
                    schedule.arriving_terminal_id,
                    int(sailing.scheduled_departure.timestamp()),
                    sailing.vessel_name,
                ): sailing.live_vessel_id
                for route in routes
                for schedule in route.schedules
                for sailing in schedule.times
                if sailing.vessel_at_dock and sailing.scheduled_departure
            }

    def valid_generation(self, generated):
        if self.received is None:
            return False
        if generated < self.received:
            self.reset()
            return False
        return generated - self.received <= 180

    def record(self, conn, outlook, generated):
        observed = outlook["now"]
        if not self.valid_generation(generated) or int(generated) != observed:
            return
        rows = outlook["sailings"]
        slots = Counter((r["origin"], r["destination"], r["scheduled"]) for r in rows)
        comparisons = []
        for row in rows:
            slot = row["origin"], row["destination"], row["scheduled"]
            key = *slot, row["vessel"]
            vessel_id = self.active.get(key)
            witness = self.witnesses.get((*key, vessel_id))
            if (
                witness is None
                or slots[slot] != 1
                or row["observed"] != observed
                or row["state"] == "cancelled"
                or row["availability"] in ("ambiguous", "reassigned")
            ):
                continue
            route, floor, before, inbound_clock, dock_clock = witness
            ready = floor + _TURNAROUND_FLOOR[route] * 60
            baseline = row["departure"]
            candidate = slot[2] + ceil((ready - slot[2]) / 60) * 60
            if (
                generated - dock_clock > 180
                or ready <= generated
                or baseline is None
                or candidate <= baseline
            ):
                continue
            comparisons.append(
                {
                    "slot": slot,
                    "vessel": row["vessel"],
                    "vessel_id": vessel_id,
                    "baseline": baseline,
                    "candidate": candidate,
                    "arrival_floor": floor,
                    "inbound_received": before,
                    "inbound_reported": inbound_clock,
                    "dock_reported": dock_clock,
                    "version": VERSION,
                }
            )
        conn.execute(
            "INSERT INTO dock_arrival_shadow VALUES (?, ?, ?, ?)",
            (
                observed,
                generated,
                self.received,
                json.dumps(comparisons, separators=(",", ":")),
            ),
        )
        conn.execute("""
            DELETE FROM dock_arrival_shadow
            WHERE observed < (
                SELECT MIN(observed) FROM drive_on_replays WHERE artifact='outlook'
            )
        """)
