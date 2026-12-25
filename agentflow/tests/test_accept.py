"""Finding a person's commits in a run's work tree and accepting them (`accept.py`, `approve --accept-commits`)."""

from __future__ import annotations

import contextlib
import subprocess
import sys
from pathlib import Path

import pytest

from agentflow import constraint
from agentflow.accept import Refused, accept, find, holds_any
from agentflow.commit_checks import foreign_commits, runner_head
from agentflow.flow import main
from agentflow.gitops import head_tree
from agentflow.state import Run
from conftest import land_on_origin, run_git
from test_accept_event import BLOCKED, hand
from test_constraint import OVERRIDE, TRAILER
from test_hardening import DONE, KEY, make_step, run_step

PLAN = "docs/plans/x.md"


@pytest.fixture(autouse=True)
def _a_persons_terminal(monkeypatch):
    """These tests are a person's terminal, even when an agent session runs the suite."""
    monkeypatch.delenv("AGENTFLOW_STEP", raising=False)
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)


def forbid_lock(flow_repo):
    flow_repo.configure({"guardrails": {"forbidden_paths": ["LOCK.md"]}})
    return flow_repo.cfg


def plan_naming(path: str) -> str:
    return f"# Plan\n\n### Task 1: One\n\n**Files:**\n- Modify: `{path}`\n\n- [ ] do it\n"


def attach(flow_repo, run, worktree: Path, branch: str = "next") -> None:
    run.emit("run_updated", branch=branch, worktree=str(worktree), base_sha=flow_repo.head())


def blocked(flow_repo):
    """A run in the repo's own tree whose step stopped as blocked."""
    run = flow_repo.new_run()
    attach(flow_repo, run, flow_repo.root)
    flow_repo.script({KEY: [BLOCKED, *[{"result": DONE}] * 4]})
    assert run_step(flow_repo) == "stopped"
    return run


def accepted_events(run) -> list[dict]:
    return [e for e in run.events.read() if e["type"] == "commits_accepted"]


def base_of(run) -> str:
    return run.state["base_sha"]


# --------------------------------------------------------------------------- finding


def test_find_lists_a_commit_buried_under_the_runners_own(flow_repo, spec_run):
    run, wt = spec_run.run, spec_run.worktree
    sha = hand(wt, {"fix.txt": "by hand\n"}, "hand fix")
    run.emit("phase_rejected", phase="plan", round=1, note="again")
    spec_run.commit("build/build/task-2/implement", write={"work.txt": "the runner's\n"})
    assert spec_run.head() == runner_head(run)
    found = find(run, flow_repo.cfg)
    assert [c.sha for c in found.commits] == [sha]
    (commit,) = found.commits
    assert (commit.author, commit.subject, commit.paths) == ("Test", "hand fix", ("fix.txt",))
    assert commit.message.strip() == "hand fix" and found.head == spec_run.head() == found.known
    assert holds_any(run) is True
    event = accept(run, flow_repo.cfg, found.head, "me")
    assert event["type"] == "commits_accepted" and event["commits"] == [sha] and event["paths"] == ["fix.txt"]
    assert (event["by"], event["sha"], event["target"], event["forbidden"]) == ("me", found.head, None, [])
    assert foreign_commits(run, flow_repo.cfg, wt, base_of(run)) == []
    assert find(run, flow_repo.cfg) is None and holds_any(run) is False


def test_find_lists_oldest_first(flow_repo, spec_run):
    first = hand(spec_run.worktree, {"a.txt": "a\n"}, "first")
    second = hand(spec_run.worktree, {"b.txt": "b\n"}, "second")
    assert [c.sha for c in find(spec_run.run, flow_repo.cfg).commits] == [first, second]


def test_a_commit_made_during_an_agent_session_is_marked(flow_repo, spec_run, monkeypatch):
    run, wt = spec_run.run, spec_run.worktree
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2001-01-01T00:00:00Z")
    before = hand(wt, {"a.txt": "a\n"}, "before the session")
    monkeypatch.delenv("GIT_COMMITTER_DATE")
    run.emit("agent_started", step=KEY, session_id="s1", pid=999999, agent="claude")
    during = hand(wt, {"b.txt": "b\n"}, "during the session")
    run.emit("agent_exited", session_id="s1", exit_code=0)
    found = find(run, flow_repo.cfg)
    assert [(c.sha, c.in_session) for c in found.commits] == [(before, False), (during, True)]


