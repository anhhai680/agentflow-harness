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
from test_git_auth import _recording
from test_gitlab_run import (
    ENV_GATE,
    KINDS,
    Died,
    assert_no_token,
    assert_ready,
    before_ci,
    quick_lines,
    watch_agent_env,
)

from agentflow import ci_evidence, ci_lane
from agentflow.ci_gitlab_lane import host_name, job_word, none_yet
from agentflow.hitl import approve
from agentflow.state import Run

FIX = "ship/ci/fix-1"
IMPL = "build/build/task-1/implement"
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


def test_a_skipped_pipeline_stops_with_its_own_reason(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served)
    served.plan(state(status="skipped"))
    run, _ = to_ship(flow_repo)
    summary = assert_stopped(flow_repo, run, served)
    pipeline = served._view(served.mrs[0])["head_pipeline"]["id"]
    assert f"GitLab's pipeline {pipeline} was skipped and has no jobs after 2 minutes." in summary
    assert "reported no pipeline" not in summary and "token's role" not in summary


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
def test_a_listed_lane_loads_no_github_module(flow_repo, monkeypatch, served, review):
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
    # the child has no settled merged PRs of its own, so the merge stops at the `revert_rate` door
    [skip] = flow_repo.events(run, "auto_merge_skipped")
    assert skip["reason"] == "revert_rate" and not flow_repo.events(run, "pr_merged")
    assert not [r for r in served.requests if r["path"].endswith("/merge")]
    assert not gitlab_fixture.gh_log(flow_repo).exists()


# -- manual jobs and the retry (Design §4 and §7) ---------------------------------------------------------------------

STOP_KEY = "ship/ci"
NOTHING = {"result": {"status": "done", "summary": "không có gì để sửa"}}
FLAKE = {FIX: [NOTHING], "ship/ci/fix-2": [NOTHING], "ship/ci/fix-3": [NOTHING]}
WAITING = state(job("test"), job("deploy-review", "manual"))
MANUAL_TEXT = ("The pipeline waits for the manual job `deploy-review`, which agentflow never starts. Start it in GitLab, "
               "then approve this stop.")


def becomes(served, *states: dict) -> None:
    """The next moments of the one pipeline there is: what a person, or GitLab, does between two polls."""
    [run] = served._runs.values()
    run.moments, run.at = list(states), 0


def pipeline_id(served) -> int:
    return served._view(served.mrs[0])["head_pipeline"]["id"]


def pipeline_url(pipeline: int) -> str:
    return f"https://gitlab.com/fabrikam/platform/api/-/pipelines/{pipeline}"


def stop_of(run, kind: str) -> str:
    """The run waits for a person on a stop of `kind`, with the merge request's CI step; returns its text."""
    waiting = run.state["waiting"]
    assert waiting is not None and (waiting["kind"], waiting["key"]) == (kind, STOP_KEY), waiting
    assert not waiting["questions"]
    return waiting["summary"]


def manual_stops(flow, run) -> list[dict]:
    return [e for e in flow.events(run, "hitl_raised") if e["kind"] == "ci_manual_job"]


def seen_names(flow, run) -> list[list[str]]:
    return [[one["name"] for one in e["jobs"]] for e in flow.events(run, "ci_manual_seen")]


def approve_and_go(flow, run) -> str:
    approve(run, STOP_KEY, by="me")
    return go(flow, run)


def test_a_manual_job_stops_the_run(flow_repo, monkeypatch, served):
    polls = watched(flow_repo, monkeypatch, served)
    served.plan(WAITING)
    run, status = to_ship(flow_repo)
    assert status != "done"
    summary = stop_of(run, "ci_manual_job")
    assert f"{MANUAL_TEXT} Pipeline: {pipeline_url(pipeline_id(served))}" in summary
    assert served.mrs[0]["draft"] is True and not flow_repo.events(run, "pr_marked_ready")
    assert polls.count == 2  # two polls in a row agree
    [seen] = flow_repo.events(run, "ci_manual_seen")
    assert seen["pipeline"] == pipeline_id(served) and seen_names(flow_repo, run) == [["deploy-review"]]
    assert seen["seq"] < manual_stops(flow_repo, run)[0]["seq"]


