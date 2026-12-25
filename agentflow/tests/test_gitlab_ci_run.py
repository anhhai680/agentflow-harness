"""The `ci` step of a GitLab run, watched from the fake's plan: whole runs (issue-281, Design §1, §5 and §9).

Every pipeline is a `plan` of moments, and each poll of the watch moves them on by one (`gitlab_fixture.clock`). The
merge request shows the moment a sha's pipeline was made on first, when `finish` reads it, so a plan that must be seen
by the first poll starts with its first moment twice."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import gitlab_fixture
import pytest
from conftest import land_on_origin, run_git
from fake_gitlab import FakeGitLab, _Reply, job, state
from test_azure_repos_run import to_ship
from test_ci import change, go
from test_gitlab_run import KINDS, Died, assert_ready, before_ci, quick_lines

from agentflow import ci_lane
from agentflow.ci_gitlab_lane import host_name, job_word, none_yet
from agentflow.hitl import approve

FIX = "ship/ci/fix-1"
MR_URL = "https://gitlab.com/fabrikam/platform/api/-/merge_requests/1"
ORIGIN = "https://gitlab.com/fabrikam/platform/api.git"
OTHER = "b" * 40
ALLOWED_LINE = "- Allowed to fail, and failed: "
# No early draft: `finish` pushes the one sha the watch reads, so each plan belongs to a known push.
TIMED = {"ci": {"poll_s": 30, "appear_min": 2, "timeout_min": 30, "early_pr_after": ""}}


@pytest.fixture
def served():
    with FakeGitLab() as gitlab:
        yield gitlab


class Polls:
    """The polls so far: each one sleeps once, which takes the fake's pipelines one moment on."""

    def __init__(self, served: FakeGitLab, monkeypatch) -> None:
        self.count = 0
        tick = served.tick

        def counting() -> None:
            self.count += 1
            tick()

        monkeypatch.setattr(served, "tick", counting)


def watched(flow, monkeypatch, served, *, kind: str = "gitlab", patch: dict | None = None) -> Polls:
    """`flow` as a GitLab repository whose `ci` step runs on the fixture's clock."""
    gitlab_fixture.setup(flow, monkeypatch, served, kind=kind, patch={**TIMED, **(patch or {})})
    polls = Polls(served, monkeypatch)
    gitlab_fixture.clock(monkeypatch, served)
    return polls


def once_before_ci(monkeypatch, act) -> None:
    """Call `act(lane, key)` the first time the `ci` step starts."""
    real = ci_lane.CILane.run_ci
    done = []

    def run_ci(lane, phase, step, key):
        if not done:
            done.append(key)
            act(lane, key)
        return real(lane, phase, step, key)

    monkeypatch.setattr(ci_lane.CILane, "run_ci", run_ci)


def fix_prompt(flow) -> str:
    """Everything the fix session was given."""
    [call] = [c for c in flow.calls() if c["step"] == FIX]
    return "\n".join(call["argv"])


def pushed_shas(flow, run) -> list[str]:
    return [e["sha"] for e in run.events.read() if e["type"] in ("pr_opened", "pr_updated", "ci_round")
            and e.get("sha")]


def assert_stopped(flow, run, served) -> str:
    """The run stopped as `ci_failed` with the MR still a draft; returns the stop's text."""
    waiting = run.state["waiting"]
    assert waiting is not None and waiting["kind"] == "ci_failed", waiting
    assert served.mrs[0]["draft"] is True and not flow.events(run, "pr_marked_ready")
    return waiting["summary"]


def branch_head(flow, served) -> str:
    return run_git(flow.origin, "rev-parse", served.mrs[0]["source_branch"]).strip()


def push_to_branch(flow, tmp_path: Path, branch: str, *, merge_main: bool) -> str:
    """Somebody else pushes to `branch`: a merge of the target (the host's "Update branch") or a commit of their own."""
    clone = tmp_path / "somebody"
    run_git(tmp_path, "clone", "-q", str(flow.origin), str(clone))
    for name, value in (("user.name", "Somebody"), ("user.email", "somebody@example.com"), ("commit.gpgsign", "false")):
        run_git(clone, "config", name, value)
    run_git(clone, "checkout", "-q", branch)
    if merge_main:
        run_git(clone, "merge", "-q", "--no-ff", "-m", "Merge branch into the merge request",
                f"origin/{flow.cfg.project.fork_from}")
    else:
        (clone / "theirs.txt").write_text("theirs\n", encoding="utf-8")
        run_git(clone, "add", "-A")
        run_git(clone, "commit", "-q", "-m", "their commit")
    run_git(clone, "push", "-q", "origin", branch)
    return run_git(clone, "rev-parse", "HEAD").strip()


