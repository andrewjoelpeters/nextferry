"""Find labelable upstream camera frames around Kingston departures."""

import argparse
import hashlib
import json
import sqlite3
from bisect import bisect_right
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path

from backend.inbound_dwell import zoned_epoch_sql
from backend.queue_cameras import CAMERAS, UNAVAILABLE_FRAME
from backend.replay import PT

LEAD = 30 * 60
ISSUE_MAX_AGE = 6 * 60
OUTCOME_START = 2 * 60
OUTCOME_END = 7 * 60


def departure_evidence(db, start, end):
    slots = defaultdict(set)
    actuals = Counter()
    for scheduled, vessel, actual, receipt in db.execute(f"""
        SELECT {zoned_epoch_sql("scheduled_departure")}, vessel_name,
               {zoned_epoch_sql("left_dock")}, {zoned_epoch_sql("collected_at")}
        FROM vessel_snapshots WHERE departing_terminal_id=12 AND arriving_terminal_id=8
        AND in_service AND NOT at_dock
        """):
        if vessel and None not in (scheduled, actual, receipt) and actual <= receipt:
            slots[scheduled].add((vessel, actual))
    for choices in slots.values():
        actuals.update({actual for _, actual in choices})
    events = []
    rejected = 0
    for scheduled, choices in sorted(slots.items()):
        if len(choices) == 1:
            vessel, actual = next(iter(choices))
            if actuals[actual] == 1:
                events.append((scheduled, vessel, actual))
                continue
        rejected += start <= scheduled < end
    return events, sorted(actuals), rejected


def image(db, camera, first_seen, start, end, *, outcome):
    polls = db.execute(
        """
        SELECT p.received_at, f.digest
        FROM camera_polls p LEFT JOIN frames f ON p.digest=f.digest
        WHERE p.camera=? AND p.received_at BETWEEN ? AND ?
        ORDER BY p.received_at
        """,
        (camera, start, end),
    ).fetchall()
    candidates = [
        (receipt, digest)
        for receipt, digest in polls
        if digest
        and digest != UNAVAILABLE_FRAME
        and first_seen[camera, digest] == receipt
    ]
    if not candidates:
        return {"state": "no_new_image" if polls else "no_poll"}
    # For prediction use the image as of the cutoff. For labels use the first
    # new image in the fixed post-departure window.
    receipt, digest = candidates[0 if outcome else -1]
    return {
        "state": "review",
        "received_at": receipt,
        "digest": digest,
    }


def manifest(history, cameras, day):
    start = int(datetime.combine(day, time(3), PT).timestamp())
    end = int(datetime.combine(day + timedelta(days=1), time(3), PT).timestamp())
    events, actuals, rejected = departure_evidence(history, start, end)
    first_seen = {
        (camera, digest): stamp
        for camera, digest, stamp in cameras.execute("""
            SELECT camera, digest, min(received_at) FROM camera_polls
            WHERE digest IS NOT NULL GROUP BY camera, digest
            """)
    }
    coverage = {
        phase: {c: Counter() for c in CAMERAS} for phase in ("issue", "outcome")
    }
    paired_views = dict.fromkeys(CAMERAS, 0)
    rows = []
    for scheduled, vessel, actual in events:
        if not start <= scheduled < end:
            continue
        cutoff = scheduled - LEAD
        next_index = bisect_right(actuals, actual)
        outcome_end = actual + OUTCOME_END
        if next_index < len(actuals):
            outcome_end = min(outcome_end, actuals[next_index] - 1)
        row = {
            "scheduled": scheduled,
            "vessel": vessel,
            "actual": actual,
            "cutoff": cutoff,
            "issue_window": [cutoff - ISSUE_MAX_AGE, cutoff],
            "outcome_window": [actual + OUTCOME_START, outcome_end],
        }
        for phase in ("issue", "outcome"):
            left, right = row[f"{phase}_window"]
            row[phase] = {}
            for camera in CAMERAS:
                if phase == "issue" and cutoff >= actual:
                    sample = {"state": "already_departed"}
                elif right < left:
                    sample = {"state": "next_departure_too_soon"}
                else:
                    sample = image(
                        cameras,
                        camera,
                        first_seen,
                        left,
                        right,
                        outcome=phase == "outcome",
                    )
                row[phase][camera] = sample
                coverage[phase][camera][sample["state"]] += 1
        for camera in CAMERAS:
            if (
                row["issue"][camera]["state"]
                == row["outcome"][camera]["state"]
                == "review"
            ):
                paired_views[camera] += 1
        rows.append(row)
    return {
        "service_day": day.isoformat(),
        "departures": rows,
        "ambiguous_observed_slots": rejected,
        "coverage": coverage,
        "paired_views": paired_views,
    }


