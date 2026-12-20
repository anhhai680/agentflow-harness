"""The dashboard's battery slowdown (power P2-C2): its polling and refresh intervals double while on battery."""

from __future__ import annotations

import http.client
import json
import re
import threading
import time

import pytest
from conftest import ENGINE, NODE, js_async

from agentflow import dashboard, dashboard_power
from agentflow.dashboard import make_server
from agentflow.dashboard_power import BatteryFlag, watch
from agentflow.power_rules import PowerStatus

TOKEN = "k3y-" + "x" * 40
BATTERY = PowerStatus("battery", 50)


class Recording(threading.Event):
    """An `Event` that records each `wait` timeout, sets itself on its `set_on_wait`-th wait and never sleeps long."""

    def __init__(self, set_on_wait: int | None = None) -> None:
        super().__init__()
        self.waits: list[float | None] = []
        self._limit = set_on_wait

    def wait(self, timeout: float | None = None) -> bool:
        self.waits.append(timeout)
        if self._limit is not None and len(self.waits) >= self._limit:
            self.set()
        if not self.is_set():
            time.sleep(0.02)
        return self.is_set()


def on_battery(server) -> None:
    server.battery = BatteryFlag(lambda: BATTERY)
    server.battery.check()


def get_json(port: int, path: str) -> dict:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("GET", path, headers={"X-Agentflow-Token": TOKEN})
        response = conn.getresponse()
        assert response.status == 200
        return json.loads(response.read())
    finally:
        conn.close()


def until(predicate, seconds: float = 10.0) -> None:
    deadline = time.monotonic() + seconds
    while not predicate():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


@pytest.fixture
def served(flow_repo):
    server = make_server(flow_repo.root, flow_repo.cfg, "127.0.0.1", 0, TOKEN)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.close()
    thread.join(timeout=5)


@pytest.mark.parametrize(("source", "on"), [("ac", False), ("unknown", False), ("battery", True)])
def test_the_flag_is_set_only_on_battery(source, on):
    flag = BatteryFlag(lambda: PowerStatus(source, 40))
    assert flag.on_battery is False  # nothing read before the first check
    assert flag.check() is on and flag.on_battery is on
    assert flag.scaled(0.25) == (0.5 if on else 0.25) and flag.scaled(60.0) == (120.0 if on else 60.0)


def test_a_reader_that_raises_counts_as_not_on_battery():
    answers = iter([PowerStatus("battery", 5)])
    flag = BatteryFlag(lambda: next(answers))  # the second read raises StopIteration
    assert flag.check() is True
    assert flag.check() is False and flag.scaled(2.0) == 2.0  # and check() did not raise


def test_a_new_flag_reads_nothing_until_checked():
    reads = []
    flag = BatteryFlag(lambda: reads.append(1) or BATTERY)
    assert reads == [] and flag.on_battery is False
    flag.check()
    assert reads == [1]


def test_watch_reads_at_once_then_every_minute_and_ends_with_stopping():
    reads = []
    stop = Recording(set_on_wait=2)
    flag = BatteryFlag(lambda: reads.append(1) or PowerStatus("ac", None))
    watch(flag, stop)
    assert len(reads) == 2 and stop.waits == [60.0, 60.0]


def test_watch_sees_a_change_of_source():
    answers = iter([PowerStatus("ac", None), BATTERY])
    stop = Recording(set_on_wait=2)
    flag = BatteryFlag(lambda: next(answers))
    watch(flag, stop)
    assert flag.on_battery is True  # the second read, one minute on, flipped it


def test_no_keepawake_does_not_switch_the_slowdown_off(monkeypatch):
    monkeypatch.setenv("AGENTFLOW_NO_KEEPAWAKE", "1")
    flag = BatteryFlag(lambda: BATTERY)
    assert flag.check() is True


def test_the_default_reader_is_the_power_status_read(monkeypatch):
    monkeypatch.setattr(dashboard_power.power_status, "read_status", lambda platform=None: BATTERY)
    assert BatteryFlag().check() is True


def test_api_info_serves_board_refresh_doubled_on_battery(served):
    port = served.server_address[1]
    ac = get_json(port, "/api/info")
    assert ac["board_refresh_s"] == 2.0
    on_battery(served)
    battery = get_json(port, "/api/info")
    assert battery["board_refresh_s"] == 4.0
    assert {k: v for k, v in ac.items() if k != "board_refresh_s"} == {k: v for k, v in battery.items() if k != "board_refresh_s"}


def test_a_60_s_board_refresh_becomes_120_on_battery(served):
    assert get_json(served.server_address[1], "/api/info")["board_refresh_s"] == 2.0  # the first request loads the config
    served.cfg.dashboard["board_refresh_s"] = 60
    assert get_json(served.server_address[1], "/api/info")["board_refresh_s"] == 60.0
    on_battery(served)
    assert get_json(served.server_address[1], "/api/info")["board_refresh_s"] == 120.0  # applied after the clamp