@pytest.mark.parametrize("kind", KINDS)
def test_a_failed_job_is_fixed_and_the_mr_is_ready(flow_repo, monkeypatch, served, kind):
    watched(flow_repo, monkeypatch, served, kind=kind)
    served.plan(state(job("test", "failed", log="boom: assert 1 == 2")))
    run, status = to_ship(flow_repo, {FIX: [change()]})
    assert status == "done", run.state["waiting"]
    [round_] = flow_repo.events(run, "ci_round")
    assert round_["action"] == "fix" and round_["failed"] == ["test"]
    assert "boom: assert 1 == 2" in fix_prompt(flow_repo)
    assert len(set(pushed_shas(flow_repo, run))) == 2 and pushed_shas(flow_repo, run)[-1] == round_["sha"]
    assert_ready(served)
    assert not [r for r in served.requests if r["path"].endswith("/merge")]


def test_no_pipeline_stops_the_run(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served)
    served.plan(None)
    run, _ = to_ship(flow_repo)
    summary = assert_stopped(flow_repo, run, served)
    assert (f"GitLab reported no pipeline for {MR_URL} after 2 minutes. If the project has one, check that the token's "
            "role may see pipelines.") in summary


def test_an_untied_pipeline_never_makes_it_ready(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served)
    served.plan(state(job("test"), sha=OTHER))
    run, _ = to_ship(flow_repo)
    summary = assert_stopped(flow_repo, run, served)
    pipeline = served._view(served.mrs[0])["head_pipeline"]["id"]
    assert (f"GitLab's pipeline {pipeline} did not test the pushed commit {branch_head(flow_repo, served)[:12]} "
            "after 2 minutes.") in summary


def test_a_pipeline_of_an_older_push_is_not_judged(flow_repo, monkeypatch, served):
    polls = watched(flow_repo, monkeypatch, served)
    real = served.head_of
    served.head_of = lambda branch: "c" * 40 if polls.count in (1, 2) else real(branch)  # the MR lags for two polls
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert polls.count == 3  # the older commit's pipeline passed all along
    assert_ready(served)


def test_a_commit_by_somebody_else_stops_the_run(flow_repo, monkeypatch, served, tmp_path):
    watched(flow_repo, monkeypatch, served)
    theirs: list[str] = []
    once_before_ci(monkeypatch, lambda lane, key: theirs.append(
        push_to_branch(flow_repo, tmp_path, lane.run.state["branch"], merge_main=False)))
    run, _ = to_ship(flow_repo)
    summary = assert_stopped(flow_repo, run, served)
    ours = flow_repo.events(run, "pr_opened")[-1]["sha"]
    assert f"GitLab still shows {MR_URL} at {theirs[0][:12]}, not the pushed {ours[:12]} after 2 minutes." in summary


def test_a_conflicting_mr_takes_the_conflict_path(flow_repo, monkeypatch, served, tmp_path):
    watched(flow_repo, monkeypatch, served)
    served.plan(state(job("test"), sha=OTHER))  # the pipeline of an older push is all a conflicting MR shows

    def conflict(lane, key) -> None:
        land_on_origin(flow_repo, tmp_path, {"docs/later.md": "later\n"})
        served.mrs[0]["has_conflicts"] = True

    once_before_ci(monkeypatch, conflict)
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    [synced] = flow_repo.events(run, "ci_synced")
    assert synced["reason"] == "conflicts"
    assert_ready(served)


def test_a_conflict_past_the_sync_rounds_names_gitlab(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served, patch={"ci": {**TIMED["ci"], "sync_rounds": 0}})
    served.plan(state(job("test"), sha=OTHER))
    once_before_ci(monkeypatch, lambda lane, key: served.mrs[0].update(has_conflicts=True))
    run, _ = to_ship(flow_repo)
    waiting = run.state["waiting"]
    assert waiting["kind"] == "blocked", waiting
    assert "GitLab runs no CI on a conflicting pull request." in waiting["summary"]


