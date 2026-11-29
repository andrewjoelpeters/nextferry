"""Evaluate forecasts against subsequent WSDOT observations."""

import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from statistics import mean, median

from .drive_on import forecast, outcome
from .replay import PT

PAIRS = {(3, 7), (7, 3), (8, 12), (12, 8)}


def epoch(text):
    return int(datetime.fromisoformat(text).timestamp())


def score(db, lead=15, since=None, source="published", until=None):
    events = {}
    for a, b, d, v, t in db.execute(
        "SELECT departing_terminal_id,arriving_terminal_id,scheduled_departure,vessel_name,actual_departure FROM sailing_events WHERE scheduled_departure>=? AND scheduled_departure<?",
        (
            datetime.fromtimestamp(since, PT).isoformat() if since else "",
            datetime.fromtimestamp(until, PT).isoformat() if until else "9999",
        ),
    ):
        if (a, b) in PAIRS and t and d:
            events[a, b, epoch(d), v] = epoch(t)

    groups = defaultdict(list)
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
                collected_at,drive_up_space_count,max_space_count FROM sailing_space_snapshots
                WHERE drive_up_space_count BETWEEN 0 AND max_space_count AND max_space_count>0"""):
            if (a, b) in PAIRS and d and (since is None or epoch(d) >= since):
                groups[a, b, epoch(d), v].append((epoch(t), n, c, None, None, None))
    else:
        for a, b, d, v, t, n, c, p, state, fill in db.execute(
            """SELECT origin,destination,scheduled,vessel,
                observed,remaining,capacity,departure,state,fill FROM drive_on_history WHERE scheduled>=? AND scheduled<?""",
            (since or 0, until or 2**62),
        ):
            groups[a, b, d, v].append((t, n, c, p, state, fill))

    counts = Counter()
    eta_errors = []
    fill_errors = []
    for key, rows in groups.items():
        counts["sailings"] += 1
        rows.sort(key=lambda row: row[0])
        cutoff = key[2] - lead * 60
        past = [row for row in rows if row[0] <= cutoff]
        if not past or cutoff - past[-1][0] > 360:
            counts["no_timely_snapshot"] += 1
            continue
        t, n, c, p, state, fill = past[-1]
        actual = events.get(key)
        if actual and actual > t and p is not None:
            eta_errors.append(abs(p - actual) / 60)
        if source in ("archive", "candidate"):
            points = [
                (at, num) for at, num, cap, *_ in past if cap == c and num is not None
            ]
            state, fill = (
                forecast(points, t, p or key[2])
                if n is not None and state != "cancelled"
                else ("unknown", None)
            )
        if state not in ("space", "filling"):
            counts["abstain_or_already_full"] += 1
            continue
        filled, when = outcome([(row[0], row[1]) for row in rows], t, actual)
        if filled is None:
            counts["unresolved"] += 1
            continue
        counts["scored"] += 1
        counts["observed_full" if filled else "observed_space"] += 1
        counts["predicted_space" if state == "space" else "predicted_full"] += 1
        if state == "space" and filled:
            counts["false_reassurance"] += 1
        if state == "filling" and not filled:
            counts["false_full"] += 1
        if state == "filling" and when and fill:
            fill_errors.append(abs(fill - when) / 60)
    return dict(
        source=source,
        lead_minutes=lead,
        **counts,
        departure_mae_minutes=round(mean(eta_errors), 1) if eta_errors else None,
        departure_samples=len(eta_errors),
        fill_time_median_error_minutes=round(median(fill_errors), 1)
        if fill_errors
        else None,
        fill_time_samples=len(fill_errors),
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
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(results, indent=2))
    tmp.replace(path)
