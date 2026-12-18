import asyncio
import contextlib
import hashlib
import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .data_collector import collect_data
from .database import (
    get_connection,
    get_metrics_data,
    get_sailing_event_count,
    get_snapshot_count,
    init_db,
)
from .display_processing import process_routes_for_display
from .drive_on import build_outlook
from .dwell_predictor import dwell_predictor
from .fill_predictor import fill_predictor
from .live_data import build_ferry_data
from .metrics import track_request
from .next_sailings import (
    CACHED_DELAYS,
    get_last_predictions,
    get_next_sailings,
    get_vessels_with_delays,
)
from .refresh_watchdog import refresh_watchdog
from .replay import activate_replay, current_time, get_replay_time
from .sailing_space import build_sailing_space_lookup
from .wsdot_client import get_sailing_space

logger = logging.getLogger(__name__)
GITHUB_NEW_ISSUE_URL = "https://github.com/andrewjoelpeters/nextferry/issues/new"

# Global caches - shared by all users
_sailings_cache: dict[str, Any] | None = None


def _build_sailings_cache() -> dict[str, Any]:
    routes = get_next_sailings()
    try:
        terminals = get_sailing_space()
    except Exception as exc:
        logger.warning("Failed to fetch sailing space: %s", exc)
        terminals = []
    now = current_time()
    stamp = int(now.timestamp())
    with contextlib.closing(get_connection()) as conn:
        rows = build_outlook(conn, routes, terminals, stamp)
    return {
        "routes": process_routes_for_display(
            routes, build_sailing_space_lookup(terminals), rows
        ),
        "last_updated": now.strftime("%I:%M:%S %p").lstrip("0"),
        "cached_at": now,
        "snapshot_time": stamp,
        "poll_seconds": 30,
    }


async def update_sailings_cache():
    """Background task to update sailings cache every 30 seconds"""
    global _sailings_cache

    while True:
        try:
            logger.info("Updating shared sailings cache")

            with refresh_watchdog("Railway board refresh"):
                _sailings_cache = await asyncio.to_thread(_build_sailings_cache)
            logger.info("Cache updated with %d routes", len(_sailings_cache["routes"]))

        except Exception as e:
            logger.error(f"Error updating sailings cache: {e}")

        await asyncio.sleep(30)


async def retrain_fill_model_daily():
    """Background task to load/train fill risk + dwell models, then retrain daily at 2 AM Pacific."""
    logger.info("Attempting to load saved fill risk model...")
    fill_predictor.load()

    if not fill_predictor.is_trained:
        logger.info("No fill risk model found, attempting background train...")
        try:
            if fill_predictor.train():
                fill_predictor.save()
                logger.info(
                    f"Initial fill risk model trained on {fill_predictor.training_data_size} sailings"
                )
            else:
                logger.info("Fill risk training skipped (insufficient data)")
        except Exception as e:
            logger.error(f"Initial fill risk training failed: {e}")

    logger.info("Attempting to load saved dwell model...")
    dwell_predictor.load()
    if not dwell_predictor.is_trained:
        logger.info("No dwell model found, attempting background train...")
        try:
            if dwell_predictor.train():
                dwell_predictor.save()
                logger.info(
                    f"Initial dwell model trained on {dwell_predictor.training_data_size} sailings"
                )
            else:
                logger.info("Dwell training skipped (insufficient data)")
        except Exception as e:
            logger.error(f"Initial dwell training failed: {e}")

    while True:
        try:
            now = datetime.now(tz=ZoneInfo("America/Los_Angeles"))
            next_2am = now.replace(hour=2, minute=0, second=0, microsecond=0)
            if now.hour >= 2:
                next_2am += timedelta(days=1)
            wait_seconds = (next_2am - now).total_seconds()

            logger.info(
                f"Next fill model retrain scheduled in {wait_seconds / 3600:.1f} hours"
            )
            await asyncio.sleep(wait_seconds)

            logger.info("Starting daily fill model retraining...")
            if fill_predictor.train():
                fill_predictor.save()
                logger.info(
                    f"Fill risk model retrained on {fill_predictor.training_data_size} sailings"
                )
            if dwell_predictor.train():
                dwell_predictor.save()
                logger.info(
                    f"Dwell model retrained on {dwell_predictor.training_data_size} sailings"
                )

        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"Fill model retraining failed: {e}")
            await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Initialize database
    logger.info("Initializing database")
    init_db()

    # Check for replay mode (serve captured WSDOT data instead of live API)
    scenario_path = os.getenv("NEXTFERRY_SCENARIO")
    is_replay = bool(scenario_path or get_replay_time())
    if scenario_path and not get_replay_time():
        activate_replay(scenario_path)

    tasks = []

    # Start background tasks on startup
    logger.info("Starting sailings cache background task")
    tasks.append(asyncio.create_task(update_sailings_cache()))

    if not is_replay:
        # In replay mode, skip data collection and model retraining
        logger.info("Starting data collector background tasks")
        tasks.append(asyncio.create_task(collect_data()))

        logger.info("Starting fill + dwell model retraining task")
        tasks.append(asyncio.create_task(retrain_fill_model_daily()))
    else:
        logger.info("Replay mode: skipping data collector and model retraining")

    yield

    # Clean shutdown
    logger.info("Shutting down background tasks")
    for task in tasks:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


