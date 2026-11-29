from datetime import date, timedelta

from scripts.forecast_health import load_days, render


def test_missing_history_is_not_zero(tmp_path):
    days = load_days(tmp_path, date(2026, 11, 28))
    html, alerts = render(days)
    assert len(alerts) == 3 and "0/28 days measured" in html and "No score" in html


def test_monitor_compares_costly_errors_only_at_matching_lead(tmp_path):
    days = load_days(tmp_path, date(2026, 11, 28))
    last = max(days)
    for day in days:
        if last - day <= timedelta(days=7):
            days[day] = {
                lead: dict(
                    scored=10,
                    departure_samples=10,
                    predicted_space=10,
                    false_reassurance=int(day == last and lead == 15),
                    departure_late_over_10=0,
                )
                for lead in (5, 15, 30)
            }
    _, alerts = render(days)
    assert len(alerts) == 1 and "15-minute false room rate 10.0%" in alerts[0]