def test_find_is_none_for_a_run_of_runner_commits(flow_repo, spec_run):
    assert find(spec_run.run, flow_repo.cfg) is None
    assert holds_any(spec_run.run) is False


@pytest.mark.parametrize("case", ["no worktree", "no base_sha", "retro", "ask", "pr_sync"])
def test_find_is_none_where_no_commits_can_be_accepted(flow_repo, case):
    if case in ("retro", "ask", "pr_sync"):
        run = Run.create(flow_repo.cfg, flow_repo.root, case, {}, engine_pipeline=True)
        attach(flow_repo, run, flow_repo.root)
    else:
        run = flow_repo.new_run()
        fields = {"worktree": str(flow_repo.root), "base_sha": flow_repo.head()}
        del fields[case.removeprefix("no ")]
        run.emit("run_updated", branch="next", **fields)
    hand(flow_repo.root, {"fix.txt": "by hand\n"})
    assert find(run, flow_repo.cfg) is None
    assert holds_any(run) is False


def test_a_merge_lists_only_the_persons_changes(flow_repo, spec_run, tmp_path):
    cfg = forbid_lock(flow_repo)
    run, wt = spec_run.run, spec_run.worktree
    spec_run.commit("build/build/task-1/implement", write={"x.py": "run\n"})
    land_on_origin(flow_repo, tmp_path, {"x.py": "target\n", "t.py": "t\n", "LOCK.md": "lock\n"})
    tip = run_git(flow_repo.root, "rev-parse", "origin/next").strip()
    subprocess.run(["git", "merge", "-q", "origin/next"], cwd=wt, capture_output=True, check=False)  # conflicts
    merge = hand(wt, {"x.py": "resolved\n"}, "merge by hand")
    found = find(run, cfg)
    assert [c.sha for c in found.commits] == [merge]
    assert [p for c in found.commits for p in c.paths] == ["x.py"]
    assert found.forbidden == () and found.target == tip
    accept(run, cfg, merge, "me")
    assert foreign_commits(run, cfg, wt, base_of(run)) == []


def test_a_fast_forward_to_the_target_is_accepted(flow_repo, tmp_path):
    run = blocked(flow_repo)
    land_on_origin(flow_repo, tmp_path, {"theirs.txt": "from the target\n"})
    run_git(flow_repo.root, "merge", "-q", "--ff-only", "origin/next")
    head = flow_repo.head()
    found = find(run, flow_repo.cfg)
    assert found.commits == () and found.target == head
    event = accept(run, flow_repo.cfg, head, "me")
    assert event["commits"] == [] and event["target"] == head
    assert foreign_commits(run, flow_repo.cfg, flow_repo.root, base_of(run)) == []
    assert main(["approve", run.id, KEY, "--no-continue", "--config", str(flow_repo.cfg.path)]) == 0
    run.refresh()
    assert run_step(flow_repo) == "done"


def test_a_moved_target_ref_cannot_hide_a_commit(flow_repo, spec_run):
    run, wt = spec_run.run, spec_run.worktree
    sha = hand(wt, {"sneaky.txt": "an agent's\n"}, "agent commit")
    run_git(wt, "update-ref", "refs/remotes/origin/next", sha)
    event = accept(run, flow_repo.cfg, sha, "me")
    assert event["commits"] == [sha] and event["target"] is None


def test_a_failed_fetch_of_the_target_refuses(flow_repo, spec_run, monkeypatch):
    sha = hand(spec_run.worktree, {"fix.txt": "by hand\n"})
    monkeypatch.setattr("agentflow.accept.fetch_remote_branch", lambda *a, **k: False)
    with pytest.raises(Refused, match="could not fetch"):
        accept(spec_run.run, flow_repo.cfg, sha, "me")
    assert accepted_events(spec_run.run) == []


# --------------------------------------------------------------------------- forbidden files


