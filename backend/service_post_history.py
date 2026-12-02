"""Archive public WSF service posts with collector receipt times."""

import logging
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from math import ceil
from time import time_ns

from .wsdot_client import requests

ACCOUNT = "did:plc:mooauhyi27jxxgybaa2wdqph"
POST_PREFIX = f"at://{ACCOUNT}/app.bsky.feed.post/"
BULLETIN_LINK = re.compile(
    r"https://(?:www\.)?wsdot\.com/ferries/schedule/bulletin\.aspx#([0-9]{1,10})",
    re.IGNORECASE,
)
logger = logging.getLogger(__name__)


def linked_bulletin(record):
    ids = {
        int(match[1])
        for facet in record.get("facets", [])
        for feature in facet.get("features", [])
        if feature.get("$type") == "app.bsky.richtext.facet#link"
        and isinstance(link := feature.get("uri"), str)
        and (match := BULLETIN_LINK.fullmatch(link))
    }
    return next(iter(ids)) if len(ids) == 1 else None


def feed_posts():
    response = requests.get(
        "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed",
        params={
            "actor": ACCOUNT,
            "filter": "posts_no_replies",
            "includePins": "false",
            "limit": 50,
        },
        timeout=(3, 8),
    )
    response.raise_for_status()
    feed = response.json()["feed"]
    if not isinstance(feed, list):
        raise ValueError("Invalid service post feed")
    posts = {}
    for item in feed:
        post = item["post"]
        if item.get("reason") or post["author"]["did"] != ACCOUNT:
            continue
        uri, cid, indexed = (post[field] for field in ("uri", "cid", "indexedAt"))
        record = post["record"]
        created, text = (record[field] for field in ("createdAt", "text"))
        if (
            not all(
                isinstance(value, str) for value in (uri, cid, indexed, created, text)
            )
            or not uri.startswith(POST_PREFIX)
            or not uri[len(POST_PREFIX) :]
            or not cid
        ):
            raise ValueError("Invalid WSF service post")
        indexed_clock = datetime.fromisoformat(indexed)
        if (
            indexed_clock.utcoffset() is None
            or datetime.fromisoformat(created).utcoffset() is None
        ):
            raise ValueError("WSF service post is missing a clock offset")
        posts[uri, cid] = (
            uri,
            cid,
            created,
            indexed,
            ceil(indexed_clock.timestamp() * 1000),
            text,
            linked_bulletin(record),
        )
    return posts.values()


def archive_service_posts(path):
    try:
        posts = feed_posts()
    except (requests.RequestException, ValueError, TypeError, KeyError) as exc:
        logger.warning("WSF service-post poll failed (%s)", type(exc).__name__)
        posts = None
    received = (time_ns() + 999_999) // 1_000_000
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS service_post_polls (
                received_ms INTEGER PRIMARY KEY, post_count INTEGER
            );
            CREATE TABLE IF NOT EXISTS service_posts (
                uri TEXT, cid TEXT, created_at TEXT, indexed_at TEXT,
                indexed_ms INTEGER NOT NULL, text TEXT NOT NULL, bulletin_id INTEGER,
                first_seen_ms INTEGER NOT NULL, PRIMARY KEY(uri, cid)
            ) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS service_posts_first_seen
                ON service_posts(first_seen_ms);
        """)
        if posts is not None:
            db.executemany(
                "INSERT OR IGNORE INTO service_posts VALUES (?,?,?,?,?,?,?,?)",
                ((*post, received) for post in posts),
            )
        db.execute(
            "INSERT INTO service_post_polls VALUES (?,?)",
            (received, len(posts) if posts is not None else None),
        )


def posts_known_between(db, since_ms, issue_ms):
    """Return post revisions first available in the closed replay window."""
    cursor = db.execute(
        """SELECT uri, cid, created_at, indexed_at, first_seen_ms, bulletin_id,
                  max(first_seen_ms,indexed_ms) AS available_ms, text
           FROM service_posts
           WHERE first_seen_ms<=? AND indexed_ms<=?
             AND (first_seen_ms>=? OR indexed_ms>=?)
           ORDER BY available_ms,uri,cid""",
        (issue_ms, issue_ms, since_ms, since_ms),
    )
    columns = [field[0] for field in cursor.description]
    return [dict(zip(columns, row, strict=True)) for row in cursor]
