"""Drive-on outlook from timestamped WSDOT counts. Times are epoch seconds."""

import json
import zlib
from datetime import datetime, timedelta
from statistics import median

from .replay import PT

VERSION = "recent-slope-v2"


def forecast(points, now, departure):
    """Extrapolate recent depletion only across a contiguous loading window."""
    if not points or now - points[-1][0] > 180:
        return "unknown", None
    if points[-1][1] == 0:
        return "full", None
    window = []
    for t, remaining in reversed(points):
        if now - t > 1800 or (window and window[-1][0] - t > 420):
            break
        if window and remaining < window[-1][1]:  # upward count revision
            break
        window.append((t, remaining))
    window.reverse()
    if len(window) < 3 or window[-1][0] - window[0][0] < 300 or departure <= now:
        return "unknown", None
    slopes = [
        (a - b) / (u - t)
        for i, (t, a) in enumerate(window)
        for u, b in window[i + 1 :]
        if u > t
    ]
    rate = median(slopes)
    if rate > 0:
        fill = round(window[-1][0] + window[-1][1] / rate)
        if fill <= departure:
            return "filling", max(now, fill)
    return ("space" if departure - now <= 15 * 60 else "unknown"), None


def observation_segments(readings, capacity):
    points, breaks, segment = [], [], 0
    for stamp, remaining, deck in readings:
        if remaining is None or deck != capacity:
            segment = len(points)
            continue
        if segment and len(points) == segment:
            breaks.append(stamp)
        points.append((stamp, remaining))
    return points, breaks, segment


def build_outlook(conn, routes, terminals, now):
    current = {}
    for terminal in terminals:
        for boat in terminal.departing_spaces:
            if not boat.departure:
                continue
            for arrival in boat.space_for_arrival_terminals:
                key = (
                    terminal.terminal_id,
                    arrival.terminal_id,
                    int(boat.departure.timestamp()),
                    boat.vessel_name,
                )
                allowed = (
                    arrival.display_drive_up_space
                    and 0 <= arrival.drive_up_space_count <= arrival.max_space_count
                    and arrival.max_space_count > 0
                )
                availability = "reported" if allowed else "withheld"
                current[key] = (
                    arrival.drive_up_space_count if allowed else None,
                    arrival.max_space_count,
                    boat.is_cancelled,
                    availability,
                )

    result = []
    for route in routes:
        for direction in route.schedules:
            for sailing in direction.times:
                if not sailing.scheduled_departure or sailing.departed:
                    continue
                dep = int(sailing.scheduled_departure.timestamp())
                key = (
                    direction.departing_terminal_id,
                    direction.arriving_terminal_id,
                    dep,
                    sailing.vessel_name,
                )
                predicted = dep + 60 * (sailing.delay_in_minutes or 0)
                count, capacity, cancelled, availability = current.get(
                    key, (None, None, False, "missing")
                )
                if dep > now + 3 * 3600:
                    continue
                previous = conn.execute(
                    """
                    SELECT observed, remaining, capacity FROM drive_on_history
                    WHERE origin=? AND destination=? AND scheduled=? AND vessel=?
                      AND observed BETWEEN ? AND ?
                    ORDER BY observed
                """,
                    (*key, now - 3 * 3600, now - 1),
                ).fetchall()
                if capacity is None and previous:
                    capacity = previous[-1][2]
                readings = [
                    *previous,
                    (now, count if not cancelled else None, capacity),
                ]
                points, breaks, segment = observation_segments(readings, capacity)
                state, fill = (
                    forecast(points[segment:], now, predicted)
                    if count is not None
                    else ("unknown", None)
                )
                if cancelled:
                    state, fill, count, points = "cancelled", None, None, []
                result.append(
                    dict(
                        origin=key[0],
                        destination=key[1],
                        scheduled=dep,
                        vessel=key[3],
                        observed=now,
                        departure=predicted,
                        remaining=count,
                        capacity=capacity,
                        state=state,
                        fill=fill,
                        version=VERSION,
                        availability=availability,
                        service_day=(
                            datetime.fromtimestamp(dep, PT) - timedelta(hours=3)
                        )
                        .date()
                        .isoformat(),
                        points=points[-30:],
                        breaks=breaks,
                    )
                )
    return result


def record_outlook(conn, rows):
    conn.executemany(
        """
        INSERT OR IGNORE INTO drive_on_history
        (origin,destination,scheduled,vessel,observed,departure,remaining,capacity,state,fill,version,availability)
        VALUES (:origin,:destination,:scheduled,:vessel,:observed,:departure,:remaining,:capacity,:state,:fill,:version,:availability)
    """,
        rows,
    )


def outcome(samples, when, actual):
    """Zero is direct evidence. Claim observed space only with coverage through departure."""
    if not actual or actual <= when:
        return None, None
    future = [(t, n) for t, n in samples if when < t <= actual]
    zero = next((t for t, n in future if n == 0), None)
    if zero:
        return True, zero
    positive = [when] + [t for t, n in future if n is not None and n > 0]
    if (
        len(positive) > 1
        and actual - positive[-1] <= 90
        and max(b - a for a, b in zip(positive, positive[1:], strict=False)) <= 420
    ):
        return False, None
    return None, None


def save_replay(conn, artifact, observed, payload):
    """Keep one week of exact UI replays; numerical prediction history remains available."""
    conn.execute(
        "INSERT OR REPLACE INTO drive_on_replays VALUES(?,?,?)",
        (
            artifact,
            observed,
            zlib.compress(json.dumps(payload, separators=(",", ":")).encode(), 1),
        ),
    )
    conn.execute(
        "DELETE FROM drive_on_replays WHERE artifact=? AND observed<?",
        (artifact, observed - 7 * 86400),
    )


def read_replay_artifact(conn, artifact, at):
    record = conn.execute(
        "SELECT payload FROM drive_on_replays WHERE artifact=? AND observed<=? ORDER BY observed DESC LIMIT 1",
        (artifact, at),
    ).fetchone()
    return json.loads(zlib.decompress(record[0])) if record else None


def load_replay(conn, at):
    live = read_replay_artifact(conn, "outlook", at)
    if live is None:
        raise ValueError("No captured outlook at or before this time")
    return {
        "live": live,
        "week": (read_replay_artifact(conn, "timetable", at) or {}).get("days", {}),
    }
