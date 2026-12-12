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
            slot = row["origin"], row["destination"], row["scheduled"]
            by_slot[slot].append(
                {
                    key: row.get(key)
                    for key in (
                        "vessel",
                        "capacity",
                        "remaining",
                        "observed",
                        "availability",
                        "state",
                    )
                }
            )
        history[stamp] = received, by_slot
    return history


def verified_reports(row, history, lower):
    slot = row["origin"], row["destination"], row["scheduled"]
    for stamp, archived in history.items():
        if not lower <= stamp < row["observed"] or archived is None:
            continue
        receipt, by_slot = archived
        reports = by_slot.get(slot, ())
        if len(reports) != 1:
            continue
        prior = reports[0]
        count = prior.get("remaining")
        if (
            prior.get("vessel") == row["vessel"]
            and prior.get("capacity") == row["capacity"]
            and prior.get("observed") == stamp
            and prior.get("availability") == "reported"
            and prior.get("state") != "cancelled"
            and type(count) is int
            and 0 <= count <= row["capacity"]
        ):
            yield stamp, (receipt, count)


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

    saved_points = dict(points)
    verified = dict(verified_reports(row, history, lower))
    counts = defaultdict(set)
    counts[received].add(row["remaining"])
    for raw_receipt, count in verified.values():
        counts[raw_receipt].add(count)
    disputed = {receipt for receipt, values in counts.items() if len(values) > 1}
    if received in disputed:
        return None

    chain = [(issue, received, row["remaining"])]
    for stamp in sorted(history.keys() | saved_points.keys(), reverse=True):
        if not lower <= stamp < issue:
            continue
        if stamp not in saved_points or stamp not in verified:
            break
        raw_receipt, count = verified[stamp]
        _, last_receipt, last_count = chain[-1]
        if (
            raw_receipt in disputed
            or saved_points[stamp] != count
            or count < last_count
            or not 0 <= last_receipt - raw_receipt <= 420
        ):
            break
        if raw_receipt != last_receipt:
            chain.append((stamp, raw_receipt, count))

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
