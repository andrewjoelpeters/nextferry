from math import isnan

import pytest

from scripts.benchmark_drive_on_headway import headway_at

TARGET = (8, 12, 3000)
BEFORE = (8, 12, 1400, True, False, None, 1500)


def test_headway_uses_two_receipts_strictly_before_the_space_issue():
    polls = {
        1520: {"Spokane": {BEFORE}},
        1810: {"Spokane": {BEFORE}},
        2000: {"Spokane": {(*BEFORE[:-1], 1770)}},
    }
    assert headway_at(TARGET, 2000, polls, sorted(polls)) == (
        (2000 - 1500) / 60,
        (1500 - 1400) / 60,
    )
    assert all(isnan(value) for value in headway_at(TARGET, 1810, polls, sorted(polls)))
    assert all(isnan(value) for value in headway_at(TARGET, 2001, polls, sorted(polls)))


@pytest.mark.parametrize(
    "conflict",
    (
        {"Spokane": {BEFORE, (*BEFORE[:-1], 1570)}},
        {"Spokane": {BEFORE}, "Walla Walla": {BEFORE}},
        {"Spokane": {BEFORE}, "Walla Walla": {(8, 12, 1300, True, False, None, 1500)}},
    ),
)
def test_headway_abstains_on_a_conflicting_sailing_identity_or_clock(conflict):
    polls = {1520: {"Spokane": {BEFORE}}, 1810: {"Spokane": {BEFORE}}, 1950: conflict}
    assert all(isnan(value) for value in headway_at(TARGET, 2000, polls, sorted(polls)))


def test_headway_cannot_use_a_future_left_dock_or_the_target_assignment():
    polls = {
        stamp: {"Spokane": {(8, 12, 3000, True, False, None, 2800)}}
        for stamp in (2810, 3000)
    }
    assert all(isnan(value) for value in headway_at(TARGET, 3100, polls, sorted(polls)))
    polls = {stamp: {"Spokane": {(*BEFORE[:-1], 2001)}} for stamp in (1850, 1900)}
    assert all(isnan(value) for value in headway_at(TARGET, 2000, polls, sorted(polls)))