def test_the_words_of_each_host():
    assert [host_name(f) for f in ("github", "github_enterprise", "azure_repos", "gitlab", "gitlab_enterprise")] == [
        "GitHub", "GitHub", "GitHub", "GitLab", "GitLab Enterprise"]
    assert none_yet("azure_repos", "URL") == ("GitHub reported no checks for URL", "")
    assert [job_word(f) for f in ("github", "github_enterprise", "azure_repos", "gitlab_enterprise")] == [
        "a GitHub Actions job", "a GitHub Actions job", "an Azure Pipelines build", "a GitLab job"]


@pytest.mark.parametrize("statuses, polls_wanted", [("success", 4), ("failed", None)])
def test_statuses_alone_wait_for_a_pipeline(flow_repo, monkeypatch, served, statuses, polls_wanted):
    polls = watched(flow_repo, monkeypatch, served)
    served.plan(state(statuses=[job("outside", statuses)]))
    fixed_at: list[int] = []
    real = ci_lane.CILane._fix

    def fix(lane, *args):
        fixed_at.append(polls.count)
        return real(lane, *args)

    monkeypatch.setattr(ci_lane.CILane, "_fix", fix)
    run, status = to_ship(flow_repo, {FIX: [change()]})
    assert status == "done", run.state["waiting"]
    assert_ready(served)
    if polls_wanted is None:  # a failed status is acted on at the first poll
        assert fixed_at == [1]
        assert "Not a GitLab job, so no log: no link" in fix_prompt(flow_repo)
    else:  # passing ones pass only at `appear_min`: 4 polls of 30 s
        assert polls.count == polls_wanted and fixed_at == []


def test_a_pipeline_that_appears_after_the_statuses_is_watched(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served)
    early = state(statuses=[job("outside")])
    served.plan(early, early, state(job("test", "failed", log="late")))  # there at 1 minute
    run, status = to_ship(flow_repo, {FIX: [change()]})
    assert status == "done", run.state["waiting"]
    [round_] = flow_repo.events(run, "ci_round")
    assert round_["failed"] == ["test"]


def test_a_pipeline_between_two_states(flow_repo, monkeypatch, served):
    polls = watched(flow_repo, monkeypatch, served)
    created = state(status="created")
    served.plan(created, created, state(job("test"), status="running"), state(job("test")))
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert polls.count == 3
    assert not flow_repo.events(run, "ci_round")
    assert_ready(served)


def test_a_yaml_error_reaches_the_fix_session(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served)
    served.plan(state(yaml_errors="jobs:test config contains unknown keys: scrpt"))
    run, status = to_ship(flow_repo, {FIX: [change()]})
    assert status == "done", run.state["waiting"]
    [round_] = flow_repo.events(run, "ci_round")
    assert round_["failed"] == ["pipeline"]
    assert "config contains unknown keys: scrpt" in fix_prompt(flow_repo)


def allowed_lines(served) -> list[str]:
    return [line for line in served.mrs[0]["description"].splitlines() if line.startswith(ALLOWED_LINE)]


def test_an_allowed_failure_is_named(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served)
    failing = state(job("test"), job("lint-docs", "failed", allow=True), job("audit", "failed", allow=True),
                    job("audit", "failed", allow=True))
    served.plan(failing)
    once_before_ci(monkeypatch, lambda lane, key: served.mrs[0].update(state="closed"))  # ready fails, the watch passed
    run, _ = to_ship(flow_repo)
    assert run.state["waiting"]["kind"] == "blocked", run.state["waiting"]
    assert not flow_repo.events(run, "ci_round")
    [event] = flow_repo.events(run, "ci_allowed_failures")
    assert event["jobs"] == ["audit", "lint-docs"] and event["sha"] == branch_head(flow_repo, served)

    served.mrs[0]["state"] = "opened"
    approve(run, run.state["waiting"]["key"], by="me")
    assert go(flow_repo, run) == "done", run.state["waiting"]
    assert allowed_lines(served) == [f"{ALLOWED_LINE}`audit`, `lint-docs`"]
    assert len(flow_repo.events(run, "ci_allowed_failures")) == 1  # the same names are written once


def test_the_line_goes_when_a_later_push_fails_nothing(flow_repo, monkeypatch, served, tmp_path):
    watched(flow_repo, monkeypatch, served)
    served.plan(state(job("test"), job("audit", "failed", allow=True)))  # the next sha has the default, passing one
    once_before_ci(monkeypatch, lambda lane, key: served.mrs[0].update(state="closed"))
    run, _ = to_ship(flow_repo)
    assert run.state["waiting"]["kind"] == "blocked", run.state["waiting"]
    land_on_origin(flow_repo, tmp_path, {"docs/later.md": "later\n"})
    merged = push_to_branch(flow_repo, tmp_path, run.state["branch"], merge_main=True)
    served.mrs[0]["state"] = "opened"
    approve(run, run.state["waiting"]["key"], by="me")
    assert go(flow_repo, run) == "done", run.state["waiting"]
    events = flow_repo.events(run, "ci_allowed_failures")
    assert [e["jobs"] for e in events] == [["audit"], []] and events[-1]["sha"] == merged
    assert allowed_lines(served) == []


