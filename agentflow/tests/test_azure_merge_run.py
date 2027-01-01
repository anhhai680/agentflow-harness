"""The auto-merge on Azure Repos, end to end: a whole `feature` run against `fake_ado` and the real `forge_azure`
(issue-159, slice A5, the proposal's sections 2 to 4). The pull request is marked ready, Azure's policies are read
again for the pushed commit, and the run completes it only once they pass: it waits on a pending build, fixes a
failed one, leaves a pull request a reviewer has not approved, stops on a completion Azure refuses or never ends
(withdrawing it first), and counts a pull request already completed as merged. Every test ends by proving the token
reached no file, argv, request body or agent environment."""

from __future__ import annotations

import functools
import json

import pytest
from azure_fixture import setup
from conftest import run_git
from fake_ado import FakeAdo
from late_review_kit import late_entries
from test_azure_boards_run import boards_ship
from test_azure_ci_run import FAILED_TASK, FIX, FIXED, QUICK, kinds, patches, pushed, seq
from test_azure_repos_run import PULL, assert_no_leaks, head_of, only_pr, to_ship
from test_ci import go

from agentflow import auto_merge, ci_lane, forge_azure
from agentflow.forge_azure import AzureForge
from agentflow.hitl import approve

pytestmark = pytest.mark.usefixtures("eligible_rates")  # a lane that lists `ci.auto_merge` needs its revert rate

POLICIES = "Azure's policies say a check of"


@pytest.fixture
def ado():
    with FakeAdo() as fake:
        yield fake


def merging(timeout_min: float = 1) -> dict:
    return {**QUICK, "ci": {**QUICK["ci"], "auto_merge": ["feature"], "merge_method": "squash", "timeout_min": timeout_min}}


def prepare(flow_repo, ado, monkeypatch, *, timeout_min: float = 1, results=("succeeded",), rebuilds: bool = True):
    """An Azure Repos repository whose `feature` lane merges, with one build policy; returns its `ReposState`. The late
    review is on, as in the default phases: a CI fix no review saw is never auto-merged."""
    setup(flow_repo, monkeypatch, ado, patch=merging(timeout_min), edit=late_entries)
    state = ado.repos(head=head_of(flow_repo))
    state.publish_rebuilds = rebuilds  # publishing starts the build again, as Azure does
    state.add_policy("ci", results=results)
    return state


def after_ready(monkeypatch, act) -> None:
    """Call `act()` each time the `ci` step has marked the pull request ready."""
    real = ci_lane.CILane._ready

    def ready(self, key, url, **kwargs):
        outcome = real(self, key, url, **kwargs)
        act()
        return outcome

    monkeypatch.setattr(ci_lane.CILane, "_ready", ready)


def stop(run) -> dict:
    return run.state["waiting"]


def test_completes_after_policies_approve_for_pushed_sha(flow_repo, ado, monkeypatch):
    state = prepare(flow_repo, ado, monkeypatch)
    run, status = to_ship(flow_repo)
    assert status == "done", stop(run)
    [requested] = kinds(run, "merge_requested")
    [merged] = kinds(run, "pr_merged")
    sha = pushed(run)
    assert requested["sha"] == sha and requested["method"] == "squash" and requested["key"] == merged["key"]
    assert requested["seq"] < merged["seq"] and merged["sha"] == sha
    assert state.completions[-1]["lastMergeSourceCommit"]["commitId"] == sha
    assert len(state.completions) == 1
    assert only_pr(state)["status"] == "completed"
    assert run_git(flow_repo.origin, "branch", "--list", run.state["branch"]).strip() == ""
    assert not kinds(run, "auto_merge_waiting", "auto_merge_skipped", "merge_cancelled")
    assert seq(run, "pr_marked_ready") < requested["seq"]
    assert_no_leaks(flow_repo, ado)