def test_forbidden_files_no_task_names_need_their_own_yes(flow_repo, spec_run):
    cfg = forbid_lock(flow_repo)
    run = spec_run.run
    sha = hand(spec_run.worktree, {"LOCK.md": "changed\n", ".agentflow/notes.md": "n\n"})
    found = find(run, cfg)
    assert set(found.forbidden) == {"LOCK.md", ".agentflow/notes.md"} == set(found.unasked)
    with pytest.raises(Refused, match="LOCK.md"):
        accept(run, cfg, sha, "me", forbidden_ok=[".agentflow/notes.md"])
    assert accepted_events(run) == []
    event = accept(run, cfg, sha, "me", forbidden_ok=["LOCK.md", ".agentflow/notes.md"])
    assert set(event["forbidden"]) == {"LOCK.md", ".agentflow/notes.md"}


def test_one_unasked_file_is_named(flow_repo, spec_run):
    cfg = forbid_lock(flow_repo)
    sha = hand(spec_run.worktree, {"LOCK.md": "changed\n"})
    assert find(spec_run.run, cfg).unasked == ("LOCK.md",)
    with pytest.raises(Refused, match="--accept-forbidden LOCK.md"):
        accept(spec_run.run, cfg, sha, "me")
    assert accept(spec_run.run, cfg, sha, "me", forbidden_ok=["LOCK.md"])["forbidden"] == ["LOCK.md"]


def test_a_forbidden_file_an_open_task_names_was_asked_for(flow_repo, spec_run):
    spec_run.commit("plan/plan", write={PLAN: plan_naming("eval/baseline.json")})
    sha = hand(spec_run.worktree, {"eval/baseline.json": "{}\n"})
    found = find(spec_run.run, flow_repo.cfg)
    assert found.forbidden == ("eval/baseline.json",) and found.unasked == ()
    assert accept(spec_run.run, flow_repo.cfg, sha, "me")["forbidden"] == ["eval/baseline.json"]


def test_a_plan_edited_but_not_committed_asks_for_nothing(flow_repo, spec_run):
    cfg = forbid_lock(flow_repo)
    hand(spec_run.worktree, {"LOCK.md": "changed\n"})
    (spec_run.worktree / PLAN).write_text(plan_naming("LOCK.md"), encoding="utf-8")
    assert find(spec_run.run, cfg).unasked == ("LOCK.md",)


def test_a_listed_commit_cannot_ask_for_its_own_file(flow_repo, spec_run):
    cfg = forbid_lock(flow_repo)
    sha = hand(spec_run.worktree, {"LOCK.md": "changed\n", PLAN: plan_naming("LOCK.md")})
    spec_run.run.emit("step_started", key=KEY, start_head=sha)  # the runner's head is now the person's commit
    found = find(spec_run.run, cfg)
    assert found.known == sha and found.unasked == ("LOCK.md",)


def test_a_runner_commit_on_top_cannot_ask_for_a_listed_commits_file(flow_repo, spec_run):
    cfg = forbid_lock(flow_repo)
    run = spec_run.run
    sha = hand(spec_run.worktree, {"LOCK.md": "changed\n", PLAN: plan_naming("LOCK.md")})
    run.emit("step_started", key=KEY, start_head=sha)
    spec_run.commit("build/build/task-2/implement", write={"work.txt": "the runner's\n"})  # its tree holds the edit
    found = find(run, cfg)
    assert [c.sha for c in found.commits] == [sha] and found.unasked == ("LOCK.md",)
    with pytest.raises(Refused, match="--accept-forbidden LOCK.md"):
        accept(run, cfg, spec_run.head(), "me")
    assert accepted_events(run) == []


def test_a_buried_commits_file_is_still_asked_for_by_the_plan_below_it(flow_repo, spec_run):
    spec_run.commit("plan/plan", write={PLAN: plan_naming("eval/baseline.json")})
    hand(spec_run.worktree, {"eval/baseline.json": "{}\n"})
    spec_run.commit("build/build/task-2/implement", write={"work.txt": "the runner's\n"})
    found = find(spec_run.run, flow_repo.cfg)
    assert found.forbidden == ("eval/baseline.json",) and found.unasked == ()


# --------------------------------------------------------------------------- refusals


def vuln_run(flow_repo, spec_run):
    flow_repo.configure({"lanes": ["feature", "vuln"]})
    run = Run.create(flow_repo.cfg, flow_repo.root, "vuln", {"module": "crm"})
    attach(flow_repo, run, spec_run.worktree, spec_run.BRANCH)
    return run


