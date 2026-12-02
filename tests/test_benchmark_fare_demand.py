import csv
from datetime import date, datetime
from io import StringIO

import pytest

from scripts.benchmark_fare_demand import (
    build_prior,
    evaluate,
    fit,
    lookup,
    read_crosstab,
)


def crosstab(total=9, passenger_rival=False):
    header = [
        "Motorcycle",
        "Veh < 14 ft",
        "Veh 14-22 ft",
        "Veh 22-50 ft",
        "Veh 50+ ft",
        "Walk-ons",
    ]
    source = StringIO()
    rows = [
        ["", ""] + ["Wed 7/1/26"] * 6 + ["Thu 7/2/26"] * 6,
        ["", ""] + (["Vehicles"] * 5 + ["Passengers"]) * 2,
        ["Sailing", "Actual Vessel Name"] + header * 2,
        ["Grand Total", "Total", "", "1", total, "", "", "3" if passenger_rival else ""]
        + [""] * 5
        + ["7"],
        ["05:30", "Puyallup", "", "1", "6", "", "", ""] + [""] * 6,
        ["05:35", "*", "", "", "3", "", "", ""] + [""] * 6,
        ["05:45", "Spokane", "", "", "0", "", "", ""] + [""] * 6,
        ["05:55", "Spokane"] + [""] * 11 + ["7"],
    ]
    if passenger_rival:
        rows.append(["05:30", "Spokane"] + [""] * 5 + ["3"] + [""] * 6)
    csv.writer(source, delimiter="\t").writerows(rows)
    return source.getvalue().encode("utf-16")


def test_export_uses_reconciled_vehicle_counts_and_preserves_coverage():
    rows, audit = read_crosstab(crosstab())
    assert rows == [(date(2026, 7, 1), "05:30", 7), (date(2026, 7, 1), "05:45", 0)]
    assert audit["date_groups"] == 2
    assert audit["dates_with_vehicle_cells"] == 1
    assert audit["ambiguous_slots"] == 1

    with pytest.raises(ValueError, match="do not reconcile"):
        read_crosstab(crosstab(total=10))


def test_passenger_only_competitor_disqualifies_a_vehicle_observation():
    rows, audit = read_crosstab(crosstab(passenger_rival=True))

    assert rows == [(date(2026, 7, 1), "05:45", 0)]
    assert audit["dates_with_vehicle_cells"] == 1
    assert audit["ambiguous_slots"] == 2


def test_incomplete_vehicle_day_is_excluded_and_other_days_are_retained():
    rows = list(csv.reader(StringIO(crosstab().decode("utf-16")), delimiter="\t"))
    missing = rows[2].index("Veh 50+ ft", 8)
    for row in rows:
        row.pop(missing)
    # This earlier day stays usable while the incomplete later day has a count.
    rows[3][10] = rows[-1][10] = "8"
    source = StringIO()
    csv.writer(source, delimiter="\t").writerows(rows)

    eligible, audit = read_crosstab(source.getvalue().encode("utf-16"))
    assert eligible == [(date(2026, 7, 1), "05:30", 7), (date(2026, 7, 1), "05:45", 0)]
    assert audit["date_groups"] == 2
    assert audit["dates_with_vehicle_cells"] == 1
    assert audit["incomplete_vehicle_dates"] == ["2026-07-02"]

    rows[3][10] = "10"
    source = StringIO()
    csv.writer(source, delimiter="\t").writerows(rows)
    with pytest.raises(ValueError, match="do not reconcile"):
        read_crosstab(source.getvalue().encode("utf-16"))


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


def test_after_midnight_lookup_uses_the_previous_service_day():
    prior = fit(
        [(date(2026, 7, day), "00:45", 30) for day in (3, 10, 17, 24)]
        + [(date(2026, 7, day), "00:45", 90) for day in (4, 11, 18, 25)]
    )
    manifest = {
        "available_at": "2026-12-02T05:00:00-08:00",
        "directions": {"edmonds": {"prior": prior}},
    }
    early_saturday = datetime.fromisoformat("2026-12-05T00:45:00-08:00")
    late_friday = datetime.fromisoformat("2026-12-04T23:30:00-08:00")
    result = lookup(manifest, "edmonds", early_saturday, late_friday)
    assert result["method"] == "time_and_day_type"
    assert result["median_vehicle_fares"] == 30


def test_receipt_after_midnight_cannot_claim_the_current_service_day(tmp_path):
    export = tmp_path / "edmonds.csv"
    export.write_bytes(crosstab())
    with pytest.raises(ValueError, match="incomplete service day"):
        build_prior(
            {"edmonds": export},
            datetime.fromisoformat("2026-07-03T00:10:00-07:00"),
            date(2026, 7, 2),
        )
