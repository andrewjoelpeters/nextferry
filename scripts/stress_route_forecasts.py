"""Exercise the production two-vessel predictor against seeded terminal conflicts."""

import json
from collections import defaultdict
from datetime import datetime, timedelta
from itertools import product
from random import Random
from statistics import mean
from unittest.mock import patch

from backend import next_sailings as predictor
from backend.config import CROSSING_TIME_MINUTES
from backend.display_processing import _departure_estimate, _departure_order
from backend.replay import PT
from backend.serializers import DirectionalSailing, Vessel
from tests.scenarios import _BI, _ED, _KING, _SEA, _ms_date, _vessel

START = datetime(2026, 7, 2, 8, tzinfo=PT)


def instant(minutes):
    return START + timedelta(minutes=minutes)


def trip(origin, destination, name, position, scheduled, crossing):
    return DirectionalSailing(
        departing_terminal_id=origin["id"],
        arriving_terminal_id=destination["id"],
        departing_terminal_name=origin["name"],
        arriving_terminal_name=destination["name"],
        vessel_name=name,
        vessel_position_num=position,
        scheduled_departure=instant(scheduled),
        scheduled_arrival=instant(scheduled + crossing),
    )


def run_case(origin, destination, route, delay, shared_slip, seed, minute):
    """A is held at origin. B crosses toward A. Score A's departure and B's return."""
    rng = Random(seed)
    typical = CROSSING_TIME_MINUTES[route]
    crossing = typical + rng.randint(-2, 4)
    turn = rng.randint(10, 19) if route == "sea-bi" else rng.randint(15, 25)
    slot = typical + 15
    scheduled = {
        1: [trip(origin, destination, "A", 1, 0, typical)],
        2: [
            trip(destination, origin, "B", 2, 0, typical),
            trip(origin, destination, "B", 2, slot, typical),
        ],
    }
    docked = minute < delay
    observed = [
        Vessel(
            TimeStamp=_ms_date(instant(minute)),
            **_vessel(
                1,
                "A",
                1,
                origin,
                destination,
                None,
                None,
                None,
                None,
                docked,
                None if docked else instant(delay),
                instant(-30) if docked else instant(delay + typical),
                START,
                route,
            ),
        ),
        Vessel(
            TimeStamp=_ms_date(instant(minute)),
            **_vessel(
                2,
                "B",
                2,
                destination,
                origin,
                None,
                None,
                None,
                None,
                False,
                START,
                instant(typical),
                START,
                route,
            ),
        ),
    ]
    with (
        patch.object(predictor, "current_time", return_value=instant(minute)),
        patch.object(predictor, "get_vessel_positions", return_value=observed),
        patch.object(predictor, "CACHED_DELAYS", {}),
        patch.object(predictor, "_last_predictions", {}),
    ):
        estimates = predictor.get_next_sailings_by_boat(
            scheduled, predictor.get_vessels_with_delays()
        )
    upcoming = sorted(
        (
            s
            for rows in estimates.values()
            for s in rows
            if not s.departed and s.departing_terminal_id == origin["id"]
        ),
        key=_departure_order,
    )
    predictions = {s.vessel_name: _departure_estimate(s) for s in upcoming}
    # Hidden truth uses actual crossing duration and local berth availability.
    usable = max(crossing, delay) if shared_slip else crossing
    truth = {"B": instant(max(slot, usable + turn))}
    if docked:
        truth["A"] = instant(delay)
    if predictions.keys() != truth.keys():
        raise AssertionError(
            f"Missing or extra trip in synthetic case: {predictions.keys()} vs {truth.keys()}"
        )
    earliest = min(truth.values())
    first = upcoming[0].vessel_name
    return dict(
        predicted_next=first,
        predicted_return=predictions["B"].isoformat(),
        actual_next=min(truth, key=truth.get),
        actual_return_minute=(truth["B"] - START).total_seconds() / 60,
        wrong_next_boat=truth[first] != earliest,
        next_time_error=(predictions[first] - earliest).total_seconds() / 60,
        return_error=(predictions["B"] - truth["B"]).total_seconds() / 60,
    )


def suite():
    results = defaultdict(list)
    directions = [
        (_SEA, _BI, "sea-bi"),
        (_BI, _SEA, "sea-bi"),
        (_ED, _KING, "ed-king"),
        (_KING, _ED, "ed-king"),
    ]
    worst = None
    for (origin, dest, route), delay, shared, seed, minute in product(
        directions, [0, 15, 45, 120, 240], [False, True], range(20), [1, 5, 9, 13, 17]
    ):
        result = run_case(origin, dest, route, delay, shared, seed, minute)
        results[shared].append(result)
        if worst is None or abs(result["return_error"]) > abs(worst["return_error"]):
            worst = dict(
                origin=origin["id"],
                delay=delay,
                shared_slip=shared,
                seed=seed,
                minute=minute,
                **result,
            )
    return dict(
        synthetic=True,
        parameter_combinations=4 * 5 * 2 * 20,
        decisions_per_combination=5,
        worst=worst,
        slices=[
            dict(
                shared_slip=shared,
                decisions=len(rows),
                wrong_next_boat=sum(r["wrong_next_boat"] for r in rows),
                next_time_mae=round(mean(abs(r["next_time_error"]) for r in rows), 2),
                return_mae=round(mean(abs(r["return_error"]) for r in rows), 2),
            )
            for shared, rows in results.items()
        ],
    )


if __name__ == "__main__":
    print(json.dumps(suite(), indent=2))
