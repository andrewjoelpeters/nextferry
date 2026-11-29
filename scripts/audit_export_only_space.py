"""Audit fill outcomes for VesselWatch slots absent from the local event index."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime
from itertools import groupby
from pathlib import Path

from backend.drive_on import forecast, outcome
from backend.replay import PT
from scripts.compare_departure_history import read_exports, vessel_key


def joined_outcome(frames, vessel, cutoff, scheduled, actuals):
    """Accept a label only if every observed departure candidate supports it."""
    if min(actuals) <= cutoff:
        return "possibly_departed", None
    latest = max(actuals)
    points = []
    capacity = None
    future = []
    for stamp, readings in frames:
        if stamp > latest:
            break
        valid = None
        if len(readings) == 1:
            v, n, c = next(iter(readings))
            if v == vessel and c and n is not None and 0 <= n <= c:
                valid = (n, c)
        if stamp <= cutoff:
            if not valid or valid[1] != capacity:
                points.clear()
            capacity = valid[1] if valid else None
            if valid:
                points.append((stamp, valid[0]))
        else:
            future.append((stamp, valid))
    if not points or cutoff - points[-1][0] > 360 or points[-1][1] == 0:
        return "no_timely_positive", None
    state, _ = forecast(points, points[-1][0], scheduled)
    labels = set()
    samples = []
    # A swap, conflict or missing observation makes later evidence uncertain.
    for stamp, valid in future:
        if valid is None or valid[1] != capacity:
            return "interrupted_history", state
        samples.append((stamp, valid[0]))
    for actual in actuals:
        label, _ = outcome(samples, points[-1][0], actual)
        labels.add(label)
    if labels == {True}:
        return "reported_zero", state
    if labels == {False}:
        return "observed_space", state
    return (
        "insufficient_coverage" if labels == {None} else "departure_sensitive"
    ), state


def audit(db, paths, vessel, start, end):
    exported, _ = read_exports(paths, vessel, start, end)
    candidates = {
        (a, b, int(wall.replace(tzinfo=PT).timestamp())): clocks
        for ((a, b), wall), clocks in exported.items()
    }
    keyname = vessel_key(vessel)
    for a, b, s, v in db.execute(
        "SELECT departing_terminal_id,arriving_terminal_id,unixepoch(scheduled_departure),vessel_name FROM sailing_events"
    ):
        if vessel_key(v) == keyname:
            candidates.pop((a, b, s), None)
    conflicts = [key for key, clocks in candidates.items() if len(clocks) != 1]
    for key in conflicts:
        del candidates[key]
    evidence = defaultdict(set)
    for (
        a,
        b,
        s,
        v,
        vid,
        t,
    ) in db.execute("""SELECT departing_terminal_id,arriving_terminal_id,unixepoch(scheduled_departure),
        vessel_name,vessel_id,unixepoch(left_dock) FROM vessel_snapshots
        WHERE in_service AND NOT at_dock AND unixepoch(left_dock)<=unixepoch(collected_at)
        AND (substr(left_dock,-6,1) IN ('+','-') OR left_dock LIKE '%Z')
        AND (substr(scheduled_departure,-6,1) IN ('+','-') OR scheduled_departure LIKE '%Z')
        AND (substr(collected_at,-6,1) IN ('+','-') OR collected_at LIKE '%Z')"""):
        if (a, b, s) in candidates and vessel_key(v) == keyname:
            evidence[a, b, s].add((vid, t))
    raw = defaultdict(list)
    for (
        a,
        b,
        s,
        t,
        v,
        n,
        c,
    ) in db.execute("""SELECT departing_terminal_id,arriving_terminal_id,unixepoch(departure_time),
        unixepoch(collected_at),vessel_name,drive_up_space_count,max_space_count FROM sailing_space_snapshots
        WHERE (substr(collected_at,-6,1) IN ('+','-') OR collected_at LIKE '%Z')
        AND (substr(departure_time,-6,1) IN ('+','-') OR departure_time LIKE '%Z') ORDER BY 4"""):
        if (a, b, s) in candidates:
            raw[a, b, s].append((t, vessel_key(v), n, c))
    stages = Counter(with_valid_count=0, one_matching_observed_stamp=0)
    leads = {lead: Counter() for lead in (5, 15, 30)}
    for key, clocks in candidates.items():
        if any(
            v == keyname and c and n is not None and 0 <= n <= c
            for _, v, n, c in raw[key]
        ):
            stages["with_valid_count"] += 1
        obs = evidence[key]
        if not obs:
            stages["no_underway_stamp"] += 1
            continue
        if len({vid for vid, t in obs}) != 1:
            stages["ambiguous_vessel"] += 1
            continue
        times = {t for vid, t in obs}
        matching = {
            t
            for t in times
            if datetime.fromtimestamp(t, PT).strftime("%H:%M") in clocks
        }
        if len(matching) != 1:
            stages[
                "no_matching_stamp" if not matching else "multiple_matching_stamps"
            ] += 1
            continue
        stages["one_matching_observed_stamp"] += 1
        frames = [
            (t, {r[1:] for r in rows})
            for t, rows in groupby(raw[key], key=lambda r: r[0])
        ]
        for lead, counts in leads.items():
            result, state = joined_outcome(
                frames, keyname, key[2] - 60 * lead, key[2], times
            )
            counts[result] += 1
            if result in ("reported_zero", "observed_space") and state in (
                "space",
                "tight",
                "filling",
            ):
                counts["resolved_trend_calls"] += 1
    return dict(
        export_only_slots=len(candidates),
        excluded_conflicting_export_only_slots=len(conflicts),
        **stages,
        leads=leads,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("csvs", type=Path, nargs="+")
    parser.add_argument("--vessel", required=True)
    parser.add_argument("--start", required=True, type=date.fromisoformat)
    parser.add_argument("--end", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    if args.end < args.start:
        parser.error("end precedes start")
    with closing(
        sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        print(
            json.dumps(
                audit(db, args.csvs, args.vessel, args.start, args.end), sort_keys=True
            )
        )
