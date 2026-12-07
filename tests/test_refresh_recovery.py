import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock

import pytest
import requests

from backend import wsdot_client
from backend.refresh_watchdog import refresh_watchdog


def test_wsdot_timeout_recovers_on_retry(monkeypatch):
    get = Mock(side_effect=[requests.ReadTimeout, Mock(ok=True, json=lambda: {})])
    monkeypatch.setattr(wsdot_client, "APIAccessCode", "test-key")
    monkeypatch.setattr(wsdot_client.requests, "get", get)
    assert wsdot_client.get_schedule_today(6) == []
    assert get.call_count == 2
    assert [call.kwargs["timeout"] for call in get.call_args_list] == [(3, 8)] * 2


def test_today_schedule_recovers_from_a_connection_that_never_responds(monkeypatch):
    first_request = threading.Event()
    release_request = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if not first_request.is_set():
                first_request.set()
                release_request.wait(5)
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            monkeypatch.setattr(wsdot_client, "APIAccessCode", "test-key")
            monkeypatch.setattr(
                wsdot_client, "WSDOT_ROOT", f"http://127.0.0.1:{server.server_port}"
            )
            monkeypatch.setattr(wsdot_client, "WSDOT_TIMEOUT", (1, 0.25))
            assert wsdot_client.get_schedule_today(6) == []
            assert first_request.is_set()
            assert not release_request.is_set()
        finally:
            release_request.set()
            server.shutdown()
            worker.join()


def test_wsdot_stall_stops_after_two_attempts_without_leaking_key(monkeypatch):
    get = Mock(side_effect=requests.ReadTimeout("test-key"))
    monkeypatch.setattr(wsdot_client, "APIAccessCode", "test-key")
    monkeypatch.setattr(wsdot_client.requests, "get", get)
    with pytest.raises(
        RuntimeError, match="scheduletoday/6/false: ReadTimeout"
    ) as error:
        wsdot_client.get_schedule_today(6)
    assert "test-key" not in str(error.value)
    assert get.call_count == 2


def test_watchdog_exits_stuck_process():
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from time import sleep\n"
            "from backend.refresh_watchdog import refresh_watchdog\n"
            "with refresh_watchdog('test refresh', 0.01): sleep(5)\n",
        ],
        capture_output=True,
        timeout=3,
    )
    assert result.returncode == 1
    assert b"test refresh made no progress" in result.stderr


def test_watchdog_cancels_after_refresh(monkeypatch):
    expired = threading.Event()
    monkeypatch.setattr(
        "backend.refresh_watchdog._exit_stalled_refresh", lambda _: expired.set()
    )
    with refresh_watchdog("test", 0.02):
        pass
    assert not expired.wait(0.05)
