"""`issue_link_lane` (issue-283): the note on a merge request that won't close its issue, and the confidential check
before a GitLab run's branch is first pushed."""

from __future__ import annotations

import re
from types import SimpleNamespace
from urllib.parse import quote

import gitlab_fixture
import pytest
from conftest import run_git
from fake_gitlab import FakeGitLab
from test_ci import go

from agentflow import feature_lane, finding_issues, forge, forge_gitlab, issue_link_lane, tracker, tracker_gitlab
from agentflow.autonomy import eligible
from agentflow.hitl import approve
from agentflow.integrations import GITLAB_CONFIDENTIAL, GITLAB_NOT_PUSHED, GITLAB_WONT_CLOSE
from agentflow.issue_link_lane import IssueLinkLane, unclosed_line
from agentflow.lanes import Executor

KINDS = ["gitlab", "gitlab_enterprise"]
PROJECT = quote("fabrikam/platform/api", safe="")
MR_PATH = f"/api/v4/projects/{PROJECT}/merge_requests/1"
ISSUE_PATH = f"/api/v4/projects/{PROJECT}/issues/7"
MR_URL = "https://gitlab.com/fabrikam/platform/api/-/merge_requests/1"
TITLE = "Rotate the SECRET-TITLE key"
NO_EARLY = {"ci": {"early_pr_after": ""}}
WONT_CLOSE = GITLAB_WONT_CLOSE.format(number="7")
REFUSED = GITLAB_NOT_PUSHED.format(reason=GITLAB_CONFIDENTIAL.format(number="7"))


@pytest.fixture
def served():
    with FakeGitLab() as gitlab:
        yield gitlab


def repository(flow, monkeypatch, served, *, kind: str = "gitlab", patch: dict | None = None) -> dict:
    """`flow` as a GitLab repository with issue 7; returns the served issue."""
    gitlab_fixture.setup(flow, monkeypatch, served, kind=kind, patch=patch)
    return served.add_issue(7, title=TITLE, description="Do x")


def paragraphs(served) -> list[str]:
    [mr] = served.mrs
    return mr["description"].split("\n\n")


def assert_noted(parts: list[str]) -> None:
    assert parts[parts.index("Closes #7") + 1] == WONT_CLOSE


def before(monkeypatch, owner, name: str, act) -> None:
    """Call `act()` each time `owner.name` is about to run."""
    real = getattr(owner, name)

    def wrapped(*args, **kwargs):
        act()
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, name, wrapped)


def on_origin(flow, run) -> str:
    return run_git(flow.root, "ls-remote", str(flow.origin), f"refs/heads/{run.state['branch']}")


def resume(flow, run) -> str:
    """A person approves the stop, and every phase approval after it."""
    approve(run, run.state["waiting"]["key"], by="me")
    status = go(flow, run)
    while status == "awaiting_approval":
        approve(run, run.state["waiting"]["key"], by="me")
        status = go(flow, run)
    return status


def test_unclosed_line():
    def linked(how):
        return [{"type": "issue_linked", "issue": "7", "pr": MR_URL, "how": how}]

    assert unclosed_line(linked("mention")) == GITLAB_WONT_CLOSE.format(number="7")
    assert [unclosed_line(linked(how)) for how in ("keyword", "api", "comment")] == [None] * 3
    assert unclosed_line([]) is None


# --------------------------------------------------------------------------- the link and its note


def test_a_closing_mr_is_a_keyword(flow_repo, monkeypatch, served):
    repository(flow_repo, monkeypatch, served)
    run, status = gitlab_fixture.issue_to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    [linked] = flow_repo.events(run, "issue_linked")
    assert linked["how"] == "keyword"
    assert [line for line in served.mrs[0]["description"].splitlines() if re.search(r"#7\b", line)] == ["Closes #7"]


@pytest.mark.parametrize("kind", KINDS)
def test_an_issue_the_mr_does_not_close(kind, flow_repo, monkeypatch, served):
    issue = repository(flow_repo, monkeypatch, served, kind=kind, patch=NO_EARLY)
    served.closes = []
    drafts: list[tuple[bool, list[str]]] = []
    before(monkeypatch, Executor, "file_findings",  # `finish`, after the link and before `ci`
           lambda: drafts.append((served.mrs[0]["draft"], paragraphs(served))))
    run, status = gitlab_fixture.issue_to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    [linked] = flow_repo.events(run, "issue_linked")
    assert linked["how"] == "mention"
    draft, body = drafts[0]
    assert draft is True
    assert_noted(body)
    assert served.mrs[0]["draft"] is False
    assert_noted(paragraphs(served))
    assert issue["state"] == "opened" and len(issue["notes"]) == 1
    assert "is working on this issue" in issue["notes"][0]


