"""CI on Azure Repos, end to end: a whole `feature` run against `fake_ado` and the real `forge_azure` (issue-158, slice
A4, tests of the proposal's sections 4 to 9). A draft pull request's build is queued by the runner, a failing build is
fixed (or run again), a build Azure refuses to queue publishes the draft with a `[WIP]` title, `verify.evidence: ci`
reads the builds' parameters for the pushed commit, a conflicting pull request is synced and queued again, and a
hostile reply never crashes the run. Every test ends by proving the token reached no file, argv, request body or agent
environment."""

from __future__ import annotations

import json

import pytest
from azure_fixture import setup
from conftest import land_on_origin
from fake_ado import FakeAdo
from test_azure_repos_run import PULL, WATCH_AT_FINISH, WATCH_PIPE, assert_no_leaks, head_of, only_pr, to_ship
from test_ci import AT_FINISH

from agentflow import ci_lane
from agentflow.state import Run

FIX = "ship/ci/fix-1"
FIXED = {"write": {"fixed.txt": "ok\n"}, "result": {"status": "done", "summary": "fixed"}}
FAILED_TASK = {"type": "Task", "result": "failed", "name": "build", "log": {"id": 11, "lineCount": 2}}
# the builds appear at once, so only the evidence's wait (and the conflict's) is short: a fraction of a minute
QUICK = {**AT_FINISH, "ci": {**AT_FINISH["ci"], "appear_min": 0.01, "timeout_min": 1}}
EVIDENCE = {"verify": {"evidence": "ci", "ci_checks": ["ci"]}}
PUSHERS = ("pr_opened", "pr_updated", "ci_round", "base_synced")


@pytest.fixture
def ado():
    with FakeAdo() as fake:
        yield fake


def kinds(run: Run, *types: str) -> list[dict]:
    return [e for e in run.events.read() if e["type"] in types]


def pushed(run: Run) -> str:
    """The sha the runner pushed last, as the `ci` step reads it from the log."""
    return [e["sha"] for e in kinds(run, *PUSHERS) if e.get("sha")][-1]


def seq(run: Run, etype: str, index: int = 0) -> int:
    return kinds(run, etype)[index]["seq"]


def patches(fake: FakeAdo) -> list[dict]:
    return [json.loads(r["body"]) for r in fake.requests if r["method"] == "PATCH" and r["path"] == PULL]


def test_draft_build_fails_fixed_and_passes(flow_repo, ado, monkeypatch):
    setup(flow_repo, monkeypatch, ado, patch=WATCH_AT_FINISH)
    state = ado.repos(head=head_of(flow_repo))
    state.add_policy("ci", results=("failed", "succeeded"))
    state.timeline(1000, [FAILED_TASK])
    state.log(1000, 11, ["compiling", "boom at line 7"])
    run, status = to_ship(flow_repo, acts={FIX: [FIXED]})
    assert status == "done", run.state["waiting"]
    first, second = kinds(run, "ci_queued")
    finish_sha = [e["sha"] for e in kinds(run, "pr_opened", "pr_updated") if e.get("sha")][-1]
    assert first["sha"] == finish_sha and first["why"] == "draft" and first["name"] == "ci"
    [fix] = kinds(run, "ci_round")
    assert fix["action"] == "fix" and "boom at line 7" in fix["tail"] and fix["sha"] != finish_sha
    call = next(c for c in flow_repo.calls() if c["step"] == FIX)
    assert any("boom at line 7" in argument for argument in call["argv"])  # the fix session was told what failed
    assert second["sha"] == fix["sha"]  # the fix's own commit is queued, not the first one again
    [ready] = kinds(run, "pr_marked_ready")
    assert first["seq"] < fix["seq"] < second["seq"] < ready["seq"]
    [create] = [r for r in ado.requests if r["method"] == "POST" and r["path"] == PULL.rsplit("/", 1)[0]]
    assert json.loads(create["body"])["isDraft"] is True  # opened as a draft ...
    assert [p for p in patches(ado) if p.get("isDraft") is False] == [patches(ado)[-1]]  # ... and made ready once, last
    assert only_pr(state)["isDraft"] is False
    assert sorted(b["parameters"] for b in state.builds.values()) == sorted(
        json.dumps({"system.pullRequest.sourceCommitId": sha}) for sha in (finish_sha, fix["sha"]))
    assert_no_leaks(flow_repo, ado)


