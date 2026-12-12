"""Point-in-time WSF service bulletins for replay and forecasting."""

import json
import logging
import sqlite3
from contextlib import closing
from time import time_ns

from .config import ROUTES
from .wsdot_client import APIAccessCode, requests

logger = logging.getLogger(__name__)


class ConflictingBulletinIdentity(ValueError):
    pass


def unique_bulletins(items):
    by_id = {}
    for item in items:
        if not isinstance(item, dict) or type(item.get("BulletinID")) is not int:
            raise ValueError("missing bulletin identity")
        number = item["BulletinID"]
        previous = by_id.setdefault(number, item)
        if previous is not item and json.dumps(previous, sort_keys=True) != json.dumps(
            item, sort_keys=True
        ):
            raise ConflictingBulletinIdentity(
                f"Conflicting copies of WSF bulletin {number}"
            )
    return by_id.values()


def fetch_bulletins():
    response = requests.get(
        "https://www.wsdot.wa.gov/ferries/api/schedule/rest/alerts",
        params={"apiaccesscode": APIAccessCode},
        timeout=(3, 8),
    )
    response.raise_for_status()
    items = response.json()
    if not isinstance(items, list):
        raise ValueError("invalid bulletin list")
    route_ids = {route["route_id"] for route in ROUTES}
    selected = []
    for item in unique_bulletins(items):
        all_routes = item.get("AllRoutesFlag", False)
        affected = item.get("AffectedRouteIDs")
        if not isinstance(all_routes, bool) or (
            affected is not None
            and (
                not isinstance(affected, list)
                or any(type(route_id) is not int for route_id in affected)
            )
        ):
            raise ValueError("invalid bulletin route scope")
        if all_routes or route_ids.intersection(affected or []):
            selected.append(item)
    return sorted(selected, key=lambda item: item["BulletinID"])


def archive_bulletins(path):
    try:
        payload = json.dumps(fetch_bulletins(), sort_keys=True, separators=(",", ":"))
    except (requests.RequestException, ValueError, TypeError) as exc:
        # Request exception text may contain the feed credential.
        logger.warning("WSF bulletin poll failed (%s)", type(exc).__name__)
        payload = None
    received = time_ns() // 1_000_000
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS bulletin_revisions (
                received_ms INTEGER PRIMARY KEY, payload TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS bulletin_polls (
                received_ms INTEGER PRIMARY KEY, revision_ms INTEGER
            );
        """)
        revision = None
        if payload is not None:
            last = db.execute(
                "SELECT received_ms,payload FROM bulletin_revisions ORDER BY received_ms DESC LIMIT 1"
            ).fetchone()
            if last and last[1] == payload:
                revision = last[0]
            else:
                db.execute(
                    "INSERT INTO bulletin_revisions VALUES (?,?)", (received, payload)
                )
                revision = received
        db.execute("INSERT INTO bulletin_polls VALUES (?,?)", (received, revision))


def bulletins_at(conn, issue_ms):
    """Return the latest successful snapshot and its actual receipt time."""
    return conn.execute(
        """
        SELECT p.received_ms, r.payload FROM bulletin_polls p
        JOIN bulletin_revisions r ON r.received_ms=p.revision_ms
        WHERE p.received_ms<=? ORDER BY p.received_ms DESC LIMIT 1
    """,
        (issue_ms,),
    ).fetchone()
