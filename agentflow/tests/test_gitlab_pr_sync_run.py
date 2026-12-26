"""`agentflow sync-prs` and the worktree cleanup on a GitLab repository (issue-282, Design §7 and §8): both read a
merge request through `Forge`. Each test runs a whole `feature` run against `fake_gitlab`, then the pass or a sweep."""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta
from pathlib import Path

import gitlab_fixture
import pytest
from conftest import deep_merge, land_on_origin
from fake_gitlab import FakeGitLab, job, state
from test_azure_repos_run import to_ship
from test_gitlab_merge_run import KINDS, merges, person_pushes

from agentflow import pr_sync_run, worktree_cleanup_run
from agentflow.state import list_runs


@pytest.fixture
def served():
    with FakeGitLab() as gitlab:
        yield gitlab


def finished(flow, monkeypatch, served, *, kind: str = "gitlab", patch: dict | None = None):
    """A `feature` run on GitLab that ended with a ready merge request, its lane listed in `ci.keep_mergeable`."""
    kept = {"ci": {"keep_mergeable": ["feature"], "poll_s": 0}}
    gitlab_fixture.setup(flow, monkeypatch, served, kind=kind, patch=deep_merge(kept, patch or {}))
    run, status = to_ship(flow)
    assert status == "done", run.state["waiting"]
    [mr] = served.mrs
    assert mr["draft"] is False
    return run


def conflict_until_pushed(served) -> None:
    """The merge request has conflicts until its head changes."""
    [mr] = served.mrs
    before, real = mr["sha"], served.head_of
    mr["has_conflicts"] = True

    def head_of(branch: str) -> str:
        sha = real(branch)
        if sha != before:
            mr["has_conflicts"] = False
        return sha

    served.head_of = head_of


def sync_prs(flow) -> None:
    out = io.StringIO()
    assert pr_sync_run.run_pass(flow.cfg, flow.root, out=out) == 0, out.getvalue()


def records(flow) -> list:
    return [r for r in list_runs(flow.root) if r.refresh()["pipeline"] == "pr_sync"]


def tree_of(run) -> Path:
    return Path(run.refresh()["worktree"])


def later() -> datetime:
    """When a sweep looks at a kept tree again."""
    return datetime.now(UTC) + timedelta(minutes=11)


# --------------------------------------------------------------------------- sync-prs


@pytest.mark.parametrize("kind", KINDS)
def test_a_conflicting_mr_is_synced(flow_repo, monkeypatch, served, tmp_path, kind):
    run = finished(flow_repo, monkeypatch, served, kind=kind)
    [mr] = served.mrs
    before = mr["sha"]
    conflict_until_pushed(served)
    land_on_origin(flow_repo, tmp_path, {"docs/later.md": "later\n"})
    sync_prs(flow_repo)
    [record] = records(flow_repo)
    assert record.refresh()["status"] == "done", record.state["waiting"]
    [finish] = flow_repo.events(record, "pr_sync_finished")
    assert finish["outcome"] == "ok"
    assert finish["sha"] == served.head_of(run.state["branch"]) == mr["sha"] != before
    assert mr["state"] == "opened" and merges(served) == []
    assert not gitlab_fixture.gh_log(flow_repo).exists()


@pytest.mark.usefixtures("eligible_rates")  # without it a merge would be refused for the lane's revert rate anyway
def test_a_listed_lane_is_still_not_merged_by_the_pass(flow_repo, monkeypatch, served, tmp_path):
    finished(flow_repo, monkeypatch, served)
    flow_repo.cfg.ci["auto_merge"] = ["feature"]  # listed only now, for the pass
    [mr] = served.mrs
    conflict_until_pushed(served)
    land_on_origin(flow_repo, tmp_path, {"docs/later.md": "later\n"})
    sync_prs(flow_repo)
    [record] = records(flow_repo)
    assert record.refresh()["status"] == "done", record.state["waiting"]
    assert flow_repo.events(record, "pr_synced")
    assert mr["state"] == "opened" and merges(served) == []


@pytest.mark.parametrize("what, reason", [("draft", "draft"), ("moved", "head_moved"), ("unknown", "unknown")])
def test_what_the_pass_skips(flow_repo, monkeypatch, served, tmp_path, what, reason):
    run = finished(flow_repo, monkeypatch, served)
    [mr] = served.mrs
    branch = run.state["branch"]
    head = mr["sha"]
    if what == "unknown":
        mr["detailed_merge_status"] = None  # GitLab has not computed the merge yet
    else:
        mr["has_conflicts"] = True
    if what == "draft":
        mr["draft"] = True
    elif what == "moved":
        head = person_pushes(flow_repo, tmp_path, branch)
    sync_prs(flow_repo)
    [row] = pr_sync_run.last_pass(flow_repo.root)["prs"]
    assert (row["verdict"], row["reason"]) == ("skip", reason)
    assert records(flow_repo) == []
    assert served.head_of(branch) == head


def test_a_manual_job_stops_the_record(flow_repo, monkeypatch, served, tmp_path):
    finished(flow_repo, monkeypatch, served)
    served.plan(state(job("test"), job("deploy-review", "manual")))  # the pipeline of the synced head
    conflict_until_pushed(served)
    land_on_origin(flow_repo, tmp_path, {"docs/later.md": "later\n"})
    sync_prs(flow_repo)
    [record] = records(flow_repo)
    waiting = record.refresh()["waiting"]
    assert waiting is not None and waiting["kind"] == "ci_manual_job", waiting
    assert not flow_repo.events(record, "pr_sync_finished")


# --------------------------------------------------------------------------- the worktree cleanup


def test_the_tree_of_a_merge_by_a_person(flow_repo, monkeypatch, served):
    run = finished(flow_repo, monkeypatch, served)
    tree = tree_of(run)
    assert worktree_cleanup_run.sweep(flow_repo.cfg, flow_repo.root) == []
    [kept] = flow_repo.events(run, "worktree_kept")
    assert kept["reason"] == "pr_open" and tree.is_dir()
    served.mrs[0]["state"] = "merged"
    assert worktree_cleanup_run.sweep(flow_repo.cfg, flow_repo.root, now=later()) == [run.id]
    [removed] = flow_repo.events(run, "worktree_removed")
    assert removed["reason"] == "merged" and not tree.exists()


@pytest.mark.usefixtures("eligible_rates")
def test_the_tree_of_the_runs_own_merge(flow_repo, monkeypatch, served):
    run = finished(flow_repo, monkeypatch, served, patch={"ci": {"auto_merge": ["feature"]}})
    assert served.mrs[0]["state"] == "merged"
    [removed] = flow_repo.events(run, "worktree_removed")
    assert removed["trigger"] == "after_merge"
    assert not Path(removed["path"]).exists()


@pytest.mark.usefixtures("eligible_rates")
def test_cleanup_can_be_off(flow_repo, monkeypatch, served):
    patch = {"ci": {"auto_merge": ["feature"]}, "project": {"cleanup_worktree_on_merge": False}}
    run = finished(flow_repo, monkeypatch, served, patch=patch)
    assert served.mrs[0]["state"] == "merged"
    assert worktree_cleanup_run.sweep(flow_repo.cfg, flow_repo.root, now=later()) == []
    assert tree_of(run).is_dir()
    assert not flow_repo.events(run, "worktree_removed")
