"""Capture a snapshot of WSDOT API responses for replay.

Saves the raw JSON from all three WSDOT endpoints (vessels, schedules,
sailing space) plus a timestamp into a single file under scenarios/.

Usage:
    uv run python -m scripts.capture_scenario
    uv run python -m scripts.capture_scenario --name rush-hour
"""

import argparse
import json
import os
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

from backend.config import ROUTES
from scripts.check_publication_timing import fetch, fetch_json

load_dotenv()

PT = ZoneInfo("America/Los_Angeles")
API_KEY = os.getenv("WSDOT_API_KEY")
BASE = "https://www.wsdot.wa.gov/ferries/api"

ROUTE_IDS = [r["route_id"] for r in ROUTES]

TIMEOUT = 30


def capture():
    if not API_KEY:
        raise SystemExit("WSDOT_API_KEY not set — add it to .env")

    now = datetime.now(tz=PT)
    print(f"Capturing WSDOT data at {now.isoformat()}")

    # Vessels
    resp = requests.get(
        f"{BASE}/vessels/rest/vessellocations?apiaccesscode={API_KEY}", timeout=TIMEOUT
    )
    resp.raise_for_status()
    vessels = resp.json()
    print(f"  Vessels: {len(vessels)}")

    # Schedules (one per route)
    schedules = {}
    for route_id in ROUTE_IDS:
        resp = requests.get(
            f"{BASE}/schedule/rest/scheduletoday/{route_id}/false?apiaccesscode={API_KEY}",
            timeout=TIMEOUT,
        )
        resp.raise_for_status()
        schedules[str(route_id)] = resp.json()
        combos = schedules[str(route_id)].get("TerminalCombos", [])
        total_sailings = sum(len(c.get("Times", [])) for c in combos)
        print(f"  Schedule route {route_id}: {total_sailings} sailings")

    # Sailing space
    resp = requests.get(
        f"{BASE}/terminals/rest/terminalsailingspace?apiaccesscode={API_KEY}",
        timeout=TIMEOUT,
    )
    resp.raise_for_status()
    sailing_space = resp.json()
    print(f"  Sailing space: {len(sailing_space)} terminals")

    scenario = {
        "captured_at": now.isoformat(),
        "vessels": vessels,
        "schedules": schedules,
        "sailing_space": sailing_space,
    }

    return scenario, now


def capture_window(polls, every, board_url=None):
    if not API_KEY:
        raise SystemExit("WSDOT_API_KEY not set — add it to .env")
    params = {"apiaccesscode": API_KEY}
    yield {
        "schedule_receipts": {
            str(route): fetch_json(
                f"{BASE}/schedule/rest/scheduletoday/{route}/false",
                expected=dict,
                params=params,
            )
            for route in ROUTE_IDS
        }
    }
    for index in range(polls):
        started = time.monotonic()
        row = {}
        if board_url:
            row = dict(
                source=board_url,
                outlook=fetch(board_url, "outlook"),
                fleet=fetch_json(f"{board_url}/ferry-data", expected=list),
            )
        row["vessels_wsf"] = fetch_json(
            f"{BASE}/vessels/rest/vessellocations", expected=list, params=params
        )
        row["terminal_space"] = fetch_json(
            f"{BASE}/terminals/rest/terminalsailingspace", expected=list, params=params
        )
        yield row
        if index + 1 < polls:
            time.sleep(max(0, started + every - time.monotonic()))


def main():
    parser = argparse.ArgumentParser(description="Capture WSDOT API snapshot")
    parser.add_argument("--name", help="Scenario name (default: timestamp)")
    parser.add_argument("--polls", type=int, help="Emit clocked WSF receipts as NDJSON")
    parser.add_argument(
        "--every", type=int, default=30, help="Seconds between clocked polls"
    )
    parser.add_argument(
        "--board-url",
        help="Also read the public outlook and fleet on each clocked poll",
    )
    args = parser.parse_args()
    if args.polls is not None:
        if args.name or args.polls < 1 or args.every < 15:
            parser.error(
                "Clocked capture requires positive polls, at least 15 seconds, and no --name"
            )
        for row in capture_window(
            args.polls,
            args.every,
            args.board_url.rstrip("/") if args.board_url else None,
        ):
            print(json.dumps(row, separators=(",", ":")), flush=True)
        return
    if args.board_url:
        parser.error("--board-url requires --polls")
    scenario, now = capture()

    filename = f"{args.name}.json" if args.name else now.strftime("%Y-%m-%dT%H_%M.json")

    out_dir = Path(__file__).parent.parent / "scenarios"
    out_dir.mkdir(exist_ok=True)
    out_path = out_dir / filename

    with open(out_path, "w") as f:
        json.dump(scenario, f, indent=2)

    print(f"\nSaved: {out_path}")
    print(f"Replay: NEXTFERRY_SCENARIO={out_path} uvicorn backend.main:app --reload")


if __name__ == "__main__":
    main()
