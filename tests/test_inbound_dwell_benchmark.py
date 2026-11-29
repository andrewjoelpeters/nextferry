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
