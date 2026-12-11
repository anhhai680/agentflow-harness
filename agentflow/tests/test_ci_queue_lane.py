"""`CIQueueLane` (issue-158, section 4): queueing the build policies of a draft pull request on Azure Repos, the
`[WIP]` publish after a refusal, and the best-effort queue of the early draft. The forge is a `ScriptedForge`, so
these tests pin what the lane asks of it and what it records."""

from __future__ import annotations

import os

import pytest
from azure_ci_stub import ScriptedForge
from azure_fixture import setup
from fake_ado import FakeAdo
from test_azure_lane import AZURE
from test_ci import BIN, EARLY, PASS, URL, go, to_ship

from agentflow import forge
from agentflow.ci_queue_lane import CIQueueLane
from agentflow.forge import HostError, MergeState, Policy, Requeue
from agentflow.gitops import head

PR = "https://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/7"
S, T, S2 = "a" * 40, "b" * 40, "c" * 40
KEY, EARLY_KEY = "ship/ci", "verify/early_pr"
TITLE = "feature: crm"


def policy(n: int, *, expired: bool = False) -> Policy:
    return Policy(evaluation=f"{n:08x}-0000-0000-0000-000000000000", kind="build", name=f"build-{n}", state="pending",
                  expired=expired)


P1, P2 = policy(1), policy(2)


def merge_state(head_sha: str = S, *, draft: bool = True, mergeable: str = "MERGEABLE") -> MergeState:
    return MergeState(mergeable, "CLEAN", head_sha, TITLE, 7, "OPEN", draft=draft)


class Rig:
    """An `Executor` for a run at `ship/ci` whose last push was `S`, over one `ScriptedForge`."""

    def __init__(self, flow, scripted: ScriptedForge) -> None:
        self.flow = flow
        self.forge = scripted
        self.run = flow.new_run()
        self.run.emit("pr_updated", url=PR, key="ship/finish", sha=S)
        self.executor = flow.executor(self.run)

    def events(self, etype: str) -> list[dict]:
        return self.flow.events(self.run, etype)

    def queue(self, key: str = KEY) -> str:
        return self.executor.queue_builds(key, PR)

    def waiting(self) -> dict | None:
        self.run.refresh()
        return self.run.state["waiting"]


@pytest.fixture
def rig(flow_repo, monkeypatch):
    with FakeAdo() as ado:
        setup(flow_repo, monkeypatch, ado)
        scripted = ScriptedForge()
        monkeypatch.setattr(forge, "for_repo", lambda repo, cfg: scripted)
        yield Rig(flow_repo, scripted)


def test_queues_each_due_policy_once(rig):
    rig.forge.listed = [P2, P1]
    assert rig.queue() == "ok"
    queued = rig.events("ci_queued")
    assert [(e["evaluation"], e["name"], e["why"], e["sha"], e["key"]) for e in queued] == [
        (P1.evaluation, "build-1", "draft", S, KEY), (P2.evaluation, "build-2", "draft", S, KEY)]
    assert rig.queue() == "ok"
    assert len(rig.events("ci_queued")) == 2
    assert [call[1] for call in rig.forge.made("requeue")] == [P1.evaluation, P2.evaluation]


def test_expired_policy_requeued_up_to_max(rig):
    expired = policy(1, expired=True)
    rig.forge.listed = [expired, P2]
    for _ in range(5):
        assert rig.queue() == "ok"
    queued = rig.events("ci_queued")
    assert [e["why"] for e in queued if e["evaluation"] == expired.evaluation] == ["expired"] * 3
    assert [e["why"] for e in queued if e["evaluation"] == P2.evaluation] == ["draft"]
    assert len(rig.forge.made("requeue")) == 4


@pytest.mark.parametrize("state", [
    merge_state(T), merge_state(mergeable="CONFLICTING"), merge_state(draft=False)],
    ids=["head lags", "conflicting", "published"])
