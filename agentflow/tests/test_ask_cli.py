"""`agentflow ask`: the ask record is an engine pipeline that nothing lists, counts or resumes."""
from __future__ import annotations

import dataclasses
import fcntl
import json
import os
import signal
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import prime

from agentflow import (
    agents,
    ask_run,
    ask,
    governor,
    graph_build,
    graph_pin,
    graph_runs,
    graph_store,
    hitl,
    lanes,
    lessons,
    module_queue,
    pack,
    platform_compat,
    scorecard,
    state,
    views,
    workspace,
)
from agentflow.config import ASK_PIPELINE, load_config
from agentflow.config_validate import validate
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
def claude_on_path(tmp_path, monkeypatch, fake) -> None:
    """A logged-in `claude` first on PATH: the `doctor` probe runs `claude auth status`, which exits 0, and any other
    call is the scripted fake agent. The two in-a-run variables are cleared, so the suite gives the same result
    whether or not it runs inside a run."""
    for name in ("AGENTFLOW_RUN", graph_pin.ENV):
        monkeypatch.delenv(name, raising=False)
    bins = tmp_path / "askbin"
    bins.mkdir()
    program = bins / "claude"
    python, script = fake.command
    program.write_text(f'#!/bin/sh\nif [ "$1" = "auth" ]; then exit 0; fi\nexec "{python}" "{script}" "$@"\n',
                       encoding="utf-8")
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


# --------------------------------------------------------------------------- the session

KEY = "ask/ask"
GOOD = "Function a returns one."
BAD = "A function that is not there."


