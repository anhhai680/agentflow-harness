"""Filing the queued review findings as GitHub issues once `finish` has opened the pull request."""

from __future__ import annotations

from pathlib import Path

import test_ci
from late_review_kit import CI_LATE, spent_rounds, verdict
from late_review_kit import finding as review_finding
from test_feature_lane import SMALL, begin_finish, gh_calls
from test_late_review_push import ship_late

from agentflow import finding_issues, overlays, run_control, tracker, tracker_github
from agentflow.autonomy import finding_line
from agentflow.config import NEVER_RESOLVED
from agentflow.hitl import approve, inbox_items
from agentflow.finding_issue_lane import ERROR_CAP
from agentflow.pipeline import RunOptions, advance, start

KEY = "review/review"
MEDIUM = {"severity": "medium", "file": "src/one.py", "line": 3, "text": "Mật khẩu mặc định còn trong tệp"}
HIGH = {"severity": "high", "file": "src/two.py", "line": 8, "text": "Thiếu kiểm tra quyền khi xóa"}
ISSUE_URL = "https://github.com/acme/repo/issues/{n}"


def queue(run, *findings: dict) -> list[dict]:
    """What the review phase records for `residual_findings: issue`: the review's findings, then each with its digest."""
    run.emit("step_findings", key=KEY, findings=[{**f, "key": KEY} for f in findings], tree="abc")
    queued = [{**f, "key": KEY, "digest": finding_issues.digest(run.id, {**f, "key": KEY})} for f in findings]
    run.emit("findings_queued", phase="review", findings=queued)
    return queued


def issue_creates(log: Path) -> list[list[str]]:
    return [call for call in gh_calls(log) if call[:2] == ["issue", "create"]]


def label_creates(log: Path) -> list[list[str]]:
    return [call for call in gh_calls(log) if call[:2] == ["label", "create"]]


def waiting_kind(run) -> str | None:
    waiting = run.refresh()["waiting"]
    return waiting["kind"] if waiting else None


def finish(flow_repo, *findings: dict):
    run = begin_finish(flow_repo)
    queued = queue(run, *findings)
    return run, queued


def test_finish_files_one_issue_per_queued_finding_and_links_it(flow_repo, gh):
    run, queued = finish(flow_repo, MEDIUM, HIGH)
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    calls = issue_creates(gh)
    assert len(calls) == 2
    for argv, finding in zip(calls, queued, strict=True):
        path = run.dir / "finding-issues" / f"{finding['digest']}.md"
        assert "--body" not in argv and argv[argv.index("--body-file") + 1] == str(path)  # the body is never an argument
        assert not [a for a in argv if "```" in a or "agentflow-finding:" in a]
        assert ("--label", "agentflow:review-finding") in zip(argv, argv[1:], strict=False)
        assert ("--label", f"severity:{finding['severity']}") in zip(argv, argv[1:], strict=False)
        assert path.is_file()
    opened = flow_repo.events(run, "finding_issue_opened")
    assert [e["issue"] for e in opened] == [101, 102]
    assert [e["digest"] for e in opened] == [q["digest"] for q in queued]
    assert run.state["finding_issues"][queued[0]["digest"]]["url"] == ISSUE_URL.format(n=101)
    body = (run.dir / "pr.md").read_text(encoding="utf-8")
    assert f"[#101]({ISSUE_URL.format(n=101)})" in body and f"[#102]({ISSUE_URL.format(n=102)})" in body
    assert [c[:2] for c in gh_calls(gh)].count(["pr", "edit"]) == 1  # the body written again with the links
    issue_text = (run.dir / "finding-issues" / f"{queued[0]['digest']}.md").read_text(encoding="utf-8")
    assert MEDIUM["text"] in issue_text and "Backlog item demo" in issue_text and run.state["pr_url"] in issue_text
    assert [e["link"] for e in opened] == ["", ""]
    assert not flow_repo.events(run, "finding_link_failed")


