"""`finish` and the early draft pull request on an Azure Repos run (issue-157, slice A3, section 5 and C7): the work
item line and `work_item`, and the body thread's id on `pr_opened` and `pr_updated`. The forge is a recording stub, so
what these tests pin is what the lane asks of it and what it logs, not Azure's answers (test_forge_azure.py)."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path

import pytest
from azure_ci_stub import ScriptedForge
from azure_fixture import setup
from fake_ado import FakeAdo
from test_ci import AT_FINISH, BIN, EARLY, PASS, URL, conflicting_while_watched, go, to_ship

from agentflow import forge, integrations, tracker
from agentflow.forge import Check, CommitChecks, HostError, MergeState, Policy, Requeue
from agentflow.gitops import head
from agentflow.hitl import approve

PR = "https://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/7"
AZURE = {"forge": {"host": "azure_repos"}}


class StubForge:
    """What the lane calls on an Azure forge. Every call lands in `log` as `(object id, method, details)`; a method the
    lane has no business calling here is a `HostError`, so the run stops there and the test reads the events so far."""

    name = forge.AZURE_REPOS

    def __init__(self, log: list, thread: str) -> None:
        self.log = log
        self.thread = thread

    def create_draft_pr(self, wt, base, branch, title, body_file, *, work_item=None):
        self.log.append((id(self), "create", {"work_item": work_item, "body": Path(body_file).read_text("utf-8")}))
        return PR

    def update_pr_body(self, wt, url, body_file):
        self.log.append((id(self), "update", {"url": url, "body": Path(body_file).read_text("utf-8")}))

    def body_thread(self, wt, url):
        self.log.append((id(self), "thread", {"url": url}))
        return self.thread

    def pr_mergeable(self, wt, url):
        return "MERGEABLE"

    def checks(self, wt, url):
        self.log.append((id(self), "checks", {"url": url}))
        return [Check("build", "pass")]

    def pr_head(self, wt, url):
        return head(wt)

    def mark_ready(self, wt, url):
        self.log.append((id(self), "ready", {"url": url}))
        if self.log.ready_failures:
            self.log.ready_failures -= 1
            raise forge.HostError("not allowed")

    def __getattr__(self, name):
        def refuse(*args, **kwargs):
            raise forge.HostError(f"the stub has no {name}")

        return refuse


@pytest.fixture
def ado():
    with FakeAdo() as fake:
        yield fake


class Log(list):
    def __init__(self, state: dict) -> None:
        super().__init__()
        self.state = state
        self.ready_failures = 0

    def thread_to(self, value: str) -> None:
        self.state["thread"] = value

    def calls(self, method: str) -> list[tuple]:
        return [entry for entry in self if entry[1] == method]


@pytest.fixture
def azure(flow_repo, ado, monkeypatch):
    """`flow_repo` as an Azure Repos repository whose forge is a `StubForge`; the value is the stub's `Log`."""
    setup(flow_repo, monkeypatch, ado)
    state = {"thread": "10"}
    log = Log(state)
    monkeypatch.setattr(forge, "for_repo", lambda repo, cfg: StubForge(log, state["thread"]))
    return log


def test_finish_records_the_thread_on_pr_opened(flow_repo, azure):
    run = to_ship(flow_repo, {**AT_FINISH, **AZURE})
    go(flow_repo, run)
    opened = flow_repo.events(run, "pr_opened")
    assert len(opened) == 1 and opened[0]["url"] == PR and opened[0]["thread"] == "10"
    assert "early" not in opened[0]
    created, asked = azure.calls("create"), azure.calls("thread")
    assert len(created) == 1 and len(asked) == 1
    assert asked[0][2]["url"] == PR
    assert asked[0][0] == created[0][0]  # on the same object `create_draft_pr` ran on


