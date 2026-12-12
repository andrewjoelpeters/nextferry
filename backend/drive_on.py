"""Drive-on outlook from timestamped WSDOT counts. Times are epoch seconds."""

import json
import zlib
from datetime import datetime, timedelta
from statistics import median

from .inbound_dwell import live_candidate
from .inbound_position import POSITION_SHADOW_VERSION
from .replay import PT
from .sailing_space import reported_count, space_reports
from .utils import as_utc

VERSION = "recent-slope-v3"
OUTLOOK_HORIZON_SECONDS = 3 * 3600
REPLAY_RETENTION_SECONDS = 90 * 86400


def depletion_window(points, now, max_age=1800):
    window = []
    for t, remaining in reversed(points):
        if now - t > max_age or (window and window[-1][0] - t > 420):
            break
        if window and remaining < window[-1][1]:  # upward count revision
            break
        window.append((t, remaining))
    window.reverse()
    return window


def depletion_rate(window):
    slopes = [
        (a - b) / (u - t)
        for i, (t, a) in enumerate(window)
        for u, b in window[i + 1 :]
        if u > t
    ]
    return median(slopes)


def forecast_with_evidence(points, now, departure, *, room_window_seconds=15 * 60):
    """Extrapolate recent depletion only across a contiguous loading window."""
    if not points or now - points[-1][0] > 180:
        return "unknown", None, {"reason": "no_fresh_reading"}
    if points[-1][1] == 0:
        return "full", None, {"reason": "reported_zero"}
    window = depletion_window(points, now)
    evidence = {
        "first_observed": window[0][0],
        "last_observed": window[-1][0],
        "readings": len(window),
        "departure": departure,
    }
    if departure <= now:
        return "unknown", None, dict(evidence, reason="departure_estimate_elapsed")
    if len(window) < 3 or window[-1][0] - window[0][0] < 300:
        return "unknown", None, dict(evidence, reason="insufficient_history")
    rate = depletion_rate(window)
    evidence["spaces_per_minute"] = round(rate * 60, 3)
    if rate > 0:
        fill = round(window[-1][0] + window[-1][1] / rate)
        if fill <= departure:
            return (
                "filling",
                max(now, fill),
                dict(evidence, reason="depletes_before_departure"),
            )
        if departure - now <= room_window_seconds and fill <= departure + 5 * 60:
            return (
                "tight",
                fill,
                dict(evidence, reason="sensitive_to_departure"),
            )
    if departure - now <= room_window_seconds:
        return "space", None, dict(evidence, reason="room_at_recent_rate")
    return "unknown", None, dict(evidence, reason="outside_room_forecast_window")


