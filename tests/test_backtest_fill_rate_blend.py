from scripts.backtest_fill_rate_blend import apply, errors, fit, short_points, summarize


def forecast(readings):
    return ((12, 8, 9000, "Spokane"), 7000, 7600, 7300, 7400, 9000, readings)


def test_short_rate_preserves_the_current_window_after_a_count_increase():
    case = forecast([(6100, 110), (6500, 80), (6600, 85), (7000, 25)])
    assert short_points(case) == {10: 7600, 15: 7600, 20: 7600}


def test_blend_limits_large_changes_and_can_avoid_new_late_points():
    case = forecast([(6300, 125), (6600, 65), (7000, 25)])
    short = short_points(case)
    assert apply(case, short, None) == case[2]
    assert apply(case, short, (15, 0.5, 5, False)) < case[2]
    assert apply(case, {15: 7000}, (15, 1, 2, True)) == 7480
    assert apply(case, {15: 8900}, (15, 1, 5, True)) == case[2]
    report = summarize([(case, short)], (15, 1, 5, True))
    assert report["avoided_late"] == 1
    assert report["introduced_late"] == 0
    assert errors(case, case[4]) == (0, 0)


def test_training_keeps_baseline_on_equal_interval_loss():
    case = forecast([(6300, 60), (6600, 40), (7000, 10)])
    assert fit([(case, dict.fromkeys((10, 15, 20), case[2]))]) is None
