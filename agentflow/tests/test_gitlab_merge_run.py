"""A listed lane's run on a GitLab repository: the merge, and every way it is left to a person (issue-282)."""

from __future__ import annotations

from pathlib import Path

import gitlab_fixture
import pytest
from conftest import deep_merge, run_git
from fake_gitlab import FakeGitLab
from test_azure_repos_run import to_ship
from test_ci import go

from agentflow import ci_lane, forge_gitlab, gitlab_http, overlays
from agentflow.forge_gitlab import GitLabForge
from agentflow.hitl import approve

pytestmark = pytest.mark.usefixtures("eligible_rates")  # a lane that lists `ci.auto_merge` needs its revert rate

KINDS = ["gitlab", "gitlab_enterprise"]
PROJECT_PATH = "/api/v4/projects/fabrikam%2Fplatform%2Fapi"


@pytest.fixture
def served():
    with FakeGitLab() as gitlab:
        yield gitlab


def prepare(flow, monkeypatch, served, *, kind: str = "gitlab", method: str = "squash", patch: dict | None = None) -> None:
    """A GitLab repository whose `feature` lane merges with `method`."""
    merging = {"ci": {"auto_merge": ["feature"], "merge_method": method}}
    gitlab_fixture.setup(flow, monkeypatch, served, kind=kind, patch=deep_merge(merging, patch or {}))


def merges(served) -> list[dict]:
    """The body of each merge call."""
    return [r["body"] for r in served.requests if r["path"].endswith("/merge")]


def before_merge(monkeypatch, act) -> None:
    """Call `act()` each time `GitLabForge.merge` starts."""
    real = GitLabForge.merge

    def merge(self, *args, **kwargs):
        act()
        return real(self, *args, **kwargs)

    monkeypatch.setattr(GitLabForge, "merge", merge)


def skipped(flow, run) -> tuple[str, str]:
    """The reason and detail of the one `auto_merge_skipped`."""
    [event] = flow.events(run, "auto_merge_skipped")
    return event["reason"], event["detail"]


def releases(monkeypatch, started: list) -> list[tuple[bool, str]]:
    """A spy in place of `release_merged`: `(fetch, the run's status)` of each call."""
    calls: list[tuple[bool, str]] = []
    monkeypatch.setattr(ci_lane.claim_sync, "release_merged",
                        lambda cfg, repo, fetch=False: calls.append((fetch, started[0].refresh()["status"])))
    return calls


def on_branch(flow, run) -> str:
    return run_git(flow.origin, "branch", "--list", run.state["branch"]).strip()


def assert_left_ready(flow, served, run) -> None:
    [mr] = served.mrs
    assert mr["state"] == "opened" and mr["draft"] is False
    assert on_branch(flow, run) and not flow.events(run, "pr_merged")


def person_pushes(flow, tmp_path: Path, branch: str) -> str:
    clone = tmp_path / "person"
    run_git(tmp_path, "clone", "-q", str(flow.origin), str(clone))
    for name, value in (("user.name", "Person"), ("user.email", "person@example.com"), ("commit.gpgsign", "false")):
        run_git(clone, "config", name, value)
    run_git(clone, "checkout", "-q", branch)
    (clone / "person.txt").write_text("a person pushed\n", encoding="utf-8")
    run_git(clone, "add", "-A")
    run_git(clone, "commit", "-q", "-m", "a person pushes")
    run_git(clone, "push", "-q", "origin", branch)
    return run_git(clone, "rev-parse", "HEAD").strip()


# --------------------------------------------------------------------------- the merge


@pytest.mark.parametrize("kind", KINDS)
def test_a_listed_lane_merges(flow_repo, monkeypatch, served, kind):
    prepare(flow_repo, monkeypatch, served, kind=kind)
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    [merged] = flow_repo.events(run, "pr_merged")
    [body] = merges(served)
    assert body["sha"] == merged["sha"] == served.mrs[0]["sha"]
    assert served.mrs[0]["state"] == "merged"
    assert on_branch(flow_repo, run) == ""
    assert not flow_repo.events(run, "auto_merge_skipped") and not flow_repo.events(run, "merge_requested")
    assert not gitlab_fixture.gh_log(flow_repo).exists()


