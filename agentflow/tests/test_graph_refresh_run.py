"""graph_refresh_run: the background pass that keeps the indexes at their base commits, within a budget."""

from __future__ import annotations

import fcntl
import itertools
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from conftest import run_git, user_config_file
from test_graph_workspace import WORKSPACE, git_repo, pack_text

from agentflow import graph_index_version
from agentflow import graph_build, graph_git, graph_refresh, graph_store, graph_workspace, pack
from agentflow import graph_refresh_run as refresh
from agentflow.graph_refresh import BUSY_NOTE
from agentflow.graph_workspace import member_id


@pytest.fixture(autouse=True)
def outside_a_run(monkeypatch):
    """The suite may itself run inside an agentflow run: a pass refuses there."""
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)
    monkeypatch.delenv("AGENTFLOW_GRAPH_SNAPSHOT", raising=False)


class Repos:
    def __init__(self, root: Path) -> None:
        root.mkdir(parents=True, exist_ok=True)
        self.lib = git_repo(WORKSPACE / "lib", root / "lib", pack_text({"enabled": True}))
        self.app = git_repo(WORKSPACE / "app", root / "app", pack_text({"enabled": False}))
        self.stray = git_repo(WORKSPACE / "stray", root / "stray", None)

    def ids(self, *repos: Path) -> list[str]:
        return [member_id(r) for r in repos]


def write_user(repos: list[Path], *, graph: bool = True, refresh: str | None = None) -> Path:
    block: dict = {"repos": [str(r) for r in repos], "graph": graph}
    if refresh is not None:
        block["graph_refresh"] = refresh
    path = user_config_file()
    path.write_text(yaml.safe_dump({"workspace": block}), encoding="utf-8")
    return path


def commit_in(repo: Path, name: str = "moved.txt") -> None:
    (repo / name).write_text("more\n", encoding="utf-8")
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-q", "-m", f"add {name}")


def rows() -> dict:
    status = refresh.read_status()
    assert status is not None
    return {row.id: row for row in status.repos}


@pytest.fixture
def repos(tmp_path) -> Repos:
    found = Repos(tmp_path / "ws")
    write_user([found.lib, found.app])
    return found


def test_nothing_moved_builds_nothing(repos, monkeypatch):
    first = refresh.run_pass()
    assert first is not None and set(first.built) == set(repos.ids(repos.lib, repos.app))

    builds: list[Path] = []
    real_build = graph_build.build_with

    def counting_build(repo, *args, **kwargs):
        builds.append(repo)
        return real_build(repo, *args, **kwargs)

    parsed: list[Path] = []
    real_base = graph_git.base_commit

    def counting_base(repo, branch):
        parsed.append(Path(repo))
        return real_base(repo, branch)

    monkeypatch.setattr(graph_build, "build_with", counting_build)
    monkeypatch.setattr(graph_git, "base_commit", counting_base)
    second = refresh.run_pass()

    assert second is not None and second.built == () and second.failed == () and second.relinked is False
    assert builds == []
    assert sorted(parsed) == sorted([repos.lib, repos.app])  # one rev-parse for each repository
    status = refresh.read_status()
    assert status is not None and status.running is False
    assert {row.state for row in rows().values()} == {"current"}


def test_a_store_from_an_older_engine_is_rebuilt_at_an_unmoved_commit(repos):
    """Issue 139: a store its engine's readers no longer trust was never rebuilt while the base stayed put."""
    refresh.run_pass()
    store = graph_store.path_for(pack.state_dir(repos.lib))
    with sqlite3.connect(store) as conn:
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('index', '0.0.1')")
    conn.close()

    result = refresh.run_pass()

    assert result is not None
    assert result.built == tuple(repos.ids(repos.lib))
    assert rows()[member_id(repos.lib)].state == "built"
    with sqlite3.connect(store) as conn:
        assert dict(conn.execute("SELECT key, value FROM meta"))["index"] == graph_index_version.index_version()
    conn.close()


