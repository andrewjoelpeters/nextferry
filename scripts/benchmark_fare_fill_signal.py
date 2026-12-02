"""Test transfer of a WSF fare prior and its incremental value for fill risk."""

import argparse
import hashlib
import json
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from statistics import mean

from sklearn.ensemble import HistGradientBoostingClassifier

from backend.replay import PT
from scripts.benchmark_fare_demand import (
    estimates,
    evaluate_prior,
    fit,
    read_crosstab,
    service_day,
)

TRAIN_END = date(2025, 12, 29)
TEST_START = {"winter": date(2026, 1, 5), "summer": date(2026, 6, 19)}
ORIGINS = {"edmonds": 8, "kingston": 12}
RISK_LIMIT = 0.05


def features(sample, fare_prior):
    local = datetime.fromtimestamp(sample["scheduled"], PT)
    terminal, clock, group = estimates(
        fare_prior, service_day(local), local.strftime("%H:%M")
    )
    base = (*sample["space"], *sample["vessel_context"], local.hour * 60 + local.minute)
    return base, (group or clock or terminal)["median_vehicle_fares"], group is not None


def model():
    return HistGradientBoostingClassifier(
        max_iter=150,
        max_leaf_nodes=7,
        max_depth=3,
        min_samples_leaf=40,
        l2_regularization=5,
        random_state=803,
    )


def metrics(rows, probabilities):
    resolved = [
        (row["filled"], probability)
        for row, probability in zip(rows, probabilities, strict=True)
        if row["filled"] is not None
    ]
    room = [
        row
        for row, probability in zip(rows, probabilities, strict=True)
        if row["widened"] == "space" and probability <= RISK_LIMIT
    ]
    return {
        "brier": round(
            mean((probability - filled) ** 2 for filled, probability in resolved), 6
        )
        if resolved
        else None,
        "room_calls": len(room),
        "room_outcomes_resolved": sum(row["filled"] is not None for row in room),
        "room_then_reported_zero": sum(row["filled"] is True for row in room),
    }


def compare_fill(samples, profiles, last_fare_date):
    training, holdouts = [], defaultdict(list)
    slots = set()
    for sample in samples:
        prior = profiles.get(sample["origin"])
        if prior is None:
            continue
        day = date.fromisoformat(sample["day"])
        period = sample["period"]
        scheduled = sample["scheduled"]
        slot = sample["origin"], scheduled
        if period not in TEST_START or day != service_day(
            datetime.fromtimestamp(scheduled, PT)
        ):
            raise ValueError("Fill sample has an inconsistent period or service day")
        if slot in slots:
            raise ValueError("Duplicate fill example for a scheduled sailing")
        slots.add(slot)
        if day <= last_fare_date:
            raise ValueError("The source fare dates must precede the fill examples")
        base, fares, exact = features(sample, prior)
        row = dict(sample, base=base, expanded=(*base, fares), exact=exact)
        if period == "winter" and day < TRAIN_END and row["filled"] is not None:
            training.append(row)
        elif day >= TEST_START[period]:
            holdouts[period].append(row)
    labels = [row["filled"] for row in training]
    if len(set(labels)) != 2:
        raise ValueError("Expected resolved open and filled training examples")
    models = {}
    for name, feature in (("live_inputs", "base"), ("plus_fare_prior", "expanded")):
        models[name] = model().fit([row[feature] for row in training], labels), feature
    results = {}
    for period in TEST_START:
        rows = holdouts[period]
        if not rows:
            raise ValueError(f"No fill examples in the {period} test block")
        results[period] = {
            "eligible": len(rows),
            "resolved": sum(row["filled"] is not None for row in rows),
            "reported_zero": sum(row["filled"] is True for row in rows),
            "exact_fare_group": sum(row["exact"] for row in rows),
            "models": {
                name: metrics(
                    rows, trained.predict_proba([row[feature] for row in rows])[:, 1]
                )
                for name, (trained, feature) in models.items()
            },
        }
    return {
        "training_resolved": len(training),
        "training_reported_zero": sum(labels),
        "room_risk_limit": RISK_LIMIT,
        "test_blocks": results,
    }


def compare(older, later, sample_path):
    profiles, transfer, end = {}, {}, []
    for terminal, origin in ORIGINS.items():
        historical, source_audit = read_crosstab(older[terminal].read_bytes())
        testing, test_audit = read_crosstab(later[terminal].read_bytes())
        last = date.fromisoformat(source_audit["last_export_date"])
        if last >= date.fromisoformat(test_audit["first_export_date"]):
            raise ValueError("Later fare data must follow the historical fare profile")
        end.append(last)
        profiles[origin] = fit(historical)
        transfer[terminal] = {
            "profile_source": source_audit,
            "test_source": test_audit,
            **evaluate_prior(profiles[origin], testing),
        }
    for field in ("profile_source", "test_source"):
        if len({result[field]["sha256"] for result in transfer.values()}) != len(
            ORIGINS
        ):
            raise ValueError("Each terminal requires a distinct filtered export")
    raw = sample_path.read_bytes()
    return {
        "fare_transfer": transfer,
        "retrospective_fill_comparison": {
            "sample_sha256": hashlib.sha256(raw).hexdigest(),
            **compare_fill(
                [json.loads(line) for line in raw.splitlines() if line.strip()],
                profiles,
                max(end),
            ),
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for period in ("older", "later"):
        for terminal in ORIGINS:
            parser.add_argument(f"--{period}-{terminal}", type=Path, required=True)
    parser.add_argument("fill_samples", type=Path)
    args = parser.parse_args()
    exports = {
        period: {
            terminal: getattr(args, f"{period}_{terminal}") for terminal in ORIGINS
        }
        for period in ("older", "later")
    }
    print(
        json.dumps(
            compare(exports["older"], exports["later"], args.fill_samples), indent=2
        )
    )


if __name__ == "__main__":
    main()