app = FastAPI(lifespan=lifespan)


@app.middleware("http")
async def metrics_middleware(request: Request, call_next):
    """Track page views for user metrics."""
    response = await call_next(request)
    if response.status_code == 200:
        track_request(
            path=request.url.path,
            client_ip=request.client.host if request.client else "unknown",
            user_agent_str=request.headers.get("user-agent", ""),
            referrer=request.headers.get("referer"),
        )
    return response


app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")


def _compute_asset_version() -> str:
    """Hash local static assets to produce a short cache-busting token."""
    h = hashlib.md5()
    for name in sorted(["style.css", "alerts.js", "space-history.js"]):
        p = Path("static") / name
        if p.exists():
            h.update(p.read_bytes())
    return h.hexdigest()[:8]


ASSET_VERSION = _compute_asset_version()
templates.env.globals["asset_version"] = ASSET_VERSION


def _serialize_report_value(value: Any) -> Any:
    """Recursively convert datetimes to ISO strings for JSON-safe report data."""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _serialize_report_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_serialize_report_value(v) for v in value]
    return value


def _find_prediction_report_context(
    vessel_name: str | None,
    scheduled_departure: str,
    departing_terminal: str,
    arriving_terminal: str,
) -> dict[str, Any] | None:
    """Return matching prediction-debug context for a reported sailing.

    Searches the latest cached prediction records for an exact sailing match and,
    if that fails, falls back to returning the broader vessel-level context.
    Returns None when no relevant prediction context is available.
    """
    last_predictions = list(get_last_predictions().values())
    candidate_predictions = (
        [p for p in last_predictions if p.get("vessel_name") == vessel_name]
        if vessel_name
        else last_predictions
    )

    for vessel_prediction in candidate_predictions:
        for sailing in vessel_prediction.get("sailings", []):
            if (
                sailing.get("scheduled_departure") == scheduled_departure
                and sailing.get("departing") == departing_terminal
                and sailing.get("arriving") == arriving_terminal
            ):
                return {
                    "vessel_id": vessel_prediction.get("vessel_id"),
                    "vessel_name": vessel_prediction.get("vessel_name"),
                    "matched_sailing": sailing,
                    "all_vessel_sailings": vessel_prediction.get("sailings", []),
                }

    if candidate_predictions:
        vessel_prediction = candidate_predictions[0]
        return {
            "vessel_id": vessel_prediction.get("vessel_id"),
            "vessel_name": vessel_prediction.get("vessel_name"),
            "matched_sailing": None,
            "all_vessel_sailings": vessel_prediction.get("sailings", []),
        }

    return None


