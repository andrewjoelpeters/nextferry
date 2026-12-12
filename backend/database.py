"""SQLite database for accumulating historical ferry data."""

import logging
import os
import sqlite3
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

_db_path: Path | None = None


def get_db_path() -> Path:
    global _db_path
    if _db_path is None:
        volume_path = os.getenv("RAILWAY_VOLUME_MOUNT_PATH")
        data_dir = Path(volume_path) if volume_path else Path("./data")
        data_dir.mkdir(exist_ok=True)
        _db_path = data_dir / "ferry.db"
    return _db_path


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(str(get_db_path()), timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Create tables and enable WAL mode."""
    conn = get_connection()
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS drive_on_replays (
                artifact TEXT, observed INTEGER, payload BLOB NOT NULL,
                PRIMARY KEY(artifact, observed)
            ) WITHOUT ROWID;

            CREATE TABLE IF NOT EXISTS shadow_collection (
                observed INTEGER PRIMARY KEY,
                generated REAL NOT NULL,
                source TEXT NOT NULL,
                fill_status TEXT NOT NULL
            ) WITHOUT ROWID;

            CREATE TABLE IF NOT EXISTS dock_arrival_shadow (
                observed INTEGER PRIMARY KEY,
                generated REAL NOT NULL,
                fleet_received REAL NOT NULL,
                payload TEXT NOT NULL
            ) WITHOUT ROWID;

            CREATE TABLE IF NOT EXISTS dock_dwell_shadow (
                origin INTEGER, destination INTEGER, scheduled INTEGER, vessel TEXT,
                observed INTEGER, departure INTEGER, candidate INTEGER, version TEXT,
                PRIMARY KEY(origin,destination,scheduled,vessel,observed)
            ) WITHOUT ROWID;

            CREATE TABLE IF NOT EXISTS inbound_dwell_shadow (
                origin INTEGER, destination INTEGER, scheduled INTEGER, vessel TEXT,
                observed INTEGER, candidate INTEGER, version TEXT NOT NULL,
                PRIMARY KEY(origin,destination,scheduled,vessel,observed)
            ) WITHOUT ROWID;

            CREATE TABLE IF NOT EXISTS outlook_clocks (
                observed INTEGER PRIMARY KEY,
                generated REAL NOT NULL,
                space_received REAL
            ) WITHOUT ROWID;

            CREATE TABLE IF NOT EXISTS delay_fill_shadow (
                observed INTEGER NOT NULL,
                origin INTEGER NOT NULL, destination INTEGER NOT NULL,
                scheduled INTEGER NOT NULL, vessel TEXT NOT NULL, version TEXT NOT NULL,
                generated REAL NOT NULL,
                space_received REAL NOT NULL, fleet_received REAL NOT NULL,
                forecast_state TEXT NOT NULL, widened_state TEXT NOT NULL,
                calendar REAL NOT NULL, space_trend REAL NOT NULL, vessel_risk REAL NOT NULL,
                phase TEXT NOT NULL, additional_minutes REAL, inputs TEXT NOT NULL,
                PRIMARY KEY(observed,origin,destination,scheduled,vessel,version)
            ) WITHOUT ROWID;

            CREATE TABLE IF NOT EXISTS stale_assignment_shadow (
                observed INTEGER NOT NULL, origin INTEGER NOT NULL,
                destination INTEGER NOT NULL, scheduled INTEGER NOT NULL,
                vessel TEXT NOT NULL, version TEXT NOT NULL,
                generated REAL NOT NULL, fleet_received REAL NOT NULL,
                position_reported REAL NOT NULL, reverse_dock REAL NOT NULL,
                reverse_underway REAL NOT NULL, reverse_dock_received REAL NOT NULL,
                reverse_underway_received REAL NOT NULL, reverse_scheduled REAL NOT NULL,
                reverse_left_dock REAL NOT NULL,
                PRIMARY KEY(observed,origin,destination,scheduled,vessel,version)
            ) WITHOUT ROWID;

            CREATE TABLE IF NOT EXISTS drive_on_history (
                origin INTEGER, destination INTEGER, scheduled INTEGER, vessel TEXT,
                observed INTEGER, departure INTEGER, remaining INTEGER, capacity INTEGER,
                state TEXT, fill INTEGER, version TEXT, availability TEXT,
                PRIMARY KEY(origin,destination,scheduled,vessel,observed)
            ) WITHOUT ROWID;

            CREATE INDEX IF NOT EXISTS idx_drive_on_scheduled ON drive_on_history(scheduled);

            CREATE TABLE IF NOT EXISTS vessel_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                collected_at TEXT NOT NULL,
                vessel_id INTEGER NOT NULL,
                vessel_name TEXT NOT NULL,
                route_abbrev TEXT,
                departing_terminal_id INTEGER,
                departing_terminal_name TEXT,
                arriving_terminal_id INTEGER,
                arriving_terminal_name TEXT,
                latitude REAL,
                longitude REAL,
                speed REAL,
                heading INTEGER,
                in_service INTEGER NOT NULL,
                at_dock INTEGER NOT NULL,
                left_dock TEXT,
                eta TEXT,
                scheduled_departure TEXT,
                vessel_position_num INTEGER,
                position_reported_at TEXT,
                position_received_at TEXT,
                UNIQUE(collected_at, vessel_id)
            );

            CREATE TABLE IF NOT EXISTS departure_positions (
                poll_minute INTEGER NOT NULL,
                vessel_id INTEGER NOT NULL,
                received_at REAL NOT NULL,
                ambiguous INTEGER NOT NULL,
                reported_at REAL,
                origin INTEGER,
                destination INTEGER,
                scheduled REAL,
                left_dock REAL,
                at_dock INTEGER,
                latitude REAL,
                longitude REAL,
                PRIMARY KEY(poll_minute, vessel_id)
            ) WITHOUT ROWID;

            CREATE TABLE IF NOT EXISTS sailing_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                vessel_id INTEGER NOT NULL,
                vessel_name TEXT NOT NULL,
                route_abbrev TEXT,
                departing_terminal_id INTEGER,
                arriving_terminal_id INTEGER,
                scheduled_departure TEXT NOT NULL,
                actual_departure TEXT NOT NULL,
                delay_minutes REAL NOT NULL,
                day_of_week INTEGER NOT NULL,
                hour_of_day INTEGER NOT NULL,
                UNIQUE(vessel_id, scheduled_departure)
            );

            CREATE TABLE IF NOT EXISTS sailing_space_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                collected_at TEXT NOT NULL,
                departing_terminal_id INTEGER NOT NULL,
                departing_terminal_name TEXT NOT NULL,
                departure_time TEXT NOT NULL,
                vessel_name TEXT NOT NULL,
                vessel_id INTEGER NOT NULL,
                arriving_terminal_id INTEGER NOT NULL,
                arriving_terminal_name TEXT NOT NULL,
                max_space_count INTEGER NOT NULL,
                drive_up_space_count INTEGER NOT NULL,
                reservable_space_count INTEGER,
                UNIQUE(collected_at, departing_terminal_id, arriving_terminal_id, departure_time)
            );

            CREATE INDEX IF NOT EXISTS idx_snapshots_vessel_time
                ON vessel_snapshots(vessel_id, collected_at);
            CREATE INDEX IF NOT EXISTS idx_inbound_dwell_receipt
                ON vessel_snapshots(vessel_id, unixepoch(collected_at) DESC)
                WHERE in_service=1 AND at_dock=0;
            CREATE INDEX IF NOT EXISTS idx_snapshot_docking
                ON vessel_snapshots(vessel_id, scheduled_departure, collected_at)
                WHERE at_dock = 1;
            CREATE TABLE IF NOT EXISTS sailing_event_progress (
                singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                last_snapshot_id INTEGER NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_sailing_events_scheduled
                ON sailing_events(scheduled_departure);
            CREATE INDEX IF NOT EXISTS idx_sailing_events_route
                ON sailing_events(route_abbrev);
            CREATE INDEX IF NOT EXISTS idx_sailing_space_time
                ON sailing_space_snapshots(collected_at);
            CREATE INDEX IF NOT EXISTS idx_sailing_space_arriving_departure
                ON sailing_space_snapshots(arriving_terminal_id, departure_time);
            CREATE INDEX IF NOT EXISTS idx_sailing_space_departing_departure
                ON sailing_space_snapshots(departing_terminal_id, departure_time, collected_at);

            CREATE TABLE IF NOT EXISTS page_views (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                path TEXT NOT NULL,
                visitor_hash TEXT NOT NULL,
                device_type TEXT,
                browser TEXT,
                os TEXT,
                referrer TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_page_views_timestamp
                ON page_views(timestamp);
            CREATE INDEX IF NOT EXISTS idx_page_views_visitor
                ON page_views(visitor_hash, timestamp);
            """
        )
        # Hold the write lock across the schema check so two startups can migrate
        # a collector database safely.
        conn.execute("BEGIN IMMEDIATE")
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(vessel_snapshots)")
        }
        for column in ("position_reported_at", "position_received_at"):
            if column not in columns:
                conn.execute(f"ALTER TABLE vessel_snapshots ADD COLUMN {column} TEXT")
        conn.commit()
        logger.info(f"Database initialized at {get_db_path()}")
    finally:
        conn.close()


