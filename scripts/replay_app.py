"""Run the rider app locally with deterministic multi-route replay data.

    uv run python -m scripts.replay_app

The selector at the bottom switches the schedule, predictions, map and timetable
together. Cases include simulations and a labeled historical reconstruction.
"""

import argparse
import json
import os
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from backend.collector import collect_once, write_local
from backend.database import get_connection, init_db
from backend.next_sailings import CACHED_DELAYS
from backend.replay import activate_replay
from backend.utils import parse_ms_date
from tests.scenarios import (
    scenario_at_dock_overdue,
    scenario_en_route_delayed,
    scenario_just_departed,
    scenario_multi_route,
    scenario_null_fields,
    scenario_schedule_reset,
    scenario_wenatchee_late_night,
)


def overnight_case():
    fixture = (
        Path(__file__).resolve().parents[1] / "tests/fixtures/overnight-2026-12-02.json"
    )
    return json.loads(fixture.read_text())


CASES = {
    "overdue": ("At dock · 50 min late", scenario_at_dock_overdue),
    "schedule-reset": (
        "Schedule reset · three cancelled sailings",
        scenario_schedule_reset,
    ),
    "filling": ("Loading · filling quickly", scenario_multi_route),
    "crossing": ("Underway · delayed crossing", scenario_en_route_delayed),
    "departed": ("Just departed · on time", scenario_just_departed),
    "missing": ("Underway · timing unavailable", scenario_null_fields),
    "overnight": ("Tacoma · Dec 2 after midnight", overnight_case),
    "wenatchee": (
        "Wenatchee · Nov 28 late-night reconstruction",
        scenario_wenatchee_late_night,
    ),
}


def snapshot(case, folder):
    _, make_case = CASES[case]
    raw = make_case()
    # Include the second route only when its observations share this capture clock.
    if case != "filling":
        other = scenario_multi_route()
        if other["captured_at"] == raw["captured_at"]:
            raw["vessels"].extend(
                v for v in other["vessels"] if "ed-king" in v["OpRouteAbbrev"]
            )
            raw["schedules"][6] = other["schedules"][6]

    vessel = raw["vessels"][0]
    origin, dest = vessel["DepartingTerminalID"], vessel["ArrivingTerminalID"]
    count = 12 if case == "filling" else 1
    if case == "filling":
        raw["sailing_space"] = [
            {
                "TerminalID": origin,
                "TerminalName": vessel["DepartingTerminalName"],
                "DepartingSpaces": [
                    {
                        "Departure": vessel["ScheduledDeparture"],
                        "IsCancelled": False,
                        "VesselID": vessel["VesselID"],
                        "VesselName": vessel["VesselName"],
                        "MaxSpaceCount": 188,
                        "SpaceForArrivalTerminals": [
                            {
                                "TerminalID": dest,
                                "TerminalName": vessel["ArrivingTerminalName"],
                                "ReservableSpaceCount": 0,
                                "DriveUpSpaceCount": count,
                                "MaxSpaceCount": 188,
                            }
                        ],
                    }
                ],
            }
        ]
    with closing(get_connection()) as conn:
        conn.execute("DELETE FROM drive_on_history")
        if case in {"overdue", "filling"}:
            scheduled = int(parse_ms_date(vessel["ScheduledDeparture"]).timestamp())
            now = int(parse_ms_date(vessel["TimeStamp"]).timestamp())
            last_seen = min(now, scheduled - 60)
            for earlier in range(4):
                conn.execute(
                    "INSERT INTO drive_on_history "
                    "(origin,destination,scheduled,vessel,observed,remaining,capacity) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (
                        origin,
                        dest,
                        scheduled,
                        vessel["VesselName"],
                        last_seen - earlier * 300,
                        count + earlier * 15,
                        188,
                    ),
                )
        conn.executemany(
            "INSERT INTO drive_on_history (origin,destination,scheduled,vessel,observed,remaining,capacity,availability)"
            " VALUES(:origin,:destination,:scheduled,:vessel,:observed,:remaining,:capacity,'reported')",
            raw.get("space_history", []),
        )
        conn.commit()
    path = folder / f"{case}.json"
    path.write_text(json.dumps(raw))
    activate_replay(str(path))
    CACHED_DELAYS.clear()
    result = collect_once(persist_history=False)
    live = result["outlook.json"]
    if case in {"wenatchee", "overnight"}:
        result["timetable.json"] = {"days": {live["day"]: live["today"]}}
        return result
    # The integration fixtures describe one service day. Repeat that service
    # pattern for the planning preview, keeping all dates on its replay clock.
    today = date.fromisoformat(live["day"])
    result["timetable.json"] = {
        "days": {
            (today + timedelta(days=i)).isoformat(): [
                {
                    **s,
                    "scheduled": s["scheduled"] + 86400 * i,
                    **(
                        {"scheduled_arrival": s["scheduled_arrival"] + 86400 * i}
                        if "scheduled_arrival" in s
                        else {}
                    ),
                }
                for s in live["today"]
            ]
            for i in range(-1, 7)
        }
    }
    return result


