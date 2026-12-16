"""Recover route bulletins known at forecast time and compare observed revisions."""

import argparse
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

from backend.bulletin_history import bulletins_at, unique_bulletins
from backend.replay import PT


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {"br", "p", "div", "li", "tr"}:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in {"p", "div", "li", "tr"}:
            self.parts.append(" ")

    def handle_data(self, data):
        self.parts.append(data)


def plain(value):
    parser = PlainText()
    parser.feed(value or "")
    parser.close()
    return " ".join("".join(parser.parts).split())


def driver_wait_notice(title):
    """Decode the observed WSF single-terminal headlines, leaving other text unknown."""
    headline = re.sub(r"^edm/king\s*-\s*(?:update\s*[-:]\s*)?", "", title.casefold())
    cleared = re.fullmatch(
        r"no extended wait for drivers departing (?:the )?(edmonds|kingston)(?: terminal)?",
        headline,
    )
    if cleared:
        return dict(terminal=cleared[1], status="cleared", estimated_hours=None)

    notice = re.fullmatch(
        r"(edmonds|kingston) terminal status\s*-\s*"
        r"(no extended wait|(?:one|two|three|[123]) hour wait)(?: for drivers)?"
        r"(?:, (no wsp boarding pass required|wsp boarding pass required))?",
        headline,
    )
    if not notice:
        return None
    amount = notice[2].split()[0]
    hours = {"1": 1, "one": 1, "2": 2, "two": 2, "3": 3, "three": 3}.get(amount)
    result = dict(
        terminal=notice[1], status="wait" if hours else "cleared", estimated_hours=hours
    )
    if notice[3]:
        result["wsp_boarding_pass_required"] = notice[3] == "wsp boarding pass required"
    return result


def route_messages(payload, route):
    return {
        row["BulletinID"]: dict(
            source=row,
            driver_wait=(
                driver_wait_notice(plain(row.get("AlertFullTitle")))
                if route == 6 and 6 in (row.get("AffectedRouteIDs") or [])
                else None
            ),
            title=plain(row.get("AlertFullTitle")),
            message=plain(row.get("RouteAlertText")),
            body=plain(row.get("BulletinText")),
            published=row.get("PublishDate"),
            all_routes=bool(row.get("AllRoutesFlag")),
            route_ids=sorted(set(row.get("AffectedRouteIDs") or [])),
        )
        for row in unique_bulletins(json.loads(payload))
        if row.get("AllRoutesFlag") or route in (row.get("AffectedRouteIDs") or [])
    }


def iso(stamp):
    return datetime.fromtimestamp(stamp / 1000, PT).isoformat(timespec="milliseconds")


def replay(db, route, since, at):
    if since > at:
        raise ValueError("The start must precede or equal the forecast cutoff")
    baseline = bulletins_at(db, since)
    messages = route_messages(baseline[1], route) if baseline else {}
    known = baseline is not None
    success = baseline[0] if baseline else None
    last = db.execute(
        "SELECT received_ms,revision_ms FROM bulletin_polls WHERE received_ms<=? ORDER BY received_ms DESC LIMIT 1",
        (since,),
    ).fetchone()
    revision = last[1] if last else None
    events = []
    for received, new_revision in db.execute(
        "SELECT received_ms,revision_ms FROM bulletin_polls WHERE received_ms>? AND received_ms<=? ORDER BY received_ms",
        (since, at),
    ):
        last = (received, new_revision)
        if new_revision is None:
            continue
        success = received
        if new_revision == revision:
            continue
        payload = db.execute(
            "SELECT payload FROM bulletin_revisions WHERE received_ms=?",
            (new_revision,),
        ).fetchone()[0]
        after = route_messages(payload, route)
        for key in sorted(messages.keys() | after.keys()):
            if messages.get(key) == after.get(key):
                continue
            kind = (
                ("first_observed" if not known else "appeared")
                if key not in messages
                else ("left_route_feed" if key not in after else "revised")
            )
            events.append(
                dict(
                    received=iso(received),
                    id=key,
                    change=kind,
                    before=messages.get(key),
                    after=after.get(key),
                )
            )
        known, revision, messages = True, new_revision, after
    return dict(
        route=route,
        cutoff=iso(at),
        last_attempt=iso(last[0]) if last else None,
        last_attempt_status=("failed" if last[1] is None else "succeeded")
        if last
        else "no_poll",
        last_success=iso(success) if success is not None else None,
        age_seconds=(at - success) / 1000 if success is not None else None,
        snapshot=messages if known else None,
        changes=events,
    )


def millis(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise argparse.ArgumentTypeError("Supply an explicit time zone offset")
    return int(stamp.timestamp() * 1000)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--route", type=int, choices=(5, 6), required=True)
    parser.add_argument("--since", type=millis, required=True)
    parser.add_argument("--at", type=millis, required=True)
    args = parser.parse_args()
    with closing(
        sqlite3.connect(args.archive.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("BEGIN")
        print(
            json.dumps(
                replay(db, args.route, args.since, args.at),
                ensure_ascii=False,
                indent=2,
            )
        )
