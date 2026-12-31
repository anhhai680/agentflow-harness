"""`finish` brings the latest `origin/<fork_from>` into the branch before it opens the pull request.

The fixture repo forks from `next` and its `project.base_branch` is `main`, so a test that sees a commit from
`next` and none from `main` also shows the target is `fork_from`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from agentflow.conditions import make_ctx
from agentflow.config import FLOOR_ID, load_config
from agentflow.config_validate import validate
from agentflow.gitops import merge_in_progress
from agentflow.hitl import approve
from agentflow.late_change import Change
from agentflow.pipeline import RunOptions, advance, start
from agentflow.policy import applicable
from conftest import PYTHON_CONFIG, run_git

AGENTFLOW = Path(__file__).resolve().parents[1]
BIN = AGENTFLOW / "tests" / "bin"
REPO = AGENTFLOW.parent
URL = "https://github.com/acme/repo/pull/42"
SYNC = "ship/finish/sync-{n}"
BASE = {"gate_sets": {"build": ["ok"], "verify": ["ok"]}}


@pytest.fixture
def gh(tmp_path, monkeypatch):
    log = tmp_path / "gh.jsonl"
    monkeypatch.setenv("PATH", f"{BIN}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_LOG", str(log))
    monkeypatch.setenv("FAKE_GH_URL", URL)
    monkeypatch.delenv("FAKE_GH_MERGEABLE", raising=False)
    return log


def gh_calls(log: Path) -> list[list[str]]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line] if log.exists() else []


def verbs(log: Path, verb: str) -> list[list[str]]:
    return [call for call in gh_calls(log) if call[:2] == ["pr", verb]]


def begin(flow_repo, patch=None):
    flow_repo.configure({**BASE, **(patch or {})})
    return start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(from_phase="ship"))


def write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


def target_moves(flow_repo, git, files: dict[str, str], branch: str = "next") -> None:
    """A teammate's commit lands on `origin/<branch>` (the fixture's main checkout is on `next`)."""
    on = git(flow_repo.root, "rev-parse", "--abbrev-ref", "HEAD").strip()
    git(flow_repo.root, "checkout", "-q", branch)
    write(flow_repo.root, files)
    git(flow_repo.root, "add", "-A")
    git(flow_repo.root, "commit", "-q", "-m", "upstream change")
    git(flow_repo.root, "push", "-q", "origin", branch)
    git(flow_repo.root, "checkout", "-q", on)


def own_work(flow_repo, run, files: dict[str, str]) -> None:
    """A commit the runner made on the run's branch (made with git directly: the runner's own `commit` refuses
    the forbidden paths some tests change on purpose, as an earlier, human-approved commit could have)."""
    worktree = Path(run.state["worktree"])
    write(worktree, files)
    run_git(worktree, "add", "-A")
    run_git(worktree, "-c", "user.name=Test", "-c", "user.email=t@example.com", "commit", "-q", "-m", "Own work")
    sha = run_git(worktree, "rev-parse", "HEAD").strip()
    run.emit("step_committed", key="build/own", sha=sha, summary="own work")


def on_origin(git, flow_repo, run, path: str) -> str:
    return git(flow_repo.origin, "show", f"{run.state['branch']}:{path}")


def go(flow_repo, run) -> str:
    return advance(run, flow_repo.cfg, RunOptions())


def pushed(git, flow_repo, run) -> bool:
    return run.state["branch"] in git(flow_repo.origin, "branch", "--list")


def resolving(path: str, text: str) -> dict:
    return {"write": {path: text}, "result": {"status": "done", "summary": f"resolved {path}"}}


# --------------------------------------------------------------------------- a clean merge


def test_the_target_is_brought_in_before_the_pull_request(flow_repo, gh, git):
    run = begin(flow_repo)
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    target_moves(flow_repo, git, {"upstream.txt": "theirs\n"})
    target_moves(flow_repo, git, {"main-only.txt": "not for this PR\n"}, branch="main")
    assert go(flow_repo, run) == "done"
    assert on_origin(git, flow_repo, run, "upstream.txt") == "theirs\n"
    assert on_origin(git, flow_repo, run, "mine.txt") == "mine\n"
    assert "main-only.txt" not in git(flow_repo.origin, "ls-tree", "--name-only", run.state["branch"])
    (synced,) = flow_repo.events(run, "base_synced")
    assert synced["branch"] == "next" and synced["conflicts"] == [] and synced["gates"] == "ok ✓"
    parents = git(Path(run.state["worktree"]), "rev-list", "--parents", "-n", "1", "HEAD").split()[1:]
    assert len(parents) == 2 and parents[1] == synced["target"]
    assert [c["step"] for c in flow_repo.calls()] == []  # a clean merge that passes calls no agent
    (create,) = verbs(gh, "create")
    assert create[create.index("--base") + 1] == "next"
    assert flow_repo.events(run, "pr_opened") and not merge_in_progress(Path(run.state["worktree"]))
    body = (run.dir / "pr.md").read_text(encoding="utf-8")
    assert "Merge from the target branch" in body and "`origin/next`" in body


def test_a_branch_that_is_up_to_date_makes_no_merge_commit(flow_repo, gh, git):
    run = begin(flow_repo)
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    before = git(Path(run.state["worktree"]), "rev-parse", "HEAD").strip()
    assert go(flow_repo, run) == "done"
    assert git(Path(run.state["worktree"]), "rev-parse", "HEAD").strip() == before
    assert not flow_repo.events(run, "base_synced") and len(verbs(gh, "create")) == 1


def test_a_target_change_to_a_forbidden_path_is_not_the_branchs(flow_repo, gh, git):
    run = begin(flow_repo)
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    target_moves(flow_repo, git, {"CONSTRAINTS.md": "rules\nand a new one\n"})
    assert go(flow_repo, run) == "done"  # the guard looks at what the merge decided, not what came in
    assert on_origin(git, flow_repo, run, "CONSTRAINTS.md") == "rules\nand a new one\n"


def test_a_forbidden_file_changed_on_both_sides_is_a_human_stop(flow_repo, gh, git):
    run = begin(flow_repo)
    own_work(flow_repo, run, {"CONSTRAINTS.md": "top\nrules\n"})
    target_moves(flow_repo, git, {"CONSTRAINTS.md": "rules\nbottom\n"})  # merges cleanly into a third version
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "guard_violation" and "CONSTRAINTS.md" in run.state["waiting"]["summary"]
    assert not pushed(git, flow_repo, run) and not verbs(gh, "create")


# --------------------------------------------------------------------------- conflicts


def conflict(flow_repo, run, git) -> None:
    own_work(flow_repo, run, {"README.md": "hello from the branch\n"})
    target_moves(flow_repo, git, {"README.md": "hello from the target\n"})


def test_a_conflict_is_resolved_by_the_session_and_the_runner_commits_it(flow_repo, gh, git):
    run = begin(flow_repo)
    conflict(flow_repo, run, git)
    flow_repo.script({SYNC.format(n=1): [resolving("README.md", "hello from both\n")]})
    assert go(flow_repo, run) == "done"
    assert on_origin(git, flow_repo, run, "README.md") == "hello from both\n"
    assert [c["step"] for c in flow_repo.calls()] == [SYNC.format(n=1)]
    (synced,) = flow_repo.events(run, "base_synced")
    assert synced["conflicts"] == ["README.md"] and synced["notes"] == ["resolved README.md"]
    assert flow_repo.events(run, "pr_opened") and len(verbs(gh, "create")) == 1
    assert "resolved README.md" in (run.dir / "pr.md").read_text(encoding="utf-8")


def test_markers_left_behind_are_never_committed(flow_repo, gh, git):
    run = begin(flow_repo)
    conflict(flow_repo, run, git)
    marked = resolving("README.md", "<<<<<<< HEAD\nmine\n=======\ntheirs\n>>>>>>> next\n")
    flow_repo.script({SYNC.format(n=1): [marked], SYNC.format(n=2): [marked]})  # ci.sync_rounds = 2
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "blocked"
    assert merge_in_progress(Path(run.state["worktree"]))  # left for a human to finish
    assert not pushed(git, flow_repo, run) and not verbs(gh, "create") and not flow_repo.events(run, "base_synced")


def test_a_human_finishes_the_merge_and_the_run_goes_on(flow_repo, gh, git):
    run = begin(flow_repo)
    conflict(flow_repo, run, git)
    marked = resolving("README.md", "<<<<<<< HEAD\nmine\n=======\ntheirs\n>>>>>>> next\n")
    flow_repo.script({SYNC.format(n=1): [marked], SYNC.format(n=2): [marked]})
    assert go(flow_repo, run) == "waiting_human"
    worktree = Path(run.state["worktree"])
    write(worktree, {"README.md": "settled by a person\n"})
    git(worktree, "add", "README.md")
    approve(run, "ship/finish", by="me")
    assert go(flow_repo, run) == "done"  # the half-done merge is picked up, not refused as a dirty tree
    assert on_origin(git, flow_repo, run, "README.md") == "settled by a person\n"


def test_a_conflict_resolved_but_not_staged_is_finished_by_the_runner_not_sent_to_a_human(flow_repo, gh, git):
    """Issue #196: a resolved file still has index stages 1/2/3 and no markers, so it was treated as a conflict
    the runner can't resolve ("a file without conflict markers") although its content was already settled."""
    run = begin(flow_repo)
    conflict(flow_repo, run, git)
    marked = resolving("README.md", "<<<<<<< HEAD\nmine\n=======\ntheirs\n>>>>>>> next\n")
    flow_repo.script({SYNC.format(n=1): [marked], SYNC.format(n=2): [marked]})
    assert go(flow_repo, run) == "waiting_human"
    worktree = Path(run.state["worktree"])
    write(worktree, {"README.md": "settled by a person, never staged\n"})  # no `git add`
    approve(run, "ship/finish", by="me")
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert on_origin(git, flow_repo, run, "README.md") == "settled by a person, never staged\n"
    assert [c["step"] for c in flow_repo.calls()] == [SYNC.format(n=1), SYNC.format(n=2)]  # no new agent session