def test_person_pushes_after_state_read(flow_repo, ado, monkeypatch, tmp_path):
    state = prepare(flow_repo, ado, monkeypatch)
    real = AzureForge.merge
    moved = []

    def pushing(self, wt, url, sha, method, title, number, trailer, **options):
        clone = tmp_path / "person"
        run_git(tmp_path, "clone", "-q", str(flow_repo.origin), str(clone))
        for name, value in (("user.name", "Person"), ("user.email", "person@example.com"), ("commit.gpgsign", "false")):
            run_git(clone, "config", name, value)
        run_git(clone, "checkout", "-q", moved_branch[0])
        (clone / "person.txt").write_text("a person pushed\n", encoding="utf-8")
        run_git(clone, "add", "-A")
        run_git(clone, "commit", "-q", "-m", "a person pushes")
        run_git(clone, "push", "-q", "origin", moved_branch[0])
        moved.append(run_git(clone, "rev-parse", "HEAD").strip())
        return real(self, wt, url, sha, method, title, number, trailer, **options)

    moved_branch: list[str] = []
    monkeypatch.setattr(AzureForge, "merge", pushing)
    run, status = to_ship(flow_repo, on_start=lambda started: moved_branch.append(started.state["branch"]))
    assert status == "done", stop(run)
    [refused] = kinds(run, "auto_merge_refused")
    assert refused["head"] == moved[0] != pushed(run)
    [skipped] = kinds(run, "auto_merge_skipped")
    assert (skipped["reason"], skipped["detail"]) == ("head_moved", moved[0])
    assert refused["seq"] < skipped["seq"]
    assert only_pr(state)["status"] == "active"
    assert not kinds(run, "pr_merged")
    assert len(state.completions) == 1  # the one the fake refused as stale
    assert_no_leaks(flow_repo, ado)


def test_rejected_reevaluation_fix_round_then_merge(flow_repo, ado, monkeypatch):
    state = prepare(flow_repo, ado, monkeypatch, results=("succeeded", "failed", "succeeded"))
    state.timeline(1001, [FAILED_TASK])
    state.log(1001, 11, ["compiling", "boom at line 7"])
    run, status = to_ship(flow_repo, acts={FIX: [FIXED]})
    assert status == "done", stop(run)
    [waiting] = kinds(run, "auto_merge_waiting")
    assert waiting["reason"] == "failing" and waiting["sha"] != ""
    [fix] = kinds(run, "ci_round")
    assert fix["action"] == "fix" and fix["sha"] != waiting["sha"]
    [reviewed] = kinds(run, "late_reviewed")
    assert reviewed["outcome"] == "clean" and reviewed["seq"] < fix["seq"]
    [merged] = kinds(run, "pr_merged")
    assert merged["sha"] == fix["sha"]
    assert seq(run, "pr_marked_ready") < waiting["seq"] < fix["seq"] < merged["seq"]
    assert state.completions[-1]["lastMergeSourceCommit"]["commitId"] == fix["sha"]
    assert only_pr(state)["status"] == "completed"
    assert_no_leaks(flow_repo, ado)


def test_azure_floor_path_skips_excluded_path(flow_repo, ado, monkeypatch):
    state = prepare(flow_repo, ado, monkeypatch)
    monkeypatch.setattr(ci_lane, "changed_paths", lambda *args: ["azure-pipelines.yml"])
    run, status = to_ship(flow_repo)
    assert status == "done", stop(run)
    [skipped] = kinds(run, "auto_merge_skipped")
    assert skipped["reason"] == "excluded_path" and "azure-pipelines.yml" in skipped["detail"]
    assert state.completions == []
    assert not kinds(run, "pr_merged", "merge_requested")
    assert only_pr(state)["status"] == "active" and only_pr(state)["isDraft"] is False
    assert_no_leaks(flow_repo, ado)


def test_unapproved_reviewer_is_blocked_skip(flow_repo, ado, monkeypatch):
    state = prepare(flow_repo, ado, monkeypatch)
    state.add_policy("reviewers", kind="reviewer")  # a blocking reviewer policy nobody has approved
    run, status = to_ship(flow_repo)
    assert status == "done", stop(run)
    [skipped] = kinds(run, "auto_merge_skipped")
    assert skipped["reason"] == "blocked"
    assert state.completions == []
    assert not kinds(run, "pr_merged", "merge_requested", "auto_merge_waiting")
    assert only_pr(state)["status"] == "active" and only_pr(state)["isDraft"] is False
    assert_no_leaks(flow_repo, ado)


