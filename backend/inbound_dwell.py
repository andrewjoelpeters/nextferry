"""A shadow estimate for overdue docked boats returning from an observed crossing."""

from .config import CROSSING_TIME_MINUTES

# Rows are five-minute elapsed-time bands beyond the route's usual crossing.
# Columns are the inbound departure's lateness in ten-minute bands.
OFFSETS = {
    "sea-bi": [
        [2, 8, 8, 8, 8],
        [1, 7, 8, 8, 8],
        [2, 5, 6, 7, 5],
        [1, 3, 3, 5, 3],
        [1, 2, 2, 3, 2],
        [1, 2, 1, 2, 1],
    ],
    "ed-king": [
        [8, 8, 8, 8, 8],
        [1, 8, 8, 6, 6],
        [2, 6, 6, 4, 4],
        [2, 3, 4, 2, 2],
        [1, 2, 2, 1, 1],
        [1, 1, 1, 1, 1],
    ],
}


def features(origin, destination, scheduled, observed, prior):
    if prior is None:
        return None
    previous_origin, previous_dest, previous_schedule, left, received = prior
    if (previous_origin, previous_dest) != (destination, origin):
        return None
    if previous_schedule is None or left is None or received is None:
        return None
    if not (
        0 < scheduled - previous_schedule <= 7200
        and previous_schedule - 300 <= left <= received < observed
        and observed - left <= 7200
    ):
        return None
    route = {
        (3, 7): "sea-bi",
        (7, 3): "sea-bi",
        (8, 12): "ed-king",
        (12, 8): "ed-king",
    }.get((origin, destination))
    if route is None:
        return None
    age = (observed - left) // 60 - CROSSING_TIME_MINUTES[route]
    return (
        route,
        min(5, max(0, age // 5)),
        min(4, max(0, (left - previous_schedule) // 600)),
    )


def zoned_epoch_sql(column, *, fractional=False):
    """SQLite treats legacy bare Pacific timestamps as UTC. Use explicit offsets only."""
    modifier = ", 'subsec'" if fractional else ""
    return f"CASE WHEN substr({column},-6,1) IN ('+','-') OR {column} LIKE '%Z' THEN unixepoch({column}{modifier}) END"


def live_candidate(conn, row):
    prior = conn.execute(
        f"""
        SELECT departing_terminal_id,arriving_terminal_id,{zoned_epoch_sql("scheduled_departure")},
               {zoned_epoch_sql("left_dock")},unixepoch(collected_at)
        FROM vessel_snapshots WHERE vessel_id=? AND in_service=1 AND at_dock=0
          AND unixepoch(collected_at) BETWEEN ? AND ?
          AND (substr(collected_at,-6,1) IN ('+','-') OR collected_at LIKE '%Z')
        ORDER BY unixepoch(collected_at) DESC LIMIT 2
        """,
        (row["dock_vessel_id"], row["observed"] - 7200, row["observed"] - 1),
    ).fetchall()
    if not prior or (len(prior) == 2 and prior[0][-1] == prior[1][-1]):
        return None
    band = features(
        row["origin"], row["destination"], row["scheduled"], row["observed"], prior[0]
    )
    if band:
        route, age, delay = band
        return row["departure"] + 60 * OFFSETS[route][age][delay]
    return None
