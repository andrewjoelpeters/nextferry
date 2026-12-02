import json
from unittest.mock import Mock

import requests

from scripts import capture_public_predictions


def test_public_capture_keeps_each_response_and_receipt(monkeypatch):
    base = "https://example.test"
    outlook = {"now": 100, "sailings": [{"state": "space", "remaining": 5}]}
    fleet = [{"VesselName": "Tacoma", "LeftDock": "2026-12-02T05:20:00-08:00"}]
    stamps = iter((100.1, 100.5, 100.6, 100.9))
    monkeypatch.setattr(
        "scripts.check_publication_timing.time.time", lambda: next(stamps)
    )

    responses = {}
    for path, data in (("outlook", outlook), ("ferry-data", fleet)):
        response = Mock(status_code=200, headers={"ETag": f'"{path}-tag"'})
        response.iter_content.return_value = [json.dumps(data).encode()]
        context = Mock()
        context.__enter__ = Mock(return_value=response)
        context.__exit__ = Mock()
        responses[f"{base}/live/{path}.json"] = context
    monkeypatch.setattr(requests, "get", lambda url, **kwargs: responses[url])

    row = capture_public_predictions.capture(base)

    assert row["source"] == base
    assert row["outlook"]["data"] == outlook
    assert row["outlook"]["etag"] == '"outlook-tag"'
    assert (row["outlook"]["started"], row["outlook"]["received"]) == (100.1, 100.5)
    assert row["fleet"]["data"] == fleet
    assert row["fleet"]["etag"] == '"ferry-data-tag"'
    assert (row["fleet"]["started"], row["fleet"]["received"]) == (100.6, 100.9)


def test_public_capture_preserves_a_failed_poll_and_a_wrong_shape(monkeypatch):
    response = Mock(status_code=200)
    response.iter_content.return_value = [b"{}"]
    response.headers = {}

    def get(url, **kwargs):
        if url.endswith("/outlook.json"):
            raise requests.Timeout
        context = Mock()
        context.__enter__ = Mock(return_value=response)
        context.__exit__ = Mock()
        return context

    monkeypatch.setattr(requests, "get", get)
    row = capture_public_predictions.capture("https://example.test")

    assert row["outlook"]["data"] is None
    assert row["outlook"]["error"] == "Timeout"
    assert row["fleet"]["data"] is None
    assert row["fleet"]["error"] == "ValueError"
    assert row["fleet"]["http_status"] == 200
    assert row["fleet"]["received"] >= row["fleet"]["started"]
