"""Build a departure-only candidate archive from exact saved position forecasts."""

import argparse
import json
import os
import sqlite3
import zlib
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.inbound_position import POSITION_SHADOW_VERSION


def materialize(reference, output):
    if output.exists():
        raise FileExistsError(output)
    publications = changes = 0
    with TemporaryDirectory(dir=output.parent) as directory:
        staged = Path(directory) / "candidate.db"
        with (
            closing(
                sqlite3.connect(reference.resolve().as_uri() + "?mode=ro", uri=True)
            ) as source,
            closing(sqlite3.connect(staged)) as candidate,
        ):
            candidate.execute("""
                CREATE TABLE drive_on_replays (
                    artifact TEXT, observed INTEGER, payload BLOB NOT NULL,
                    PRIMARY KEY(artifact, observed)
                ) WITHOUT ROWID
            """)
            for stamp, payload in source.execute("""
                SELECT observed,payload FROM drive_on_replays
                WHERE artifact='outlook' ORDER BY observed
            """):
                forecast = json.loads(zlib.decompress(payload))
                if forecast.get("now") != stamp:
                    raise ValueError(
                        f"Outlook clock does not match its archive issue at {stamp}"
                    )
                changed = False
                for row in forecast["sailings"]:
                    shadow = row.get("position_eta_shadow")
                    if not shadow or shadow.get("version") != POSITION_SHADOW_VERSION:
                        continue
                    departure = shadow.get("departure")
                    if (
                        row["state"] != "cancelled"
                        and row.get("availability") not in ("ambiguous", "reassigned")
                        and row["departure"] is not None
                        and type(departure) is int
                        and max(row["scheduled"], stamp) <= departure < row["departure"]
                    ):
                        row["departure"] = departure
                        changed = True
                        changes += 1
                candidate.execute(
                    "INSERT INTO drive_on_replays VALUES ('outlook', ?, ?)",
                    (
                        stamp,
                        zlib.compress(json.dumps(forecast).encode())
                        if changed
                        else payload,
                    ),
                )
                publications += 1
            candidate.commit()
        os.link(staged, output)
    return {"outlooks": publications, "changed_rows": changes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    print(json.dumps(materialize(args.reference, args.candidate)))


if __name__ == "__main__":
    main()
