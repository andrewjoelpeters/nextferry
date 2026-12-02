import sqlite3
import sys
from contextlib import closing
from datetime import date

import pytest

from scripts import benchmark_yesterday_delays as benchmark


def test_previous_day_status_uses_distinct_unambiguous_slots_and_early_receipts():
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("""
            CREATE TABLE vessel_snapshots (
                departing_terminal_id, arriving_terminal_id, scheduled_departure,
                vessel_name, left_dock, collected_at, in_service, at_dock
            )
        """)
        origin, dest = next(iter(benchmark.PAIRS))

        def add(
            hour, actual_minutes, vessel="Ferry", receipt="2026-01-05T02:59:59-08:00"
        ):
            db.execute(
                "INSERT INTO vessel_snapshots VALUES (?, ?, ?, ?, ?, ?, 1, 0)",
                (
                    origin,
                    dest,
                    f"2026-01-04T{hour:02d}:00:00-08:00",
                    vessel,
                    f"2026-01-04T{hour:02d}:{actual_minutes:02d}:00-08:00",
                    receipt,
                ),
            )

        for hour in range(6, 14):
            add(hour, 15 if hour < 8 else 0)
        key = (date(2026, 1, 5), origin)
        add(6, 15)  # A repeated report leaves the denominator unchanged.
        add(8, 15, receipt="2026-01-05T03:00:00-08:00")
        assert benchmark.previous_day_status(db) == {key: "disrupted"}
        add(6, 15, vessel="Other ferry")
        assert benchmark.previous_day_status(db) == {}
        add(14, 0)
        assert benchmark.previous_day_status(db) == {key: "ordinary"}


def test_observations_do_not_use_context_before_the_service_day(monkeypatch):
    day = date(2026, 1, 5)
    first_issue = benchmark.boundary(day)
    row = (day, 12, 1, False, 1, "space", "zero", True)

    monkeypatch.setattr(
        benchmark, "previous_day_status", lambda _: {(day, 12): "disrupted"}
    )
    monkeypatch.setattr(
        benchmark,
        "examples",
        lambda *args, **kwargs: [(*row, first_issue - 1), (*row, first_issue)],
    )

    assert list(benchmark.observations(None, day)) == [
        (row, "unknown"),
        (row, "disrupted"),
    ]


def test_holdout_cannot_overlap_the_training_period(monkeypatch, capsys):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "benchmark_yesterday_delays",
            "primary.db",
            "--test-start",
            "2026-01-05",
            "--holdout-archive",
            "earlier.db",
            "--holdout-start",
            "2025-12-25",
        ],
    )

    with pytest.raises(SystemExit, match="2"):
        benchmark.main()

    assert "--holdout-start must be on or after --test-start" in capsys.readouterr().err
