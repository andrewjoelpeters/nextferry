"""Archive public WSF service posts with collector receipt times."""

import logging
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from time import time_ns

from .wsdot_client import requests

ACCOUNT = "did:plc:mooauhyi27jxxgybaa2wdqph"
POST_PREFIX = f"at://{ACCOUNT}/app.bsky.feed.post/"
RECORD_KEY = re.compile(r"[A-Za-z0-9._~:\-]{1,512}")
POST_CLOCK = re.compile(
    r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.([0-9]+))?(Z|[+-]\d{2}:\d{2})"
)
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
BULLETIN_LINK = re.compile(
    r"https://(?:www\.)?wsdot\.com/ferries/schedule/bulletin\.aspx#([0-9]{1,10})",
    re.IGNORECASE,
)
logger = logging.getLogger(__name__)


def objects(value):
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise ValueError("Invalid objects in WSF service feed")
    return value


def indexed_millis(value):
    parts = POST_CLOCK.fullmatch(value)
    if not parts or parts[3] == "-00:00":
        raise ValueError("Invalid WSF service post clock")
    clock = datetime.fromisoformat(parts[1] + parts[3]) - EPOCH
    fraction = parts[2] or ""
    return (
        (clock.days * 86400 + clock.seconds) * 1000
        + int(fraction[:3].ljust(3, "0"))
        + bool(fraction[3:].strip("0"))
    )


def linked_bulletin(record):
    ids = {
        int(match[1])
        for facet in objects(record.get("facets", []))
        for feature in objects(facet["features"])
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
    posts = {}
    for item in objects(response.json()["feed"]):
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
            or not cid
        ):
            raise ValueError("Invalid WSF service post")
        key = uri[len(POST_PREFIX) :]
        if key in (".", "..") or not RECORD_KEY.fullmatch(key):
            raise ValueError("Invalid WSF service post key")
        indexed_millis(created)
        revision = (
            uri,
            cid,
            created,
            indexed,
            indexed_millis(indexed),
            text,
            linked_bulletin(record),
        )
        if posts.setdefault((uri, cid), revision) != revision:
            raise ValueError("Conflicting copies of a WSF post revision")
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