class _StubHost:
    """A tracker that files work items: HTML bodies, `AB#` references, and one link that failed."""

    name = "stub"
    finding_format = "html"
    ref_prefix = "AB#"

    def __init__(self):
        self.filings = []

    def create_label(self, repo, label, description=None):
        return None

    def __getattr__(self, name):  # everything else is GitHub's
        return getattr(tracker_github.TRACKER, name)

    def file_finding(self, repo, filing):
        self.filings.append(filing)
        return tracker.Filed(7, "https://dev.azure.com/c/P/_workitems/edit/7", "failed", "x" * 500)


def test_a_link_failure_is_an_event_not_a_stop(flow_repo, gh, monkeypatch):
    stub = _StubHost()
    flow_repo.configure(SMALL)
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo", "issue": "42"}, RunOptions(from_phase="ship"))
    queue(run, MEDIUM)
    monkeypatch.setattr(tracker, "for_repo", lambda repo, cfg=None: stub)
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    (opened,) = flow_repo.events(run, "finding_issue_opened")
    (failed,) = flow_repo.events(run, "finding_link_failed")
    assert opened["link"] == "failed" and opened["issue"] == 7
    assert failed["digest"] == opened["digest"] and failed["error"] == "x" * ERROR_CAP
    assert not flow_repo.events(run, "finding_issue_failed")
    (filing,) = stub.filings
    assert filing.body_file.suffix == ".html" and filing.parent == "42"
    assert filing.pr_url == run.state["pr_url"]
    assert filing.labels == ("agentflow:review-finding", "severity:medium")
    assert "Source: AB#42" in filing.body_file.read_text(encoding="utf-8")


