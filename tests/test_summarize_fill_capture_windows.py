from datetime import date

from scripts.summarize_fill_capture_windows import summarize


def test_observed_zero_counts_keep_unresolved_outcomes_and_distinct_service_days():
    start = date(2026, 1, 5)
    weekday = date(2026, 1, 6)
    saturday = date(2026, 1, 10)

    def row(day, label):
        return day, 8, 4, day.weekday() >= 5, 5, "unknown", "unknown", label

    [weekdays, weekends] = summarize(
        [
            row(date(2026, 1, 4), True),
            row(start, True),
            row(start, True),
            row(weekday, False),
            row(weekday, None),
            row(saturday, None),
        ],
        start,
    )
    assert weekdays == {
        "origin": 8,
        "weekend": False,
        "local_hour_start": 15,
        "local_hour_end": 18,
        "service_days": 2,
        "service_days_with_zero": 1,
        "eligible": 4,
        "later_zero": 2,
        "positive_near_departure": 1,
        "unresolved": 1,
    }
    assert weekends["eligible"] == weekends["unresolved"] == 1
    assert weekends["later_zero"] == weekends["service_days_with_zero"] == 0
