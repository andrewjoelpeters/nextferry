"""Archive Kingston's public road observations for point-in-time evaluation."""

import hashlib
import logging
import shutil
import sqlite3
import time
from contextlib import closing
from http.client import HTTPException
from pathlib import Path
from urllib.request import urlopen

# WSDOT TravelInfoCamerasWeather FeatureServer, Kingston SR 104 camera inventory.
CAMERAS = {
    "barber": "https://images.wsdot.wa.gov/orflow/104vc02314.jpg",
    "lindvog": "https://images.wsdot.wa.gov/orflow/104vc02390.jpg",
    "toll_booths": "https://images.wsdot.wa.gov/orflow/104vc02466.jpg",
    "terminal": "https://images.wsdot.wa.gov/orflow/104vc02465.jpg",
    "ferry_sign_east": "https://images.wsdot.wa.gov/wsf/kingston/fse/fse.jpg",
    "ferry_sign_west": "https://images.wsdot.wa.gov/wsf/kingston/fsw/fsw.jpg",
}
# Observed WSDOT "image is currently unavailable" JPEG, returned with HTTP 200.
UNAVAILABLE_FRAME = "4ec5b923ec73aa4452364598e206cc7f32f665d7a9c28b0903e0d74c9c8a2bc1"
RETENTION_SECONDS = 14 * 86400
MAX_FRAME_BYTES = 256 * 1024
MIN_FREE_BYTES = 2 * 1024**3
logger = logging.getLogger(__name__)


def fetch_frame(camera):
    with urlopen(CAMERAS[camera], timeout=8) as response:
        frame = response.read(MAX_FRAME_BYTES + 1)
    if len(frame) > MAX_FRAME_BYTES:
        raise ValueError("oversized camera image")
    if not (frame.startswith(b"\xff\xd8") and frame.endswith(b"\xff\xd9")):
        raise ValueError("invalid camera image")
    return frame


def archive_cameras(path):
    if shutil.disk_usage(Path(path).parent).free < MIN_FREE_BYTES:
        logger.warning("Kingston camera archive skipped: less than 2 GiB free")
        return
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
        with db:
            db.execute(
                "DELETE FROM camera_polls WHERE received_at < ?",
                (int(time.time()) - RETENTION_SECONDS,),
            )
        # Bound the rollback journal even after a long collection outage.
        while True:
            with db:
                deleted = db.execute("""
                    DELETE FROM frames WHERE digest IN (
                        SELECT digest FROM frames WHERE digest NOT IN (
                            SELECT digest FROM camera_polls WHERE digest IS NOT NULL
                        ) LIMIT 32
                    )
                """).rowcount
            if deleted < 32:
                break
        for camera in CAMERAS:
            try:
                frame = fetch_frame(camera)
            except (OSError, HTTPException, ValueError) as exc:
                logger.warning("Missing Kingston %s frame: %s", camera, exc)
                frame = None
            received = int(time.time())
            digest = hashlib.sha256(frame).hexdigest() if frame else None
            if digest == UNAVAILABLE_FRAME:
                digest = None
                logger.warning(
                    "Kingston %s camera displays the WSDOT outage card", camera
                )
            with db:
                if digest:
                    db.execute(
                        "INSERT OR IGNORE INTO frames VALUES (?,?)", (digest, frame)
                    )
                db.execute(
                    "INSERT OR REPLACE INTO camera_polls VALUES (?,?,?)",
                    (camera, received, digest),
                )
