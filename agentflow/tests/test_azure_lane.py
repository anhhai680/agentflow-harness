"""`finish` and the early draft pull request on an Azure Repos run (issue-157, slice A3, section 5 and C7): the work
item line and `work_item`, and the body thread's id on `pr_opened` and `pr_updated`. The forge is a recording stub, so
what these tests pin is what the lane asks of it and what it logs, not Azure's answers (test_forge_azure.py)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from azure_fixture import setup
from fake_ado import FakeAdo
from test_ci import AT_FINISH, BIN, EARLY, PASS, URL, go, to_ship

from agentflow import forge, integrations, tracker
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
        raise forge.HostError("Azure Pipelines are not read")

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


def test_ci_marks_ready_without_watching(flow_repo, azure):
    run = to_ship(flow_repo, {**AT_FINISH, **AZURE})
    assert go(flow_repo, run) == "done"
    types = [e["type"] for e in run.events.read() if e["type"] in ("pr_opened", "ci_not_watched", "pr_marked_ready",
                                                                       "ci_watching")]
    assert types == ["pr_opened", "ci_not_watched", "pr_marked_ready"]
    opened, unwatched = flow_repo.events(run, "pr_opened")[0], flow_repo.events(run, "ci_not_watched")
    assert len(unwatched) == 1
    assert unwatched[0]["reason"] == "azure_repos" and unwatched[0]["sha"] == opened["sha"]
    assert unwatched[0]["key"] == "ship/ci"
    assert not azure.calls("checks")
    methods = [entry[1] for entry in azure if entry[1] in ("update", "ready")]
    assert methods == ["update", "ready"]  # the body refresh, then ready
    finished = [e for e in flow_repo.events(run, "step_finished") if e["key"] == "ship/ci"]
    assert finished[-1]["summary"] == f"ready for review: {PR}"


def test_ci_not_watched_once_per_sha(flow_repo, azure):
    azure.ready_failures = 1
    run = to_ship(flow_repo, {**AT_FINISH, **AZURE})
    assert go(flow_repo, run) == "waiting_human"
    assert "could not be marked ready" in run.state["waiting"]["summary"]
    assert len(flow_repo.events(run, "ci_not_watched")) == 1
    approve(run, "ship/ci", by="me")
    assert go(flow_repo, run) == "done"
    assert len(flow_repo.events(run, "ci_not_watched")) == 1
    assert len(flow_repo.events(run, "pr_marked_ready")) == 1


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