def test_refused_requeue_takes_wip_path(flow_repo, ado, monkeypatch):
    setup(flow_repo, monkeypatch, ado, patch=WATCH_AT_FINISH)
    state = ado.repos(head=head_of(flow_repo))
    prefix = state.add_policy("ci")
    state.refuse(prefix, 403)
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    [refused] = kinds(run, "ci_queue_refused")
    assert refused["status"] == 403 and refused["name"] == "ci" and "early" not in refused
    [published] = kinds(run, "ci_wip_published")
    assert refused["seq"] < published["seq"] < seq(run, "pr_marked_ready")
    assert not kinds(run, "ci_queued")  # Azure builds the published pull request itself
    titles = [p["title"] for p in patches(ado) if "title" in p]
    assert titles[0] == "[WIP] feature: demo" and titles[-1] == "feature: demo"
    last = patches(ado)[-1]
    assert last["title"] == "feature: demo" and last["isDraft"] is False
    pull = only_pr(state)
    assert pull["title"] == "feature: demo" and pull["isDraft"] is False
    [build] = state.builds.values()  # the published pull request's build is the one that passed
    assert build["result"] == "succeeded"
    assert_no_leaks(flow_repo, ado)


def test_evidence_from_parameters(flow_repo, ado, monkeypatch):
    setup(flow_repo, monkeypatch, ado, patch={**QUICK, **EVIDENCE})
    state = ado.repos(head=head_of(flow_repo))
    state.add_policy("ci")
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    [evidence] = kinds(run, "ci_evidence")
    assert evidence["sha"] == pushed(run)
    [row] = evidence["checks"]
    assert row["name"] == "ci" and row["app"] == "azure-pipelines" and row["conclusion"] == "success"
    assert evidence["seq"] < seq(run, "pr_marked_ready")
    assert not kinds(run, "ci_evidence_missing", "ci_local_verified")
    assert_no_leaks(flow_repo, ado)


@pytest.mark.parametrize("parameters, unproven", [(None, ["ci"]), ("other", None)])
def test_evidence_rejects_other_sha_or_no_parameters(flow_repo, ado, monkeypatch, parameters, unproven):
    setup(flow_repo, monkeypatch, ado, patch={**QUICK, **EVIDENCE})
    state = ado.repos(head=head_of(flow_repo))
    # no build policy: the pull request's `ci` status passes the watch, and the evidence has to come from a build
    state.post_status(1, "", "ci", "succeeded")
    named = None if parameters is None else json.dumps({"system.pullRequest.sourceCommitId": "b" * 40})
    state.add_build(1, parameters=named, name="ci")
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    [missing] = kinds(run, "ci_evidence_missing")
    assert missing["sha"] == pushed(run) and missing["missing"] == ["ci"]
    assert missing.get("unproven") == unproven  # only a build that names no commit at all is `unproven`
    assert not kinds(run, "ci_evidence")
    [local] = kinds(run, "ci_local_verified")  # the full local run of the verify gates stands in for the evidence
    assert local["sha"] == pushed(run) and local["seq"] < seq(run, "pr_marked_ready")
    assert_no_leaks(flow_repo, ado)


def test_conflicting_pr_syncs_and_requeues(flow_repo, ado, monkeypatch, tmp_path):
    setup(flow_repo, monkeypatch, ado, patch=QUICK)
    state = ado.repos(head=head_of(flow_repo))
    state.add_policy("ci")
    first: dict = {}
    real = ci_lane.CILane._wait

    def wait(lane, key, url, **kwargs):
        """The target moves on before the watch's first poll, so the sync has something to merge."""
        if not first:
            first["head"] = lane._pushed_sha()
            land_on_origin(flow_repo, tmp_path, {"docs/later.md": "later\n"})
        return real(lane, key, url, **kwargs)

    def pull(request):
        """The pull request conflicts once the watch starts, until the branch moves (the sync's push)."""
        pr = dict(state.prs[1])
        head = head_of(flow_repo)(str(pr["sourceRefName"]).removeprefix("refs/heads/"))
        pr["lastMergeSourceCommit"] = {"commitId": head}
        if first and head == first["head"]:
            pr["mergeStatus"] = "conflicts"
        return pr

    ado.reply("GET", PULL, 200, pull)
    monkeypatch.setattr(ci_lane.CILane, "_wait", wait)
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    [synced] = kinds(run, "ci_synced")
    assert synced["reason"] == "conflicts" and synced["sha"] != first["head"]
    [queued] = kinds(run, "ci_queued")  # nothing is queued for a conflicting pull request: only the synced head
    assert queued["sha"] == synced["sha"] and queued["why"] == "draft"
    assert synced["seq"] < queued["seq"] < seq(run, "pr_marked_ready")
    assert only_pr(state)["isDraft"] is False
    assert_no_leaks(flow_repo, ado)


