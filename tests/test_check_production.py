from datetime import UTC, datetime

import pytest

from scripts.check_production import verify_outlook


def test_deploy_checks_the_returned_outlook_release_and_generation():
    after = datetime.fromtimestamp(100.5, UTC)
    now = datetime.fromtimestamp(116, UTC)
    outlook = {
        "now": 100,
        "interval": 60,
        "generated_at": datetime.fromtimestamp(100.75, UTC).isoformat(),
        "release_sha": "new",
        "sailings": [],
    }
    verify_outlook(outlook, "new", after, now)
    with pytest.raises(ValueError, match="expected release SHA"):
        verify_outlook(dict(outlook, release_sha="old"), "new", after, now)
    with pytest.raises(ValueError, match="has not advanced"):
        verify_outlook(dict(outlook, generated_at=after.isoformat()), "new", after, now)
    with pytest.raises(ValueError, match="does not match the issue key"):
        verify_outlook(dict(outlook, now=101), "new", after, now)


def test_unspecified_release_supports_existing_public_forecasts():
    now = datetime.fromtimestamp(116, UTC)
    outlook = {"now": 100, "interval": 60, "sailings": []}
    verify_outlook(outlook, None, None, now)
    with pytest.raises(ValueError, match="expected release SHA"):
        verify_outlook(outlook, "new", None, now)
    with pytest.raises(ValueError, match="Stale outlook"):
        verify_outlook(outlook, None, None, datetime.fromtimestamp(281, UTC))


@pytest.mark.parametrize("missing_sailings", [{}, {"sailings": {}}])
def test_outlook_requires_the_forecast_array(missing_sailings):
    now = datetime.fromtimestamp(116, UTC)
    with pytest.raises(ValueError, match="missing its sailings array"):
        verify_outlook(
            {"now": 100, "interval": 60, **missing_sailings}, None, None, now
        )
