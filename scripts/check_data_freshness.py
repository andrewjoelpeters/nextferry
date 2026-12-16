"""Check public ferry data from outside both production deployments."""

import argparse
import json
import math
import time
from datetime import datetime
from urllib.request import Request, urlopen

RAILWAY = "https://whens-the-ferry-production.up.railway.app"
CLOUDFLARE = "https://nextferry.nextferry-worker-deploy.workers.dev"


def read_json(url):
    request = Request(
        url,
        headers={
            "Cache-Control": "no-cache",
            "User-Agent": "NextFerry-Freshness/1.0",
        },
    )
    with urlopen(request, timeout=10) as response:
        return json.load(response)


def check_age(age, limit):
    if not math.isfinite(age) or not -60 <= age <= limit:
        raise ValueError(f"data is {age:.0f}s old (limit {limit}s)")
    return age


def railway_age():
    cache = read_json(f"{RAILWAY}/debug/cache-status")
    if cache["routes_count"] < 2:
        raise ValueError("board cache is missing a route")
    return check_age(cache["cache_age_seconds"], 120)


def cloudflare_age():
    outlook = read_json(f"{CLOUDFLARE}/live/outlook.json")
    meta = read_json(f"{CLOUDFLARE}/live/meta.json")
    stamp = datetime.fromisoformat(meta["generated_at"])
    if stamp.utcoffset() is None:
        raise ValueError("snapshot timestamp has no time zone")
    if meta["route_count"] < 2 or meta["vessel_count"] < 1:
        raise ValueError("snapshot is missing routes or vessels")
    interval = outlook["interval"]
    if not 0 < interval <= 600:
        raise ValueError("unexpected collector polling interval")
    now = time.time()
    check_age(now - outlook["now"], 2 * interval + 60)
    return check_age(now - stamp.timestamp(), 2 * interval + 60)


def main():
    checks = {"railway": railway_age, "cloudflare": cloudflare_age}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", choices=checks)
    args = parser.parse_args()
    causes = []
    for attempt in range(2):
        try:
            age = checks[args.site]()
        except (OSError, ValueError, KeyError, TypeError) as error:
            causes.append(f"{type(error).__name__}: {error}")
            print(f"{args.site} check {attempt + 1}/2 failed: {causes[-1]}", flush=True)
        else:
            print(f"{args.site} data is {age:.0f}s old")
            return
        if attempt == 0:
            time.sleep(60)
    raise SystemExit(f"{args.site} failed both freshness checks: " + " | ".join(causes))


if __name__ == "__main__":
    main()
