"""Static live-data collector.

Fetches WSDOT data once per cycle, builds the live JSON/HTML artifacts, and
publishes them to Cloudflare R2. It can also persist raw history to SQLite for
offline model training.

Usage:
    uv run python -m backend.collector --once --output-dir live --no-upload
    R2_ACCOUNT_ID=... R2_ACCESS_KEY_ID=... R2_SECRET_ACCESS_KEY=... \
        R2_BUCKET=... uv run python -m backend.collector
"""

import argparse
import json
import logging
import os
import subprocess
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import boto3
from botocore.config import Config
from fastapi.templating import Jinja2Templates

from . import position_disagreement_shadow
from .arrival_alerts import dispatch, public_key, signing_key
from .bulletin_history import archive_bulletins
from .config import CROSSING_TIME_MINUTES, ROUTES
from .data_collector import (
    flatten_sailing_space,
    next_two_departures_per_route,
    store_sailing_space_to_db,
    store_vessels_to_db,
)
from .database import extract_sailing_events, get_connection, get_db_path, init_db
from .delay_fill_shadow import record_delay_fill
from .departure_positions import record_departure_positions
from .display_processing import process_routes_for_display
from .dock_arrival_shadow import DockArrivalShadow
from .docked_assignment import ARTIFACT as DOCKED_ASSIGNMENT_ARTIFACT
from .docked_assignment import record_docked_assignment
from .drive_on import build_outlook, record_outlook, save_replay
from .drive_on_evaluation import daily_report
from .live_data import build_ferry_data
from .next_sailings import get_next_sailings, get_vessels_with_delays
from .queue_cameras import archive_cameras
from .refresh_watchdog import refresh_watchdog
from .replay import PT, activate_replay, current_time, get_replay_time
from .sailing_space import build_sailing_space_lookup
from .service_post_history import archive_service_posts
from .stale_assignment_shadow import AssignmentHistory, record_stale_assignment_flags
from .terminal_waits import load_waits
from .timetable import build_week, timetable_rows
from .utils import as_utc
from .wsdot_client import get_sailing_space, get_schedule_today, get_vessel_positions

logger = logging.getLogger(__name__)

_TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates"
_templates = Jinja2Templates(directory=str(_TEMPLATE_DIR))

CONTENT_TYPES = {
    "ferry-data.json": "application/json",
    "next-sailings.html": "text/html; charset=utf-8",
    "meta.json": "application/json",
    "outlook.json": "application/json",
    "timetable.json": "application/json",
}
CACHE_CONTROL = "public, no-cache"
ACTIVE_SECONDS = 60
IDLE_SECONDS = 600
PRE_DEPARTURE_SECONDS = 600
HISTORY_SECONDS = 300


def poll_interval(now, vessels, schedules_by_route, schedule_requested_at):
    # The map shows the full in-service fleet, including unassigned vessels.
    if any(not vessel.at_dock for vessel in vessels):
        return ACTIVE_SECONDS

    # The app service day rolls over at 3 AM Pacific. Refresh at the boundary
    # even when the available schedule has no imminent departure.
    local_now = schedule_requested_at.astimezone(PT)
    rollover = local_now.replace(hour=3, minute=0, second=0, microsecond=0)
    if rollover <= local_now:
        rollover += timedelta(days=1)
    if now.timestamp() >= rollover.timestamp():
        return ACTIVE_SECONDS
    next_departure = rollover.timestamp()

    for route in ROUTES:
        route_name = route["route_name"]
        for vessel in vessels:
            if route_name not in vessel.route_name:
                continue
            if vessel.scheduled_departure and not vessel.left_dock:
                # An overdue boat still waiting to leave is also active.
                next_departure = min(
                    next_departure, as_utc(vessel.scheduled_departure).timestamp()
                )

        directions = schedules_by_route[route["route_id"]]
        terminals = {d.departing_terminal_id for d in directions if d.times}
        if not set(route["terminals"]).issubset(terminals):
            return ACTIVE_SECONDS
        for direction in directions:
            for sailing in direction.times:
                departure = sailing.scheduled_departure
                if departure is None:
                    return ACTIVE_SECONDS
                seconds = as_utc(departure).timestamp() - now.timestamp()
                if seconds >= -60 * CROSSING_TIME_MINUTES[route_name]:
                    next_departure = min(next_departure, as_utc(departure).timestamp())

    until_warmup = next_departure - now.timestamp() - PRE_DEPARTURE_SECONDS
    if until_warmup <= 0:
        return ACTIVE_SECONDS
    return min(IDLE_SECONDS, until_warmup)


