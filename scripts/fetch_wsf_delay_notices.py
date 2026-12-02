"""Retrieve the surviving official posts used in the historical delay study."""

import argparse
import json
import sys
from datetime import UTC, date, datetime, time

import requests

from backend.service_post_history import ACCOUNT

BASE32 = "234567abcdefghijklmnopqrstuvwxyz"


def cursor_for(day):
    micros = int(datetime.combine(day, time(), UTC).timestamp()) * 1_000_000
    return "".join(
        BASE32[((micros << 10) >> shift) & 31] for shift in range(60, -1, -5)
    )


def get(session, url, params=None):
    response = session.get(url, params=params, timeout=(3, 12))
    response.raise_for_status()
    return response.json()


def fetch(session, start, end):
    identity = get(session, f"https://plc.directory/{ACCOUNT}")
    pds = next(
        service["serviceEndpoint"]
        for service in identity["service"]
        if service["id"] == "#atproto_pds"
    )
    endpoint = pds + "/xrpc/com.atproto.repo.listRecords"
    cursor = cursor_for(end)
    lower = cursor_for(start)
    selected = {}
    scanned = 0
    while cursor and cursor > lower:
        page = get(
            session,
            endpoint,
            {
                "repo": ACCOUNT,
                "collection": "app.bsky.feed.post",
                "limit": 100,
                "cursor": cursor,
            },
        )
        for row in page["records"]:
            record = row["value"]
            created = datetime.fromisoformat(record["createdAt"]).astimezone(UTC).date()
            if record.get("reply") or not start <= created < end:
                continue
            scanned += 1
            title = record["text"].casefold()
            if title.startswith(("edm/king", "sea/bi")) and any(
                word in title for word in ("schedule", "delay", "canceled", "cancelled")
            ):
                selected[row["uri"]] = row["cid"]
        following = page.get("cursor")
        if following and (len(following) != 13 or following >= cursor):
            raise ValueError("Unexpected account repository cursor")
        cursor = following
    verified = {}
    uris = list(selected)
    for start_index in range(0, len(uris), 25):
        page = get(
            session,
            "https://public.api.bsky.app/xrpc/app.bsky.feed.getPosts",
            [("uris", uri) for uri in uris[start_index : start_index + 25]],
        )
        for post in page["posts"]:
            if (
                post["author"]["did"] == ACCOUNT
                and selected.get(post["uri"]) == post["cid"]
            ):
                verified[post["uri"]] = {
                    key: post[key] for key in ("uri", "cid", "indexedAt", "record")
                }
    print(
        f"{scanned} examined, {len(selected)} selected, {len(verified)} verified",
        file=sys.stderr,
    )
    return sorted(verified.values(), key=lambda row: row["uri"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("start", type=date.fromisoformat, help="Inclusive UTC date")
    parser.add_argument("end", type=date.fromisoformat, help="Exclusive UTC date")
    args = parser.parse_args()
    if args.start >= args.end:
        parser.error("end must follow start")
    with requests.Session() as session:
        for item in fetch(session, args.start, args.end):
            print(json.dumps(item))


if __name__ == "__main__":
    main()
