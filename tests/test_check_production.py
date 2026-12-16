from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest

from scripts.check_production import (
    verify_board_fragment,
    verify_collector_board,
    verify_meta,
    verify_outlook,
)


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


def test_public_board_has_its_own_release_and_clock_checks():
    after = datetime.fromtimestamp(100.5, UTC)
    now = datetime.fromtimestamp(116, UTC)
    fragment = (
        '<p id="space-freshness" data-snapshot-time="100" data-poll-seconds="60" '
        'data-release-sha="new" data-generated-at="1970-01-01T00:01:40.750000+00:00"></p>'
    )
    verify_board_fragment(fragment, "new", after, now)
    verify_board_fragment(
        fragment.replace(' data-release-sha="new"', ""), None, after, now
    )
    with pytest.raises(ValueError, match="expected release SHA"):
        verify_board_fragment(fragment.replace('"new"', '"old"'), "new", after, now)
    with pytest.raises(ValueError, match="has not advanced"):
        verify_board_fragment(fragment.replace(".750000", ".500000"), "new", after, now)
    with pytest.raises(ValueError, match="does not match the issue key"):
        verify_board_fragment(fragment.replace('="100"', '="101"'), "new", after, now)
    with pytest.raises(ValueError, match="Stale sailing board"):
        verify_board_fragment(fragment, "new", after, datetime.fromtimestamp(281, UTC))
    with pytest.raises(ValueError, match="unique publication stamp"):
        verify_board_fragment(fragment * 2, "new", after, now)
    verify_board_fragment("<p>Legacy board</p>", None, None, now)


def test_collector_preflight_reads_the_public_htmx_board_and_rejects_an_old_release():
    stamp = datetime.now(UTC)
    after = stamp - timedelta(seconds=1)
    response = Mock(ok=True)
    response.text.return_value = (
        f'<p id="space-freshness" data-snapshot-time="{int(stamp.timestamp())}" '
        f'data-poll-seconds="60" data-release-sha="old" '
        f'data-generated-at="{stamp.isoformat()}"></p>'
    )
    request = Mock()
    request.get.return_value = response
    with pytest.raises(ValueError, match="Public sailing board does not match"):
        verify_collector_board(request, "https://example.test", "new", after)
    request.get.assert_called_once_with(
        "https://example.test/next-sailings",
        headers={"HX-Request": "true"},
        timeout=15_000,
    )
    response.dispose.assert_called_once()


def test_metadata_cannot_supply_a_future_or_pre_activation_timestamp():
    now = datetime.fromtimestamp(150, UTC)
    after = datetime.fromtimestamp(100.5, UTC)
    meta = {"release_sha": "new", "route_count": 2, "vessel_count": 4}
    for stamp, message in ((100.25, "has not advanced"), (210.000001, "in the future")):
        meta["generated_at"] = datetime.fromtimestamp(stamp, UTC).isoformat()
        with pytest.raises(ValueError, match=message):
            verify_meta(meta, "new", after, now)
    current = datetime.fromtimestamp(100.75, UTC)
    assert (
        verify_meta(dict(meta, generated_at=current.isoformat()), "new", after, now)
        == current
    )
