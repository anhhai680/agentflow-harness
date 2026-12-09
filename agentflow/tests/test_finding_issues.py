"""The pure rules that turn a review finding a run could not fix into a GitHub issue (`finding_issues.py`)."""
import re

import pytest

from agentflow import finding_issues, tracker_github

MEDIUM = {"severity": "medium", "file": "src/a.py", "line": 3, "text": "leaks the handle",
          "key": "review/branch_review"}
CTX = {"run_id": "R1", "pr_url": "https://github.com/o/r/pull/7", "source": "#81", "attempts": 2}
ZWSP = "​"


@pytest.mark.parametrize(("lane", "security", "severity", "ok"), [
    ("feature", False, "medium", True), ("bug", False, "high", True), ("feature", False, "HIGH", True),
    ("feature", False, "critical", False), ("feature", False, "", False), ("feature", False, "minor", False),
    ("vuln", False, "medium", False), ("feature", True, "high", False)])
def test_eligible(lane, security, severity, ok):
    assert finding_issues.eligible(lane, security, {**MEDIUM, "severity": severity}) is ok


def test_eligible_without_a_severity_key():
    assert finding_issues.eligible("feature", False, {"text": "t"}) is False


def test_digest_is_stable_and_names_its_parts():
    base = finding_issues.digest("R1", MEDIUM)
    assert base == finding_issues.digest("R1", dict(MEDIUM))
    assert len(base) == 16 and re.fullmatch("[0-9a-f]{16}", base)
    for changed in (finding_issues.digest("R2", MEDIUM),
                    finding_issues.digest("R1", {**MEDIUM, "key": "review/other"}),
                    finding_issues.digest("R1", {**MEDIUM, "severity": "high"}),
                    finding_issues.digest("R1", {**MEDIUM, "file": "src/b.py"}),
                    finding_issues.digest("R1", {**MEDIUM, "line": 4}),
                    finding_issues.digest("R1", {**MEDIUM, "text": "leaks another handle"})):
        assert changed != base
    # what the runner does not count as a change: the severity's case and the text's whitespace
    assert finding_issues.digest("R1", {**MEDIUM, "severity": "MEDIUM"}) == base
    assert finding_issues.digest("R1", {**MEDIUM, "text": "  leaks\n the   handle "}) == base


def test_title_is_one_capped_line():
    t = finding_issues.title({**MEDIUM, "text": "first\nsecond " + "x" * 200})
    assert t.startswith("[agentflow] medium finding: src/a.py:3 first")
    assert "\n" not in t and len(t) <= 80 and t.endswith("…")


def test_title_keeps_a_short_excerpt_whole():
    assert finding_issues.title(MEDIUM) == "[agentflow] medium finding: src/a.py:3 leaks the handle"


def test_title_without_a_place():
    assert finding_issues.title({"severity": "high", "text": "t", "key": "k"}) == "[agentflow] high finding: t"


def test_title_with_a_file_but_no_line():
    t = finding_issues.title({"severity": "high", "file": "src/a.py", "text": "t", "key": "k"})
    assert t == "[agentflow] high finding: src/a.py t"


def test_title_does_not_mention_anyone():
    t = finding_issues.title({**MEDIUM, "text": "ping @org/team now"})
    assert "@org" not in t and f"@{ZWSP}org/team" in t


def test_body_carries_the_run_step_pr_and_source():
    b = finding_issues.body(MEDIUM, CTX)
    for line in ("- Severity: medium", "- Place: src/a.py:3", "- Step: review/branch_review", "- Run: R1",
                 "- Pull request: https://github.com/o/r/pull/7", "- Source: #81", "- Fix attempts: 2"):
        assert line in b.splitlines()
    assert f"<!-- agentflow-finding: R1 {finding_issues.digest('R1', MEDIUM)} -->" in b
    assert b.rstrip().endswith("-->")
    assert "leaks the handle" in b


def test_body_without_a_source_or_a_place():
    b = finding_issues.body({"severity": "high", "text": "t", "key": "k"}, {**CTX, "source": ""})
    assert "- Source: none" in b.splitlines() and "- Place: unknown" in b.splitlines()