def preview_app(folder, vendor=None):
    os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = str(folder)
    init_db()
    snapshots = {key: snapshot(key, folder) for key in CASES}
    # The production shell checks local artifact availability in FastAPI mode.
    write_local(snapshots["overdue"], folder)
    os.environ["NEXTFERRY_LIVE_DIR"] = str(folder)
    from backend.main import app as rider_app

    app = FastAPI()
    routes = {"/next-sailings": "next-sailings.html", "/ferry-data": "ferry-data.json"}

    if vendor:
        app.mount("/_replay/assets", StaticFiles(directory=vendor))

    @app.middleware("http")
    async def replay(request: Request, call_next):
        case = request.query_params.get(
            "replay", request.cookies.get("replay", "overdue")
        )
        if case not in snapshots:
            return Response("Unknown replay", status_code=400)
        sample = snapshots[case]
        path = request.url.path
        artifact = routes.get(path) or path.removeprefix("/live/")
        if artifact in sample:
            value = sample[artifact]
            response = (
                HTMLResponse(value) if isinstance(value, str) else JSONResponse(value)
            )
        else:
            response = await call_next(request)
            if (
                path in {"/", "/map", "/drive-on", "/timetable"}
                and response.status_code == 200
            ):
                html = b"".join(
                    [part async for part in response.body_iterator]
                ).decode()
                now = sample["outlook.json"]["now"]
                bainbridge_origin = case in {"crossing", "wenatchee", "overnight"}
                clock = f"""<script>window.NEXTFERRY_REPLAY_NOW={now};
if (new URLSearchParams(location.search).has("replay") || sessionStorage.getItem("replay-case") !== "{case}") {{
  const dirs = JSON.parse(localStorage.getItem("nextferry_direction") || "{{}}");
  dirs["Seattle - Bainbridge"] = "{"Bainbridge Island" if bainbridge_origin else "Seattle"}";
  localStorage.setItem("nextferry_direction", JSON.stringify(dirs));
  sessionStorage.setItem("nextferry_origin", "{"3" if bainbridge_origin else "7"}");
  sessionStorage.removeItem("nextferry_sailings_view");
  sessionStorage.setItem("replay-case", "{case}");
}}
</script>"""
                options = "".join(
                    f'<option value="{key}" {"selected" if key == case else ""}>{label}</option>'
                    for key, (label, _) in CASES.items()
                )
                note = (
                    " Reconstructed from the 10:49 PM Pacific snapshot. Departure estimates are calculated; "
                    "scheduled arrival times and map positions were unavailable."
                    if case == "wenatchee"
                    else ""
                )
                controls = f"""<style>
.replay-controls {{padding: 1.5rem; text-align:center; font-size: 0.85rem}}
body:has(.map-container) .replay-controls {{position:fixed; z-index:3; bottom:1.5rem; right:.75rem; background:white; color:#17384e; padding:0.5rem 0.75rem;
border-radius:0.5rem; white-space:nowrap}}
@media (max-width:768px) {{
 body:has(.replay-controls) .ferry-info-panel {{bottom:4.5rem}}
 body:has(.replay-controls) .map-notice {{bottom:4.5rem}}
}}
</style><footer class="replay-controls">
<label>Replay <select onchange="const url=new window.URL(window.location.href);url.search='';url.searchParams.set('replay',this.value);window.location.href=url.href">{options}</select></label>{note}</footer>"""
                html = html.replace("</head>", clock + "</head>").replace(
                    "</body>", controls + "</body>"
                )
                if vendor:
                    html = html.replace(
                        "https://unpkg.com/htmx.org@1.9.10",
                        "/_replay/assets/htmx.min.js",
                    )
                    html = html.replace(
                        "https://unpkg.com/leaflet@1.9.4/dist/", "/_replay/assets/"
                    )
                response = HTMLResponse(html)
        if request.query_params.get("replay"):
            response.set_cookie("replay", case, samesite="strict")
        response.headers["Cache-Control"] = "no-store"
        return response

    app.mount("/", rider_app)
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--vendor-dir",
        type=Path,
        help="Local copies of htmx.min.js (1.9.10) and leaflet.js/.css (1.9.4)",
    )
    args = parser.parse_args()
    with TemporaryDirectory(prefix="nextferry-replay-") as tmp:
        uvicorn.run(
            preview_app(Path(tmp), args.vendor_dir), host="127.0.0.1", port=args.port
        )


if __name__ == "__main__":
    main()