def test_rejected_by_policy_after_patch_is_merge_failed(flow_repo, ado, monkeypatch):
    state = prepare(flow_repo, ado, monkeypatch)
    state.script_completion(1, end="rejectedByPolicy")
    run, status = to_ship(flow_repo)
    assert status == "waiting_human"
    assert stop(run)["kind"] == "merge_failed" and "rejectedByPolicy" in stop(run)["summary"]
    assert len(state.completions) == 1 and not kinds(run, "pr_merged", "merge_cancelled")
    assert_no_leaks(flow_repo, ado)


def test_never_completes_withdraws_then_approve_merges(flow_repo, ado, monkeypatch):
    state = prepare(flow_repo, ado, monkeypatch, timeout_min=0.05)
    state.script_completion(1, end=None)
    released = []  # the status the run had at each release: the step's own call comes while the run still runs
    monkeypatch.setattr(ci_lane.claim_sync, "release_merged",
                        lambda cfg, repo, fetch=False: released.append((fetch, run.refresh()["status"])))
    run, status = to_ship(flow_repo)
    assert status == "waiting_human"
    [cancelled] = kinds(run, "merge_cancelled")
    assert cancelled["cancelled"] is True and cancelled["sha"] == pushed(run)
    assert stop(run)["kind"] == "merge_failed"
    assert "did not complete within 0.05 minutes; the completion was withdrawn" in stop(run)["summary"]
    assert [json.loads(r["body"]) for r in ado.requests if r["method"] == "PATCH" and r["path"] == PULL][-1] == {
        "status": "active"}
    assert not released
    state.prs[1].update(status="completed", mergeStatus="succeeded")  # Azure merged it after all
    approve(run, "ship/ci", by="me")
    assert go(flow_repo, run) == "done"
    [skipped] = kinds(run, "auto_merge_skipped")
    assert (skipped["reason"], skipped["detail"]) == ("closed", "MERGED")
    assert auto_merge.merged_here(run.events.read())
    assert released[0] == (True, "running") and not kinds(run, "pr_merged")
    assert len(state.completions) == 1
    assert_no_leaks(flow_repo, ado)


def test_withdrawal_that_fails_says_azure_may_still_complete(flow_repo, ado, monkeypatch):
    state = prepare(flow_repo, ado, monkeypatch, timeout_min=0.05)
    state.script_completion(1, end=None, cancel=500)
    run, status = to_ship(flow_repo)
    assert status == "waiting_human"
    [cancelled] = kinds(run, "merge_cancelled")
    assert cancelled["cancelled"] is False
    assert "could not be withdrawn: Azure may still complete it" in stop(run)["summary"]
    assert_no_leaks(flow_repo, ado)


def test_loop_guard_stops_blocked(flow_repo, ado, monkeypatch):
    state = prepare(flow_repo, ado, monkeypatch)
    gate = state.add_policy("gate", kind="status")
    # no status is posted, so the watch passes, while the policy's own evaluation says rejected
    after_ready(monkeypatch, functools.partial(state.evaluate, gate, 1, "rejected"))
    run, status = to_ship(flow_repo)
    assert status == "waiting_human"
    [waiting] = kinds(run, "auto_merge_waiting")
    assert waiting["reason"] == "failing"
    assert stop(run)["kind"] == "blocked"
    assert stop(run)["summary"] == f"{POLICIES} {pushed(run)[:12]} failed or is still running, but the CI watch finds none."
    assert not kinds(run, "ci_round", "merge_requested") and state.completions == []
    approve(run, "ship/ci", by="me")
    assert go(flow_repo, run) == "waiting_human"  # one more try, then the same stop
    assert len(kinds(run, "auto_merge_waiting")) == 2
    assert stop(run)["kind"] == "blocked" and POLICIES in stop(run)["summary"]
    assert state.completions == []
    assert_no_leaks(flow_repo, ado)


