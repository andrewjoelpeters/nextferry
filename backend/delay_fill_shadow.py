"""Frozen 15-minute drive-on risk scores for prospective evaluation."""

import json
from functools import cache
from math import exp, isfinite
from pathlib import Path

from .config import TRACKED_DIRECTIONS
from .drive_on import forecast_with_evidence
from .fill_risk_shadow import features, preceding_report, probabilities
from .fill_timing_shadow import comparison, history_at

VERSION = "vessel-aware-fill-15m-v1"
LEAD_SECONDS = 15 * 60
FORECAST_WINDOW = 21 * 60
EARLY_WARNING_VERSION = "early-fill-warning-v1"
EARLY_WARNING_MARGIN = 2 * 60
PHASES = (
    "unknown",
    "target_dock",
    "opposite_dock",
    "inbound_eta",
    "inbound_typical_crossing",
)


def epoch(value):
    return (
        value.timestamp()
        if value is not None and value.utcoffset() is not None
        else None
    )


def route_for(a, b):
    return "sea-bi" if {a, b} == {3, 7} else "ed-king"


def vessel_phase(slot, issue, received, poll, timing):
    unknown = (0, None)
    if poll is None or not 0 < issue - received <= 360:
        return unknown
    a, b, scheduled = slot
    origin, destination, previous, active, docked, eta, left_dock = poll
    if not active:
        return unknown
    if (origin, destination, previous) == slot and docked:
        return 1, 0.0
    if (
        (origin, destination) != (b, a)
        or not previous
        or not 0 < scheduled - previous <= 5400
    ):
        return unknown
    route = timing[route_for(a, b)]
    crossing = route["crossing_seconds"]
    turn = route["fast_turn_seconds"]
    if docked:
        phase, ready = 2, max(issue, previous) + crossing + turn
    elif left_dock and previous - 300 <= left_dock <= received:
        if eta and eta > left_dock and issue <= eta <= issue + crossing + 900:
            phase, ready = 3, eta + turn
        else:
            phase, ready = 4, max(issue, left_dock + crossing) + turn
    else:
        return unknown
    return phase, max(0.0, ready - scheduled) / 60


def space_features(key, fraction, issue, scheduled, carryover, evidence):
    origin, _, weekend, period = key
    return (
        origin,
        fraction,
        weekend,
        period,
        {"unknown": 0, "positive": 1, "zero": 2}[carryover],
        (scheduled - issue) / 60,
        evidence.get("readings", 0),
        evidence.get("spaces_per_minute"),
    )


def tree_probability(model, vector):
    score = model["base"]
    for tree in model["trees"]:
        index = 0
        while len(node := tree[index]) != 1:
            feature, split, left, right, missing_left = node
            value = vector[feature]
            go_left = (
                missing_left if value is None or not isfinite(value) else value <= split
            )
            index = left if go_left else right
        score += node[0]
    # Avoid exponential overflow even if a serialized model has a large margin.
    if score < 0:
        e = exp(score)
        return e / (1 + e)
    return 1 / (1 + exp(-score))


@cache
def frozen_model():
    model = json.loads(Path(__file__).with_name("delay_fill_model.json").read_text())
    if model["version"] != VERSION:
        raise ValueError("Unexpected vessel-aware fill risk version")
    model["calendar"] = {
        tuple(key): (zero, total) for key, zero, total in model["calendar"]
    }
    return model


def shadow_points(row, receipt):
    # The live board usually keeps minute samples; the model was trained on
    # approximately five-minute public counts. Retain the newest in each step.
    start = max(row.get("breaks", ()), default=receipt - 1800)
    kept = [(receipt, row["remaining"])]
    previous_clock, previous_count = kept[0]
    for stamp, remaining in reversed(row["points"]):
        if stamp >= receipt:
            continue  # The current count is already represented at its receipt.
        if (
            stamp < max(start, receipt - 1800)
            or previous_clock - stamp > 420
            or remaining < previous_count
        ):
            break
        if kept[-1][0] - stamp >= 295:
            kept.append((stamp, remaining))
        previous_clock, previous_count = stamp, remaining
    return list(reversed(kept))


def early_fill_projection(points, issue, departure, reason):
    if reason != "outside_room_forecast_window" or not (
        LEAD_SECONDS < departure - issue <= FORECAST_WINDOW
    ):
        return None
    recent = [
        (stamp, count)
        for stamp, count in points
        if issue - LEAD_SECONDS <= stamp <= issue
    ]
    state, fill, evidence = forecast_with_evidence(recent, issue, departure)
    if state == "filling":
        return dict(fill=fill, evidence=evidence)
    return None


