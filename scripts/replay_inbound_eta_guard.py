"""Score the inbound guard using the public-archive assignment reader in PR #146."""

import argparse
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NamedTuple

import backend
from backend.next_sailings import (
    _ETA_FALLBACK_RESERVE_MINUTES,
    _inbound_eta_fallback,
    predict_eta_bounded_delay,
)
from backend.replay import PT


class Case(NamedTuple):
    scheduled: float
    assigned: float
    left: float | None
    baseline: float
    actual: float | None
    route: str
    replacement: datetime | None
    vessel: str
    direction: tuple
    poll: tuple


def cases(db, lead):
    # Import the historical snapshot reader only for this replay. See setup in
    # reports/inbound-eta-guard.md.
    from scripts.backtest_wsf_delay_notices import (
        DIRECTIONS,
        horizon_forecast,
        latest,
        read_history,
    )

    slots, fleet, spaces, actuals, movements = read_history(db)
    fleet_times, space_times = sorted(fleet), sorted(spaces)
    for slot in sorted(slots):
        a, b, scheduled = slot
        issue = scheduled - lead * 60
        stamp = latest(fleet_times, issue)
        if stamp is None or issue - stamp > 360:
            continue
        fleet_poll = fleet[stamp]
        space_stamp = latest(space_times, issue)
        space_poll = (
            spaces[space_stamp]
            if space_stamp is not None and issue - space_stamp <= 600
            else {}
        )
        vessels = set(space_poll.get(slot, ()))
        vessels.update(
            vessel
            for vessel, poll in fleet_poll.items()
            if poll and poll[1] and poll[2:5] == slot
        )
        if len(vessels) != 1:
            continue
        vessel = next(iter(vessels))
        poll = fleet_poll.get(vessel)
        if (
            not poll
            or (estimate := horizon_forecast((a, b), scheduled, issue, poll)) is None
        ):
            continue
        _, docked, origin, destination, assigned, left, eta = poll
        inbound = (origin, destination) == (b, a)
        if inbound and any(
            assigned < other[2] < scheduled and names == {vessel}
            for other, names in space_poll.items()
        ):
            continue
        events = actuals.get(slot, ())
        actual = None
        if len(events) == 1:
            operated, recorded = next(iter(events))
            if (
                operated == vessel
                and recorded is not None
                and recorded > issue
                and (
                    not inbound
                    or not any(
                        (left or stamp) < when < recorded
                        and move not in (slot, (b, a, assigned))
                        for when, move in movements[vessel]
                    )
                )
            ):
                actual = recorded
        replacement = None
        route = DIRECTIONS[a, b]
        if (
            inbound
            and not docked
            and left is not None
            and eta
            and eta > left
            and eta >= issue
        ):
            replacement = _inbound_eta_fallback(
                clock(eta), clock(left), clock(issue), route
            )
        yield Case(
            scheduled,
            assigned,
            left,
            estimate[0],
            actual,
            route,
            replacement,
            vessel,
            (a, b),
            poll,
        )


def clock(stamp):
    return datetime.fromtimestamp(stamp, UTC)


def seasonal_block(stamp):
    day = (datetime.fromtimestamp(stamp, PT) - timedelta(hours=3)).date().isoformat()
    if day < "2025-12-01":
        return "Aug–Nov"
    if day < "2026-01-01":
        return "December"
    return "Jan–Mar"


def guarded(scheduled, assigned, left, route, replacement, reserve):
    eta = replacement + timedelta(minutes=reserve - _ETA_FALLBACK_RESERVE_MINUTES)
    trace = predict_eta_bounded_delay(
        int((left - assigned) // 60),
        eta,
        clock(scheduled),
        route,
        arrival_source="estimated_crossing",
    )
    return trace.predicted_departure.timestamp()


def error_counts(counts, prefix, error):
    counts[prefix + "_late10"] += error > 600
    counts[prefix + "_early10"] += error < -600
    counts[prefix + "_late2"] += error > 120
    counts[prefix + "_abs"] += abs(error)


def score(paths, lead):
    blocks = defaultdict(Counter)
    fit = defaultdict(Counter)
    for path, summer in paths:
        with closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            for (
                scheduled,
                assigned,
                left,
                baseline,
                actual,
                route,
                replacement,
                _vessel,
                _direction,
                _poll,
            ) in cases(db, lead):
                block = "June–July" if summer else seasonal_block(scheduled)
                totals = blocks[block]
                totals["issued"] += 1
                candidate = (
                    guarded(
                        scheduled,
                        assigned,
                        left,
                        route,
                        replacement,
                        _ETA_FALLBACK_RESERVE_MINUTES,
                    )
                    if replacement is not None
                    else baseline
                )
                totals["rejected"] += replacement is not None
                totals["changed"] += candidate != baseline
                if actual is None:
                    continue
                totals["scored"] += 1
                error_counts(totals, "base", baseline - actual)
                error_counts(totals, "guard", candidate - actual)
                if block == "Aug–Nov" and replacement is not None:
                    for reserve in range(13):
                        value = guarded(
                            scheduled, assigned, left, route, replacement, reserve
                        )
                        fit[reserve]["new_early10"] += (
                            baseline - actual >= -600 and value - actual < -600
                        )
                        fit[reserve]["corrected_late10"] += (
                            baseline - actual > 600 >= value - actual
                        )
    return {"lead_minutes": lead, "blocks": blocks, "development_reserve_grid": fit}


def add_archive_reader(worktree):
    if worktree:
        # Reuse #146's offline reader without replacing this checkout's predictor.
        sys.path.append(str(worktree.resolve()))
        backend.__path__.append(str(worktree.resolve() / "backend"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seasonal", type=Path)
    parser.add_argument("summer", type=Path)
    parser.add_argument(
        "--reader-worktree",
        type=Path,
        help="Checkout containing the PR #146 archive reader",
    )
    parser.add_argument("--lead", type=int, choices=(5, 10, 15), default=15)
    args = parser.parse_args()
    add_archive_reader(args.reader_worktree)
    print(
        json.dumps(
            score(((args.seasonal, False), (args.summer, True)), args.lead), indent=2
        )
    )


if __name__ == "__main__":
    main()