def git(root, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


def code_repo(flow_repo, claude_on_path, **kwargs):
    """`pkg/a.py` committed on the base branch (`next`), then the pack set up and the index built."""
    (flow_repo.root / "pkg").mkdir()
    (flow_repo.root / "pkg" / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    git(flow_repo.root, "add", "pkg/a.py")
    git(flow_repo.root, "commit", "-q", "-m", "add pkg")
    git(flow_repo.root, "push", "-q", "origin", "next", "next:main")
    return ready(flow_repo, claude_on_path, **kwargs)


def store_path(flow_repo):
    return graph_store.path_for(pack.state_dir(flow_repo.root))


def function_id(flow_repo) -> str:
    conn = graph_store.open_read(store_path(flow_repo), checkout=pack.checkout_root(flow_repo.root))
    try:
        rows = conn.execute("SELECT id FROM nodes WHERE path = 'pkg/a.py' AND name = 'a' AND kind != 'file'").fetchall()
    finally:
        conn.close()
    assert rows, "no function node for pkg/a.py"
    return rows[0][0]


def claims_result(*claims: tuple[str, list[str]]) -> dict:
    return {"result": {"status": "done", "summary": "answered",
                       "signals": {"claims": [{"text": t, "cites": c} for t, c in claims]}}}


def ask_cmd(flow_repo, capsys, question: str = QUESTION, *extra: str) -> tuple[int, str, str]:
    code = main(["-C", str(flow_repo.root), "ask", *extra, question])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def the_record(flow_repo) -> Run:
    runs = list_runs(flow_repo.root, asks=True)
    assert len(runs) == 1
    return find_run(flow_repo.root, runs[0].id)


def test_one_bad_citation_keeps_the_good_claim(flow_repo, claude_on_path, capsys):
    code_repo(flow_repo, claude_on_path)
    flow_repo.script({KEY: [claims_result((GOOD, [function_id(flow_repo)]), (BAD, ["pkg:function:missing"]))]})
    code, out, _err = ask_cmd(flow_repo, capsys)
    assert code == 0
    assert ask.HEADING in out and GOOD in out and "pkg/a.py:1" in out
    assert "dropped: 1 claim (unknown_node)" in out and BAD not in out
    record = the_record(flow_repo)
    assert record.state["status"] == "done"
    assert graph_pin.snapshot_path(record) is None and lock_is_free(flow_repo)


def test_only_bad_citations_is_not_found(flow_repo, claude_on_path, capsys):
    code_repo(flow_repo, claude_on_path)
    flow_repo.script({KEY: [claims_result((BAD, ["pkg:function:missing"]))]})
    code, out, _err = ask_cmd(flow_repo, capsys)
    assert code == 0 and out.splitlines()[0] == ask.NOT_FOUND and BAD not in out


@pytest.mark.parametrize("act", [{"result_raw": "{"}, {"result_raw": "x" * (workspace.RESULT_LIMIT + 1)},
                                 {"result": {"status": "done", "summary": "s", "signals": []}}])
def test_garbled_result_is_not_found(flow_repo, claude_on_path, capsys, act):
    code_repo(flow_repo, claude_on_path)
    flow_repo.script({KEY: [act, act]})  # the reminder turn gets the same
    code, out, _err = ask_cmd(flow_repo, capsys)
    assert code == 0 and out.splitlines()[0] == ask.NOT_FOUND


def test_needs_human_is_not_found(flow_repo, claude_on_path, capsys):
    code_repo(flow_repo, claude_on_path)
    flow_repo.script({KEY: [{"result": {"status": "needs_human", "summary": "?", "questions": [
        {"id": "q1", "question": "which?", "options": [{"key": "A", "label": "a", "recommended": True}],
         "kind": "ambiguity"}]}}]})
    code, out, _err = ask_cmd(flow_repo, capsys)
    assert code == 0 and out.splitlines()[0] == ask.NOT_FOUND


def test_an_edit_stops_as_read_only_edit(flow_repo, claude_on_path, capsys):
    code_repo(flow_repo, claude_on_path)
    flow_repo.script({KEY: [{"write": {"pkg/b.py": "x = 1\n"}, **claims_result((GOOD, ["any"]))}]})
    code, out, _err = ask_cmd(flow_repo, capsys)
    assert code == 1 and ask.HEADING not in out and out.strip().splitlines()[-1].startswith("cost: $")
    events = the_record(flow_repo).events.read()
    assert events[-2]["type"] == "guard_violation" and events[-2]["kind"] == "read_only_edit"
    assert events[-1]["type"] in ("run_failed", "run_cancelled")
    assert not (flow_repo.root / "pkg" / "b.py").exists()


def test_a_stopped_ask_sends_no_notification(flow_repo, claude_on_path, capsys, monkeypatch):
    def a_notifier(data: dict) -> None:
        data.setdefault("hitl", {})["notify"] = [{"type": "terminal_bell"}]

    code_repo(flow_repo, claude_on_path, edit=a_notifier)
    sent: list = []
    monkeypatch.setattr(hitl, "notify", lambda cfg, *a, **k: sent.extend(cfg.hitl.get("notify") or []))
    flow_repo.script({KEY: [{"result": {"status": "blocked", "summary": "cannot"}}]})
    code, _out, _err = ask_cmd(flow_repo, capsys)
    assert code == 1 and sent == []
    record = the_record(flow_repo)
    assert record.state["status"] == "failed"
    assert record.id not in json.dumps(hitl.inbox_items(flow_repo.root), default=str)


@pytest.mark.parametrize("mode", ["observe", "on"])
def test_the_cost_reaches_the_governor_window(flow_repo, claude_on_path, capsys, mode):
    cfg = code_repo(flow_repo, claude_on_path, governor=mode)
    flow_repo.script({KEY: [{"windows": {"five_hour": 0.1}, "resets_at": int(time.time()) + 3600, "cost": 0.12, **claims_result()}]})
    code, out, _err = ask_cmd(flow_repo, capsys)
    assert code == 0 and out.strip().splitlines()[-1].startswith("cost: $0.12 · ")
    windows = governor.WindowFile().read()["windows"][governor.account_of(cfg)]
    assert "five_hour" in windows


def test_the_question_is_never_in_an_event(flow_repo, claude_on_path, capsys):
    code_repo(flow_repo, claude_on_path)
    question = "where is MARKER-7c1f-unique handled?"
    flow_repo.script({KEY: [claims_result()]})
    ask_cmd(flow_repo, capsys, question)
    record = the_record(flow_repo)
    assert "MARKER-7c1f-unique" not in record.events.path.read_text(encoding="utf-8")
    started = next(e for e in record.events.read() if e["type"] == "ask_started")
    assert started["question_len"] == len(question) and started["question_sha"] == ask.question_sha(question)


def test_json_shape(flow_repo, claude_on_path, capsys):
    code_repo(flow_repo, claude_on_path)
    flow_repo.script({KEY: [claims_result((GOOD, [function_id(flow_repo)]))]})
    code, out, _err = ask_cmd(flow_repo, capsys, QUESTION, "--json")
    data = json.loads(out)
    assert code == 0
    assert set(data) == {"question_sha", "commit", "claims", "dropped", "found", "cost", "record"}
    record = the_record(flow_repo)
    assert data["record"] == record.id and data["found"] is True
    assert data["commit"] == git(flow_repo.root, "rev-parse", "next")


def test_the_session_reads_the_pinned_copy(flow_repo, claude_on_path, capsys, monkeypatch):
    cfg = code_repo(flow_repo, claude_on_path)
    fid = function_id(flow_repo)
    before = git(flow_repo.root, "rev-parse", "next")
    original = lanes.Executor.run_agent_step

    def rebuild_first(self, *args, **kwargs):
        (flow_repo.root / "pkg" / "a.py").write_text("x = 2\n", encoding="utf-8")
        git(flow_repo.root, "commit", "-q", "-am", "drop a")
        git(flow_repo.root, "push", "-q", "origin", "next:main")
        graph_build.build(flow_repo.root, cfg, download=False)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(lanes.Executor, "run_agent_step", rebuild_first)
    flow_repo.script({KEY: [claims_result((GOOD, [fid]))]})
    code, out, _err = ask_cmd(flow_repo, capsys, QUESTION, "--json")
    data = json.loads(out)
    assert code == 0 and [c["text"] for c in data["claims"]] == [GOOD] and data["commit"] == before
    record = the_record(flow_repo)
    call = flow_repo.calls()[0]
    assert call["env"]["AGENTFLOW_GRAPH_SNAPSHOT"] == str(runs_root(flow_repo.root) / record.id / "graph.sqlite")
    assert not (record.dir / "graph.sqlite").exists() and not (record.dir / "links.sqlite").exists()
    assert not Path(record.state["worktree"]).exists()


def test_the_session_is_read_only_with_graph_reads(flow_repo, claude_on_path, capsys):
    code_repo(flow_repo, claude_on_path)
    flow_repo.script({KEY: [claims_result()]})
    code, _out, _err = ask_cmd(flow_repo, capsys)
    assert code == 0
    argv = flow_repo.calls()[0]["argv"]
    assert argv.count("--strict-mcp-config") == 1 and "--mcp-config" not in argv
    allow = json.loads(argv[argv.index("--settings") + 1])["permissions"]["allow"]
    events = the_record(flow_repo).events.read()
    cmd = next(e for e in events if e["type"] == "graph_pinned")["cmd"]
    assert all(rule in allow for rule in agents.graph_allow(cmd))
    writes = [r for r in allow if r.startswith(("Edit(", "Write("))]
    assert writes and all(r.endswith(f"/{agents.READ_ONLY_WRITES}/**)") for r in writes)
    started = next(e for e in events if e["type"] == "agent_started")
    assert started.get("read_only") is True


def test_interrupt_cleans_up_and_frees_the_lock(flow_repo, claude_on_path, capsys, monkeypatch):
    code_repo(flow_repo, claude_on_path)
    original = lanes.Executor.run_agent_step

    def interrupted(self, *args, **kwargs):
        os.kill(os.getpid(), signal.SIGTERM)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(lanes.Executor, "run_agent_step", interrupted)
    code, _out, _err = ask_cmd(flow_repo, capsys)
    assert code == 1
    record = the_record(flow_repo)
    assert record.state["status"] == "cancelled"
    assert not (record.dir / "graph.sqlite").exists() and not Path(record.state["worktree"]).exists()
    assert lock_is_free(flow_repo)
    monkeypatch.setattr(lanes.Executor, "run_agent_step", original)
    flow_repo.script({KEY: [claims_result()]})
    code, out, _err = ask_cmd(flow_repo, capsys)
    assert code == 0 and out.splitlines()[0] == ask.NOT_FOUND


def test_the_ask_lock_is_the_seams_lock_and_is_released_through_it(flow_repo, monkeypatch):
    log = []
    real_lock, real_unlock = platform_compat.lock, platform_compat.unlock

    def lock(target, *, blocking=True):
        log.append(("lock", blocking))
        real_lock(target, blocking=blocking)

    def unlock(target):
        log.append(("unlock",))
        real_unlock(target)

    monkeypatch.setattr(platform_compat, "lock", lock)
    monkeypatch.setattr(platform_compat, "unlock", unlock)
    with ask_run._lock(flow_repo.root) as got:
        assert got is True and log == [("lock", False)]
    assert log == [("lock", False), ("unlock",)]


def test_an_ask_lock_the_seam_reports_busy_means_another_ask_is_running(flow_repo, monkeypatch):
    def busy(target, *, blocking=True):
        raise BlockingIOError

    monkeypatch.setattr(platform_compat, "lock", busy)
    with ask_run._lock(flow_repo.root) as got:
        assert got is False
