"""Compare a conservative remaining-dwell estimate with the overdue clock baseline."""

import argparse
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from math import floor
from pathlib import Path
from statistics import mean

from backend.next_sailings import _TURNAROUND_FLOOR
from backend.replay import PT


def local_time(text):
    value = datetime.fromisoformat(text)
    return value if value.tzinfo else value.replace(tzinfo=PT)


def samples(conn):
    rows = conn.execute("""
        SELECT s.route_abbrev, s.collected_at, s.eta, s.scheduled_departure,
               e.actual_departure, s.vessel_id
        FROM vessel_snapshots s JOIN sailing_events e
          ON e.vessel_id=s.vessel_id AND e.scheduled_departure=s.scheduled_departure
         AND e.departing_terminal_id=s.departing_terminal_id
         AND e.arriving_terminal_id=s.arriving_terminal_id
        WHERE s.in_service=1 AND s.at_dock=1 AND s.route_abbrev IN ('ed-king','sea-bi')
    """)
    for route, issue_text, eta, scheduled_text, actual_text, vessel in rows:
        issue = local_time(issue_text).timestamp()
        scheduled = local_time(scheduled_text)
        if scheduled.timestamp() >= issue:
            continue
        if eta:
            arrival = local_time(eta).timestamp()
            if arrival <= issue < arrival + 60 * _TURNAROUND_FLOOR[route]:
                continue
        # Match whole minutes shown on the board for the clock-based estimate.
        clock = scheduled.timestamp() + 60 * floor((issue - scheduled.timestamp()) / 60)
        actual = local_time(actual_text)
        service_day = (scheduled.astimezone(PT) - timedelta(hours=3)).date()
        yield (
            route,
            service_day,
            (vessel, scheduled),
            clock,
            actual.timestamp(),
        )


def compare(conn, split):
    training = defaultdict(list)
    testing = defaultdict(list)
    boundary = datetime.combine(split, datetime.min.time(), PT) + timedelta(hours=3)
    for route, day, sailing, clock, actual in samples(conn):
        if (
            day < split
            and actual < boundary.timestamp()
            and clock < boundary.timestamp()
        ):
            training[route].append((actual - clock) / 60)
        elif day >= split:
            testing[route].append((sailing, clock, actual))

    rows = []
    for route, polls in sorted(testing.items()):
        history = sorted(training[route])
        if not history:
            continue
        # A late prediction costs twice as much as an equally early prediction.
        offset = max(0, round(history[floor((len(history) - 1) / 3)]))
        for name, minutes in [("overdue_clock", 0), ("remaining_dwell", offset)]:
            errors = [(clock - actual) / 60 + minutes for _, clock, actual in polls]
            rows.append(
                dict(
                    route=route,
                    model=name,
                    extra_minutes=minutes,
                    train_polls=len(history),
                    test_polls=len(errors),
                    test_sailings=len({sailing for sailing, _, _ in polls}),
                    mae=round(mean(map(abs, errors)), 2),
                    weighted_loss=round(mean(abs(e) + max(0, e) for e in errors), 2),
                    predicted_over_10_minutes_late=sum(e > 10 for e in errors),
                    predicted_over_10_minutes_early=sum(e < -10 for e in errors),
                )
            )
    return rows


def prospective(conn, since=None, until=None):
    """Score both issued times on identical polls with an unambiguous assignment."""
    conn.create_function(
        "pacific_epoch",
        1,
        lambda text: int(local_time(text).timestamp()) if text else None,
    )
    conn.execute("DROP TABLE IF EXISTS temp.dock_outcomes")
    conn.execute("""
        CREATE TEMP TABLE dock_outcomes AS
        SELECT departing_terminal_id AS origin, arriving_terminal_id AS destination,
               pacific_epoch(scheduled_departure) AS scheduled, vessel_name AS vessel,
               CASE WHEN count(DISTINCT pacific_epoch(actual_departure))=1
                    THEN min(pacific_epoch(actual_departure)) END AS actual
        FROM sailing_events GROUP BY 1,2,3,4
    """)
    candidates = "SELECT *, candidate AS fixed FROM dock_dwell_shadow"
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='inbound_dwell_shadow'"
    ).fetchone():
        candidates += """
          UNION ALL
          SELECT i.origin,i.destination,i.scheduled,i.vessel,i.observed,d.departure,i.candidate,i.version,d.candidate AS fixed
          FROM inbound_dwell_shadow i JOIN dock_dwell_shadow d USING(origin,destination,scheduled,vessel,observed)
        """
    return [
        dict(
            zip(
                (
                    "origin",
                    "destination",
                    "version",
                    "issued",
                    "resolved",
                    "resolved_sailings",
                    "stale_dock_polls",
                    "published_mae",
                    "candidate_mae",
                    "published_late_over_10",
                    "candidate_late_over_10",
                    "matched_fixed_mae",
                    "matched_fixed_late_over_10",
                    "published_late_over_2",
                    "matched_fixed_late_over_2",
                    "candidate_late_over_2",
                ),
                row,
                strict=True,
            )
        )
        for row in conn.execute(
            f"""
        WITH candidates AS ({candidates}), paired AS (
          SELECT s.*, CASE WHEN NOT EXISTS (
            SELECT 1 FROM drive_on_history h WHERE h.origin=s.origin AND h.destination=s.destination
            AND h.scheduled=s.scheduled
            AND h.observed BETWEEN min(s.observed,o.actual) AND max(s.observed,o.actual)
            AND (h.vessel<>s.vessel OR h.availability IN ('ambiguous','reassigned') OR h.state='cancelled')
          ) THEN o.actual END AS actual FROM candidates s
          LEFT JOIN dock_outcomes o USING(origin,destination,scheduled,vessel)
          WHERE s.scheduled >= ? AND s.scheduled < ?
        )
        SELECT origin,destination,version,count(*),count(actual),
               count(DISTINCT CASE WHEN actual IS NOT NULL THEN scheduled || '/' || vessel END),
               sum(actual<=observed), round(avg(abs(departure-actual))/60,2),
               round(avg(abs(candidate-actual))/60,2),
               sum(departure-actual>600),sum(candidate-actual>600),
               round(avg(abs(fixed-actual))/60,2),sum(fixed-actual>600),
               sum(departure-actual>120),sum(fixed-actual>120),sum(candidate-actual>120)
        FROM paired GROUP BY origin,destination,version ORDER BY origin,destination,version
    """,
            (
                since if since is not None else -(2**62),
                until if until is not None else 2**62,
            ),
        )
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--prospective",
        action="store_true",
        help="Score recorded live challenger pairs",
    )
    mode.add_argument(
        "--split",
        type=date.fromisoformat,
        help="First Pacific service date reserved for evaluation",
    )
    args = parser.parse_args()
    with closing(
        sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        print(
            json.dumps(
                prospective(db) if args.prospective else compare(db, args.split),
                indent=2,
            )
        )