def test_a_binary_conflict_still_goes_to_a_human(flow_repo, gh, git):
    run = begin(flow_repo)
    own_work(flow_repo, run, {"logo.bin": "branch\x00\n"})
    target_moves(flow_repo, git, {"logo.bin": "target\x00\n"})
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "blocked" and "logo.bin" in run.state["waiting"]["summary"]
    assert merge_in_progress(Path(run.state["worktree"])) and flow_repo.calls() == []
    assert not pushed(git, flow_repo, run) and not flow_repo.events(run, "base_synced")


def test_a_modify_delete_conflict_still_goes_to_a_human(flow_repo, gh, git):
    run = begin(flow_repo)
    worktree = Path(run.state["worktree"])
    run_git(worktree, "rm", "-q", "README.md")
    run_git(worktree, "-c", "user.name=Test", "-c", "user.email=t@example.com", "commit", "-q", "-m", "Own work")
    run.emit("step_committed", key="build/own", sha=run_git(worktree, "rev-parse", "HEAD").strip(), summary="own")
    target_moves(flow_repo, git, {"README.md": "changed upstream\n"})
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "blocked" and "README.md" in run.state["waiting"]["summary"]
    assert merge_in_progress(worktree) and flow_repo.calls() == []
    assert not pushed(git, flow_repo, run) and not flow_repo.events(run, "base_synced")


