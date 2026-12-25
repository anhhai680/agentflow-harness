"""Every command that continues a run offers a person's commits before it acts, and the dashboard refuses them."""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
import threading

import pytest

from agentflow import constraint
from agentflow.dashboard import make_server
from agentflow.flow import main
from agentflow.run_control import pause
from conftest import run_git
from test_accept import accepted_events, approve_cli, attach, blocked, forbid_lock, live_runner
from test_accept_event import hand
from test_constraint import OVERRIDE, TRAILER
from test_dashboard import TOKEN, Dash
from test_hardening import DONE, KEY, make_step, run_step

FIVE = ("answer", "approve", "reject", "resume", "retry")
OWN_EVENTS = {"answer": {"hitl_answered"}, "approve": {"hitl_approved"}, "reject": {"phase_rejected"},
              "retry": {"hitl_approved", "step_retry"}}
PROMPT = "Accept these commits as yours? [y/N] "
MARK = "(an agent may have made this)"
QUESTION = {"result": {"status": "needs_human", "summary": "which one", "questions": [
    {"id": "q1", "question": "A or B?", "kind": "other",
     "options": [{"key": "A", "label": "a", "recommended": True}, {"key": "B", "label": "b"}]}]}}


@pytest.fixture(autouse=True)
def _a_persons_terminal(monkeypatch):
    """These tests are a person's terminal, even when an agent session runs the suite."""
    monkeypatch.delenv("AGENTFLOW_STEP", raising=False)
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)


def terminal(monkeypatch, *replies: str, tty: bool = True) -> list[str]:
    """Stand in for stdin, answering each prompt with the next reply; returns the prompts asked. A prompt with no
    reply left fails the test."""
    asked: list[str] = []
    left = list(replies)

    class Stdin:
        def isatty(self) -> bool:
            return tty

    def reply(prompt: str = "") -> str:
        asked.append(prompt)
        assert left, f"unexpected prompt: {prompt}"
        return left.pop(0)

    monkeypatch.setattr(sys, "stdin", Stdin())
    monkeypatch.setattr("builtins.input", reply)
    return asked


def stub_advance(monkeypatch) -> list[list[str]]:
    """Replace the runner's loop; returns the event types in the log each time it was entered."""
    seen: list[list[str]] = []

    def advance(run, cfg, opts) -> str:
        seen.append([e["type"] for e in run.events.read()])
        return "ready"

    monkeypatch.setattr("agentflow.pipeline.advance", advance)
    return seen


def waiting_for(flow_repo, action: str):
    """A run that `action` can act on, with no commit of a person's yet: `(run, the action's own arguments)`."""
    if action in ("approve", "retry"):
        return blocked(flow_repo), [KEY, "--no-continue"]
    run = flow_repo.new_run()
    attach(flow_repo, run, flow_repo.root)
    if action == "answer":
        flow_repo.script({KEY: [QUESTION, {"result": DONE}]})
        assert run_step(flow_repo) == "stopped"
        return run, ["--set", "q1=A", "--no-continue"]
    if action == "reject":
        run.emit("phase_started", phase="build")
        run.emit("phase_approval_raised", phase="build", round=0, summary="Phase build is done")
        return run, ["build", "--note", "again, please", "--no-continue"]
    pause(run, "me")
    return run, []


def command(flow_repo, run, action: str, rest: list[str]) -> list[str]:
    return [action, run.id, *rest, "--by", "me", "--config", str(flow_repo.cfg.path)]


def events(run) -> list[dict]:
    return run.events.read()


def offered_command(out: str) -> list[str]:
    """The arguments of the accept command the output prints."""
    (line,) = [line for line in out.splitlines() if line.startswith("Nothing was changed. To accept them: ")]
    words = shlex.split(line.removeprefix("Nothing was changed. To accept them: "))
    assert words[0] == "agentflow"
    return words[1:]


def dead_runner(run) -> None:
    """Leave the lock a killed runner leaves."""
    gone = subprocess.Popen([sys.executable, "-c", ""])
    gone.wait()
    (run.dir / "runner.lock").write_text(str(gone.pid), encoding="utf-8")


# --------------------------------------------------------------------------- the offer


