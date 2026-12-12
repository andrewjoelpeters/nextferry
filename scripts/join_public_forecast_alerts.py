"""Join exact public forecast receipts to as-of WSF Schedule Alerts revisions."""

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from backend.bulletin_history import ConflictingBulletinIdentity, bulletins_at
from backend.config import ROUTES
from scripts.replay_bulletins import replay
from scripts.score_public_predictions import score

MAX_ALERT_AGE_MS = 600_000
ROUTE_IDS = {frozenset(route["terminals"]): route["route_id"] for route in ROUTES}


def as_of(seconds):
    # The existing archive floors receipts to milliseconds. Exclude the
    # bucket containing the cutoff when it could contain a later receipt.
    numerator, denominator = seconds.as_integer_ratio()
    return numerator * 1000 // denominator - 1


def fresh_at(seconds, receipt_ms):
    numerator, denominator = seconds.as_integer_ratio()
    return numerator * 1000 <= (receipt_ms + MAX_ALERT_AGE_MS) * denominator


def join(polls, archive, lead):
    result = score(polls, lead)
    coverage, comparisons = Counter(), Counter()
    for sailing in result["sailings"]:
        route = ROUTE_IDS[frozenset((sailing["origin"], sailing["destination"]))]
        cutoff = as_of(sailing["cutoff"])
        board_receipt = sailing.get("received")
        since = as_of(board_receipt) if board_receipt is not None else cutoff
        try:
            notices = replay(archive, route, since, cutoff)
        except ConflictingBulletinIdentity as exc:
            status = "conflicting_bulletin_identity"
            coverage[status] += 1
            comparisons["unpaired"] += 1
            sailing["wsf_alerts"] = dict(
                status=status, board_receipt_to_cutoff="unpaired", error=str(exc)
            )
            continue
        latest = bulletins_at(archive, cutoff)
        if latest is None:
            status = "no_success"
        elif not fresh_at(sailing["cutoff"], latest[0]):
            status = "stale"
        elif notices["snapshot"]:
            status = "fresh_with_notices"
        else:
            status = "fresh_empty"
        coverage[status] += 1

        earlier = bulletins_at(archive, since) if board_receipt is not None else None
        comparison = "unpaired"
        if (
            earlier is not None
            and fresh_at(board_receipt, earlier[0])
            and status.startswith("fresh_")
        ):
            overlapping_receipt = (
                since < cutoff
                and archive.execute(
                    "SELECT 1 FROM bulletin_polls WHERE received_ms=? AND revision_ms IS NOT NULL",
                    (since + 1,),
                ).fetchone()
            )
            if overlapping_receipt:
                comparison = "ambiguous_receipt_order"
            else:
                comparison = "changed" if notices["changes"] else "no_observed_change"
        comparisons[comparison] += 1

        sailing["wsf_alerts"] = dict(
            status=status,
            board_receipt_to_cutoff=comparison,
            **notices,
        )
    return dict(result, alert_coverage=coverage, alert_board_comparisons=comparisons)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("bulletins", type=Path)
    parser.add_argument("--lead", type=int, choices=(5, 15, 30), default=15)
    args = parser.parse_args()
    with args.capture.open() as source:
        polls = [json.loads(line) for line in source if line.strip()]
    if len({poll["source"] for poll in polls}) > 1:
        parser.error("Use a capture from one public endpoint")
    with closing(
        sqlite3.connect(args.bulletins.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("BEGIN")
        print(json.dumps(join(polls, db, args.lead), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