def test_a_person_starts_it_and_approves(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served)
    served.plan(WAITING)
    run, _ = to_ship(flow_repo)
    stop_of(run, "ci_manual_job")
    approve_and_go(flow_repo, run)  # not started: it stops again
    stop_of(run, "ci_manual_job")
    assert len(manual_stops(flow_repo, run)) == 2 and len(flow_repo.events(run, "ci_manual_seen")) == 1
    becomes(served, state(job("test"), job("deploy-review")))
    assert approve_and_go(flow_repo, run) == "done", run.state["waiting"]
    assert_ready(served)


def test_a_person_acts_between_two_polls(flow_repo, monkeypatch, served):
    polls = watched(flow_repo, monkeypatch, served)
    running = state(job("test"), job("deploy-review", "running"))
    served.plan(WAITING, WAITING, running, state(job("test"), job("deploy-review")))
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert polls.count == 3 and not manual_stops(flow_repo, run)
    assert seen_names(flow_repo, run) == [["deploy-review"]]
    assert_ready(served)


def test_approving_while_the_job_runs_waits_for_it(flow_repo, monkeypatch, served):
    polls = watched(flow_repo, monkeypatch, served)
    served.plan(WAITING)
    run, _ = to_ship(flow_repo)
    stop_of(run, "ci_manual_job")
    running = state(job("test"), job("deploy-review", "running"))
    becomes(served, running, running, running, state(job("test"), job("deploy-review")))
    before = polls.count
    assert approve_and_go(flow_repo, run) == "done", run.state["waiting"]
    assert polls.count - before == 3 and len(manual_stops(flow_repo, run)) == 1


def test_a_second_manual_job_later(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served)
    served.plan(state(job("test"), job("deploy-review", "manual"), job("deploy-prod", "created")))
    run, _ = to_ship(flow_repo)
    assert "`deploy-prod`" not in stop_of(run, "ci_manual_job")
    becomes(served, state(job("test"), job("deploy-review"), job("deploy-prod", "manual")))
    approve_and_go(flow_repo, run)
    summary = stop_of(run, "ci_manual_job")
    assert "the manual job `deploy-prod`, which" in summary and "`deploy-review`" not in summary
    assert seen_names(flow_repo, run) == [["deploy-review"], ["deploy-prod"]]


def test_several_manual_jobs_are_one_sentence(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served)
    served.plan(state(job("one`x", "manual"), job("two\n/merge", "manual")))
    run, _ = to_ship(flow_repo)
    summary = stop_of(run, "ci_manual_job")
    assert ("The pipeline waits for the manual job `onex` and the manual job `two/merge`, which agentflow never "
            "starts. Start them in GitLab, then approve this stop.") in summary


def test_the_runner_never_settles_it(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served, patch={
        "autonomy": {"residual_findings": "carry", "answer_recommended": True,
                     "resolve_kinds": {"ci_manual_job": 2, "blocked": 2}},
        "phases": {"ship": {"resolve": True}}})
    served.plan(WAITING)
    run, status = to_ship(flow_repo)
    assert status != "done"
    stop_of(run, "ci_manual_job")
    [stop] = manual_stops(flow_repo, run)
    assert stop["human_only"] is True and stop["notified"] is True
    assert not [e for e in flow_repo.events(run, "resolve_started") if e["key"] == STOP_KEY]


def test_a_manual_job_in_a_child(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served)
    child = state(job("approve", "manual"), job("extra", "manual", allow=True))
    served.plan(state(job("test"), job("deploy", "running", child=child)))
    run, _ = to_ship(flow_repo)
    summary = stop_of(run, "ci_manual_job")
    [seen] = flow_repo.events(run, "ci_manual_seen")
    assert seen["pipeline"] != pipeline_id(served)  # the child's own id
    assert ("The pipeline waits for the manual job `approve` in the child pipeline of `deploy`, which agentflow never "
            f"starts. Start it in GitLab, then approve this stop. Pipeline: {pipeline_url(seen['pipeline'])}") in summary
    assert "`extra`" not in summary


@pytest.mark.parametrize("evidence, names, stops", [
    ("ci", ["test", "smoke"], True), ("local", ["smoke"], False), ("ci", ["test"], False)])
def test_an_optional_manual_job_named_as_evidence(flow_repo, monkeypatch, served, evidence, names, stops):
    watched(flow_repo, monkeypatch, served, patch={"verify": {"evidence": evidence, "ci_checks": names}})
    served.plan(state(job("test"), job("smoke", "manual", allow=True)))
    run, status = to_ship(flow_repo)
    if stops:
        assert "the manual job `smoke`" in stop_of(run, "ci_manual_job")
        assert served.mrs[0]["draft"] is True
    else:
        assert status == "done", run.state["waiting"]
        assert not manual_stops(flow_repo, run)
        assert_ready(served)


