"""What a forbidden put-back restores, keeps and moves in the step's baseline (`forbidden_revert`)."""

from __future__ import annotations

from pathlib import Path

from conftest import run_git
from test_autonomy import FIXED, GOOD_TEST, RED, begin_bug, go
from test_autonomy import auto as auto  # `auto` is a fixture these tests share
from test_bug_eval_security import raised, red_with
from test_vuln_lane import AUDIT, PATCH, RED_KEY, _build, _done, _vuln_run

from agentflow import hitl
from agentflow.forbidden_revert import baseline_after_reverts, keep_change, paths_to_put_back
from agentflow.guards import changed_paths, snapshot
from agentflow.park import tripped_paths

MESSAGE = "commit would include forbidden path(s): a.txt, b.txt"


def violation(detail: str, *paths: str) -> dict:
    return {"kind": "forbidden_path", "detail": detail, **({"paths": list(paths)} if paths else {})}


def two_files(root: Path) -> str:
    """Commit `a.txt` and `b.txt`; return the commit."""
    for name in ("a.txt", "b.txt"):
        (root / name).write_text("committed\n", encoding="utf-8")
    run_git(root, "add", "-A")
    run_git(root, "commit", "-qm", "two files")
    return run_git(root, "rev-parse", "HEAD").strip()


def reverted(seq: int, sha: str, *paths: str, key: str = "build/fix") -> dict:
    return {"type": "forbidden_reverted", "seq": seq, "key": key, "paths": list(paths), "at": sha}


def test_the_put_back_change_is_kept_in_a_shelf_ref(auto, git):
    auto.script({RED: [{"write": {"src/keep.py": "x = 1\n"}, **GOOD_TEST}, GOOD_TEST], "build/fix": [FIXED]})
    run = begin_bug(auto, to="build")
    worktree = Path(run.state["worktree"])
    (worktree / "CONSTRAINTS.md").write_text("weaker\n", encoding="utf-8")

    go(auto, run)

    [event] = auto.events(run, "forbidden_reverted")
    assert git(worktree, "show", f"{event['shelf']}:CONSTRAINTS.md") == "weaker\n"
    [note] = [e["note"] for e in auto.events(run, "step_reopened") if e.get("reason") == "guard"]
    assert "You changed" not in note and "`CONSTRAINTS.md`" in note  # nothing says who changed it
    assert f"`{event['shelf']}`" in note  # where the change can be got back from


def test_nothing_is_put_back_when_no_copy_can_be_kept(auto, monkeypatch):
    monkeypatch.setattr("agentflow.autonomy.keep_change", lambda *args: None)
    auto.script({RED: [{"write": {"src/keep.py": "x = 1\n"}, **GOOD_TEST}, GOOD_TEST], "build/fix": [FIXED]})
    run = begin_bug(auto, to="build")
    worktree = Path(run.state["worktree"])
    (worktree / "CONSTRAINTS.md").write_text("weaker\n", encoding="utf-8")

    assert go(auto, run) == "waiting_human"
    assert not auto.events(run, "forbidden_reverted")
    assert (worktree / "CONSTRAINTS.md").read_text(encoding="utf-8") == "weaker\n"


def test_a_copy_git_refuses_to_keep_is_no_copy(tmp_git):
    tree = snapshot(tmp_git)

    assert keep_change(tmp_git, "bad..run", "build/fix", tree, 1) is None
    assert keep_change(tmp_git, "r1", "build/fix", "0" * 40, 2) is None
    assert keep_change(tmp_git, "r1", "build/fix", tree, 3) == "refs/agentflow/shelf/r1/build.fix.revert-3"


def test_the_recorded_paths_are_put_back_and_never_the_message(tmp_git):
    sha = two_files(tmp_git)
    (tmp_git / "a.txt").write_text("edited\n", encoding="utf-8")
    tree = snapshot(tmp_git)

    assert paths_to_put_back(tmp_git, [violation(MESSAGE, "a.txt", "b.txt")], tree, sha) == ["a.txt", "b.txt"]
    assert paths_to_put_back(tmp_git, [violation("a.txt"), violation("a.txt")], tree, sha) == ["a.txt"]


