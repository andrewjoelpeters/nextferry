from scripts.benchmark_inbound_dwell import TRAIN_END, fit


def test_training_guard_preserves_threshold_and_ignores_future_outcomes():
    rows = []
    for route in ("sea-bi", "ed-king"):
        for index, remaining in enumerate([500] * 40 + [0, -180]):
            clock = TRAIN_END - 1000 - index
            trip = (1, 8, 12, clock - 60)
            rows.append((route, trip, clock, clock, (route, 0, 0), clock + remaining))
        # This observation would restrict the offset to zero if it leaked into fitting.
        rows.append(
            (
                route,
                (1, 8, 12, TRAIN_END),
                TRAIN_END + 120,
                TRAIN_END + 120,
                (route, 0, 0),
                TRAIN_END,
            )
        )
    guarded = fit(rows, guard_late_calls=True)
    # Zero residual permits exactly two minutes. An already-late poll adds no new miss.
    assert all(
        offset == 2 for matrix in guarded.values() for band in matrix for offset in band
    )


def test_windows_weight_each_assignment_once_and_score_both_tails():
    from scripts.benchmark_inbound_dwell import TEST_START, departure_windows

    def row(clock, index, remaining):
        return (
            "sea-bi",
            (1, 3, 7, clock - 60 + index),
            clock,
            clock,
            ("sea-bi", 0, 0),
            clock + remaining,
        )

    clock = TRAIN_END - 10000
    training = [row(clock, i, 600 if i < 20 else 1200) for i in range(40)]
    # Repeated receipt of one sailing must not change the two quantiles.
    test = [row(TEST_START + 100, i, r) for i, r in enumerate([540, 600, 1260])]
    for result in departure_windows(training + [training[0]] * 400 + test, test + test):
        assert (result["sailings"], result["before"], result["after"]) == (3, 1, 1)
        assert result["mean_width"] == 10
        assert result["interval_score"] == 16.67
