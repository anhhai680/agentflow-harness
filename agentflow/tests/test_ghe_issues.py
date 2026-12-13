"""An issue card from a GitHub Enterprise repository, end to end: the sync, the start, the label, the link, the release
and the findings filed on the host, with the fake `gh` and no token anywhere it should not be."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import test_ci
import test_ghe_run
from test_backlog import ISSUE_FORM, SYNC, Merges, _issue, _list_issues
from test_feature_lane import begin_finish
from test_finding_issue_lane import MEDIUM, queue
from test_ghe_run import HOSTS, SENTINEL, _clean_env, world
from test_git_auth_ghe import write_ghe_user
from test_issue_status import SMALL

from agentflow import backlog, ghe_auth, module_queue, pipeline
from agentflow.integrations import PARKED_LINE
from agentflow.pipeline import RunOptions, start
from agentflow.state import Run

gh = test_ci.gh
pytestmark = pytest.mark.usefixtures("eligible_rates")
LABEL = "agentflow:in-progress"
CI = {"ci": {"poll_s": 0, "appear_min": 0, "timeout_min": 0}}  # no waiting for the fake checks
SMALL_CI = {**SMALL, **CI}
PATCH = {**SMALL_CI, **SYNC, **ISSUE_FORM}
FIXTURES = (_clean_env,)  # the autouse environment reset of test_ghe_run applies here too


def issue_url(host: str) -> str:
    return f"https://{host}/fabrikam/app/issues/12"


class Board:
    """The backlog calls a card start goes through, with a `spawn` that starts the run at `ship`."""

    def __init__(self, flow_repo) -> None:
        self.fr = flow_repo
        self.started: list[str] = []

    def spawn(self, repo, lane, params, **kw):
        run = start(self.fr.cfg, repo, lane, params, RunOptions(from_phase="ship"))
        self.started.append(run.id)
        return run.id

    def cards(self) -> dict[str, dict]:
        return {c["key"]: c for c in backlog.snapshot(self.fr.cfg, self.fr.root)["cards"]}


def setup(flow_repo, gh, monkeypatch, tmp_path, host: str):
    write_ghe_user(hostname=host)
    seen = world(flow_repo, gh, monkeypatch, tmp_path, host, f"https://{host}/fabrikam/app.git", PATCH)
    gh.play(test_ghe_run.checks(host)[1])  # the checks pass at once
    monkeypatch.setattr(module_queue, "branch_is_merged", Merges())
    _list_issues(monkeypatch, _issue(12, labels=("agentflow",), url=issue_url(host)))
    reply = {"title": "Login breaks", "body": "b", "url": issue_url(host), "state": "OPEN", "labels": [],
             "blockedBy": {"nodes": [], "totalCount": 0}}  # the start asks the issue's blockers again
    monkeypatch.setenv("FAKE_GH_ISSUE", json.dumps(reply))
    monkeypatch.setenv("FAKE_GH_CLOSING", "12")
    return seen, Board(flow_repo)


def card_run(flow_repo, board):
    backlog.refresh(flow_repo.cfg, flow_repo.root)
    job = backlog.begin_start(flow_repo.cfg, flow_repo.root, "issue:12")
    run_id = backlog.run_start(flow_repo.cfg, flow_repo.root, job, spawn=board.spawn)
    assert run_id, sorted(board.cards()["issue:12"].items(), key=str)[:30]
    return Run.load(flow_repo.root, run_id)


@pytest.mark.parametrize(("host", "var"), HOSTS)
def test_ghe_issue_sync_shows_the_hosts_issue_card(flow_repo, gh, monkeypatch, tmp_path, host, var):
    seen, board = setup(flow_repo, gh, monkeypatch, tmp_path, host)
    backlog.refresh(flow_repo.cfg, flow_repo.root)
    assert board.cards()["issue:12"]["url"] == issue_url(host)
    rows = seen.env_rows()
    assert rows and all(row["GH_HOST"] == host and row["tokens"] == [var] for row in rows)


@pytest.mark.parametrize(("host", "var"), HOSTS)
def test_ghe_issue_card_starts_a_run_that_is_labelled_linked_and_released(flow_repo, gh, monkeypatch, tmp_path, host,
                                                                         var):
    seen, board = setup(flow_repo, gh, monkeypatch, tmp_path, host)
    run = card_run(flow_repo, board)
    assert pipeline.advance(run, flow_repo.cfg, RunOptions()) == "done", run.state["waiting"]
    assert f"URL: {issue_url(host)}" in (run.dir / "issue.md").read_text(encoding="utf-8")
    [marked] = flow_repo.events(run, "issue_marked")
    assert marked["issue"] == "12"
    [linked] = flow_repo.events(run, "issue_linked")
    assert linked["how"] == "keyword" and linked["pr"] == f"https://{host}/fabrikam/app/pull/1"
    [released] = flow_repo.events(run, "issue_released")
    assert released["issue"] == "12"
    calls = gh.calls()
    assert ["issue", "edit", "12", "--add-label", LABEL] in calls
    assert ["issue", "edit", "12", "--remove-label", LABEL] in calls
    assert (run.dir / "pr.md").read_text(encoding="utf-8").split("\n\n")[1] == "Closes #12"
    [started] = flow_repo.events(run, "run_started")
    assert started["tracker"] == "github_enterprise"
    rows = seen.env_rows()
    assert rows and all(row["GH_HOST"] == host and row["tokens"] == [var] for row in rows)


def test_ghe_finding_is_filed_on_the_host_and_linked_in_the_pr_body(flow_repo, gh, monkeypatch, tmp_path):
    host = "github.contoso.com"
    write_ghe_user(hostname=host)
    world(flow_repo, gh, monkeypatch, tmp_path, host, f"https://{host}/fabrikam/app.git", SMALL_CI)
    gh.play(test_ghe_run.checks(host)[1])
    monkeypatch.setenv("FAKE_GH_ISSUE_BASE", f"https://{host}/fabrikam/app/issues/")
    run = begin_finish(flow_repo)
    queue(run, MEDIUM)
    assert pipeline.advance(run, flow_repo.cfg, RunOptions()) == "done", run.state["waiting"]
    [opened] = flow_repo.events(run, "finding_issue_opened")
    assert opened["url"].startswith(f"https://{host}/")
    assert f" ([#101](https://{host}/fabrikam/app/issues/101))" in (run.dir / "pr.md").read_text(encoding="utf-8")
    assert not flow_repo.events(run, "finding_untracked")


def test_ghe_off_issue_sync_runs_no_gh(flow_repo, gh, monkeypatch, tmp_path):
    host = "github.contoso.com"
    write_ghe_user(enabled=False, hostname=host)
    seen = world(flow_repo, gh, monkeypatch, tmp_path, host, f"https://{host}/fabrikam/app.git", PATCH)
    _list_issues(monkeypatch, _issue(12, url=issue_url(host)))

    def no_token(*args, **kw):
        raise AssertionError("ghe_auth.token was called while GHE is off")

    monkeypatch.setattr(ghe_auth, "token", no_token)
    note = backlog.refresh(flow_repo.cfg, flow_repo.root)["issues_note"]
    assert PARKED_LINE["github_enterprise"] in note
    assert seen.env_rows() == []
    assert gh.calls() == []


def test_ghe_issue_run_leaks_no_token(flow_repo, gh, monkeypatch, tmp_path):
    seen, board = setup(flow_repo, gh, monkeypatch, tmp_path, "github.contoso.com")
    run = card_run(flow_repo, board)
    assert pipeline.advance(run, flow_repo.cfg, RunOptions()) == "done", run.state["waiting"]
    for path in Path(os.environ["XDG_STATE_HOME"]).rglob("*"):
        if path.is_file():
            assert SENTINEL not in path.read_bytes().decode("utf-8", "replace"), path
    for name in ("issue.md", "issue-comment.md", "pr.md"):
        file = run.dir / name
        if file.exists():
            assert SENTINEL not in file.read_text(encoding="utf-8")
    assert SENTINEL not in json.dumps(gh.calls())