def test_finish_passes_work_item_for_a_boards_item(flow_repo, azure, monkeypatch):
    monkeypatch.setattr(integrations, "not_yet", lambda hosts, issue: None)  # `--issue` on Boards is refused until A6

    class Boards(integrations.UnbuiltTracker):
        def issue(self, repo, number):
            return {"title": "Login fails", "body": "see the log", "url": "", "labels": []}

    monkeypatch.setattr(tracker, "for_repo", lambda repo, cfg: Boards())
    flow_repo.configure({**AT_FINISH, **AZURE}, autopilot=True)
    flow_repo.script({"build/regression_test": [{"result": {"status": "done", "summary": "red",
                      "signals": {"test_command": "test -f fixed.txt"}}}],
                      "build/fix": [{"write": {"fixed.txt": "ok\n"}, "result": {"status": "done", "summary": "fixed"}}]})
    from agentflow.pipeline import RunOptions, start

    run = start(flow_repo.cfg, flow_repo.root, "bug", {"task": "login", "issue": "12"}, RunOptions())
    assert go(flow_repo, run) == "awaiting_approval"
    approve(run, "define", by="me")
    go(flow_repo, run)
    created = azure.calls("create")
    assert len(created) == 1 and created[0][2]["work_item"] == "12"
    body = created[0][2]["body"]
    assert "AB#12" in body.splitlines()
    assert "Fixes" not in body and "Closes" not in body


def test_no_thread_field_when_body_thread_is_empty(flow_repo, azure):
    azure.thread_to("")
    run = to_ship(flow_repo, {**AT_FINISH, **AZURE})
    go(flow_repo, run)
    opened = flow_repo.events(run, "pr_opened")
    assert len(opened) == 1 and "thread" not in opened[0]


def test_early_pr_and_finish_update_record_the_thread(flow_repo, azure):
    run = to_ship(flow_repo, {**EARLY, **AZURE})
    go(flow_repo, run)
    opened = flow_repo.events(run, "pr_opened")
    assert len(opened) == 1 and opened[0]["early"] is True and opened[0]["thread"] == "10"
    updated = flow_repo.events(run, "pr_updated")
    assert len(updated) == 1 and updated[0]["thread"] == "10" and updated[0]["url"] == PR
    assert len(azure.calls("update")) == 2  # `finish`'s, then the `ci` step's refresh before it marks ready


AZ_CI = {**AT_FINISH, **AZURE, "ci": {**AT_FINISH["ci"], "appear_min": 1, "timeout_min": 1}}
NO_FIXES = {**AZ_CI, "ci": {**AZ_CI["ci"], "fix_rounds": 0}}
KEY = "ship/ci"
C5_NO_REQUEUE = "no code change, and no failed check can be run again on Azure Repos"


class Opens(ScriptedForge):
    """The scripted forge plus what `finish` and the head reads need on a real run's worktree."""

    after_ready = None  # called after `mark_ready`, to change what the host lists next

    def create_draft_pr(self, wt, base, branch, title, body_file, *, work_item=None):
        return PR

    def body_thread(self, wt, url):
        return "10"

    def pr_head(self, wt, url):
        return head(wt)

    def pr_merge_state(self, wt, url, *, policies=False):
        state = super().pr_merge_state(wt, url, policies=policies)
        return replace(state, head=head(wt))

    def mark_ready(self, wt, url, *, title=None):
        super().mark_ready(wt, url, title=title)
        if self.after_ready is not None:
            self.after_ready()

    def rerun(self, wt, checks):
        self.calls.append(("rerun",))


def pushed(flow_repo, run) -> str:
    """The sha `finish` pushed: the draft it opened (no early draft in these packs)."""
    return flow_repo.events(run, "pr_opened")[-1]["sha"]


def build(n: int, name: str = "ci") -> Policy:
    return Policy(evaluation=f"{n:08x}-0000-0000-0000-000000000000", kind="build", name=name, state="rejected")


def reviewers(state: str = "pending") -> Policy:
    return Policy(evaluation="0000000f-0000-0000-0000-000000000000", kind="other", name="Reviewers", state=state)