def collect_once(*, persist_history: bool = True) -> dict[str, Any]:
    artifacts, _, history_written, _ = _collect_cycle(
        persist_history,
        persist_departure_positions=persist_history and get_replay_time() is None,
    )
    if history_written:
        extract_sailing_events()
    return artifacts


def _collect_cycle(
    persist_history,
    interval_override=None,
    *,
    persist_departure_positions=False,
    release_sha=None,
    dock_arrival=None,
    position_history=None,
):
    """Fetch WSDOT data and build the live artifacts.

    Raises if vessel or sailing data cannot be fetched so the caller can keep
    serving the previous R2 objects instead of publishing a broken snapshot.
    """
    if position_history is not None:
        position_history.append(None)
    try:
        positions = get_vessel_positions()
    except Exception:
        if dock_arrival is not None:
            dock_arrival.reset()
        raise
    vessel_received_at = current_time()
    if dock_arrival is not None:
        try:
            dock_arrival.observe(positions, vessel_received_at.timestamp())
        except Exception:
            dock_arrival.reset()
            logger.exception("Dock arrival shadow could not read fleet")
    if position_history is not None:
        receipt = vessel_received_at.timestamp()
        previous = position_history[-2] if len(position_history) >= 2 else None
        if previous is None or previous[0] < receipt:
            try:
                position_history[-1] = (
                    receipt,
                    position_disagreement_shadow.observe(positions, receipt),
                )
            except Exception:
                logger.exception("Position-disagreement observation failed")
    if persist_departure_positions:
        try:
            with closing(get_connection()) as conn, conn:
                conn.execute("PRAGMA busy_timeout=100")
                record_departure_positions(conn, positions, vessel_received_at)
        except Exception:
            logger.exception("Failed to archive departure positions")
    vessels = get_vessels_with_delays(positions)

    space_received_at = None
    try:
        terminals = get_sailing_space()
        space_received_at = current_time().timestamp()
    except Exception as e:
        logger.warning(f"Failed to fetch sailing space: {e}")
        terminals = []

    space_lookup = build_sailing_space_lookup(terminals)
    schedule_requested_at = current_time()
    schedules = {
        route["route_id"]: get_schedule_today(
            route["route_id"], now=schedule_requested_at
        )
        for route in ROUTES
    }
    routes_data = get_next_sailings(
        vessel_positions=vessels,
        schedules_by_route=schedules,
        vessel_received_at=vessel_received_at,
    )
    if dock_arrival is not None:
        try:
            dock_arrival.select(routes_data)
        except Exception:
            dock_arrival.reset()
            logger.exception("Dock arrival shadow could not match fleet to forecast")
    generated_at = current_time()
    if dock_arrival is not None:
        dock_arrival.valid_generation(generated_at.timestamp())
    last_updated = generated_at.strftime("%I:%M:%S %p").lstrip("0")

    with closing(get_connection()) as conn:
        outlook = build_outlook(
            conn, routes_data, terminals, int(generated_at.timestamp())
        )

    disagreement = None
    if position_history is not None and position_history[-1] is not None:
        age = generated_at.timestamp() - vessel_received_at.timestamp()
        if 0 <= age <= 180:
            try:
                disagreement = position_disagreement_shadow.candidates(
                    routes_data,
                    outlook,
                    positions,
                    [poll[1] if poll is not None else {} for poll in position_history],
                    generated_at.timestamp(),
                )
            except Exception:
                logger.exception("Position-disagreement shadow failed")
        else:
            position_history[-1] = None
    interval = (
        max(1, interval_override)
        if interval_override is not None
        else poll_interval(generated_at, vessels, schedules, schedule_requested_at)
    )
    processed_routes = process_routes_for_display(routes_data, space_lookup, outlook)
    html = _templates.get_template("next_sailings_fragment.html").render(
        routes=processed_routes,
        last_updated=last_updated,
        drive_on_enabled=True,
        snapshot_time=int(generated_at.timestamp()),
        poll_seconds=interval,
        release_sha=release_sha,
        generated_at=generated_at.isoformat(),
        report_url="/report-prediction-error",
    )
    ferry_data = build_ferry_data(vessels)

    history_written = False
    if persist_history:
        try:
            store_vessels_to_db(vessels, received_at=vessel_received_at)
            if terminals:
                flattened = flatten_sailing_space(terminals)
                store_sailing_space_to_db(next_two_departures_per_route(flattened))
            history_written = True
        except Exception:
            logger.exception(
                "Failed to persist history; live artifacts are still valid"
            )

    service_day = (generated_at.astimezone(PT) - timedelta(hours=3)).date()
    today = [
        row
        for row in timetable_rows(schedules.values())
        if (datetime.fromtimestamp(row["scheduled"], PT) - timedelta(hours=3)).date()
        == service_day
    ]
    artifacts = {
        "outlook.json": {
            "now": int(generated_at.timestamp()),
            "generated_at": generated_at.isoformat(),
            "interval": interval,
            "terminal_space_received_at": space_received_at,
            "day": service_day.isoformat(),
            "sailings": outlook,
            "terminal_waits": load_waits(
                get_db_path().parent / "wsf-bulletins.db", generated_at
            ),
            "today": today,
        },
        "ferry-data.json": ferry_data,
        "next-sailings.html": html,
        "meta.json": {
            "generated_at": generated_at.isoformat(),
            "last_updated": last_updated,
            "alert_trips": {
                sailing["alert_trip"]: {
                    "eta": sailing["alert_eta"],
                    "departed_at": sailing["actual_departure"],
                    "state": sailing["alert_state"],
                    "destination": schedule["arriving_terminal_name"],
                    "vessel": sailing["vessel_name"],
                    "terminal": schedule["departing_terminal_name"],
                }
                for route in processed_routes
                for schedule in route["schedules"]
                for sailing in schedule["sailings"]
                if sailing.get("alert_trip")
            },
            "route_count": len(processed_routes),
            "vessel_count": len(ferry_data),
        },
    }
    if release_sha:
        artifacts["meta.json"]["release_sha"] = release_sha
        artifacts["outlook.json"]["release_sha"] = release_sha
    return (
        artifacts,
        interval,
        history_written,
        (
            positions,
            vessel_received_at.timestamp(),
            space_received_at,
            generated_at.timestamp(),
            disagreement,
        ),
    )


