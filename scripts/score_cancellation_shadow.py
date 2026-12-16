"""Score exact-slot WSF cancellation alerts against saved outlooks and later departures."""

import argparse
import json
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

from backend.bulletin_history import bulletins_at
from backend.drive_on import read_replay_artifact
from backend.replay import PT
from scripts.compare_departure_history import vessel_key
from scripts.replay_bulletins import plain
from scripts.replay_service_suspension import audit_published, bulletin_digest

CLOCK = r"(?:0?[1-9]|1[0-2]):[0-5]\d\s*pm"
RESET = re.compile(
    rf"sea/bi\s*-\s*schedule reset due to late vessels,\s*({CLOCK})\s+sailings cancel(?:l)?ed\.?",
    re.IGNORECASE,
)
TIE_UP = re.compile(
    rf"edm/king\s*-\s*#[1-2]\s+([a-z][a-z ]*?)\s+(?:early\s+)?tie-up cancels\s+"
    rf"king\s+({CLOCK}),\s*edm\s+({CLOCK})\.?",
    re.IGNORECASE,
)


def slot_minute(day, clock):
    hour, minute = re.sub(r"\s*pm$", "", clock.lower()).split(":")
    return datetime.combine(day, time(int(hour) % 12 + 12, int(minute)), PT)


def named_slots(payload, receipt, issue):
    """Interpret only previously observed, explicitly scoped afternoon wording."""
    items = json.loads(payload)
    identities = Counter(row["BulletinID"] for row in items)
    day = datetime.fromtimestamp(issue, PT).date()
    for row in items:
        number = row["BulletinID"]
        routes = set(row.get("AffectedRouteIDs") or [])
        if (
            row.get("AllRoutesFlag")
            or identities[number] != 1
            or routes not in ({5}, {6})
        ):
            continue
        wire_time = row.get("PublishDate")
        if not isinstance(wire_time, str):
            continue
        stamp = re.fullmatch(r"/Date\((\d{1,13})(?:[+-]\d{4})?\)/", wire_time)
        if not stamp:
            continue
        published = int(stamp[1])
        if (
            not 0 <= receipt - published < 25 * 3600 * 1000
            or datetime.fromtimestamp(published / 1000, PT).date() != day
        ):
            continue
        headline = row.get("AlertFullTitle")
        if not isinstance(headline, str):
            continue
        title = plain(headline)
        reset = RESET.fullmatch(title) if routes == {5} else None
        tied = TIE_UP.fullmatch(title) if routes == {6} else None
        if reset:
            named = ((3, 7, reset[1]), (7, 3, reset[1]))
            vessel = None
        elif tied:
            named = ((12, 8, tied[2]), (8, 12, tied[3]))
            vessel = tied[1]
        else:
            continue
        for a, b, clock in named:
            scheduled = slot_minute(day, clock)
            yield (
                (a, b, int(scheduled.timestamp())),
                {
                    "origin": a,
                    "destination": b,
                    "scheduled": scheduled.isoformat(),
                    "known_at": datetime.fromtimestamp(receipt / 1000, UTC).isoformat(),
                    "source": f"https://wsdot.com/ferries/schedule/bulletin.aspx#{number}",
                    "bulletin_id": number,
                    "bulletin_sha256": bulletin_digest(row),
                    "published_ms": published,
                    "receipt_ms": receipt,
                    "named_vessel": vessel,
                },
            )


def shadow_at(archive, history, issue):
    snapshot = bulletins_at(archive, issue * 1000)
    if snapshot is None:
        return "missing_alert_poll", []
    receipt, payload = snapshot
    if issue * 1000 - receipt > 600_000:
        return "stale_alert_poll", []
    notices = defaultdict(list)
    for key, directive in named_slots(payload, receipt, issue):
        notices[key].append(directive)
    if not notices:
        return "fresh", []
    outlook = read_replay_artifact(history, "outlook", issue)
    if not outlook or outlook["now"] != issue:
        raise ValueError(f"No exact outlook at {issue}")
    published = defaultdict(list)
    for row in outlook["sailings"]:
        published[row["origin"], row["destination"], row["scheduled"]].append(row)

    checks = []
    for key, directives in sorted(notices.items()):
        rows = published[key]
        directive = directives[0]
        if len(directives) != 1 or len(rows) > 1:
            state = "ambiguous"
        elif not rows:
            state = "absent_from_outlook"
        elif rows[0]["state"] == "cancelled":
            state = "already_cancelled"
        elif directive["named_vessel"] and (
            not rows[0].get("vessel")
            or rows[0].get("availability") in ("reassigned", "ambiguous")
        ):
            state = "ambiguous"
        elif directive["named_vessel"] and vessel_key(rows[0]["vessel"]) != vessel_key(
            directive["named_vessel"]
        ):
            state = "different_vessel"
        else:
            state = "would_exclude"
        checks.append(
            {
                "slot": key,
                "issue": issue,
                "state": state,
                "notice": directive,
                "published": [
                    {
                        "vessel": row.get("vessel"),
                        "state": row["state"],
                        "availability": row.get("availability"),
                    }
                    for row in rows
                ],
            }
        )

    return "fresh", checks


def score(archive, history, day):
    start = datetime.combine(day, time(3), PT)
    end = datetime.combine(day + timedelta(days=1), time(3), PT)
    issues = history.execute(
        """SELECT observed FROM drive_on_replays
           WHERE artifact='outlook' AND observed>=? AND observed<? ORDER BY observed""",
        (int(start.timestamp()), int(end.timestamp())),
    ).fetchall()
    poll_coverage = Counter()
    observations = Counter()
    first_proposals = {}
    distinct = defaultdict(set)
    for (issue,) in issues:
        status, checks = shadow_at(archive, history, issue)
        poll_coverage[status] += 1
        proposals = []
        for check in checks:
            state, slot = check["state"], check["slot"]
            observations[state] += 1
            distinct[state].add(slot)
            if state == "would_exclude" and slot not in first_proposals:
                proposals.append(check)
        if not proposals:
            continue
        audit = audit_published(
            archive,
            history,
            {
                "slots": [],
                "named_cancellations": [check["notice"] for check in proposals],
            },
            datetime.fromtimestamp(issue, UTC),
        )
        outcomes = {}
        for row in audit["decisions"]:
            if row["suppressed"]:
                scheduled = int(datetime.fromisoformat(row["scheduled"]).timestamp())
                outcomes[row["origin"], row["destination"], scheduled] = row
        for check in proposals:
            event = outcomes[check["slot"]]
            check.update(
                outcome=event["outcome"],
                departure_evidence=event["departure_evidence"],
            )
            first_proposals[check["slot"]] = check
    return {
        "service_day": day.isoformat(),
        "saved_outlooks": len(issues),
        "alert_coverage_by_issue": dict(poll_coverage),
        "named_slot_issue_counts": dict(observations),
        "distinct_slots_by_status": {
            state: len(slots) for state, slots in distinct.items()
        },
        "first_proposal_outcomes": dict(
            Counter(event["outcome"] for event in first_proposals.values())
        ),
        "first_proposals": list(first_proposals.values()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("history", type=Path)
    parser.add_argument("alerts", type=Path)
    parser.add_argument("--day", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    with (
        closing(
            sqlite3.connect(args.history.resolve().as_uri() + "?mode=ro", uri=True)
        ) as history,
        closing(
            sqlite3.connect(args.alerts.resolve().as_uri() + "?mode=ro", uri=True)
        ) as archive,
    ):
        history.execute("BEGIN")
        archive.execute("BEGIN")
        print(json.dumps(score(archive, history, args.day), indent=2))


if __name__ == "__main__":
    main()