def early_fill_warning(points, issue, departure, reason):
    projection = early_fill_projection(points, issue, departure, reason)
    if projection and projection["fill"] <= departure - EARLY_WARNING_MARGIN:
        return projection
    return None


def fleet_readings(vessels, fleet_received):
    matching = {}
    for vessel in vessels:
        name = vessel.vessel_name
        source = epoch(vessel.timestamp)
        reading = None
        if source is None:
            status = "missing_source_clock"
        elif not 0 <= fleet_received - source <= 180:
            status = "stale_or_future_source_clock"
        else:
            status = "reported"
            reading = (
                vessel.departing_terminal_id,
                vessel.arriving_terminal_id,
                epoch(vessel.scheduled_departure),
                vessel.in_service,
                vessel.at_dock,
                epoch(vessel.eta),
                epoch(vessel.left_dock),
            )
        matching[name] = (
            (source, reading, status)
            if name not in matching
            else (None, None, "duplicate_name")
        )
    return matching


def record_delay_fill(conn, rows, vessels, fleet_received, space_received, generated):
    if space_received is None:
        return
    receipt = int(space_received)
    fleet = fleet_readings(vessels, fleet_received)
    timing_issues = None
    counts = {}
    for row in rows:
        slot = row["origin"], row["destination"], row["scheduled"]
        counts[slot] = counts.get(slot, 0) + 1

    for row in rows:
        slot = row["origin"], row["destination"], row["scheduled"]
        a, b, scheduled = slot
        issue = row["observed"]
        n, c = row["remaining"], row["capacity"]
        if (
            counts[slot] != 1
            or (a, b) not in TRACKED_DIRECTIONS
            or row["availability"] != "reported"
            or row["state"] == "cancelled"
            or not row["vessel"]
            or not c
            or n is None
            or not 0 < n <= c
            or issue != int(generated)
            or not 0 <= generated - space_received <= 180
            or not LEAD_SECONDS <= scheduled - generated <= FORECAST_WINDOW
            or not LEAD_SECONDS <= scheduled - space_received <= FORECAST_WINDOW
        ):
            continue
        artifact = frozen_model()
        points = shadow_points(row, receipt)
        early = None
        if row["state"] == "unknown":
            early = early_fill_warning(
                points, receipt, row["departure"], row.get("evidence", {}).get("reason")
            )
        widened, _, evidence = forecast_with_evidence(
            points,
            receipt,
            scheduled,
            room_window_seconds=FORECAST_WINDOW,
        )
        carryover = preceding_report(conn, dict(row, observed=receipt - 1))
        _, key = features(a, scheduled, n, c)
        vector = space_features(key, n / c, receipt, scheduled, carryover, evidence)
        source, fleet_row, fleet_status = fleet.get(
            row["vessel"], (None, None, "not_in_fleet")
        )
        phase, delay = vessel_phase(
            slot,
            space_received,
            fleet_received,
            fleet_row,
            artifact["timing"],
        )
        _, calendar = probabilities(artifact["calendar"], key, carryover)
        timing = None
        if row["state"] == "filling":
            if timing_issues is None:
                timing_issues = history_at(conn, issue)
            timing = comparison(row, timing_issues, space_received)
        conn.execute(
            """
            INSERT OR IGNORE INTO delay_fill_shadow (
                observed, origin, destination, scheduled, vessel, version,
                generated, space_received, fleet_received, forecast_state, widened_state, calendar,
                space_trend, vessel_risk, phase, additional_minutes, inputs
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                issue,
                a,
                b,
                scheduled,
                row["vessel"],
                VERSION,
                generated,
                space_received,
                fleet_received,
                row["state"],
                widened,
                calendar,
                tree_probability(artifact["space_trend"], vector),
                tree_probability(artifact["space_and_vessel"], (*vector, phase, delay)),
                PHASES[phase],
                delay,
                json.dumps(
                    dict(
                        remaining=n,
                        capacity=c,
                        preceding=carryover,
                        slope=evidence,
                        fleet=fleet_row,
                        fleet_source=source,
                        fleet_status=fleet_status,
                        points=points,
                        early_fill_warning=dict(
                            version=EARLY_WARNING_VERSION, warning=early
                        ),
                        **({"fill_timing": timing} if timing is not None else {}),
                    ),
                    separators=(",", ":"),
                ),
            ),
        )
    observed = max((row["observed"] for row in rows), default=receipt)
    conn.execute(
        "DELETE FROM delay_fill_shadow WHERE observed < ?", (observed - 90 * 86400,)
    )
