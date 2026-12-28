"""A client that drops the dashboard's event stream ends its request quietly (issue 315)."""

from __future__ import annotations

import http.client
import threading

import pytest

from agentflow import dashboard
from agentflow.dashboard import make_server

TOKEN = "k3y-" + "x" * 40
CONNECTED = b": connected\n\n"


class AbortsAfterConnected:
    """A response writer whose connection the host aborts once the stream has said it is connected."""

    def __init__(self, wfile, aborted: list[bytes]) -> None:
        self._wfile = wfile
        self._aborted = aborted
        self._connected = False

    def write(self, data: bytes) -> int:
        if self._connected:
            self._aborted.append(data)
            raise ConnectionAbortedError(10053, "an established connection was aborted")
        self._connected = data == CONNECTED
        return self._wfile.write(data)

    def __getattr__(self, name: str):
        return getattr(self._wfile, name)


@pytest.fixture
def served(flow_repo):
    server = make_server(flow_repo.root, flow_repo.cfg, "127.0.0.1", 0, TOKEN)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.close()
    thread.join(timeout=5)


def test_an_aborted_event_stream_prints_no_traceback_and_logs_no_500(served, monkeypatch, capfd):
    aborted: list[bytes] = []
    real_setup = dashboard._Handler.setup

    def setup(handler) -> None:
        real_setup(handler)
        handler.wfile = AbortsAfterConnected(handler.wfile, aborted)

    monkeypatch.setattr(dashboard._Handler, "setup", setup)
    monkeypatch.setattr(dashboard, "SSE_POLL_S", 0.01)
    monkeypatch.setattr(dashboard, "SSE_PING_S", 0.0)  # the first quiet pass writes a ping
    conn = http.client.HTTPConnection("127.0.0.1", served.server_port, timeout=10)
    try:
        conn.request("GET", "/api/events", headers={"X-Agentflow-Token": TOKEN})
        response = conn.getresponse()
        assert response.status == 200
        assert response.read() == CONNECTED  # ends when the server closes: after anything it had to print
    finally:
        conn.close()
    assert aborted[0] == b": ping\n\n"
    assert capfd.readouterr().err == ""