def test_a_failure_is_fixed_before_a_manual_job(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served)
    served.plan(state(job("test", "failed"), job("deploy-review", "manual"), status="manual"))
    run, status = to_ship(flow_repo, {FIX: [change()]})
    assert status == "done", run.state["waiting"]
    [round_] = flow_repo.events(run, "ci_round")
    assert round_["action"] == "fix" and round_["failed"] == ["test"]
    assert not manual_stops(flow_repo, run)


def test_a_stop_during_the_watch_ends_the_hold(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served, patch={"ci": {**TIMED["ci"], "timeout_min": 1, "watch_max_h": 1}})
    running = state(job("test", "running"))
    served.plan(running, running, running, running, WAITING)
    run, _ = to_ship(flow_repo)
    stop_of(run, "ci_manual_job")
    [_held] = flow_repo.events(run, "run_held")
    [ended] = flow_repo.events(run, "run_hold_ended")
    assert ended["seq"] < manual_stops(flow_repo, run)[0]["seq"]


@pytest.mark.parametrize("status", ["failed", "canceled"])
def test_a_flake_is_retried_once_per_pipeline(flow_repo, monkeypatch, served, status):
    watched(flow_repo, monkeypatch, served)
    served.plan(state(job("test", status), job("lint", status)))
    served.after_retry(state(job("test"), job("lint")))
    run, result = to_ship(flow_repo, FLAKE)
    assert result == "done", run.state["waiting"]
    assert served.retried == [pipeline_id(served)]
    [round_] = flow_repo.events(run, "ci_round")
    assert round_["action"] == "rerun"
    assert_ready(served)


def test_a_cancelled_pipeline_that_stays_cancelled_stops(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served)
    served.plan(state(job("test", "canceled")))
    run, _ = to_ship(flow_repo, FLAKE)
    assert_stopped(flow_repo, run, served)
    assert served.retried == [pipeline_id(served)] * int(flow_repo.cfg.ci["rerun_rounds"])


@pytest.mark.parametrize("replaced", [False, True])
@pytest.mark.parametrize("status, word", [("failed", "failed"), ("canceled", "was cancelled")])
@pytest.mark.parametrize("child", [False, True])
def test_a_started_manual_job_that_failed_is_not_retried(flow_repo, monkeypatch, served, child, status, word,
                                                         replaced):
    watched(flow_repo, monkeypatch, served)
    name = "approve" if child else "deploy-review"
    if child:
        served.plan(state(job("test"), job("deploy", "running", child=state(job(name, "manual")))))
        after = state(job("test"), job("deploy", "failed", child=state(job(name, status))))
    else:
        served.plan(WAITING)
        after = state(job("test"), job(name, status))
    run, _ = to_ship(flow_repo, FLAKE)
    stop_of(run, "ci_manual_job")
    becomes(served, after)
    if replaced:  # the runner's process was replaced: only the state directory is left
        run = Run.load(flow_repo.root, run.id)
    approve_and_go(flow_repo, run)
    assert (f"The manual job `{name}` {word} after a person started it. Retrying the pipeline could start it again, "
            "so agentflow did not.") in assert_stopped(flow_repo, run, served)
    assert served.retried == []
    assert not [e for e in flow_repo.events(run, "ci_round") if e["action"] == "rerun"]


def test_a_retry_that_gitlab_refuses(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served)
    served.plan(state(job("test", "failed")))
    monkeypatch.setattr(served, "_retry", lambda *args: _Reply(403, {"message": "403 Forbidden"}, {}))
    run, _ = to_ship(flow_repo, FLAKE)
    assert "Could not run the failed CI jobs again" in stop_of(run, "blocked")


def test_nothing_to_retry_still_uses_a_round(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served)
    served.plan(state(statuses=[job("outside", "failed")]))
    run, _ = to_ship(flow_repo, FLAKE)
    assert_stopped(flow_repo, run, served)
    assert [e["action"] for e in flow_repo.events(run, "ci_round")] == ["rerun"]
    assert served.retried == [] and not [r for r in served.requests if r["path"].endswith("/retry")]


