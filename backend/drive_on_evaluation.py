"""Evaluate forecasts against subsequent WSDOT observations."""

import json
import zlib
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from itertools import groupby
from statistics import mean, median

from .config import TRACKED_DIRECTIONS as PAIRS
from .drive_on import forecast, observation_segments, outcome
from .replay import PT
from .timetable_coverage import coverage


def epoch(text):
    return int(datetime.fromisoformat(text).timestamp())


def rate(numerator, denominator):
    return round(numerator / denominator, 4) if denominator else None


def fill_bracket(rows, issue, first_zero, capacity):
    """Return the observed positive-to-zero interval on a contiguous deck history."""
    previous = issue
    for stamp, remaining, deck, *_ in rows:
        if stamp <= issue:
            continue
        if (
            stamp > first_zero
            or deck != capacity
            or remaining is None
            or not 0 <= remaining <= capacity
            or stamp - previous > 420
        ):
            break
        if remaining == 0:
            return (previous, stamp) if stamp == first_zero else None
        previous = stamp
    return None


def usable_reading(remaining, capacity):
    deck = capacity if capacity is not None and capacity > 0 else None
    count = (
        remaining if deck and remaining is not None and 0 <= remaining <= deck else None
    )
    return count, deck


def fill_outcome_window(rows, publications, issue, actual, capacity):
    future = {row[0]: row[:3] for row in rows if issue < row[0] < actual}
    clocks = set(
        publications[
            bisect_right(publications, issue) : bisect_left(publications, actual)
        ]
    )
    window = []
    for stamp in sorted(clocks | future.keys()):
        _, remaining, deck = future.get(stamp, (stamp, None, None))
        if deck is not None and deck != capacity:
            return None
        window.append((stamp, remaining, deck))
    return window


def published_readings(db, publications, since, until, first_issue, last_issue):
    for stamp, payload in db.execute(
        """SELECT observed,payload FROM drive_on_replays
           WHERE artifact='outlook' AND observed BETWEEN ? AND ?
           ORDER BY observed""",
        (first_issue, last_issue),
    ):
        publications.append(stamp)
        try:
            outlook = json.loads(zlib.decompress(payload))
        except (ValueError, zlib.error):
            continue
        if not isinstance(outlook, dict) or outlook.get("now") != stamp:
            continue
        for row in outlook.get("sailings", ()):
            if row.get("observed") == stamp and since <= row["scheduled"] < until:
                yield (
                    row["origin"],
                    row["destination"],
                    row["scheduled"],
                    row["vessel"],
                    stamp,
                    row.get("remaining"),
                    row.get("capacity"),
                    row.get("departure"),
                    row.get("state"),
                    row.get("fill"),
                    row.get("availability"),
                )
    exact = set(publications)
    for row in db.execute(
        """SELECT origin,destination,scheduled,vessel,observed,remaining,capacity,
                  departure,state,fill,availability FROM drive_on_history
           WHERE scheduled>=? AND scheduled<?""",
        (since, until),
    ):
        if row[4] not in exact:
            yield row