def test_nothing_while_head_lags_or_conflicting_or_not_a_draft(rig, state):
    rig.forge.listed = [P1]
    rig.forge.state = state
    assert rig.queue() == "ok"
    assert rig.forge.made("requeue") == [] and rig.events("ci_queued") == []
    rig.forge.state = merge_state()  # the next poll sees the draft at the pushed head
    assert rig.queue() == "ok"
    assert len(rig.events("ci_queued")) == 1


def test_nothing_after_a_wip_publish_and_the_pull_request_is_not_read(rig):
    rig.forge.listed = [P1]
    rig.run.emit("ci_wip_published", key=KEY, url=PR, sha=S)
    assert rig.queue() == "ok"
    assert rig.forge.calls == []


def test_pr_read_failure_is_no_verdict(rig):
    rig.forge.listed = [P1]
    rig.forge.state = HostError("Azure is down")
    assert rig.queue() == "ok"
    assert rig.events("ci_queued") == [] and rig.forge.made("requeue") == [] and rig.waiting() is None


def test_transient_records_nothing_then_queues(rig):
    rig.forge.listed = [P1]
    rig.forge.verdicts[P1.evaluation] = [Requeue("retry", 503), Requeue("queued")]
    assert rig.queue() == "ok"
    assert rig.events("ci_queued") == []
    assert rig.queue() == "ok"
    assert [e["evaluation"] for e in rig.events("ci_queued")] == [P1.evaluation]
    assert len(rig.forge.made("requeue")) == 2


def test_auth_stops_blocked(rig):
    rig.forge.listed = [P1]
    rig.forge.verdicts[P1.evaluation] = [HostError("the token was refused: auth text")]
    assert rig.queue() == "stopped"
    waiting = rig.waiting()
    assert waiting["kind"] == "blocked" and waiting["key"] == KEY
    assert "the token was refused: auth text" in waiting["summary"]
    assert rig.events("ci_queued") == []


def test_refusal_publishes_wip(rig):
    rig.forge.listed = [P1]
    rig.forge.verdicts[P1.evaluation] = [Requeue("refused", 403)]
    assert rig.queue() == "ok"
    refused = rig.events("ci_queue_refused")
    assert len(refused) == 1 and "early" not in refused[0]
    assert (refused[0]["key"], refused[0]["sha"], refused[0]["status"]) == (KEY, S, 403)
    assert (refused[0]["evaluation"], refused[0]["name"]) == (P1.evaluation, "build-1")
    assert rig.forge.made("publish_wip") == [("publish_wip", PR, f"[WIP] {TITLE}")]
    published = rig.events("ci_wip_published")
    assert len(published) == 1 and (published[0]["key"], published[0]["url"], published[0]["sha"]) == (KEY, PR, S)
    assert refused[0]["seq"] < published[0]["seq"]
    assert rig.queue() == "ok"
    assert len(rig.forge.made("requeue")) == 1 and len(rig.forge.made("publish_wip")) == 1


def test_queue_builds_ignores_ready_refusals(rig):
    """A refusal recorded after the pull request was published (`ready`) is not the draft's `[WIP]` fallback."""
    rig.forge.listed = [P1]
    rig.run.emit("ci_queue_refused", key=KEY, sha=S, evaluation=P1.evaluation, name="build-1", status=403, ready=True)
    assert rig.queue() == "ok"
    assert rig.forge.made("publish_wip") == [] and rig.events("ci_wip_published") == []
    assert [e["evaluation"] for e in rig.events("ci_queued")] == [P1.evaluation]  # the draft's queue went on as usual


def test_requeue_expired_records_the_requeue_and_never_publishes(rig):
    expired = policy(1, expired=True)
    rig.forge.listed = [expired, P2]  # P2 is not expired: only a blocking expired build is requeued after publish
    rig.run.emit("ci_queued", key=KEY, sha=S, evaluation=expired.evaluation, name="build-1", why="draft")
    rig.run.emit("ci_queued", key=KEY, sha=S, evaluation=P2.evaluation, name="build-2", why="draft")
    rig.executor.requeue_expired(KEY, PR, S)
    assert [call[1] for call in rig.forge.made("requeue")] == [expired.evaluation]
    again = [e for e in rig.events("ci_queued") if e["why"] == "expired"]
    assert [(e["evaluation"], e["sha"], e["key"]) for e in again] == [(expired.evaluation, S, KEY)]


