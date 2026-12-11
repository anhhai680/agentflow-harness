"""`agentflow sync-prs`, the worktree cleanup and the merged-pull-request conditions on Azure Repos (issue-159, slice A5,
the proposal's D11): the passes that read a pull request through `Forge` work on Azure with no engine change. Each test
runs a whole `feature` run against `fake_ado` and the real `forge_azure`, then the pass or check, and ends by proving
the token reached no file, argv, request body or agent environment."""

from __future__ import annotations

import io
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from azure_fixture import setup
from conftest import land_on_origin
from fake_ado import FakeAdo
from test_azure_ci_run import QUICK, kinds, pushed
from test_azure_repos_run import assert_no_leaks, head_of, only_pr, to_ship

from agentflow import pr_sync_run, worktree_cleanup_run
from agentflow.conditions import evaluate, make_ctx
from agentflow.run_control import archive
from agentflow.state import list_runs

FIXTURES = Path(__file__).resolve().parent / "fixtures"
KEPT = {**QUICK, "ci": {**QUICK["ci"], "keep_mergeable": ["feature"]}}


@pytest.fixture
def ado():
    with FakeAdo() as fake:
        yield fake


def finished(flow_repo, ado, monkeypatch):
    """A `feature` run on Azure Repos that finished: its build passed and its pull request is marked ready. Returns
    `(run, state)`."""
    setup(flow_repo, monkeypatch, ado, patch=KEPT)
    state = ado.repos(head=head_of(flow_repo))
    state.add_policy("ci")
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert only_pr(state)["isDraft"] is False
    return run, state


def sync_prs(flow_repo) -> tuple[int, str]:
    out = io.StringIO()
    code = pr_sync_run.run_pass(flow_repo.cfg, flow_repo.root, out=out)
    return code, out.getvalue()


def records(flow_repo) -> list:
    return [r for r in list_runs(flow_repo.root) if r.refresh()["pipeline"] == "pr_sync"]


def test_sync_prs_syncs_conflicting_ready_azure_pr(flow_repo, ado, monkeypatch, tmp_path):
    run, state = finished(flow_repo, ado, monkeypatch)
    before = pushed(run)
    state.prs[1]["mergeStatus"] = "conflicts"  # the target moved on and Azure says the pull request conflicts
    land_on_origin(flow_repo, tmp_path, {"docs/later.md": "later\n"})
    real = state._sync

    def sync(pr_id):
        found = real(pr_id)
        if state._head_of(pr_id) != before:  # the runner's push merged the target in: it no longer conflicts
            state.prs[pr_id]["mergeStatus"] = "succeeded"
        return found

    monkeypatch.setattr(state, "_sync", sync)
    code, text = sync_prs(flow_repo)
    assert code == 0, text
    [record] = records(flow_repo)
    assert record.refresh()["status"] == "done", record.state["waiting"]
    log = record.events.read()
    types = [e["type"] for e in log]
    assert types.index("pr_synced") < types.index("pr_sync_finished")
    [finish] = [e for e in log if e["type"] == "pr_sync_finished"]
    assert finish["outcome"] == "ok" and finish["sha"] == state._head_of(1) != before
    assert "ci_queued" not in types  # A4's D7: a published pull request's build starts by itself
    assert [b["parameters"] for b in state.builds.values()][-1].count(finish["sha"]) == 1  # Azure built the synced head
    assert not Path(record.state["worktree"]).exists()
    assert only_pr(state)["status"] == "active" and not state.completions
    assert not kinds(run, "pr_merged")
    assert_no_leaks(flow_repo, ado)