def test_an_unprepared_mr_is_never_a_mention(flow_repo, monkeypatch, served):
    repository(flow_repo, monkeypatch, served, patch=NO_EARLY)
    gitlab_fixture.clock(monkeypatch, served)
    real = tracker_gitlab.GitLabTracker.link_pr
    asked: list[str] = []

    def link_pr(host, repo, number, url):
        if not asked:
            served.unprepared = 4  # the first read and the three after each pause
        asked.append(url)
        return real(host, repo, number, url)

    monkeypatch.setattr(tracker_gitlab.GitLabTracker, "link_pr", link_pr)
    run, status = gitlab_fixture.issue_to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert len(asked) == 2
    [failed] = flow_repo.events(run, "issue_status_failed")
    [linked] = flow_repo.events(run, "issue_linked")
    assert failed["action"] == "link" and linked["how"] == "keyword" and failed["seq"] < linked["seq"]


@pytest.mark.parametrize("broken", ["put", "write"])
def test_a_description_that_cannot_be_rewritten(broken, flow_repo, monkeypatch, served):
    repository(flow_repo, monkeypatch, served, patch=NO_EARLY)
    served.closes = []
    failed: list[str] = []
    lane, gitlab = feature_lane.FeatureLane, forge_gitlab.GitLabForge
    real_write, real_update = lane.write_pr_body, gitlab.update_pr_body

    def mentioned(run) -> bool:
        return not failed and any(e["type"] == "issue_linked" for e in run.events.read())

    def write(self, early=False):
        if broken == "write" and mentioned(self.run):
            failed.append(broken)
            raise OSError("disk full")
        return real_write(self, early)

    def update(self, repo, url, body):
        if broken != "put" or failed:
            return real_update(self, repo, url, body)
        failed.append(broken)
        served.reply("PUT", MR_PATH, 500, {"message": "boom"})
        try:
            return real_update(self, repo, url, body)
        finally:
            served._replies.pop(("PUT", MR_PATH))

    monkeypatch.setattr(lane, "write_pr_body", write)
    monkeypatch.setattr(gitlab, "update_pr_body", update)
    run, status = gitlab_fixture.issue_to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert failed == [broken]
    [event] = flow_repo.events(run, "issue_status_failed")
    assert event["action"] == "close_note"
    assert served.mrs[0]["draft"] is False
    assert_noted(paragraphs(served))


def test_an_early_draft_keeps_its_first_line(flow_repo, monkeypatch, served):
    repository(flow_repo, monkeypatch, served)
    served.closes = []
    drafts: list[list[str]] = []
    before(monkeypatch, feature_lane.FeatureLane, "run_finish", lambda: drafts.append(paragraphs(served)))
    run, status = gitlab_fixture.issue_to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert flow_repo.events(run, "pr_opened")[0]["early"] is True
    assert drafts[0][0] == feature_lane.EARLY_LINE
    assert_noted(drafts[0])


# --------------------------------------------------------------------------- the check before the first push


@pytest.mark.parametrize("early", [True, False])
@pytest.mark.parametrize("kind", KINDS)
def test_confidential_before_the_first_push(kind, early, flow_repo, monkeypatch, served):
    issue = repository(flow_repo, monkeypatch, served, kind=kind, patch=None if early else NO_EARLY)
    run, status = gitlab_fixture.issue_to_ship(flow_repo, on_start=lambda run: issue.update(confidential=True))
    assert status == "waiting_human"
    waiting = run.state["waiting"]
    assert waiting["kind"] == "blocked" and waiting["summary"] == REFUSED
    [raised] = flow_repo.events(run, "hitl_raised")
    assert raised["questions"] == []
    assert on_origin(flow_repo, run) == ""
    assert served.mrs == []
    reasons = [e["reason"] for e in flow_repo.events(run, "early_pr_failed")]
    assert reasons == ([REFUSED] if early else [])
    inbox = run.inbox_path(raised["key"]).read_text(encoding="utf-8")
    assert TITLE not in inbox and TITLE not in waiting["summary"] and all(TITLE not in r for r in reasons)


def test_the_resolver_never_takes_that_stop(flow_repo, monkeypatch, served):
    issue = repository(flow_repo, monkeypatch, served, patch={"phases": {"ship": {"resolve": True}}})
    run, _ = gitlab_fixture.issue_to_ship(flow_repo, on_start=lambda run: issue.update(confidential=True))
    [raised] = flow_repo.events(run, "hitl_raised")
    assert eligible(flow_repo.cfg, "blocked", raised["key"], [])  # only the mark keeps the resolver off it
    assert raised["human_only"] is True
    assert not flow_repo.events(run, "resolve_started")


