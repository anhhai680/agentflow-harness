"""The pure rules of the worktree cleanup (`worktree_cleanup.py`) and the two events' reducers."""

import fcntl
import json
import os
import shutil
import subprocess
import types
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import run_git

from agentflow import backlog, dashboard, gitops, module_queue, run_control
from agentflow import worktree_cleanup as wc
from agentflow import worktree_cleanup_run as wcr
from agentflow.config import PR_SYNC_PIPELINE, worktrees_root
from agentflow.events import LOCK_NAME
from agentflow.state import Run, initial_state, replay, runs_root

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
SHA, OTHER = "a" * 40, "b" * 40


def kept(ts, **kw):
    return {"type": "worktree_kept", "ts": ts, "reason": "pr_open", **kw}


def facts(**kw):  # every check passes unless overridden
    base = dict(
        lock_held=True,
        recorded="/w/r1",
        expected="/w/r1",
        main_checkout=False,
        symlink=False,
        exists=True,
        registered=True,
        pr_state="MERGED",
        pr_head=SHA,
        dirty=(),
        tree_head=SHA,
        ancestor=None,
    )
    return wc.Facts(**{**base, **kw})


def test_due_at_the_boundary():
    assert wc.due([], NOW)
    assert not wc.due([kept("2026-12-08T11:50:01Z")], NOW)  # 9:59 old
    assert wc.due([kept("2026-12-08T11:50:00Z")], NOW)  # 10:00 old
    # the last one counts
    assert wc.due([kept("2026-12-08T11:00:00Z"), kept("2026-12-08T11:55:00Z")], NOW) is False


def test_due_when_the_last_timestamp_is_unreadable():
    assert wc.due([kept("2026-12-08T11:59:00Z"), kept("garbage")], NOW)
    assert wc.due([{"type": "worktree_kept", "reason": "dirty"}], NOW)


def test_known_merge():
    assert wc.known_merge([{"type": "pr_merged", "sha": SHA}]) == ("MERGED", SHA)
    assert wc.known_merge([kept("t", pr_state="MERGED", head=OTHER)]) == ("MERGED", OTHER)
    assert wc.known_merge([kept("t", pr_state="OPEN", head=OTHER)]) is None
    assert wc.known_merge([{"type": "pr_merged", "sha": "not-a-sha"}]) is None
    assert wc.known_merge([]) is None


def test_known_merge_prefers_the_last_pr_merged_event():
    events = [{"type": "pr_merged", "sha": SHA}, {"type": "pr_merged", "sha": OTHER}]
    assert wc.known_merge(events) == ("MERGED", OTHER)
    # a pr_merged beats a kept record, whatever the order
    events = [{"type": "pr_merged", "sha": SHA}, kept("t", pr_state="MERGED", head=OTHER)]
    assert wc.known_merge(events) == ("MERGED", SHA)


@pytest.mark.parametrize(
    "override, action, reason",
    [
        ({}, "remove", "merged"),
        ({"ancestor": True, "tree_head": OTHER}, "remove", "merged"),
        ({"lock_held": False, "pr_state": "OPEN"}, "keep", "runner_live"),
        ({"recorded": "/elsewhere"}, "keep", "path_mismatch"),
        ({"symlink": True}, "keep", "path_mismatch"),
        ({"main_checkout": True}, "keep", "path_mismatch"),
        ({"exists": False, "registered": None, "pr_state": None}, "remove", "missing"),
        ({"registered": False}, "keep", "path_mismatch"),
        ({"registered": None}, "keep", "git_failed"),
        ({"pr_state": "OPEN", "dirty": ("x",)}, "keep", "pr_open"),  # check order: open before dirty
        ({"pr_state": "CLOSED"}, "keep", "pr_closed"),
        ({"pr_state": None}, "keep", "gh_failed"),
        ({"pr_state": "DRAFT"}, "keep", "gh_failed"),
        ({"dirty": ("a.txt",)}, "keep", "dirty"),
        ({"dirty": None}, "keep", "git_failed"),
        ({"tree_head": None}, "keep", "git_failed"),
        ({"tree_head": OTHER, "ancestor": False}, "keep", "unpushed"),
        ({"tree_head": OTHER, "ancestor": None}, "keep", "head_unknown"),
        ({"pr_head": None, "tree_head": OTHER}, "keep", "head_unknown"),
    ],
)
def test_verdict(override, action, reason):
    assert wc.verdict(facts(**override)) == wc.Verdict(action, reason)