@pytest.mark.parametrize("what, reason", [("draft", "draft"), ("moved", "head_moved"), ("unknown", "unknown")])
def test_sync_prs_skips_draft_moved_head_unknown(flow_repo, ado, monkeypatch, what, reason):
    run, state = finished(flow_repo, ado, monkeypatch)
    pr = state.prs[1]
    pr["mergeStatus"] = "conflicts"
    if what == "draft":
        pr["isDraft"] = True
    elif what == "moved":
        state._live.discard(1)  # a person pushed: the pull request's head is no longer what the runner pushed
        pr["lastMergeSourceCommit"] = {"commitId": "f" * 40}
    else:
        pr["mergeStatus"] = "notSet"  # Azure has not computed the merge yet
    code, text = sync_prs(flow_repo)
    assert code == 0 and reason in text
    assert records(flow_repo) == []
    assert pushed(run) != "f" * 40 and not kinds(run, "pr_merged")
    assert reason in str(pr_sync_run.last_pass(flow_repo.root))
    assert_no_leaks(flow_repo, ado)


def test_cleanup_removes_tree_of_completed_azure_pr(flow_repo, ado, monkeypatch):
    run, state = finished(flow_repo, ado, monkeypatch)
    tree = Path(run.refresh()["worktree"])
    assert tree.exists()
    assert worktree_cleanup_run.sweep(flow_repo.cfg, flow_repo.root) == []
    [kept] = flow_repo.events(run, "worktree_kept")
    assert kept["reason"] == "pr_open" and tree.exists()  # an active pull request keeps its tree
    state.prs[1].update(status="completed", mergeStatus="succeeded")
    later = datetime.now(UTC) + timedelta(minutes=11)
    assert worktree_cleanup_run.sweep(flow_repo.cfg, flow_repo.root, now=later) == [run.id]
    [removed] = flow_repo.events(run, "worktree_removed")
    assert removed["reason"] == "merged" and removed["trigger"] == "sweep"
    assert not tree.exists()
    assert run.refresh()["status"] == "done"
    assert_no_leaks(flow_repo, ado)


def test_archive_removes_tree_of_completed_azure_pr(flow_repo, ado, monkeypatch):
    run, state = finished(flow_repo, ado, monkeypatch)
    tree = Path(run.refresh()["worktree"])
    state.prs[1].update(status="completed", mergeStatus="succeeded")
    archive(run, "me", flow_repo.cfg)
    [removed] = flow_repo.events(run, "worktree_removed")
    assert removed["reason"] == "merged" and removed["trigger"] == "archived"
    assert not tree.exists()
    assert_no_leaks(flow_repo, ado)


def test_conditions_read_completed_azure_prs(flow_repo, ado, monkeypatch):
    setup(flow_repo, monkeypatch, ado, patch=KEPT)
    state = ado.repos(head=head_of(flow_repo))
    target = f"refs/heads/{flow_repo.cfg.project.fork_from}"
    docs = flow_repo.root / "docs" / "specs"
    docs.mkdir(parents=True, exist_ok=True)
    shutil.copy(FIXTURES / "capability-sample.md", docs / "CAPABILITY-MAP.md")  # `beta` depends on `alpha`
    ctx = make_ctx(flow_repo.cfg, flow_repo.root, "feature", {"module": "beta"})
    done = {"check": "modules_done"}
    merged = {"check": "branch_merged", "branch": "flow/feature/alpha"}

    def add(number: int, branch: str, status: str, into: str = target) -> None:
        state.prs[number] = {"pullRequestId": number, "status": status, "sourceRefName": f"refs/heads/{branch}",
                             "targetRefName": into, "mergeStatus": "succeeded", "isDraft": False}

    add(1, "flow/feature/alpha", "active")  # not completed
    add(2, "flow/feature/alpha", "completed", "refs/heads/elsewhere")  # completed, but into another branch
    add(3, "flow/feature/gamma", "completed")  # another module's
    first, second = evaluate(flow_repo.cfg, done, ctx), evaluate(flow_repo.cfg, merged, ctx)
    assert first.value is False and "alpha" in first.reason
    assert second.value is False
    add(4, "flow/feature/alpha", "completed")
    first, second = evaluate(flow_repo.cfg, done, ctx), evaluate(flow_repo.cfg, merged, ctx)
    assert first.value is True and "alpha" in first.reason
    assert second.value is True
    assert_no_leaks(flow_repo, ado)