def test_a_retry_checks_again(flow_repo, monkeypatch, served):
    issue = repository(flow_repo, monkeypatch, served)
    run, _ = gitlab_fixture.issue_to_ship(flow_repo, on_start=lambda run: issue.update(confidential=True))
    assert resume(flow_repo, run) == "waiting_human"
    assert [e["summary"] for e in flow_repo.events(run, "hitl_raised")] == [REFUSED, REFUSED]
    assert on_origin(flow_repo, run) == "" and served.mrs == []
    issue["confidential"] = False
    assert resume(flow_repo, run) == "done", run.state["waiting"]
    assert on_origin(flow_repo, run) and len(served.mrs) == 1


def test_gitlab_not_readable_before_the_first_push(flow_repo, monkeypatch, served):
    repository(flow_repo, monkeypatch, served, patch=NO_EARLY)
    run, status = gitlab_fixture.issue_to_ship(
        flow_repo, on_start=lambda run: served.reply("GET", ISSUE_PATH, 500, {"message": "boom"}))
    assert status == "waiting_human"
    assert run.state["waiting"]["summary"] == "The run's branch was not pushed: GitLab reported a server error."
    assert on_origin(flow_repo, run) == "" and served.mrs == []
    served._replies.pop(("GET", ISSUE_PATH))
    assert resume(flow_repo, run) == "done", run.state["waiting"]
    assert on_origin(flow_repo, run)


def test_no_check_after_the_first_push(flow_repo, monkeypatch, served):
    issue = repository(flow_repo, monkeypatch, served)
    before(monkeypatch, feature_lane.FeatureLane, "run_finish", lambda: issue.update(confidential=True))
    run, status = gitlab_fixture.issue_to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    assert issue["confidential"] is True
    assert flow_repo.events(run, "pr_opened")[0]["early"] is True and flow_repo.events(run, "pr_updated")


# --------------------------------------------------------------------------- other runs


def stub_lane(forge_name: str, params: dict, events: list[dict]) -> IssueLinkLane:
    """An `IssueLinkLane` on a run that holds only what it reads."""
    lane = IssueLinkLane()
    lane.run = SimpleNamespace(state={"forge": forge_name, "tracker": forge_name, "params": params}, repo=None,
                               events=SimpleNamespace(read=lambda: list(events)))
    lane.cfg = lane.worktree = None
    lane.write_pr_body = lambda early=False: pytest.fail("the description was written")
    return lane


def test_other_runs_ask_nothing(monkeypatch):
    monkeypatch.setattr(tracker, "for_repo", lambda *args: pytest.fail("the issue was read"))
    monkeypatch.setattr(forge, "for_repo", lambda *args: pytest.fail("the description was sent"))
    assert stub_lane("gitlab", {"module": "demo"}, []).issue_refusal() is None
    events: list[dict] = []
    lane = stub_lane("github", {"issue": "7"}, events)
    assert lane.issue_refusal() is None
    linked: list[object] = []

    def link(run, cfg=None):
        linked.append(run)
        events.append({"type": "issue_linked", "issue": "7", "pr": "u", "how": "api"})

    monkeypatch.setattr(issue_link_lane, "link", link)
    lane.link_issue()
    assert linked == [lane.run]


@pytest.mark.parametrize("host, url, text", [
    ({"gitlab_host": "gitlab.contoso.com"}, "https://gitlab.contoso.com/a/b/c/-/issues/12",
     " ([#12](https://gitlab.contoso.com/a/b/c/-/issues/12))"),
    ({"gitlab_host": "gitlab.contoso.com"}, "https://gitlab.example.com/a/b/c/-/issues/12", ""),
    ({}, "https://github.com/o/r/issues/3", " ([#3](https://github.com/o/r/issues/3))"),
    ({"ghe_host": "ghe.contoso.com"}, "https://ghe.contoso.com/o/r/issues/4",
     " ([#4](https://ghe.contoso.com/o/r/issues/4))"),
    ({}, "https://dev.azure.com/org/project/_workitems/edit/5",
     " (filed as [AB#5](https://dev.azure.com/org/project/_workitems/edit/5))"),
])
def test_a_filed_finding_is_linked(host, url, text):
    finding = {"severity": "minor", "summary": "s"}
    digest = finding_issues.digest("run-1", {**finding, "key": "k"})
    state = {**host, "finding_issues": {digest: {"url": url}}}
    assert feature_lane._issue_link(state, "run-1", "k", finding) == text
