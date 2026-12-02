import json
from dataclasses import replace
from pathlib import Path

import pytest

from backend.service_suspensions import Suspension, suspension_for
from scripts.replay_service_suspension import instant, replay


def test_public_final_sailing_and_directional_restart():
    path = Path(__file__).parent / "fixtures/wsf-kingston-suspension-decision.json"
    case = json.loads(path.read_text())
    before = replay(case, instant("2026-10-05T06:51:00-07:00"))
    after = replay(case, instant("2026-10-05T06:53:00-07:00"))
    assert [r["suppressed"] for r in before] == [
        False,
        False,
        False,
        True,
        False,
        False,
        True,
        False,
    ]
    assert [r["suppressed"] for r in after] == [
        False,
        True,
        False,
        True,
        False,
        False,
        True,
        False,
    ]
    assert after[1]["source"].endswith("3mx52timyg324")


def test_later_restoration_changes_only_its_direction_and_only_when_known():
    final = instant("2026-10-05T07:10:00-07:00")
    resume = instant("2026-10-06T08:40:00-07:00")
    earlier = instant("2026-10-05T06:53:00-07:00")
    later = instant("2026-10-06T08:05:00-07:00")
    initial = Suspension(
        "example",
        8,
        12,
        final,
        instant("2026-10-06T12:00:00-07:00"),
        earlier,
        "initial",
    )
    revision = replace(initial, known_at=later, end_exclusive=resume, source="revision")
    windows = [revision, initial]
    assert suspension_for(windows, 8, 12, resume, earlier) == initial
    assert suspension_for(windows, 8, 12, resume, later) is None
    assert suspension_for(windows, 12, 8, resume, earlier) is None
    assert suspension_for(windows, 8, 12, final, earlier) is None
    amended = replace(initial, known_at=later, last_allowed=resume)
    assert suspension_for([initial, amended], 8, 12, resume, earlier) == initial
    assert suspension_for([initial, amended], 8, 12, resume, later) is None
    with pytest.raises(ValueError, match="Conflicting suspension revisions"):
        suspension_for([revision, amended], 8, 12, resume, later)
