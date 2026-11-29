"""Score forecasts at a fixed lead before scheduled departure on later observations."""

import argparse
import json
import sqlite3
from datetime import datetime
from pathlib import Path

from backend.drive_on_evaluation import score
from backend.replay import PT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument(
        "--source", choices=["published", "candidate", "archive"], default="published"
    )
    parser.add_argument(
        "--since",
        help="First calendar date of scheduled departure (Pacific YYYY-MM-DD)",
    )
    parser.add_argument("--lead", type=int, nargs="+", default=[5, 15, 30])
    args = parser.parse_args()
    db = sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)
    since = (
        int(datetime.fromisoformat(args.since).replace(tzinfo=PT).timestamp())
        if args.since
        else None
    )
    for lead in args.lead:
        print(json.dumps(score(db, lead, since, args.source), sort_keys=True))
    db.close()


if __name__ == "__main__":
    main()