def test_moved_base_builds_and_relinks(repos):
    refresh.run_pass()
    commit_in(repos.lib)

    result = refresh.run_pass()

    assert result is not None
    assert result.built == tuple(repos.ids(repos.lib))
    assert result.relinked is True
    row = rows()[member_id(repos.lib)]
    assert (row.state, row.behind) == ("built", 0)
    assert row.commit == run_git(repos.lib, "rev-parse", "main").strip()
    assert rows()[member_id(repos.app)].state == "current"


def test_budget_stops_new_builds_not_a_running_one(tmp_path, monkeypatch):
    found = Repos(tmp_path / "ws")
    write_user([found.lib, found.app, found.stray])
    monkeypatch.setattr(graph_refresh, "MAX_BUILDS_PER_PASS", 5)
    order = sorted(found.ids(found.lib, found.app, found.stray))
    ticks = itertools.chain([0.0, 0.0], itertools.repeat(graph_refresh.PASS_BUDGET_S + 1))

    first = refresh.run_pass(clock=lambda: next(ticks))

    assert first is not None and first.built == (order[0],)  # the one that was running is kept
    assert {i: row.state for i, row in rows().items() if i != order[0]} == {order[1]: "moved", order[2]: "moved"}

    second = refresh.run_pass()

    assert second is not None and second.built == (order[1], order[2])


def test_max_builds(repos, monkeypatch):
    monkeypatch.setattr(graph_refresh, "MAX_BUILDS_PER_PASS", 1)

    result = refresh.run_pass()

    assert result is not None and len(result.built) == 1
    assert sorted(row.state for row in rows().values()) == ["built", "moved"]


def test_refused_in_a_run(repos):
    assert refresh.run_pass(environ={"AGENTFLOW_RUN": ""}) is None
    assert refresh.run_pass(environ={"AGENTFLOW_GRAPH_SNAPSHOT": "/x"}) is None
    assert not (refresh.graph_dir() / refresh.STATUS).exists()


def test_off_does_nothing(repos):
    write_user([repos.lib, repos.app], refresh="off")

    result = refresh.run_pass()

    assert result == refresh.PassResult((), (), False, ())
    assert not (refresh.graph_dir() / refresh.STATUS).exists()


def test_turned_off_mid_pass(repos, monkeypatch):
    monkeypatch.setattr(graph_refresh, "MAX_BUILDS_PER_PASS", 5)
    real_build = graph_build.build_with

    def build_then_turn_off(*args, **kwargs):
        out = real_build(*args, **kwargs)
        write_user([repos.lib, repos.app], refresh="off")
        return out

    monkeypatch.setattr(graph_build, "build_with", build_then_turn_off)

    result = refresh.run_pass()

    assert result is not None and len(result.built) == 1
    assert sorted(row.state for row in rows().values()) == ["built", "moved"]