@pytest.mark.parametrize("method, project, squash, messages", [
    ("merge", "merge", False, ["merge_commit_message"]),
    ("merge", "rebase_merge", False, ["merge_commit_message"]),
    ("squash", "merge", True, ["merge_commit_message", "squash_commit_message"]),
    ("squash", "rebase_merge", True, ["merge_commit_message", "squash_commit_message"]),
    ("squash", "ff", True, ["squash_commit_message"]),
    ("rebase", "ff", False, []),
])
def test_each_method_merges(flow_repo, monkeypatch, served, method, project, squash, messages):
    prepare(flow_repo, monkeypatch, served, method=method)
    served.settings = {**served.settings, "merge_method": project}
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    [merged] = flow_repo.events(run, "pr_merged")
    trailer = flow_repo.cfg.project.commit_trailer
    assert trailer
    message = f"{served.mrs[0]['title']} (!1)\n\n{trailer}"
    assert merges(served) == [{"sha": merged["sha"], "should_remove_source_branch": False, "squash": squash,
                               **{field: message for field in messages}}]


@pytest.mark.parametrize("listed", [[], ["bug"]])
def test_an_unlisted_lane_never_merges(flow_repo, monkeypatch, served, listed):
    prepare(flow_repo, monkeypatch, served, patch={"ci": {"auto_merge": listed}})
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert_left_ready(flow_repo, served, run)
    assert merges(served) == [] and not flow_repo.events(run, "auto_merge_skipped")


# --------------------------------------------------------------------------- left for a person


@pytest.mark.parametrize("method, settings, reason, detail", [
    ("merge", {"merge_method": "ff", "squash_option": "default_off"}, "project_settings",
     "the project's `merge_method` is `ff`, which `ci.merge_method: merge` can't use"),
    ("squash", {"merge_method": "merge", "squash_option": "never"}, "project_settings",
     "the project's `squash_option` is `never`, which `ci.merge_method: squash` can't use"),
    ("squash", {"merge_method": "merge", "squash_option": "default_off", "merge_trains_enabled": True}, "merge_train",
     "the project uses merge trains (`merge_trains_enabled: true`)"),
    ("squash", {}, "unknown", "the project's `merge_method` is missing or has a value agentflow doesn't know"),
])
def test_settings_that_do_not_fit(flow_repo, monkeypatch, served, method, settings, reason, detail):
    prepare(flow_repo, monkeypatch, served, method=method)
    served.settings = settings
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert skipped(flow_repo, run) == (reason, detail)
    assert_left_ready(flow_repo, served, run)
    assert merges(served) == []


@pytest.mark.parametrize("method, project", [("merge", "merge"), ("rebase", "ff")])
def test_an_mr_set_to_squash_is_left(flow_repo, monkeypatch, served, method, project):
    prepare(flow_repo, monkeypatch, served, method=method)
    served.settings = {"merge_method": project, "squash_option": "default_on"}
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert skipped(flow_repo, run) == (
        "project_settings",
        f"GitLab would squash this merge request, which `ci.merge_method: {method}` doesn't ask for")
    assert_left_ready(flow_repo, served, run)
    assert merges(served) == []
    assert not [r for r in served.requests if r["method"] == "PUT" and "squash" in r["body"]]


def test_a_head_that_moved_before_the_call(flow_repo, monkeypatch, served, tmp_path):
    prepare(flow_repo, monkeypatch, served)
    moved: list[str] = []
    before_merge(monkeypatch,
                 lambda: moved.append(person_pushes(flow_repo, tmp_path, served.mrs[0]["source_branch"])))
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    [refused] = flow_repo.events(run, "auto_merge_refused")
    assert refused["head"] == moved[0]
    assert skipped(flow_repo, run) == ("head_moved", moved[0])
    assert merges(served) == [] and not flow_repo.events(run, "pr_merged")


def test_a_head_that_moved_as_the_call_was_refused(flow_repo, monkeypatch, served):
    prepare(flow_repo, monkeypatch, served)
    served.on_merge(409, body={"message": "SHA does not match HEAD of source branch"}, reads=())
    real = served.head_of

    def head_of(branch: str) -> str:  # another head from the moment the merge call arrived
        return "b" * 40 if any(r["path"].endswith("/merge") for r in served._requests) else real(branch)

    served.head_of = head_of
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    [refused] = flow_repo.events(run, "auto_merge_refused")
    assert refused["head"] == "b" * 40
    assert skipped(flow_repo, run) == ("head_moved", "b" * 40)
    assert len(merges(served)) == 1 and not flow_repo.events(run, "pr_merged")