def test_an_open_stream_follows_the_flag(served):
    served.stopping = Recording()
    conn = http.client.HTTPConnection("127.0.0.1", served.server_address[1], timeout=10)
    try:
        conn.request("GET", f"/api/events?token={TOKEN}")
        response = conn.getresponse()
        assert response.fp.readline() == b": connected\n"
        until(lambda: len(served.stopping.waits) >= 5)
        before = list(served.stopping.waits)
        on_battery(served)
        seen = len(served.stopping.waits)
        until(lambda: len(served.stopping.waits) >= seen + 5)
        after = served.stopping.waits[seen + 1:]  # one pass may have chosen its wait before the flip
    finally:
        conn.close()
    assert set(before) == {0.25}
    assert set(after) == {0.5}


def test_the_refresh_loop_waits_twice_as_long_on_battery(served):
    served.stopping = Recording(set_on_wait=1)
    on_battery(served)
    dashboard._refresh_loop(served)
    assert served.stopping.waits == [120.0]


def test_the_refresh_loop_keeps_its_minute_on_ac(served):
    served.stopping = Recording(set_on_wait=1)
    dashboard._refresh_loop(served)
    assert served.stopping.waits == [60.0]


def test_ping_quiet_and_reminder_timings_do_not_change(served, monkeypatch):
    assert (dashboard.SSE_PING_S, dashboard.QUIET_EVERY_S, dashboard.REMIND_EVERY_S) == (15.0, 2.0, 60.0)
    monkeypatch.setattr(dashboard, "remind_once", lambda server: None)
    served.stopping = Recording(set_on_wait=1)
    on_battery(served)
    dashboard._remind_loop(served)
    assert served.stopping.waits == [dashboard.REMIND_EVERY_S] == [60.0]


def test_bring_up_starts_one_battery_thread(flow_repo, monkeypatch):
    server = make_server(flow_repo.root, flow_repo.cfg, "127.0.0.1", 0, TOKEN)
    reads = []
    started = threading.Event()

    def reader() -> PowerStatus:
        reads.append(1)
        started.set()
        return BATTERY

    server.battery = BatteryFlag(reader)
    watching = []
    real = dashboard_power.watch

    def counted(flag, stopping, *rest):
        watching.append(flag)
        real(flag, stopping, *rest)

    monkeypatch.setattr(dashboard_power, "watch", counted)
    thread = threading.Thread(target=dashboard._bring_up, args=(server, lambda _: None), daemon=True)
    thread.start()
    conns = []
    try:
        assert started.wait(10)
        for _ in range(2):  # a stream is not a watcher
            conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
            conn.request("GET", f"/api/events?token={TOKEN}")
            assert conn.getresponse().fp.readline() == b": connected\n"
            conns.append(conn)
        get_json(server.server_address[1], "/api/info")
    finally:
        for conn in conns:
            conn.close()
        server.close()
        thread.join(5)
    assert not thread.is_alive()
    assert len(watching) == 1 and watching[0] is server.battery
    assert reads == [1]  # read once at start; the next read is a minute away


def test_a_served_server_without_bring_up_never_reads_the_power_source(served, monkeypatch):
    monkeypatch.setattr(dashboard_power.power_status, "read_status", lambda platform=None: pytest.fail("read"))
    get_json(served.server_address[1], "/api/info")
    assert served.battery.on_battery is False


@pytest.mark.skipif(NODE is None, reason="node is not on PATH")
def test_load_info_applies_a_changed_board_refresh():
    source = (ENGINE / "dashboard_ui" / "main.js").read_text(encoding="utf-8")
    start = source.index("async function loadInfo()")
    load_info = source[start:source.index("\n}\n", start) + 2]
    got = js_async([str(ENGINE / "tests" / "fixtures" / "js" / "_page_stub.js"), "core.js", "repos.js"], """
      var console = {warn() {}}; var els = {version: {}}; var boardRefreshMs = 2000; var seen = [];
      document.getElementById = (id) => els[id] || null;
      showHostBadges = () => {}; setHostSwitches = () => {}; graphInfo = () => {};
      (0, eval)(args.src);
      var answers = [2, 4];
      api = async () => ({version: "1", name: "agentflow", board_refresh_s: answers.shift()});
      (async () => { await loadInfo(); seen.push(boardRefreshMs); await loadInfo(); seen.push(boardRefreshMs); return seen; })()""",
                   {"src": load_info})
    assert got == [2000, 4000]


def test_the_page_rereads_info_within_a_minute():
    source = (ENGINE / "dashboard_ui" / "main.js").read_text(encoding="utf-8")
    periods = [int(m.group(2)) for m in re.finditer(r"setInterval\(\(\) => \{(.*?)\n  \}, (\d+)\);", source, re.S)
               if "loadInfo()" in m.group(1)]
    assert len(periods) == 1 and periods[0] <= 60000