def test_build_lock_held_is_busy(repos):
    placed, _ = graph_workspace.placements()
    store = next(p.store for p in placed if p.member.path == repos.lib)
    store.parent.mkdir(parents=True, exist_ok=True)
    with open(store.parent / graph_build.LOCK, "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)

        result = refresh.run_pass()

    assert result is not None and result.built == tuple(repos.ids(repos.app)) and result.failed == ()
    row = rows()[member_id(repos.lib)]
    assert (row.state, row.note) == ("busy", BUSY_NOTE)


def test_one_failure_does_not_stop_the_others(repos, monkeypatch):
    real = graph_workspace.settings_for

    def settings(member):
        if member.path == repos.app:
            raise graph_build.BuildError("its pack does not load: boom")
        return real(member)

    monkeypatch.setattr(graph_workspace, "settings_for", settings)

    result = refresh.run_pass()

    assert result is not None
    assert result.built == tuple(repos.ids(repos.lib)) and result.failed == tuple(repos.ids(repos.app))
    row = rows()[member_id(repos.app)]
    assert row.state == "failed" and "boom" in row.note


def test_a_build_that_raises_is_that_rows_failure(repos, monkeypatch):
    real_build = graph_build.build_with

    def build(repo, *args, **kwargs):
        if repo == repos.app:
            raise RuntimeError("disk on fire")
        return real_build(repo, *args, **kwargs)

    monkeypatch.setattr(graph_build, "build_with", build)

    result = refresh.run_pass()

    assert result is not None and result.failed == tuple(repos.ids(repos.app))
    assert "RuntimeError: disk on fire" in rows()[member_id(repos.app)].note
    assert rows()[member_id(repos.lib)].state == "built"


def test_no_pack_member_is_built_and_nothing_written_in_it(tmp_path):
    found = Repos(tmp_path / "ws")
    write_user([found.stray])

    result = refresh.run_pass()

    assert result is not None and result.built == tuple(found.ids(found.stray))
    assert run_git(found.stray, "status", "--porcelain", "--ignored") == ""


def test_repo_mode_without_workspace_graph(repos):
    write_user([repos.lib, repos.app], graph=False)

    result = refresh.run_pass([repos.lib, repos.app])

    assert result is not None
    assert result.built == tuple(repos.ids(repos.lib)) and result.relinked is False
    assert rows()[member_id(repos.app)].state == "refused"  # its pack has graph.enabled: false
    assert not graph_store.path_for(pack.state_dir(repos.app)).exists()


def test_a_member_the_placement_refuses_is_not_built(repos, monkeypatch):
    placed, notes = graph_workspace.placements()
    refused = [
        graph_workspace.Placement(p.member, p.store, "app: its store lies in another member" if p.member.path == repos.app else None)
        for p in placed
    ]
    monkeypatch.setattr(graph_workspace, "placements", lambda: (refused, notes))

    result = refresh.run_pass()

    assert result is not None and result.built == tuple(repos.ids(repos.lib))
    assert rows()[member_id(repos.app)].state == "refused"


def test_second_pass_while_one_holds_the_lock(repos, monkeypatch):
    calls: list = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: calls.append((a, k)))
    refresh.graph_dir().mkdir(parents=True, exist_ok=True)
    with open(refresh.graph_dir() / refresh.LOCK, "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)

        assert refresh.run_pass() is None
        assert refresh.pass_running() is True
        assert refresh.start([repos.lib]) is False

    assert calls == []
    assert refresh.pass_running() is False


def test_no_lock_file_means_no_pass_running(repos):
    assert refresh.pass_running() is False
    assert not (refresh.graph_dir() / refresh.LOCK).exists()  # a reader makes nothing


def test_start_spawns_detached(repos, monkeypatch):
    calls: list = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: calls.append((a, k)))

    assert refresh.start([repos.lib]) is True

    (argv,), kwargs = calls[0]
    assert argv[0] == sys.executable and argv[1].endswith("graph_refresh_run.py")
    assert argv[-1] == f"--repo={repos.lib}"
    assert kwargs["start_new_session"] is True and kwargs["cwd"] == refresh.graph_dir()
    assert kwargs["stdin"] == subprocess.DEVNULL and kwargs["stderr"] == subprocess.STDOUT


@pytest.mark.parametrize("case", ["in a run", "off", "workspace off, no repos", "unreadable user file"])
def test_start_spawns_nothing_when(repos, monkeypatch, case):
    calls: list = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: calls.append((a, k)))
    given: list[Path] = [repos.lib]
    if case == "in a run":
        monkeypatch.setenv("AGENTFLOW_RUN", "x")
    elif case == "off":
        write_user([repos.lib], refresh="off")
    elif case == "workspace off, no repos":
        write_user([repos.lib], graph=False)
        given = []
    else:
        user_config_file().write_text("workspace: [", encoding="utf-8")

    assert refresh.start(given) is False
    assert calls == []


