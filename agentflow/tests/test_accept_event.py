"""Every reader of the runner's own commits honours `commits_accepted`: a person's commits, accepted by name."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from agentflow import auto_merge, conformance
from agentflow.commit_checks import foreign_commits
from agentflow.guards import snapshot
from agentflow.hitl import approve
from agentflow.run_control import retry
from agentflow.step_gates_lane import StepGates
from conftest import run_git
from test_agent_step import REVIEW_KEY, run_review
from test_auto_merge import CONFORMED, DOORS, _cfg
from test_conformance import ev, finished, gates, ob
from test_hardening import DONE, KEY, make_step, run_step

BLOCKED = {"result": {"status": "blocked", "summary": "a person has to fix this"}}


def hand(root: Path, files: dict[str, str], msg: str = "hand fix") -> str:
    """Commit `files` in `root` as a person does, and return the new sha."""
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    run_git(root, "add", *files)
    run_git(root, "commit", "-q", "-m", msg)
    return run_git(root, "rev-parse", "HEAD").strip()


def accept(run, sha: str, commits: list[str], key: str = KEY, paths: tuple[str, ...] = (),
           target: str | None = None) -> None:
    """The event an acceptance records."""
    run.emit("commits_accepted", key=key, by="me", sha=sha, commits=commits, paths=list(paths), forbidden=[],
             target=target)


def blocked_then_fixed(flow_repo, files: dict[str, str] | None = None):
    """A run whose step stopped as blocked and whose person then committed `files`: `(run, the hand commit)`."""
    run = flow_repo.new_run()
    flow_repo.script({KEY: [BLOCKED, *[{"result": DONE}] * 4]})
    assert run_step(flow_repo) == "stopped"
    return run, hand(flow_repo.root, files or {"fix.txt": "by hand\n"})


def tripped(flow_repo, run) -> list[list[dict]]:
    return [e["violations"] for e in flow_repo.events(run, "guard_tripped")]


def test_a_hand_commit_at_a_stop_loops_until_accepted(flow_repo):
    run, sha = blocked_then_fixed(flow_repo)
    for _ in range(3):
        approve(run, KEY, "me")
        assert run_step(flow_repo) == "stopped"
    assert [v[0]["kind"] for v in tripped(flow_repo, run)] == ["agent_commit"] * 3
    accept(run, sha, [sha])
    approve(run, KEY, "me")
    assert run_step(flow_repo) == "done"


def test_foreign_commits_drops_accepted_commits_wherever_they_sit(flow_repo):
    run = flow_repo.new_run()
    base = flow_repo.head()
    buried = hand(flow_repo.root, {"fix.txt": "by hand\n"})
    ours = hand(flow_repo.root, {"work.txt": "the runner's\n"}, "runner work")
    run.emit("step_committed", key=KEY, sha=ours, summary="")
    assert [line.split(":")[0] for line in foreign_commits(run, flow_repo.cfg, flow_repo.root, base)] == [buried[:12]]
    accept(run, ours, [buried])
    assert foreign_commits(run, flow_repo.cfg, flow_repo.root, base) == []


def test_an_accepted_commit_with_a_rejected_trailer_is_still_foreign(flow_repo):
    run = flow_repo.new_run()
    base = flow_repo.head()
    sha = hand(flow_repo.root, {"fix.txt": "by hand\n"}, "hand fix\n\nConstraints-Approved-By: me")
    accept(run, sha, [sha])
    (line,) = foreign_commits(run, flow_repo.cfg, flow_repo.root, base)
    assert line.startswith(sha[:12]) and "rejected trailer" in line


def test_an_accepted_target_is_left_out(flow_repo):
    run = flow_repo.new_run()
    base = flow_repo.head()
    run_git(flow_repo.root, "checkout", "-q", "-b", "target")
    tip = hand(flow_repo.root, {"theirs.txt": "from the target\n"}, "target work")
    run_git(flow_repo.root, "checkout", "-q", "next")
    run_git(flow_repo.root, "merge", "-q", "--no-ff", "-m", "merge the target", "target")
    merge = flow_repo.head()
    accept(run, merge, [merge], target=tip)
    assert foreign_commits(run, flow_repo.cfg, flow_repo.root, base) == []


def test_the_parent_step_goes_on_after_one_acceptance(flow_repo):
    run, sha = blocked_then_fixed(flow_repo)
    accept(run, sha, [sha], key=f"{KEY}/resolve-1")
    approve(run, KEY, "me")
    assert run_step(flow_repo) == "done"
    assert tripped(flow_repo, run) == []


def test_an_uncommitted_forbidden_edit_is_still_caught(flow_repo):
    flow_repo.configure({"guardrails": {"forbidden_paths": ["LOCK.md"]}})
    run, sha = blocked_then_fixed(flow_repo)
    (flow_repo.root / "LOCK.md").write_text("left behind\n", encoding="utf-8")
    accept(run, sha, [sha])
    approve(run, KEY, "me")
    assert run_step(flow_repo) == "stopped"
    assert run.refresh()["waiting"]["kind"] == "guard_violation"
    assert "LOCK.md" in run.state["waiting"]["summary"]


def test_the_agents_other_uncommitted_edits_stay_in_the_guards_view(flow_repo):
    run = flow_repo.new_run()
    flow_repo.script({REVIEW_KEY: [BLOCKED, {"result": DONE}]})
    assert run_review(flow_repo) == "stopped"
    (flow_repo.root / "notes.txt").write_text("the reviewer's\n", encoding="utf-8")
    sha = hand(flow_repo.root, {"fix.txt": "by hand\n"})
    accept(run, sha, [sha], key=REVIEW_KEY)
    approve(run, REVIEW_KEY, "me")
    assert run_review(flow_repo, executor=flow_repo.executor(run)) == "stopped"
    assert tripped(flow_repo, run) == [[{"kind": "read_only_edit", "detail": "notes.txt"}]]


def test_the_affected_tier_covers_accepted_paths(flow_repo):
    run = flow_repo.new_run()
    run.emit("step_started", key=KEY)
    sha = hand(flow_repo.root, {"tests/test_mine.py": "x = 1\n"})
    accept(run, sha, [sha], paths=("tests/test_mine.py",))
    (flow_repo.root / "src").mkdir()
    (flow_repo.root / "src" / "b.py").write_text("y = 2\n", encoding="utf-8")
    sr = SimpleNamespace(step=make_step(gate_tier="affected"), key=KEY, start_head=sha, extra={})
    tier = flow_repo.executor(run)._gate_tier(sr, snapshot(flow_repo.root))
    assert tier["changed"] == ["src/b.py", "tests/test_mine.py"]
    run.emit("step_finished", key=KEY, status="done", summary="")  # the accepted paths were checked by then
    run.emit("step_started", key=KEY)
    assert flow_repo.executor(run)._gate_tier(sr, snapshot(flow_repo.root))["changed"] == ["src/b.py"]


@pytest.mark.parametrize("stop", ["guard_violation", "retry"])
def test_an_acceptance_still_counts_after_the_step_restarts(flow_repo, monkeypatch, stop):
    tiers = []
    real = StepGates._gate_tier

    def spy(self, sr, tree):
        tiers.append(real(self, sr, tree))
        return tiers[-1]

    monkeypatch.setattr(StepGates, "_gate_tier", spy)
    step = make_step(commit=True, message="work", gates=["ok"], gate_tier="affected")
    run = flow_repo.new_run()
    flow_repo.script({KEY: [BLOCKED, *[{"result": DONE}] * 2]})
    assert run_step(flow_repo, step) == "stopped"
    sha = hand(flow_repo.root, {"fix.txt": "by hand\n"})
    if stop == "guard_violation":
        approve(run, KEY, "me")  # without an acceptance: the guard trips, and the step is failed
        assert run_step(flow_repo, step) == "stopped"
        accept(run, sha, [sha], paths=("fix.txt",))
        approve(run, KEY, "me")
    else:
        accept(run, sha, [sha], paths=("fix.txt",))
        retry(run, KEY, by="me")
    assert run_step(flow_repo, step) == "done"
    assert len(flow_repo.events(run, "step_started")) == 2  # it restarted: it did not resume
    assert tiers[-1] == {"tier": "affected", "changed": ["fix.txt"]}
    assert flow_repo.events(run, "step_finished")[-1]["sha"] == sha
    assert flow_repo.events(run, "step_committed") == []


def test_an_acceptance_makes_evidence_stale_even_on_the_evidences_own_key(cfg):
    events = gates(1, cfg, "t1")
    last = len(events)
    events.append(finished(last + 1, "verify/verify"))
    require = [ob("verified", "step:verify")]
    assert conformance.evaluate(cfg, events, require, "t1")[0].status == "satisfied"
    events.append(ev(last + 2, "commits_accepted", key="verify/verify", sha="a" * 40, commits=["a" * 40], paths=[]))
    found = conformance.evaluate(cfg, events, require, "t1")[0]
    assert found.status == "missing" and f"before the last code change at {last + 2}" in found.note


def test_a_step_whose_work_was_committed_records_the_accepted_sha(flow_repo):
    step = make_step(commit=True, message="work")
    run = flow_repo.new_run()
    flow_repo.script({KEY: [BLOCKED, {"result": DONE}]})
    assert run_step(flow_repo, step) == "stopped"
    sha = hand(flow_repo.root, {"fix.txt": "by hand\n"})
    accept(run, sha, [sha])
    approve(run, KEY, "me")
    assert run_step(flow_repo, step) == "done"
    assert flow_repo.events(run, "step_finished")[-1]["sha"] == sha
    assert flow_repo.events(run, "step_committed") == []


def test_an_accepted_commit_is_a_human_override():
    events = [CONFORMED, {"type": "commits_accepted"}]
    assert auto_merge.eligibility(_cfg(auto_merge=["feature"]), events, "feature", False, [], **DOORS) == "human_override"