@pytest.fixture
def scripted(flow_repo, ado, monkeypatch):
    """`flow_repo` as an Azure Repos repository whose forge is one `Opens`; a published draft, a build-less branch."""
    setup(flow_repo, monkeypatch, ado)
    fake = Opens()
    fake.state = MergeState("MERGEABLE", "CLEAN", "", "t", 7, "OPEN", draft=False)
    monkeypatch.setattr(forge, "for_repo", lambda repo, cfg: fake)
    return fake


def test_ci_watches_until_green_then_ready(flow_repo, scripted):
    scripted.state = replace(scripted.state, draft=True)
    scripted.listed = [build(1)]
    scripted.checks_seq = [[Check("ci", "pending")], [Check("ci", "pass")]]
    run = to_ship(flow_repo, AZ_CI)
    assert go(flow_repo, run) == "done"
    assert len(flow_repo.events(run, "pr_marked_ready")) == 1 and not flow_repo.events(run, "ci_not_watched")
    names = [call[0] for call in scripted.calls]
    assert names.index("requeue") < names.index("checks")
    assert len(scripted.made("checks")) == 2
    assert len(flow_repo.events(run, "ci_queued")) == 1


def test_resumed_run_with_ci_not_watched_finishes(flow_repo, scripted):
    scripted.checks_seq = [[Check("ci", "fail")]]
    run = to_ship(flow_repo, NO_FIXES)
    assert go(flow_repo, run) == "waiting_human"
    before = len(scripted.made("checks"))
    run.emit("ci_not_watched", key=KEY, sha=pushed(flow_repo, run), reason="azure_repos")
    run.emit("pr_marked_ready", by="auto", url=PR, key=KEY)
    approve(run, KEY, by="me")
    assert go(flow_repo, run) == "done"
    assert len(scripted.made("checks")) == before and not scripted.made("mark_ready")


def test_ready_drops_wip_prefix(flow_repo, scripted):
    scripted.state = replace(scripted.state, draft=True)
    scripted.listed = [build(1)]
    scripted.verdicts[build(1).evaluation] = [Requeue("refused", 403)]
    scripted.checks_seq = [[Check("ci", "pass")]]
    run = to_ship(flow_repo, AZ_CI)
    assert go(flow_repo, run) == "done"
    [(_, _, wip)] = scripted.made("publish_wip")
    [(_, _, title)] = scripted.made("mark_ready")
    assert wip.startswith("[WIP] ") and title and wip == f"[WIP] {title}"
    assert flow_repo.events(run, "ci_wip_published")


def test_ready_without_a_wip_publish_sends_no_title(flow_repo, scripted):
    scripted.checks_seq = [[Check("ci", "pass")]]
    run = to_ship(flow_repo, AZ_CI)
    assert go(flow_repo, run) == "done"
    assert scripted.made("mark_ready") == [("mark_ready", PR, None)]


def test_never_ready_before_green(flow_repo, scripted):
    scripted.checks_seq = [[Check("ci", "fail")]]
    run = to_ship(flow_repo, NO_FIXES)
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "ci_failed"
    assert scripted.made("mark_ready") == [] and not flow_repo.events(run, "pr_marked_ready")


def test_rerun_requeues_failed_build_policies(flow_repo, scripted):
    scripted.listed = [build(1), build(2, "lint")]
    scripted.checks_seq = [[Check("ci", "fail")], [Check("ci", "pass")]]
    run = to_ship(flow_repo, AZ_CI)
    assert go(flow_repo, run) == "done"
    [queued] = flow_repo.events(run, "ci_queued")
    assert (queued["why"], queued["evaluation"], queued["name"], queued["key"]) == ("rerun", build(1).evaluation, "ci", KEY)
    assert queued["sha"] == pushed(flow_repo, run)
    [round_] = flow_repo.events(run, "ci_round")
    assert round_["action"] == "rerun" and round_["failed"] == ["ci"]
    assert queued["seq"] < round_["seq"] and scripted.made("rerun") == []


