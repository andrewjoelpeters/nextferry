"""Build a local contact sheet from Kingston camera polls around a departure minute."""

import argparse
import base64
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from backend.queue_cameras import CAMERAS, UNAVAILABLE_FRAME
from backend.replay import PT


def contact_sheet(db, departure):
    if departure.utcoffset() is None or departure.second or departure.microsecond:
        raise ValueError("Supply a local departure minute with an explicit UTC offset")
    start = int(departure.timestamp())
    title = f"Kingston departure · {departure.astimezone(PT):%B %d, %Y at %I:%M %p %Z}"
    parts = [
        '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
        f"<title>{title}</title>",
        "<style>body{font:1rem/1.5 system-ui;max-width:90rem;margin:2rem auto;padding:0 1rem}section{display:flex;flex-wrap:wrap;gap:1rem}figure{margin:0;width:min(100%,21rem)}img{display:block;width:100%;height:auto}h2{margin-bottom:.5rem}figcaption{font-variant-numeric:tabular-nums}</style>",
        f"<h1>{title}</h1><p>Polls received within five minutes on either side of the departure minute. Compare the time printed on each WSDOT frame with the departure. Receipt times include network and camera delays.</p>",
    ]
    for camera in reversed(CAMERAS):
        parts.append(f"<h2>{camera.replace('_', ' ').title()}</h2><section>")
        rows = db.execute(
            """SELECT received_at,p.digest,jpeg FROM camera_polls p LEFT JOIN frames f
               ON p.digest=f.digest WHERE camera=? AND received_at>=? AND received_at<?
               ORDER BY received_at""",
            (camera, start - 300, start + 360),
        ).fetchall()
        if not rows:
            parts.append("<p>No polls within this window.</p>")
        seen = set()
        for received, digest, jpeg in rows:
            stamp = datetime.fromtimestamp(received, PT).strftime(
                "%b %d, %Y %I:%M:%S %p %Z"
            )
            when = (
                "before"
                if received < start
                else ("after" if received >= start + 60 else "during")
            )
            caption = f"Received {stamp} · {when} departure minute"
            if not jpeg or digest == UNAVAILABLE_FRAME:
                graphic = "<p>Camera unavailable</p>"
            elif digest in seen:
                graphic = "<p>Repeat of an earlier image in this window</p>"
            else:
                seen.add(digest)
                uri = base64.b64encode(jpeg).decode("ascii")
                graphic = f'<img alt="{camera} view received at {stamp}" src="data:image/jpeg;base64,{uri}">'
            parts.append(
                f"<figure>{graphic}<figcaption>{caption}</figcaption></figure>"
            )
        parts.append("</section>")
    return "\n".join(parts) + "</html>"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("camera_archive", type=Path)
    parser.add_argument("departure_minute", type=datetime.fromisoformat)
    args = parser.parse_args()
    with closing(
        sqlite3.connect(args.camera_archive.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("BEGIN")
        print(contact_sheet(db, args.departure_minute))
