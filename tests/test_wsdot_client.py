from unittest.mock import Mock

import pytest
import requests

from backend import wsdot_client


def response(status, body=b"[]"):
    result = requests.Response()
    result.status_code = status
    result.url = "https://example.test/?apiaccesscode=secret"
    result._content = body
    return result


@pytest.fixture
def fetch(monkeypatch):
    monkeypatch.setattr(wsdot_client, "get_replay_time", lambda: None)
    monkeypatch.setattr(wsdot_client, "APIAccessCode", "secret")
    fetch = Mock()
    monkeypatch.setattr(requests, "get", fetch)
    return fetch


@pytest.mark.parametrize(
    "transient", [response(503), response(200, b"{"), response(200, b"{}")]
)
def test_terminal_space_retries_once_after_a_transient_error(fetch, transient, caplog):
    fetch.side_effect = [transient, response(200)]
    with caplog.at_level("INFO"):
        assert wsdot_client.get_sailing_space() == []
    assert fetch.call_count == 2
    for call in fetch.call_args_list:
        assert call.kwargs == {"params": {"apiaccesscode": "secret"}, "timeout": (3, 8)}
        assert "secret" not in call.args[0]
    assert "recovered on retry" in caplog.text
    assert "secret" not in caplog.text


@pytest.mark.parametrize("status", [401, 429])
def test_terminal_space_does_not_retry_client_errors(fetch, status, caplog):
    fetch.return_value = response(status)
    with pytest.raises(
        RuntimeError, match=f"WSF terminal-space poll failed .*HTTP {status}"
    ) as error:
        wsdot_client.get_sailing_space()
    assert fetch.call_count == 1
    assert "secret" not in str(error.value) + caplog.text


def test_terminal_space_stops_after_two_failed_attempts_without_exposing_the_key(
    fetch, caplog
):
    fetch.side_effect = [requests.Timeout("secret"), requests.ConnectionError("secret")]
    with pytest.raises(RuntimeError, match="ConnectionError") as error:
        wsdot_client.get_sailing_space()
    assert fetch.call_count == 2
    assert "secret" not in str(error.value) + caplog.text


def test_terminal_space_accepts_an_empty_response_without_retrying(fetch):
    fetch.return_value = response(200)
    assert wsdot_client.get_sailing_space() == []
    assert fetch.call_count == 1


def test_terminal_space_respects_a_server_requested_retry_delay(fetch):
    unavailable = response(503)
    unavailable.headers["Retry-After"] = "60"
    fetch.return_value = unavailable
    with pytest.raises(RuntimeError, match="HTTP 503"):
        wsdot_client.get_sailing_space()
    assert fetch.call_count == 1
