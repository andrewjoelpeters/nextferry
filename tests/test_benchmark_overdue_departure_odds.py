from collections import Counter, defaultdict

from scripts.benchmark_overdue_departure_odds import (
    OUTCOMES,
    checkpoints,
    evaluate,
    fit,
    keys,
    probabilities,
)

TRIP = (30, 3, 7, 1000)


def row(received, actual, inbound=None, trip=TRIP):
    return "sea-bi", trip, received, received, inbound, actual


def selected(rows, *, newer=()):
    fleet = defaultdict(lambda: defaultdict(set))
    for _, slot, received, *_ in rows:
        vessel, origin, destination, scheduled = slot
        fleet[vessel][received].add((origin, destination, scheduled, 1, 1))
    for vessel, received, state in newer:
        fleet[vessel][received].add(state)
    return list(checkpoints(rows, fleet))


def test_queries_use_the_latest_receipt_at_or_before_the_checkpoint():
    first, second, *rest = selected([row(1200, 1420), row(1301, 1420)])
    assert (first["minutes"], first["received"], first["label"]) == (
        5,
        1200,
        "next_five_minutes",
    )
    assert (second["minutes"], second["received"], second["label"]) == (
        10,
        1301,
        "already_departed",
    )
    assert not rest


def test_receipts_with_disagreement_or_an_earlier_departure_are_left_unresolved():
    [ambiguous] = selected([row(1010, 1400), row(1010, 1600)])
    assert ambiguous["label"] == "ambiguous_receipt"
    [conflicted] = selected([row(1010, 1005)])
    assert conflicted["label"] == "departure_conflicts_with_dock_receipt"


def test_sparse_detail_falls_back_but_an_unsupported_checkpoint_withholds_odds():
    [case] = selected([row(1220, 1450, ("sea-bi", 3, 2))])
    route, age, inbound, freshness = keys(case)
    counts = {
        route: Counter(next_five_minutes=50, already_departed=50),
        age: Counter(next_five_minutes=50),
        inbound: Counter(next_five_minutes=49),
        freshness: Counter(),
    }
    estimates = probabilities(counts, case)
    assert [value[1] for value in estimates.values()] == [1, 2, 2, 2]
    assert sum(estimates["freshness"][0]) == 1
    assert len(estimates["freshness"][0]) == len(OUTCOMES)
    assert probabilities(counts, dict(case, minutes=60)) is None


def test_training_cutoff_requires_the_actual_to_have_occurred():
    [case] = selected([row(1010, 1400)])
    assert not fit([case], 1400)
    assert all(cell.total() == 1 for cell in fit([case], 1401).values())


def test_test_reports_unknown_cases_and_scores_only_matched_outcomes():
    [case] = selected([row(1010, 1400)])
    cells = fit([case] * 50, 1500)
    late_clock_conflict = dict(case, label="departure_conflicts_with_dock_receipt")
    result = evaluate([case, late_clock_conflict], cells, 1300)["sea-bi"]["summary"]
    assert result["queries"] == 2
    assert result["paired_queries"] == result["distinct_paired_sailings"] == 1
    assert result["labels"] == {
        "next_five_minutes": 1,
        "departure_conflicts_with_dock_receipt": 1,
    }
    assert result["models"]["freshness"]["next_five_brier"] < 0.01


def test_a_newer_underway_poll_prevents_scoring_an_older_dock_assignment():
    docked = row(1200, 1230)
    assert selected([docked])[0]["label"] == "already_departed"
    assert selected([docked], newer=[(30, 1250, (3, 7, 1000, 0, 1))]) == []


def test_a_disputed_assignment_at_the_same_receipt_is_ineligible():
    assert selected([row(1200, 1420)], newer=[(30, 1200, (7, 3, 1030, 1, 1))]) == []