@pytest.mark.parametrize("action", FIVE)
def test_each_command_offers_before_it_acts(flow_repo, monkeypatch, capsys, action):
    run, rest = waiting_for(flow_repo, action)
    sha = hand(flow_repo.root, {"fix.txt": "by hand\n"})
    advanced = stub_advance(monkeypatch)
    asked = terminal(monkeypatch, "y")
    before = len(events(run))
    assert main(command(flow_repo, run, action, rest)) == 0
    assert asked == [PROMPT]
    out = capsys.readouterr().out
    assert f"{sha[:12]} Test: hand fix" in out and "fix.txt" in out
    after = [e["type"] for e in events(run)][before:]
    assert after[0] == "commits_accepted"
    if action == "resume":
        ((*seen,),) = advanced
        assert "commits_accepted" in seen and "step_started" not in seen[before:]
    else:
        assert OWN_EVENTS[action] <= set(after[1:])


@pytest.mark.parametrize("action", FIVE)
def test_declining_changes_no_event_and_exits_1(flow_repo, monkeypatch, capsys, action):
    run, rest = waiting_for(flow_repo, action)
    recorded = flow_repo.head()
    sha = hand(flow_repo.root, {"fix.txt": "by hand\n"})
    advanced = stub_advance(monkeypatch)
    terminal(monkeypatch, "")  # the default is No
    before = events(run)
    argv = command(flow_repo, run, action, rest)
    assert main(argv) == 1
    assert events(run) == before and advanced == []
    out = capsys.readouterr().out
    assert (f"To take them out instead, put the branch back to {recorded} yourself, then run the command again."
            in out)
    printed = offered_command(out)
    assert printed[:2] == [action, run.id] and printed[-2:] == ["--accept-commits", sha]
    assert main(printed) == 0  # the command printed is the one that works
    assert [e["commits"] for e in accepted_events(run)] == [[sha]]


def test_a_buried_commit_says_it_must_be_reverted(flow_repo, spec_run, monkeypatch, capsys):
    run = spec_run.run
    hand(spec_run.worktree, {"fix.txt": "by hand\n"})
    spec_run.commit("build/build/task-2/implement", write={"work.txt": "the runner's\n"})
    pause(run, "me")
    terminal(monkeypatch, "n")
    assert main(command(flow_repo, run, "resume", [])) == 1
    out = capsys.readouterr().out
    assert ("They sit under the runner's own commits, so taking them out means reverting them yourself." in out
            and "put the branch back" not in out)


def test_a_fetched_target_is_named(flow_repo, spec_run, monkeypatch, capsys, tmp_path):
    from conftest import land_on_origin

    run, wt = spec_run.run, spec_run.worktree
    land_on_origin(flow_repo, tmp_path, {"theirs.txt": "from the target\n"}, fetch=False)
    run_git(wt, "fetch", "-q", "origin")
    run_git(wt, "merge", "-q", "--no-ff", "-m", "merge by hand", "origin/next")
    tip = run_git(wt, "rev-parse", "origin/next").strip()
    pause(run, "me")
    terminal(monkeypatch, "n")
    assert main(command(flow_repo, run, "resume", [])) == 1
    assert f"From origin/next: up to {tip[:12]}" in capsys.readouterr().out


@pytest.mark.parametrize("flags", [[], ["--detach"]])
def test_no_terminal_never_prompts(flow_repo, monkeypatch, capsys, flags):
    run = blocked(flow_repo)
    sha = hand(flow_repo.root, {"fix.txt": "by hand\n"})
    spawned: list = []
    monkeypatch.setattr("agentflow.run_control.spawn_resume", lambda *a, **k: spawned.append(a))
    asked = terminal(monkeypatch, tty=False)
    before = events(run)
    assert main(command(flow_repo, run, "approve", [KEY, *flags])) == 1
    assert asked == [] and spawned == [] and events(run) == before
    assert offered_command(capsys.readouterr().out)[-2:] == ["--accept-commits", sha]


def test_an_unasked_forbidden_file_is_asked_about_by_name(flow_repo, monkeypatch, capsys):
    forbid_lock(flow_repo)
    run = blocked(flow_repo)
    sha = hand(flow_repo.root, {"LOCK.md": "changed\n"})
    second = "No stop asked for a change to LOCK.md, which agents may not touch. Did you make it? [y/N] "
    asked = terminal(monkeypatch, "y", "n")
    before = events(run)
    assert main(command(flow_repo, run, "approve", [KEY, "--no-continue"])) == 1
    assert asked == [PROMPT, second] and events(run) == before
    capsys.readouterr()
    assert approve_cli(flow_repo, run, "--accept-commits", sha) == 1
    assert "--accept-forbidden LOCK.md" in capsys.readouterr().out and events(run) == before
    terminal(monkeypatch, "y", "y")
    assert main(command(flow_repo, run, "approve", [KEY, "--no-continue"])) == 0
    assert [e["forbidden"] for e in accepted_events(run)] == [["LOCK.md"]]


