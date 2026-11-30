"""Deliver sailing-specific Web Push from the single live collector."""

import base64
import json
import logging
from contextlib import closing
from datetime import datetime
from hashlib import sha256

from botocore.exceptions import ClientError
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from py_vapid import Vapid
from pywebpush import WebPushException, webpush

from .database import get_connection
from .replay import PT
from .utils import string_format_time

logger = logging.getLogger(__name__)


def signing_key():
    # Keep the installation identity across restarts and normal collector releases.
    with closing(get_connection()) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS push_identity (id INTEGER PRIMARY KEY, pem BLOB NOT NULL)"
        )
        row = db.execute("SELECT pem FROM push_identity WHERE id=1").fetchone()
        if not row:
            key = Vapid()
            key.generate_keys()
            db.execute(
                "INSERT OR IGNORE INTO push_identity VALUES (1, ?)",
                (key.private_pem(),),
            )
            row = db.execute("SELECT pem FROM push_identity WHERE id=1").fetchone()
        return Vapid.from_pem(row[0])


def public_key(key):
    raw = key.public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def dispatch(publisher, key, meta, now):
    client = publisher.client
    bucket = publisher.bucket
    prefix = f"private-alerts/{publisher.prefix}/"
    trips = meta["alert_trips"]
    for page in client.get_paginator("list_objects_v2").paginate(
        Bucket=bucket, Prefix=prefix
    ):
        for entry in page.get("Contents", []):
            name = entry["Key"]
            trip, handle = name.removeprefix(prefix).split("/")
            eta = trips.get(trip, {}).get("eta")
            expired = int(trip.split("-")[-1]) + 86400 < now()
            target = {"Bucket": bucket, "Key": name}
            if expired:
                client.delete_object(**target)
                continue
            if (
                trips.get(trip, {}).get("state") in ("docked", "ended")
                or not eta
                or entry["Size"] == 0
            ):
                continue
            try:
                obj = client.get_object(**target)
                body = obj["Body"].read()
                if not body:
                    continue
                alert = json.loads(body)
                remaining = int(eta - now())
                if remaining <= 0 or remaining > alert["minutes"] * 60:
                    continue
                sailing = trips[trip]
                tag = sha256(handle.encode()).hexdigest()[:24]
                scheduled = string_format_time(
                    datetime.fromtimestamp(int(trip.split("-")[-1]), PT)
                )
                dock_time = string_format_time(datetime.fromtimestamp(eta, PT))
                payload = {
                    "title": f"{sailing['vessel']} approaching {sailing['terminal']}",
                    "body": f"{scheduled} sailing to {sailing['destination']}. Expected at the dock at {dock_time} (about {max(1, round(remaining / 60))} min).",
                    "tag": tag,
                    "trip": trip,
                    "expires": eta,
                }
                try:
                    webpush(
                        subscription_info=alert["subscription"],
                        data=json.dumps(payload),
                        vapid_private_key=key,
                        vapid_claims={
                            "sub": "https://nextferry.nextferry-worker-deploy.workers.dev"
                        },
                        ttl=remaining,
                        timeout=5,
                        headers={"Urgency": "high", "Topic": tag},
                    )
                except WebPushException as exc:
                    status = getattr(exc.response, "status_code", None)
                    if status not in (400, 403, 404, 410):
                        logger.warning("Push service unavailable (status %s)", status)
                        continue
                except OSError:
                    logger.warning("Could not reach the push service")
                    continue
                except (ValueError, TypeError):
                    logger.warning("Invalid browser push subscription")
                # Erase subscription data after acceptance. Conditional PUT preserves
                # an edit or cancellation made while the provider request was in flight.
                client.put_object(**target, Body=b"", IfMatch=obj["ETag"])
            except ClientError as exc:
                if exc.response["ResponseMetadata"]["HTTPStatusCode"] not in (404, 412):
                    raise