def test_a_violation_that_names_no_changed_file_is_left_to_a_human(tmp_git):
    sha = two_files(tmp_git)
    (tmp_git / "a.txt").write_text("edited\n", encoding="utf-8")
    tree = snapshot(tmp_git)

    for detail in (MESSAGE, "a.txt (changed by the test command `x`)", "b.txt"):
        assert paths_to_put_back(tmp_git, [violation("a.txt"), violation(detail)], tree, sha) is None


def test_a_parked_task_reads_the_recorded_paths_of_the_last_trip():
    events = [{"type": "guard_tripped", "key": "k", "violations": [violation("old.txt")]},
              {"type": "guard_tripped", "key": "k", "violations": [violation(MESSAGE, "a.txt", "b.txt"),
                                                                  violation("c.txt"),
                                                                  {"kind": "agent_commit", "detail": "HEAD"}]}]

    assert tripped_paths(events, "k") == ["a.txt", "b.txt", "c.txt"]
    assert tripped_paths(events, "other") == []


def test_only_the_put_back_paths_move_in_the_baseline(tmp_git):
    sha = two_files(tmp_git)
    for name in ("a.txt", "b.txt", "new.txt"):
        (tmp_git / name).write_text("edited\n", encoding="utf-8")
    start = snapshot(tmp_git)

    moved = baseline_after_reverts(tmp_git, start, [reverted(5, sha, "a.txt", "new.txt")], "build/fix", after=0)

    head = f"{sha}^{{tree}}"
    assert changed_paths(tmp_git, head, moved) == ["b.txt"]  # still seen as it was; `new.txt` is gone again
    assert run_git(tmp_git, "status", "--porcelain").split() == ["M", "a.txt", "M", "b.txt", "??", "new.txt"]


def test_a_put_back_that_is_not_this_steps_or_not_newer_moves_nothing(tmp_git):
    sha = two_files(tmp_git)
    (tmp_git / "a.txt").write_text("edited\n", encoding="utf-8")
    start = snapshot(tmp_git)
    old = {"type": "forbidden_reverted", "seq": 9, "key": "build/fix", "paths": ["a.txt"]}  # an older log: no `at`
    since = [reverted(3, sha, "a.txt"), reverted(7, sha, "a.txt", key="build/other"), old,
             reverted(11, "0" * 40, "a.txt")]  # a commit git cannot read: the guard keeps seeing the change

    assert baseline_after_reverts(tmp_git, start, since, "build/fix", after=3) == start


def test_a_refused_commit_restores_each_file_whatever_its_name(auto):
    auto.script({RED: [{"write": {"src/keep.py": "x = 1\n"}, **GOOD_TEST}, GOOD_TEST], "build/fix": [FIXED]})
    run = begin_bug(auto, to="build")
    worktree = Path(run.state["worktree"])
    odd = [".claude/a, b.json", ".claude/c d.json"]
    for name in odd:
        (worktree / name).parent.mkdir(exist_ok=True)
        (worktree / name).write_text("{}\n", encoding="utf-8")

    assert go(auto, run) == "done"
    [event] = auto.events(run, "forbidden_reverted")
    assert sorted(event["paths"]) == odd
    assert not any((worktree / name).exists() for name in odd)


def test_a_test_command_violation_carries_its_path(flow_repo):
    (flow_repo.root / "eval").mkdir()
    run = red_with(flow_repo, "touch eval/baseline.json")
    raised(flow_repo, run)

    assert tripped_paths(run.events.read(), RED) == ["eval/baseline.json"]


def test_both_probe_violations_carry_their_paths(flow_repo, gh_alerts):
    run = _vuln_run(flow_repo, audit="open('.nsprc', 'w').write('{}')\n" + AUDIT)
    assert _build(flow_repo, run) == "stopped"  # changed by the probe gate
    assert tripped_paths(run.events.read(), RED_KEY) == [".nsprc"]

    hitl.approve(run, RED_KEY, by="me")
    flow_repo.script({PATCH: [_done()]})
    assert _build(flow_repo, run) == "stopped"  # left uncommitted in the tree
    assert tripped_paths(run.events.read(), RED_KEY) == [".nsprc"]