def capture_interval(value, receipt, window):
    if not isinstance(value, str):
        return None
    try:
        minute = datetime.fromisoformat(value)
    except ValueError:
        return None
    if (
        minute.utcoffset() is None
        or minute.second
        or minute.microsecond
        or minute.isoformat() != minute.astimezone(PT).isoformat()
    ):
        return None
    first = int(minute.timestamp())
    last = min(first + 59, receipt)
    if window[0] <= first <= last <= window[1]:
        return first, last
    return None


def upstream_state(row, phase, labels):
    clear = []
    for camera in ("barber", "lindvog"):
        sample = row[phase][camera]
        if sample["state"] != "review":
            continue
        label = labels.get(f"{camera}/{sample['digest']}", {})
        interval = capture_interval(
            label.get("captured_minute"), sample["received_at"], row[f"{phase}_window"]
        )
        if interval is None:
            continue
        if label.get("band") in ("short", "beyond"):
            return "queue_visible"
        if label.get("band") == "clear":
            clear.append(interval)
    if len(clear) == 2 and max(clear[0][0], clear[1][0]) <= min(
        clear[0][1], clear[1][1]
    ):
        return "clear_in_both_views"
    return "unknown"


def apply_labels(report, labels):
    counts = {phase: Counter() for phase in ("issue", "outcome")}
    for row in report["departures"]:
        for phase in counts:
            state = upstream_state(row, phase, labels)
            row[f"{phase}_upstream"] = state
            counts[phase][state] += 1
    report["labeled_upstream"] = counts


def export_images(db, report, directory):
    digests = {
        sample["digest"]
        for row in report["departures"]
        for phase in ("issue", "outcome")
        for sample in row[phase].values()
        if sample["state"] == "review"
    }
    directory.mkdir()
    for digest in sorted(digests):
        (jpeg,) = db.execute(
            "SELECT jpeg FROM frames WHERE digest=?", (digest,)
        ).fetchone()
        if hashlib.sha256(jpeg).hexdigest() != digest:
            raise ValueError(f"Corrupt camera frame {digest!r}")
        (directory / f"{digest}.jpg").write_bytes(jpeg)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sailing_archive", type=Path)
    parser.add_argument("camera_archive", type=Path)
    parser.add_argument("--day", required=True, type=date.fromisoformat)
    parser.add_argument(
        "--frames-dir", type=Path, help="Export selected JPEGs into a new directory"
    )
    parser.add_argument(
        "--labels",
        type=Path,
        help="Apply reviewed capture minutes and queue bands from JSON",
    )
    args = parser.parse_args()
    with (
        closing(
            sqlite3.connect(
                args.sailing_archive.resolve().as_uri() + "?mode=ro", uri=True
            )
        ) as history,
        closing(
            sqlite3.connect(
                args.camera_archive.resolve().as_uri() + "?mode=ro", uri=True
            )
        ) as cameras,
    ):
        cameras.execute("BEGIN")
        report = manifest(history, cameras, args.day)
        if args.labels:
            apply_labels(report, json.loads(args.labels.read_text()))
        if args.frames_dir:
            export_images(cameras, report, args.frames_dir)
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
