import csv
from datetime import date, datetime
from io import StringIO

import pytest

from scripts.benchmark_fare_demand import evaluate, fit, lookup, read_crosstab


def crosstab(total=9):
    header = ["Motorcycle", "Veh < 14 ft", "Veh 14-22 ft", "Veh 22-50 ft", "Veh 50+ ft"]
    source = StringIO()
    csv.writer(source, delimiter="\t").writerows(
        [
            ["", ""] + ["Wed 7/1/26"] * 5 + ["Thu 7/2/26"] * 5,
            ["", ""] + ["Vehicles"] * 10,
            ["Sailing", "Actual Vessel Name"] + header * 2,
            ["Grand Total", "Total", "", "1", total, "", ""] + [""] * 5,
            ["05:30", "Puyallup", "", "1", "6", "", ""] + [""] * 5,
            ["05:35", "*", "", "", "3", "", ""] + [""] * 5,
            ["05:45", "Spokane", "", "", "0", "", ""] + [""] * 5,
        ]
    )
    return source.getvalue().encode("utf-16")


def test_export_uses_reconciled_vehicle_counts_and_preserves_coverage():
    rows, audit = read_crosstab(crosstab())
    assert rows == [(date(2026, 7, 1), "05:30", 7), (date(2026, 7, 1), "05:45", 0)]
    assert audit["date_groups"] == 2
    assert audit["dates_with_vehicle_cells"] == 1
    assert audit["ambiguous_slots"] == 1

    with pytest.raises(ValueError, match="do not reconcile"):
        read_crosstab(crosstab(total=10))


def test_fit_uses_the_training_dates_and_records_support_for_fallbacks():
    training = [(date(2026, 7, day), "05:30", 10) for day in (1, 2, 3, 6)]
    testing = [(date(2026, 8, 3), "05:30", 80), (date(2026, 8, 4), "07:30", 15)]
    report = evaluate(training + testing, date(2026, 8, 1))

    assert report["training_slots"] == 4
    assert report["test_slots"] == 2
    assert report["exact_test_support"] == {"sailing_time": 1, "time_and_day_type": 1}
    assert report["mean_absolute_error_vehicle_fares"]["time_and_day_type"] == 37.5


def test_lookup_refuses_a_future_source_and_uses_the_sailing_in_pacific_time():
    prior = fit([(date(2026, 7, day), "05:30", 24) for day in (1, 2, 3, 6)])
    manifest = {
        "available_at": "2026-12-02T05:00:00-08:00",
        "directions": {"kingston": {"prior": prior}},
    }
    scheduled = datetime.fromisoformat("2026-12-02T13:30:00+00:00")
    before = datetime.fromisoformat("2026-12-02T12:59:59+00:00")
    available = datetime.fromisoformat("2026-12-02T13:00:00+00:00")
    assert lookup(manifest, "kingston", scheduled, before) == {
        "status": "source_not_yet_observed"
    }
    assert lookup(manifest, "kingston", scheduled, available) == {
        "status": "available",
        "method": "time_and_day_type",
        "median_vehicle_fares": 24,
        "samples": 4,
    }
