"""AGENTFLOW_DASHBOARD_PROFILE (power P2-C1): one process-wide profile of the dashboard, written when it stops."""

from __future__ import annotations

import contextlib
import cProfile
import http.client
import pstats
import stat
import threading

import pytest

from agentflow import dashboard, dashboard_profile
from agentflow.dashboard import make_server

TOKEN = "k3y-" + "x" * 40
VAR = "AGENTFLOW_DASHBOARD_PROFILE"


def _get(port: int, path: str) -> tuple[int, dict, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("GET", path, headers={"X-Agentflow-Token": TOKEN})
        response = conn.getresponse()
        return response.status, {k.lower(): v for k, v in response.getheaders()}, response.read()
    finally:
        conn.close()


@contextlib.contextmanager
def served(flow_repo, announced=None):
    """`_bring_up` on a free port in a daemon thread; stopped with `close()` and joined on the way out."""
    server = make_server(flow_repo.root, flow_repo.cfg, "127.0.0.1", 0, TOKEN)
    thread = threading.Thread(target=dashboard._bring_up, args=(server, announced or (lambda _: None)), daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.close()
        thread.join(5)
        assert not thread.is_alive()


def test_profile_path_is_none_when_unset_or_empty():
    assert dashboard_profile.profile_path({}) is None
    assert dashboard_profile.profile_path({VAR: ""}) is None
    assert dashboard_profile.profile_path({VAR: "out.prof"}) == "out.prof"


def test_profile_path_reads_the_process_environment(monkeypatch):
    monkeypatch.setenv(VAR, "from-env.prof")
    assert dashboard_profile.profile_path() == "from-env.prof"


def test_unset_creates_no_profiler(monkeypatch):
    monkeypatch.setattr(cProfile, "Profile", lambda *a, **k: pytest.fail("profiled"))
    with dashboard_profile.profiling(None):
        pass


def test_the_profile_covers_handler_and_background_threads(flow_repo, tmp_path, monkeypatch):
    out = tmp_path / "dash.prof"
    monkeypatch.setenv(VAR, str(out))
    refreshed = threading.Event()
    real = dashboard.refresh_round

    def refresh_round(server):
        real(server)
        refreshed.set()

    monkeypatch.setattr(dashboard, "refresh_round", refresh_round)
    with served(flow_repo) as server:
        status, _, _ = _get(server.server_address[1], "/api/info")  # a handler thread
        assert status == 200
        assert refreshed.wait(10)  # the background refresh loop
    names = {func[2] for func in pstats.Stats(str(out)).stats}
    assert "info_numbers" in names and "refresh_round" in names
    assert stat.S_IMODE(out.stat().st_mode) == 0o600


def test_profiling_changes_no_response(flow_repo, tmp_path, monkeypatch):
    monkeypatch.delenv(VAR, raising=False)
    with served(flow_repo) as server:
        plain = _get(server.server_address[1], "/api/info")
    monkeypatch.setenv(VAR, str(tmp_path / "dash.prof"))
    with served(flow_repo) as server:
        profiled = _get(server.server_address[1], "/api/info")
    assert plain[0] == profiled[0] == 200
    assert plain[2] == profiled[2]
    assert {k: v for k, v in plain[1].items() if k != "date"} == {k: v for k, v in profiled[1].items() if k != "date"}
    assert (tmp_path / "dash.prof").is_file()


def test_ctrl_c_still_writes_the_profile(flow_repo, tmp_path, monkeypatch):
    out = tmp_path / "dash.prof"
    monkeypatch.setenv(VAR, str(out))
    server = make_server(flow_repo.root, flow_repo.cfg, "127.0.0.1", 0, TOKEN)

    def interrupted():
        raise KeyboardInterrupt

    monkeypatch.setattr(server, "serve_forever", interrupted)
    said: list[str] = []
    dashboard._bring_up(server, said.append)
    assert "dashboard stopped" in said
    assert server.stopping.is_set()
    pstats.Stats(str(out))


def test_a_folder_at_the_profile_path_is_left_alone(tmp_path, capsys):
    folder = tmp_path / "w" / "keep"
    folder.mkdir(parents=True)
    (folder / "f").write_text("x")
    with dashboard_profile.profiling(str(folder)):
        pass
    assert (folder / "f").read_text() == "x"
    assert capsys.readouterr().err == f"agentflow: cannot write the dashboard profile to {folder}\n"
    assert [p.name for p in (tmp_path / "w").iterdir()] == ["keep"]  # no temp file left


def test_a_symlink_at_the_profile_path_is_replaced_not_followed(tmp_path):
    target = tmp_path / "target"
    target.write_text("keep")
    link = tmp_path / "link"
    link.symlink_to(target)
    with dashboard_profile.profiling(str(link)):
        pass
    assert target.read_text() == "keep"
    assert not link.is_symlink()
    pstats.Stats(str(link))


def test_a_missing_folder_costs_one_line(tmp_path, capsys):
    with dashboard_profile.profiling(str(tmp_path / "no" / "such" / "x.prof")):
        pass
    assert capsys.readouterr().err.count("cannot write the dashboard profile") == 1


def test_a_profiler_that_cannot_start_costs_one_line_at_stop(tmp_path, capsys, monkeypatch):
    def refuse(self):
        raise ValueError("Another profiling tool is already active")

    monkeypatch.setattr(cProfile.Profile, "enable", refuse)
    ran = []
    with dashboard_profile.profiling(str(tmp_path / "x.prof")):
        ran.append(1)
    assert ran == [1]
    assert not (tmp_path / "x.prof").exists()
    assert capsys.readouterr().err == f"agentflow: cannot write the dashboard profile to {tmp_path / 'x.prof'}\n"


def test_the_body_still_raises_its_own_error(tmp_path):
    out = tmp_path / "x.prof"
    with pytest.raises(KeyboardInterrupt), dashboard_profile.profiling(str(out)):
        raise KeyboardInterrupt
    assert out.is_file()  # written on the way out, and the interrupt is not swallowed