def test_resume_after_completion_counts_as_merged(flow_repo, ado, monkeypatch):
    state = prepare(flow_repo, ado, monkeypatch)
    real = AzureForge.merge
    released = []
    monkeypatch.setattr(ci_lane.claim_sync, "release_merged",
                        lambda cfg, repo, fetch=False: released.append((fetch, run.refresh()["status"])))

    def crashing(self, wt, url, sha, method, title, number, trailer, **options):
        conn, token, repo_id, pr_id = self._open(url)
        forge_azure.ado_http.request(
            conn, token, "PATCH", ["git", "repositories", repo_id, "pullrequests", str(pr_id)],
            body=self._complete_body(sha, method, title, number, trailer))
        raise RuntimeError("the runner died while the completion was queued")

    monkeypatch.setattr(AzureForge, "merge", crashing)
    started = []
    with pytest.raises(RuntimeError, match="runner died"):
        to_ship(flow_repo, on_start=started.append)
    [run] = started
    assert len(state.completions) == 1 and kinds(run, "merge_requested") and not kinds(run, "pr_merged")
    monkeypatch.setattr(AzureForge, "merge", real)
    state._pending.pop(1, None)
    state.prs[1].update(status="completed", mergeStatus="succeeded")  # Azure finished it meanwhile
    assert go(flow_repo, run) == "done"
    [skipped] = kinds(run, "auto_merge_skipped")
    assert (skipped["reason"], skipped["detail"]) == ("closed", "MERGED")
    assert auto_merge.merged_here(run.events.read()) and not kinds(run, "pr_merged")
    assert released[0] == (True, "running")  # a merge a person made frees the claim at once
    assert len(state.completions) == 1
    assert_no_leaks(flow_repo, ado)


def expiring(flow_repo, ado, monkeypatch, *, timeout_min: float = 1, merges: bool = True):
    """A repository whose publish marks the build expired and starts nothing; returns `(state, prefix)`."""
    patch = merging(timeout_min) if merges else {**QUICK, "ci": {**QUICK["ci"], "auto_merge": []}}
    setup(flow_repo, monkeypatch, ado, patch=patch)
    state = ado.repos(head=head_of(flow_repo))
    state.publish_expires = True
    return state, state.add_policy("ci")


def test_expired_after_publish_requeued_then_merged(flow_repo, ado, monkeypatch):
    state, _ = expiring(flow_repo, ado, monkeypatch)
    run, status = to_ship(flow_repo)
    assert status == "done", stop(run)
    sha = pushed(run)
    queued = [e for e in kinds(run, "ci_queued") if e["sha"] == sha]
    assert [e["why"] for e in queued] == ["draft", "expired"]
    assert queued[1]["seq"] > seq(run, "pr_marked_ready")
    [merged] = kinds(run, "pr_merged")
    assert merged["sha"] == sha and queued[1]["seq"] < merged["seq"]
    assert only_pr(state)["status"] == "completed"
    assert_no_leaks(flow_repo, ado)


def test_expired_requeue_stops_at_the_cap_then_ci_failed(flow_repo, ado, monkeypatch):
    state, prefix = expiring(flow_repo, ado, monkeypatch, timeout_min=0.05)
    real = AzureForge.requeue

    def stale_again(self, wt, url, evaluation):
        verdict = real(self, wt, url, evaluation)
        if not state.prs[1].get("isDraft"):  # Azure expires the new build at once
            state.evaluate(prefix, 1, "queued", expired=True)
        return verdict

    monkeypatch.setattr(AzureForge, "requeue", stale_again)
    run, status = to_ship(flow_repo)
    assert status == "waiting_human"
    assert [e["why"] for e in kinds(run, "ci_queued") if e["sha"] == pushed(run)] == ["draft", "expired", "expired"]
    assert stop(run)["kind"] == "ci_failed" and "did not settle" in stop(run)["summary"]
    assert state.completions == []
    assert_no_leaks(flow_repo, ado)


def test_lane_not_in_auto_merge_queues_nothing_after_publish(flow_repo, ado, monkeypatch):
    state, _ = expiring(flow_repo, ado, monkeypatch, merges=False)
    run, status = to_ship(flow_repo)
    assert status == "done", stop(run)
    ready = seq(run, "pr_marked_ready")
    assert [e for e in kinds(run, "ci_queued", "ci_queue_refused") if e["seq"] > ready] == []
    assert state.completions == []
    assert_no_leaks(flow_repo, ado)