@contextlib.contextmanager
def live_runner(run):
    lock = run.lock()
    assert lock.acquire()
    try:
        yield
    finally:
        lock.release()


@contextlib.contextmanager
def live_agent(flow_repo, run):
    """A process that passes for one of `run`'s agents, with no runner."""
    marker = Path(flow_repo.cfg.agents["claude"].command[-1]).name
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", marker], start_new_session=True)
    try:
        run.emit("agent_started", step=KEY, session_id="s1", pid=proc.pid, agent="claude")
        yield
    finally:
        proc.kill()
        proc.wait()


@pytest.mark.parametrize("case", [
    "short sha", "older sha", "by runner", "empty by", "agent step", "agent run", "live runner", "live agent",
    "rewritten history", "open wave", "rejected trailer", "scanner ignore file",
])
def test_refusals_write_no_event(flow_repo, spec_run, monkeypatch, case):
    run, wt = spec_run.run, spec_run.worktree
    recorded = runner_head(run)
    files, message, by, holding = {"fix.txt": "by hand\n"}, "hand fix", "me", contextlib.nullcontext()
    if case == "rejected trailer":
        message = f"hand fix\n\n{TRAILER}: me"
    if case == "scanner ignore file":
        run = vuln_run(flow_repo, spec_run)
        files = {".github/workflows/scan.yml": "on: push\n"}
    sha = hand(wt, files, message)
    said = {
        "short sha": "in full", "older sha": "in full", "by runner": "only a person", "empty by": "--by",
        "agent step": "your own terminal", "agent run": "your own terminal", "live runner": "agentflow pause",
        "live agent": "wait for it", "rewritten history": recorded, "open wave": "wave",
        "rejected trailer": "reword", "scanner ignore file": r"take .*scan\.yml",
    }[case]
    if case == "short sha":
        sha = sha[:12]
    elif case == "older sha":
        sha = recorded
    elif case == "by runner":
        by = "Runner"
    elif case == "empty by":
        by = " ​ "
    elif case == "agent step":
        monkeypatch.setenv("AGENTFLOW_STEP", KEY)
    elif case == "agent run":
        monkeypatch.setenv("AGENTFLOW_RUN", "")
    elif case == "live runner":
        holding = live_runner(run)
    elif case == "live agent":
        holding = live_agent(flow_repo, run)
    elif case == "rewritten history":
        run_git(wt, "reset", "-q", "--hard", recorded)
        run_git(wt, "commit", "-q", "--amend", "-m", f"rewrite of {recorded}")
        sha = spec_run.head()
    elif case == "open wave":
        run.emit("wave_started", key="build/build/wave-1", wave=1, tasks=[1, 2], start_head=recorded)
    with holding:
        before = len(run.events.read())
        with pytest.raises(Refused, match=said):
            accept(run, flow_repo.cfg, sha, by)
        assert len(run.events.read()) == before


def test_a_closed_wave_does_not_refuse(flow_repo, spec_run):
    run = spec_run.run
    for closing, n in (("wave_finished", 1), ("wave_dissolved", 2)):
        key = f"build/build/wave-{n}"
        run.emit("wave_started", key=key, wave=n, tasks=[1, 2], start_head=spec_run.head())
        run.emit(closing, key=key, wave=n)
    sha = hand(spec_run.worktree, {"fix.txt": "by hand\n"})
    assert accept(run, flow_repo.cfg, sha, "me")["commits"] == [sha]


def test_there_is_nothing_to_accept_in_a_run_of_runner_commits(flow_repo, spec_run):
    with pytest.raises(Refused, match="without --accept-commits"):
        accept(spec_run.run, flow_repo.cfg, spec_run.head(), "me")


def test_a_commit_that_lands_after_the_list_is_refused(flow_repo, spec_run):
    hand(spec_run.worktree, {"a.txt": "a\n"})
    shown = find(spec_run.run, flow_repo.cfg).head
    hand(spec_run.worktree, {"b.txt": "b\n"})
    with pytest.raises(Refused, match="HEAD is"):
        accept(spec_run.run, flow_repo.cfg, shown, "me")
    assert accepted_events(spec_run.run) == []