def test_body_keeps_hostile_text_inside_its_fence():
    text = "see @org/team ````` end\n<!-- x -->\n" + "y" * 10_000
    b = finding_issues.body({**MEDIUM, "text": text}, CTX)
    assert "@org" not in b and f"@{ZWSP}org/team" in b
    lines = b.splitlines()
    opens = [i for i, ln in enumerate(lines) if re.fullmatch(r"`{3,}", ln)]
    assert len(opens) == 2  # opened and closed exactly once, and nothing in the text closes it early
    assert lines[opens[0]] == lines[opens[1]]
    quoted = "\n".join(lines[opens[0] + 1:opens[1]])
    assert len(quoted) <= finding_issues.TEXT_CAP
    assert "(cut at 4000 characters)" in lines[opens[1] + 1:]
    assert "`" * 3 not in quoted


def test_body_marks_no_cut_when_the_text_fits():
    assert "(cut at 4000 characters)" not in finding_issues.body(MEDIUM, CTX)


def test_body_place_cannot_carry_a_link_or_a_mention():
    hostile = {**MEDIUM, "file": "[x](https://evil.example/a)\n@org", "line": None}
    place = next(ln for ln in finding_issues.body(hostile, CTX).splitlines() if ln.startswith("- Place:"))
    assert "](" not in place and "@org" not in place and "://" not in place


def test_labels_and_argv():
    assert finding_issues.labels(MEDIUM) == ["agentflow:review-finding", "severity:medium"]
    assert finding_issues.labels({**MEDIUM, "severity": "HIGH"})[1] == "severity:high"
    argv = tracker_github.create_argv("T", "/r/finding-issues/d.md", ["a", "b"])
    assert argv == ["issue", "create", "--title", "T", "--body-file", "/r/finding-issues/d.md",
                    "--label", "a", "--label", "b"]


def test_issue_number_reads_an_issue_url():
    assert finding_issues.issue_number("https://github.com/o/r.x/issues/42\n") == 42


@pytest.mark.parametrize("reply", ["https://github.com/o/r/pull/3", "https://github.com/o/r/issues/3?x=1",
                                   "", "https://evil.example/o/r/issues/3", "https://github.com/o/r/issues/0",
                                   "see https://github.com/o/r/issues/3"])
def test_issue_number_refuses_anything_but_an_issue_url(reply):
    with pytest.raises(ValueError):
        finding_issues.issue_number(reply)


def _queued(*findings):
    return {"type": "findings_queued", "key": "review/branch_review",
            "findings": [{**f, "digest": finding_issues.digest("R1", f)} for f in findings]}


OTHER = {**MEDIUM, "text": "second problem"}


def test_pending_lists_the_queued_findings_in_order():
    got = finding_issues.pending([_queued(MEDIUM, OTHER)])
    assert [f["text"] for f in got] == ["leaks the handle", "second problem"]


def test_pending_skips_a_filed_digest():
    events = [_queued(MEDIUM, OTHER),
              {"type": "finding_issue_opened", "digest": finding_issues.digest("R1", MEDIUM), "issue": 5}]
    assert [f["text"] for f in finding_issues.pending(events)] == ["second problem"]


def test_pending_ignores_a_failed_filing():
    events = [_queued(MEDIUM), {"type": "finding_issue_failed", "digest": finding_issues.digest("R1", MEDIUM)}]
    assert len(finding_issues.pending(events)) == 1


def test_pending_dedupes_by_digest():
    assert len(finding_issues.pending([_queued(MEDIUM), _queued(MEDIUM)])) == 1


def test_pending_drops_findings_a_person_approved_and_retry_restores_them():
    approved = {"type": "hitl_approved", "by": "human", "key": "finish", "kind": "finding_untracked"}
    events = [_queued(MEDIUM), approved]
    assert finding_issues.pending(events) == []
    # a finding queued after the approval is still owed
    assert [f["text"] for f in finding_issues.pending([*events, _queued(OTHER)])] == ["second problem"]
    retried = [*events, {"type": "step_retry", "by": "human", "key": "finish"}]
    assert [f["text"] for f in finding_issues.pending(retried)] == ["leaks the handle"]


def test_pending_ignores_other_approvals_and_retries():
    events = [_queued(MEDIUM), {"type": "hitl_approved", "key": "x", "kind": "conformance_failed"},
              {"type": "step_retry", "key": "x"}]
    assert len(finding_issues.pending(events)) == 1
