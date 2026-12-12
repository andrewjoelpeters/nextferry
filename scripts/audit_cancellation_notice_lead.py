"""Measure lead time and public archive support for reviewed WSF cancellations."""

import argparse
import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from backend.replay import PT
from backend.service_post_history import POST_PREFIX, indexed_millis
from scripts.backtest_wsf_delay_notices import (
    DIRECTIONS,
    decode,
    epoch,
    latest,
    read_history,
)

SUMMER_START = datetime(2026, 6, 19, 3, tzinfo=PT).timestamp()


def reviewed_slots(manifest, files):
    review = {item["uri"]: item for item in manifest}
    if len(review) != len(manifest):
        raise ValueError("Duplicate reviewed notice")
    seen, slots = set(), {}
    topics = set()
    for path in files:
        with path.open() as stream:
            for line in stream:
                post = json.loads(line)
                uri = post["uri"]
                if not uri.startswith(POST_PREFIX):
                    continue
                record = post["record"]
                text = record["text"]
                item = review.get(uri)
                if item is not None:
                    indexed = indexed_millis(post["indexedAt"])
                    digest = hashlib.sha256(text.encode()).hexdigest()
                    if (post["cid"], digest, indexed) != (
                        item["cid"],
                        item["text_sha256"],
                        indexed_millis(item["indexed_at"]),
                    ):
                        raise ValueError(f"Reviewed post changed: {uri}")
                decoded = decode(text)
                if decoded is None or "cancel" not in text.casefold():
                    continue
                topics.add(uri)
                if item is None:
                    continue
                created = epoch(record["createdAt"])
                if created is None:
                    raise ValueError(
                        f"Reviewed post creation time lacks an offset: {uri}"
                    )
                local_date = datetime.fromtimestamp(created, PT).date()
                seen.add(uri)
                for a, b, scheduled in item["slots"]:
                    stamp = epoch(scheduled)
                    if stamp is None or DIRECTIONS.get((a, b)) != decoded[0]:
                        raise ValueError(
                            f"Reviewed slot is outside the notice route or lacks an offset: {uri}"
                        )
                    if datetime.fromtimestamp(stamp, PT).date() != local_date:
                        raise ValueError(
                            f"Reviewed slot is outside the post's Pacific date: {uri}"
                        )
                    slot = a, b, stamp
                    issue = indexed, uri
                    slots[slot] = min(issue, slots.get(slot, issue))
    if seen != review.keys():
        raise ValueError(
            f"Missing reviewed notices: {sorted(review.keys() - seen.keys())}"
        )
    return slots, dict(
        cancellation_topic_posts=len(topics), reviewed_exact_posts=len(seen)
    )


def evidence_at(slot, cutoff, fleet, fleet_times, space, space_times):
    receipt = latest(fleet_times, cutoff)
    candidates = (
        {
            name
            for name, row in fleet[receipt].items()
            if row and row[1] and row[2:5] == slot
        }
        if receipt is not None and cutoff - receipt <= 360
        else set()
    )
    receipt = latest(space_times, cutoff)
    if receipt is not None and cutoff - receipt <= 600:
        candidates.update(space[receipt].get(slot, ()))
    return len(candidates) if all(candidates) else None


def load_archive(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        catalog, fleet, spaces, actuals, _ = read_history(db)
    return catalog, fleet, sorted(fleet), spaces, sorted(spaces), actuals


def audit(reviewed, seasonal, summer):
    totals, rows = Counter(), []
    for (a, b, scheduled), (indexed, uri) in sorted(
        reviewed.items(), key=lambda item: (item[0][2], *item[0][:2])
    ):
        catalog, fleet, fleet_times, spaces, space_times, actuals = (
            seasonal if scheduled < SUMMER_START else summer
        )
        slot = a, b, scheduled
        issue = indexed / 1000
        cutoff = scheduled - 900
        lead = (scheduled - issue) / 60
        timely = indexed <= cutoff * 1000
        totals["reviewed_slots"] += 1
        totals["announced_at_least_15m_before"] += timely
        totals["announced_before_schedule"] += indexed < scheduled * 1000
        totals["announced_at_or_after_schedule"] += indexed >= scheduled * 1000
        ids = evidence_at(slot, issue, fleet, fleet_times, spaces, space_times)
        at_cutoff = (
            evidence_at(slot, cutoff, fleet, fleet_times, spaces, space_times)
            if timely
            else None
        )
        totals["archive_slot_anytime"] += slot in catalog
        totals["archive_unique_assignment_at_index"] += ids == 1
        totals["announced_and_unique_assignment_at_15m"] += at_cutoff == 1
        clocks = actuals.get(slot, ())
        status = "missing_or_ambiguous"
        vessel = departed = None
        if len(clocks) == 1:
            name, departure = next(iter(clocks))
            if name and departure is not None:
                vessel, departed = name, departure
                status = (
                    "recorded_at_or_before_notice"
                    if departed <= issue
                    else "recorded_after_notice"
                )
        totals[status] += 1
        rows.append(
            dict(
                origin=a,
                destination=b,
                scheduled=datetime.fromtimestamp(scheduled, PT).isoformat(),
                indexed=datetime.fromtimestamp(issue, UTC).isoformat(),
                uri=uri,
                lead_minutes=round(lead, 4),
                archive_slot_seen=slot in catalog,
                assignments_at_index=ids,
                assignments_at_15m_if_timely=at_cutoff,
                archive_outcome=status,
                recorded_vessel=vessel if departed is not None else None,
                recorded_departure=datetime.fromtimestamp(departed, PT).isoformat()
                if departed is not None
                else None,
            )
        )
    return dict(totals=totals, slots=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seasonal", type=Path)
    parser.add_argument("summer", type=Path)
    parser.add_argument("review", type=Path)
    parser.add_argument("posts", type=Path, nargs="+")
    args = parser.parse_args()
    reviewed, coverage = reviewed_slots(json.loads(args.review.read_text()), args.posts)
    result = audit(reviewed, load_archive(args.seasonal), load_archive(args.summer))
    print(json.dumps({"source_coverage": coverage, **result}, indent=2))


if __name__ == "__main__":
    main()