def test_the_list_is_escaped(flow_repo, monkeypatch, capsys):
    run = blocked(flow_repo)
    hand(flow_repo.root, {"two\nlines.txt": "by hand\n"}, "\x1b[2Jhi")
    terminal(monkeypatch, "n")
    assert main(command(flow_repo, run, "approve", [KEY, "--no-continue"])) == 1
    out = capsys.readouterr().out
    assert "\\x1b[2Jhi" in out and "two\\nlines.txt" in out
    assert "\x1b" not in out and "two\nlines" not in out


def test_a_commit_made_during_a_session_is_marked(flow_repo, monkeypatch, capsys):
    run = blocked(flow_repo)
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2001-01-01T00:00:00Z")
    hand(flow_repo.root, {"a.txt": "a\n"}, "long before")
    monkeypatch.delenv("GIT_COMMITTER_DATE")
    run.emit("agent_started", step=KEY, session_id="s9", pid=999999, agent="claude")
    hand(flow_repo.root, {"b.txt": "b\n"}, "during the session")
    run.emit("agent_exited", session_id="s9", exit_code=0)
    terminal(monkeypatch, "n")
    assert main(command(flow_repo, run, "approve", [KEY, "--no-continue"])) == 1
    lines = capsys.readouterr().out.splitlines()
    (during,) = [line for line in lines if "during the session" in line]
    (before,) = [line for line in lines if "long before" in line]
    assert during.endswith(MARK) and MARK not in before


# --------------------------------------------------------------------------- when nothing is offered


@pytest.mark.parametrize("runner", ["live", "stalled"])
def test_a_live_or_stalled_run_is_not_offered(flow_repo, monkeypatch, runner):
    run = blocked(flow_repo)
    hand(flow_repo.root, {"fix.txt": "by hand\n"})
    asked = terminal(monkeypatch)
    argv = command(flow_repo, run, "approve", [KEY, "--no-continue"])
    if runner == "live":
        with live_runner(run):
            assert main(argv) == 0
    else:
        dead_runner(run)
        assert main(argv) == 0
    assert asked == [] and accepted_events(run) == []
    assert [e["key"] for e in events(run) if e["type"] == "hitl_approved"] == [KEY]


def test_a_killed_override_commit_still_recovers(flow_repo, monkeypatch):
    floor = {"run": f"git log --format=%B | grep -q '^{TRAILER}:'"}
    flow_repo.configure({"gates": {"floor": floor}, **OVERRIDE})
    step = make_step(commit=True, message="work", gates=["floor"])
    run = flow_repo.new_run()
    attach(flow_repo, run, flow_repo.root)
    flow_repo.script({KEY: [{"result": DONE}] * 6})
    assert run_step(flow_repo, step) == "stopped"
    assert approve_cli(flow_repo, run, "--constraint") == 0
    real = run.emit

    def die(etype, *args, **kwargs):
        if etype == "constraint_approved":
            raise KeyboardInterrupt  # the runner killed between the commit and its event
        return real(etype, *args, **kwargs)

    monkeypatch.setattr(run, "emit", die)
    with pytest.raises(KeyboardInterrupt):
        constraint.write(flow_repo.cfg, run, flow_repo.root)
    monkeypatch.setattr(run, "emit", real)
    written = flow_repo.head()
    dead_runner(run)
    asked = terminal(monkeypatch)

    def advance(resumed, cfg, opts) -> str:
        assert constraint.write(cfg, resumed, flow_repo.root) is True  # what the runner does before a step
        return "ready"

    monkeypatch.setattr("agentflow.pipeline.advance", advance)
    assert main(command(flow_repo, run, "resume", [])) == 0
    assert asked == [] and accepted_events(run) == []
    assert [e["sha"] for e in events(run) if e["type"] == "constraint_approved"] == [written]


