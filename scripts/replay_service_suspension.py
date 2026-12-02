"""Replay manually verified WSF interruption windows against scheduled slots."""

import argparse
import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import ExitStack, closing
from datetime import UTC, datetime
from pathlib import Path

from backend.bulletin_history import bulletins_at
from backend.config import ROUTES
from backend.drive_on import read_replay_artifact
from backend.inbound_dwell import zoned_epoch_sql
from backend.replay import PT
from backend.service_suspensions import Suspension, suspension_for


def instant(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("Supply a time with an explicit UTC offset")
    return stamp


def bulletin_digest(row):
    payload = json.dumps(row, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def archive_decisions(db, case, cutoff):
    cutoff_ms = int(cutoff.timestamp() * 1000)
    snapshot = bulletins_at(db, cutoff_ms)
    receipt = snapshot[0] if snapshot else None
    age = (cutoff_ms - receipt) / 1000 if receipt is not None else None
    status = "no_poll" if age is None else "stale" if age > 600 else "fresh"
    matched = {}
    if status == "fresh" and snapshot:
        rows = json.loads(snapshot[1])
        id_counts = Counter(row["BulletinID"] for row in rows)
        available = {
            (row["BulletinID"], bulletin_digest(row)): row
            for row in rows
            if id_counts[row["BulletinID"]] == 1 and not row.get("AllRoutesFlag")
        }
        route_by_terminals = {frozenset(r["terminals"]): r["route_id"] for r in ROUTES}
        for kind in ("windows", "named_cancellations"):
            matched[kind] = []
            for directive in case.get(kind, ()):
                source = available.get(
                    (directive.get("bulletin_id"), directive.get("bulletin_sha256"))
                )
                route_id = route_by_terminals.get(
                    frozenset((directive["origin"], directive["destination"]))
                )
                if (
                    source
                    and route_id is not None
                    and route_id in (source.get("AffectedRouteIDs") or [])
                ):
                    if kind == "named_cancellations":
                        # The exact API revision can precede the public social post.
                        directive = dict(
                            directive,
                            known_at=datetime.fromtimestamp(
                                receipt / 1000, UTC
                            ).isoformat(),
                        )
                    matched[kind].append(directive)
    return dict(
        archive_status=status,
        latest_success_ms=receipt,
        age_seconds=age,
        matched_windows=len(matched.get("windows", ())),
        matched_named_cancellations=len(matched.get("named_cancellations", ())),
        decisions=replay(
            {
                "slots": case["slots"],
                "windows": matched.get("windows", ()),
                "named_cancellations": matched.get("named_cancellations", ()),
            },
            cutoff,
        ),
    )


def replay(case, cutoff):
    windows = [
        Suspension(
            row["incident"],
            row["origin"],
            row["destination"],
            instant(row["last_allowed"]),
            instant(row["end_exclusive"]),
            instant(row["known_at"]),
            row["source"],
        )
        for row in case.get("windows", ())
    ]
    cancellations = {}
    for row in case.get("named_cancellations", ()):
        known = instant(row["known_at"])
        key = (row["origin"], row["destination"], instant(row["scheduled"]))
        if known <= cutoff and (
            key not in cancellations or known > cancellations[key][0]
        ):
            cancellations[key] = (known, row["source"])
    results = []
    for slot in case["slots"]:
        scheduled = instant(slot["scheduled"])
        window = suspension_for(
            windows, slot["origin"], slot["destination"], scheduled, cutoff
        )
        named = cancellations.get((slot["origin"], slot["destination"], scheduled))
        results.append(
            dict(
                **slot,
                suppressed=bool(window or named),
                source=named[1] if named else window.source if window else None,
            )
        )
    return results


def score_reviewed(decisions):
    counts = Counter(
        cancelled_still_eligible=0,
        cancelled_excluded=0,
        operated_still_eligible=0,
        operated_excluded=0,
        unresolved=0,
    )
    for decision in decisions:
        outcome = decision.get("reviewed_outcome")
        if outcome in ("cancelled", "operated"):
            action = "excluded" if decision["suppressed"] else "still_eligible"
            counts[f"{outcome}_{action}"] += 1
        else:
            counts["unresolved"] += 1
    return dict(counts)


def audit_published(archive, history, case, cutoff):
    """Compare the counterfactual to one exact collector issue and its outcomes."""
    issued = int(cutoff.timestamp())
    outlook = read_replay_artifact(history, "outlook", issued)
    if not outlook or outlook["now"] != issued:
        raise ValueError("No exact published outlook for the requested issue second")

    def key(row):
        scheduled = row["scheduled"]
        if isinstance(scheduled, str):
            scheduled = int(instant(scheduled).timestamp())
        return row["origin"], row["destination"], scheduled

    published = defaultdict(list)
    slots = {key(slot): slot for slot in case["slots"]}
    for row in outlook["sailings"]:
        slot = key(row)
        published[slot].append({"vessel": row["vessel"], "state": row["state"]})
        slots.setdefault(
            slot,
            dict(
                origin=slot[0],
                destination=slot[1],
                scheduled=datetime.fromtimestamp(slot[2], UTC).isoformat(),
            ),
        )

    # Outlook records have whole-second issue times. Ignore later receipts within
    # that second because we cannot prove they preceded the forecast.
    result = archive_decisions(
        archive, dict(case, slots=slots.values()), datetime.fromtimestamp(issued, UTC)
    )
    suppressed = [r for r in result["decisions"] if r["suppressed"]]
    actuals = defaultdict(set)
    incomplete_timestamps = set()
    if suppressed:
        affected = {key(row) for row in suppressed}
        wall_slots = defaultdict(set)
        for origin, destination, scheduled in affected:
            wall = datetime.fromtimestamp(scheduled, PT).replace(tzinfo=UTC)
            wall_slots[origin, destination, int(wall.timestamp())].add(scheduled)
        slot_times = [slot[2] for slot in affected]
        wall_times = [slot[2] for slot in wall_slots]
        for origin, destination, scheduled, actual, wall in history.execute(
            f"""SELECT departing_terminal_id, arriving_terminal_id,
                   {zoned_epoch_sql("scheduled_departure")} AS scheduled_epoch,
                   {zoned_epoch_sql("actual_departure")},
                   unixepoch(scheduled_departure) AS wall_epoch
                FROM sailing_events
                WHERE scheduled_epoch BETWEEN ? AND ?
                   OR (scheduled_epoch IS NULL AND wall_epoch BETWEEN ? AND ?)""",
            (min(slot_times), max(slot_times), min(wall_times), max(wall_times)),
        ):
            slot = (origin, destination, scheduled)
            if scheduled is None:
                # Bare Pacific clocks can match more than one slot at fall-back.
                incomplete_timestamps.update(
                    (origin, destination, stamp)
                    for stamp in wall_slots[origin, destination, wall]
                )
            elif slot in affected:
                if actual is None:
                    incomplete_timestamps.add(slot)
                else:
                    actuals[slot].add(actual)

    counts = Counter()
    for decision in suppressed:
        slot = key(decision)
        states = published[slot]
        evidence = sorted(actuals[slot])
        outcome = (
            "conflicting_departures"
            if len(evidence) > 1
            else "unresolved_timestamp"
            if slot in incomplete_timestamps
            else "unresolved"
            if not evidence
            else "departed_after_issue"
            if evidence[0] > issued
            else "departed_by_issue"
        )
        decision.update(published=states, departure_evidence=evidence, outcome=outcome)
        counts[outcome] += 1
        counts["without_published_outlook"] += not states
        counts["published_without_cancellation"] += any(
            r["state"] != "cancelled" for r in states
        )

    return dict(
        result,
        issue_epoch=issued,
        suppressed_count=len(suppressed),
        counts=dict(counts),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", type=Path)
    parser.add_argument("--at", type=instant, required=True)
    parser.add_argument(
        "--archive",
        type=Path,
        help="Require that reviewed revisions appear in a fresh archived API snapshot",
    )
    parser.add_argument(
        "--history",
        type=Path,
        help="Compare against an exact issue from the collector database",
    )
    parser.add_argument(
        "--reviewed", action="store_true", help="Score manually reviewed slot outcomes"
    )
    args = parser.parse_args()
    if args.history and not args.archive:
        parser.error("--history requires --archive")
    case = json.loads(args.case.read_text())
    with ExitStack() as stack:
        if args.archive:
            archive = stack.enter_context(
                closing(
                    sqlite3.connect(
                        args.archive.resolve().as_uri() + "?mode=ro", uri=True
                    )
                )
            )
        if args.history:
            history = stack.enter_context(
                closing(
                    sqlite3.connect(
                        args.history.resolve().as_uri() + "?mode=ro", uri=True
                    )
                )
            )
            result = audit_published(archive, history, case, args.at)
        elif args.archive:
            result = archive_decisions(archive, case, args.at)
        else:
            result = replay(case, args.at)
    if args.reviewed:
        if isinstance(result, dict):
            result["reviewed_scores"] = score_reviewed(result["decisions"])
        else:
            result = {"decisions": result, "reviewed_scores": score_reviewed(result)}
    print(json.dumps(result, indent=2))
