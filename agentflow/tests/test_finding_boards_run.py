"""Review findings filed as Azure Boards work items, end to end on a run started from story 42 against `fake_ado`
and the real `tracker_azure` (issue-162): the Tasks that are created, parented and linked to the pull request, and
what a failed create or a refused link leaves behind."""

from __future__ import annotations

import pytest
from test_azure_boards_run import kinds, shipped
from test_azure_boards_run import ado as ado
from test_azure_repos_run import WATCH_PIPE, assert_no_leaks
from test_ci import go
from test_finding_issue_lane import HIGH, MEDIUM, queue

from agentflow import overlays, run_control, tracker_azure
from agentflow.hitl import approve

pytestmark = pytest.mark.usefixtures("eligible_rates")  # a lane that lists `ci.auto_merge` needs its revert rate

ISSUE = {"autonomy": {"residual_findings": "issue"}}
PARENT = "System.LinkTypes.Hierarchy-Reverse"
WEB = "https://dev.azure.com/contoso/P/_workitems/edit/{n}"


def findings_run(flow, ado, monkeypatch, *, patch=None, setup=None):
    """A run from story 42 on Azure Repos with a build policy, the two findings queued as it starts; `setup(boards)`
    runs once the run exists (to script a failure). Returns `(boards, run, status)`."""

    def on_start(run, boards):
        queue(run, MEDIUM, HIGH)
        if setup is not None:
            setup(boards)

    boards, _, run, status = shipped(flow, ado, monkeypatch, patch={**ISSUE, **(patch or {})},
                                     params={"module": "demo", "issue": "42"}, on_start=on_start)
    return boards, run, status


def relations(boards, number: int) -> list[dict]:
    return boards.items[number]["relations"]


def test_boards_findings_are_filed_parented_and_linked(flow_repo, ado, monkeypatch):
    monkeypatch.setattr(tracker_azure.AzureTracker, "web_url", lambda self, number: WEB.format(n=number))
    boards, run, status = findings_run(flow_repo, ado, monkeypatch, patch={"ci": {**WATCH_PIPE["ci"], "auto_merge": ["feature"]}})
    assert status == "done", run.state["waiting"]
    assert [kind for kind, _ in boards.created] == ["Task", "Task"]
    pr_url = run.state["pr_url"]
    for number in (1000, 1001):
        rels = relations(boards, number)
        assert [r for r in rels if r.get("rel") == "Hyperlink" and r.get("url") == pr_url]
        assert [r for r in rels if r.get("rel") == PARENT and r.get("url", "").endswith("/workItems/42")]
    assert [e["link"] for e in kinds(run, "finding_issue_opened")] == ["parent", "parent"]
    body = (run.dir / "pr.md").read_text(encoding="utf-8")
    for number in (1000, 1001):
        assert f" (filed as [AB#{number}]({WEB.format(n=number)}))" in body
    skipped = kinds(run, "auto_merge_skipped")
    assert skipped and skipped[-1]["reason"] == "findings_filed"
    assert_no_leaks(flow_repo, ado)


def test_boards_seam_url_is_never_linked(flow_repo, ado, monkeypatch):
    boards, run, status = findings_run(flow_repo, ado, monkeypatch)
    assert status == "done", run.state["waiting"]
    assert len(boards.created) == 2
    body = (run.dir / "pr.md").read_text(encoding="utf-8")
    assert "filed as" not in body and "127.0.0.1" not in body
    assert_no_leaks(flow_repo, ado)


def test_boards_failed_create_stops_and_retry_files_the_rest(flow_repo, ado, monkeypatch):
    boards, run, status = findings_run(flow_repo, ado, monkeypatch, setup=lambda b: b.fail("POST", "wit/workitems/$", 500))
    assert status == "waiting_human" and run.refresh()["waiting"]["kind"] == "finding_untracked"
    run_control.retry(run, run.refresh()["waiting"]["key"], by="me")
    assert go(flow_repo, run) == "done"
    assert len(boards.created) == 2  # the failed call made nothing; the retry filed the rest
    assert len(kinds(run, "finding_issue_opened")) == 2
    assert_no_leaks(flow_repo, ado)


def test_boards_failed_create_is_waived_by_approve(flow_repo, ado, monkeypatch):
    boards, run, status = findings_run(flow_repo, ado, monkeypatch, setup=lambda b: b.fail("POST", "wit/workitems/$", 500))
    assert status == "waiting_human"
    before = len(boards.created)
    approve(run, run.refresh()["waiting"]["key"], by="me")
    assert go(flow_repo, run) == "done"
    assert len(boards.created) == before
    assert_no_leaks(flow_repo, ado)


def test_boards_refused_parent_link_goes_on(flow_repo, ado, monkeypatch):
    boards, run, status = findings_run(flow_repo, ado, monkeypatch,
                                       setup=lambda b: b.refuse_relation(PARENT, times=2))
    assert status == "done", run.state["waiting"]
    assert [e["link"] for e in kinds(run, "finding_issue_opened")] == ["related", "related"]
    assert not kinds(run, "finding_link_failed")
    assert_no_leaks(flow_repo, ado)


def test_boards_both_links_refused_is_an_event_per_finding(flow_repo, ado, monkeypatch):
    def refuse(boards):
        boards.refuse_relation(PARENT, times=2)
        boards.refuse_relation("System.LinkTypes.Related", times=2)

    boards, run, status = findings_run(flow_repo, ado, monkeypatch, setup=refuse)
    assert status == "done", run.state["waiting"]
    assert len(kinds(run, "finding_link_failed")) == 2
    assert len(boards.created) == 2
    assert_no_leaks(flow_repo, ado)


def test_boards_security_or_vuln_run_files_nothing(flow_repo, ado, monkeypatch):
    monkeypatch.setattr(overlays, "security_path", lambda cfg, ctx: True)
    boards, run, status = findings_run(flow_repo, ado, monkeypatch)
    assert status == "waiting_human"
    assert run.refresh()["waiting"]["kind"] == "finding_untracked"
    assert run.refresh()["waiting"]["summary"].endswith("they are not filed as issues or work items here.")
    assert boards.created == []
    assert_no_leaks(flow_repo, ado)