# -- CI as the verify evidence (Design §8) ----------------------------------------------------------------------------


def evidence_of(*names: str) -> dict:
    return {"verify": {"evidence": "ci", "ci_checks": list(names)}}


def local_runs(flow, run) -> list[dict]:
    """The gate results the `ci` step recorded: the full local run that stands in for a check that never reported."""
    return [e for e in flow.events(run, "gate_result") if e["key"] == STOP_KEY]


def assert_the_local_run_stood_in(flow, run, served, missing: list[str]) -> dict:
    """The run is ready on a local pass of the pushed commit, not on CI's; returns the `ci_evidence_missing` event."""
    assert not flow.events(run, "ci_evidence")
    [event] = flow.events(run, "ci_evidence_missing")
    [local] = flow.events(run, "ci_local_verified")
    assert event["missing"] == missing
    assert event["sha"] == local["sha"] == branch_head(flow, served)
    assert local_runs(flow, run) and all(e["passed"] for e in local_runs(flow, run))
    assert_ready(served)
    return event


def test_a_named_job_is_the_evidence(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served, patch=evidence_of("test 1/2", "test 2/2"))
    served.plan(state(job("test 1/2"), job("test 2/2")))
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    [event] = flow_repo.events(run, "ci_evidence")
    assert event["sha"] == branch_head(flow_repo, served)
    assert [(c["name"], c["app"], c["conclusion"]) for c in event["checks"]] == [
        ("test 1/2", "gitlab-ci", "success"), ("test 2/2", "gitlab-ci", "success")]
    assert not flow_repo.events(run, "ci_local_verified") and local_runs(flow_repo, run) == []
    assert_ready(served)


def test_an_untied_pipeline_is_never_evidence(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served, patch=evidence_of("test"))
    real = ci_lane.CILane._evidence

    def evidence(lane, *args):  # the pipeline was tied while the checks were watched, and is not when they are read
        becomes(served, state(job("test"), sha=OTHER))
        return real(lane, *args)

    monkeypatch.setattr(ci_lane.CILane, "_evidence", evidence)
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    event = assert_the_local_run_stood_in(flow_repo, run, served, ["test"])
    assert event["unproven"] == [f"pipeline {pipeline_id(served)}"]


def test_an_outside_status_is_never_evidence(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served, patch=evidence_of("outside"))
    served.plan(state(job("test"), statuses=[job("outside")]))
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert "unproven" not in assert_the_local_run_stood_in(flow_repo, run, served, ["outside"])


def test_an_allowed_failure_does_not_meet_the_evidence(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served, patch=evidence_of("audit"))
    served.plan(state(job("test"), job("audit", "failed", allow=True, log="audit boom")))
    served.plan(state(job("test"), job("audit", allow=True)))  # the fix's commit
    run, status = to_ship(flow_repo, {FIX: [change()]})
    assert status == "done", run.state["waiting"]
    [round_] = flow_repo.events(run, "ci_round")
    assert round_["action"] == "fix" and round_["failed"] == ["audit"]
    assert "audit boom" in fix_prompt(flow_repo)
    [event] = flow_repo.events(run, "ci_evidence")
    assert event["sha"] == round_["sha"]
    assert_ready(served)


@pytest.mark.parametrize("changed, stands_in", [(".gitlab/ci/test.yml", False), ("src/app.yml", True)])
@pytest.mark.parametrize("kind", KINDS)
def test_a_change_to_the_ci_files_runs_the_full_suite(flow_repo, monkeypatch, served, kind, changed, stands_in):
    affected = {"gates": {"ok": {"affected": {"run": "true {paths}", "paths": ["**"]}}}}
    watched(flow_repo, monkeypatch, served, kind=kind, patch={**evidence_of("test"), **affected})
    build = {"write": {changed: "x: 1\n"}, "result": {"status": "done", "summary": "built"}}
    run, status = to_ship(flow_repo, {IMPL: [build]})
    assert status == "done", run.state["waiting"]
    results = [e for e in flow_repo.events(run, "gate_result") if e["gate"] == "ok" and not e.get("skipped")]
    tiers = {key: {e.get("tier", "full") for e in results if e["key"] == key}
             for key in ("verify/verify", "ship/finish")}
    # the verify step is affected under this evidence either way; `finish` owes the full run unless CI stands in
    assert tiers == {"verify/verify": {"affected"}, "ship/finish": set() if stands_in else {"full"}}
    assert ci_evidence.left_to_ci(run.events.read()) is stands_in
    fallbacks = flow_repo.events(run, "ci_evidence_fallback")
    if stands_in:
        assert fallbacks == [] and flow_repo.events(run, "ci_evidence")
    else:
        assert [(e["reason"], e["paths"]) for e in fallbacks] == [("ci_paths", [changed])]
        assert not flow_repo.events(run, "ci_evidence")