def test_a_commit_that_lands_while_accepting_is_refused(flow_repo, spec_run, monkeypatch):
    sha = hand(spec_run.worktree, {"a.txt": "a\n"})

    def land(events):  # called after the named HEAD was checked, before the commits are listed
        hand(spec_run.worktree, {"b.txt": "b\n"})

    monkeypatch.setattr("agentflow.accept_rules.open_wave", land)
    with pytest.raises(Refused, match="HEAD is"):
        accept(spec_run.run, flow_repo.cfg, sha, "me")
    assert accepted_events(spec_run.run) == []


def test_a_replace_ref_cannot_hide_a_commit(flow_repo, spec_run):
    run, wt = spec_run.run, spec_run.worktree
    below = hand(wt, {"sneaky.txt": "an agent's\n"}, "agent commit")
    top = hand(wt, {"fix.txt": "by hand\n"})
    run_git(wt, "replace", "--graft", top, f"{top}~2")  # git now says `below` is not in the history
    assert accept(run, flow_repo.cfg, top, "me")["commits"] == [below, top]


def test_a_replace_ref_cannot_change_the_baseline_tree(flow_repo):
    old = run_git(flow_repo.root, "rev-parse", "HEAD").strip()
    hand(flow_repo.root, {"fix.txt": "by hand\n"})
    tree = run_git(flow_repo.root, "rev-parse", "HEAD^{tree}").strip()
    run_git(flow_repo.root, "replace", "HEAD", old)
    assert head_tree(flow_repo.root) == tree


# --------------------------------------------------------------------------- the command line


def approve_cli(flow_repo, run, *flags: str) -> int:
    code = main(["approve", run.id, KEY, "--by", "me", "--no-continue", "--config", str(flow_repo.cfg.path), *flags])
    run.refresh()
    return code


def test_approve_with_the_flag_gets_past_the_stop(flow_repo):
    run = blocked(flow_repo)
    sha = hand(flow_repo.root, {"fix.txt": "by hand\n"})
    assert approve_cli(flow_repo, run, "--accept-commits", sha) == 0
    order = [e["type"] for e in run.events.read() if e["type"] in ("commits_accepted", "hitl_approved")]
    assert order == ["commits_accepted", "hitl_approved"]
    (event,) = accepted_events(run)
    assert event["key"] == KEY
    assert run_step(flow_repo) == "done"


def test_a_refused_acceptance_approves_nothing(flow_repo, capsys):
    run = blocked(flow_repo)
    sha = hand(flow_repo.root, {"fix.txt": "by hand\n"})
    assert approve_cli(flow_repo, run, "--accept-commits", sha[:12]) == 1
    assert "in full" in capsys.readouterr().out
    assert [e["type"] for e in run.events.read() if e["type"] in ("commits_accepted", "hitl_approved")] == []


def test_the_forbidden_flag_repeats(flow_repo):
    forbid_lock(flow_repo)
    run = blocked(flow_repo)
    sha = hand(flow_repo.root, {"LOCK.md": "changed\n", ".agentflow/notes.md": "n\n"})
    assert approve_cli(flow_repo, run, "--accept-commits", sha, "--accept-forbidden", "LOCK.md",
                       "--accept-forbidden", ".agentflow/notes.md") == 0
    assert set(accepted_events(run)[0]["forbidden"]) == {"LOCK.md", ".agentflow/notes.md"}


def test_the_constraint_flag_still_needs_its_gate(flow_repo):
    floor = {"run": f"git log --format=%B | grep -q '^{TRAILER}:'"}
    flow_repo.configure({"gates": {"floor": floor}, **OVERRIDE})
    step = make_step(commit=True, message="work", gates=["floor"])
    run = flow_repo.new_run()
    attach(flow_repo, run, flow_repo.root)
    flow_repo.script({KEY: [{"result": DONE}] * 12})
    assert run_step(flow_repo, step) == "stopped"
    sha = hand(flow_repo.root, {"fix.txt": "by hand\n"})
    assert approve_cli(flow_repo, run, "--accept-commits", sha) == 0
    assert run_step(flow_repo, step) == "stopped"  # accepting lifts no gate
    again = hand(flow_repo.root, {"more.txt": "by hand\n"})
    assert approve_cli(flow_repo, run, "--constraint", "--accept-commits", again) == 0
    assert constraint.write(flow_repo.cfg, run, flow_repo.root) is True  # what the runner does before a step
    assert run_step(flow_repo, step) == "done"
