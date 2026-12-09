"""graph_pin: a run pins one snapshot of the graph at its start, under a deadline, and removes it when it ends."""

from __future__ import annotations

import dataclasses
import fcntl
import os
import stat
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import PYTHON_CONFIG, run_git
import test_graph_cli as base
import test_graph_workspace as wks
from test_graph_context import BACKLOG, LESSONS, GraphRepo, git_commit

from agentflow import (agents, flow, graph_build, graph_links, graph_parse, graph_pin, graph_store, graph_workspace, pack, pipeline,
                       run_control, state)
from agentflow.config import GraphPolicy, WorkSource, load_config
from agentflow.pipeline import RunOptions, start
from agentflow.state import Run


@pytest.fixture
def graph_repo(tmp_path) -> GraphRepo:
    """`test_graph_context`'s repository: a backlog pack with `graph.enabled` on, a backlog, lessons and a spec."""
    root = tmp_path / "repo"
    root.mkdir()
    run_git(root, "init", "-q", "-b", "main")
    run_git(root, "config", "user.name", "Test")
    run_git(root, "config", "user.email", "test@example.com")
    run_git(root, "config", "commit.gpgsign", "false")
    git_commit(root, {"backlog.yml": BACKLOG.encode(), pack.LESSONS_FILE: LESSONS.encode(),
                      "pkg/a.py": b"def a():\n    return 1\n", "docs/specs/web.md": b"# Web\n\nStatus: approved\n"})
    base = load_config(PYTHON_CONFIG)
    docs = {**base.project.docs, "specs": "docs/specs"}
    cfg = dataclasses.replace(base, graph=GraphPolicy(enabled=True), work_source=WorkSource("backlog", "backlog.yml"),
                              project=dataclasses.replace(base.project, docs=docs))
    return GraphRepo(root, cfg, pack.repo_id(root))


def started(repo_cfg, path: Path) -> Run:
    return start(repo_cfg, path, "feature", {"module": "web"}, RunOptions())


@pytest.fixture
def graph_run(graph_repo) -> Run:
    """A run started with `pipeline.start` in a repository whose `graph.enabled` is on."""
    return started(graph_repo.cfg, graph_repo.path)


@pytest.fixture
def python_run(graph_repo) -> Run:
    """The same run with the graph off (the default)."""
    cfg = dataclasses.replace(graph_repo.cfg, graph=GraphPolicy(enabled=False))
    return started(cfg, graph_repo.path)


def types(run: Run) -> list[str]:
    return [e["type"] for e in run.events.read()]


def events(run: Run, kind: str) -> list[dict]:
    return [e for e in run.events.read() if e["type"] == kind]


def with_timeout(graph_repo, seconds: int) -> GraphRepo:
    cfg = dataclasses.replace(graph_repo.cfg, graph=GraphPolicy(enabled=True, build_timeout_s=seconds))
    return dataclasses.replace(graph_repo, cfg=cfg)


def store_commit(graph_repo) -> str | None:
    conn = graph_store.open_read(graph_store.path_for(pack.state_dir(graph_repo.path)))
    try:
        return graph_store.meta(conn).get("commit")
    finally:
        conn.close()


def repin(graph_repo, cfg=None) -> Run:
    """A run created with no pin, then pinned by hand: the setup for the tests that change the world first."""
    cfg = cfg or graph_repo.cfg
    run = Run.create(cfg, graph_repo.path, "feature", {"module": "web"})
    run.emit("run_updated", base_sha=run_git(graph_repo.path, "rev-parse", "HEAD").strip())
    graph_pin.pin(cfg, graph_repo.path, run)
    return run


def test_pin_builds_at_base_sha_and_copies(graph_run):
    ev = types(graph_run)
    assert "graph_built" in ev and "graph_pinned" in ev and "graph_stale" not in ev
    pinned = graph_run.state["graph"]
    assert pinned["commit"] == graph_run.state["base_sha"] and Path(pinned["path"]) == graph_run.dir / "graph.sqlite"
    assert stat.S_IMODE(os.stat(pinned["path"]).st_mode) == 0o600
    assert len(pinned["digest"]) == 16 and int(pinned["digest"], 16) >= 0
    built = events(graph_run, "graph_built")[0]
    assert built["to_commit"] == pinned["commit"] and {"parsed", "cached", "resolved", "runs_added", "ms"} <= built.keys()
    assert ev.index("run_updated") < ev.index("graph_built") < ev.index("graph_pinned")
    conn = graph_store.open_read(Path(pinned["path"]))  # a store of its own: readable, at the pinned commit
    try:
        assert graph_store.meta(conn)["commit"] == pinned["commit"]
    finally:
        conn.close()
    assert graph_pin.snapshot_path(graph_run) == graph_run.dir / "graph.sqlite"
    assert graph_pin.ENV == agents.GRAPH_SNAPSHOT_ENV == "AGENTFLOW_GRAPH_SNAPSHOT"


def test_pinned_cmd_names_an_executable(graph_run):
    cmd = graph_run.state["graph"]["cmd"]
    assert cmd is not None and Path(cmd).name == "agentflow" and os.access(cmd, os.X_OK)


def test_pin_does_nothing_with_the_graph_off(python_run):
    assert not {"graph_built", "graph_stale", "graph_pinned"} & set(types(python_run))
    assert python_run.state["graph"] is None
    assert not (python_run.dir / "graph.sqlite").exists() and graph_pin.snapshot_path(python_run) is None


def test_a_run_from_before_k2_keeps_graph_none(graph_repo):
    run = Run.create(graph_repo.cfg, graph_repo.path, "feature", {"module": "web"})
    assert run.state["graph"] is None
    assert state.replay(run.events.read())["graph"] is None
    assert graph_pin.snapshot_path(run) is None
    graph_pin.release(run)  # nothing to remove, nothing raised