def test_rerun_requeues_every_policy_of_a_failed_name(flow_repo, scripted):
    scripted.listed = [build(1), build(2)]
    scripted.checks_seq = [[Check("ci", "fail")], [Check("ci", "pass")]]
    run = to_ship(flow_repo, AZ_CI)
    assert go(flow_repo, run) == "done"
    assert {e["evaluation"] for e in flow_repo.events(run, "ci_queued")} == {build(1).evaluation, build(2).evaluation}
    assert {call[1] for call in scripted.made("requeue")} == {build(1).evaluation, build(2).evaluation}
    assert len(flow_repo.events(run, "ci_round")) == 1


def test_a_refused_rerun_still_counts_a_rerun_round(flow_repo, scripted):
    scripted.listed = [build(1)]
    scripted.verdicts[build(1).evaluation] = [Requeue("retry", 503)]
    scripted.checks_seq = [[Check("ci", "fail")], [Check("ci", "pass")]]
    run = to_ship(flow_repo, AZ_CI)
    assert go(flow_repo, run) == "done"
    assert flow_repo.events(run, "ci_queued") == []
    assert [e["action"] for e in flow_repo.events(run, "ci_round")] == ["rerun"]


def test_rerun_only_statuses_counts_a_fix_round(flow_repo, scripted):
    scripted.listed = [build(1)]
    scripted.checks_seq = [[Check("git/lint", "fail", "https://x.example/lint")], [Check("git/lint", "pass")]]
    run = to_ship(flow_repo, AZ_CI)
    assert go(flow_repo, run) == "done"
    [round_] = flow_repo.events(run, "ci_round")
    assert (round_["action"], round_["round"], round_["note"], round_["failed"]) == ("fix", 1, C5_NO_REQUEUE, ["git/lint"])
    assert scripted.made("requeue") == [] and flow_repo.events(run, "ci_queued") == []


def test_rerun_policies_read_fails_blocks(flow_repo, scripted):
    scripted.listed = HostError("boom")
    scripted.checks_seq = [[Check("ci", "fail")]]
    run = to_ship(flow_repo, AZ_CI)
    assert go(flow_repo, run) == "waiting_human"
    waiting = run.state["waiting"]
    assert waiting["kind"] == "blocked" and "Could not run the failed CI jobs again: boom" in waiting["summary"]
    assert flow_repo.events(run, "ci_round") == []


def executor(flow_repo):
    run = flow_repo.new_run()
    run.emit("pr_updated", url=PR, key="ship/finish", sha="b" * 40)
    return run, flow_repo.executor(run)


def test_report_line_on_azure(flow_repo, scripted):
    _, lane = executor(flow_repo)
    report = lane._report(KEY, [Check("git/lint", "fail", "https://x.example/lint"), Check("git/style", "fail")])
    assert "### git/lint\n\nNot an Azure Pipelines build, so no log: https://x.example/lint" in report
    assert "### git/style\n\nNot an Azure Pipelines build, so no log: no link" in report
    assert "GitHub Actions" not in report


def test_policies_recorded_when_changed(flow_repo, scripted):
    run, lane = executor(flow_repo)
    scripted.listed = [reviewers("pending")]
    lane._record_policies(KEY, PR)
    [first] = flow_repo.events(run, "ci_policies")
    assert first["policies"] == [{"name": "Reviewers", "state": "pending", "blocking": True}]
    assert first["sha"] == "b" * 40 and first["key"] == KEY
    lane._record_policies(KEY, PR)
    assert len(flow_repo.events(run, "ci_policies")) == 1
    scripted.listed = [reviewers("approved")]
    lane._record_policies(KEY, PR)
    assert [e["policies"][0]["state"] for e in flow_repo.events(run, "ci_policies")] == ["pending", "approved"]


