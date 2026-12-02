"""Save published forecasts and vessel observations from a public client."""

import argparse
import json
import time
from pathlib import Path

from backend.bulletin_history import archive_bulletins
from backend.wsdot_client import APIAccessCode
from scripts.check_publication_timing import fetch


def capture(base):
    outlook = fetch(base, "outlook")
    fleet = fetch(base, "ferry-data", expected=list)
    payload = outlook["data"]
    if payload is not None and (
        type(payload.get("now")) is not int
        or not isinstance(payload.get("sailings"), list)
        or any(not isinstance(row, dict) for row in payload["sailings"])
    ):
        outlook.update(data=None, error="InvalidOutlook")
    if fleet["data"] is not None and any(
        not isinstance(row, dict)
        or type(row.get("VesselID")) is not int
        or not isinstance(row.get("VesselName"), str)
        or not row["VesselName"]
        for row in fleet["data"]
    ):
        fleet.update(data=None, error="InvalidFleet")
    return {"source": base, "outlook": outlook, "fleet": fleet}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--polls", type=int, required=True)
    parser.add_argument("--every", type=int, default=60)
    parser.add_argument(
        "--bulletins", type=Path, help="Archive public WSF API polls here"
    )
    args = parser.parse_args()
    if args.polls < 1 or args.every < 15:
        parser.error("Use at least one poll and at least 15 seconds between polls")
    if args.bulletins is not None and not APIAccessCode:
        parser.error("Set WSDOT_API_KEY to also capture WSF API bulletins")

    base = args.url.rstrip("/")
    for index in range(args.polls):
        started = time.monotonic()
        print(json.dumps(capture(base), separators=(",", ":")), flush=True)
        if args.bulletins is not None:
            archive_bulletins(args.bulletins)
        if index + 1 < args.polls:
            time.sleep(max(0, started + args.every - time.monotonic()))


if __name__ == "__main__":
    main()