def test_untracked_summary_names_no_host(flow_repo, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_FAIL_ONCE", "issue create")
    run, _ = finish(flow_repo, MEDIUM)
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    assert run.refresh()["waiting"]["summary"] == "1 finding(s) could not be filed as issues or work items."


def test_the_security_summary_names_no_host(flow_repo, gh, monkeypatch):
    monkeypatch.setattr(overlays, "security_path", lambda cfg, ctx: True)
    run, _ = finish(flow_repo, MEDIUM)
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    assert run.refresh()["waiting"]["summary"].endswith("they are not filed as issues or work items here.")


def test_a_re_entry_files_nothing_new(flow_repo, gh):
    run, _ = finish(flow_repo, MEDIUM, HIGH)
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    assert len(issue_creates(gh)) == 2


def test_an_issue_create_failure_stops_as_finding_untracked(flow_repo, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_FAIL_ONCE", "issue create")
    run, queued = finish(flow_repo, MEDIUM, HIGH)
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    assert len(flow_repo.events(run, "finding_issue_failed")) == 1
    assert len(flow_repo.events(run, "finding_issue_opened")) == 1
    assert waiting_kind(run) == "finding_untracked" and "finding_untracked" in NEVER_RESOLVED
    (item,) = [i for i in inbox_items(flow_repo.root) if i["run_id"] == run.id]
    text = run.inbox_path(item["key"]).read_text(encoding="utf-8")
    assert finding_line(queued[0]) in text and finding_line(queued[1]) not in text  # only what is still unfiled
    assert not [e for e in flow_repo.events(run, "hitl_approved")]  # the runner never settled it itself


def test_approving_finding_untracked_ships_them_as_text(flow_repo, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_FAIL_ONCE", "issue create")
    run, _ = finish(flow_repo, MEDIUM, HIGH)
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    approve(run, run.refresh()["waiting"]["key"], by="me")
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    assert len(issue_creates(gh)) == 2  # the failed call and the one that filed; nothing new after the approval


def test_retry_files_only_the_rest(flow_repo, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_FAIL_ONCE", "issue create")
    run, _ = finish(flow_repo, MEDIUM, HIGH)
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    run_control.retry(run, run.refresh()["waiting"]["key"], by="me")
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    assert len(issue_creates(gh)) == 3
    assert len(flow_repo.events(run, "finding_issue_opened")) == 2


def test_a_label_failure_is_an_event_and_the_issue_is_still_filed(flow_repo, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_FAIL_ON", "label create")
    run, _ = finish(flow_repo, MEDIUM, HIGH)
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    failed = flow_repo.events(run, "finding_label_failed")
    assert sorted(e["label"] for e in failed) == ["agentflow:review-finding", "severity:high", "severity:medium"]
    calls = issue_creates(gh)
    assert len(calls) == 2 and not [a for argv in calls for a in argv if a == "--label"]


def test_an_existing_label_is_no_failure(flow_repo, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_LABEL_EXISTS", "1")
    run, _ = finish(flow_repo, MEDIUM, HIGH)
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    assert not flow_repo.events(run, "finding_label_failed")
    assert all(("--label", "agentflow:review-finding") in zip(argv, argv[1:], strict=False) for argv in issue_creates(gh))


def test_a_reply_that_is_no_issue_url_is_a_failure(flow_repo, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_ISSUE_REPLY", "https://github.com/acme/repo/pull/9")
    run, _ = finish(flow_repo, MEDIUM)
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    assert flow_repo.events(run, "finding_issue_failed") and not flow_repo.events(run, "finding_issue_opened")
    assert waiting_kind(run) == "finding_untracked"
    assert "pull/9" not in (run.dir / "pr.md").read_text(encoding="utf-8")


def test_a_security_run_at_filing_files_nothing(flow_repo, gh, monkeypatch):
    monkeypatch.setattr(overlays, "security_path", lambda cfg, ctx: True)
    run, queued = finish(flow_repo, MEDIUM, HIGH)
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    assert not issue_creates(gh) and not label_creates(gh)
    assert waiting_kind(run) == "finding_untracked"
    (item,) = [i for i in inbox_items(flow_repo.root) if i["run_id"] == run.id]
    text = run.inbox_path(item["key"]).read_text(encoding="utf-8")
    assert all(finding_line(q) in text for q in queued)


def ci_with_a_finding(flow_repo, log: Path, monkeypatch):
    """A bug run whose CI fix's late review leaves one medium finding to be filed."""
    checks = log.with_name("checks.json")
    monkeypatch.setenv("FAKE_GH_CHECKS", str(checks))
    test_ci.Gh(log, checks).play(test_ci.FAIL, test_ci.PASS)
    spent_rounds(monkeypatch)  # no fix round: the finding is left over
    patch ={**test_ci.PIPE, "autonomy": {"finding_rounds": 0, "residual_findings": "issue"}}
    return ship_late(flow_repo, patch, acts={test_ci.FIX: [test_ci.change()], CI_LATE: [verdict(review_finding("medium"))]})


def readies(log: Path) -> list[int]:
    """Where in the fake `gh`'s log each `pr ready` call is."""
    return [i for i, call in enumerate(gh_calls(log)) if call[:2] == ["pr", "ready"]]


def test_ci_files_its_findings_before_ready(flow_repo, gh, monkeypatch):
    run = ci_with_a_finding(flow_repo, gh, monkeypatch)
    monkeypatch.setenv("FAKE_GH_FAIL_ONCE", "pr ready")  # a second pass over the ready mark
    assert test_ci.go(flow_repo, run) == "waiting_human"
    assert waiting_kind(run) == "blocked"
    approve(run, "ship/ci", by="me")
    assert test_ci.go(flow_repo, run) == "done", run.state["waiting"]
    (created,) = [i for i, call in enumerate(gh_calls(gh)) if call[:2] == ["issue", "create"]]
    assert len(readies(gh)) == 2 and created < readies(gh)[0]
    (opened,) = flow_repo.events(run, "finding_issue_opened")
    assert f"[#{opened['issue']}]" in (run.dir / "pr.md").read_text(encoding="utf-8")


def test_a_finding_ci_cannot_file_stops_before_ready(flow_repo, gh, monkeypatch):
    run = ci_with_a_finding(flow_repo, gh, monkeypatch)
    monkeypatch.setenv("FAKE_GH_FAIL_ON", "issue create")
    assert test_ci.go(flow_repo, run) == "waiting_human"
    assert waiting_kind(run) == "finding_untracked" and run.state["waiting"]["key"] == "ship/ci"
    assert not readies(gh) and not flow_repo.events(run, "pr_marked_ready")


def test_no_queued_findings_files_nothing(flow_repo, gh):
    run = begin_finish(flow_repo)
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    assert [c[:2] for c in gh_calls(gh)] == [["pr", "create"], ["pr", "view"]]