@pytest.mark.parametrize("path", ["CONSTRAINTS.md", "uv.lock"])
def test_conflicts_in_human_paths_are_a_humans_without_calling_the_agent(flow_repo, gh, git, path):
    run = begin(flow_repo)
    own_work(flow_repo, run, {path: "branch\n"})
    target_moves(flow_repo, git, {path: "target\n"})
    assert go(flow_repo, run) == "waiting_human"
    assert path in run.state["waiting"]["summary"]
    assert flow_repo.calls() == [] and not pushed(git, flow_repo, run) and not verbs(gh, "create")


@pytest.mark.parametrize("path", ["CONSTRAINTS.md", "uv.lock"])
def test_a_human_paths_conflict_reaches_a_human_even_when_ship_resolves_its_stops(flow_repo, gh, git, path):
    """Issue 198: a pack that sets `resolve: true` on ship (this repository's does) sent the stop for a path that is
    a human's by rule straight to the generic resolver, so the human the docs promise never saw it."""
    run = begin(flow_repo)
    flow_repo.cfg.phases["ship"].resolve = True
    own_work(flow_repo, run, {path: "branch\n"})
    target_moves(flow_repo, git, {path: "target\n"})
    assert go(flow_repo, run) == "waiting_human"
    assert not flow_repo.events(run, "resolve_started")
    assert flow_repo.calls() == [] and not pushed(git, flow_repo, run)


SECURITY_PATH = "toy/staff_auth/tokens.py"


def security_conflict(flow_repo, git, run, path: str = SECURITY_PATH) -> None:
    own_work(flow_repo, run, {path: "branch\n"})
    target_moves(flow_repo, git, {path: "target\n"})


