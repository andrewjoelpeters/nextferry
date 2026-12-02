from scripts.benchmark_space_poll_gap import compare_drop, observed_outcome


def test_one_dropped_read_keeps_the_latest_real_count():
    points = [(stamp, 65 - index) for index, stamp in enumerate(range(600, 1081, 60))]
    scores = compare_drop(points, 1380, 1)
    assert scores == {
        "intact": ("space", None),
        "reset": ("unknown", None),
        "bridge": ("space", None),
    }
    assert compare_drop([*points[:-1], (1140, 55)], 1380, 1) is None


def test_poll_gap_outcome_uses_strict_clocks_and_requires_the_same_deck():
    valid = [(1080, {("A", 15, 100)}), (1140, {("A", 10, 100)})]
    later_zero = (1200, {("A", 0, 100)})
    assignment = {("A", 1260)}
    assert (
        observed_outcome([*valid, later_zero], 1080, assignment, "A", 100, 1080)
        == "later_zero"
    )
    assert (
        observed_outcome([*valid, later_zero], 1080, {("A", 1200)}, "A", 100, 1080)
        == "positive_near_departure"
    )
    assert (
        observed_outcome(
            [(1080, {("A", 0, 100)}), *valid[1:]], 1080, {("A", 1200)}, "A", 100, 1080
        )
        == "positive_near_departure"
    )
    assert (
        observed_outcome(
            [*valid, later_zero], 1080, {("A", 1260), ("B", 1250)}, "A", 100, 1080
        )
        == "unresolved"
    )
    assert (
        observed_outcome(
            [*valid, (1200, {("A", 0, 101)})], 1080, assignment, "A", 100, 1080
        )
        == "unresolved"
    )
