"""Save published forecasts and vessel observations from a public client."""

import argparse
import json
import time

from scripts.check_publication_timing import fetch


def capture(base):
    outlook = fetch(base, "outlook")
    fleet = fetch(base, "ferry-data", expected=list)
    return {"source": base, "outlook": outlook, "fleet": fleet}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--polls", type=int, required=True)
    parser.add_argument("--every", type=int, default=60)
    args = parser.parse_args()
    if args.polls < 1 or args.every < 15:
        parser.error("Use at least one poll and at least 15 seconds between polls")

    base = args.url.rstrip("/")
    for index in range(args.polls):
        started = time.monotonic()
        print(json.dumps(capture(base), separators=(",", ":")), flush=True)
        if index + 1 < args.polls:
            time.sleep(max(0, started + args.every - time.monotonic()))


if __name__ == "__main__":
    main()
