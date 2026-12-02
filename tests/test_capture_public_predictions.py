import json
from unittest.mock import Mock

import pytest
import requests

from scripts import capture_public_predictions


def test_public_capture_keeps_each_response_and_receipt(monkeypatch):
    base = "https://example.test"
    outlook = {"now": 100, "sailings": [{"state": "space", "remaining": 5}]}
    fleet = [
        {
            "VesselID": 21,
            "VesselName": "Tacoma",
            "LeftDock": "2026-12-02T05:20:00-08:00",
        }
    ]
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
        context.__exit__ = Mock(return_value=False)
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


@pytest.mark.parametrize(
    ("chunks", "body_error", "expected"),
    [
        ([b"{}"], None, "ValueError"),
        ([b"{"], None, "JSONDecodeError"),
        (None, requests.exceptions.ChunkedEncodingError, "ChunkedEncodingError"),
    ],
)
def test_public_capture_preserves_response_headers_even_when_body_fails(
    monkeypatch, chunks, body_error, expected
):
    response = Mock(status_code=200)

    def read_body(**kwargs):
        if body_error:
            raise body_error("truncated")
        return chunks

    response.iter_content = read_body
    response.headers = {"ETag": '"broken"', "X-NextFerry-Uploaded-At": "upload-clock"}

    def get(url, **kwargs):
        if url.endswith("/outlook.json"):
            raise requests.Timeout
        context = Mock()
        context.__enter__ = Mock(return_value=response)
        context.__exit__ = Mock(return_value=False)
        return context

    monkeypatch.setattr(requests, "get", get)
    row = capture_public_predictions.capture("https://example.test")

    assert row["outlook"]["data"] is None
    assert row["outlook"]["error"] == "Timeout"
    assert row["fleet"]["data"] is None
    assert row["fleet"]["error"] == expected
    assert row["fleet"]["http_status"] == 200
    assert row["fleet"]["etag"] == '"broken"'
    assert row["fleet"]["uploaded_at"] == "upload-clock"
    assert row["fleet"]["received"] >= row["fleet"]["started"]


@pytest.mark.parametrize(
    ("outlook", "fleet", "usable"),
    [
        ({}, [None], False),
        ({"now": 100, "sailings": ["row"]}, [{}], False),
        ({"now": 100, "sailings": []}, [], True),
    ],
)
def test_capture_checks_payload_shape_without_treating_empty_service_as_missing(
    monkeypatch, outlook, fleet, usable
):
    def fetch(base, name, **kwargs):
        return {"data": outlook if name == "outlook" else fleet, "etag": '"version"'}

    monkeypatch.setattr(capture_public_predictions, "fetch", fetch)
    row = capture_public_predictions.capture("https://example.test")
    assert row["outlook"]["etag"] == row["fleet"]["etag"] == '"version"'
    if usable:
        assert row["outlook"]["data"] == outlook
        assert row["fleet"]["data"] == fleet
    else:
        assert row["outlook"]["data"] is None
        assert row["outlook"]["error"] == "InvalidOutlook"
        assert row["fleet"]["data"] is None
        assert row["fleet"]["error"] == "InvalidFleet"


def test_cli_archives_bulletins_alongside_public_capture(tmp_path, monkeypatch, capsys):
    base = "https://example.test"
    archive = tmp_path / "bulletins.db"
    monkeypatch.setattr(
        "sys.argv",
        ["capture", "--url", base, "--polls", "1", "--bulletins", str(archive)],
    )
    monkeypatch.setattr(capture_public_predictions, "APIAccessCode", "test-key")
    monkeypatch.setattr(
        capture_public_predictions, "capture", lambda url: {"source": url}
    )
    write = Mock()
    monkeypatch.setattr(capture_public_predictions, "archive_bulletins", write)

    capture_public_predictions.main()

    write.assert_called_once_with(archive)
    assert json.loads(capsys.readouterr().out) == {"source": base}


def test_cli_retains_raw_wsf_response_clock_and_cache_headers_without_its_key(
    monkeypatch, capsys
):
    base = "https://example.test"
    monkeypatch.setattr(
        "sys.argv", ["capture", "--url", base, "--polls", "1", "--terminal-space"]
    )
    monkeypatch.setattr(capture_public_predictions, "APIAccessCode", "test-key")
    monkeypatch.setattr(
        capture_public_predictions, "capture", lambda url: {"source": url}
    )
    response = Mock(
        headers={"Date": "Wed, 02 Dec 2026 15:14:43 GMT", "Age": "12"}, status_code=200
    )
    response.iter_content.return_value = [b'[{"TerminalID":12}]']
    context = Mock()
    context.__enter__ = Mock(return_value=response)
    context.__exit__ = Mock(return_value=False)
    get = Mock(return_value=context)
    monkeypatch.setattr(requests, "get", get)

    capture_public_predictions.main()

    get.assert_called_once_with(
        capture_public_predictions.TERMINAL_SPACE_URL,
        params={"apiaccesscode": "test-key"},
        timeout=(3, 8),
        stream=True,
    )
    text = capsys.readouterr().out
    assert "test-key" not in text
    row = json.loads(text)["terminal_space"]
    assert row["started"] <= row["received"]
    assert row["data"] == [{"TerminalID": 12}]
    assert row["cache_age"] == "12"
    assert row["http_date"] == "Wed, 02 Dec 2026 15:14:43 GMT"