def test_refused_requeue_after_ready_is_not_wip(flow_repo, ado, monkeypatch):
    state, prefix = expiring(flow_repo, ado, monkeypatch, timeout_min=0.05)
    after_ready(monkeypatch, lambda: state.refuse(prefix, *[403] * 50))
    run, status = to_ship(flow_repo)
    assert status == "waiting_human" and stop(run)["kind"] == "ci_failed"
    refused = kinds(run, "ci_queue_refused")
    assert refused and all(e["ready"] is True and e["status"] == 403 for e in refused)
    assert refused[0]["seq"] > seq(run, "pr_marked_ready")
    assert not kinds(run, "ci_wip_published")

    def titled() -> list[str]:
        return [p["title"] for p in patches(ado) if "title" in p and p["title"].startswith("[WIP]")]

    assert titled() == []
    approve(run, "ship/ci", by="me")  # the watch is entered again: the refusal is still no `[WIP]` fallback
    assert go(flow_repo, run) == "waiting_human"
    assert not kinds(run, "ci_wip_published") and titled() == []
    assert_no_leaks(flow_repo, ado)


def test_pending_past_timeout_is_ci_failed(flow_repo, ado, monkeypatch):
    state = prepare(flow_repo, ado, monkeypatch, timeout_min=0.05)
    # once the pull request is published its build never ends: Azure's policies stay pending
    after_ready(monkeypatch, lambda: monkeypatch.setattr(state, "_advance", lambda evaluation: None))
    run, status = to_ship(flow_repo)
    assert status == "waiting_human"
    assert stop(run)["kind"] == "ci_failed"
    assert stop(run)["summary"] == (
        f"CI did not settle within 0.05 minutes: Azure's policies are still evaluating {pushed(run)[:12]}.")
    assert state.completions == [] and not kinds(run, "merge_requested", "auto_merge_waiting")
    assert_no_leaks(flow_repo, ado)


# ------------------------------------------------------------------ linked work items (issue-160, slice A6)


def completed_with_item(flow_repo, ado, monkeypatch, *, kind="User Story", boards_patch=None, backlog_claims=False):
    """A feature run from work item 42 whose lane merges on Azure Repos; returns the completion bodies sent."""
    patch = {**merging(), "tracker": {"kind": "azure_boards"}, "backlog": {"claims": backlog_claims}}
    if boards_patch is not None:
        patch["azure_boards"] = boards_patch
    setup(flow_repo, monkeypatch, ado, patch=patch)
    repos = ado.repos(head=head_of(flow_repo))
    repos.publish_rebuilds = True
    repos.add_policy("ci", results=("succeeded",))
    ado.boards().add_item(42, kind=kind, state="New")
    run, status = boards_ship(flow_repo, {"module": "demo", "issue": "AB#42"})
    assert status == "done", stop(run)
    assert kinds(run, "pr_merged")
    return repos.completions


def test_auto_merge_completes_work_items(flow_repo, ado, monkeypatch):
    bodies = completed_with_item(flow_repo, ado, monkeypatch)
    assert [b["completionOptions"]["transitionWorkItems"] for b in bodies] == [True]


def test_auto_merge_leaves_work_items_when_complete_on_merge_is_off(flow_repo, ado, monkeypatch):
    bodies = completed_with_item(flow_repo, ado, monkeypatch, boards_patch={"complete_on_merge": False})
    assert [b["completionOptions"]["transitionWorkItems"] for b in bodies] == [False]


def test_auto_merge_leaves_an_epic_alone(flow_repo, ado, monkeypatch):
    bodies = completed_with_item(flow_repo, ado, monkeypatch, kind="Epic")
    assert [b["completionOptions"]["transitionWorkItems"] for b in bodies] == [False]


def test_auto_merge_without_boards_leaves_work_items_alone(flow_repo, ado, monkeypatch):
    state = prepare(flow_repo, ado, monkeypatch)
    run, status = to_ship(flow_repo)
    assert status == "done", stop(run)
    assert [b["completionOptions"]["transitionWorkItems"] for b in state.completions] == [False]
