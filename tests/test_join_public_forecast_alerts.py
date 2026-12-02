import sqlite3
from contextlib import closing

import pytest

from backend import bulletin_history
from scripts.join_public_forecast_alerts import join
from tests.test_score_public_predictions import movement, poll


def archive_polls(path, records, monkeypatch):
    receipts = iter(receipt * 1_000_000 for receipt, _ in records)
    responses = iter(response for _, response in records)
    monkeypatch.setattr(bulletin_history, "time_ns", lambda: next(receipts))

    def fetch():
        response = next(responses)
        if response is None:
            raise ValueError("Failed poll")
        return response

    monkeypatch.setattr(bulletin_history, "fetch_bulletins", fetch)
    for _ in records:
        bulletin_history.archive_bulletins(path)


def test_public_board_receipt_pairs_with_revised_notice_without_future_leakage(
    tmp_path, monkeypatch
):
    path = tmp_path / "bullets.db"
    local = dict(BulletinID=9, AffectedRouteIDs=[6], AlertFullTitle="4:45 cancelled")
    recovery = dict(local, AlertFullTitle="4:45 service restored")
    other_route = dict(BulletinID=7, AffectedRouteIDs=[5], AlertFullTitle="Other route")
    archive_polls(
        path,
        [
            (940_000, []),
            (970_001, [local]),
            (980_000, [local, other_route]),
            (990_000, [recovery, other_route]),
            (995_000, None),
            (1_000_000, []),
        ],
        monkeypatch,
    )
    polls = [
        poll(960, 970.0025, 40),
        poll(999, 1000.1, 20),
        poll(1140, 1145, 0, fleet=[movement()]),
    ]
    with closing(sqlite3.connect(path)) as db:
        result = join(polls, db, 15)

    assert result["alert_coverage"] == {"fresh_with_notices": 1}
    assert result["alert_board_comparisons"] == {"changed": 1}
    [sailing] = result["sailings"]
    assert sailing["received"] == 970.0025
    assert sailing["forecast_error_seconds"] == 20
    notices = sailing["wsf_alerts"]
    assert notices["last_attempt_status"] == "failed"
    assert notices["snapshot"][9]["title"] == "4:45 service restored"
    [revision] = notices["changes"]
    assert revision["change"] == "revised"
    assert revision["before"]["title"] == "4:45 cancelled"
    assert 7 not in notices["snapshot"]


@pytest.mark.parametrize(
    ("receipt", "status"),
    [(390_000, "stale"), (1_001_000, "no_success"), (999_999, "fresh_empty")],
)
def test_stale_missing_and_fresh_empty_alerts_are_distinct(
    tmp_path, monkeypatch, receipt, status
):
    path = tmp_path / "bullets.db"
    archive_polls(path, [(receipt, [])], monkeypatch)
    with closing(sqlite3.connect(path)) as db:
        polls = [poll(960, 970, 40), poll(1040, 1050, 10)]
        result = join(polls, db, 15)
    assert result["alert_coverage"] == {status: 1}
    assert result["alert_board_comparisons"] == {"unpaired": 1}


def test_notice_in_same_millisecond_as_board_receipt_has_ambiguous_order(
    tmp_path, monkeypatch
):
    path = tmp_path / "bullets.db"
    alert = dict(BulletinID=9, AffectedRouteIDs=[6], AlertFullTitle="4:45 cancelled")
    archive_polls(path, [(940_000, []), (970_002, [alert])], monkeypatch)
    with closing(sqlite3.connect(path)) as db:
        polls = [poll(960, 970.0025, 40), poll(1040, 1050, 10)]
        result = join(polls, db, 15)
    assert result["alert_coverage"] == {"fresh_with_notices": 1}
    assert result["alert_board_comparisons"] == {"ambiguous_receipt_order": 1}
