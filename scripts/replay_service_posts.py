"""Read WSF's public service posts as observed by the collector."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from backend.service_post_history import posts_known_between
from scripts.replay_bulletins import iso, millis


def replay(db, since, at):
    last = db.execute(
        "SELECT received_ms,post_count FROM service_post_polls WHERE received_ms<=? ORDER BY received_ms DESC LIMIT 1",
        (at,),
    ).fetchone()
    success = db.execute(
        "SELECT max(received_ms) FROM service_post_polls WHERE received_ms<=? AND post_count IS NOT NULL",
        (at,),
    ).fetchone()[0]
    return dict(
        cutoff=iso(at),
        last_attempt=iso(last[0]) if last else None,
        last_attempt_status=("failed" if last[1] is None else "succeeded")
        if last
        else "no_poll",
        last_success=iso(success) if success is not None else None,
        age_seconds=(at - success) / 1000 if success is not None else None,
        posts=posts_known_between(db, since, at),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--since", type=millis, required=True)
    parser.add_argument("--at", type=millis, required=True)
    args = parser.parse_args()
    if args.since > args.at:
        parser.error("--since must precede or equal --at")
    with closing(
        sqlite3.connect(args.archive.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("BEGIN")
        print(json.dumps(replay(db, args.since, args.at), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