def _build_prediction_report_url(
    route_name: str,
    departing_terminal: str,
    arriving_terminal: str,
    scheduled_departure: str,
    displayed_time: str,
    time_until: str,
    last_updated: str,
    vessel_name: str | None = None,
    delay_text: str | None = None,
    referrer: str | None = None,
) -> str:
    """Build the GitHub issue URL for a prediction-error report.

    The issue includes what the user saw in the UI along with the app's latest
    cached prediction-debug context so the report is actionable to developers.
    """
    replay_time = get_replay_time()
    try:
        scheduled_departure_label = datetime.fromisoformat(
            scheduled_departure
        ).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        logger.debug(
            "Using raw scheduled departure in prediction report title: %s",
            scheduled_departure,
        )
        # Keep the raw value in the issue title if the browser sends an
        # unexpected format so the report still goes through.
        scheduled_departure_label = scheduled_departure

    report_context = {
        "reported_at": current_time().isoformat(),
        "referrer": referrer,
        "replay_time": _serialize_report_value(replay_time),
        "sailings_cache": (
            {
                "last_updated": _sailings_cache.get("last_updated"),
                "cached_at": _sailings_cache.get("cached_at"),
                "routes": _sailings_cache.get("routes"),
            }
            if _sailings_cache
            else None
        ),
        "reported_sailing": {
            "route_name": route_name,
            "departing_terminal": departing_terminal,
            "arriving_terminal": arriving_terminal,
            "scheduled_departure": scheduled_departure,
            "displayed_time": displayed_time,
            "time_until": time_until,
            "delay_text": delay_text,
            "vessel_name": vessel_name,
            "last_updated_on_page": last_updated,
        },
        "prediction_debug": _find_prediction_report_context(
            vessel_name=vessel_name,
            scheduled_departure=scheduled_departure,
            departing_terminal=departing_terminal,
            arriving_terminal=arriving_terminal,
        ),
    }

    issue_title = (
        f"Prediction error: {route_name} {departing_terminal} → "
        f"{arriving_terminal} {scheduled_departure_label}"
    )

    # GitHub enforces a URL length limit; build the URL and fall back to
    # progressively smaller representations when the full context is too long.
    _GITHUB_URL_MAX_LENGTH = 8000

    def _make_url(ctx: dict, indent: int | None) -> str:
        body = "\n".join(
            [
                "## What looked wrong?",
                "",
                "<!-- Please briefly describe what you expected to see instead. -->",
                "",
                "## Captured app context",
                "```json",
                json.dumps(
                    _serialize_report_value(ctx),
                    indent=indent,
                    sort_keys=True,
                    ensure_ascii=False,
                ),
                "```",
            ]
        )
        return (
            f"{GITHUB_NEW_ISSUE_URL}?{urlencode({'title': issue_title, 'body': body})}"
        )

    # 1. Preferred: indented JSON for readability.
    url = _make_url(report_context, indent=2)
    if len(url) <= _GITHUB_URL_MAX_LENGTH:
        return url

    # 2. Compact JSON removes whitespace (~40 % smaller).
    url = _make_url(report_context, indent=None)
    if len(url) <= _GITHUB_URL_MAX_LENGTH:
        return url

    # 3. Drop the full routes listing (largest part) and note the omission.
    if report_context.get("sailings_cache"):
        trimmed_cache = {
            k: v for k, v in report_context["sailings_cache"].items() if k != "routes"
        }
        trimmed_cache["routes_omitted"] = "omitted: URL length limit"
        trimmed_context = {**report_context, "sailings_cache": trimmed_cache}
    else:
        trimmed_context = report_context
    return _make_url(trimmed_context, indent=None)


@app.get("/sw.js")
async def service_worker():
    """Serve service worker from root scope for full app control"""
    return FileResponse(
        "static/sw.js",
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache"},
    )


def collector_output():
    return Path(os.getenv("NEXTFERRY_LIVE_DIR", "live"))


# Grace period for the move to the Cloudflare-hosted origin. Set
# NEXTFERRY_MOVED_TO (new origin URL) on the old Railway deployment only;
# when unset, page routes serve the app as before. Until the grace date,
# page routes show a "moved" interstitial asking users to re-install the
# PWA and re-enable alerts on the new origin (installed PWAs and push
# subscriptions are origin-bound and cannot migrate). After it, page
# routes redirect straight to the new origin. API, fragment, debug and
# health routes are unaffected either way.
MOVED_GRACE_UNTIL_DEFAULT = "2027-03-12"


def moved_response(request: Request):
    new_origin = os.getenv("NEXTFERRY_MOVED_TO", "").rstrip("/")
    if not new_origin:
        return None
    new_url = new_origin + request.url.path
    if request.url.query:
        new_url += f"?{request.url.query}"
    try:
        until = date.fromisoformat(
            os.getenv("NEXTFERRY_MOVED_UNTIL", MOVED_GRACE_UNTIL_DEFAULT)
        )
    except ValueError:
        until = date.fromisoformat(MOVED_GRACE_UNTIL_DEFAULT)
    if date.today() > until:
        return RedirectResponse(new_url, status_code=301)
    return templates.TemplateResponse(
        "moved.html", {"request": request, "new_url": new_url}
    )


@app.get("/drive-on", response_class=HTMLResponse)
async def drive_on_page(request: Request):
    moved = moved_response(request)
    if moved is not None:
        return moved
    return templates.TemplateResponse(
        "index.html",
        {"request": request, "view": "timetable", "drive_on_enabled": True},
    )


@app.get("/map", response_class=HTMLResponse)
async def map_page(request: Request):
    moved = moved_response(request)
    if moved is not None:
        return moved
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "view": "map",
            "drive_on_enabled": (collector_output() / "outlook.json").is_file(),
        },
    )


@app.get("/live/{artifact}")
async def drive_on_data(artifact: str):
    if artifact not in {"outlook.json", "timetable.json"}:
        raise HTTPException(404)
    path = collector_output() / artifact
    if not path.is_file():
        raise HTTPException(503, "Collector snapshot unavailable")
    return FileResponse(
        path, media_type="application/json", headers={"Cache-Control": "no-cache"}
    )


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    """Serve the main page"""
    moved = moved_response(request)
    if moved is not None:
        return moved
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "drive_on_enabled": (collector_output() / "outlook.json").is_file(),
        },
    )