def test_an_empty_first_list_records_nothing(flow_repo, scripted):
    run, lane = executor(flow_repo)
    for listed in (None, [], [build(1)]):  # no policies, none, or only builds: no `other` row either way
        scripted.listed = listed
        lane._record_policies(KEY, PR)
    assert flow_repo.events(run, "ci_policies") == []


def test_policies_read_failure_records_nothing(flow_repo, scripted):
    run, lane = executor(flow_repo)
    scripted.listed = [reviewers()]
    lane._record_policies(KEY, PR)
    scripted.listed = HostError("Azure is down")
    lane._record_policies(KEY, PR)  # never raises
    run.refresh()
    assert len(flow_repo.events(run, "ci_policies")) == 1 and run.state["waiting"] is None


def test_policies_recorded_after_the_watch_and_after_ready(flow_repo, scripted):
    scripted.listed = [reviewers("pending")]
    scripted.after_ready = lambda: setattr(scripted, "listed", [reviewers("approved")])
    scripted.checks_seq = [[Check("ci", "pass")]]
    run = to_ship(flow_repo, AZ_CI)
    assert go(flow_repo, run) == "done"
    first, second = flow_repo.events(run, "ci_policies")
    ready = flow_repo.events(run, "pr_marked_ready")[0]
    assert (first["policies"][0]["state"], second["policies"][0]["state"]) == ("pending", "approved")
    assert first["seq"] < ready["seq"] < second["seq"]
    assert first["sha"] == second["sha"] == pushed(flow_repo, run)


def test_evidence_passes_url_and_records_unproven(flow_repo, scripted):
    scripted.checks_seq = [[Check("ci", "pass")]]
    scripted.at = CommitChecks([], [], ("ci",))
    patch = {**AT_FINISH, **AZURE, "verify": {"evidence": "ci", "ci_checks": ["ci"]}}
    run = to_ship(flow_repo, patch)
    assert go(flow_repo, run) == "done"  # the verify gates run in full on the pushed tree instead
    reads = scripted.made("checks_at")
    assert reads and {call[2] for call in reads} == {PR}
    [missing] = flow_repo.events(run, "ci_evidence_missing")
    assert missing["missing"] == ["ci"] and missing["unproven"] == ["ci"]


def test_conflicting_pr_syncs(flow_repo, scripted, tmp_path, monkeypatch):
    scripted.checks_seq = [None, [Check("ci", "pass")]]
    run = to_ship(flow_repo, {**AT_FINISH, **AZURE})
    conflicting_while_watched(flow_repo, run, tmp_path, monkeypatch, times=1)
    assert go(flow_repo, run) == "done"
    [synced] = flow_repo.events(run, "ci_synced")
    assert synced["key"] == KEY and synced["reason"] == "conflicts" and synced["round"] == 1


@pytest.fixture
def gh(monkeypatch, tmp_path):
    log, checks = tmp_path / "gh.jsonl", tmp_path / "checks.json"
    monkeypatch.setenv("PATH", f"{BIN}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_LOG", str(log))
    monkeypatch.setenv("FAKE_GH_URL", URL)
    monkeypatch.setenv("FAKE_GH_CHECKS", str(checks))
    checks.write_text(json.dumps([PASS]), encoding="utf-8")
    log.touch()
    return log


def test_github_events_unchanged(flow_repo, gh):
    run = to_ship(flow_repo, AT_FINISH)
    assert go(flow_repo, run) == "done"
    opened = flow_repo.events(run, "pr_opened")
    assert len(opened) == 1
    assert set(opened[0]) == {"type", "seq", "ts", "by", "url", "key", "sha"}
    created = [json.loads(line) for line in gh.read_text(encoding="utf-8").splitlines()]
    created = [argv for argv in created if argv[:2] == ["pr", "create"]]
    assert len(created) == 1
    assert [arg for arg in created[0] if arg.startswith("--")] == ["--draft", "--base", "--head", "--title",
                                                                    "--body-file"]