def insert_vessel_snapshot(
    collected_at: str,
    vessel_id: int,
    vessel_name: str,
    route_abbrev: str | None,
    departing_terminal_id: int | None,
    departing_terminal_name: str | None,
    arriving_terminal_id: int | None,
    arriving_terminal_name: str | None,
    latitude: float | None,
    longitude: float | None,
    speed: float | None,
    heading: int | None,
    in_service: bool,
    at_dock: bool,
    left_dock: str | None,
    eta: str | None,
    scheduled_departure: str | None,
    vessel_position_num: int | None,
):
    """Insert a vessel snapshot, ignoring duplicates."""
    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT OR IGNORE INTO vessel_snapshots (
                collected_at, vessel_id, vessel_name, route_abbrev,
                departing_terminal_id, departing_terminal_name,
                arriving_terminal_id, arriving_terminal_name,
                latitude, longitude, speed, heading,
                in_service, at_dock, left_dock, eta,
                scheduled_departure, vessel_position_num
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                collected_at,
                vessel_id,
                vessel_name,
                route_abbrev,
                departing_terminal_id,
                departing_terminal_name,
                arriving_terminal_id,
                arriving_terminal_name,
                latitude,
                longitude,
                speed,
                heading,
                int(in_service),
                int(at_dock),
                left_dock,
                eta,
                scheduled_departure,
                vessel_position_num,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def insert_vessel_snapshots_batch(snapshots: list):
    """Insert snapshots, with null clocks for legacy 18-column tuples."""
    conn = get_connection()
    try:
        conn.executemany(
            """
            INSERT OR IGNORE INTO vessel_snapshots (
                collected_at, vessel_id, vessel_name, route_abbrev,
                departing_terminal_id, departing_terminal_name,
                arriving_terminal_id, arriving_terminal_name,
                latitude, longitude, speed, heading,
                in_service, at_dock, left_dock, eta,
                scheduled_departure, vessel_position_num, position_reported_at,
                position_received_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ((*row, None, None) if len(row) == 18 else row for row in snapshots),
        )
        conn.commit()
        logger.info(f"Inserted {conn.total_changes} vessel snapshots")
    finally:
        conn.close()


def insert_sailing_space_batch(rows: list):
    """Insert multiple sailing space snapshots in one transaction."""
    conn = get_connection()
    try:
        conn.executemany(
            """
            INSERT OR IGNORE INTO sailing_space_snapshots (
                collected_at, departing_terminal_id, departing_terminal_name,
                departure_time, vessel_name, vessel_id,
                arriving_terminal_id, arriving_terminal_name,
                max_space_count, drive_up_space_count, reservable_space_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        conn.commit()
        logger.info(f"Inserted {conn.total_changes} sailing space snapshots")
    finally:
        conn.close()


def extract_sailing_events():
    """Extract sailing events from vessel snapshots where left_dock is set.

    For each distinct (vessel_id, scheduled_departure) where left_dock is known,
    compute the delay and insert into sailing_events.
    """
    conn = get_connection()
    try:
        # Capture a consistent batch. A failed run rolls back both the events
        # and the cursor, including the initial backfill of existing databases.
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT last_snapshot_id FROM sailing_event_progress WHERE singleton=1"
        ).fetchone()
        previous = row[0] if row else 0
        latest = conn.execute("SELECT MAX(id) FROM vessel_snapshots").fetchone()[0]
        if latest is None or latest == previous:
            return
        conn.execute(
            """
            INSERT OR IGNORE INTO sailing_events (
                vessel_id, vessel_name, route_abbrev,
                departing_terminal_id, arriving_terminal_id,
                scheduled_departure, actual_departure, delay_minutes,
                day_of_week, hour_of_day
            )
            SELECT
                vessel_id,
                vessel_name,
                route_abbrev,
                departing_terminal_id,
                arriving_terminal_id,
                scheduled_departure,
                left_dock AS actual_departure,
                (julianday(left_dock) - julianday(scheduled_departure)) * 24 * 60 AS delay_minutes,
                CAST(strftime('%w', scheduled_departure) AS INTEGER) AS day_of_week,
                CAST(strftime('%H', scheduled_departure) AS INTEGER) AS hour_of_day
            FROM vessel_snapshots
            WHERE id > ? AND id <= ?
              AND at_dock = 0
              AND julianday(left_dock) <= julianday(collected_at)
              AND left_dock IS NOT NULL
              AND scheduled_departure IS NOT NULL
              AND left_dock != ''
              AND scheduled_departure != ''
            GROUP BY vessel_id, scheduled_departure
            HAVING MAX(collected_at)
            """,
            (previous, latest),
        )
        inserted = conn.total_changes
        conn.execute(
            "INSERT OR REPLACE INTO sailing_event_progress VALUES(1, ?)", (latest,)
        )
        conn.commit()
        if inserted > 0:
            logger.info(f"Extracted {inserted} new sailing events")
    finally:
        conn.close()


def get_training_data() -> list[dict]:
    """Return all sailing events as dicts for ML training."""
    conn = get_connection()
    try:
        cursor = conn.execute(
            """
            SELECT
                id, vessel_id, vessel_name, route_abbrev,
                departing_terminal_id, arriving_terminal_id,
                scheduled_departure, actual_departure, delay_minutes,
                day_of_week, hour_of_day
            FROM sailing_events
            ORDER BY scheduled_departure
            """
        )
        columns = [desc[0] for desc in cursor.description]
        return [dict(zip(columns, row, strict=False)) for row in cursor.fetchall()]
    finally:
        conn.close()


def get_vessel_delay_at_time(
    vessel_id: int, query_time: str, scheduled_departure: str
) -> float | None:
    """Get the most recent observed delay for a vessel at a given time.

    Looks at the vessel's most recent snapshot before query_time where
    left_dock and scheduled_departure are set (i.e., it has departed
    on a *previous* sailing).
    """
    conn = get_connection()
    try:
        row = conn.execute(
            """
            SELECT
                (julianday(left_dock) - julianday(scheduled_departure)) * 24 * 60 AS delay_minutes
            FROM vessel_snapshots
            WHERE vessel_id = ?
              AND collected_at <= ?
              AND left_dock IS NOT NULL
              AND scheduled_departure IS NOT NULL
              AND left_dock != ''
              AND scheduled_departure != ''
              AND scheduled_departure != ?
            ORDER BY collected_at DESC
            LIMIT 1
            """,
            (vessel_id, query_time, scheduled_departure),
        ).fetchone()
        return row["delay_minutes"] if row else None
    finally:
        conn.close()


def get_previous_sailing_fullness(
    departing_terminal_id: int, scheduled_departure: str
) -> float | None:
    """Get the fullness (0.0-1.0) of the inbound sailing that brought the boat to this terminal.

    Looks at the most recent sailing_space_snapshot for a departure FROM the
    arriving terminal TO the departing terminal (i.e. the reverse direction)
    that occurred before this sailing's scheduled departure. Fullness is
    calculated as 1 - (drive_up_space_count / max_space_count).
    """
    conn = get_connection()
    try:
        row = conn.execute(
            """
            SELECT
                max_space_count,
                drive_up_space_count
            FROM sailing_space_snapshots
            WHERE arriving_terminal_id = ?
              AND departure_time <= ?
              AND max_space_count > 0
            ORDER BY departure_time DESC
            LIMIT 1
            """,
            (departing_terminal_id, scheduled_departure),
        ).fetchone()
        if row and row["max_space_count"] > 0:
            return 1.0 - (row["drive_up_space_count"] / row["max_space_count"])
        return None
    finally:
        conn.close()


def get_turnaround_minutes(vessel_id: int, scheduled_departure: str) -> float | None:
    """Get how many minutes before scheduled departure the vessel docked.

    Finds the earliest snapshot where the vessel is at_dock=1 at the departing
    terminal for this sailing, after its previous departure. Returns the
    difference between scheduled_departure and when the vessel first appeared
    at dock.
    """
    conn = get_connection()
    try:
        # Find when the vessel first appeared at dock before this scheduled departure
        # by looking for the most recent transition to at_dock after the previous sailing
        row = conn.execute(
            """
            SELECT
                MIN(collected_at) as docked_at
            FROM vessel_snapshots
            WHERE vessel_id = ?
              AND at_dock = 1
              AND scheduled_departure = ?
              AND collected_at <= ?
            """,
            (vessel_id, scheduled_departure, scheduled_departure),
        ).fetchone()
        if row and row["docked_at"]:
            docked_dt = datetime.fromisoformat(row["docked_at"])
            sched_dt = datetime.fromisoformat(scheduled_departure)
            # Strip tzinfo to avoid mixing naive/aware datetimes
            docked_dt = docked_dt.replace(tzinfo=None)
            sched_dt = sched_dt.replace(tzinfo=None)
            diff = (sched_dt - docked_dt).total_seconds() / 60
            return max(0, diff)
        return None
    finally:
        conn.close()


def get_docked_since(vessel_id: int, scheduled_departure: str) -> datetime | None:
    """Get when the vessel first appeared at dock for this sailing.

    Returns the earliest collected_at timestamp where at_dock=1 for this
    vessel and scheduled_departure, or None if no snapshots exist or DB
    is unavailable.
    """
    try:
        conn = get_connection()
    except Exception:
        return None
    try:
        row = conn.execute(
            """
            SELECT MIN(collected_at) as docked_at
            FROM vessel_snapshots
            WHERE vessel_id = ?
              AND at_dock = 1
              AND scheduled_departure = ?
            """,
            (vessel_id, scheduled_departure),
        ).fetchone()
        if row and row["docked_at"]:
            return datetime.fromisoformat(row["docked_at"])
        return None
    except sqlite3.OperationalError:
        return None
    finally:
        conn.close()


def get_departed_sailing_space(
    departing_terminal_id,
    departure_time,
    *,
    arriving_terminal_id,
    vessel_name,
    actual_departure=None,
):
    """Last trustworthy report for this exact sailing, through observed departure."""
    conn = get_connection()
    try:
        scheduled = datetime.fromisoformat(departure_time)
        cutoff = int((actual_departure or scheduled).timestamp())
        # Read backward until we find a count or evidence that the boat was replaced.
        history = conn.execute(
            """
            SELECT observed, remaining, capacity, vessel, availability, state
            FROM drive_on_history WHERE origin=? AND destination=? AND scheduled=? AND observed<=?
            ORDER BY observed DESC, vessel=?
            """,
            (
                departing_terminal_id,
                arriving_terminal_id,
                int(scheduled.timestamp()),
                cutoff,
                vessel_name,
            ),
        )
        published = False
        for observed, remaining, total, name, availability, state in history:
            published = True
            if (
                name != vessel_name
                or availability in ("ambiguous", "reassigned")
                or state == "cancelled"
            ):
                return None
            if remaining is not None and total and 0 <= remaining <= total:
                return {
                    "max_space_count": total,
                    "drive_up_space_count": remaining,
                    "observed": observed,
                }
        if published:
            return None
        # Before outlook recording was introduced, only raw timestamped reports exist.
        reports = conn.execute(
            """
            SELECT unixepoch(collected_at), vessel_name, vessel_id, drive_up_space_count, max_space_count
            FROM sailing_space_snapshots
            WHERE departing_terminal_id=? AND departure_time=? AND arriving_terminal_id=?
              AND unixepoch(collected_at)<=?
            ORDER BY julianday(collected_at) DESC
            """,
            (departing_terminal_id, departure_time, arriving_terminal_id, cutoff),
        )
        latest = None
        for row in reports:
            if latest and row[0] != latest[0]:
                break
            if row[1] != vessel_name or not row[4] or not 0 <= row[3] <= row[4]:
                return None
            if latest and tuple(row) != tuple(latest):
                return None
            latest = row
        if latest:
            return {
                "max_space_count": latest[4],
                "drive_up_space_count": latest[3],
                "observed": latest[0],
            }
        return None
    finally:
        conn.close()


def get_sailing_event_count() -> int:
    """Return the total number of sailing events."""
    conn = get_connection()
    try:
        row = conn.execute("SELECT COUNT(*) as cnt FROM sailing_events").fetchone()
        return row["cnt"]
    finally:
        conn.close()


def get_snapshot_count() -> int:
    """Return the total number of vessel snapshots."""
    conn = get_connection()
    try:
        row = conn.execute("SELECT COUNT(*) as cnt FROM vessel_snapshots").fetchone()
        return row["cnt"]
    finally:
        conn.close()


def insert_page_view(
    timestamp: str,
    path: str,
    visitor_hash: str,
    device_type: str | None,
    browser: str | None,
    os: str | None,
    referrer: str | None,
):
    """Insert a page view record."""
    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT INTO page_views (
                timestamp, path, visitor_hash, device_type, browser, os, referrer
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (timestamp, path, visitor_hash, device_type, browser, os, referrer),
        )
        conn.commit()
    finally:
        conn.close()


def get_metrics_data(days: int = 30) -> dict:
    """Return aggregated user metrics for the last N days."""
    conn = get_connection()
    try:
        cutoff = f"DATE('now', '-{days} days')"

        # Total page views and unique visitors
        totals = conn.execute(
            f"""
            SELECT
                COUNT(*) as total_views,
                COUNT(DISTINCT visitor_hash) as unique_visitors
            FROM page_views
            WHERE timestamp >= {cutoff}
            """
        ).fetchone()

        # Views by path
        views_by_path = [
            dict(row)
            for row in conn.execute(
                f"""
                SELECT path, COUNT(*) as views, COUNT(DISTINCT visitor_hash) as visitors
                FROM page_views
                WHERE timestamp >= {cutoff}
                GROUP BY path
                ORDER BY views DESC
                """
            ).fetchall()
        ]

        # Device breakdown
        device_breakdown = [
            dict(row)
            for row in conn.execute(
                f"""
                SELECT
                    COALESCE(device_type, 'Unknown') as device_type,
                    COUNT(*) as views,
                    COUNT(DISTINCT visitor_hash) as visitors
                FROM page_views
                WHERE timestamp >= {cutoff}
                GROUP BY device_type
                ORDER BY views DESC
                """
            ).fetchall()
        ]

        # Browser breakdown
        browser_breakdown = [
            dict(row)
            for row in conn.execute(
                f"""
                SELECT
                    COALESCE(browser, 'Unknown') as browser,
                    COUNT(*) as views,
                    COUNT(DISTINCT visitor_hash) as visitors
                FROM page_views
                WHERE timestamp >= {cutoff}
                GROUP BY browser
                ORDER BY views DESC
                """
            ).fetchall()
        ]

        # OS breakdown
        os_breakdown = [
            dict(row)
            for row in conn.execute(
                f"""
                SELECT
                    COALESCE(os, 'Unknown') as os,
                    COUNT(*) as views,
                    COUNT(DISTINCT visitor_hash) as visitors
                FROM page_views
                WHERE timestamp >= {cutoff}
                GROUP BY os
                ORDER BY views DESC
                """
            ).fetchall()
        ]

        # Daily traffic
        daily_traffic = [
            dict(row)
            for row in conn.execute(
                f"""
                SELECT
                    DATE(timestamp) as date,
                    COUNT(*) as views,
                    COUNT(DISTINCT visitor_hash) as visitors
                FROM page_views
                WHERE timestamp >= {cutoff}
                GROUP BY DATE(timestamp)
                ORDER BY date
                """
            ).fetchall()
        ]

        # Hourly traffic pattern
        hourly_traffic = [
            dict(row)
            for row in conn.execute(
                f"""
                SELECT
                    CAST(strftime('%H', timestamp) AS INTEGER) as hour,
                    COUNT(*) as views,
                    COUNT(DISTINCT visitor_hash) as visitors
                FROM page_views
                WHERE timestamp >= {cutoff}
                GROUP BY hour
                ORDER BY hour
                """
            ).fetchall()
        ]

        return {
            "period_days": days,
            "total_views": totals["total_views"],
            "unique_visitors": totals["unique_visitors"],
            "views_by_path": views_by_path,
            "device_breakdown": device_breakdown,
            "browser_breakdown": browser_breakdown,
            "os_breakdown": os_breakdown,
            "daily_traffic": daily_traffic,
            "hourly_traffic": hourly_traffic,
        }
    finally:
        conn.close()
