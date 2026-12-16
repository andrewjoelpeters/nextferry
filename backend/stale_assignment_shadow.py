"""Point-in-time evidence that an overdue ferry assignment may be stale."""

from collections import Counter, defaultdict, deque
from typing import NamedTuple

from .config import CROSSING_TIME_MINUTES, TRACKED_DIRECTIONS
from .inbound_position import arrival_ceiling, distance

LOOKBACK = 90 * 60
MIN_OVERDUE = 15 * 60
VERSION = "return-crossing-v1"


class Position(NamedTuple):
    received: float
    source: float | None
    direction: tuple
    scheduled: float | None
    left: float | None
    docked: bool
    coords: tuple
    speed: float | None


def in_terminal(frame, terminal):
    return distance(*frame.coords, terminal) <= 500


def good_position(active, frame):
    return (
        active
        and frame.direction in TRACKED_DIRECTIONS
        and None not in frame.coords
        and frame.source is not None
        and 0 <= frame.received - frame.source <= 180
    )


def return_witness(current, history):
    origin, destination = current.direction
    if (
        not current.docked
        or current.scheduled is None
        or current.received - current.scheduled < MIN_OVERDUE
        or not in_terminal(current, origin)
    ):
        return None
    reverse = destination, origin
    crossing = CROSSING_TIME_MINUTES["sea-bi" if origin in (3, 7) else "ed-king"] * 60
    dock = None
    witness = None
    previous = None
    for frame in history:
        if not current.received - LOOKBACK <= frame.received < current.received:
            continue
        if frame.source >= current.source:
            return None
        if previous and frame.source <= previous.source:
            if frame[1:] != previous[1:]:
                dock = witness = None
            continue
        previous = frame
        if (
            frame.direction != reverse
            or frame.scheduled is None
            or frame.scheduled <= current.scheduled
        ):
            dock = witness = None
            continue
        if frame.docked:
            dock = frame if in_terminal(frame, destination) else None
            witness = None
            continue
        if dock is not None and frame.scheduled != dock.scheduled:
            dock = witness = None
        can_reach_origin = 500 + 18 * (current.source - frame.source) >= distance(
            *frame.coords, origin
        )
        if not can_reach_origin:
            dock = witness = None
            continue
        if (
            dock is not None
            and frame.left is not None
            and dock.received < frame.received
            and current.scheduled < dock.source <= frame.left < frame.source
            and arrival_ceiling(
                reverse,
                frame.coords,
                frame.speed,
                frame.source,
                frame.left,
                frame.received,
                frame.received,
                crossing,
            )
            is not None
        ):
            witness = dock, frame
    return witness


class AssignmentHistory:
    def __init__(self):
        self.frames = defaultdict(deque)

    def observe(self, observations):
        by_vessel = defaultdict(list)
        for vessel_id, vessel, frame in observations:
            by_vessel[vessel_id].append((vessel, frame))
        for vessel_id in self.frames.keys() - by_vessel.keys():
            self.frames.pop(vessel_id)
        for vessel_id, reports in by_vessel.items():
            if len(reports) != 1 or reports[0][1] is None:
                self.frames.pop(vessel_id, None)
                continue
            vessel, frame = reports[0]
            history = self.frames[vessel_id]
            if history and frame.received <= history[-1].received:
                history.clear()
            while history and history[0].received < frame.received - LOOKBACK:
                history.popleft()
            if (
                frame.docked
                and frame.scheduled is not None
                and frame.received - frame.scheduled >= MIN_OVERDUE
                and in_terminal(frame, frame.direction[0])
            ):
                yield (
                    (*frame.direction, frame.scheduled, vessel),
                    frame,
                    return_witness(frame, history),
                )
            history.append(frame)


def stamp(clock):
    return (
        clock.timestamp()
        if clock is not None and clock.utcoffset() is not None
        else None
    )


def vessel_observations(vessels, received):
    names = Counter(v.vessel_name for v in vessels)
    for vessel in vessels:
        frame = Position(
            received,
            stamp(vessel.timestamp),
            (vessel.departing_terminal_id, vessel.arriving_terminal_id),
            stamp(vessel.scheduled_departure),
            stamp(vessel.left_dock),
            vessel.at_dock,
            (vessel.latitude, vessel.longitude),
            vessel.speed,
        )
        valid = names[vessel.vessel_name] == 1 and good_position(
            vessel.in_service, frame
        )
        yield vessel.vessel_id, vessel.vessel_name, frame if valid else None


def record_stale_assignment_flags(conn, history, rows, vessels, received, generated):
    if not received <= generated:
        history.frames.clear()
        return
    candidates = list(history.observe(vessel_observations(vessels, received)))
    observed = int(generated)
    slots = Counter(
        (row["origin"], row["destination"], row["scheduled"]) for row in rows
    )
    published = {
        (row["origin"], row["destination"], row["scheduled"], row["vessel"])
        for row in rows
        if slots[row["origin"], row["destination"], row["scheduled"]] == 1
        and row["observed"] == observed
        and row["departure"] is not None
        and row["state"] != "cancelled"
        and row["availability"] not in ("ambiguous", "reassigned")
    }
    conn.executemany(
        """INSERT INTO stale_assignment_shadow
        (observed,origin,destination,scheduled,vessel,version,generated,fleet_received,
         position_reported,reverse_dock,reverse_underway,reverse_dock_received,
         reverse_underway_received,reverse_scheduled,reverse_left_dock)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            (
                observed,
                *slot,
                VERSION,
                generated,
                received,
                current.source,
                witness[0].source,
                witness[1].source,
                witness[0].received,
                witness[1].received,
                witness[1].scheduled,
                witness[1].left,
            )
            for slot, current, witness in candidates
            if witness is not None
            and slot in published
            and 0 <= generated - current.source <= 180
        ),
    )
