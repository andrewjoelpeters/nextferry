from scripts.backtest_fill_windows import horizon, measure


def test_window_can_overlap_without_capturing_the_observed_fill_interval():
    case = ((12, 8, 2000, "Spokane"), 1000, 1010, 1100, 1200)
    covered = measure([case], (-60, 190))
    assert covered["entire_bracket"] == covered["intersects_bracket"] == 1
    assert covered["median_width_minutes"] == 3.33

    partial = measure([case], (-60, 100))
    assert partial["intersects_bracket"] == 1
    assert partial["entire_bracket"] == 0

    early = measure([case], (-60, 90))
    assert early["entirely_early"] == 1
    assert early["intersects_bracket"] == 0


def test_adaptive_window_uses_information_available_at_issue():
    reported_now = ((12, 8, 2000, "Spokane"), 1000, 1000, 1100, 1200)
    future = ((12, 8, 2000, "Spokane"), 1000, 1600, 1650, 1700)
    assert horizon(reported_now) == 0
    assert horizon(future) == 2
    stats = measure([reported_now, future], (-100, 50), {0: (-100, 200)})
    assert stats["entire_bracket"] == 1
    assert stats["entirely_early"] == 1
    assert measure([], (-60, 60))["median_width_minutes"] is None
