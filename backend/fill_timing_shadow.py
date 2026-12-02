"""Frozen alternative for an already issued drive-on fill time."""

import json
import zlib
from collections import defaultdict
from datetime import datetime

from .drive_on import depletion_rate, depletion_window

VERSION = "fill-rate-blend-15m-v1"
SHORT_WINDOW_SECONDS = 900


def history_at(conn, issue):
    """Read authoritative outlook rows and the receipt for each earlier issue."""
    history = {}
    for stamp, generated, received, payload in conn.execute(
        """
        SELECT r.observed, c.generated, c.space_received, r.payload
        FROM drive_on_replays r LEFT JOIN outlook_clocks c USING(observed)
        WHERE r.artifact='outlook' AND r.observed >= ? AND r.observed < ?
        """,
        (issue - SHORT_WINDOW_SECONDS, issue),
    ):
        history[stamp] = None
        if (
            generated is None
            or received is None
            or not 0 <= generated - received <= 180
        ):
            continue
        try:
            outlook = json.loads(zlib.decompress(payload))
            if not isinstance(outlook, dict) or not isinstance(
                outlook.get("sailings"), list
            ):
                continue
            clock = datetime.fromisoformat(outlook.get("generated_at"))
        except (ValueError, TypeError, zlib.error):
            continue
        if (
            clock.utcoffset() is None
            or clock.timestamp() != generated
            or int(generated) != stamp
            or outlook.get("now") != stamp
        ):
            continue
        by_slot = defaultdict(list)
        for row in outlook["sailings"]:
            by_slot[row["origin"], row["destination"], row["scheduled"]].append(row)
        history[stamp] = received, by_slot
    return history


def comparison(row, history, received):
    """Apply the held-out 15-minute policy to the saved outlook inputs."""
    if row.get("state") != "filling" or type(row.get("fill")) is not int:
        return None
    issue, departure, baseline = row["observed"], row["departure"], row["fill"]
    points = row.get("points")
    if (
        not points
        or type(departure) is not int
        or not issue <= baseline <= departure
        or tuple(points[-1]) != (issue, row["remaining"])
        or any(a[0] >= b[0] for a, b in zip(points, points[1:], strict=False))
    ):
        return None
    lower = max(issue - SHORT_WINDOW_SECONDS, max(row.get("breaks", ()), default=0))
    # Thirty points are retained. A fast cadence can truncate the short window.
    if len(points) == 30 and lower < points[0][0]:
        return None

    slot = row["origin"], row["destination"], row["scheduled"]
    saved_points = dict(points)
    chain = [(issue, received, row["remaining"])]
    for stamp in sorted(history.keys() | saved_points.keys(), reverse=True):
        if not lower <= stamp < issue:
            continue
        archived = history.get(stamp)
        if stamp not in saved_points or archived is None:
            break
        receipt, by_slot = archived
        reports = by_slot.get(slot, ())
        if len(reports) != 1:
            break
        prior = reports[0]
        count = saved_points[stamp]
        _, last_receipt, last_count = chain[-1]
        if (
            prior.get("vessel") != row["vessel"]
            or prior.get("capacity") != row["capacity"]
            or prior.get("remaining") != count
            or prior.get("observed") != stamp
            or prior.get("availability") != "reported"
            or prior.get("state") == "cancelled"
            or not last_count <= count <= row["capacity"]
            or not 0 <= last_receipt - receipt <= 420
        ):
            break
        if receipt == last_receipt:
            if count != last_count:
                break
            continue
        chain.append((stamp, receipt, count))

    window = depletion_window(
        [(stamp, n) for stamp, _, n in reversed(chain)],
        issue,
        SHORT_WINDOW_SECONDS,
    )
    source_by_stamp = {stamp: receipt for stamp, receipt, _ in chain}
    sources = [[source_by_stamp[stamp], n] for stamp, n in window]
    short = None
    candidate = baseline
    if (
        len(window) >= 3
        and window[-1][0] - window[0][0] >= 300
        and received - sources[0][0] >= 300
    ):
        rate = depletion_rate(window)
        if rate > 0:
            short = max(issue, min(departure, round(issue + window[-1][1] / rate)))
            candidate = round(baseline + min(300, max(-300, (short - baseline) / 2)))
    return {
        "version": VERSION,
        "baseline": baseline,
        "candidate": candidate,
        "short_point": short,
        "readings": len(window),
        "sources": sources,
    }
