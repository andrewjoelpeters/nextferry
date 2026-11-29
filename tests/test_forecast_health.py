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
                    eligible=14,
                    fill_time_issued=0,
                    fill_time_bracketed=0,
                    fill_time_forecast_early=0,
                    fill_time_forecast_late=0,
                    fill_time_median_minimum_error_minutes=None,
                    fill_time_median_bracket_minutes=None,
                    conditional_issued=3,
                    conditional_scored=2,
                    scored_fraction=12 / 14,
                    false_room_fraction=0,
                    departure_mae_minutes=1,
                    scored=12,
                    departure_samples=10,
                    predicted_space=10,
                    false_reassurance=int(day == last and lead == 15),
                    departure_late_over_10=0,
                )
                for lead in (5, 15, 30)
            }
    html, alerts = render(days)
    assert "<td>2 / 3</td>" in html
    assert len(alerts) == 1 and "15-minute false room rate 10.0%" in alerts[0]
    days[last][5].update(fill_time_bracketed=1, fill_time_issued=1)
    _, incomplete = render(days)
    assert any("fill_time_median_bracket_minutes" in warning for warning in incomplete)


def test_incomplete_legacy_report_is_flagged(tmp_path):
    days = load_days(tmp_path, date(2026, 11, 28))
    days[max(days)][15] = {"departure_samples": 29, "scored": 23, "predicted_space": 20}
    html, alerts = render(days)
    assert any("lacks required measurements" in x for x in alerts)
    assert "insufficient data" in html


def test_combined_exports_do_not_hide_duplicate_lead(tmp_path):
    import pytest

    (tmp_path / "2026-11-28.json").write_text(
        '[{"lead_minutes":15,"source":"candidate"},{"lead_minutes":15,"source":"published"}]'
    )
    with pytest.raises(ValueError, match="Duplicate lead"):
        load_days(tmp_path, date(2026, 11, 28))
