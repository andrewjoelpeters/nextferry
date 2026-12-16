"""Measure when saved forecasts become visible from one public NextFerry client."""

import argparse
import json
import time
from datetime import datetime

import requests


def fetch(base, name, *, expected=dict):
    return fetch_json(f"{base}/live/{name}.json", expected=expected)


def fetch_json(url, *, expected, params=None):
    started = time.time()
    result = {"started": started, "data": None}
    try:
        with requests.get(url, params=params, timeout=(3, 8), stream=True) as response:
            result.update(
                http_status=response.status_code,
                etag=response.headers.get("ETag"),
                uploaded_at=response.headers.get("X-NextFerry-Uploaded-At"),
                http_date=response.headers.get("Date"),
                cache_age=response.headers.get("Age"),
            )
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_content(chunk_size=16 * 1024):
                body.extend(chunk)
                if len(body) > 512 * 1024:
                    raise ValueError("Response exceeds 512 KiB")
        data = json.loads(body)
        if not isinstance(data, expected):
            raise ValueError("Unexpected JSON shape")
        result["data"] = data
    except (requests.RequestException, OSError, ValueError) as exc:
        result["error"] = type(exc).__name__
    return dict(result, received=time.time())


def epoch(stamp):
    if not isinstance(stamp, str):
        return None
    try:
        generated = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    if generated.utcoffset() is not None:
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
    meta_clock = epoch((meta["data"] or {}).get("generated_at"))
    generated = epoch(payload.get("generated_at"))
    if generated is not None and int(generated) != issue:
        generated = None
    if meta_clock is not None and (
        int(meta_clock) != issue or (generated is not None and meta_clock != generated)
    ):
        meta_clock = None
    stored = epoch(outlook.get("uploaded_at"))
    etag = outlook.get("etag")
    row.update(
        issue=issue,
        etag=etag,
        matching_meta_generation=meta_clock,
        outlook_generation=generated,
        r2_uploaded_at=stored,
        interval=payload.get("interval"),
    )
    if "terminal_space_received_at" in payload:
        space_received = payload["terminal_space_received_at"]
        if space_received is None:
            row["terminal_space_status"] = "poll_failed"
        elif (
            type(space_received) in (int, float)
            and generated is not None
            and 0 < space_received <= generated <= outlook["received"]
        ):
            row.update(
                terminal_space_status="received",
                terminal_space_received_at=space_received,
                terminal_space_to_generation_seconds=round(
                    generated - space_received, 3
                ),
            )
        else:
            row["terminal_space_status"] = "invalid_clock"
    if isinstance(payload.get("release_sha"), str) and payload["release_sha"]:
        row["collector_sha"] = payload["release_sha"]
    elif meta_clock is not None:
        row["collector_sha"] = (meta["data"] or {}).get("release_sha")

    if previous is None:
        status = "first_sample"
    elif issue < previous["issue"]:
        status = "clock_regressed"
    elif issue == previous["issue"]:
        previous_etag = previous["etag"]
        previous_generation = previous["outlook_generation"]
        changed_generation = (
            generated is not None
            and previous_generation is not None
            and generated != previous_generation
        )
        changed_etag = etag and previous_etag and etag != previous_etag
        status = (
            "same_second_replacement"
            if changed_generation or changed_etag
            else "repeated"
        )
    else:
        status = "new_issue"

    if meta_clock is not None and outlook["received"] >= meta_clock:
        row["age_using_meta_seconds"] = round(outlook["received"] - meta_clock, 3)
    if (
        generated is not None
        and stored is not None
        and generated <= stored <= outlook["received"]
    ):
        row["generation_to_r2_seconds"] = round(stored - generated, 3)
        row["r2_to_response_seconds"] = round(outlook["received"] - stored, 3)
    generation_earliest = issue if generated is None else generated
    generation_latest = issue + 1 if generated is None else generated
    if (
        status == "new_issue"
        and previous["request_started"] is not None
        and previous["request_started"] <= previous["response_received"]
        and previous["response_received"] <= outlook["started"] <= outlook["received"]
        and generation_earliest <= outlook["received"]
    ):
        # Older outlooks can only place generation inside their key's second.
        row["publication_delay_seconds_bounds"] = [
            max(0, previous["request_started"] - generation_latest),
            outlook["received"] - generation_earliest,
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