def test_hostile_replies_never_crash(flow_repo, ado, monkeypatch):
    setup(flow_repo, monkeypatch, ado, patch={**QUICK, **EVIDENCE})
    state = ado.repos(head=head_of(flow_repo))
    state.add_policy("ci", results=("failed", "succeeded"))
    for hostile in ("[" * 10000 + "]" * 10000, json.dumps({"system.pullRequest.sourceCommitId": "x" * (1 << 20)}),
                    "not json {"):
        state.add_build(1, parameters=hostile, result="succeeded")  # builds 1000 to 1002; the policy's start at 1003
    state.timeline(1003, "x")  # `records` is a string, not a list
    state.post_status(1, "ext", "scan", "succeeded", "javascript:x")
    run, status = to_ship(flow_repo, acts={FIX: [FIXED]})
    assert status in ("done", "waiting_human"), run.state["waiting"]
    assert "Traceback" not in json.dumps(run.events.read())
    assert kinds(run, "ci_round") and (status != "done" or kinds(run, "pr_marked_ready"))
    assert_no_leaks(flow_repo, ado)


def test_flake_requeued(flow_repo, ado, monkeypatch):
    setup(flow_repo, monkeypatch, ado, patch=WATCH_AT_FINISH)
    state = ado.repos(head=head_of(flow_repo))
    state.add_policy("ci", results=("failed", "succeeded"))
    run, status = to_ship(flow_repo)  # the fix session writes nothing: no code to change
    assert status == "done", run.state["waiting"]
    first, again = kinds(run, "ci_queued")
    assert first["why"] == "draft" and again["why"] == "rerun" and again["sha"] == first["sha"]
    [round_] = kinds(run, "ci_round")
    assert round_["action"] == "rerun" and round_["failed"] == ["ci"]
    assert "ship/ci/fix-1" in [c["step"] for c in flow_repo.calls()]  # the fix session ran, and changed nothing
    assert first["seq"] < again["seq"] < round_["seq"] < seq(run, "pr_marked_ready")
    assert len(state.builds) == 2 and only_pr(state)["isDraft"] is False
    assert_no_leaks(flow_repo, ado)


def test_early_draft_queued_once(flow_repo, ado, monkeypatch):
    setup(flow_repo, monkeypatch, ado, patch=WATCH_PIPE)  # the shipped `ci.early_pr_after`: a draft before `finish`
    state = ado.repos(head=head_of(flow_repo))
    state.add_policy("ci")
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    [queued] = kinds(run, "ci_queued")  # `finish` changed nothing, so the `ci` step queues nothing for that sha
    assert queued["why"] == "early" and queued["key"].endswith("/early_pr")
    [updated] = kinds(run, "pr_updated")
    assert updated["sha"] == queued["sha"] and queued["seq"] < updated["seq"]
    assert len(state.builds) == 1
    assert only_pr(state)["isDraft"] is False
    assert_no_leaks(flow_repo, ado)


def test_early_queue_refused_is_no_stop_and_no_wip(flow_repo, ado, monkeypatch):
    setup(flow_repo, monkeypatch, ado, patch=WATCH_PIPE)
    state = ado.repos(head=head_of(flow_repo))
    prefix = state.add_policy("ci")
    state.refuse(prefix, 400)  # the early queue only; the `ci` step's later queue is answered
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    [refused] = kinds(run, "ci_queue_refused")
    assert refused["early"] is True and refused["status"] == 400 and refused["key"].endswith("/early_pr")
    assert not kinds(run, "ci_wip_published", "hitl_raised")
    assert [e for e in kinds(run, "pr_opened") if e.get("early")]  # it was the early draft that was refused
    [queued] = kinds(run, "ci_queued")  # the `ci` step asks again, and Azure takes it
    assert queued["why"] == "draft" and queued["key"] == "ship/ci" and queued["seq"] > refused["seq"]
    assert [p for p in patches(ado) if "title" in p and str(p["title"]).startswith("[WIP]")] == []
    assert only_pr(state)["isDraft"] is False
    assert_no_leaks(flow_repo, ado)