def test_pin_past_deadline_is_stale_and_keeps_the_store(graph_repo, monkeypatch):
    graph_repo.build()
    before = store_commit(graph_repo)
    graph_repo.commit({"pkg/b.py": b"def b():\n    return 2\n"})
    real = time.monotonic
    calls = []

    def jumping() -> float:  # the first reading is the build's own start, every later one is far past the deadline
        calls.append(1)
        return real() if len(calls) == 1 else real() + 10_000

    monkeypatch.setattr(graph_build, "time", SimpleNamespace(monotonic=jumping, time=time.time))
    run = repin(with_timeout(graph_repo, 1))
    stale = events(run, "graph_stale")
    assert [e["reason"] for e in stale] == [graph_build.TIMED_OUT] == ["timed out"]
    assert store_commit(graph_repo) == before  # the published store is unchanged
    assert run.state["graph"]["commit"] == before and (run.dir / "graph.sqlite").is_file()
    assert "graph_built" not in types(run)


def test_pin_with_lock_held_copies_last_snapshot(graph_repo):
    graph_repo.build()
    before = store_commit(graph_repo)
    graph_repo.commit({"pkg/b.py": b"def b():\n    return 2\n"})
    store = graph_store.path_for(pack.state_dir(graph_repo.path))
    fd = os.open(store.parent / graph_build.LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run = repin(graph_repo)
    finally:
        os.close(fd)
    assert [e["reason"] for e in events(run, "graph_stale")] == ["another build is running"]
    assert run.state["graph"]["commit"] == before and (run.dir / "graph.sqlite").is_file()


def test_pin_with_no_fts5_is_stale_and_unpinned(graph_repo, monkeypatch):
    monkeypatch.setattr(graph_store, "fts5_available", lambda: False)
    run = repin(graph_repo)
    assert "FTS5" in events(run, "graph_stale")[0]["reason"]
    pinned = events(run, "graph_pinned")[0]
    assert pinned["commit"] is None and pinned["path"] is None and pinned["digest"] is None
    assert run.state["graph"] == {"commit": None, "path": None, "digest": None, "cmd": pinned["cmd"], "links": None}
    assert graph_pin.snapshot_path(run) is None and not (run.dir / "graph.sqlite").exists()


def test_pin_with_a_corrupt_store_is_stale_and_unpinned(graph_repo, monkeypatch):
    store = graph_store.path_for(pack.state_dir(graph_repo.path))
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_bytes(b"this is not a database" * 100)

    def refuse(*args, **kwargs):
        raise graph_build.BuildError("cannot start a build")

    monkeypatch.setattr(graph_build, "build", refuse)
    run = repin(graph_repo)
    assert [e["reason"] for e in events(run, "graph_stale")] == ["cannot start a build"]
    assert events(run, "graph_pinned")[0]["commit"] is None and not (run.dir / "graph.sqlite").exists()


def test_pin_never_raises_on_an_unexpected_error(graph_repo, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(graph_build, "build", boom)
    run = repin(graph_repo)  # the run goes on
    assert [e["reason"] for e in events(run, "graph_stale")] == ["RuntimeError: boom"]
    assert events(run, "graph_pinned")[0]["commit"] is None


def test_pin_never_raises_when_the_copy_fails(graph_repo, monkeypatch):
    graph_repo.build()

    def full_disk(*args, **kwargs):
        raise OSError("no space left on device")

    monkeypatch.setattr(graph_pin.safeio, "replace_file", full_disk)
    run = repin(graph_repo)
    assert "no space" in events(run, "graph_stale")[-1]["reason"]
    assert events(run, "graph_pinned")[0]["commit"] is None and not (run.dir / "graph.sqlite").exists()


def test_pin_makes_no_download(graph_repo, monkeypatch):
    seen = []
    real = graph_parse.Parser

    def spy(*args, **kwargs):
        seen.append(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(graph_parse, "Parser", spy)
    repin(graph_repo)
    assert seen and all(kw.get("download") is False for kw in seen)


def test_the_deadline_is_passed_from_the_config(graph_repo, monkeypatch):
    got = {}
    real = graph_build.build

    def spy(repo, cfg, **kwargs):
        got.update(kwargs)
        return real(repo, cfg, **kwargs)

    monkeypatch.setattr(graph_build, "build", spy)
    before = time.monotonic()
    repin(with_timeout(graph_repo, 7))
    assert before + 7 <= got["deadline"] <= time.monotonic() + 7 and got["download"] is False
    assert got["commit"] == run_git(graph_repo.path, "rev-parse", "HEAD").strip()


def test_snapshot_survives_base_branch_moving(graph_run, graph_repo):
    path = graph_run.dir / "graph.sqlite"
    before = path.read_bytes()
    graph_repo.commit({"pkg/c.py": b"def c():\n    return 3\n"})
    graph_repo.build()
    assert store_commit(graph_repo) != graph_run.state["graph"]["commit"]
    assert path.read_bytes() == before


def test_build_deadline_in_the_past_raises_timed_out(graph_repo):
    with pytest.raises(graph_build.BuildError, match="timed out"):
        graph_repo.build(deadline=time.monotonic() - 1)
    assert not graph_store.path_for(pack.state_dir(graph_repo.path)).exists()  # nothing was published
    graph_repo.build(deadline=time.monotonic() + 600)  # a deadline far off changes nothing


def test_release_removes_only_a_regular_file(graph_run):
    snapshot = graph_run.dir / "graph.sqlite"
    graph_pin.release(graph_run)
    assert not snapshot.exists()
    graph_pin.release(graph_run)  # gone already: nothing raised
    target = graph_run.dir.parent / "elsewhere.sqlite"
    target.write_bytes(b"keep")
    snapshot.symlink_to(target)
    graph_pin.release(graph_run)
    assert snapshot.is_symlink() and target.read_bytes() == b"keep"
    snapshot.unlink()
    snapshot.mkdir()  # a folder is not a regular file either
    graph_pin.release(graph_run)
    assert snapshot.is_dir()


def test_release_refuses_a_run_folder_that_is_a_link(graph_run, tmp_path):
    real = graph_run.dir
    moved = tmp_path / "moved"
    real.rename(moved)
    real.symlink_to(moved, target_is_directory=True)
    graph_pin.release(graph_run)
    assert (moved / "graph.sqlite").is_file()


def test_release_never_raises(graph_run, monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("denied")

    monkeypatch.setattr(os, "lstat", boom)
    graph_pin.release(graph_run)


def snapshot_present(run: Run) -> bool:
    return (run.dir / "graph.sqlite").is_file()


def test_release_runs_at_done(graph_run, graph_repo, monkeypatch):
    assert snapshot_present(graph_run)
    monkeypatch.setattr(pipeline._Loop, "go", lambda self: "waiting_human")
    pipeline.advance(graph_run, graph_repo.cfg, RunOptions())
    assert snapshot_present(graph_run)  # a run that waits keeps its snapshot
    monkeypatch.setattr(pipeline._Loop, "go", lambda self: "done")
    assert pipeline.advance(graph_run, graph_repo.cfg, RunOptions()) == "done"
    assert not snapshot_present(graph_run)


@pytest.mark.parametrize("end", ["run_finished", "run_failed", "run_cancelled"])
def test_release_runs_when_the_loop_raises_after_the_run_ended(graph_run, graph_repo, monkeypatch, end):
    def go(self):
        self.run.emit(end, **({"reason": "r"} if end == "run_failed" else {}))
        raise RuntimeError("after the end")

    monkeypatch.setattr(pipeline._Loop, "go", go)
    with pytest.raises(RuntimeError, match="after the end"):
        pipeline.advance(graph_run, graph_repo.cfg, RunOptions())
    assert graph_run.refresh()["status"] in state.TERMINAL and not snapshot_present(graph_run)


def test_a_loop_that_raises_mid_run_keeps_the_snapshot(graph_run, graph_repo, monkeypatch):
    def go(self):
        raise RuntimeError("mid run")

    monkeypatch.setattr(pipeline._Loop, "go", go)
    with pytest.raises(RuntimeError, match="mid run"):
        pipeline.advance(graph_run, graph_repo.cfg, RunOptions())
    assert graph_run.refresh()["status"] == "error" and snapshot_present(graph_run)  # `resume` goes on with it


def test_the_release_after_a_raise_never_hides_the_exception(graph_run, graph_repo, monkeypatch):
    def go(self):
        self.run.emit("run_finished")
        raise RuntimeError("the real one")

    def broken(run):
        raise OSError("release failed")

    monkeypatch.setattr(pipeline._Loop, "go", go)
    monkeypatch.setattr(graph_pin, "release", broken)
    with pytest.raises(RuntimeError, match="the real one"):
        pipeline.advance(graph_run, graph_repo.cfg, RunOptions())


def test_release_runs_at_cancel(graph_run, graph_repo):
    assert snapshot_present(graph_run)
    run_control.cancel(graph_run, "tester", graph_repo.cfg, grace_s=0)
    assert not snapshot_present(graph_run)


def test_release_runs_at_archive(graph_run, graph_repo):
    graph_run.emit("run_finished")
    (graph_run.dir / "graph.sqlite").write_bytes(b"left behind")  # a finished run that still has its file
    run_control.archive(graph_run, "tester", graph_repo.cfg)
    assert not snapshot_present(graph_run)


def test_entry_command(tmp_path, monkeypatch):
    monkeypatch.setattr(graph_pin.sys, "executable", str(tmp_path / "nowhere" / "python"))
    engine = tmp_path / "engine" / "agentflow"
    engine.mkdir(parents=True)
    other = tmp_path / "x" / "bin"
    other.mkdir(parents=True)
    exe = other / "agentflow"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    assert graph_pin.entry_command(str(exe), engine) == str(exe)  # executable, named agentflow
    assert graph_pin.entry_command(str(tmp_path / "x" / "agentflow" / "flow.py"), engine) is None
    bin_dir = tmp_path / "engine" / "bin"
    bin_dir.mkdir()
    script = bin_dir / "agentflow"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o755)
    assert graph_pin.entry_command("/x/agentflow/flow.py", engine) == str(script)
    exe.chmod(0o644)  # named right but not executable: falls back to the checkout's script
    assert graph_pin.entry_command(str(exe), engine) == str(script)
    script.chmod(0o644)
    assert graph_pin.entry_command(str(exe), engine) is None
    script.unlink()
    assert graph_pin.entry_command("/nope/agentflow", engine) is None
    assert graph_pin.entry_command("", engine) is None
    bin_dir.rmdir()
    bin_dir.mkdir()
    (bin_dir / "agentflow").mkdir()  # a folder is not an executable file
    assert graph_pin.entry_command("/nope/agentflow", engine) is None


def test_entry_command_finds_the_console_script_beside_the_interpreter(tmp_path, monkeypatch):
    """A tool or venv install: the dashboard and the queue start `<python> .../agentflow/flow.py`, so argv0 is
    flow.py, and the `agentflow` console script sits beside the interpreter."""
    engine = tmp_path / "tool" / "lib" / "site-packages" / "agentflow"
    engine.mkdir(parents=True)
    venv_bin = tmp_path / "tool" / "bin"
    venv_bin.mkdir()
    python = venv_bin / "python"
    python.write_text("")
    monkeypatch.setattr(graph_pin.sys, "executable", str(python))
    flow = str(engine / "flow.py")
    assert graph_pin.entry_command(flow, engine) is None  # no console script yet
    script = venv_bin / "agentflow"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o755)
    assert graph_pin.entry_command(flow, engine) == str(script)
    named = tmp_path / "named" / "agentflow"  # argv0 named agentflow still comes first
    named.parent.mkdir()
    named.write_text("#!/bin/sh\n")
    named.chmod(0o755)
    assert graph_pin.entry_command(str(named), engine) == str(named)
    checkout = tmp_path / "tool" / "lib" / "site-packages" / "bin"  # the console script comes before bin/agentflow
    checkout.mkdir()
    (checkout / "agentflow").write_text("#!/bin/sh\n")
    (checkout / "agentflow").chmod(0o755)
    assert graph_pin.entry_command(flow, engine) == str(script)
    script.chmod(0o644)  # not executable: the checkout's script
    assert graph_pin.entry_command(flow, engine) == str(checkout / "agentflow")
    script.unlink()
    script.mkdir()  # a folder is not an executable file
    (checkout / "agentflow").unlink()
    assert graph_pin.entry_command(flow, engine) is None
    monkeypatch.setattr(graph_pin.sys, "executable", "")  # no interpreter path: that candidate is skipped
    assert graph_pin.entry_command(flow, engine) is None


def test_snapshot_path_needs_a_regular_file(graph_run):
    path = graph_run.dir / "graph.sqlite"
    assert graph_pin.snapshot_path(graph_run) == path
    path.unlink()
    assert graph_pin.snapshot_path(graph_run) is None
    path.symlink_to(graph_run.dir / "events.jsonl")
    assert graph_pin.snapshot_path(graph_run) is None


def test_the_graph_events_are_in_the_activity_feed(graph_repo):
    from agentflow import activity

    text = activity.sentence({"type": "graph_stale", "reason": "timed out"})
    assert text == ("index not refreshed: timed out", "")
    assert activity.in_kind({"type": "graph_stale"}, "decisions")


def test_a_graph_pinned_event_with_odd_fields_does_not_break_the_state(graph_repo):
    run = Run.create(graph_repo.cfg, graph_repo.path, "feature", {"module": "web"})
    run.emit("graph_pinned", commit=None, path=None, digest=None, cmd=None)
    assert run.state["graph"] == {"commit": None, "path": None, "digest": None, "cmd": None, "links": None}
    assert state.replay(run.events.read())["graph"] == run.state["graph"]


def test_the_runner_pins_whatever_the_cli_refuses(graph_repo, monkeypatch):
    """The runner calls `graph_build.build` itself, never `agentflow graph build`, so the variables that make the
    CLI refuse (a person's shell may hold them) never stop a run's own pin."""
    monkeypatch.setenv("AGENTFLOW_RUN", "20261129-0900-web")
    monkeypatch.setenv(graph_pin.ENV, "")
    run = started(graph_repo.cfg, graph_repo.path)
    assert "graph_built" in types(run) and "graph_stale" not in types(run) and run.state["graph"]["path"]


# --- K3a: a run's cross-repository links, pinned at its start ---


@pytest.fixture
def workspace(tmp_path) -> wks.Workspace:
    """`test_graph_workspace`'s three repositories (lib: graph on, app: graph off, stray: no pack), the user's
    `workspace.graph` on, each built once. No relink has run yet, so there is no live links file."""
    return wks.make_workspace(tmp_path / "ws")


def lib_cfg(workspace: wks.Workspace, **graph):
    cfg = load_config(workspace.lib / ".agentflow" / "config.yaml")
    return dataclasses.replace(cfg, graph=dataclasses.replace(cfg.graph, **graph)) if graph else cfg


def lib_run(workspace: wks.Workspace, cfg=None) -> Run:
    """A run in lib, created with no pin and then pinned, as a start does last."""
    cfg = cfg or lib_cfg(workspace)
    run = Run.create(cfg, workspace.lib, "feature", {"module": "web"})
    run.emit("run_updated", base_sha=run_git(workspace.lib, "rev-parse", "HEAD").strip())
    graph_pin.pin(cfg, workspace.lib, run)
    return run


@pytest.fixture
def workspace_run(workspace) -> Run:
    return lib_run(workspace)


def run_links(run: Run) -> graph_links.LinkSet:
    return graph_links.load(run.dir / graph_links.RUN_FILE)


def link_shape(links: graph_links.LinkSet) -> set[tuple]:
    return {(r.provider, r.consumer, r.consumer_path, r.line, r.grain) for r in links.rows}


def lib_rows(workspace: wks.Workspace) -> set[tuple]:
    """What the fixture workspace gives for provider lib: app's module import, its two manifests, its npm import and
    its proto file's import of lib's proto."""
    lib, app = workspace.lib_id, workspace.app_id
    return {(lib, app, "app/main.py", 3, "module"), (lib, app, "pyproject.toml", 1, "package"),
            (lib, app, "package.json", 1, "package"), (lib, app, "web.js", 1, "package"),
            (lib, app, "proto/app/v1/app.proto", 3, "proto")}


def stale_reasons(run: Run) -> list[str]:
    return [e["reason"] for e in events(run, "graph_stale")]


def hold_links_lock():
    directory = graph_links.links_path().parent
    directory.mkdir(parents=True, exist_ok=True)
    fd = os.open(directory / graph_links.LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return fd


def a_running_run(run: Run, cfg, monkeypatch) -> None:
    """The run goes on: it is pinned to its snapshot, and a turn of it advances with no error."""
    assert graph_pin.snapshot_path(run) is not None and "run_failed" not in types(run)
    monkeypatch.setattr(pipeline._Loop, "go", lambda self: "waiting_human")
    assert pipeline.advance(run, cfg, RunOptions()) == "waiting_human"


def test_pin_writes_the_runs_links(workspace_run, workspace):
    ev = events(workspace_run, "graph_pinned")[-1]
    # the fixture gives provider lib five rows, all to app: app/main.py:3, pyproject.toml, package.json, web.js:1 and
    # proto/app/v1/app.proto:3
    assert ev["links"] == {"rows": 5, "repos": 1} == workspace_run.state["graph"]["links"]
    assert graph_pin.links_path(workspace_run) == workspace_run.dir / graph_links.RUN_FILE
    assert stat.S_IMODE(os.stat(graph_pin.links_path(workspace_run)).st_mode) == 0o600
    assert stale_reasons(workspace_run) == []
    pinned = run_links(workspace_run)
    assert link_shape(pinned) == lib_rows(workspace)
    assert {r.provider for r in pinned.rows} == {workspace.lib_id}  # only the rows this repository provides
    # stray was joined (its pair is kept, with its digests) but uses nothing of lib: it is no consuming repository
    lib, app, stray = workspace.lib_id, workspace.app_id, workspace.stray_id
    assert set(pinned.pairs) == {(lib, app), (lib, stray)} and set(pinned.repos) == {lib, app, stray}
    assert all(pair.provider == workspace.lib_id for pair in pinned.pairs.values())
    assert link_shape(graph_links.load(graph_links.links_path())) >= lib_rows(workspace)  # the live file was relinked


def test_the_relink_gets_the_builds_deadline_and_the_runs_focus(workspace, monkeypatch):
    got: list[dict] = []
    real = graph_workspace.relink

    def spy(focus=None, *, deadline=None):
        got.append({"focus": focus, "deadline": deadline})
        return real(focus, deadline=deadline)

    monkeypatch.setattr(graph_workspace, "relink", spy)
    before = time.monotonic()
    lib_run(workspace, lib_cfg(workspace, build_timeout_s=9))
    assert len(got) == 1 and got[0]["focus"] == workspace.lib_id == graph_workspace.member_id(workspace.lib)
    assert before + 9 <= got[0]["deadline"] <= time.monotonic() + 9


def test_the_runs_links_do_not_move_after_the_sibling_does(workspace_run, workspace, monkeypatch):
    path = workspace_run.dir / graph_links.RUN_FILE
    before, counts = path.read_bytes(), workspace_run.state["graph"]["links"]
    # the consumer gains a second import of the provider, is rebuilt, and the workspace is relinked
    (workspace.app / "app" / "extra.py").write_text("from toylib.greet import hello\n", encoding="utf-8")
    run_git(workspace.app, "add", "-A")
    run_git(workspace.app, "commit", "-q", "-m", "extra")
    wks.build_all()
    graph_workspace.relink()
    live = graph_links.load(graph_links.links_path())
    assert (workspace.lib_id, workspace.app_id, "app/extra.py", 1, "module") in link_shape(live)
    assert path.read_bytes() == before  # the run's links are its own file
    a_running_run(workspace_run, lib_cfg(workspace), monkeypatch)  # a resume pins nothing again
    assert path.read_bytes() == before and workspace_run.refresh()["graph"]["links"] == counts
    assert len(events(workspace_run, "graph_pinned")) == 1
    assert link_shape(run_links(workspace_run)) == lib_rows(workspace)


@pytest.mark.parametrize("damage", ["missing", "not sqlite", "another schema"])
def test_a_damaged_sibling_store_is_one_fixed_links_stale_and_the_rows_are_still_pinned(workspace, damage):
    wks.DAMAGE[damage](workspace.app)  # criterion 4: a corrupt, missing or old-schema sibling store
    run = lib_run(workspace)
    assert stale_reasons(run) == ["links: 1 repository of the workspace was skipped"]
    assert run.state["graph"]["links"] == {"rows": 0, "repos": 0}  # app is gone; lib's pin still happened
    assert graph_pin.links_path(run) is not None and workspace.app_id not in run_links(run).repos
    assert str(workspace.app) not in json_text(run) and "app:" not in json_text(run)


def test_two_skipped_siblings_are_still_one_stale(workspace):
    wks.DAMAGE["not sqlite"](workspace.app)
    wks.DAMAGE["missing"](workspace.stray)
    run = lib_run(workspace)
    assert stale_reasons(run) == ["links: 2 repositories of the workspace were skipped"]


def test_pin_links_off_without_the_key(workspace, monkeypatch):
    opened: list[str] = []
    real_open = graph_store.open_read

    def spy_open(path, *args, **kwargs):
        opened.append(os.path.realpath(path))
        return real_open(path, *args, **kwargs)

    def refuse(*args, **kwargs):
        raise AssertionError("nothing is linked with workspace.graph off")

    monkeypatch.setattr(graph_store, "open_read", spy_open)
    monkeypatch.setattr(graph_workspace, "relink", refuse)
    monkeypatch.setattr(graph_links, "save", refuse)
    for graph in (False, None):  # the key off, then absent
        wks.write_user([workspace.lib, workspace.app, workspace.stray], graph=graph)
        opened.clear()
        run = lib_run(workspace)
        assert events(run, "graph_pinned")[-1]["links"] is None and run.state["graph"]["links"] is None
        assert graph_pin.links_path(run) is None and not (run.dir / graph_links.RUN_FILE).exists()
        assert not graph_links.links_path().exists() and not graph_links.links_path().parent.exists()
        siblings = {os.path.realpath(wks.store_of(repo)) for repo in (workspace.app, workspace.stray)}
        assert opened and not siblings & set(opened)  # only this repository's store and its snapshot were opened
        assert stale_reasons(run) == [] and graph_pin.snapshot_path(run) is not None


def test_pin_links_off_with_share_none(workspace, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a repository that shares nothing is not relinked")

    monkeypatch.setattr(graph_workspace, "relink", refuse)
    run = lib_run(workspace, lib_cfg(workspace, share="none"))
    assert events(run, "graph_pinned")[-1]["links"] is None and run.state["graph"]["links"] is None
    assert graph_pin.links_path(run) is None and not (run.dir / graph_links.RUN_FILE).exists()
    assert stale_reasons(run) == [] and graph_pin.snapshot_path(run) is not None


def test_no_snapshot_means_no_links(workspace, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a run with no snapshot is not linked")

    monkeypatch.setattr(graph_pin.safeio, "replace_file", lambda *a, **k: (_ for _ in ()).throw(OSError("full")))
    monkeypatch.setattr(graph_workspace, "relink", refuse)
    run = lib_run(workspace)
    assert events(run, "graph_pinned")[-1]["links"] is None and graph_pin.links_path(run) is None


def test_a_held_links_lock_copies_the_rows_already_held(workspace, monkeypatch):
    graph_workspace.relink()  # the live file holds lib's rows
    held = graph_links.slice_for(graph_links.load(graph_links.links_path()), workspace.lib_id)
    fd = hold_links_lock()
    try:
        run = lib_run(workspace)
    finally:
        os.close(fd)
    assert stale_reasons(run) == ["links: another relink is running"]
    assert run.state["graph"]["links"] == {"rows": len(held.rows), "repos": 1} == {"rows": 5, "repos": 1}
    assert run_links(run) == held
    a_running_run(run, lib_cfg(workspace), monkeypatch)


def test_held_rows_are_pinned_only_for_consumers_linked_now(workspace):  # Security L2
    graph_workspace.relink()  # the live file holds lib's rows, all for app
    wks.set_pack(workspace.app, wks.pack_text({"enabled": False, "share": "none"}))  # app opts out since
    fd = hold_links_lock()
    try:
        run = lib_run(workspace)
    finally:
        os.close(fd)
    assert stale_reasons(run) == ["links: another relink is running"]
    pinned = run_links(run)
    assert run.state["graph"]["links"] == {"rows": 0, "repos": 0}
    assert workspace.app_id not in pinned.repos and not [p for p in pinned.pairs if workspace.app_id in p]


def test_a_repository_the_workspace_does_not_link_pins_no_links(workspace, monkeypatch):  # Review Minor 2
    def refuse(*args, **kwargs):
        raise AssertionError("a repository that is not linked is not relinked")

    monkeypatch.setattr(graph_workspace, "relink", refuse)
    wks.write_user([workspace.app, workspace.stray])  # the key is on, but the workspace does not hold lib
    run = lib_run(workspace)
    assert events(run, "graph_pinned")[-1]["links"] is None and run.state["graph"]["links"] is None
    assert graph_pin.links_path(run) is None and not (run.dir / graph_links.RUN_FILE).exists()
    assert stale_reasons(run) == []


def test_a_held_links_lock_with_no_links_yet_pins_none_of_them(workspace):
    fd = hold_links_lock()
    try:
        run = lib_run(workspace)
    finally:
        os.close(fd)
    assert stale_reasons(run) == ["links: another relink is running"]
    assert run.state["graph"]["links"] == {"rows": 0, "repos": 0} and run_links(run).rows == ()
    assert graph_pin.links_path(run) is not None


def test_a_past_deadline_gives_links_stale_and_a_running_run(workspace, monkeypatch):
    graph_workspace.relink()
    held = graph_links.slice_for(graph_links.load(graph_links.links_path()), workspace.lib_id)
    real = time.monotonic
    # the build reads its own clock; the relink's clock is far past the deadline from its first reading
    monkeypatch.setattr(graph_workspace, "time", SimpleNamespace(monotonic=lambda: real() + 10_000, time=time.time))
    run = lib_run(workspace)
    assert stale_reasons(run) == ["links: timed out"]
    assert run.state["graph"]["links"] == {"rows": 5, "repos": 1} and run_links(run) == held
    assert "graph_built" in types(run)
    a_running_run(run, lib_cfg(workspace), monkeypatch)


def test_a_failed_relink_names_no_text_of_the_error(workspace, monkeypatch):
    sentence = wks.SENTENCE

    def boom(*args, **kwargs):
        raise RuntimeError(f"{sentence} {workspace.app}")

    def unusable(*args, **kwargs):
        raise graph_store.Unusable(f"{sentence} {workspace.app}")

    for fault, reason in ((boom, "links: the relink failed (RuntimeError)"),
                          (unusable, "links: the links file cannot be used")):
        monkeypatch.setattr(graph_workspace, "relink", fault)
        run = lib_run(workspace)
        assert stale_reasons(run) == [reason]
        assert sentence not in json_text(run) and str(workspace.app) not in json_text(run)
        assert run.state["graph"]["links"] == {"rows": 0, "repos": 0}


def test_an_unreadable_links_file_after_a_failed_relink_pins_empty_links(workspace, monkeypatch):
    path = graph_links.links_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"not a links file" * 100)
    monkeypatch.setattr(graph_workspace, "relink",
                        lambda *a, **k: (_ for _ in ()).throw(graph_links.LinksBusy("held")))
    run = lib_run(workspace)
    assert stale_reasons(run) == ["links: another relink is running", "links: the links file cannot be read"]
    assert run.state["graph"]["links"] == {"rows": 0, "repos": 0} and run_links(run) == graph_links.EMPTY


def test_a_failed_relink_pins_no_http_row_of_a_line_removed_since(workspace, monkeypatch):  # final audit L3
    wks.set_up_http(workspace, "declared")  # the links file holds app's two HTTP rows
    wks.write_user([workspace.lib, workspace.app, workspace.stray], graph=True)  # the line removed, not relinked
    assert wks.http_rows() == wks.app_calls_lib(workspace)
    monkeypatch.setattr(graph_workspace, "relink",
                        lambda *a, **k: (_ for _ in ()).throw(graph_links.LinksBusy("held")))
    run = lib_run(workspace)
    assert stale_reasons(run) == ["links: another relink is running"]
    pinned = run_links(run)
    assert [row for row in pinned.rows if row.grain == "http"] == [] and run.state["graph"]["links"] == {"rows": 5, "repos": 1}


def test_a_links_file_that_cannot_be_written_pins_no_links(workspace, monkeypatch):
    real = graph_links.save

    def full(path, links):  # the live file is written; the run's own file is not
        if Path(path).parent != graph_links.links_path().parent:
            raise OSError("no space left on device")
        real(path, links)

    monkeypatch.setattr(graph_links, "save", full)
    run = lib_run(workspace)
    assert stale_reasons(run) == ["links: the run's links could not be written"]
    assert not (run.dir / graph_links.RUN_FILE).exists()
    assert run.state["graph"]["links"] is None and graph_pin.links_path(run) is None
    assert graph_pin.snapshot_path(run) is not None


def json_text(run: Run) -> str:
    return (run.dir / "events.jsonl").read_text(encoding="utf-8")


@pytest.mark.parametrize("text", ["workspace: [unclosed\n", "workspace:\n  graph: 'yes'\n", "- a list\n"])
def test_a_malformed_user_file_gives_no_links_and_a_running_run(workspace, monkeypatch, text):
    cfg = lib_cfg(workspace)  # the run's config was loaded before the user file went bad

    def refuse(*args, **kwargs):
        raise AssertionError("nothing is linked when the user file cannot be read")

    monkeypatch.setattr(graph_workspace, "relink", refuse)
    wks.write_user([], text=text)
    run = lib_run(workspace, cfg)
    assert stale_reasons(run) == ["links: the user config file cannot be read"]  # one, fixed, no file text
    assert events(run, "graph_pinned")[-1]["links"] is None and run.state["graph"]["links"] is None
    assert graph_pin.links_path(run) is None and not (run.dir / graph_links.RUN_FILE).exists()
    assert graph_pin.snapshot_path(run) is not None and "run_failed" not in types(run)


def test_release_removes_the_links_file(workspace_run):
    links = workspace_run.dir / graph_links.RUN_FILE
    assert links.is_file() and graph_pin.snapshot_path(workspace_run) is not None
    graph_pin.release(workspace_run)
    assert not links.exists() and not (workspace_run.dir / graph_pin.SNAPSHOT).exists()
    assert graph_pin.links_path(workspace_run) is None
    target = workspace_run.dir.parent / "elsewhere.sqlite"
    target.write_bytes(b"keep")
    links.symlink_to(target)
    assert graph_pin.links_path(workspace_run) is None  # a link is never the run's links
    graph_pin.release(workspace_run)
    assert links.is_symlink() and target.read_bytes() == b"keep"


def test_release_at_cancel_removes_the_links_file(workspace_run, workspace):
    run_control.cancel(workspace_run, "tester", lib_cfg(workspace), grace_s=0)
    assert not (workspace_run.dir / graph_links.RUN_FILE).exists()


def test_a_run_from_before_k3a_gets_no_links(workspace, monkeypatch):
    cfg = lib_cfg(workspace)
    run = Run.create(cfg, workspace.lib, "feature", {"module": "web"})
    run.emit("graph_pinned", commit=None, path=None, digest=None, cmd=None)  # K2's event: no `links`
    assert run.state["graph"]["links"] is None and state.replay(run.events.read())["graph"]["links"] is None
    assert graph_pin.links_path(run) is None
    monkeypatch.setattr(pipeline._Loop, "go", lambda self: "waiting_human")
    pipeline.advance(run, cfg, RunOptions())  # a resume never pins
    assert run.refresh()["graph"]["links"] is None and not (run.dir / graph_links.RUN_FILE).exists()
    assert not graph_links.links_path().exists()


@pytest.mark.parametrize("links, kept", [
    ({"rows": 4, "repos": 1}, {"rows": 4, "repos": 1}),
    ({"rows": 0, "repos": 0}, {"rows": 0, "repos": 0}),
    ({"rows": 4, "repos": 1, "path": "/x"}, {"rows": 4, "repos": 1}),
    ({"rows": -1, "repos": 1}, None), ({"rows": 4}, None), ({"rows": True, "repos": 1}, None),
    ({"rows": 4.0, "repos": 1}, None), ({"rows": "4", "repos": 1}, None), ([4, 1], None), ("4 rows", None), (None, None),
])
def test_the_states_links_are_two_non_negative_counts(graph_repo, links, kept):
    run = Run.create(graph_repo.cfg, graph_repo.path, "feature", {"module": "web"})
    run.emit("graph_pinned", commit=None, path=None, digest=None, cmd=None, links=links)
    assert run.state["graph"]["links"] == kept and state.replay(run.events.read())["graph"]["links"] == kept


# --- pin_copy: an ask's copy of the live store, with no build ---


def ask_record(cfg, repo: Path) -> Run:
    return Run.create(cfg, repo, "ask", {}, engine_pipeline=True)


def refuse_build(monkeypatch) -> None:
    def refuse(*args, **kwargs):
        raise AssertionError("pin_copy must never build")

    monkeypatch.setattr(graph_build, "build", refuse)


def test_pin_copy_copies_without_building(graph_repo, monkeypatch):
    graph_repo.build()
    refuse_build(monkeypatch)
    run = ask_record(graph_repo.cfg, graph_repo.path)
    assert graph_pin.pin_copy(graph_repo.cfg, graph_repo.path, run) is None
    copy = graph_pin.snapshot_path(run)
    assert copy == run.dir / "graph.sqlite" and copy.is_file() and stat.S_IMODE(os.stat(copy).st_mode) == 0o600
    conn = graph_store.open_read(copy)
    try:
        assert graph_store.meta(conn).get("commit") == store_commit(graph_repo)
    finally:
        conn.close()
    pinned = events(run, "graph_pinned")
    assert len(pinned) == 1 and pinned[0]["commit"] == store_commit(graph_repo) and pinned[0]["path"] == str(copy)
    assert len(pinned[0]["digest"]) == 16 and "graph_built" not in types(run) and "graph_stale" not in types(run)


def test_pin_copy_with_no_store_gives_a_reason(graph_repo):
    run = ask_record(graph_repo.cfg, graph_repo.path)
    reason = graph_pin.pin_copy(graph_repo.cfg, graph_repo.path, run)
    assert isinstance(reason, str) and reason and "\n" not in reason
    assert not (run.dir / "graph.sqlite").exists() and "graph_pinned" not in types(run)
    assert graph_pin.snapshot_path(run) is None


def test_pin_copy_with_a_corrupt_store_gives_a_reason(graph_repo):
    store = graph_store.path_for(pack.state_dir(graph_repo.path))
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_bytes(b"this is not a database" * 100)
    run = ask_record(graph_repo.cfg, graph_repo.path)
    reason = graph_pin.pin_copy(graph_repo.cfg, graph_repo.path, run)
    assert isinstance(reason, str) and reason and "\n" not in reason
    assert not (run.dir / "graph.sqlite").exists() and "graph_pinned" not in types(run)


def test_pin_copy_gives_a_reason_when_the_copy_fails(graph_repo, monkeypatch):
    graph_repo.build()

    def full_disk(*args, **kwargs):
        raise OSError("no space left on device")

    monkeypatch.setattr(graph_pin.safeio, "replace_file", full_disk)
    run = ask_record(graph_repo.cfg, graph_repo.path)
    reason = graph_pin.pin_copy(graph_repo.cfg, graph_repo.path, run)
    assert "no space" in reason and not (run.dir / "graph.sqlite").exists() and "graph_pinned" not in types(run)


def test_pin_copy_survives_a_rebuild(graph_repo):
    graph_repo.build()
    run = ask_record(graph_repo.cfg, graph_repo.path)
    assert graph_pin.pin_copy(graph_repo.cfg, graph_repo.path, run) is None
    copy = graph_pin.snapshot_path(run)
    before, pinned_commit = copy.read_bytes(), events(run, "graph_pinned")[0]["commit"]
    graph_repo.commit({"pkg/c.py": b"def c():\n    return 3\n"})
    graph_repo.build()
    assert store_commit(graph_repo) != pinned_commit
    assert copy.read_bytes() == before
    conn = graph_store.open_read(copy)
    try:
        assert graph_store.meta(conn).get("commit") == pinned_commit
    finally:
        conn.close()


def test_env_snapshot_accepts_an_ask_copy(graph_repo):
    graph_repo.build()
    run = ask_record(graph_repo.cfg, graph_repo.path)
    assert graph_pin.pin_copy(graph_repo.cfg, graph_repo.path, run) is None
    copy = graph_pin.snapshot_path(run)
    assert graph_pin.env_snapshot(graph_repo.path, {graph_pin.ENV: str(copy)}) == copy.resolve()


def test_release_removes_both_ask_copies(workspace):
    cfg = lib_cfg(workspace)
    run = ask_record(cfg, workspace.lib)
    assert graph_pin.pin_copy(cfg, workspace.lib, run) is None
    links = run.dir / graph_links.RUN_FILE
    assert links.is_file() and graph_pin.snapshot_path(run) is not None and run.state["graph"]["links"]["rows"] > 0
    graph_pin.release(run)
    assert not links.exists() and not (run.dir / graph_pin.SNAPSHOT).exists()


def test_read_only_role_runs_flow_on_the_snapshot(tmp_path, monkeypatch, capsys):
    """`graph flow` and `graph card` read the run's pinned snapshot (a file added after the pin is not in it); `graph build` is refused."""
    root = base.make_repo(tmp_path / "repo")
    monkeypatch.chdir(root)
    cfg = load_config(root / ".agentflow" / "config.yaml")
    graph_build.build(root, cfg, download=False)
    snapshot = base.pinned(root)
    base.commit_file(root, "later.py", b"def later():\n    return 1\n")
    graph_build.build(root, cfg, download=False)
    monkeypatch.setenv(graph_pin.ENV, str(snapshot))
    monkeypatch.setenv("AGENTFLOW_RUN", base.RUN_ID)

    def cli(*argv: str) -> tuple[int, str]:
        code = flow.main(list(argv))
        return code, capsys.readouterr().out

    code, out = cli("graph", "flow", "pkg/cap.py")
    assert code == 0 and out.startswith("flow out from ")
    code, out = cli("graph", "flow", "later.py")  # only the live store has it
    assert code == 1 and out.startswith("error:")
    code, out = cli("graph", "card")
    assert code == 0 and out.startswith("card ")
    code, out = cli("graph", "build")
    assert code == 1 and "cannot run inside an agentflow run" in out


def test_a_pinned_links_file_holds_no_proposals(workspace, monkeypatch):
    """The live links file carries proposals and a gateway row's `via`; the run's copy keeps the rows and never the
    proposals (a run reads `Row.via`, and proposals are for a person at `graph links`)."""
    from agentflow import graph_topology as gt

    real = graph_workspace.relink
    gateway = gt.Proposal(gt.proposal_id("lib", "app"), "lib", "app",
                          (gt.Evidence("name", "app", "lib", "gateway.yaml", 4),))

    def with_topology(focus=None, *, deadline=None):
        result = real(focus, deadline=deadline)
        live = graph_links.load(graph_links.links_path())
        labels = {r.label for r in live.repos.values()}
        assert {"lib", "app"} <= labels  # the fixture's folder names, the proposal's labels
        row = graph_links.Row(workspace.lib_id, "gateway.yaml", "", "http:GET:/v1/hello/:", "http", workspace.app_id,
                              "web.js", 5, "heuristic", "gw:prefix:/v1/hello")
        topped = dataclasses.replace(live, rows=live.rows + (row,), topology=gt.Proposals((gateway,), 0, (), 0))
        pairs = dict(topped.pairs)
        pairs[(workspace.lib_id, workspace.app_id)] = dataclasses.replace(pairs[(workspace.lib_id, workspace.app_id)], calls=True)
        with graph_links.locked(graph_links.links_path().parent):
            graph_links.save(graph_links.links_path(), dataclasses.replace(topped, pairs=pairs))
        return result

    monkeypatch.setattr(graph_workspace, "relink", with_topology)
    monkeypatch.setattr(graph_workspace, "allowed_calls", lambda: frozenset({(workspace.app_id, workspace.lib_id)}))
    run = lib_run(workspace)
    live = graph_links.load(graph_links.links_path())
    assert live.topology.proposals == (gateway,)  # the live file has it ...
    pinned = run_links(run)
    assert [r.via for r in pinned.rows if r.via] == ["gw:prefix:/v1/hello"]  # ... the run's rows keep their via
    assert pinned.topology.proposals == ()
    import sqlite3

    with sqlite3.connect(run.dir / graph_links.RUN_FILE) as conn:
        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
    assert not names & {"proposals", "unmatched", "topology_counts"}