def forecast(points, now, departure):
    state, fill, _ = forecast_with_evidence(points, now, departure)
    return state, fill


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
    current = space_reports(terminals)
    result = []
    for route in routes:
        for direction in route.schedules:
            for sailing in direction.times:
                if not sailing.scheduled_departure or sailing.departed:
                    continue
                dep = int(as_utc(sailing.scheduled_departure).timestamp())
                key = (
                    direction.departing_terminal_id,
                    direction.arriving_terminal_id,
                    dep,
                    sailing.vessel_name,
                )
                predicted = dep + 60 * (sailing.delay_in_minutes or 0)
                trace = getattr(sailing, "prediction_trace", None)
                rejected_eta = getattr(trace, "rejected_wsdot_eta", None)
                count, capacity, cancelled = None, None, False
                slot = key[:3]
                report = current.get(slot)
                availability = "ambiguous" if slot in current else "missing"
                if report:
                    _, boat, arrival = report
                    if boat.vessel_name == sailing.vessel_name:
                        count = reported_count(boat, arrival)
                        capacity, cancelled = arrival.max_space_count, boat.is_cancelled
                        availability = "reported" if count is not None else "withheld"
                    else:
                        availability = "reassigned"
                # The board can show a later sailing during a disruption.
                # Keep confirmed cancellations outside the fill forecast window.
                if dep > now + OUTLOOK_HORIZON_SECONDS and not cancelled:
                    continue
                # A reassignment or conflicting report starts a new history, even when
                # the original vessel later returns to the same scheduled departure.
                readings = []
                if availability not in ("reassigned", "ambiguous"):
                    for t, n, deck, status, state, name in conn.execute(
                        """
                        SELECT observed, remaining, capacity, availability, state, vessel
                        FROM drive_on_history WHERE origin=? AND destination=? AND scheduled=?
                          AND observed BETWEEN ? AND ?
                        ORDER BY observed, vessel=? DESC
                        """,
                        (*slot, now - 3 * 3600, now - 1, sailing.vessel_name),
                    ):
                        if (
                            name != sailing.vessel_name
                            or status in ("reassigned", "ambiguous")
                            or state == "cancelled"
                        ):
                            readings.clear()
                        else:
                            readings.append((t, n, deck))
                if not capacity and readings:
                    capacity = readings[-1][2]
                readings.append((now, count, capacity))
                points, breaks, segment = observation_segments(readings, capacity)
                state, fill, evidence = (
                    forecast_with_evidence(points[segment:], now, predicted)
                    if count is not None
                    else ("unknown", None, {"reason": availability})
                )
                if cancelled:
                    state, fill, count, points = "cancelled", None, None, []
                    evidence = {"reason": "cancelled"}
                position_shadow = getattr(trace, "position_eta_shadow", None)
                # An outlook's issue clock is recorded at whole-second precision.
                if position_shadow and (
                    cancelled
                    or availability in ("ambiguous", "reassigned")
                    or not -1 < now - position_shadow.reported_at.timestamp() <= 180
                ):
                    position_shadow = None
                # Evaluate the overdue-clock challenger only when the published
                # estimate is in the current minute and the live assignment is docked.
                shadow = None
                if (
                    sailing.vessel_at_dock
                    and dep < now
                    and 0 <= now - predicted < 60
                    and not cancelled
                    and availability not in ("ambiguous", "reassigned")
                ):
                    extra = {(3, 7): 2, (7, 3): 2, (8, 12): 5, (12, 8): 5}.get(key[:2])
                    if extra is not None:
                        shadow = predicted + extra * 60
                result.append(
                    dict(
                        origin=key[0],
                        destination=key[1],
                        scheduled=dep,
                        vessel=key[3],
                        observed=now,
                        departure=predicted,
                        **({"dock_candidate": shadow} if shadow is not None else {}),
                        **(
                            {"dock_vessel_id": sailing.live_vessel_id}
                            if shadow is not None
                            and getattr(sailing, "live_vessel_id", None) is not None
                            else {}
                        ),
                        remaining=count,
                        capacity=capacity,
                        state=state,
                        fill=fill,
                        version=VERSION,
                        availability=availability,
                        evidence=evidence,
                        service_day=(
                            datetime.fromtimestamp(dep, PT) - timedelta(hours=3)
                        )
                        .date()
                        .isoformat(),
                        points=points[-30:],
                        breaks=breaks,
                        **(
                            {"rejected_wsdot_eta": int(rejected_eta.timestamp())}
                            if rejected_eta is not None
                            else {}
                        ),
                        **(
                            {
                                "position_eta_shadow": {
                                    "reported_at": position_shadow.reported_at.timestamp(),
                                    "arrival": position_shadow.arrival.timestamp(),
                                    "departure": int(
                                        position_shadow.departure.timestamp()
                                    ),
                                    "version": POSITION_SHADOW_VERSION,
                                }
                            }
                            if position_shadow is not None
                            else {}
                        ),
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
    conn.executemany(
        """
        INSERT OR IGNORE INTO dock_dwell_shadow
          (origin,destination,scheduled,vessel,observed,departure,candidate,version)
        VALUES (:origin,:destination,:scheduled,:vessel,:observed,:departure,:dock_candidate,'remaining-dwell-v1')
    """,
        (row for row in rows if "dock_candidate" in row),
    )
    for row in rows:
        if "dock_vessel_id" in row and "dock_candidate" in row:
            candidate = live_candidate(conn, row)
            if candidate is not None:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO inbound_dwell_shadow
                    (origin,destination,scheduled,vessel,observed,candidate,version)
                    VALUES (:origin,:destination,:scheduled,:vessel,:observed,:candidate,'inbound-dwell-v1')
                    """,
                    dict(row, candidate=candidate),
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
    """Retain exact outlooks and timetable revisions for prospective scoring."""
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
        (artifact, observed - REPLAY_RETENTION_SECONDS),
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