def test_a_security_path_conflict_is_resolved_by_the_sync_session_and_recorded(flow_repo, gh, git):
    """Issue 198: option A. The sync session takes it, and the run keeps an honest record that an agent resolved a
    security path (the merge message, `base_synced` and a `security_path_resolved_by_agent` event)."""
    run = begin(flow_repo)
    security_conflict(flow_repo, git, run)
    flow_repo.script({SYNC.format(n=1): [resolving(SECURITY_PATH, "both\n")]})
    assert go(flow_repo, run) == "done"
    assert on_origin(git, flow_repo, run, SECURITY_PATH) == "both\n"
    assert [c["step"] for c in flow_repo.calls()] == [SYNC.format(n=1)]
    (recorded,) = flow_repo.events(run, "security_path_resolved_by_agent")
    assert recorded["paths"] == [SECURITY_PATH] and recorded["key"] == "ship/finish"
    (synced,) = flow_repo.events(run, "base_synced")
    assert synced["security_paths"] == [SECURITY_PATH]
    assert f"Security paths resolved by the sync session: {SECURITY_PATH}" in synced["notes"]
    assert recorded["seq"] < synced["seq"]


def obligation_ids(flow_repo, run) -> list[str]:
    ctx = make_ctx(flow_repo.cfg, Path(run.state["worktree"]), "feature", {"module": "demo"}, run)
    return [o.id for o, _why in applicable(flow_repo.cfg, ctx, "feature")]


def test_a_security_path_an_agent_resolved_makes_a_review_after_it_an_obligation(flow_repo, gh, git):
    run = begin(flow_repo)
    assert "security_path_reviewed" not in obligation_ids(flow_repo, run)  # nothing resolved yet
    security_conflict(flow_repo, git, run)
    flow_repo.script({SYNC.format(n=1): [resolving(SECURITY_PATH, "both\n")]})
    assert go(flow_repo, run) == "done"
    assert "security_path_reviewed" in obligation_ids(flow_repo, run)


def test_a_conflict_outside_the_security_paths_adds_no_security_obligation(flow_repo, gh, git):
    run = begin(flow_repo)
    conflict(flow_repo, run, git)
    flow_repo.script({SYNC.format(n=1): [resolving("README.md", "hello from both\n")]})
    assert go(flow_repo, run) == "done"
    (synced,) = flow_repo.events(run, "base_synced")
    assert synced["security_paths"] == [] and not flow_repo.events(run, "security_path_resolved_by_agent")
    assert "security_path_reviewed" not in obligation_ids(flow_repo, run)


def test_a_security_path_conflict_is_the_sync_sessions_even_when_ship_resolves_its_stops(flow_repo, gh, git):
    run = begin(flow_repo)
    flow_repo.cfg.phases["ship"].resolve = True
    security_conflict(flow_repo, git, run)
    flow_repo.script({SYNC.format(n=1): [resolving(SECURITY_PATH, "both\n")]})
    assert go(flow_repo, run) == "done"
    assert not flow_repo.events(run, "resolve_started") and not flow_repo.events(run, "hitl_raised")


def test_a_security_path_conflict_the_session_leaves_unresolved_is_a_humans(flow_repo, gh, git):
    run = begin(flow_repo)
    security_conflict(flow_repo, git, run)
    marked = resolving(SECURITY_PATH, "<<<<<<< HEAD\nmine\n=======\ntheirs\n>>>>>>> next\n")
    flow_repo.script({SYNC.format(n=1): [marked], SYNC.format(n=2): [marked]})
    assert go(flow_repo, run) == "waiting_human"
    assert not flow_repo.events(run, "security_path_resolved_by_agent") and not pushed(git, flow_repo, run)


def test_a_security_path_the_session_resolved_stays_recorded_when_a_later_path_stops_for_a_human(flow_repo, gh, git):
    """A stop and a resume must not lose the record of the security path the session already resolved."""
    other = "toy/staff_auth/other.py"
    markers = "<<<<<<< HEAD\nmine\n=======\ntheirs\n>>>>>>> next\n"
    run = begin(flow_repo)
    own_work(flow_repo, run, {SECURITY_PATH: "branch\n", other: "branch\n"})
    target_moves(flow_repo, git, {SECURITY_PATH: "target\n", other: "target\n"})
    step = {"write": {SECURITY_PATH: "both\n", other: markers},
            "result": {"status": "done", "summary": "resolved one"}}
    left = resolving(other, markers)
    flow_repo.script({SYNC.format(n=1): [step], SYNC.format(n=2): [left]})
    assert go(flow_repo, run) == "waiting_human"
    (recorded,) = flow_repo.events(run, "security_path_resolved_by_agent")
    assert SECURITY_PATH in recorded["paths"] and other not in recorded["paths"]
    write(Path(run.state["worktree"]), {other: "settled by a person\n"})
    approve(run, "ship/finish", by="me")
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    (synced,) = flow_repo.events(run, "base_synced")
    assert SECURITY_PATH in synced["security_paths"]
    assert any(SECURITY_PATH in n for n in synced["notes"])