def test_requeue_expired_stops_at_the_cap_and_skips_non_blocking(rig):
    expired = policy(1, expired=True)
    optional = Policy(evaluation=P2.evaluation, kind="build", name="build-2", state="pending", expired=True,
                      blocking=False)
    rig.forge.listed = [expired, optional]
    for _ in range(5):
        rig.executor.requeue_expired(KEY, PR, S)
    assert [call[1] for call in rig.forge.made("requeue")].count(optional.evaluation) == 0
    assert len(rig.events("ci_queued")) == 3  # QUEUE_MAX in all


def test_requeue_expired_refusal_is_ready_and_publishes_nothing(rig):
    expired = policy(1, expired=True)
    rig.forge.listed = [expired]
    rig.forge.verdicts[expired.evaluation] = [Requeue("refused", 403), Requeue("retry", 503)]
    rig.executor.requeue_expired(KEY, PR, S)
    rig.executor.requeue_expired(KEY, PR, S)
    [refused] = rig.events("ci_queue_refused")
    assert (refused["status"], refused["ready"], refused["sha"]) == (403, True, S)
    assert rig.events("ci_queued") == [] and rig.forge.made("publish_wip") == []


def test_requeue_expired_host_errors_never_raise(rig):
    expired = policy(1, expired=True)
    rig.forge.listed = HostError("Azure is down")
    rig.executor.requeue_expired(KEY, PR, S)
    rig.forge.listed = [expired]
    rig.forge.verdicts[expired.evaluation] = [HostError("the token was refused")]
    rig.executor.requeue_expired(KEY, PR, S)
    rig.forge.listed = None  # no evaluations yet
    rig.executor.requeue_expired(KEY, PR, S)
    assert rig.events("ci_queued") == [] and rig.waiting() is None


def test_failed_publish_blocks_and_retry_publishes(rig):
    rig.forge.listed = [P1]
    rig.forge.verdicts[P1.evaluation] = [Requeue("refused", 409)]
    rig.forge.publish_error = HostError("the pull request could not be updated")
    assert rig.queue() == "stopped"
    waiting = rig.waiting()
    assert waiting["kind"] == "blocked"
    assert waiting["summary"].startswith("Could not publish the pull request after Azure refused to queue its build")
    assert "the pull request could not be updated" in waiting["summary"]
    assert rig.events("ci_wip_published") == []
    rig.forge.publish_error = None
    assert rig.queue() == "ok"
    assert len(rig.events("ci_wip_published")) == 1
    assert len(rig.forge.made("requeue")) == 1  # published from the recorded refusal, with no new requeue
    assert len(rig.forge.made("publish_wip")) == 2


def test_queue_early(rig):
    rig.forge.listed = [P1]
    rig.executor.queue_early(EARLY_KEY, PR, S)
    queued = rig.events("ci_queued")
    assert len(queued) == 1 and queued[0]["why"] == "early" and queued[0]["key"] == EARLY_KEY
    assert queued[0]["sha"] == S and queued[0]["evaluation"] == P1.evaluation
    assert rig.queue() == "ok"  # the early queue counts for the same head under the `ci` step's key
    assert len(rig.forge.made("requeue")) == 1 and len(rig.events("ci_queued")) == 1