def test_verdict_with_nothing_reached_keeps_the_tree():
    bare = wc.Facts(
        lock_held=True,
        recorded="/w/r1",
        expected="/w/r1",
        main_checkout=False,
        symlink=False,
        exists=True,
    )
    assert wc.verdict(bare) == wc.Verdict("keep", "git_failed")


def test_the_reason_sets():
    assert wc.REMOVED_REASONS == ("merged", "missing")
    assert len(set(wc.REASONS)) == 13
    assert set(wc.REMOVED_REASONS) <= set(wc.REASONS)
    for case in (
        facts(),
        facts(exists=False),
        facts(lock_held=False),
        facts(dirty=("x",)),
        facts(pr_state="CLOSED"),
    ):
        assert wc.verdict(case).reason in wc.REASONS


def test_reducers_keep_the_worktree_path():
    state = replay(
        [
            {"type": "run_updated", "ts": "t0", "worktree": "/w/r1"},
            {"type": "worktree_kept", "ts": "t1", "reason": "dirty", "trigger": "sweep", "count": 2},
            {"type": "worktree_kept", "ts": "t2", "reason": "pr_open", "trigger": "sweep"},
            {
                "type": "worktree_removed",
                "ts": "t3",
                "path": "/w/r1",
                "reason": "merged",
                "trigger": "after_merge",
                "freed_bytes": 123,
            },
        ]
    )
    assert state["worktree"] == "/w/r1"
    assert state["worktree_kept"] == {"at": "t2", "reason": "pr_open", "trigger": "sweep"}
    assert state["worktree_removed"] == {
        "at": "t3",
        "reason": "merged",
        "trigger": "after_merge",
        "freed_bytes": 123,
    }
    assert initial_state()["worktree_removed"] is None
    assert initial_state()["worktree_kept"] is None


def test_reduce_of_many_kept_events():
    events = [{"type": "run_updated", "ts": "t0", "worktree": "/w/r1"}]
    events += [
        {"type": "worktree_kept", "ts": f"2026-12-08T00:00:{i % 60:02d}Z", "reason": "pr_open", "trigger": "sweep", "n": i}
        for i in range(3000)
    ]
    events.append(kept("2026-12-08T11:58:00Z", trigger="sweep"))
    state = replay(events)
    assert state["worktree_kept"] == {"at": "2026-12-08T11:58:00Z", "reason": "pr_open", "trigger": "sweep"}
    assert not wc.due(events, NOW)  # answered from the last one: 2 minutes old


# -- clean: the one check, on real git worktrees and the fake `gh`

BIN = Path(__file__).parent / "bin"
URL = "https://github.com/o/r/pull/42"


@pytest.fixture
def gh(monkeypatch, tmp_path):
    """The fake `gh` first on PATH; the returned file logs every call."""
    log = tmp_path / "gh.jsonl"
    log.touch()
    monkeypatch.setenv("PATH", f"{BIN}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_LOG", str(log))
    return log


def gh_views(log) -> int:
    calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line]
    return sum(1 for argv in calls if argv[:2] == ["pr", "view"])


def done_run(flow_repo, monkeypatch, *, state="MERGED", head=None, finish="run_finished", pr_url=URL) -> Run:
    """A finished run with a real linked worktree and the fake GitHub saying `state` and `head` (the tree's HEAD)."""
    root = flow_repo.root
    run = flow_repo.new_run()
    path = worktrees_root(flow_repo.cfg, root) / run.id
    branch = f"flow/{run.id}"
    gitops.add_worktree(root, path, branch, flow_repo.head())
    fields = {"branch": branch, "worktree": str(path.resolve())}
    if pr_url:
        fields["pr_url"] = pr_url
    run.emit("run_updated", **fields)
    if finish == "run_failed":
        run.emit("run_failed", reason="boom")
    else:
        run.emit(finish)
    monkeypatch.setenv("FAKE_GH_STATE", state)
    monkeypatch.setenv("FAKE_GH_HEAD", head or gitops.head(path))
    return run


