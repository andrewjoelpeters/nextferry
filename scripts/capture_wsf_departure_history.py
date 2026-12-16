"""Capture dated records from the public WSF Vessel History endpoint."""

import argparse
import json
import time
from datetime import date, datetime
from urllib.parse import quote

import requests

from backend.config import TRACKED_DIRECTIONS
from backend.utils import parse_ms_date
from backend.wsdot_client import APIAccessCode

HISTORY_URL = "https://www.wsdot.wa.gov/ferries/api/vessels/rest/vesselhistory"
TERMINALS = {"bainbridge": 3, "colman": 7, "edmonds": 8, "kingston": 12}
HISTORY_NAMES = {"Walla Walla": "WallaWalla"}
LIVE_NAMES = {value: key for key, value in HISTORY_NAMES.items()}


def capture(vessel, start, end):
    result = dict(vessel=vessel, start=start, end=end, started=time.time(), data=None)
    history_name = HISTORY_NAMES.get(vessel, vessel)
    try:
        response = requests.get(
            f"{HISTORY_URL}/{quote(history_name, safe='')}/{start}/{end}",
            params={"apiaccesscode": APIAccessCode},
            timeout=(3, 15),
        )
        result["http_status"] = response.status_code
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
            raise ValueError("Invalid Vessel History response")
        result["data"] = data
    except (requests.RequestException, ValueError) as exc:
        result["error"] = type(exc).__name__
    return dict(result, received=time.time())


def history_departures(receipts):
    for receipt in receipts:
        vessel = receipt.get("vessel")
        data = receipt.get("data")
        started, received = receipt.get("started"), receipt.get("received")
        if (
            not isinstance(vessel, str)
            or not vessel
            or not isinstance(data, list)
            or type(started) not in (float, int)
            or type(received) not in (float, int)
            or not 0 < started <= received
            or receipt.get("http_status") != 200
            or receipt.get("error")
        ):
            continue
        try:
            start = date.fromisoformat(receipt["start"])
            end = date.fromisoformat(receipt["end"])
        except (KeyError, ValueError, TypeError):
            continue
        expected_name = HISTORY_NAMES.get(vessel, vessel)
        for row in data:
            if not isinstance(row, dict):
                continue
            name, vessel_id = row.get("Vessel"), row.get("VesselId")
            origin, destination = row.get("Departing"), row.get("Arriving")
            if (
                not isinstance(name, str)
                or name != expected_name
                or type(vessel_id) is not int
                or vessel_id < 1
                or not isinstance(origin, str)
                or not isinstance(destination, str)
            ):
                continue
            direction = (
                TERMINALS.get(origin.casefold()),
                TERMINALS.get(destination.casefold()),
            )
            if direction not in TRACKED_DIRECTIONS:
                continue
            schedule, departure = row.get("ScheduledDepart"), row.get("ActualDepart")
            if not isinstance(schedule, str) or not isinstance(departure, str):
                continue
            try:
                scheduled = parse_ms_date(schedule)
                actual = parse_ms_date(departure)
            except (OverflowError, OSError, ValueError):
                continue
            if (
                isinstance(scheduled, datetime)
                and isinstance(actual, datetime)
                and scheduled.microsecond == 0
                and start <= scheduled.date() <= end
                and actual.timestamp() <= received
            ):
                yield (
                    (*direction, int(scheduled.timestamp())),
                    LIVE_NAMES.get(name, name),
                    actual.timestamp(),
                )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("start", type=date.fromisoformat)
    parser.add_argument("end", type=date.fromisoformat)
    parser.add_argument("vessels", nargs="+")
    args = parser.parse_args()
    if args.end < args.start:
        parser.error("End date must be on or after start date")
    if not APIAccessCode:
        parser.error("Set WSDOT_API_KEY to capture public WSF Vessel History")
    failed = False
    for vessel in dict.fromkeys(args.vessels):
        result = capture(vessel, args.start.isoformat(), args.end.isoformat())
        print(json.dumps(result, separators=(",", ":")), flush=True)
        failed |= result["data"] is None
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
