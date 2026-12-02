"""Evaluate forecasts against subsequent WSDOT observations."""

import json
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from itertools import groupby
from statistics import mean, median

from .config import TRACKED_DIRECTIONS as PAIRS
from .drive_on import forecast, observation_segments, outcome
from .replay import PT
from .timetable_coverage import (
    MAX_FORECAST_AGE,
    coverage,
    latest_outlook,
    load_outlooks,
)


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


def departure_records(db, since, until, archive_received_before):
    if archive_received_before is not None:
        return db.execute(
            """SELECT DISTINCT departing_terminal_id,arriving_terminal_id,
                      unixepoch(scheduled_departure),vessel_name,unixepoch(left_dock)
               FROM vessel_snapshots
               WHERE in_service=1 AND at_dock=0
                 AND julianday(left_dock)<=julianday(collected_at)
                 AND unixepoch(collected_at)<?
                 AND unixepoch(scheduled_departure)>=? AND unixepoch(scheduled_departure)<?""",
            (archive_received_before, since or 0, until or 2**62),
        )
    records = db.execute(
        "SELECT departing_terminal_id,arriving_terminal_id,scheduled_departure,vessel_name,actual_departure FROM sailing_events WHERE scheduled_departure>=? AND scheduled_departure<?",
        (
            datetime.fromtimestamp(since, PT).isoformat() if since else "",
            datetime.fromtimestamp(until, PT).isoformat() if until else "9999",
        ),
    )
    return ((a, b, epoch(d), v, epoch(t)) for a, b, d, v, t in records if d and t)


def exact_clock(value):
    try:
        stamp = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None
    return stamp.timestamp() if stamp.utcoffset() is not None else None


def fill_rate_departures(db, available_before):
    if available_before is None:
        records = db.execute("""
            SELECT departing_terminal_id, arriving_terminal_id, scheduled_departure,
                   vessel_name, actual_departure, NULL FROM sailing_events
        """)
    else:
        records = db.execute("""
            SELECT departing_terminal_id, arriving_terminal_id, scheduled_departure,
                   vessel_name, left_dock, collected_at FROM vessel_snapshots
            WHERE in_service=1 AND at_dock=0
        """)
    for a, b, scheduled, vessel, raw_actual, raw_receipt in records:
        if available_before is not None:
            received = exact_clock(raw_receipt)
            if received is None or received >= available_before:
                continue
        slot, actual = exact_clock(scheduled), exact_clock(raw_actual)
        if slot is not None and slot.is_integer():
            if (
                available_before is not None
                and actual is not None
                and actual > received
            ):
                actual = None
            yield a, b, int(slot), vessel, actual
        elif slot is None and isinstance(scheduled, str):
            # An old local clock cannot label a departure, but can expose a competing owner.
            try:
                wall = datetime.fromisoformat(scheduled)
            except ValueError:
                continue
            if wall.utcoffset() is None:
                for fold in (0, 1):
                    possible = wall.replace(tzinfo=PT, fold=fold).timestamp()
                    if (
                        datetime.fromtimestamp(possible, PT).replace(tzinfo=None)
                        == wall
                    ):
                        yield a, b, possible, vessel, None


