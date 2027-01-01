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


def test_open_comment_names_the_run_the_commit_and_each_finding():
    text = finding_issues.open_comment("run-1", "abc123", [{"severity": "high", "file": "a.py", "line": 3,
                                                            "text": "the change was lost"}])
    assert "run-1" in text and "`abc123`" in text
    assert "- high a.py:3: the change was lost" in text.splitlines()


def test_open_comment_keeps_hostile_text_to_one_plain_line():
    hostile = {"severity": "high", "file": "@org", "text": "@team see\n[x](https://evil.example) <b>"}
    text = finding_issues.open_comment("run-1", "abc123", [hostile])
    (row,) = [ln for ln in text.splitlines() if ln.startswith("- ")]
    assert "@team" not in row and "@org" not in row and "://" not in row and "](" not in row and "<b>" not in row


def test_open_comment_stays_under_the_hosts_limit():
    many = [{"severity": "high", "text": "x" * 100_000}] * 100
    text = finding_issues.open_comment("run-1", "abc123", many)
    rows = [ln for ln in text.splitlines() if ln.startswith("- ")]
    assert len(text) <= finding_issues.COMMENT_CAP
    assert text.splitlines()[-1] == f"and {100 - len(rows)} more, in the record run-1"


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


HOSTILE = ["<script>alert(1)</script>", "</pre><img src=x onerror=1>", "--><b>x</b><!--", "a & b \"q\" 'q'",
           "javascript:alert(1)", "@alice", "https://evil.example/x", "a\x00b\x07c", "x" * 10_000]
RUNNER_TAGS = {"<ul>", "</ul>", "<li>", "</li>", "<pre>", "</pre>"}
MARKER_COMMENT = re.compile(r"<!-- agentflow-finding: [A-Za-z0-9_.:-]+ [A-Za-z0-9_.:-]+ -->")


@pytest.mark.parametrize("hostile", HOSTILE)
def test_html_body_holds_only_runner_tags(hostile):
    finding = {"severity": "medium", "file": hostile, "line": 3, "text": hostile, "key": hostile}
    out = finding_issues.html_body(finding, {"run_id": hostile, "pr_url": hostile, "source": hostile, "attempts": 2})
    markers = MARKER_COMMENT.findall(out)
    assert len(markers) == 1
    tags = re.findall(r"<[^>]*>", out.replace(markers[0], ""))
    assert tags and set(tags) <= RUNNER_TAGS
    assert out.count("<pre>") == 1
    assert "<a" not in out.lower() and "<script" not in out.lower()
    assert not any("onerror=" in t or "style=" in t or "javascript:" in t for t in tags)


def test_html_body_text_is_escaped_inside_the_pre():
    out = finding_issues.html_body({**MEDIUM, "text": "</pre><b>x</b> a & b @bob"}, CTX)
    inside = out.split("<pre>", 1)[1].split("</pre>", 1)[0]
    assert inside == "&lt;/pre&gt;&lt;b&gt;x&lt;/b&gt; a &amp; b @" + ZWSP + "bob"


def test_html_body_marker_cannot_be_closed():
    out = finding_issues.html_body(MEDIUM, {**CTX, "run_id": "r--> <b>"})
    assert out.count("<!--") == 1 and out.count("-->") == 1
    assert out.rstrip().endswith("-->")
    marker = MARKER_COMMENT.search(out)
    assert marker is not None
    ids = marker.group(0)[len("<!-- agentflow-finding: "):-len(" -->")]
    assert "--" not in ids and len(ids.split(" ")) == 2


def test_marker_id_keeps_the_safe_set_only():
    assert finding_issues._marker_id("R1.a:b_c-d") == "R1.a:b_c-d"
    assert finding_issues._marker_id("a--b") == "a-b"
    assert finding_issues._marker_id("--x--") == "x"
    assert finding_issues._marker_id("a b>") == "a_b_"
    assert finding_issues._marker_id("---") == "_"
    assert finding_issues._marker_id("") == "_"


def test_html_body_cut_note_only_when_cut():
    fits = finding_issues.html_body({**MEDIUM, "text": "x" * finding_issues.TEXT_CAP}, CTX)
    assert "(cut at" not in fits
    cut = finding_issues.html_body({**MEDIUM, "text": "x" * (finding_issues.TEXT_CAP + 1)}, CTX)
    assert cut.count("(cut at 4000 characters)") == 1
    assert "x" * (finding_issues.TEXT_CAP + 1) not in cut


def test_html_body_lists_the_same_facts_as_body():
    out = finding_issues.html_body(MEDIUM, {**CTX, "source": "AB#42"})
    for line in ("<li>Severity: medium</li>", "<li>Source: AB#42</li>", "<li>Fix attempts: 2</li>",
                 "<li>Place: src/a.py:3</li>", "<li>Step: review/branch_review</li>", "<li>Run: R1</li>"):
        assert line in out
    assert out.index("<ul>") < out.index("<li>Severity") < out.index("</ul>") < out.index("<pre>")


@pytest.mark.parametrize("url", ["https://dev.azure.com/contoso/Fabrikam%20Fiber/_workitems/edit/7",
                                 "https://contoso.visualstudio.com/P/_workitems/edit/7"])
def test_work_item_url_matches_both_forms(url):
    match = finding_issues.WORK_ITEM_URL.fullmatch(url)
    assert match is not None and match.group(1) == "7"


@pytest.mark.parametrize("url", [
    "http://dev.azure.com/contoso/P/_workitems/edit/7", "http://127.0.0.1:8080/contoso/P/_workitems/edit/7",
    "https://evil.com/contoso/P/_workitems/edit/7", "https://dev.azure.com.evil.com/contoso/P/_workitems/edit/7",
    "https://u:p@dev.azure.com/contoso/P/_workitems/edit/7", "https://dev.azure.com/contoso/a/b/_workitems/edit/7",
    "https://dev.azure.com/contoso/P/_workitems/edit/7?x=1", "https://dev.azure.com/contoso/P/_workitems/edit/7#x",
    "https://dev.azure.com/contoso/P/_workitems/edit/7/more", "https://dev.azure.com/contoso/P/_workitems/edit/07",
    "https://dev.azure.com/contoso/P/_workitems/edit/0"])
def test_work_item_url_refuses_other_urls(url):
    assert finding_issues.WORK_ITEM_URL.fullmatch(url) is None


@pytest.mark.parametrize("url", ["https://dev.azure.com/contoso/../_workitems/edit/7",
                                 "https://dev.azure.com/contoso/P%2Fx/_workitems/edit/7"])
def test_work_item_url_keeps_the_host_for_odd_project_text(url):
    from urllib.parse import urlsplit

    assert finding_issues.WORK_ITEM_URL.fullmatch(url) is not None
    assert urlsplit(url).hostname == "dev.azure.com"


def test_work_item_url_org_grammars_match():
    from agentflow import ado_http, integrations

    pattern = finding_issues.WORK_ITEM_URL.pattern
    assert "dev\\.azure\\.com/" + integrations._ORG.pattern in pattern
    assert ado_http._ORIGINS[1].pattern.removeprefix("https://") in pattern