def test_without_a_sync_session_a_conflict_is_a_humans(flow_repo, gh, git):
    run = begin(flow_repo)
    conflict(flow_repo, run, git)
    flow_repo.cfg.phases["ship"].steps[1].sync = None
    assert go(flow_repo, run) == "waiting_human"
    assert flow_repo.calls() == [] and not pushed(git, flow_repo, run)


# --------------------------------------------------------------------------- the merged tree must pass


NEEDS_FIX = {"gates": {"needs_fix": {"run": "test -f fixed.txt"}}, "gate_sets": {"verify": ["needs_fix"]}}


def test_a_clean_merge_that_breaks_a_gate_is_fixed_before_it_is_committed(flow_repo, gh, git):
    run = begin(flow_repo, NEEDS_FIX)
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    target_moves(flow_repo, git, {"upstream.txt": "theirs\n"})
    flow_repo.script({SYNC.format(n=1): [{"write": {"fixed.txt": "ok\n"},
                                          "result": {"status": "done", "summary": "adapted to the new code"}}]})
    assert go(flow_repo, run) == "done"
    assert on_origin(git, flow_repo, run, "fixed.txt") == "ok\n" and on_origin(git, flow_repo, run, "upstream.txt")
    (synced,) = flow_repo.events(run, "base_synced")
    assert synced["notes"] == ["adapted to the new code"] and synced["gates"] == "needs_fix ✓"


# --------------------------------------------------------------------------- `base_synced.agent_edited`


def agent_edited(flow_repo, run) -> bool:
    (synced,) = flow_repo.events(run, "base_synced")
    return synced["agent_edited"]


def test_a_conflict_a_session_resolved_is_agent_edited(flow_repo, gh, git):
    run = begin(flow_repo)
    conflict(flow_repo, run, git)
    flow_repo.script({SYNC.format(n=1): [resolving("README.md", "hello from both\n")]})
    assert go(flow_repo, run) == "done"
    assert agent_edited(flow_repo, run) is True


def test_a_gate_a_session_fixed_on_a_clean_merge_is_agent_edited(flow_repo, gh, git):
    run = begin(flow_repo, NEEDS_FIX)
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    target_moves(flow_repo, git, {"upstream.txt": "theirs\n"})
    flow_repo.script({SYNC.format(n=1): [{"write": {"fixed.txt": "ok\n"},
                                          "result": {"status": "done", "summary": "adapted"}}]})
    assert go(flow_repo, run) == "done"
    assert agent_edited(flow_repo, run) is True


def test_a_clean_merge_is_not_agent_edited(flow_repo, gh, git):
    run = begin(flow_repo)
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    target_moves(flow_repo, git, {"upstream.txt": "theirs\n"})
    assert go(flow_repo, run) == "done"
    assert agent_edited(flow_repo, run) is False


def test_a_merge_a_person_finished_with_no_session_is_not_agent_edited(flow_repo, gh, git):
    run = begin(flow_repo)
    own_work(flow_repo, run, {"logo.bin": "branch\x00\n"})
    target_moves(flow_repo, git, {"logo.bin": "target\x00\n"})
    assert go(flow_repo, run) == "waiting_human"
    worktree = Path(run.state["worktree"])
    write(worktree, {"logo.bin": "settled\x00\n"})
    git(worktree, "add", "logo.bin")
    approve(run, "ship/finish", by="me")
    assert go(flow_repo, run) == "done"
    assert flow_repo.calls() == [] and agent_edited(flow_repo, run) is False


def test_a_merge_a_person_finished_after_a_session_is_agent_edited(flow_repo, gh, git):
    run = begin(flow_repo)
    conflict(flow_repo, run, git)
    marked = resolving("README.md", "<<<<<<< HEAD\nmine\n=======\ntheirs\n>>>>>>> next\n")
    flow_repo.script({SYNC.format(n=1): [marked], SYNC.format(n=2): [marked]})
    assert go(flow_repo, run) == "waiting_human"
    worktree = Path(run.state["worktree"])
    write(worktree, {"README.md": "settled by a person\n"})
    git(worktree, "add", "README.md")
    approve(run, "ship/finish", by="me")
    assert go(flow_repo, run) == "done"
    assert agent_edited(flow_repo, run) is True


def flaky_gate(tmp_path) -> dict:
    """A gate that fails the first time only: a session is called, and it need not change anything."""
    seen = tmp_path / "gate-ran"
    return {"gates": {"once": {"run": f"test -f '{seen}' || {{ touch '{seen}'; false; }}"}},
            "gate_sets": {"verify": ["once"]}}