def test_queue_early_refusal_takes_no_fallback(rig):
    rig.forge.listed = [P1]
    rig.forge.verdicts[P1.evaluation] = [Requeue("refused", 400)]
    rig.executor.queue_early(EARLY_KEY, PR, S)
    refused = rig.events("ci_queue_refused")
    assert len(refused) == 1 and refused[0]["early"] is True and refused[0]["key"] == EARLY_KEY
    assert rig.forge.made("publish_wip") == [] and rig.events("ci_wip_published") == []
    assert rig.waiting() is None
    rig.run.emit("pr_updated", url=PR, key="ship/finish", sha=S2)  # `finish` pushed a new head
    rig.forge.state = merge_state(S2)
    assert rig.queue() == "ok"
    queued = rig.events("ci_queued")
    assert len(queued) == 1 and (queued[0]["why"], queued[0]["sha"]) == ("draft", S2)
    assert rig.forge.made("publish_wip") == [] and rig.events("ci_wip_published") == []


@pytest.mark.parametrize("fault, expected", [
    ("state", "the pull request could not be read"),
    ("requeue", "the token was refused"),
    ("policies", "boom"),
])
def test_queue_early_failures_never_stop(rig, fault, expected):
    rig.forge.listed = [P1]
    if fault == "state":
        rig.forge.state = HostError(expected)
    elif fault == "requeue":
        rig.forge.verdicts[P1.evaluation] = [HostError(expected)]
    else:
        rig.forge.listed = RuntimeError(expected)
    rig.executor.queue_early(EARLY_KEY, PR, S)
    failed = rig.events("early_pr_failed")
    assert len(failed) == 1 and failed[0]["phase"] == "verify" and failed[0]["queue"] is True
    assert failed[0]["reason"] == expected
    assert rig.waiting() is None and rig.events("ci_queued") == []


def test_queue_early_reason_is_cleaned(rig):
    rig.forge.listed = RuntimeError("two\nlines‮ hidden")
    rig.executor.queue_early(EARLY_KEY, PR, S)
    assert rig.events("early_pr_failed")[0]["reason"] == "two lines hidden"


def test_queue_early_nothing_listed(rig):
    rig.forge.listed = None
    rig.executor.queue_early(EARLY_KEY, PR, S)
    assert rig.events("ci_queued") == [] and rig.events("early_pr_failed") == []
    assert rig.forge.made("requeue") == []


class EarlyForge(ScriptedForge):
    def create_draft_pr(self, wt, base, branch, title, body_file, *, work_item=None):
        return PR


def spy_on_queue_early(monkeypatch) -> list[tuple]:
    calls: list[tuple] = []

    def spy(self, key, url, sha):
        opened = [e for e in self.run.events.read() if e["type"] == "pr_opened"]
        calls.append((key, url, sha, head(self.worktree), len(opened)))

    monkeypatch.setattr(CIQueueLane, "queue_early", spy)
    return calls


def test_open_early_pr_queues_on_azure(flow_repo, monkeypatch):
    with FakeAdo() as ado:
        setup(flow_repo, monkeypatch, ado)
        monkeypatch.setattr(forge, "for_repo", lambda repo, cfg: EarlyForge())
        calls = spy_on_queue_early(monkeypatch)
        run = to_ship(flow_repo, {**EARLY, **AZURE})
        go(flow_repo, run)
    opened = flow_repo.events(run, "pr_opened")
    assert opened[0]["early"] is True
    assert len(calls) == 1
    key, url, sha, pushed, seen = calls[0]
    assert (key, url) == (EARLY_KEY, PR) and sha == pushed and len(sha) == 40
    assert seen == 1  # after `pr_opened`


@pytest.fixture
def gh(monkeypatch, tmp_path):
    import json

    log, checks = tmp_path / "gh.jsonl", tmp_path / "checks.json"
    monkeypatch.setenv("PATH", f"{BIN}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_LOG", str(log))
    monkeypatch.setenv("FAKE_GH_URL", URL)
    monkeypatch.setenv("FAKE_GH_CHECKS", str(checks))
    checks.write_text(json.dumps([PASS]), encoding="utf-8")
    log.touch()
    return log


def test_open_early_pr_does_not_queue_on_github(flow_repo, gh, monkeypatch):
    calls = spy_on_queue_early(monkeypatch)
    run = to_ship(flow_repo, EARLY)
    go(flow_repo, run)
    assert flow_repo.events(run, "pr_opened")[0]["early"] is True
    assert calls == []
