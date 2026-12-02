from datetime import UTC, datetime

from scripts.check_publication_timing import next_reference, timing


def response(started, received, data=None, etag=None):
    return dict(started=started, received=received, data=data, etag=etag)


def outlook(started, received, issue, etag=None):
    return response(started, received, {"now": issue, "sailings": []}, etag)


def test_publication_bound_respects_transport_and_whole_second_precision():
    old = timing(outlook(105, 106, 90, "old"), response(106, 107), None)
    meta = {"generated_at": datetime.fromtimestamp(100.2, UTC).isoformat()}
    row = timing(outlook(110, 111, 100, "new"), response(111, 112, meta), old)
    assert row["status"] == "new_issue"
    assert row["matching_meta_generation"] == 100.2
    assert row["publication_delay_seconds_bounds"] == [4, 11]
    assert row["age_using_meta_seconds"] == 10.8


def test_unmatched_metadata_and_same_second_replacement_are_separate():
    old = timing(outlook(105, 106, 100, "old"), response(106, 107), None)
    meta = {"generated_at": datetime.fromtimestamp(101.2, UTC).isoformat()}
    row = timing(outlook(110, 111, 100, "new"), response(111, 112, meta), old)
    assert row["status"] == "same_second_replacement"
    assert row["matching_meta_generation"] is None
    assert "publication_delay_seconds_bounds" not in row


def test_failed_regressed_or_clock_inconsistent_reads_do_not_establish_bounds():
    missing_meta = response(106, 107)
    old = timing(outlook(105, 106, 100), missing_meta, None)
    assert timing(response(108, 109), missing_meta, old)["status"] == "no_outlook"
    assert (
        timing(outlook(108, 109, 90), missing_meta, old)["status"] == "clock_regressed"
    )
    row = timing(outlook(110, 111, 120), missing_meta, old)
    assert "publication_delay_seconds_bounds" not in row

    assert (
        timing(response(110, 111, {"now": 110}), missing_meta, old)["status"]
        == "no_outlook"
    )
    reversed_anchor = timing(outlook(107, 106, 100), missing_meta, None)
    assert "publication_delay_seconds_bounds" not in timing(
        outlook(110, 111, 110), missing_meta, reversed_anchor
    )


def test_regression_preserves_the_high_water_mark_but_invalidates_its_timing_anchor():
    previous = None
    rows = []
    for i, issue in enumerate((100, 90, 90, 110, 100, 110, 120)):
        now = 100 + 5 * i
        row = timing(outlook(now, now + 1, issue), response(now + 1, now + 2), previous)
        rows.append(row)
        previous = next_reference(previous, row)
    assert [row["status"] for row in rows] == [
        "first_sample",
        "clock_regressed",
        "clock_regressed",
        "new_issue",
        "clock_regressed",
        "repeated",
        "new_issue",
    ]
    assert [
        row["issue"] for row in rows if "publication_delay_seconds_bounds" in row
    ] == [120]
