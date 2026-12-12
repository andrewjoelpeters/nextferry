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


def test_same_object_clocks_split_storage_and_response_without_borrowing_meta():
    initial = timing(outlook(105, 106, 90), response(106, 107), None)
    current = outlook(109, 111, 100)
    current["data"]["generated_at"] = datetime.fromtimestamp(100.75, UTC).isoformat()
    current["uploaded_at"] = datetime.fromtimestamp(103.25, UTC).isoformat()
    meta = {
        "generated_at": datetime.fromtimestamp(100.25, UTC).isoformat(),
        "release_sha": "other",
    }
    row = timing(current, response(111, 112, meta), initial)
    assert row["outlook_generation"] == 100.75
    assert row["r2_uploaded_at"] == 103.25
    assert row["generation_to_r2_seconds"] == 2.5
    assert row["r2_to_response_seconds"] == 7.75
    assert row["publication_delay_seconds_bounds"] == [4.25, 10.25]
    assert row["matching_meta_generation"] is None
    assert "age_using_meta_seconds" not in row
    assert "collector_sha" not in row
    current["data"]["release_sha"] = "outlook-sha"
    assert timing(current, response(111, 112, meta), initial)["collector_sha"] == (
        "outlook-sha"
    )

    current["uploaded_at"] = datetime.fromtimestamp(112, UTC).isoformat()
    assert "generation_to_r2_seconds" not in timing(
        current, response(111, 112), initial
    )


def test_changed_fractional_clock_marks_same_second_replacement_without_etag():
    first = outlook(101, 102, 100)
    first["data"]["generated_at"] = datetime.fromtimestamp(100.25, UTC).isoformat()
    previous = timing(first, response(102, 103), None)
    later = outlook(103, 104, 100)
    later["data"]["generated_at"] = datetime.fromtimestamp(100.75, UTC).isoformat()
    row = timing(later, response(104, 105), previous)
    assert row["status"] == "same_second_replacement"
    assert "publication_delay_seconds_bounds" not in row


def test_space_receipt_uses_the_clock_from_the_same_outlook():
    outlook_response = outlook(102, 103, 100)
    outlook_response["data"]["generated_at"] = datetime.fromtimestamp(
        100.75, UTC
    ).isoformat()
    matched_meta = response(
        103, 104, {"generated_at": outlook_response["data"]["generated_at"]}
    )
    assert "terminal_space_status" not in timing(outlook_response, matched_meta, None)
    for receipt, status in (
        (99.5, "received"),
        (None, "poll_failed"),
        (100.8, "invalid_clock"),
        (True, "invalid_clock"),
    ):
        outlook_response["data"]["terminal_space_received_at"] = receipt
        row = timing(outlook_response, matched_meta, None)
        assert row["terminal_space_status"] == status
        if status == "received":
            assert row["terminal_space_to_generation_seconds"] == 1.25
        else:
            assert "terminal_space_to_generation_seconds" not in row
    outlook_response["data"].update(terminal_space_received_at=99.5)
    del outlook_response["data"]["generated_at"]
    row = timing(outlook_response, matched_meta, None)
    assert row["terminal_space_status"] == "invalid_clock"