def test_start_with_repos_works_without_workspace_graph(repos, monkeypatch):
    calls: list = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: calls.append((a, k)))
    write_user([repos.lib], graph=False)

    assert refresh.start([repos.lib]) is True and len(calls) == 1


def test_builds_never_download(repos, monkeypatch):
    seen: list = []
    real_build = graph_build.build_with

    def recording(repo, settings, **kwargs):
        seen.append(kwargs.get("download"))
        return real_build(repo, settings, **kwargs)

    monkeypatch.setattr(graph_build, "build_with", recording)
    refresh.run_pass()
    write_user([repos.lib], graph=False)
    commit_in(repos.lib)
    refresh.run_pass([repos.lib])  # the pack's own build path

    assert len(seen) == 3 and seen == [False, False, False]


def test_status_file_is_not_followed_through_a_symlink(repos, tmp_path):
    outside = tmp_path / "outside.json"
    outside.write_text("keep", encoding="utf-8")
    refresh.graph_dir().mkdir(parents=True, exist_ok=True)
    (refresh.graph_dir() / refresh.STATUS).symlink_to(outside)

    result = refresh.run_pass()

    assert result is not None and len(result.built) == 2
    assert outside.read_text(encoding="utf-8") == "keep"
    assert refresh.read_status() is None


def test_hostile_status_file_reads_as_none(repos):
    refresh.graph_dir().mkdir(parents=True, exist_ok=True)
    path = refresh.graph_dir() / refresh.STATUS
    for payload in (b"not json", b"[" * 100_000, b"\xff\xfe{", b"1" * 5000, b'{"version": 1}'):
        path.write_bytes(payload)
        assert refresh.read_status() is None
    path.write_bytes(b" " * (graph_refresh.STATUS_BYTES_MAX + 1))
    assert refresh.read_status() is None


def test_the_status_a_pass_writes_parses_back(repos):
    refresh.run_pass()

    status = refresh.read_status()

    assert status is not None and status.running is False and status.finished_at is not None
    assert {r.label for r in status.repos} == {"lib", "app"}
    assert all(len(r.commit) == 40 for r in status.repos)


def test_main_prints_one_line_for_each_repository(repos, capsys):
    assert refresh.main([]) == 0

    out = capsys.readouterr().out
    assert "lib: built" in out and "app: built" in out


def test_main_refuses_in_a_run(repos, monkeypatch, capsys):
    monkeypatch.setenv("AGENTFLOW_RUN", "x")

    assert refresh.main([]) == 2
    assert "not run" in capsys.readouterr().out


def test_the_pass_lock_is_taken_without_waiting_through_the_seam(repos, monkeypatch):
    from agentflow import platform_compat

    asked: list[bool] = []

    def busy(_target, *, blocking=True):
        asked.append(blocking)
        raise BlockingIOError

    monkeypatch.setattr(platform_compat, "lock", busy)
    refresh.graph_dir().mkdir(parents=True, exist_ok=True)
    (refresh.graph_dir() / refresh.LOCK).write_text("", encoding="utf-8")
    assert refresh.pass_running() is True
    assert asked == [False]


def test_the_pass_lock_refuses_a_symlink_through_the_seam(repos):
    refresh.graph_dir().mkdir(parents=True, exist_ok=True)
    target = refresh.graph_dir() / "elsewhere"
    target.write_text("", encoding="utf-8")
    (refresh.graph_dir() / refresh.LOCK).symlink_to(target)
    with pytest.raises(OSError), refresh._lock(create=False):
        pytest.fail("a symlink must never be opened as the lock")
    assert refresh.pass_running() is False


def test_start_spawns_with_the_seams_detach_options(repos, monkeypatch):
    from agentflow import platform_compat

    monkeypatch.setattr(platform_compat, "detach_options", lambda: {"close_fds": False})
    calls: list = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: calls.append((a, k)))
    assert refresh.start([repos.lib]) is True
    assert calls[0][1]["close_fds"] is False and "start_new_session" not in calls[0][1]