def score(db, lead=15, since=None, source="published", until=None):
    events = {}
    conflicting_events = set()
    for a, b, d, v, t in db.execute(
        "SELECT departing_terminal_id,arriving_terminal_id,scheduled_departure,vessel_name,actual_departure FROM sailing_events WHERE scheduled_departure>=? AND scheduled_departure<?",
        (
            datetime.fromtimestamp(since, PT).isoformat() if since else "",
            datetime.fromtimestamp(until, PT).isoformat() if until else "9999",
        ),
    ):
        if (a, b) in PAIRS and t and d:
            key = (a, b, epoch(d), v)
            actual = epoch(t)
            if key in events and events[key] != actual:
                conflicting_events.add(key)
            events[key] = actual

    publications = []
    groups = defaultdict(list)
    assignments = defaultdict(lambda: defaultdict(list))
    if source == "archive":
        for (
            a,
            b,
            d,
            v,
            t,
            n,
            c,
        ) in db.execute("""SELECT departing_terminal_id,arriving_terminal_id,departure_time,vessel_name,
                collected_at,drive_up_space_count,max_space_count FROM sailing_space_snapshots"""):
            if (
                (a, b) in PAIRS
                and d
                and (since is None or epoch(d) >= since)
                and (until is None or epoch(d) < until)
            ):
                key, stamp = (a, b, epoch(d)), epoch(t)
                count, deck = usable_reading(n, c)
                groups[*key, v].append((stamp, count, deck, None, None, None))
                assignments[key][v].append(stamp)
    else:
        readings = published_readings(
            db,
            publications,
            since or 0,
            until or 2**62,
            (since or 0) - lead * 60 - 360,
            max(until, max(events.values(), default=0)) if until else 2**62,
        )
        for a, b, d, v, t, n, c, p, state, fill, availability in readings:
            count, deck = usable_reading(n if availability == "reported" else None, c)
            groups[a, b, d, v].append((t, count, deck, p, state, fill))
            assignments[a, b, d][v].append(t)
            if availability in ("ambiguous", "reassigned") or state == "cancelled":
                assignments[a, b, d][None].append(t)

    counts = Counter(
        dict.fromkeys(
            [
                "sailings",
                "eligible",
                "departed_by_cutoff",
                "no_timely_snapshot",
                "abstained",
                "already_full",
                "abstain_or_already_full",
                "unresolved",
                "scored",
                "observed_full",
                "observed_space",
                "conditional_issued",
                "conditional_scored",
                "predicted_space",
                "predicted_full",
                "false_reassurance",
                "false_full",
                "fill_time_issued",
                "fill_time_bracketed",
                "fill_time_forecast_early",
                "fill_time_forecast_late",
            ],
            0,
        )
    )
    eta_errors = []
    fill_errors = []
    bracket_errors = []
    bracket_widths = []
    for key, rows in groups.items():
        counts["sailings"] += 1
        rows.sort(key=lambda row: row[0])
        cutoff = key[2] - lead * 60
        actual = None if key in conflicting_events else events.get(key)
        if actual is not None and actual <= cutoff:
            counts["departed_by_cutoff"] += 1
            continue
        counts["eligible"] += 1
        # A zero after a boat swap cannot resolve a forecast for the previous assignment.
        barriers = {
            stamp
            for vessel, stamps in assignments[key[:3]].items()
            if vessel != key[3]
            for stamp in stamps
        }
        if source == "archive":
            unique = []
            for stamp, collected in groupby(rows, key=lambda r: r[0]):
                observations = set(collected)
                if len(observations) == 1:
                    unique.append(observations.pop())
                else:
                    barriers.add(stamp)
            rows = unique
        last_barrier = max((stamp for stamp in barriers if stamp <= cutoff), default=-1)
        past = [row for row in rows if last_barrier < row[0] <= cutoff]
        if not past or cutoff - past[-1][0] > 360:
            counts["no_timely_snapshot"] += 1
            continue
        t, n, c, p, state, fill = past[-1]
        resolved_departure = actual and not any(
            t < stamp <= actual for stamp in barriers
        )
        if resolved_departure and p is not None:
            eta_errors.append((p - actual) / 60)
        if source in ("archive", "candidate"):
            points, _, segment = observation_segments((row[:3] for row in past), c)
            state, fill = (
                forecast(points[segment:], t, p or key[2])
                if n is not None and state != "cancelled"
                else ("unknown", None)
            )
        if state not in ("space", "filling", "tight"):
            counts["already_full" if state == "full" else "abstained"] += 1
            counts["abstain_or_already_full"] += 1
            continue
        if state == "tight":
            counts["conditional_issued"] += 1
        if state == "filling" and fill is not None:
            counts["fill_time_issued"] += 1
        if not resolved_departure or n is None or c is None or n <= 0:
            counts["unresolved"] += 1
            continue
        window = fill_outcome_window(rows, publications, t, actual, c)
        if window is None:
            counts["unresolved"] += 1
            continue
        filled, when = outcome(
            [(stamp, count) for stamp, count, _ in window], t, actual
        )
        if filled is None or (
            filled is False and any(count is None for _, count, _ in window)
        ):
            counts["unresolved"] += 1
            continue
        counts["scored"] += 1
        counts["observed_full" if filled else "observed_space"] += 1
        if state == "tight":
            counts["conditional_scored"] += 1
            if fill is not None and actual is not None:
                condition = (
                    "reached_projection" if actual >= fill else "left_before_projection"
                )
                counts[f"conditional_{condition}_{'full' if filled else 'space'}"] += 1
            if filled and when is not None and when <= (p or key[2]):
                counts["conditional_zero_by_original_estimate"] += 1
            counts[
                "conditional_observed_full" if filled else "conditional_observed_space"
            ] += 1
        else:
            counts["predicted_space" if state == "space" else "predicted_full"] += 1
        if state == "space" and filled:
            counts["false_reassurance"] += 1
        if state == "filling" and not filled:
            counts["false_full"] += 1
        if state == "filling" and when and fill:
            fill_errors.append(abs(fill - when) / 60)
            bracket = fill_bracket(window, t, when, c)
            if bracket:
                positive, zero = bracket
                counts["fill_time_bracketed"] += 1
                counts["fill_time_forecast_early"] += int(fill <= positive)
                counts["fill_time_forecast_late"] += int(fill > zero)
                bracket_errors.append(max(positive - fill, fill - zero, 0) / 60)
                bracket_widths.append((zero - positive) / 60)
    return dict(
        source=source,
        fill_outcome_policy="continuous-deck-v1",
        lead_minutes=lead,
        **counts,
        scored_fraction=rate(counts["scored"], counts["eligible"]),
        issued_fraction=rate(
            counts["scored"] + counts["unresolved"], counts["eligible"]
        ),
        false_room_fraction=rate(
            counts["false_reassurance"], counts["predicted_space"]
        ),
        false_full_fraction=rate(counts["false_full"], counts["predicted_full"]),
        departure_late_over_10=sum(error > 10 for error in eta_errors),
        departure_early_over_10=sum(error < -10 for error in eta_errors),
        departure_bias_minutes=round(mean(eta_errors), 1) if eta_errors else None,
        departure_mae_minutes=round(mean(map(abs, eta_errors)), 1)
        if eta_errors
        else None,
        departure_samples=len(eta_errors),
        fill_time_median_error_minutes=round(median(fill_errors), 1)
        if fill_errors
        else None,
        fill_time_samples=len(fill_errors),
        fill_time_median_minimum_error_minutes=round(median(bracket_errors), 1)
        if bracket_errors
        else None,
        fill_time_median_bracket_minutes=round(median(bracket_widths), 1)
        if bracket_widths
        else None,
    )


def daily_report(conn, now, directory):
    start = (now.astimezone(PT) - timedelta(hours=3)).replace(
        hour=3, minute=0, second=0, microsecond=0
    ) - timedelta(days=1)
    directory.mkdir(exist_ok=True, parents=True)
    path = directory / f"{start.date()}.json"
    if path.exists():
        return
    end = start + timedelta(days=1)
    results = [
        score(conn, lead, int(start.timestamp()), "published", int(end.timestamp()))
        for lead in (5, 15, 30)
    ]
    roster = coverage(conn, int(start.timestamp()), int(end.timestamp()))
    for row in results:
        row.update(roster[row["lead_minutes"]])
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(results, indent=2))
    tmp.replace(path)