def score(
    db,
    lead=15,
    since=None,
    source="published",
    until=None,
    *,
    outlooks=None,
    fill_cases=None,
    fill_rate_cases=None,
    archive_received_before=None,
):
    if fill_rate_cases is not None and source != "archive":
        raise ValueError("Fill-rate cases require the original observation archive")
    events = {}
    conflicting_events = set()
    event_owners, departure_slots = defaultdict(set), defaultdict(set)
    departure_rows = (
        fill_rate_departures(db, archive_received_before)
        if fill_rate_cases is not None
        else departure_records(db, since, until, archive_received_before)
    )
    for a, b, d, v, actual in departure_rows:
        if fill_rate_cases is not None and actual is not None:
            departure_slots[v, actual].add((a, b, d))
        if (a, b) not in PAIRS:
            continue
        if fill_rate_cases is not None:
            event_owners[a, b, d].add(v)
        if actual is None:
            continue
        key = a, b, d, v
        if key in events and events[key] != actual:
            conflicting_events.add(key)
        events[key] = actual
    uncertain_slots = {slot for slot, owners in event_owners.items() if len(owners) > 1}
    for slots in departure_slots.values():
        if len(slots) > 1:
            uncertain_slots.update(slots)

    invalid_archive = defaultdict(set)
    direction_receipts = defaultdict(set)
    slot_receipts = defaultdict(set)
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
            if (a, b) not in PAIRS or not d:
                continue
            if fill_rate_cases is None:
                scheduled, stamp = epoch(d), epoch(t)
            else:
                scheduled, stamp = exact_clock(d), exact_clock(t)
                if scheduled is None or stamp is None or not scheduled.is_integer():
                    continue
                if (
                    archive_received_before is not None
                    and stamp >= archive_received_before
                ):
                    continue
                scheduled = int(scheduled)
                direction_receipts[a, b].add(stamp)
                slot_receipts[a, b, scheduled].add(stamp)
            if (
                (since is None or scheduled >= since)
                and (until is None or scheduled < until)
                and (archive_received_before is None or stamp < archive_received_before)
            ):
                key = a, b, scheduled
                if n is None or not c or not 0 <= n <= c:
                    invalid_archive[key].add(stamp)
                    continue
                groups[*key, v].append((stamp, n, c, None, None, None))
                assignments[key][v].append(stamp)
    else:
        if outlooks is None:
            records = db.execute(
                """SELECT origin,destination,scheduled,vessel,
                    observed,remaining,capacity,departure,state,fill,availability
                    FROM drive_on_history WHERE scheduled>=? AND scheduled<?""",
                (since or 0, until or 2**62),
            )
        else:
            records = (
                (
                    row["origin"],
                    row["destination"],
                    row["scheduled"],
                    row["vessel"],
                    stamp,
                    row["remaining"],
                    row["capacity"],
                    row["departure"],
                    row["state"],
                    row["fill"],
                    row["availability"],
                )
                for stamp, rows in outlooks.items()
                for row in rows
                if (since or 0) <= row["scheduled"] < (until or 2**62)
            )
        for a, b, d, v, t, n, c, p, state, fill, availability in records:
            groups[a, b, d, v].append((t, n, c, p, state, fill))
            assignments[a, b, d][v].append(t)
            if availability in ("ambiguous", "reassigned") or state == "cancelled":
                assignments[a, b, d][None].append(t)

    counts = Counter(
        dict.fromkeys(
            [
                "sailings",
                "eligible",
                "departed_by_cutoff",
                "departure_issued",
                "no_timely_snapshot",
                "outlook_missing_at_cutoff",
                "assignment_absent_from_outlook",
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

    publications = sorted(outlooks) if outlooks is not None else None
    direction_receipts = {
        key: sorted(values) for key, values in direction_receipts.items()
    }
    eta_errors = []
    fill_errors = []
    bracket_errors = []
    bracket_widths = []
    for key, rows in groups.items():
        counts["sailings"] += 1
        rows.sort(key=lambda row: row[0])
        cutoff = key[2] - lead * 60
        actual = (
            None
            if key in conflicting_events or key[:3] in uncertain_slots
            else events.get(key)
        )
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
        if source == "archive" or outlooks is not None:
            unique = []
            for stamp, collected in groupby(rows, key=lambda r: r[0]):
                observations = set(collected)
                if len(observations) == 1:
                    unique.append(observations.pop())
                else:
                    barriers.add(stamp)
            rows = unique
        last_barrier = max((stamp for stamp in barriers if stamp <= cutoff), default=-1)
        if fill_rate_cases is not None:
            receipts = direction_receipts[key[:2]]
            known = slot_receipts[key[:3]]
            for i in range(bisect_left(receipts, cutoff) - 1, -1, -1):
                stamp = receipts[i]
                if stamp <= max(last_barrier, cutoff - 2160):
                    break
                if stamp not in known or stamp in invalid_archive[key[:3]]:
                    last_barrier = stamp
                    break
        past = [
            row
            for row in rows
            if last_barrier < row[0] <= cutoff
            and (fill_rate_cases is None or row[0] < cutoff)
        ]
        if outlooks is not None:
            publication = latest_outlook(publications, cutoff)
            if publication is None:
                counts["outlook_missing_at_cutoff"] += 1
                continue
            if not any(row[0] == publication for row in rows):
                counts["assignment_absent_from_outlook"] += 1
                continue
            if not past or past[-1][0] != publication:
                counts["no_timely_snapshot"] += 1
                continue
        if not past or cutoff - past[-1][0] > MAX_FORECAST_AGE:
            counts["no_timely_snapshot"] += 1
            continue
        t, n, c, p, state, fill = past[-1]
        resolved_departure = actual and not any(
            t < stamp <= actual for stamp in barriers
        )
        if p is not None and state != "cancelled":
            counts["departure_issued"] += 1
            if resolved_departure:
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
        if not resolved_departure:
            counts["unresolved"] += 1
            continue
        filled, when = outcome([(row[0], row[1]) for row in rows], t, actual)
        if filled is None:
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
            if (
                not c
                or n is None
                or not 0 < n <= c
                or any(t <= stamp <= when for stamp in invalid_archive.get(key[:3], ()))
            ):
                continue
            bracket = fill_bracket(rows, t, when, c)
            if bracket:
                positive, zero = bracket
                if fill_cases is not None:
                    fill_cases.append((key, t, fill, positive, zero))
                if (
                    fill_rate_cases is not None
                    and cutoff < when < actual
                    and all(
                        stamp in known
                        for stamp in receipts[
                            bisect_right(receipts, t) : bisect_right(receipts, when)
                        ]
                    )
                ):
                    fill_rate_cases.append(
                        (key, t, fill, positive, zero, p or key[2], points[segment:])
                    )
                counts["fill_time_bracketed"] += 1
                counts["fill_time_forecast_early"] += int(fill <= positive)
                counts["fill_time_forecast_late"] += int(fill > zero)
                bracket_errors.append(max(positive - fill, fill - zero, 0) / 60)
                bracket_widths.append((zero - positive) / 60)
    return dict(
        source=source,
        score_scope="latest_outlook" if outlooks is not None else "assignment_history",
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
        departure_late_over_2=sum(error > 2 for error in eta_errors),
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
    start_epoch, end_epoch = int(start.timestamp()), int(end.timestamp())
    outlooks = load_outlooks(conn, start_epoch - 30 * 60, int(now.timestamp()))
    results = [
        score(conn, lead, start_epoch, "published", end_epoch, outlooks=outlooks)
        for lead in (5, 15, 30)
    ]
    roster = coverage(conn, start_epoch, end_epoch, outlooks=outlooks)
    for row in results:
        row.update(roster[row["lead_minutes"]])
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(results, indent=2))
    tmp.replace(path)