@app.get("/next-sailings", response_class=HTMLResponse)
async def get_next_sailings_html(request: Request):
    """Return cached sailings data - same for all users"""
    logger.info("Serving shared sailings cache")

    try:
        cache = (
            _sailings_cache
            if _sailings_cache is not None
            else await asyncio.to_thread(_build_sailings_cache)
        )
    except Exception as exc:
        return templates.TemplateResponse(
            "error_fragment.html", {"request": request, "error": str(exc)}
        )

    replay_time = get_replay_time()
    return templates.TemplateResponse(
        "next_sailings_fragment.html",
        {
            **cache,
            "request": request,
            "replay_now": int(replay_time.timestamp()) if replay_time else None,
            "drive_on_enabled": (collector_output() / "outlook.json").is_file(),
        },
    )


@app.get("/map-tab", response_class=HTMLResponse)
async def get_map_tab(request: Request):
    """Return the map tab content"""
    return templates.TemplateResponse("map_fragment.html", {"request": request})


@app.get("/ferry-data")
async def get_ferry_positions():
    """Return enriched ferry position data as JSON for the map"""
    try:
        return build_ferry_data(get_vessels_with_delays())
    except Exception as e:
        return {"error": str(e)}


@app.get("/sailings-tab", response_class=HTMLResponse)
async def get_sailings_tab(request: Request):
    """Return the sailings tab content."""
    return templates.TemplateResponse(
        "sailings_tab_fragment.html", {"request": request}
    )


@app.post("/report-prediction-error", name="report_prediction_error")
async def report_prediction_error(
    request: Request,
    route_name: str = Form(...),
    departing_terminal: str = Form(...),
    arriving_terminal: str = Form(...),
    scheduled_departure: str = Form(...),
    displayed_time: str = Form(...),
    time_until: str = Form(...),
    last_updated: str = Form(...),
    vessel_name: str | None = Form(None),
    delay_text: str | None = Form(None),
):
    """Prefill a GitHub issue with the current prediction context."""
    return templates.TemplateResponse(
        "report_prediction_error.html",
        {
            "request": request,
            "issue_url": _build_prediction_report_url(
                route_name=route_name,
                departing_terminal=departing_terminal,
                arriving_terminal=arriving_terminal,
                scheduled_departure=scheduled_departure,
                displayed_time=displayed_time,
                time_until=time_until,
                last_updated=last_updated,
                vessel_name=vessel_name,
                delay_text=delay_text,
                referrer=request.headers.get("referer"),
            ),
        },
    )


@app.get("/metrics-data")
async def get_metrics_data_endpoint(days: int = 30):
    """Return user metrics as JSON."""
    return get_metrics_data(days=days)


@app.get("/health/ready", status_code=204)
async def ready():
    if (
        _sailings_cache is None
        or (current_time() - _sailings_cache["cached_at"]).total_seconds() > 120
    ):
        raise HTTPException(status_code=503, detail="Sailings cache is not fresh")


@app.get("/debug/cache-status")
async def debug_cache_status():
    """Debug endpoint to check cache status"""
    if _sailings_cache is None:
        return {"status": "Cache not initialized"}

    cache_age_seconds = (current_time() - _sailings_cache["cached_at"]).total_seconds()
    return {
        "status": "Cache active",
        "last_updated": _sailings_cache["last_updated"],
        "cache_age_seconds": cache_age_seconds,
        "routes_count": len(_sailings_cache["routes"]),
        "cached_delays": {
            route: {position: delay for position, (_, _, delay) in entries.items()}
            for route, entries in CACHED_DELAYS.items()
        },
    }


@app.get("/debug/model-status")
async def debug_model_status():
    """Debug endpoint showing model status."""
    return {
        "fill_risk_model": {
            "is_trained": fill_predictor.is_trained,
            "last_trained": (
                fill_predictor.last_trained.isoformat()
                if fill_predictor.last_trained
                else None
            ),
            "training_data_size": fill_predictor.training_data_size,
            "fill_rate": fill_predictor.fill_rate,
        },
        "dwell_model": {
            "is_trained": dwell_predictor.is_trained,
            "last_trained": (
                dwell_predictor.last_trained.isoformat()
                if dwell_predictor.last_trained
                else None
            ),
            "training_data_size": dwell_predictor.training_data_size,
        },
        "database": {
            "snapshot_count": get_snapshot_count(),
            "sailing_event_count": get_sailing_event_count(),
        },
    }


@app.get("/debug/predictions")
async def debug_predictions():
    """Show the most recent predictions for all vessels on active routes.

    Each vessel entry contains every sailing prediction from the last cache
    cycle (~30s), including:
    - source: which model made the prediction (dock_model, en_route_model,
      fallback_flat)
    - inputs: the full feature dict passed to the model
    - prediction: the model output (delay, lower_bound, upper_bound)
    """
    return get_last_predictions()
