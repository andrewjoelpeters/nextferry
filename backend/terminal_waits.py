"""Read current terminal queue estimates from the archived WSF alert feed."""

import json
import logging
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser

from .bulletin_history import bulletins_at
from .replay import PT
from .utils import parse_ms_date

logger = logging.getLogger(__name__)
TERMINALS = {"edmonds": 8, "kingston": 12}
MAX_POLL_AGE_MS = 15 * 60 * 1000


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


def waits_at(db, now):
    issue = int(now.timestamp() * 1000)
    snapshot = bulletins_at(db, issue)
    if not snapshot or issue - snapshot[0] > MAX_POLL_AGE_MS:
        return {}

    receipt, payload = snapshot
    received = datetime.fromtimestamp(receipt / 1000, UTC)
    notices = json.loads(payload)
    identities = Counter(row["BulletinID"] for row in notices)
    by_terminal = defaultdict(list)
    undated = set()
    service_day = (now.astimezone(PT) - timedelta(hours=3)).date()
    for row in notices:
        if row.get("AllRoutesFlag") or set(row.get("AffectedRouteIDs") or []) != {6}:
            continue
        title = plain(row.get("AlertFullTitle"))
        reading = driver_wait_notice(title)
        if reading is not None:
            terminals = {reading["terminal"]}
        elif re.search(r"\b(?:waits?|queues?)\b", title, re.IGNORECASE):
            terminals = set(re.findall(r"\b(?:edmonds|kingston)\b", title.casefold()))
            if re.search(r"\b(?:both|either) terminals?\b", title, re.IGNORECASE):
                terminals.update(TERMINALS)
        else:
            continue
        if not terminals:
            continue

        raw = row.get("PublishDate")
        try:
            if not isinstance(raw, str):
                raise ValueError("missing publication time")
            if re.fullmatch(r"/Date\(\d+(?:[-+]\d{4})?\)/", raw):
                published = parse_ms_date(raw)
            else:
                published = datetime.fromisoformat(raw)
            if published is None or published.utcoffset() is None:
                raise ValueError("publication time requires an offset")
        except (ValueError, OverflowError, OSError):
            undated.update(terminals)
            continue
        if (
            published.astimezone(UTC) > received
            or (published.astimezone(PT) - timedelta(hours=3)).date() != service_day
        ):
            continue
        bulletin_id = row["BulletinID"]
        for terminal in terminals:
            by_terminal[terminal].append(
                (published.astimezone(UTC), bulletin_id, reading)
            )

    result = {}
    for terminal, candidates in by_terminal.items():
        latest = max(record[0] for record in candidates)
        winners = [record for record in candidates if record[0] == latest]
        if len(winners) != 1 or terminal in undated:
            continue
        published, bulletin_id, reading = winners[0]
        if identities[bulletin_id] == 1 and reading is not None:
            result[str(TERMINALS[terminal])] = dict(
                reading,
                bulletin_id=bulletin_id,
                published_at=published.astimezone(PT).isoformat(),
                received_at=received.astimezone(PT).isoformat(),
            )
    return result


def load_waits(path, now):
    if not path.is_file():
        return {}
    try:
        with closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.1)
        ) as db:
            return waits_at(db, now)
    except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
        logger.warning("Could not read WSF terminal waits (%s)", type(exc).__name__)
        return {}