def test_a_job_name_can_do_no_harm(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served)
    served.plan(state(job("test"), job("a`b\n/merge 🚀", "failed", allow=True)))
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert allowed_lines(served) == [f"{ALLOWED_LINE}`ab/merge 🚀`"]
    texts = [value for r in served.requests if r["body"] for key, value in r["body"].items()
             if key in ("title", "description", "body")]
    assert texts and [line for text in texts for line in quick_lines(text)] == []


@pytest.mark.parametrize("elsewhere", [False, True])
def test_a_child_pipelines_logs_reach_the_fix_session(flow_repo, monkeypatch, served, elsewhere):
    watched(flow_repo, monkeypatch, served)
    child = {} if elsewhere else state(job("unit", "failed", log="child boom"))
    served.plan(state(job("deploy", "failed", child=child)))
    run, status = to_ship(flow_repo, {FIX: [change()]})
    assert status == "done", run.state["waiting"]
    prompt = fix_prompt(flow_repo)
    if elsewhere:
        assert "see the pipeline: https://gitlab.com/fabrikam/platform/api/-/pipelines/" in prompt
    else:
        assert "child boom" in prompt


def test_a_run_started_under_l2_goes_on(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served)

    def under_l2(lane, key) -> None:  # what L2's `ci` step wrote before it was stopped
        lane.run.emit("ci_not_watched", key=key, sha=lane._pushed_sha(), reason="gitlab")

    once_before_ci(monkeypatch, under_l2)
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert flow_repo.events(run, "ci_watching")
    assert "did not watch CI" not in served.mrs[0]["description"]
    assert_ready(served)


def test_a_network_error_is_no_verdict(flow_repo, monkeypatch, served):
    polls = watched(flow_repo, monkeypatch, served)
    running = state(job("test", "running"))
    served.plan(running, running, running, state(job("test")))
    real = served._take
    failed: list[int] = []

    def take(method, path, query, sent):
        if polls.count == 2 and not failed and path.endswith("/jobs"):
            failed.append(polls.count)
            return _Reply(500, {"message": "boom"}, {})
        return real(method, path, query, sent)

    monkeypatch.setattr(served, "_take", take)
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert failed == [2] and polls.count == 3
    assert not flow_repo.events(run, "ci_round")


# The `ci` step in a process of its own, to see what it imports.
STEP = """
import sys
from pathlib import Path
from agentflow import integrations_run
from agentflow.config import load_config
from agentflow.pipeline import RunOptions, advance
from agentflow.state import Run
integrations_run._origin_url = lambda repo: sys.argv[1]
run = Run.load(Path(sys.argv[2]), sys.argv[3])
status = advance(run, load_config(Path(sys.argv[4])), RunOptions())
print("RESULT", status, "agentflow.forge_github" in sys.modules)
"""


@pytest.mark.parametrize("review", [False, True])
def test_never_merges_even_when_listed(flow_repo, monkeypatch, served, review):
    gitlab_fixture.setup(flow_repo, monkeypatch, served,
                         patch={"ci": {"auto_merge": ["feature"]}, "vuln": {"dependency_review": review}})

    def die() -> None:
        raise Died

    with monkeypatch.context() as patched:
        before_ci(patched, die)
        runs: list = []
        with pytest.raises(Died):
            to_ship(flow_repo, on_start=runs.append)
    [run] = runs
    done = subprocess.run(
        [sys.executable, "-c", STEP, ORIGIN, str(flow_repo.root), run.id, str(flow_repo.cfg.path)],
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip().splitlines()[-1] == "RESULT done False", done.stdout + done.stderr
    run.refresh()
    assert_ready(served)
    assert flow_repo.events(run, "ci_watching")
    assert not flow_repo.events(run, "pr_merged") and not flow_repo.events(run, "auto_merge_skipped")
    assert not [r for r in served.requests if r["path"].endswith("/merge")]
    assert not gitlab_fixture.gh_log(flow_repo).exists()