def tree_of(run) -> Path:
    return Path(run.state["worktree"])


def clean(flow_repo, run, trigger="sweep", read_gh=True) -> str:
    return wcr.clean(flow_repo.cfg, flow_repo.root, run, trigger, read_gh)


def events_of(run, etype):
    return [e for e in run.events.read() if e["type"] == etype]


def assert_kept(flow_repo, run, reason):
    """`clean` said `reason`, the last kept event says it, and the tree is still there and still listed."""
    got = clean(flow_repo, run)
    assert got == reason
    assert events_of(run, "worktree_kept")[-1]["reason"] == reason
    assert not events_of(run, "worktree_removed")
    assert tree_of(run).exists()
    assert str(tree_of(run)) in gitops.worktree_paths(flow_repo.root)
    assert run.state["status"] == "done"
    return events_of(run, "worktree_kept")[-1]


def test_clean_removes_a_merged_clean_tree(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch)
    root, tree = flow_repo.root, tree_of(run)
    run_git(root, "update-ref", f"refs/agentflow/shelf/{run.id}/1", gitops.head(tree))
    assert clean(flow_repo, run) == "merged"
    removed = events_of(run, "worktree_removed")[-1]
    assert removed["path"] == str(tree) and removed["trigger"] == "sweep" and removed["reason"] == "merged"
    assert removed["freed_bytes"] > 0
    assert not tree.exists() and str(tree) not in gitops.worktree_paths(root)
    assert run.state["worktree"] == str(tree)
    assert run.state["worktree_removed"]["reason"] == "merged"
    assert run.state["status"] == "done"
    assert gitops.branch_exists(root, run.state["branch"])
    assert run_git(root, "for-each-ref", f"refs/agentflow/shelf/{run.id}/").strip()