NOTHING = {"result": {"status": "done", "summary": "nothing to change"}}


@pytest.mark.parametrize("unreadable", [False, True])
def test_a_session_that_changed_nothing_counts_only_when_the_merge_cannot_be_read(flow_repo, gh, git, tmp_path,
                                                                                  monkeypatch, unreadable):
    if unreadable:
        monkeypatch.setattr("agentflow.late_change.read", lambda *a, **k: Change(None, ""))
    run = begin(flow_repo, flaky_gate(tmp_path))
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    target_moves(flow_repo, git, {"upstream.txt": "theirs\n"})
    flow_repo.script({SYNC.format(n=1): [NOTHING]})
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert [c["step"] for c in flow_repo.calls()] == [SYNC.format(n=1)]
    assert agent_edited(flow_repo, run) is unreadable


def test_the_backlog_file_the_runner_settled_is_not_an_agents_edit(flow_repo, gh, git, tmp_path, monkeypatch):
    """Git conflicts on the file and the runner's text differs from git's own merge; the session changed nothing."""
    def bring_in(cfg, run, worktree, target_sha, conflicts):
        write(worktree, {"state.yml": "settled by the runner\n"})
        run_git(worktree, "add", "state.yml")
        return run_git(worktree, "rev-parse", ":0:state.yml").strip()

    monkeypatch.setattr("agentflow.sync_lane.backlog_path", lambda work_source: "state.yml")
    monkeypatch.setattr("agentflow.sync_lane.backlog_writes.bring_in", bring_in)
    run = begin(flow_repo, flaky_gate(tmp_path))
    own_work(flow_repo, run, {"state.yml": "branch\n"})
    target_moves(flow_repo, git, {"state.yml": "target\n"})
    flow_repo.script({SYNC.format(n=1): [NOTHING]})
    assert go(flow_repo, run) == "done", run.state.get("waiting")
    assert [c["step"] for c in flow_repo.calls()] == [SYNC.format(n=1)]
    assert agent_edited(flow_repo, run) is False


def test_a_merge_the_gates_never_accept_is_not_committed_or_pushed(flow_repo, gh, git):
    run = begin(flow_repo, {"gates": {"never": {"run": "exit 1"}}, "gate_sets": {"verify": ["never"]}})
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    target_moves(flow_repo, git, {"upstream.txt": "theirs\n"})
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] != "ci_failed"
    assert merge_in_progress(Path(run.state["worktree"]))
    assert not pushed(git, flow_repo, run) and not verbs(gh, "create") and not flow_repo.events(run, "base_synced")


def test_an_affected_sync_checks_the_paths_the_merge_brings_and_the_audit_still_runs_in_full(flow_repo, gh, git):
    def tiered(data):
        finish = next(s for s in data["phases"]["ship"]["steps"] if s.get("id") == "finish")
        finish["sync"]["gate_tier"] = "affected"

    flow_repo.configure({**BASE, "conditions": {"eval_required": None},
                         "gates": {"ok": {"affected": {"run": "printf '%s\\n' {paths} >> ../merge-paths.txt",
                                                       "paths": ["**/*.py"]}}}}, edit=tiered)
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(from_phase="ship"))
    own_work(flow_repo, run, {"mine.py": "mine = 1\n"})
    target_moves(flow_repo, git, {"upstream.py": "theirs = 1\n", "notes.txt": "n\n"})
    assert go(flow_repo, run) == "done"
    results = [e for e in flow_repo.events(run, "gate_result") if e["gate"] == "ok"]
    merge = [e for e in results if e.get("tier") == "affected"]
    assert len(merge) == 1 and merge[0]["skipped"]  # upstream.py came only from the target, mine.py only from the branch
    seen = Path(run.state["worktree"]).parent / "merge-paths.txt"  # beside the worktree, so the merge stays clean
    assert not seen.exists()
    (checked,) = flow_repo.events(run, "conformance_checked")
    full = [e for e in results if "tier" not in e and e.get("tree") == checked["tree"]]
    assert full, "the audit ran the verify gate in full on the final tree"
    floor = next(o for o in checked["obligations"] if o["id"] == FLOOR_ID)  # a ship-only run lacks the others
    assert floor["status"] == "satisfied" and set(floor["evidence"]) == {e["seq"] for e in full}