@pytest.mark.parametrize("state, detail", [("merged", "MERGED"), ("closed", "CLOSED")])
def test_a_person_settled_it_first(flow_repo, monkeypatch, served, state, detail):
    prepare(flow_repo, monkeypatch, served)
    started: list = []
    released = releases(monkeypatch, started)

    def settle() -> None:
        served.mrs[0]["state"] = state
        released.clear()  # only what follows the merge's start counts

    before_merge(monkeypatch, settle)
    run, status = to_ship(flow_repo, on_start=started.append)
    assert status == "done", run.state["waiting"]
    assert skipped(flow_repo, run) == ("closed", detail)
    assert merges(served) == [] and not flow_repo.events(run, "pr_merged")
    if detail == "MERGED":
        assert released[0] == (True, "running")  # the skip's own call, while the step still runs
    else:
        assert released == []


@pytest.mark.parametrize("answer, text", [
    (401, forge_gitlab.MAY_NOT_MERGE.format(branch="next")),
    (405, forge_gitlab.NOT_NOW),
    (422, forge_gitlab.NOT_NOW),
])
def test_a_refused_merge_stops(flow_repo, monkeypatch, served, answer, text):
    prepare(flow_repo, monkeypatch, served)
    served.on_merge(answer, body={"message": "no"}, reads=())
    run, status = to_ship(flow_repo)
    assert status == "waiting_human"
    waiting = run.state["waiting"]
    url = flow_repo.events(run, "pr_opened")[0]["url"]
    assert waiting["kind"] == "merge_failed"
    assert f"{url} could not be merged (squash): {text}" in waiting["summary"]
    assert gitlab_http.MESSAGES["auth"] not in waiting["summary"]
    assert ("token" in waiting["summary"]) is (answer == 401)
    assert not flow_repo.events(run, "pr_merged") and not flow_repo.events(run, "auto_merge_skipped")
    watched = len(flow_repo.events(run, "ci_watching"))
    approve(run, waiting["key"], by="me")
    assert go(flow_repo, run) == "done", run.state["waiting"]
    assert len(flow_repo.events(run, "ci_watching")) == watched + 1
    assert len(merges(served)) == 2 and flow_repo.events(run, "pr_merged")


def test_an_unclear_answer_that_merged(flow_repo, monkeypatch, served):
    prepare(flow_repo, monkeypatch, served)
    served.on_merge(502, body={"message": "bad gateway"}, reads=("merged",))
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert flow_repo.events(run, "pr_merged") and len(merges(served)) == 1


class Died(BaseException):
    """The runner is gone."""


def test_a_runner_that_died_after_the_call(flow_repo, monkeypatch, served):
    prepare(flow_repo, monkeypatch, served)
    started: list = []
    released = releases(monkeypatch, started)
    real = GitLabForge.merge

    def dying(self, *args, **kwargs):
        real(self, *args, **kwargs)
        raise RuntimeError("the runner died after the merge call")

    monkeypatch.setattr(GitLabForge, "merge", dying)
    with pytest.raises(RuntimeError, match="runner died"):
        to_ship(flow_repo, on_start=started.append)
    [run] = started
    assert served.mrs[0]["state"] == "merged" and not flow_repo.events(run, "pr_merged")
    monkeypatch.setattr(GitLabForge, "merge", real)
    released.clear()
    assert go(flow_repo, run) == "done", run.state["waiting"]
    assert skipped(flow_repo, run) == ("closed", "MERGED")
    assert len(merges(served)) == 1
    assert released[0] == (True, "running")  # the claim is freed at once


@pytest.mark.parametrize("door", ["security_path", "excluded_path", "revert_rate", "human_override", "conformance"])
def test_every_door_still_holds(flow_repo, monkeypatch, served, door):
    prepare(flow_repo, monkeypatch, served)
    real = ci_lane.CILane.run_ci

    def run_ci(lane, phase, step, key):  # what holds by the time the `ci` step starts
        if door == "security_path":
            monkeypatch.setattr(overlays, "security_path", lambda cfg, ctx: True)
        elif door == "excluded_path":
            monkeypatch.setattr(ci_lane.CILane, "_excluded_changed", lambda self, sha: [".gitlab-ci.yml"])
        elif door == "revert_rate":
            monkeypatch.setattr(ci_lane.CILane, "_lane_rate", lambda self, name: None)
        elif door == "human_override":
            lane.run.emit("constraint_approved", by="me", key=key, sha=lane._pushed_sha(), gates=[])
        else:
            lane.run.emit("conformance_checked", key=key, tree="x", enforce="report", passed=False, missing=[])
        return real(lane, phase, step, key)

    monkeypatch.setattr(ci_lane.CILane, "run_ci", run_ci)
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert skipped(flow_repo, run)[0] == door
    assert_left_ready(flow_repo, served, run)
    assert merges(served) == []
    assert not [r for r in served.requests if r["path"] == PROJECT_PATH]
