"""Measure when saved forecasts become visible from one public NextFerry client."""

import argparse
import json
import time
from datetime import datetime

import requests


def fetch(base, name):
    started = time.time()
    result = {"started": started, "data": None}
    try:
        with requests.get(
            f"{base}/live/{name}.json", timeout=(3, 8), stream=True
        ) as response:
            result["http_status"] = response.status_code
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_content(chunk_size=16 * 1024):
                body.extend(chunk)
                if len(body) > 512 * 1024:
                    raise ValueError("Response exceeds 512 KiB")
            etag = response.headers.get("ETag")
        data = json.loads(body)
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object")
        result.update(etag=etag, data=data)
    except (requests.RequestException, OSError, ValueError) as exc:
        result["error"] = type(exc).__name__
    return dict(result, received=time.time())


def matching_meta_generation(meta, issue):
    stamp = (meta["data"] or {}).get("generated_at")
    if not isinstance(stamp, str):
        return None
    try:
        generated = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    if generated.utcoffset() is not None and int(generated.timestamp()) == issue:
        return generated.timestamp()
    return None


def timing(outlook, meta, previous):
    payload = outlook["data"] or {}
    issue = payload.get("now")
    row = {
        "request_started": outlook["started"],
        "response_received": outlook["received"],
    }
    for name, response in (("outlook", outlook), ("meta", meta)):
        if response.get("error"):
            row[f"{name}_error"] = response["error"]
            row[f"{name}_http_status"] = response.get("http_status")
    if type(issue) is not int or not isinstance(payload.get("sailings"), list):
        return dict(row, status="no_outlook")
    generated = matching_meta_generation(meta, issue)
    etag = outlook.get("etag")
    row.update(
        issue=issue,
        etag=etag,
        matching_meta_generation=generated,
        interval=payload.get("interval"),
    )
    if generated is not None:
        row["collector_sha"] = (meta["data"] or {}).get("release_sha")

    if previous is None:
        status = "first_sample"
    elif issue < previous["issue"]:
        status = "clock_regressed"
    elif issue == previous["issue"]:
        previous_etag = previous["etag"]
        status = (
            "same_second_replacement"
            if etag and previous_etag and etag != previous_etag
            else "repeated"
        )
    else:
        status = "new_issue"

    if generated is not None and outlook["received"] >= generated:
        row["age_using_meta_seconds"] = round(outlook["received"] - generated, 3)
    if (
        status == "new_issue"
        and previous["request_started"] is not None
        and previous["request_started"] <= previous["response_received"]
        and previous["response_received"] <= outlook["started"] <= outlook["received"]
        and issue <= outlook["received"]
    ):
        # Independent metadata has no atomic link to the outlook. Bound the
        # delay using the outlook's own whole-second generation key.
        row["publication_delay_seconds_bounds"] = [
            max(0, previous["request_started"] - (issue + 1)),
            outlook["received"] - issue,
        ]
    return dict(row, status=status)


def next_reference(previous, observation):
    if observation["status"] == "clock_regressed":
        # Keep the newest observed issue, withhold its timing anchor.
        return dict(previous, request_started=None)
    if observation["status"] == "no_outlook":
        return previous
    return observation


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--polls", type=int, default=1)
    parser.add_argument("--every", type=float, default=5)
    args = parser.parse_args()
    if args.polls < 1 or args.every < 1:
        parser.error("--polls and --every must be at least one")
    base = args.url.rstrip("/")
    previous = None
    for index in range(args.polls):
        started = time.monotonic()
        row = timing(fetch(base, "outlook"), fetch(base, "meta"), previous)
        print(json.dumps(row), flush=True)
        previous = next_reference(previous, row)
        if index + 1 < args.polls:
            time.sleep(max(0, started + args.every - time.monotonic()))


if __name__ == "__main__":
    main()