def test_an_affected_sync_checks_only_paths_both_sides_changed(flow_repo, gh, git):
    """Issue #197: a path only the target changed was checked there already; one both sides touched (here an add/add
    conflict the session resolves) is the merge's own."""
    def tiered(data):
        finish = next(s for s in data["phases"]["ship"]["steps"] if s.get("id") == "finish")
        finish["sync"]["gate_tier"] = "affected"

    flow_repo.configure({**BASE, "conditions": {"eval_required": None},
                         "gates": {"ok": {"affected": {"run": "printf '%s\\n' {paths} >> ../merge-paths.txt",
                                                       "paths": ["**/*.py"]}}}}, edit=tiered)
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(from_phase="ship"))
    own_work(flow_repo, run, {"shared.py": "shared = 1\n", "mine.py": "mine = 1\n"})
    target_moves(flow_repo, git, {"shared.py": "shared = 2\n", "upstream.py": "theirs = 1\n"})
    flow_repo.script({SYNC.format(n=1): [resolving("shared.py", "shared = 3\n")]})
    assert go(flow_repo, run) == "done"
    seen = Path(run.state["worktree"]).parent / "merge-paths.txt"
    # the session's own gate run may log paths first; the runner's merge check is the last, and it has no upstream.py
    assert seen.read_text(encoding="utf-8").splitlines()[-1] == "shared.py"


TARGET_RED = {"gates": {"ok": {
    "run": "test ! -f bad_test.py || { echo 'FAILED bad_test.py'; exit 1; }",
    "affected": {"run": "for f in {paths}; do test \"$f\" != bad_test.py || { echo \"FAILED $f\"; exit 1; }; done",
                 "paths": ["**/*.py"]}}}}


def test_a_merge_that_fails_only_because_the_target_is_red_stops_naming_the_target(flow_repo, gh, git):
    """Issue #197: the failing test file came from the target and fails there too, so no fix session is spent on the
    branch; the stop names the target, the baseline tree is removed and nothing is pushed."""
    from agentflow.config import worktrees_root

    run = begin(flow_repo, TARGET_RED)
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    target_moves(flow_repo, git, {"bad_test.py": "assert False\n"})
    assert go(flow_repo, run) == "waiting_human"
    waiting = run.state["waiting"]
    assert waiting["kind"] == "gate_failed" and "origin/next" in waiting["summary"] and "red" in waiting["summary"]
    assert flow_repo.calls() == [] and not pushed(git, flow_repo, run) and not verbs(gh, "create")
    assert not (worktrees_root(flow_repo.cfg, flow_repo.root) / f"{run.id}-baseline").exists()
    assert merge_in_progress(Path(run.state["worktree"]))


def test_a_merge_that_fails_on_the_branchs_own_file_still_goes_to_the_fix_loop(flow_repo, gh, git):
    """The baseline passes (the target has no such file), so the failure is the branch's: a fix session runs."""
    run = begin(flow_repo, TARGET_RED)
    own_work(flow_repo, run, {"bad_test.py": "assert False\n"})
    target_moves(flow_repo, git, {"upstream.txt": "theirs\n"})
    flow_repo.script({SYNC.format(n=1): [{"delete": ["bad_test.py"],
                                          "result": {"status": "done", "summary": "dropped it"}}]})
    assert go(flow_repo, run) == "done"
    assert [c["step"] for c in flow_repo.calls()] == [SYNC.format(n=1)]


def test_a_pack_without_an_eval_condition_checks_the_merge_without_the_eval_gate(flow_repo, gh, git):
    """`eval_required` is a pack's condition, not the engine's: a pack that defines none never runs the eval gate."""
    run = begin(flow_repo, {"conditions": {"eval_required": None}})
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    target_moves(flow_repo, git, {"upstream.txt": "theirs\n"})
    assert go(flow_repo, run) == "done"
    (synced,) = flow_repo.events(run, "base_synced")
    assert "eval" not in synced["gates"] and on_origin(git, flow_repo, run, "upstream.txt") == "theirs\n"


# --------------------------------------------------------------------------- after the pull request exists


def test_a_pull_request_github_calls_conflicting_is_synced_again(flow_repo, gh, git, monkeypatch):
    monkeypatch.setenv("FAKE_GH_MERGEABLE", "CONFLICTING,MERGEABLE")
    run = begin(flow_repo)
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    assert go(flow_repo, run) == "done"
    assert len(verbs(gh, "view")) == 2 and len(verbs(gh, "create")) == 1
    assert not [e for e in flow_repo.events(run, "expectation_checked")  # a feature run's re-sync runs no probe
                if str(e.get("expect")).startswith("advisory")]