def archive_prediction_issue(
    outlook,
    delay_inputs,
    *,
    dock_arrival=None,
    assignment_history=None,
    simulated=False,
    source="collector",
):
    """Commit one archived outlook and its private prediction comparisons."""
    with closing(get_connection()) as conn, conn:
        record_outlook(conn, outlook["sailings"])
        save_replay(conn, "outlook", outlook["now"], outlook)
        conn.execute(
            "DELETE FROM delay_fill_shadow WHERE observed=?",
            (outlook["now"],),
        )
        conn.execute(
            "DELETE FROM dock_arrival_shadow WHERE observed=?",
            (outlook["now"],),
        )
        conn.execute(
            "DELETE FROM shadow_collection WHERE observed=?", (outlook["now"],)
        )
        conn.execute(
            "DELETE FROM drive_on_replays WHERE artifact=? AND observed=?",
            (DOCKED_ASSIGNMENT_ARTIFACT, outlook["now"]),
        )
        conn.execute(
            "DELETE FROM drive_on_replays WHERE artifact=? AND observed=?",
            (position_disagreement_shadow.ARTIFACT, outlook["now"]),
        )
        conn.execute(
            "DELETE FROM stale_assignment_shadow WHERE observed=?", (outlook["now"],)
        )
        if simulated:
            conn.execute(
                "DELETE FROM outlook_clocks WHERE observed=?",
                (outlook["now"],),
            )
        else:
            positions, received, space_received, generated = delay_inputs[:4]
            conn.execute(
                "INSERT OR REPLACE INTO outlook_clocks VALUES (?,?,?)",
                (outlook["now"], generated, space_received),
            )
            conn.execute(
                """DELETE FROM outlook_clocks WHERE observed < (
                    SELECT MIN(observed) FROM drive_on_replays WHERE artifact='outlook'
                )""",
            )
            fill_status = "completed"
            if space_received is None:
                fill_status = "missing_space_receipt"
            elif not 0 <= generated - space_received <= 180:
                fill_status = "stale_space_receipt"
            conn.execute("SAVEPOINT delay_fill")
            try:
                record_delay_fill(conn, outlook["sailings"], *delay_inputs[:4])
            except Exception:
                fill_status = "write_failed"
                conn.execute("ROLLBACK TO delay_fill")
                logger.exception("Vessel-aware fill shadow log failed")
            finally:
                conn.execute("RELEASE delay_fill")
            conn.execute(
                "INSERT INTO shadow_collection VALUES (?,?,?,?)",
                (outlook["now"], generated, source, fill_status),
            )
            conn.execute("""
                DELETE FROM shadow_collection WHERE observed < (
                    SELECT MIN(observed) FROM drive_on_replays WHERE artifact='outlook'
                )
            """)
            if dock_arrival is not None:
                conn.execute("SAVEPOINT dock_arrival")
                try:
                    dock_arrival.record(conn, outlook, generated)
                except Exception:
                    conn.execute("ROLLBACK TO dock_arrival")
                    logger.exception("Dock arrival shadow log failed")
                finally:
                    conn.execute("RELEASE dock_arrival")
            if (
                source == "collector"
                and len(delay_inputs) > 4
                and delay_inputs[4] is not None
            ):
                conn.execute("SAVEPOINT disagreement_shadow")
                try:
                    save_replay(
                        conn,
                        position_disagreement_shadow.ARTIFACT,
                        outlook["now"],
                        dict(
                            generated=generated,
                            receipt=received,
                            version=position_disagreement_shadow.VERSION,
                            candidates=delay_inputs[4],
                        ),
                    )
                except Exception:
                    conn.execute("ROLLBACK TO disagreement_shadow")
                    logger.exception("Position-disagreement archive failed")
                finally:
                    conn.execute("RELEASE disagreement_shadow")
            if source == "collector" and assignment_history is not None:
                conn.execute("SAVEPOINT stale_assignment")
                try:
                    record_stale_assignment_flags(
                        conn,
                        assignment_history,
                        outlook["sailings"],
                        positions,
                        received,
                        generated,
                    )
                    conn.execute("""
                        DELETE FROM stale_assignment_shadow WHERE observed < (
                            SELECT MIN(observed) FROM drive_on_replays WHERE artifact='outlook'
                        )
                    """)
                except Exception:
                    conn.execute("ROLLBACK TO stale_assignment")
                    assignment_history.frames.clear()
                    logger.exception("Stale assignment shadow log failed")
                finally:
                    conn.execute("RELEASE stale_assignment")
            if source == "collector":
                conn.execute("SAVEPOINT docked_assignment")
                try:
                    record_docked_assignment(
                        conn, outlook, positions, received, generated
                    )
                except Exception:
                    conn.execute("ROLLBACK TO docked_assignment")
                    logger.exception("Kingston assignment shadow log failed")
                finally:
                    conn.execute("RELEASE docked_assignment")


