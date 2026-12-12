"""Compare two drive-on replays against shared raw WSF space observations."""

import argparse
import json
from collections import Counter
from pathlib import Path

from backend.config import TRACKED_DIRECTIONS
from scripts.score_public_next_departure import (
    fresh_board,
    pair_capture,
    read_ndjson,
)
from scripts.score_public_predictions import departure_clocks, public_boards
from scripts.score_public_terminal_space import (
    point_vs_transition,
    raw_space_evidence,
    terminal_frames,
)

MODELS = ("reference", "candidate")
ZERO = ("zero_at_cutoff", "zero_seen_before_departure")
POSITIVE = "positive_through_near_departure_read"
ACTIONS = ("space", "tight", "filling", "full")


def deck_outcome(slot, cutoff, events, conflicts, live_ids, frames):
    matching = events.get(slot, ())
    if slot in conflicts or len(matching) > 1:
        return {"status": "ambiguous_departure"}
    if not matching:
        return {"status": "no_departure_evidence"}
    vessel, actual = next(iter(matching))
    identity = live_ids[slot, vessel, actual]
    truth = dict(vessel=vessel, vessel_id=identity, actual_departure=actual)
    if actual <= cutoff:
        return dict(truth, status="departed_by_cutoff")
    evidence, capacity = raw_space_evidence(
        slot, cutoff, actual, (identity, vessel), frames, opening=True
    )
    return dict(truth, **evidence, capacity=capacity)


def drive_on_call(board, slot, truth):
    if board is None:
        return {"status": "no_recent_outlook"}
    received, _, issue, roster, rows = board
    matches = rows.get(slot, ())
    if not matches and slot not in roster:
        return {"status": "slot_absent_at_cutoff"}
    if len(matches) != 1 or matches[0].get("observed") != issue:
        return {"status": "no_unique_forecast"}
    row = matches[0]
    state, vessel, point = row.get("state"), row.get("vessel"), row.get("fill")
    if (
        state not in ACTIONS
        or not vessel
        or row.get("availability") in ("ambiguous", "reassigned")
    ):
        return dict(status="no_drive_on_call", state=state, vessel=vessel)
    call = dict(
        status="issued",
        state=state,
        vessel=vessel,
        issued=received,
        fill=point,
        on_board_timetable=slot in roster,
    )
    if truth.get("vessel") is not None and vessel != truth["vessel"]:
        return dict(call, status="assignment_conflict")
    if truth["status"] == "departed_by_cutoff":
        return dict(call, status="call_after_departure")
    if truth["status"] not in (*ZERO, POSITIVE):
        return call
    if type(row.get("capacity")) is not int or row["capacity"] <= 0:
        return dict(call, status="unverified_forecast_deck")
    if row["capacity"] != truth["capacity"]:
        return dict(call, status="assignment_conflict")
    comparison = point_vs_transition(state, point, truth)
    return dict(call, status="resolved", point_vs_observed_transition=comparison)


def summarize(cases):
    summary = dict(
        sailings=len(cases),
        outcomes=Counter(case["truth"]["status"] for case in cases),
        shared_resolved=sum(
            all(call["status"] == "resolved" for call in case["forecasts"].values())
            for case in cases
        ),
        shared_resolved_room=sum(
            all(
                call["status"] == "resolved" and call["state"] == "space"
                for call in case["forecasts"].values()
            )
            for case in cases
        ),
    )
    for name in MODELS:
        calls = Counter()
        for case in cases:
            call, truth = case["forecasts"][name], case["truth"]
            status = call["status"]
            calls[status] += 1
            if "issued" in call:
                calls["all_calls_issued"] += 1
                calls["room_calls_issued"] += call["state"] == "space"
                calls["issued_without_board_timetable"] += not call[
                    "on_board_timetable"
                ]
            if status == "resolved":
                room = call["state"] == "space"
                calls["room_calls_resolved"] += room
                calls["room_calls_with_observed_zero"] += (
                    room and truth["status"] in ZERO
                )
                calls["room_calls_with_zero_at_cutoff"] += (
                    room and truth["status"] == "zero_at_cutoff"
                )
                calls["room_calls_followed_by_zero"] += (
                    room and "zero_after_cutoff_received" in truth
                )
                calls["full_calls_with_positive_near_departure"] += (
                    call["state"] in ("full", "filling") and truth["status"] == POSITIVE
                )
                if comparison := call["point_vs_observed_transition"]:
                    calls[f"fill_point_{comparison}"] += 1
        summary[name] = calls
    return summary


def score(reference, candidate, timetable, raw, leads):
    frames = terminal_frames(raw)
    events, conflicts, _, live_ids = departure_clocks(reference)
    boards = tuple(list(public_boards(stream)) for stream in (reference, candidate))
    times = tuple([board[0] for board in stream] for stream in boards)
    start = reference[0]["outlook"]["started"]
    end = reference[-1]["outlook"]["received"]
    reports = {}
    for lead in leads:
        cases = []
        for slot in sorted(timetable):
            cutoff = slot[2] - 60 * lead
            if not start <= cutoff <= end:
                continue
            truth = deck_outcome(slot, cutoff, events, conflicts, live_ids, frames)
            forecasts = {
                name: drive_on_call(fresh_board(stream, receipts, cutoff), slot, truth)
                for name, stream, receipts in zip(MODELS, boards, times, strict=True)
            }
            cases.append(
                dict(slot=slot, cutoff=cutoff, truth=truth, forecasts=forecasts)
            )
        reports[lead] = dict(
            summary=summarize(cases),
            directions={
                f"{a}-{b}": summarize(
                    [row for row in cases if row["slot"][:2] == (a, b)]
                )
                for a, b in sorted(TRACKED_DIRECTIONS)
            },
            sailings=cases,
        )
    return dict(
        terminal_space_polls=len(frames),
        usable_terminal_space_polls=sum(frame[2] is not None for frame in frames),
        usable_outlook_reads=dict(zip(MODELS, map(len, boards), strict=True)),
        leads=reports,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--wsf-inputs", type=Path, required=True)
    parser.add_argument(
        "--lead", type=int, nargs="+", choices=(5, 15, 30), default=[15]
    )
    args = parser.parse_args()
    try:
        reference, candidate, timetable, raw = pair_capture(
            read_ndjson(args.reference),
            read_ndjson(args.candidate),
            read_ndjson(args.wsf_inputs),
        )
    except (KeyError, TypeError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(score(reference, candidate, timetable, raw, args.lead), indent=2))


if __name__ == "__main__":
    main()
