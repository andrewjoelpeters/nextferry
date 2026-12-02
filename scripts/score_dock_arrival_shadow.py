"""Score the first saved dock-arrival comparison per vessel and sailing."""

import argparse
import json
import sqlite3
import zlib
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path

from backend.config import TRACKED_DIRECTIONS
from backend.dock_arrival_shadow import VERSION
from backend.replay import PT
from scripts.check_publication_timing import epoch


def exact_pairs(db, start, end):
    pairs, coverage = {}, Counter()
    for stamp, payload, saved_generation, generated, raw in db.execute(
        """
        SELECT r.observed, r.payload, c.generated, d.generated, d.payload
        FROM drive_on_replays r
        LEFT JOIN dock_arrival_shadow d ON d.observed=r.observed
        LEFT JOIN outlook_clocks c ON c.observed=r.observed
        WHERE r.artifact='outlook' AND r.observed >= ? AND r.observed < ?
        ORDER BY r.observed
        """,
        (start, end),
    ):
        coverage["saved_issues"] += 1
        if raw is None:
            coverage["no_shadow_record"] += 1
            continue
        if generated != saved_generation or stamp != int(generated):
            coverage["archive_mismatch"] += 1
            continue
        try:
            archive = json.loads(zlib.decompress(payload))
        except (ValueError, zlib.error):
            coverage["archive_mismatch"] += 1
            continue
        if (
            not isinstance(archive, dict)
            or archive.get("now") != stamp
            or epoch(archive.get("generated_at")) != generated
        ):
            coverage["archive_mismatch"] += 1
            continue
        coverage["monitored_issues"] += 1
        if raw == "[]":
            continue
        rows = defaultdict(list)
        for row in archive["sailings"]:
            rows[row["origin"], row["destination"], row["scheduled"]].append(row)
        for comparison in json.loads(raw):
            slot = tuple(comparison["slot"])
            matches = rows.get(slot, ())
            if (
                len(matches) != 1
                or matches[0]["observed"] != stamp
                or matches[0]["vessel"] != comparison["vessel"]
                or matches[0]["departure"] != comparison["baseline"]
                or matches[0]["state"] == "cancelled"
                or matches[0]["availability"] in ("ambiguous", "reassigned")
                or comparison["version"] != VERSION
            ):
                coverage["pair_mismatch"] += 1
                continue
            key = *slot, comparison["vessel_id"]
            pairs.setdefault(key, (generated, comparison))
    coverage["orphaned_shadow_records"] = db.execute(
        """
        SELECT COUNT(*) FROM dock_arrival_shadow d
        LEFT JOIN drive_on_replays r ON r.artifact='outlook' AND r.observed=d.observed
        WHERE d.observed >= ? AND d.observed < ? AND r.observed IS NULL
        """,
        (start, end),
    ).fetchone()[0]
    return coverage, pairs


def outcome_evidence(db, slots, start, end):
    owners, departures, positions, aliases = (
        defaultdict(set),
        defaultdict(set),
        defaultdict(set),
        defaultdict(set),
    )
    for (
        vessel_id,
        received,
        reported,
        origin,
        destination,
        scheduled,
        left,
        docked,
    ) in db.execute(
        """
        SELECT vessel_id, received_at, reported_at, origin, destination,
               scheduled, left_dock, at_dock
        FROM departure_positions
        WHERE poll_minute BETWEEN ? AND ? AND NOT ambiguous
        """,
        (int(start // 60), int(end // 60)),
    ):
        direction = origin, destination
        if (
            not start <= received < end
            or direction not in TRACKED_DIRECTIONS
            or scheduled is None
            or int(scheduled) != scheduled
            or reported is None
            or not 0 <= received - reported <= 180
            or docked not in (0, 1)
        ):
            continue
        slot = *direction, int(scheduled)
        if not docked and left is not None and left <= reported:
            aliases[vessel_id, left].add(slot)
            if slot in slots:
                departures[*slot, vessel_id].add(left)
        if slot in slots:
            positions[*slot, vessel_id].add((reported, docked))
            if not docked:
                owners[slot].add(vessel_id)
    return owners, departures, positions, aliases


def score(db, start, end):
    exists = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='dock_arrival_shadow'"
    ).fetchone()
    if not exists:
        return {
            "coverage": {"tracking_available": False},
            "total": {},
            "by_direction": {},
        }
    coverage, pairs = exact_pairs(db, start, end)
    total, by_direction = Counter(), defaultdict(Counter)
    if not pairs:
        return dict(coverage=coverage, total=total, by_direction={})
    slots = {key[:3] for key in pairs}
    owners, departures, positions, aliases = outcome_evidence(
        db, slots, min(slot[2] for slot in slots) - 3600, end + 86400
    )
    for key, (generated, row) in pairs.items():
        slot, vessel = key[:3], key[3]
        counts = Counter(issued=1)
        actuals = departures[key]
        if len(actuals) > 1 or owners[slot] - {vessel}:
            counts["ambiguous"] += 1
        elif not actuals:
            counts["unresolved"] += 1
        else:
            actual = next(iter(actuals))
            if (
                len(aliases[vessel, actual]) > 1
                or row["dock_reported"] >= actual
                or any(
                    (docked and stamp >= actual) or (not docked and stamp < actual)
                    for stamp, docked in positions[key]
                )
            ):
                counts["ambiguous"] += 1
            elif actual <= generated:
                counts["already_departed_at_issue"] += 1
            else:
                baseline = row["baseline"] - actual
                candidate = row["candidate"] - actual
                counts.update(
                    scored=1,
                    baseline_abs_seconds=abs(baseline),
                    candidate_abs_seconds=abs(candidate),
                    baseline_over_10_early=baseline < -600,
                    candidate_over_10_early=candidate < -600,
                    baseline_over_5_late=baseline > 300,
                    candidate_over_5_late=candidate > 300,
                )
        total.update(counts)
        by_direction[f"{slot[0]}-{slot[1]}"].update(counts)
    return dict(coverage=coverage, total=total, by_direction=dict(by_direction))


def load_report(path, first, last):
    start = datetime.combine(first, time(3), PT).timestamp()
    end = datetime.combine(last + timedelta(days=1), time(3), PT).timestamp()
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        return score(db, start, end)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--through", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    if args.through < args.start:
        parser.error("Use --through on or after --start")
    print(json.dumps(load_report(args.database, args.start, args.through), indent=2))


if __name__ == "__main__":
    main()