def test_a_pull_request_that_stays_conflicting_is_a_humans(flow_repo, gh, git, monkeypatch):
    monkeypatch.setenv("FAKE_GH_MERGEABLE", "CONFLICTING")
    run = begin(flow_repo)
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "blocked" and "still conflicts" in run.state["waiting"]["summary"]
    assert len(verbs(gh, "view")) == 3  # the first look and one per `ci.sync_rounds`


def test_a_merge_after_the_audit_runs_the_sync_gates_in_full(flow_repo, gh, git, monkeypatch):
    """`sync` runs at the affected tier, but the merge that follows a `CONFLICTING` verdict on the open pull
    request is pushed with no audit after it: its gates run in full."""
    from agentflow.sync_lane import SyncLane

    def tiered(data):
        next(s for s in data["phases"]["ship"]["steps"] if s.get("id") == "finish")["sync"]["gate_tier"] = "affected"

    flow_repo.configure({**BASE, "conditions": {"eval_required": None},
                         "gates": {"ok": {"affected": {"run": "true {paths}", "paths": ["**/*.py"]}}}}, edit=tiered)
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(from_phase="ship"))
    own_work(flow_repo, run, {"mine.py": "mine = 1\n"})
    target_moves(flow_repo, git, {"upstream.py": "theirs = 1\n"})
    verdicts = iter(["CONFLICTING", "MERGEABLE"])

    def mergeable(self, url):  # the target moves again while the pull request is opened
        verdict = next(verdicts)
        if verdict == "CONFLICTING":
            target_moves(flow_repo, git, {"later.py": "later = 1\n"})
        return verdict

    monkeypatch.setattr(SyncLane, "_mergeable", mergeable)
    assert go(flow_repo, run) == "done"
    events = run.events.read()
    opened = next(e["seq"] for e in events if e["type"] == "pr_opened")
    first, again = [e for e in events if e["type"] == "base_synced"]
    assert again["seq"] > opened and on_origin(git, flow_repo, run, "later.py") == "later = 1\n"
    before = [e for e in events if e["type"] == "gate_result" and e["gate"] == "ok" and e["seq"] < first["seq"]]
    assert [e.get("tier") for e in before] == ["affected"]  # the merge inside `finish`, before the audit
    remerge = [e for e in events if e["type"] == "gate_result" and opened < e["seq"] < again["seq"]]
    assert remerge and all("tier" not in e and e["passed"] for e in remerge)


def test_sync_and_push_returns_pushed_sha(flow_repo, gh, git):
    run = begin(flow_repo)
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    target_moves(flow_repo, git, {"upstream.txt": "theirs\n"})
    phase = flow_repo.cfg.phases["ship"]
    finish = next(s for s in phase.steps if s.id == "finish")
    executor = flow_repo.executor(run)
    outcome, sha = executor.sync_and_push(phase, finish, "ship/finish")
    assert outcome == "done"
    assert sha == git(flow_repo.origin, "rev-parse", run.state["branch"]).strip()
    assert on_origin(git, flow_repo, run, "upstream.txt") == "theirs\n"


def test_an_unclear_verdict_is_left_to_ci(flow_repo, gh, git, monkeypatch):
    monkeypatch.setenv("FAKE_GH_MERGEABLE", "UNKNOWN")
    run = begin(flow_repo)
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    assert go(flow_repo, run) == "done"


# --------------------------------------------------------------------------- config


def issues(tmp_cfg, patch):
    return validate(load_config(tmp_cfg(patch)), REPO)


def test_the_shipped_config_has_a_sync_session():
    cfg = load_config(PYTHON_CONFIG)
    finish = next(step for step in cfg.phases["ship"].steps if step.type == "finish")
    assert finish.sync is not None and finish.sync.gates == "verify" and finish.sync.commit is False
    assert not [i for i in validate(cfg, REPO) if i.level == "error"]


def test_only_a_finish_step_has_a_sync_session(tmp_cfg):
    def patch(data):
        ship = data["phases"]["ship"]["steps"]
        next(step for step in ship if step.get("id") == "ci")["sync"] = {"id": "sync", "skill": "systematic-debugging",
                                                                         "prompt": "sync_conflicts.md"}

    assert any("only a finish step has `sync`" in i.message for i in issues(tmp_cfg, patch))


def test_sync_rounds_is_a_ci_setting(tmp_cfg):
    assert any(i.path == "ci.sync_rounds" for i in issues(tmp_cfg, lambda data: data["ci"].pop("sync_rounds")))
    assert any(i.path == "ci.sync_rounds" for i in issues(tmp_cfg, {"ci": {"sync_rounds": -1}}))