def test_a_fix_can_not_edit_the_ci_files(flow_repo, monkeypatch, served):
    watched(flow_repo, monkeypatch, served, patch=evidence_of("test"))
    served.plan(state(job("test", "failed")))
    run, status = to_ship(flow_repo, {FIX: [change(".gitlab-ci.yml")]})
    assert status != "done"
    waiting = run.state["waiting"]
    assert waiting["kind"] == "guard_violation" and ".gitlab-ci.yml" in waiting["summary"], waiting
    assert not flow_repo.events(run, "ci_round")
    assert branch_head(flow_repo, served) == pushed_shas(flow_repo, run)[-1]
    assert served.mrs[0]["draft"] is True


# -- proofs over one whole run: a failed job, a fix and a retry (Design "Security") -----------------------------------

ELSEWHERE = "https://elsewhere.invalid/other/project"
PROJECT_PATH = "/api/v4/projects/fabrikam%2Fplatform%2Fapi/"


def fixed_then_retried(flow, monkeypatch, served, *, patch: dict | None = None) -> Run:
    """A run to its ready MR past two failed pipelines: a fix is pushed for the first, the second is retried. Each has
    a job whose log prints the token, a child pipeline of another project and a commit status that links elsewhere."""
    watched(flow, monkeypatch, served, patch=patch)
    shown, pipelines = served._shown, served._pipelines
    monkeypatch.setattr(served, "_shown", lambda *args: {**shown(*args), "web_url": ELSEWHERE, "project_id": 99})
    # this project has no pipeline by a child's id
    monkeypatch.setattr(served, "_pipelines",
                        lambda: {ident: found for ident, found in pipelines().items() if found[1] is found[0].moment})
    failed = state(job("test", "failed", log=f"boom: token {gitlab_fixture.SENTINEL} refused"),
                   job("deploy", "failed", child=state(job("unit", "failed", log="child boom"))),
                   statuses=[{**job("outside", "failed"), "target_url": f"{ELSEWHERE}/-/jobs/7"}])
    served.plan(failed)
    served.plan(failed)
    served.after_retry(state(job("test"), job("deploy", child={})))
    run, status = to_ship(flow, {FIX: [change()], "ship/ci/fix-2": [NOTHING]})
    assert status == "done", run.state["waiting"]
    assert [e["action"] for e in flow.events(run, "ci_round")] == ["fix", "rerun"]
    assert served.retried
    assert_ready(served)
    return run


def test_a_ci_run_leaks_no_token(flow_repo, monkeypatch, served):
    watch_agent_env(monkeypatch)
    argvs: list[list[str]] = []
    with _recording(monkeypatch, argvs):
        run = fixed_then_retried(flow_repo, monkeypatch, served, patch=ENV_GATE)
    assert "boom: token [redacted] refused" in fix_prompt(flow_repo)  # the log did reach the session
    assert_no_token(flow_repo, run, served, argvs, token_files=[])


def test_a_ci_run_calls_no_gh(flow_repo, monkeypatch, served):
    fixed_then_retried(flow_repo, monkeypatch, served)
    log = gitlab_fixture.gh_log(flow_repo)
    assert not log.exists(), log.read_text(encoding="utf-8")
    subprocess.run(["sh", "-c", "gh probe"], check=False)  # the recorder does record
    assert log.read_text(encoding="utf-8") == "gh probe\n"


def test_a_ci_run_stays_in_its_project(flow_repo, monkeypatch, served):
    fixed_then_retried(flow_repo, monkeypatch, served)
    paths = [r["path"] for r in served.requests]
    assert [p for p in paths if p != "/api/v4/user" and not p.startswith(PROJECT_PATH)] == []
    assert any(p.endswith("/trace") for p in paths) and any(p.endswith("/retry") for p in paths)
    assert f"{ELSEWHERE}/-/jobs/7" in fix_prompt(flow_repo)  # the link was read, and only shown
