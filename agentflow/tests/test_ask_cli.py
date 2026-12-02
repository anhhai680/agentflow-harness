"""`agentflow ask`: the ask record is an engine pipeline that nothing lists, counts or resumes."""
from __future__ import annotations

import dataclasses
import fcntl
import json
import os
from datetime import UTC, datetime

import pytest
from conftest import prime

from agentflow import graph_build, graph_pin, graph_runs, hitl, lessons, module_queue, scorecard, state, views
from agentflow.config import ASK_PIPELINE, load_config, validate
from agentflow.flow import main
from agentflow.retro import _finished
from agentflow.state import Run, find_run, list_runs, runs_root

# --------------------------------------------------------------------------- record


def ask_record(flow_repo, *, finished: bool = True) -> Run:
    run = Run.create(flow_repo.cfg, flow_repo.root, ASK_PIPELINE, {}, engine_pipeline=True)
    run.emit("phase_started", phase=ASK_PIPELINE)
    if finished:
        run.emit("run_finished", by="runner")
    return run


def test_validate_refuses_a_lane_named_ask(tmp_cfg):
    def as_lane(data):
        data["lanes"] = [*data["lanes"], "ask"]

    def as_phase(data):
        data["phases"]["ask"] = {"needs_approval": False, "steps": [{"id": "x", "type": "gate", "gates": ["ok"]}]}
        data.setdefault("gates", {})["ok"] = {"run": "true"}

    for patch, path in ((as_lane, "lanes[4]"), (as_phase, "phases.ask")):
        file = tmp_cfg(patch)
        found = [i for i in validate(load_config(file), file.parent.parent) if i.level == "error" and i.path == path]
        assert found and "ask" in found[0].message, path


def test_an_ask_record_is_not_listed(flow_repo):
    run = ask_record(flow_repo)
    assert run.id not in [r.id for r in list_runs(flow_repo.root)]
    assert run.id in [r.id for r in list_runs(flow_repo.root, asks=True)]
    assert find_run(flow_repo.root, run.id).id == run.id
    assert ASK_PIPELINE in state.ENGINE_PIPELINES


def test_an_ask_record_is_not_on_the_board(flow_repo):
    run = ask_record(flow_repo, finished=False)  # a live one: the views that show open runs would list it
    repo, cfg = flow_repo.root, flow_repo.cfg
    seen = {
        "board": views.board(repo, cfg),
        "agents": views.agents_view(repo, cfg),
        "inbox": hitl.inbox_items(repo),
        "next": repr(module_queue.next_step(cfg, repo)),
    }
    for name, view in seen.items():
        assert run.id not in json.dumps(view, default=str), name


def test_an_ask_record_reaches_no_signal(flow_repo):
    run = ask_record(flow_repo)
    assert run.id not in [r.id for r, _events in _finished(flow_repo.root, None)]
    assert scorecard._select(flow_repo.root, None, None, None) == []
    assert lessons._run_facts(run.events.read(), datetime.now(UTC), ()) is None


def test_graph_runs_skips_an_ask_record(flow_repo):
    run = ask_record(flow_repo)
    assert graph_runs.run_graph(run.id, run.events.read(), touched=[], item_docs=[]) == ([], [], [])


@pytest.mark.parametrize("argv", [["resume", "{id}"], ["retry", "{id}"], ["answer", "{id}", "--set", "q1=A"]])
def test_an_ask_record_is_never_resumed(flow_repo, capsys, argv):
    flow_repo.install_pack()
    run = ask_record(flow_repo, finished=False)
    before = len(run.events.read())
    code = main(["-C", str(flow_repo.root), *[a.format(id=run.id) for a in argv]])
    out = capsys.readouterr().out.strip()
    assert code != 0
    assert len(out.splitlines()) == 1 and out.startswith("error:")
    assert len(run.events.read()) == before
    if argv[0] != "answer":  # an answer finds nothing waiting on a record that never waits
        assert "an ask is never resumed: run agentflow ask again" in out


# --------------------------------------------------------------------------- refusals

QUESTION = "Which commands refuse to run inside an agentflow run?"
BAD_QUESTION = "the question is empty, too long or holds control characters"


@pytest.fixture
def claude_on_path(tmp_path, monkeypatch) -> None:
    """A logged-in `claude` first on PATH: the `doctor` probe runs `claude auth status`, which exits 0. The two
    in-a-run variables are cleared, so the suite gives the same result whether or not it runs inside a run."""
    for name in ("AGENTFLOW_RUN", graph_pin.ENV):
        monkeypatch.delenv(name, raising=False)
    bins = tmp_path / "askbin"
    bins.mkdir()
    program = bins / "claude"
    program.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bins}{os.pathsep}{os.environ['PATH']}")


def ready(flow_repo, claude_on_path, *, graph: bool = True, index: bool = True, governor: str = "off", edit=None):
    """The `python` pack with `claude` a bare command on PATH, the graph on (and built) unless told otherwise,
    installed in the checkout so `agentflow -C` finds it."""
    patch = {"agents": {"claude": {"command": ["claude"]}}, "usage": {"governor": governor},
             "graph": {"enabled": graph}}
    cfg = flow_repo.configure(patch, edit=edit)
    flow_repo.install_pack()
    if graph and index:
        graph_build.build(flow_repo.root, cfg, download=False)
    return cfg


