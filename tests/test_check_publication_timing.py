from datetime import UTC, datetime

from scripts.check_publication_timing import timing


def response(started, received, data=None, etag=None):
    return dict(started=started, received=received, data=data, etag=etag)


def test_publication_bound_respects_transport_and_whole_second_precision():
    old = timing(response(105, 106, {"now": 90}, "old"), response(106, 107), None)
    meta = {"generated_at": datetime.fromtimestamp(100.2, UTC).isoformat()}
    row = timing(response(110, 111, {"now": 100}, "new"), response(111, 112, meta), old)
    assert row["status"] == "new_issue"
    assert row["matching_meta_generation"] == 100.2
    assert row["publication_delay_seconds_bounds"] == [4, 11]
    assert row["age_using_meta_seconds"] == 10.8


def test_unmatched_metadata_and_same_second_replacement_are_separate():
    old = timing(response(105, 106, {"now": 100}, "old"), response(106, 107), None)
    meta = {"generated_at": datetime.fromtimestamp(101.2, UTC).isoformat()}
    row = timing(response(110, 111, {"now": 100}, "new"), response(111, 112, meta), old)
    assert row["status"] == "same_second_replacement"
    assert row["matching_meta_generation"] is None
    assert "publication_delay_seconds_bounds" not in row


def test_failed_regressed_or_clock_inconsistent_reads_do_not_establish_bounds():
    missing_meta = response(106, 107)
    old = timing(response(105, 106, {"now": 100}), missing_meta, None)
    assert timing(response(108, 109), missing_meta, old)["status"] == "no_outlook"
    assert (
        timing(response(108, 109, {"now": 90}), missing_meta, old)["status"]
        == "clock_regressed"
    )
    row = timing(response(110, 111, {"now": 120}), missing_meta, old)
    assert "publication_delay_seconds_bounds" not in row