def test_a_run_with_nothing_to_accept_loads_no_config(flow_repo):
    run = blocked(flow_repo)
    flow_repo.cfg.path.write_text("{ not yaml", encoding="utf-8")
    assert main(["approve", run.id, KEY, "--no-continue"]) == 0
    assert [e["key"] for e in events(run) if e["type"] == "hitl_approved"] == [KEY]


# --------------------------------------------------------------------------- the dashboard


@pytest.fixture
def server(flow_repo, monkeypatch):
    """A dashboard over the flow repository that records each runner it would start."""
    served = make_server(flow_repo.root, flow_repo.cfg, "127.0.0.1", 0, TOKEN)
    spawned: list = []
    monkeypatch.setattr(served, "spawn", spawned.append)
    thread = threading.Thread(target=served.serve_forever, daemon=True)
    thread.start()
    yield Dash(served, served.server_address[1], flow_repo, spawned)
    served.close()
    thread.join(timeout=5)


@pytest.mark.parametrize(("action", "body", "verb", "after"), [
    ("approve", {}, "approve", KEY),
    ("reject", {"note": "again"}, "reject", f"{KEY} --note"),
    ("answer", {"answers": {"q1": "A"}}, "answer", "--accept-commits"),
    ("resume", {}, "resume", "--accept-commits"),
    ("done", {}, "resume", "--mark-done"),
    ("retry", {}, "retry", "--accept-commits"),
])
def test_the_dashboard_refuses_with_the_command(flow_repo, server, action, body, verb, after):
    run = blocked(flow_repo)
    sha = hand(flow_repo.root, {"fix.txt": "by hand\n"})
    before = events(run)
    status, _, raw = server.post(f"/api/runs/{run.id}/{action}", body)
    error = json.loads(raw)["error"]
    assert status == 409
    assert f"agentflow {verb} {run.id} {after}" in error and f"--accept-commits {sha}" in error
    assert events(run) == before and server.spawned == []
    assert server.post(f"/api/runs/{run.id}/pause")[0] == 200
    assert server.post(f"/api/runs/{run.id}/cancel")[0] == 200


def test_the_dashboard_never_fills_in_a_forbidden_file(flow_repo, server, capsys):
    forbid_lock(flow_repo)
    run = blocked(flow_repo)
    sha = hand(flow_repo.root, {"LOCK.md": "changed\n"})
    before = events(run)
    status, _, raw = server.post(f"/api/runs/{run.id}/approve", {})
    error = json.loads(raw)["error"]
    assert status == 409
    assert f"--accept-commits {sha}" in error and "--accept-forbidden" not in error
    pasted = shlex.split(error.split("Run this in a terminal: ", 1)[1])[1:]
    capsys.readouterr()
    assert main([*pasted, "--by", "me", "--no-continue", "--config", str(flow_repo.cfg.path)]) == 1
    assert "LOCK.md" in capsys.readouterr().out and events(run) == before


# --------------------------------------------------------------------------- the flag


def test_the_flag_prints_what_it_accepts(flow_repo, monkeypatch, capsys):
    run = blocked(flow_repo)
    sha = hand(flow_repo.root, {"fix.txt": "by hand\n"})
    asked = terminal(monkeypatch, tty=False)
    capsys.readouterr()
    assert approve_cli(flow_repo, run, "--accept-commits", sha) == 0
    out = capsys.readouterr().out
    assert f"{sha[:12]} Test: hand fix" in out and "fix.txt" in out and asked == []


def test_a_refused_flag_still_prints_the_list(flow_repo, capsys):
    forbid_lock(flow_repo)
    run = blocked(flow_repo)
    sha = hand(flow_repo.root, {"LOCK.md": "changed\n"})
    before = events(run)
    capsys.readouterr()
    assert approve_cli(flow_repo, run, "--accept-commits", sha) == 1
    out = capsys.readouterr().out
    assert f"{sha[:12]} Test: hand fix" in out and "--accept-forbidden LOCK.md" in out
    assert events(run) == before


def test_the_prompt_prints_the_list_once(flow_repo, monkeypatch, capsys):
    run = blocked(flow_repo)
    sha = hand(flow_repo.root, {"fix.txt": "by hand\n"})
    terminal(monkeypatch, "y")
    assert main(command(flow_repo, run, "approve", [KEY, "--no-continue"])) == 0
    assert capsys.readouterr().out.count(f"{sha[:12]} Test: hand fix") == 1