def _artifact_body(content: Any) -> bytes:
    if isinstance(content, str):
        return content.encode("utf-8")
    return json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )


def write_local(artifacts: dict[str, Any], output_dir: Path) -> None:
    """Write artifacts to a local directory for inspection/testing."""
    output_dir.mkdir(parents=True, exist_ok=True)
    for name in artifacts:
        (output_dir / name).write_bytes(_artifact_body(artifacts[name]))


def _build_r2_client():
    account_id = os.getenv("R2_ACCOUNT_ID")
    access_key = os.getenv("R2_ACCESS_KEY_ID")
    secret_key = os.getenv("R2_SECRET_ACCESS_KEY")
    missing = [
        name
        for name, value in (
            ("R2_ACCOUNT_ID", account_id),
            ("R2_ACCESS_KEY_ID", access_key),
            ("R2_SECRET_ACCESS_KEY", secret_key),
        )
        if not value
    ]
    if missing:
        raise RuntimeError(f"Missing R2 environment variables: {', '.join(missing)}")

    endpoint = os.getenv("R2_ENDPOINT") or (
        f"https://{account_id}.r2.cloudflarestorage.com"
    )
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        region_name="auto",
        config=Config(
            signature_version="s3v4",
            connect_timeout=10,
            read_timeout=30,
            retries={"max_attempts": 3, "mode": "standard"},
        ),
    )