def test_clean_removes_a_tree_whose_only_extras_are_ignored(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch)
    tree = tree_of(run)
    (tree / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    run_git(tree, "add", ".gitignore")
    run_git(tree, "commit", "-q", "-m", "ignore")
    monkeypatch.setenv("FAKE_GH_HEAD", gitops.head(tree))
    (tree / "node_modules").mkdir()
    (tree / "node_modules" / "x.js").write_text("x\n", encoding="utf-8")
    assert clean(flow_repo, run) == "merged"
    assert not tree.exists()


def test_clean_keeps_a_tree_with_a_modified_tracked_file(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch)
    (tree_of(run) / "README.md").write_text("changed\n", encoding="utf-8")
    event = assert_kept(flow_repo, run, "dirty")
    assert event["count"] == 1 and "README.md" not in json.dumps(event)
    assert (tree_of(run) / "README.md").read_text(encoding="utf-8") == "changed\n"


def test_clean_keeps_a_tree_with_an_untracked_file(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch)
    (tree_of(run) / "scratch.txt").write_text("x\n", encoding="utf-8")
    event = assert_kept(flow_repo, run, "dirty")
    assert event["count"] == 1 and "scratch.txt" not in json.dumps(event)


def test_clean_keeps_a_tree_with_a_commit_past_the_pr_head(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch)
    old = gitops.head(tree_of(run))
    run_git(tree_of(run), "commit", "-q", "--allow-empty", "-m", "local only")
    event = assert_kept(flow_repo, run, "unpushed")
    assert event["pr_state"] == "MERGED" and event["head"] == old


def test_clean_keeps_a_tree_when_the_pr_head_is_unknown_locally(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch, head="c" * 40)
    assert assert_kept(flow_repo, run, "head_unknown")["head"] == "c" * 40


def test_clean_keeps_the_tree_of_an_open_pr(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch, state="OPEN")
    assert assert_kept(flow_repo, run, "pr_open")["pr_state"] == "OPEN"


def test_clean_keeps_the_tree_of_a_closed_pr(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch, state="CLOSED")
    assert assert_kept(flow_repo, run, "pr_closed")["pr_state"] == "CLOSED"


def test_clean_keeps_the_tree_when_gh_fails(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch)
    monkeypatch.setenv("FAKE_GH_FAIL", "1")
    event = assert_kept(flow_repo, run, "gh_failed")
    assert "failing as asked" in event["detail"]


def test_clean_keeps_the_tree_of_a_live_runner(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch)
    live = subprocess.Popen(["sleep", "30"])
    try:
        (run.dir / LOCK_NAME).write_text(str(live.pid), encoding="utf-8")
        assert_kept(flow_repo, run, "runner_live")
        assert clean(flow_repo, run) == "runner_live"
        assert len(events_of(run, "worktree_kept")) == 1  # a second look adds no second event
        assert gh_views(gh) == 0
    finally:
        live.kill()
        live.wait()


def test_clean_releases_the_lock_it_took(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch, state="OPEN")
    assert clean(flow_repo, run) == "pr_open"
    assert not (run.dir / LOCK_NAME).exists()


def test_clean_refuses_a_recorded_path_that_differs(flow_repo, gh, monkeypatch, tmp_path):
    run = done_run(flow_repo, monkeypatch)
    own = tree_of(run)
    other = tmp_path / "other"
    gitops.add_worktree(flow_repo.root, other, "other-branch", flow_repo.head())
    run.emit("run_updated", worktree=str(other.resolve()))
    assert clean(flow_repo, run) == "path_mismatch"
    assert events_of(run, "worktree_kept")[-1]["reason"] == "path_mismatch"
    assert own.exists() and other.exists()


def test_clean_refuses_a_symlinked_tree(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch)
    tree, root = tree_of(run), flow_repo.root
    before = sorted(os.listdir(root))
    shutil.rmtree(tree)
    tree.symlink_to(root, target_is_directory=True)
    assert clean(flow_repo, run) == "path_mismatch"
    assert sorted(os.listdir(root)) == before
    assert (root / "README.md").exists() and tree.is_symlink()


def test_clean_refuses_after_worktrees_dir_changed(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch)
    flow_repo.configure(patch={"project": {"worktrees_dir": "wt"}})
    assert clean(flow_repo, run) == "path_mismatch"
    assert tree_of(run).exists()


def test_clean_records_a_tree_removed_by_hand(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch)
    tree = tree_of(run)
    shutil.rmtree(tree)
    assert clean(flow_repo, run) == "missing"
    removed = events_of(run, "worktree_removed")[-1]
    assert removed["reason"] == "missing" and removed["freed_bytes"] == 0
    assert str(tree) not in gitops.worktree_paths(flow_repo.root)
    assert gh_views(gh) == 0


def test_clean_uses_the_runs_own_merge_without_gh(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch, state="OPEN")
    run.emit("pr_merged", key="ship/ci", url=URL, sha=gitops.head(tree_of(run)), method="squash")
    assert clean(flow_repo, run, trigger="after_merge", read_gh=False) == "merged"
    assert events_of(run, "worktree_removed")[-1]["trigger"] == "after_merge"
    assert not tree_of(run).exists()
    assert gh_views(gh) == 0


def test_clean_reuses_a_merge_seen_by_an_earlier_look(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch)
    (tree_of(run) / "scratch.txt").write_text("x\n", encoding="utf-8")
    assert clean(flow_repo, run) == "dirty"
    assert gh_views(gh) == 1
    (tree_of(run) / "scratch.txt").unlink()
    assert clean(flow_repo, run, read_gh=False) == "merged"  # the kept record knew the PR merged
    assert gh_views(gh) == 1


def test_clean_without_gh_and_no_known_merge_records_nothing(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch)
    assert clean(flow_repo, run, trigger="after_merge", read_gh=False) == ""
    assert not events_of(run, "worktree_kept") and not events_of(run, "worktree_removed")
    assert tree_of(run).exists() and gh_views(gh) == 0


def test_clean_skips_key_off(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch)
    flow_repo.configure(patch={"project": {"cleanup_worktree_on_merge": False}})
    assert clean(flow_repo, run) == ""
    assert not events_of(run, "worktree_kept") and tree_of(run).exists() and gh_views(gh) == 0


def test_clean_skips_a_run_that_is_not_done(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch, finish="run_failed")
    assert clean(flow_repo, run) == ""
    assert not events_of(run, "worktree_kept") and tree_of(run).exists() and gh_views(gh) == 0


def test_clean_skips_a_run_with_no_pr(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch, pr_url=None)
    assert clean(flow_repo, run) == ""
    assert not events_of(run, "worktree_kept") and tree_of(run).exists() and gh_views(gh) == 0


def test_clean_skips_an_engine_record(flow_repo, gh, monkeypatch):
    record = Run.create(flow_repo.cfg, flow_repo.root, PR_SYNC_PIPELINE, {"source_run": "r1", "url": URL},
                        engine_pipeline=True)
    path = worktrees_root(flow_repo.cfg, flow_repo.root) / record.id
    gitops.add_detached_worktree(flow_repo.root, path, flow_repo.head())
    record.emit("run_updated", worktree=str(path.resolve()), pr_url=URL)
    record.emit("run_finished")
    monkeypatch.setenv("FAKE_GH_STATE", "MERGED")
    assert clean(flow_repo, record) == ""
    assert not events_of(record, "worktree_kept") and path.exists() and gh_views(gh) == 0


def test_clean_skips_a_run_already_removed(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch)
    assert clean(flow_repo, run) == "merged"
    views = gh_views(gh)
    assert clean(flow_repo, run) == ""
    assert len(events_of(run, "worktree_removed")) == 1 and gh_views(gh) == views


def test_clean_never_raises(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch)

    def boom(repo, path):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(wcr, "remove_worktree", boom)
    assert clean(flow_repo, run) == "error"
    event = events_of(run, "worktree_kept")[-1]
    assert event["reason"] == "error" and "RuntimeError: disk on fire" in event["detail"]
    assert run.state["status"] == "done" and tree_of(run).exists()
    assert not (run.dir / LOCK_NAME).exists()


def test_clean_keeps_when_remove_does_not_take(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch)
    monkeypatch.setattr(wcr, "remove_worktree", lambda repo, path: None)
    assert clean(flow_repo, run) == "remove_failed"
    event = events_of(run, "worktree_kept")[-1]
    assert event["reason"] == "remove_failed" and event["pr_state"] == "MERGED"
    assert not events_of(run, "worktree_removed") and tree_of(run).exists()


# -- the triggers: the run's merge (`after_turn`), the sweep, an archive

def soon(minutes: float) -> datetime:
    return datetime.now(UTC) + timedelta(minutes=minutes)


def merged_event(run) -> None:
    run.emit("pr_merged", key="ship/ci", url=URL, sha=gitops.head(tree_of(run)), method="squash")


def worktree_events(run) -> list[dict]:
    return [e for e in run.events.read() if e["type"].startswith("worktree_")]


def test_after_turn_removes_the_tree_of_a_run_that_merged_its_pr(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch, state="OPEN")
    merged_event(run)
    wcr.after_turn(flow_repo.cfg, run)
    assert not tree_of(run).exists()
    [removed] = events_of(run, "worktree_removed")
    assert (removed["trigger"], removed["reason"]) == ("after_merge", "merged")
    assert gh_views(gh) == 0


def test_after_turn_leaves_a_run_that_did_not_merge_here(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch, state="MERGED")  # merged by hand: the sweep's, not this trigger's
    wcr.after_turn(flow_repo.cfg, run)
    assert tree_of(run).exists() and not worktree_events(run) and gh_views(gh) == 0


def test_after_turn_leaves_a_run_that_is_not_done(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch, finish="run_failed")
    merged_event(run)
    wcr.after_turn(flow_repo.cfg, run)
    assert tree_of(run).exists() and not worktree_events(run)


def test_sweep_removes_a_hand_merged_run_and_throttles(flow_repo, gh, monkeypatch):
    merged = done_run(flow_repo, monkeypatch, state="MERGED")
    assert wcr.sweep(flow_repo.cfg, flow_repo.root) == [merged.id]
    assert not tree_of(merged).exists()
    assert events_of(merged, "worktree_removed")[-1]["trigger"] == "sweep"

    opened = done_run(flow_repo, monkeypatch, state="OPEN")
    assert wcr.sweep(flow_repo.cfg, flow_repo.root) == []
    assert events_of(opened, "worktree_kept")[-1]["reason"] == "pr_open"
    views = gh_views(gh)
    assert wcr.sweep(flow_repo.cfg, flow_repo.root, now=soon(9)) == []
    assert gh_views(gh) == views  # kept 9 minutes ago: not looked at again yet
    assert wcr.sweep(flow_repo.cfg, flow_repo.root, now=soon(10)) == []
    assert gh_views(gh) == views + 1


def test_sweep_reads_a_closed_pr_again(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch, state="CLOSED")
    assert wcr.sweep(flow_repo.cfg, flow_repo.root) == []
    assert events_of(run, "worktree_kept")[-1]["reason"] == "pr_closed"
    monkeypatch.setenv("FAKE_GH_STATE", "MERGED")
    assert wcr.sweep(flow_repo.cfg, flow_repo.root, now=soon(10)) == [run.id]
    assert not tree_of(run).exists()


def test_sweep_decides_a_known_merge_without_gh(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch, state="OPEN")
    merged_event(run)
    assert wcr.sweep(flow_repo.cfg, flow_repo.root) == [run.id]
    assert gh_views(gh) == 0


def test_sweep_caps_gh_reads(flow_repo, gh, monkeypatch):
    runs = [done_run(flow_repo, monkeypatch, state="OPEN") for _ in range(7)]
    assert wcr.sweep(flow_repo.cfg, flow_repo.root) == []
    assert gh_views(gh) == wcr.SWEEP_GH_MAX == 5
    unread = [r for r in runs if not events_of(r, "worktree_kept")]
    assert len(unread) == 2
    assert wcr.sweep(flow_repo.cfg, flow_repo.root, now=soon(10)) == []
    assert gh_views(gh) == 10  # five more, the two never-checked runs among them, first
    assert all(events_of(r, "worktree_kept") for r in unread)


def test_sweep_returns_at_once_when_another_pass_holds_the_lock(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch, state="MERGED")
    with open(runs_root(flow_repo.root) / wcr.LOCK_NAME, "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert wcr.sweep(flow_repo.cfg, flow_repo.root) == []
    assert gh_views(gh) == 0 and not worktree_events(run) and tree_of(run).exists()
    assert wcr.sweep(flow_repo.cfg, flow_repo.root) == [run.id]  # the lock is free again


def test_sweep_skips_what_it_may_not_look_at(flow_repo, gh, monkeypatch):
    failed = done_run(flow_repo, monkeypatch, finish="run_failed")
    no_pr = done_run(flow_repo, monkeypatch, pr_url=None)
    assert wcr.sweep(flow_repo.cfg, flow_repo.root) == []
    assert gh_views(gh) == 0
    assert tree_of(failed).exists() and tree_of(no_pr).exists()
    assert not worktree_events(failed) and not worktree_events(no_pr)


def test_archive_removes_a_merged_done_run(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch, state="MERGED")
    run_control.archive(run, by="me", cfg=flow_repo.cfg)
    assert not tree_of(run).exists()
    assert events_of(run, "worktree_removed")[-1]["trigger"] == "archived"


def test_archive_leaves_a_failed_runs_tree(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch, state="MERGED", finish="run_failed")
    run_control.archive(run, by="me", cfg=flow_repo.cfg)
    assert tree_of(run).exists() and not worktree_events(run)


def test_key_off_stops_all_three_triggers(flow_repo, gh, monkeypatch):
    flow_repo.configure(patch={"project": {"cleanup_worktree_on_merge": False}})
    merged = done_run(flow_repo, monkeypatch, state="OPEN")
    merged_event(merged)
    wcr.after_turn(flow_repo.cfg, merged)
    swept = done_run(flow_repo, monkeypatch, state="MERGED")
    assert wcr.sweep(flow_repo.cfg, flow_repo.root) == []
    archived = done_run(flow_repo, monkeypatch, state="MERGED")
    run_control.archive(archived, by="me", cfg=flow_repo.cfg)
    for run in (merged, swept, archived):
        assert tree_of(run).exists() and not worktree_events(run)
    assert gh_views(gh) == 0


def test_triggers_never_raise(flow_repo, gh, monkeypatch):
    run = done_run(flow_repo, monkeypatch, state="OPEN")
    merged_event(run)

    def boom(*args, **kwargs):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(wcr, "clean", boom)
    wcr.after_turn(flow_repo.cfg, run)
    assert wcr.sweep(flow_repo.cfg, flow_repo.root) == []

    monkeypatch.setattr(wcr, "sweep", boom)
    snap = types.SimpleNamespace(repos={})
    ctx = types.SimpleNamespace(cfg=flow_repo.cfg, repo=flow_repo.root, name="r")
    dashboard._refresh(snap, ctx)
    module_queue.run_queue(flow_repo.cfg, flow_repo.root, 1, lambda module: "", once=True, log=lambda line: None)


@pytest.mark.parametrize("with_backlog", [True, False])
def test_dashboard_refresh_sweeps_in_both_branches(flow_repo, monkeypatch, with_backlog):
    seen = []
    monkeypatch.setattr(wcr, "sweep", lambda cfg, repo, now=None: seen.append(repo) or [])
    monkeypatch.setattr(module_queue, "backlog_settings", lambda cfg: {"x": 1} if with_backlog else {})
    monkeypatch.setattr(backlog, "refresh", lambda cfg, repo: None)
    snap = types.SimpleNamespace(repos={})
    ctx = types.SimpleNamespace(cfg=flow_repo.cfg, repo=flow_repo.root, name="r")
    dashboard._refresh(snap, ctx)
    assert seen == [flow_repo.root]


def test_dashboard_refresh_sweeps_after_a_failed_backlog_round(flow_repo, monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(wcr, "sweep", lambda cfg, repo, now=None: seen.append(repo) or [])
    monkeypatch.setattr(module_queue, "backlog_settings", lambda cfg: {"x": 1})

    def broken(cfg, repo):
        raise RuntimeError("no network")

    monkeypatch.setattr(backlog, "refresh", broken)
    dashboard._refresh(types.SimpleNamespace(repos={}), types.SimpleNamespace(cfg=flow_repo.cfg, repo=flow_repo.root, name="r"))
    assert seen == [flow_repo.root]
    assert "backlog refresh failed" in capsys.readouterr().err


def test_queue_tick_sweeps_and_says_what_it_removed(flow_repo, monkeypatch):
    calls = []
    monkeypatch.setattr(wcr, "sweep", lambda cfg, repo, now=None: calls.append(repo) or ["20261208-0001-feature-x"])
    said = []
    assert module_queue.run_queue(flow_repo.cfg, flow_repo.root, 1, lambda module: "", once=True, log=said.append) == 0
    assert calls == [flow_repo.root]
    assert "20261208-0001-feature-x: worktree removed after its pull request merged" in said


# -- after removal: attach, status, the board card and the run page's facts


def removed_run(flow_repo, monkeypatch, freed=27 * 1048576):
    run = done_run(flow_repo, monkeypatch)
    run.emit("agent_session", key="build", session_id="sess-1")
    run.emit("worktree_removed", path=run.state["worktree"], reason="merged", trigger="after_merge", freed_bytes=freed)
    return run


def test_attach_refuses_a_removed_tree(flow_repo, monkeypatch):
    run = removed_run(flow_repo, monkeypatch)
    assert run.state["steps"]["build"]["session_id"] == "sess-1"
    with pytest.raises(run_control.ControlError, match="worktree was removed after its pull request merged") as info:
        run_control.attach(run, flow_repo.cfg)
    assert run.state["branch"] in str(info.value)
    assert f"{run.id}'s worktree was removed" in str(info.value)


def test_status_shows_worktree_removed(flow_repo, monkeypatch, capsys):
    from agentflow import views_cli

    run = removed_run(flow_repo, monkeypatch)
    views_cli._print_run_detail(run)
    out = capsys.readouterr().out
    assert "worktree removed" in out
    assert "27.0 MB freed" in out
    assert str(tree_of(run)) in out
    other = removed_run(flow_repo, monkeypatch, freed=None)
    views_cli._print_run_detail(other)
    out = capsys.readouterr().out
    assert "worktree removed" in out
    assert "MB freed" not in out


def test_views_mark_a_removed_tree(flow_repo, monkeypatch):
    from agentflow import views

    run = removed_run(flow_repo, monkeypatch)
    cards = {card["run_id"]: card for card in views.board(flow_repo.root, flow_repo.cfg)["cards"]}
    assert cards[run.id]["worktree_removed"] is True
    facts = views.run_detail(run, flow_repo.cfg)["facts"]
    assert facts["worktree_removed"]["freed_bytes"] == 27 * 1048576
    assert facts["worktree_kept"] is None
    kept_run = done_run(flow_repo, monkeypatch)
    kept_run.emit("worktree_kept", reason="dirty", trigger="sweep")
    cards = {card["run_id"]: card for card in views.board(flow_repo.root, flow_repo.cfg)["cards"]}
    assert cards[kept_run.id]["worktree_removed"] is False
    facts = views.run_detail(kept_run, flow_repo.cfg)["facts"]
    assert facts["worktree_kept"]["reason"] == "dirty"
    assert facts["worktree_removed"] is None


def test_sweep_asks_the_seam_for_a_lock_that_does_not_wait(flow_repo, gh, monkeypatch):
    from agentflow import platform_compat

    run = done_run(flow_repo, monkeypatch, state="MERGED")
    real_lock, real_unlock = platform_compat.lock, platform_compat.unlock
    asked: list[bool] = []
    released: list[object] = []

    def busy(target, *, blocking=True):
        if not str(getattr(target, "name", "")).endswith(wcr.LOCK_NAME):  # the run's own locks stay real
            return real_lock(target, blocking=blocking)
        asked.append(blocking)
        raise BlockingIOError

    monkeypatch.setattr(platform_compat, "lock", busy)

    def unlock(target):
        real_unlock(target)
        if str(getattr(target, "name", "")).endswith(wcr.LOCK_NAME):
            released.append(target)

    monkeypatch.setattr(platform_compat, "unlock", unlock)
    assert wcr.sweep(flow_repo.cfg, flow_repo.root) == []
    assert asked == [False] and released == [] and tree_of(run).exists()
    monkeypatch.setattr(platform_compat, "lock", real_lock)
    monkeypatch.setattr(platform_compat, "unlock", real_unlock)
    assert wcr.sweep(flow_repo.cfg, flow_repo.root) == [run.id]


def test_sweep_releases_the_lock_it_took_through_the_seam(flow_repo, gh, monkeypatch):
    from agentflow import platform_compat

    run = done_run(flow_repo, monkeypatch, state="MERGED")
    calls: list[str] = []
    real_lock, real_unlock = platform_compat.lock, platform_compat.unlock

    def lock(target, *, blocking=True):
        real_lock(target, blocking=blocking)
        if str(getattr(target, "name", "")).endswith(wcr.LOCK_NAME):  # the run's own locks are not the sweep's
            calls.append(f"lock {blocking}")

    def unlock(target):
        real_unlock(target)
        if str(getattr(target, "name", "")).endswith(wcr.LOCK_NAME):
            calls.append("unlock")

    monkeypatch.setattr(platform_compat, "lock", lock)
    monkeypatch.setattr(platform_compat, "unlock", unlock)
    assert wcr.sweep(flow_repo.cfg, flow_repo.root) == [run.id]
    assert calls == ["lock False", "unlock"]
