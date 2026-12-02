"""Shared features for archived drive-on risk forecasts."""

from datetime import datetime, timedelta

from .replay import PT


def features(origin, scheduled, remaining, capacity):
    local = datetime.fromtimestamp(scheduled, PT)
    day = (local - timedelta(hours=3)).date()
    return day, (
        origin,
        min(9, 10 * remaining // capacity),
        day.weekday() >= 5,
        local.hour // 3,
    )


def probabilities(counts, key, previous):
    def smoothed(bucket, fallback):
        zero, total = counts.get(bucket, (0, 0))
        return (zero + 20 * fallback) / (total + 20)

    direction = smoothed(key[:1], smoothed((), 0.5))
    capacity = smoothed(key[:2], direction)
    calendar = smoothed(key, capacity)
    conditional = (
        smoothed((*key, previous), calendar) if previous != "unknown" else calendar
    )
    return calendar, conditional


def preceding_report(conn, row):
    issue = row["observed"]
    latest = conn.execute(
        """WITH slot AS (
             SELECT max(scheduled) AS scheduled FROM drive_on_history
             WHERE origin=? AND destination=? AND scheduled>=? AND scheduled<? AND observed<=?
           ), receipt AS (
             SELECT max(h.observed) AS observed FROM drive_on_history h JOIN slot USING(scheduled)
             WHERE h.origin=? AND h.destination=? AND h.observed BETWEEN ? AND ?
           )
           SELECT remaining, capacity, state, availability, vessel FROM drive_on_history
           JOIN slot USING(scheduled) JOIN receipt USING(observed)
           WHERE origin=? AND destination=?""",
        (
            row["origin"],
            row["destination"],
            issue - 90 * 60,
            issue,
            issue,
            row["origin"],
            row["destination"],
            issue - 45 * 60,
            issue,
            row["origin"],
            row["destination"],
        ),
    ).fetchall()
    if len(latest) != 1:
        return "unknown"
    remaining, capacity, state, availability, vessel = latest[0]
    if (
        not vessel
        or availability != "reported"
        or state == "cancelled"
        or remaining is None
        or not capacity
        or not 0 <= remaining <= capacity
    ):
        return "unknown"
    return "zero" if remaining == 0 else "positive"
