"""A feature run on a GitLab repository, from its start to a ready merge request (issue-280, Design §5)."""

from __future__ import annotations

from urllib.parse import quote

import gitlab_fixture
import pytest
from conftest import run_git
from fake_gitlab import FakeGitLab
from test_azure_repos_run import to_ship
from test_ci import go

from agentflow import ci_lane, forge_gitlab, gitlab_http, pr_ci_lines
from agentflow.hitl import approve

KINDS = ["gitlab", "gitlab_enterprise"]
MR_PATH = f"/api/v4/projects/{quote('fabrikam/platform/api', safe='')}/merge_requests/1"


@pytest.fixture
def served():  # not `fake`: that name is the fake agent's, which `flow_repo` uses
    with FakeGitLab() as gitlab:
        yield gitlab


def not_watched(sha: str) -> str:
    return (f"agentflow did not watch CI for `{sha[:12]}`: it can't read GitLab pipelines yet. Check the pipeline "
            "before you merge.")


def before_ci(monkeypatch, act) -> None:
    """Call `act` each time the `ci` step starts: what a person does while the run is on its way."""
    real = ci_lane.CILane.run_ci

    def run_ci(lane, phase, step, key):
        act()
        return real(lane, phase, step, key)

    monkeypatch.setattr(ci_lane.CILane, "run_ci", run_ci)


def close_once(monkeypatch, served, state: str) -> None:
    done = []

    def act() -> None:
        if not done:
            served.mrs[0]["state"] = state
            done.append(state)

    before_ci(monkeypatch, act)


def title_writes(served) -> list[dict]:
    return [r for r in served.requests if r["method"] == "PUT" and "title" in r["body"]]


@pytest.mark.parametrize("kind", KINDS)
def test_a_feature_run_ends_with_a_ready_mr(flow_repo, monkeypatch, served, kind):
    gitlab_fixture.setup(flow_repo, monkeypatch, served, kind=kind)
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    [mr] = served.mrs
    assert mr["draft"] is False and not mr["title"].startswith("Draft:") and mr["state"] == "opened"
    [event] = flow_repo.events(run, "ci_not_watched")
    assert event["reason"] == kind
    assert event["sha"] == run_git(flow_repo.origin, "rev-parse", mr["source_branch"]).strip()
    assert not_watched(event["sha"]) in mr["description"]
    assert flow_repo.events(run, "pr_marked_ready") and not flow_repo.events(run, "ci_watching")


@pytest.mark.parametrize("state", ["closed", "merged"])
def test_a_closed_mr_stops_the_run(flow_repo, monkeypatch, served, state):
    gitlab_fixture.setup(flow_repo, monkeypatch, served)
    close_once(monkeypatch, served, state)
    run, status = to_ship(flow_repo)
    assert status != "done"
    waiting = run.state["waiting"]
    url = flow_repo.events(run, "pr_opened")[0]["url"]
    assert waiting["kind"] == "blocked"
    assert f"{url} could not be marked ready: {forge_gitlab.MR_NOT_OPEN}" in waiting["summary"]
    assert "CI passed" not in waiting["summary"]
    assert title_writes(served) == [] and served.mrs[0]["draft"] is True
    assert not flow_repo.events(run, "pr_marked_ready")


def test_a_reopened_mr_goes_on(flow_repo, monkeypatch, served):
    gitlab_fixture.setup(flow_repo, monkeypatch, served)
    close_once(monkeypatch, served, "closed")
    run, _ = to_ship(flow_repo)
    assert run.state["waiting"]["kind"] == "blocked"
    served.mrs[0]["state"] = "opened"
    approve(run, run.state["waiting"]["key"], by="me")
    assert go(flow_repo, run) == "done", run.state["waiting"]
    assert served.mrs[0]["draft"] is False
    assert len(flow_repo.events(run, "ci_not_watched")) == 1


def test_a_reply_that_is_still_a_draft_stops_the_run(flow_repo, monkeypatch, served):
    gitlab_fixture.setup(flow_repo, monkeypatch, served)
    before_ci(monkeypatch, lambda: served.reply("PUT", MR_PATH, 200, dict(served.mrs[0])))  # GitLab keeps the draft
    run, status = to_ship(flow_repo)
    assert status != "done"
    waiting = run.state["waiting"]
    assert waiting["kind"] == "blocked"
    assert f"could not be marked ready: {gitlab_http.MESSAGES['refused']}" in waiting["summary"]
    assert title_writes(served) and not flow_repo.events(run, "pr_marked_ready")


def test_never_merges(flow_repo, monkeypatch, served):
    gitlab_fixture.setup(flow_repo, monkeypatch, served, patch={"ci": {"auto_merge": ["feature"]}})
    real = ci_lane.CILane.run_ci
    passes = []

    def twice(lane, phase, step, key):
        first = real(lane, phase, step, key)
        before = len(served.requests)
        second = real(lane, phase, step, key)  # as after a runner that died before the step was settled
        passes.append((first, second, len(served.requests) - before))
        return second

    monkeypatch.setattr(ci_lane.CILane, "run_ci", twice)
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert passes == [("done", "done", 0)]
    assert not [r for r in served.requests if r["path"].endswith("/merge")]
    assert not flow_repo.events(run, "auto_merge_skipped") and not flow_repo.events(run, "pr_merged")


def test_ci_evidence_without_validate(flow_repo, monkeypatch, served):
    gitlab_fixture.setup(flow_repo, monkeypatch, served, patch={"verify": {"evidence": "ci", "ci_checks": ["ci"]}})
    run, status = to_ship(flow_repo)
    assert status != "done"
    assert "There is no CI evidence for the pushed commit" in run.state["waiting"]["summary"]
    assert served.mrs[0]["draft"] is True and title_writes(served) == []
    assert not flow_repo.events(run, "pr_marked_ready")


def test_the_merge_state_may_stay_unknown(flow_repo, monkeypatch, served):
    gitlab_fixture.setup(flow_repo, monkeypatch, served)
    monkeypatch.setattr(served, "_view", lambda mr: {**mr, "detailed_merge_status": "checking"})
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert served.mrs[0]["draft"] is False


def test_ci_lines():
    rounds = [{"type": "ci_round", "round": 1, "note": "fixed and pushed"}]
    older = {"type": "ci_not_watched", "sha": "a" * 40, "reason": "gitlab"}
    newer = {"type": "ci_not_watched", "sha": "b" * 40, "reason": "gitlab_enterprise"}
    assert pr_ci_lines.ci_lines(rounds) == ["- round 1: fixed and pushed"]
    assert pr_ci_lines.ci_lines([older, *rounds, newer]) == [
        "- round 1: fixed and pushed", f"- {not_watched('b' * 40)}"]
    assert pr_ci_lines.ci_lines([{"type": "ci_not_watched", "sha": "c" * 40, "reason": "azure_repos"}]) == []
