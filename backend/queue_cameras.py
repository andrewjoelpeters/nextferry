"""Archive Kingston's public road observations for point-in-time evaluation."""

import hashlib
import logging
import sqlite3
import time
from contextlib import closing
from http.client import HTTPException
from urllib.request import urlopen

# WSDOT TravelInfoCamerasWeather FeatureServer, Kingston SR 104 camera inventory.
CAMERAS = {
    "barber": "104vc02314",
    "lindvog": "104vc02390",
    "toll_booths": "104vc02466",
    "terminal": "104vc02465",
}
RETENTION_SECONDS = 14 * 86400
MAX_FRAME_BYTES = 256 * 1024
logger = logging.getLogger(__name__)


def fetch_frame(camera):
    url = f"https://images.wsdot.wa.gov/orflow/{CAMERAS[camera]}.jpg"
    with urlopen(url, timeout=8) as response:
        frame = response.read(MAX_FRAME_BYTES + 1)
    if len(frame) > MAX_FRAME_BYTES:
        raise ValueError("oversized camera image")
    if not (frame.startswith(b"\xff\xd8") and frame.endswith(b"\xff\xd9")):
        raise ValueError("invalid camera image")
    return frame


def archive_cameras(path):
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS frames (
                digest TEXT PRIMARY KEY, jpeg BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS camera_polls (
                camera TEXT NOT NULL, received_at INTEGER NOT NULL,
                digest TEXT, PRIMARY KEY (camera, received_at)
            );
        """)
        for camera in CAMERAS:
            try:
                frame = fetch_frame(camera)
            except (OSError, HTTPException, ValueError) as exc:
                logger.warning("Missing Kingston %s frame: %s", camera, exc)
                frame = None
            received = int(time.time())
            digest = hashlib.sha256(frame).hexdigest() if frame else None
            with db:
                if frame:
                    db.execute(
                        "INSERT OR IGNORE INTO frames VALUES (?,?)", (digest, frame)
                    )
                db.execute(
                    "INSERT OR REPLACE INTO camera_polls VALUES (?,?,?)",
                    (camera, received, digest),
                )
        with db:
            db.execute(
                "DELETE FROM camera_polls WHERE received_at < ?",
                (int(time.time()) - RETENTION_SECONDS,),
            )
            db.execute(
                "DELETE FROM frames WHERE digest NOT IN (SELECT digest FROM camera_polls WHERE digest IS NOT NULL)"
            )