class R2Publisher:
    """Publish live artifacts to an R2 bucket."""

    def __init__(
        self,
        *,
        bucket: str,
        prefix: str = "live",
        client: Any | None = None,
    ):
        self.bucket = bucket
        self.prefix = prefix.strip("/")
        self.client = client or _build_r2_client()

    @classmethod
    def from_env(cls) -> "R2Publisher":
        bucket = os.getenv("R2_BUCKET")
        if not bucket:
            raise RuntimeError("Missing R2 environment variable: R2_BUCKET")
        return cls(bucket=bucket, prefix=os.getenv("R2_PREFIX", "live"))

    def publish(self, artifacts: dict[str, Any]) -> None:
        for name in artifacts:
            key = f"{self.prefix}/{name}" if self.prefix else name
            self.client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=_artifact_body(artifacts[name]),
                ContentType=CONTENT_TYPES[name],
                CacheControl=CACHE_CONTROL,
            )


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Publish Next Ferry live artifacts")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run one collection cycle and exit",
    )
    parser.add_argument(
        "--interval",
        type=int,
        help="Override adaptive polling with a fixed interval in seconds",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("live"),
        help="Directory for local artifact copies (default: live)",
    )
    parser.add_argument(
        "--no-upload",
        action="store_true",
        help="Write local artifacts without publishing to R2",
    )
    parser.add_argument(
        "--no-history",
        action="store_true",
        help="Skip SQLite history persistence",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    scenario_path = os.getenv("NEXTFERRY_SCENARIO")
    if scenario_path:
        activate_replay(scenario_path)

    init_db()
    dock_arrival = (
        DockArrivalShadow() if not (args.no_history or scenario_path) else None
    )

    publisher = None if args.no_upload else R2Publisher.from_env()
    push_key = signing_key() if publisher else None
    if publisher:
        logger.info(f"Publishing to R2 bucket {publisher.bucket}/{publisher.prefix}")
    else:
        logger.info(f"R2 upload disabled; writing to {args.output_dir}")

    timetable_executor = ThreadPoolExecutor(max_workers=1)
    alert_executor = ThreadPoolExecutor(max_workers=1)
    alert_job = None
    next_timetable = 0.0
    timetable_job = None

    def publish_week():
        if not args.no_history:
            try:
                with closing(get_connection()) as conn:
                    daily_report(
                        conn, current_time(), get_db_path().parent / "backtests"
                    )
            except Exception:
                logger.exception("Daily drive-on backtest failed")
        with closing(get_connection()) as conn:
            week = {"timetable.json": build_week(None if get_replay_time() else conn)}
        write_local(week, args.output_dir)
        if publisher:
            publisher.publish(week)
        if not args.no_history:
            with closing(get_connection()) as conn, conn:
                save_replay(
                    conn,
                    "timetable",
                    int(current_time().timestamp()),
                    week["timetable.json"],
                )

    def collect_public_history():
        directory = get_db_path().parent
        for collect, filename in [
            (archive_bulletins, "wsf-bulletins.db"),
            (archive_cameras, "kingston-cameras.db"),
            (archive_service_posts, "wsf-service-posts.db"),
        ]:
            try:
                collect(directory / filename)
            except Exception:
                logger.exception("Public observation archive failed for %s", filename)

    try:
        release_sha = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=_TEMPLATE_DIR.parent,
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=10,
        ).strip()
    except (
        FileNotFoundError,
        subprocess.CalledProcessError,
        subprocess.TimeoutExpired,
    ):
        release_sha = None

    history_executor = ThreadPoolExecutor(max_workers=1)
    public_history_job = None
    next_public_history = 0.0
    next_history = 0.0
    positions_for_shadow: deque[tuple[float, dict] | None] | None = (
        deque(maxlen=4) if not args.no_history and not scenario_path else None
    )
    assignment_history = AssignmentHistory()
    while True:
        started = time.monotonic()
        interval = ACTIVE_SECONDS
        if public_history_job and public_history_job.done():
            try:
                public_history_job.result()
            except Exception:
                logger.exception("Public history worker failed")
            public_history_job = None
        if (
            not args.once
            and not args.no_history
            and not scenario_path
            and public_history_job is None
            and started >= next_public_history
        ):
            public_history_job = history_executor.submit(collect_public_history)
            next_public_history = started + 300
        if timetable_job and timetable_job.done():
            try:
                timetable_job.result()
                next_timetable = started + 3600
            except Exception:
                logger.exception("Timetable refresh failed")
                next_timetable = started + 300
            timetable_job = None
        if timetable_job is None and started >= next_timetable and not args.once:
            timetable_job = timetable_executor.submit(publish_week)
        try:
            watchdog = (
                refresh_watchdog("Cloudflare collector publication")
                if publisher and not args.once and not scenario_path
                else nullcontext()
            )
            with watchdog:
                artifacts, suggested_interval, history_written, delay_inputs = (
                    _collect_cycle(
                        not args.no_history and started >= next_history,
                        args.interval,
                        persist_departure_positions=not args.no_history
                        and not scenario_path,
                        release_sha=release_sha,
                        dock_arrival=dock_arrival,
                        position_history=positions_for_shadow,
                    )
                )
                if history_written:
                    next_history = started + HISTORY_SECONDS
                if push_key:
                    artifacts["meta.json"]["push_key"] = public_key(push_key)
                write_local(artifacts, args.output_dir)
                if publisher:
                    publisher.publish(artifacts)
                    if alert_job is None or alert_job.done():
                        if alert_job:
                            try:
                                alert_job.result()
                            except Exception as exc:
                                logger.warning(
                                    "Alert dispatch incomplete (%s)", type(exc).__name__
                                )
                        alert_job = alert_executor.submit(
                            dispatch,
                            publisher,
                            push_key,
                            artifacts["meta.json"],
                            time.time,
                        )
                if not args.no_history:
                    archive_prediction_issue(
                        artifacts["outlook.json"],
                        delay_inputs,
                        dock_arrival=dock_arrival,
                        assignment_history=assignment_history,
                        simulated=bool(scenario_path),
                    )
                if history_written:
                    try:
                        extract_sailing_events()
                    except Exception:
                        logger.exception(
                            "Sailing event extraction failed; will retry next history cycle"
                        )
                interval = suggested_interval
                logger.info(
                    "Published %s vessels across %s routes",
                    artifacts["meta.json"]["vessel_count"],
                    artifacts["meta.json"]["route_count"],
                )
        except Exception:
            assignment_history = AssignmentHistory()
            logger.exception("Collection cycle failed; keeping previous artifacts")

        if args.once:
            if alert_job:
                alert_job.result()
            break
        if args.interval is not None:
            time.sleep(max(1, args.interval))
        else:
            time.sleep(max(1, started + interval - time.monotonic()))


if __name__ == "__main__":
    main()