def lock_is_free(flow_repo) -> bool:
    path = runs_root(flow_repo.root) / "ask.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        fcntl.flock(handle, fcntl.LOCK_UN)
        return True


def run_dirs(flow_repo) -> list[str]:
    root = runs_root(flow_repo.root)
    return sorted(p.name for p in root.iterdir() if p.is_dir()) if root.is_dir() else []


def refused(flow_repo, capsys, question: str = QUESTION) -> str:
    """Run `agentflow ask`, assert it refused with exit 2, stderr one line, no new run directory and no agent call;
    return that line."""
    before = run_dirs(flow_repo)
    code = main(["-C", str(flow_repo.root), "ask", question])
    captured = capsys.readouterr()
    assert code == 2 and captured.out == ""
    lines = captured.err.splitlines()
    assert len(lines) == 1, lines
    assert run_dirs(flow_repo) == before
    assert flow_repo.calls() == []
    assert lock_is_free(flow_repo)
    return lines[0]


@pytest.mark.parametrize("name", ["AGENTFLOW_RUN", graph_pin.ENV])
@pytest.mark.parametrize("value", ["a-value", ""])
def test_refused_inside_a_run(flow_repo, claude_on_path, capsys, monkeypatch, name, value):
    ready(flow_repo, claude_on_path)
    monkeypatch.setenv(name, value)
    assert refused(flow_repo, capsys) == "ask is refused inside an agentflow run"


def test_refused_with_the_graph_off(flow_repo, claude_on_path, capsys):
    ready(flow_repo, claude_on_path, graph=False)
    assert refused(flow_repo, capsys) == "the knowledge graph is off (graph.enabled)"


def test_refused_with_no_index(flow_repo, claude_on_path, capsys):
    ready(flow_repo, claude_on_path, index=False)
    assert refused(flow_repo, capsys) == "no index yet: run agentflow graph build"


@pytest.mark.parametrize("question", ["", "x" * 2001, "a\x1bb", "   "])
def test_refused_bad_question(flow_repo, claude_on_path, capsys, question):
    ready(flow_repo, claude_on_path)
    assert refused(flow_repo, capsys, question) == BAD_QUESTION


def test_a_question_with_a_newline_is_not_refused_as_bad(flow_repo, claude_on_path, capsys):
    ready(flow_repo, claude_on_path)
    main(["-C", str(flow_repo.root), "ask", "first line\nsecond line"])
    assert BAD_QUESTION not in capsys.readouterr().err


def test_refused_without_the_claude_agent_in_the_config(flow_repo, claude_on_path, capsys, monkeypatch):
    cfg = ready(flow_repo, claude_on_path)
    without = dataclasses.replace(cfg, agents={k: v for k, v in cfg.agents.items() if k != "claude"})
    monkeypatch.setattr("agentflow.flow._load_cfg", lambda args: without)
    assert refused(flow_repo, capsys).startswith("ask needs the Claude agent: ")


def test_refused_when_the_claude_command_is_not_on_path(flow_repo, claude_on_path, capsys):
    cfg = ready(flow_repo, claude_on_path)
    cfg = flow_repo.configure({"agents": {"claude": {"command": ["nosuchagent-cli"]}}, "graph": {"enabled": True}})
    flow_repo.install_pack()
    assert cfg.agents["claude"].command == ["nosuchagent-cli"]
    line = refused(flow_repo, capsys)
    assert line.startswith("ask needs the Claude agent: ") and "nosuchagent-cli" in line


def test_refused_when_review_is_not_a_read_only_role(flow_repo, claude_on_path, capsys):
    def no_read_only(data: dict) -> None:
        data["agents"]["claude"]["read_only_roles"] = []

    ready(flow_repo, claude_on_path, edit=no_read_only)
    line = refused(flow_repo, capsys)
    assert line == "ask needs the Claude agent: review is not a read-only role"


def test_refused_by_a_held_governor(flow_repo, claude_on_path, capsys):
    ready(flow_repo, claude_on_path, governor="on")
    prime(1.0)
    assert refused(flow_repo, capsys).startswith("usage governor: ")


def test_governor_observe_does_not_refuse(flow_repo, claude_on_path, capsys):
    ready(flow_repo, claude_on_path, governor="observe")
    prime(1.0)
    main(["-C", str(flow_repo.root), "ask", QUESTION])
    assert "usage governor:" not in capsys.readouterr().err


def test_a_second_ask_is_refused(flow_repo, claude_on_path, capsys):
    ready(flow_repo, claude_on_path)
    path = runs_root(flow_repo.root) / "ask.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        before = run_dirs(flow_repo)
        code = main(["-C", str(flow_repo.root), "ask", QUESTION])
        captured = capsys.readouterr()
        assert code == 2 and captured.err.splitlines() == ["another ask is running"]
        assert run_dirs(flow_repo) == before and flow_repo.calls() == []
    assert lock_is_free(flow_repo)
