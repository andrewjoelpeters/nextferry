"""Build a dated demand prior from WSF's public Ridership by Sailing exports."""

import argparse
import csv
import hashlib
import json
from collections import defaultdict
from datetime import date, datetime, timedelta
from io import StringIO
from pathlib import Path
from statistics import mean, median

from backend.replay import PT

DASHBOARD = "https://public.tableau.com/views/WSF-Public/RidershipbySailingDashboard"
VEHICLE_CLASSES = {
    "Motorcycle",
    "Veh < 14 ft",
    "Veh 14-22 ft",
    "Veh 22-50 ft",
    "Veh 50+ ft",
}
MIN_SLOT_SAMPLES = 4


def fare_count(cell):
    if not cell:
        return 0
    value = int(cell.replace(",", ""))
    if value < 0:
        raise ValueError("Negative vehicle fare count")
    return value


def read_crosstab(raw):
    rows = list(csv.reader(StringIO(raw.decode("utf-16")), delimiter="\t"))
    if (
        len(rows) < 5
        or rows[2][:2] != ["Sailing", "Actual Vessel Name"]
        or rows[3][:2] != ["Grand Total", "Total"]
        or any(len(row) != len(rows[0]) for row in rows)
    ):
        raise ValueError("Expected the WSF Ridership by Sailing crosstab")
    columns = defaultdict(dict)
    fare_columns = defaultdict(list)
    for index, label in enumerate(rows[2][2:], start=2):
        day = datetime.strptime(rows[0][index], "%a %m/%d/%y").date()
        fare_columns[day].append(index)
        if label not in VEHICLE_CLASSES:
            continue
        if label in columns[day]:
            raise ValueError(f"Duplicate vehicle class on {day}")
        columns[day][label] = index
    complete = {
        day for day, classes in columns.items() if classes.keys() == VEHICLE_CLASSES
    }
    if not complete:
        raise ValueError("No dates contain all five vehicle fare classes")

    sailings = defaultdict(list)
    totals = defaultdict(int)
    reported_days = set()
    for row in rows[4:]:
        slot = datetime.strptime(row[0], "%H:%M").strftime("%H:%M")
        vessel = row[1].strip()
        for day, classes in columns.items():
            indices = classes.values()
            if not any(row[index] for index in fare_columns[day]):
                continue
            if day in complete and not any(row[index] for index in indices):
                sailings[day, slot].append((vessel, None))
                continue
            counts = {index: fare_count(row[index]) for index in indices}
            for index, value in counts.items():
                totals[index] += value
            if day in complete:
                sailings[day, slot].append((vessel, sum(counts.values())))
                reported_days.add(day)
    for classes in columns.values():
        for index in classes.values():
            if fare_count(rows[3][index]) != totals[index]:
                raise ValueError(
                    "Vehicle counts do not reconcile to the crosstab totals"
                )

    eligible = []
    ambiguous = 0
    for (day, slot), matches in sorted(sailings.items()):
        if all(count is None for _, count in matches):
            continue
        if len(matches) != 1 or matches[0][0] in ("", "*"):
            ambiguous += 1
            continue
        eligible.append((day, slot, matches[0][1]))
    return eligible, {
        "date_groups": len(fare_columns),
        "dates_with_vehicle_cells": len(reported_days),
        "incomplete_vehicle_dates": sorted(
            day.isoformat() for day in fare_columns.keys() - complete
        ),
        "ambiguous_slots": ambiguous,
        "eligible_slots": len(eligible),
        "first_export_date": min(fare_columns).isoformat(),
        "last_export_date": max(fare_columns).isoformat(),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def day_type(day):
    return "weekend" if day.weekday() >= 5 else "weekday"


def service_day(stamp):
    return (stamp.astimezone(PT) - timedelta(hours=3)).date()


def profile(samples):
    return {"median_vehicle_fares": median(samples), "samples": len(samples)}


def fit(rows):
    all_fares = []
    clocks = defaultdict(list)
    day_types = defaultdict(list)
    for day, slot, count in rows:
        all_fares.append(count)
        clocks[slot].append(count)
        day_types[f"{slot}/{day_type(day)}"].append(count)
    if not all_fares:
        raise ValueError("No eligible vehicle fare counts to fit")
    return {
        "terminal": profile(all_fares),
        "sailing_time": {
            key: profile(values)
            for key, values in sorted(clocks.items())
            if len(values) >= MIN_SLOT_SAMPLES
        },
        "time_and_day_type": {
            key: profile(values)
            for key, values in sorted(day_types.items())
            if len(values) >= MIN_SLOT_SAMPLES
        },
    }


def estimates(prior, day, slot):
    terminal = prior["terminal"]
    time = prior["sailing_time"].get(slot)
    group = prior["time_and_day_type"].get(f"{slot}/{day_type(day)}")
    return terminal, time, group


def evaluate(rows, test_start):
    training = [row for row in rows if row[0] < test_start]
    testing = [row for row in rows if row[0] >= test_start]
    return {
        "training_slots": len(training),
        "test_start": test_start.isoformat(),
        **evaluate_prior(fit(training), testing),
    }


def evaluate_prior(prior, testing):
    if not testing:
        raise ValueError("No eligible fares in the evaluation block")
    errors = defaultdict(list)
    support = {"sailing_time": 0, "time_and_day_type": 0}
    for day, slot, count in testing:
        terminal, time, group = estimates(prior, day, slot)
        support["sailing_time"] += time is not None
        support["time_and_day_type"] += group is not None
        for method, estimate in (
            ("terminal", terminal),
            ("sailing_time", time or terminal),
            ("time_and_day_type", group or time or terminal),
        ):
            errors[method].append(abs(estimate["median_vehicle_fares"] - count))
    return {
        "test_slots": len(testing),
        "exact_test_support": support,
        "mean_absolute_error_vehicle_fares": {
            key: round(mean(values), 2) for key, values in errors.items()
        },
    }


def build_prior(exports, received_at, test_start):
    if received_at.utcoffset() is None:
        raise ValueError("The public receipt clock requires a time zone")
    directions = {}
    for origin, path in exports.items():
        rows, audit = read_crosstab(path.read_bytes())
        if date.fromisoformat(audit["last_export_date"]) >= service_day(received_at):
            raise ValueError("The export contains an incomplete service day at receipt")
        directions[origin] = {
            "source_audit": audit,
            "evaluation": evaluate(rows, test_start),
            "prior": fit(rows),
        }
    if len({value["source_audit"]["sha256"] for value in directions.values()}) != len(
        directions
    ):
        raise ValueError("Each departure terminal requires a distinct filtered export")
    return {
        "version": "wsf-vehicle-fare-prior-v1",
        "source": DASHBOARD,
        "available_at": received_at.isoformat(),
        "directions": directions,
    }


def lookup(manifest, origin, scheduled, issued):
    if scheduled.utcoffset() is None or issued.utcoffset() is None:
        raise ValueError("Scheduled and issue clocks require time zones")
    if issued < datetime.fromisoformat(manifest["available_at"]):
        return {"status": "source_not_yet_observed"}
    if origin not in manifest["directions"]:
        return {"status": "no_direction"}
    local = scheduled.astimezone(PT)
    terminal, time, group = estimates(
        manifest["directions"][origin]["prior"],
        service_day(local),
        local.strftime("%H:%M"),
    )
    method = "time_and_day_type" if group else "sailing_time" if time else "terminal"
    return {"status": "available", "method": method, **(group or time or terminal)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser(
        "build", help="Audit exports, evaluate a dated holdout and fit a prior"
    )
    build.add_argument("--edmonds", type=Path, required=True)
    build.add_argument("--kingston", type=Path, required=True)
    build.add_argument("--received-at", type=datetime.fromisoformat, required=True)
    build.add_argument("--test-start", type=date.fromisoformat, required=True)
    query = commands.add_parser(
        "lookup", help="Read a prior by a known forecast issue time"
    )
    query.add_argument("manifest", type=Path)
    query.add_argument("--origin", choices=("edmonds", "kingston"), required=True)
    query.add_argument("--scheduled", type=datetime.fromisoformat, required=True)
    query.add_argument("--issued-at", type=datetime.fromisoformat, required=True)
    args = parser.parse_args()
    if args.command == "build":
        output = build_prior(
            {"edmonds": args.edmonds, "kingston": args.kingston},
            args.received_at,
            args.test_start,
        )
    else:
        output = lookup(
            json.loads(args.manifest.read_text()),
            args.origin,
            args.scheduled,
            args.issued_at,
        )
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
