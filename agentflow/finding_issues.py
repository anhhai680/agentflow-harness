"""The pure rules that turn a review finding the refine rounds could not fix into a GitHub issue.

A leftover `medium` or `high` finding of a code review is filed as one issue instead of stopping the run for a human
(`autonomy.residual_findings: issue`). This module decides which findings are filed, how an issue reads and which
queued findings are still owed; it reads no file, no clock and no config, and runs no `gh`. The finding's text is a
reviewer's (a model's), so it only ever goes into the issue inside a fenced block, made safe first.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
from collections.abc import Mapping

FILED_SEVERITIES = ("medium", "high")  # `critical` always goes to a human; lower severities stay PR text
LABEL = "agentflow:review-finding"
TEXT_CAP = 4000  # characters of the finding's text an issue quotes
TITLE_CAP = 80  # characters of an issue's title
COMMENT_CAP = 60_000  # characters of `open_comment`; GitHub refuses a comment over 65,536
MARKER = "<!-- agentflow-finding: {run_id} {digest} -->"
# what `gh issue create` prints on success on github.com: the new issue's URL and nothing else; a GitHub Enterprise
# host's pattern is `issue_url(hostname)`
ISSUE_URL =re.compile(r"https://github\.com/[A-Za-z0-9-]+/[A-Za-z0-9._-]+/issues/([1-9][0-9]*)")
# an Azure Boards work item's web URL as `AzureTracker.web_url` writes it (the organization grammars are
# `integrations._ORG` and `ado_http._ORIGINS`'; the project is one quoted segment); used with `fullmatch` only
WORK_ITEM_URL = re.compile(
    r"https://(?:dev\.azure\.com/[A-Za-z0-9][A-Za-z0-9-]{0,49}|[a-z0-9][a-z0-9-]{0,49}\.visualstudio\.com)"
    r"/[A-Za-z0-9._~%-]{1,768}/_workitems/edit/([1-9][0-9]{0,9})")

_ZWSP ="​"  # between `@` and the name: GitHub then writes no mention


def _severity(finding: dict) -> str:
    return str(finding.get("severity") or "").strip().lower()


def _text(finding: dict) -> str:
    from agentflow import autonomy  # `autonomy` imports this module, so it cannot be imported at the top

    return autonomy.finding_text(finding)


def _inline(value: object, cap: int = 200) -> str:
    """A model-written value as one plain line: no mention, no link and no markup that could build one."""
    text = " ".join(str(value).split()).replace("@", "@" + _ZWSP).replace("://", ":" + _ZWSP + "//")
    return re.sub(r"[\[\]<>`]", "_", text)[:cap]


def eligible(lane: str, security: bool, finding: dict) -> bool:
    """True when a leftover finding may become a GitHub issue: medium or high, and never in a vuln or security run."""
    if lane == "vuln" or security:
        return False
    return _severity(finding) in FILED_SEVERITIES


def digest(run_id: str, finding: dict) -> str:
    """The first 16 hex characters of a hash of the run id and the finding's step, severity, place and text: what makes
    one finding of one run the same finding again (the text's whitespace and the severity's case do not count)."""
    parts = [run_id, finding.get("key"), _severity(finding), finding.get("file"), finding.get("line"), _text(finding)]
    return hashlib.sha256(json.dumps(parts, default=str).encode("utf-8")).hexdigest()[:16]


def _place(finding: dict) -> str:
    """`file:line`, `file` when there is no line, and "" when there is no file."""
    file = _inline(finding.get("file") or "")
    if not file:
        return ""
    line = _inline(finding.get("line") if finding.get("line") is not None else "")
    return f"{file}:{line}" if line else file


def open_comment(run_id: str, sha: str, findings: list[dict]) -> str:
    """The pull request comment for findings a person approved pushing: a `sync-prs` record writes no description, so
    this is where they show. One plain line each; the rows that would pass `COMMENT_CAP` are counted, not written."""
    run = _inline(run_id)
    lines = [f"A person approved pushing the sync commit `{_inline(sha)}` (agentflow {run}) with these review findings "
             f"still open:", ""]
    size = len("\n".join(lines))
    for number, finding in enumerate(findings):
        label = " ".join(p for p in (_inline(_severity(finding)) or "unknown", _place(finding)) if p)
        row = f"- {label}: {_inline(_text(finding), TEXT_CAP)}"
        size += len(row) + 1
        if size > COMMENT_CAP - 200:  # room for the line that counts what is left out
            lines.append(f"and {len(findings) - number} more, in the record {run}")
            break
        lines.append(row)
    return "\n".join(lines)


def title(finding: dict) -> str:
    """`[agentflow] <severity> finding: <place> <excerpt>` as one line of at most `TITLE_CAP` characters (cut with `…`)."""
    parts = [f"[agentflow] {_inline(_severity(finding))} finding:", _place(finding), _inline(_text(finding), 10_000)]
    line = " ".join(p for p in parts if p)
    return line if len(line) <= TITLE_CAP else line[:TITLE_CAP - 1].rstrip() + "…"


def body(finding: dict, ctx: dict) -> str:
    """The issue's body: engine-written lines, then the finding's text in a fenced block, then the hidden marker.

    `ctx` has `run_id`, `pr_url`, `source` (`#N`, `Backlog item <id>` or "") and `attempts` (fix attempts made). The text
    has each run of 3 or more backticks shortened to 2 (so the 3-backtick fence cannot be closed from inside), each `@`
    given a zero-width space and a cut at `TEXT_CAP` characters; no line is a link or a command built from it.
    """
    run_id = str(ctx.get("run_id") or "")
    pr_url = " ".join(str(ctx.get("pr_url") or "").split()) or "none"
    attempts = ctx.get("attempts")
    text = re.sub(r"`{3,}", "``", _text(finding)).replace("@", "@" + _ZWSP)
    cut = len(text) > TEXT_CAP
    lines = [
        f"- Severity: {_inline(_severity(finding)) or 'unknown'}",
        f"- Place: {_place(finding) or 'unknown'}",
        f"- Step: {_inline(finding.get('key') or '') or 'unknown'}",
        f"- Run: {_inline(run_id) or 'unknown'}",
        f"- Pull request: {pr_url}",
        f"- Source: {_inline(ctx.get('source') or '') or 'none'}",
        f"- Fix attempts: {attempts if isinstance(attempts, int) and not isinstance(attempts, bool) else 0}",
        "",
        "```",
        text[:TEXT_CAP],
        "```",
    ]
    if cut:
        lines.append(f"(cut at {TEXT_CAP} characters)")
    lines += ["", MARKER.format(run_id=_inline(run_id), digest=digest(run_id, finding))]
    return "\n".join(lines) + "\n"


def _marker_id(value: str) -> str:
    """A marker comment's id: each character outside `[A-Za-z0-9_.:-]` is `_`, a run of `-` is one `-` (so `--` never
    closes the comment), no `-` starts or ends it, and an empty result is `_`."""
    return re.sub(r"-+", "-", re.sub(r"[^A-Za-z0-9_.:-]", "_", value)).strip("-") or "_"


def html_body(finding: dict, ctx: dict) -> str:
    """The same facts as `body`, as the HTML a work item's description holds, where no Markdown renders.

    Its only tags are the runner's own: `<ul>`, `<li>`, one `<pre>` and one marker comment. Every value, and the
    finding's text, is escaped with `html.escape`, so no model text builds a tag, an attribute, a link or a comment end.
    `ctx` is `body`'s. The pull request is plain text, never an `<a>`. It never raises for any `finding` dict.
    """
    run_id = str(ctx.get("run_id") or "")
    pr_url = " ".join(str(ctx.get("pr_url") or "").split()) or "none"
    attempts = ctx.get("attempts")
    text = _text(finding).replace("@", "@" + _ZWSP)

    def esc(value: str) -> str:
        return html.escape(value, quote=True)

    items = [
        f"Severity: {_inline(_severity(finding)) or 'unknown'}",
        f"Place: {_place(finding) or 'unknown'}",
        f"Step: {_inline(finding.get('key') or '') or 'unknown'}",
        f"Run: {_inline(run_id) or 'unknown'}",
        f"Pull request: {_inline(pr_url, 2000)}",
        f"Source: {_inline(ctx.get('source') or '') or 'none'}",
        f"Fix attempts: {attempts if isinstance(attempts, int) and not isinstance(attempts, bool) else 0}",
    ]
    lines = ["<ul>", *(f"<li>{esc(item)}</li>" for item in items), "</ul>", f"<pre>{esc(text[:TEXT_CAP])}</pre>"]
    if len(text) > TEXT_CAP:
        lines.append(f"(cut at {TEXT_CAP} characters)")
    lines.append(MARKER.format(run_id=_marker_id(run_id), digest=_marker_id(digest(run_id, finding))))
    return "\n".join(lines) + "\n"


def labels(finding: dict) -> list[str]:
    return [LABEL, f"severity:{_severity(finding)}"]


def issue_url(hostname: str | None = None) -> re.Pattern[str]:
    """The pattern of an issue's URL: github.com's (`ISSUE_URL`) for None, else the one on the GitHub Enterprise host
    `hostname`, `https` only. Use it with `fullmatch`."""
    if hostname is None:
        return ISSUE_URL
    return re.compile(r"https://" + re.escape(hostname) + r"/[A-Za-z0-9-]+/[A-Za-z0-9._-]+/issues/([1-9][0-9]*)")


def filed_number(state: Mapping[str, object], url: str) -> str | None:
    """The number of a finding filed as an issue on the run's own host (its `gitlab_host`, else its `ghe_host`, else
    github.com), or None for any other URL."""
    host = state.get("gitlab_host")
    if isinstance(host, str) and host:
        from agentflow import gitlab_issues

        match = gitlab_issues.any_url(host).fullmatch(url)
        return match.group(2) if match else None
    host = state.get("ghe_host")
    match = issue_url(host if isinstance(host, str) and host else None).fullmatch(url)
    return match.group(1) if match else None


def issue_number(url: str, hostname: str | None = None) -> int:
    """The issue number of the URL `gh issue create` printed (on `hostname`, a GitHub Enterprise host, when given);
    raises `ValueError` for anything but an issue's URL."""
    match = issue_url(hostname).fullmatch(url.strip())
    if match is None:
        raise ValueError(f"not an issue URL: {url.strip()[:200]!r}")
    return int(match.group(1))


def pending(events: list[dict]) -> list[dict]:
    """The queued findings still owed an issue, each once, in the order they were queued.

    A finding is owed until a `finding_issue_opened` carries its digest. A person's approval of a `finding_untracked`
    stop waives what was owed then (the findings go on as PR text), and a `step_retry` of that stop's step owes it again.
    """
    queued: dict[str, dict] = {}
    filed: set[str] = set()
    waived: set[str] = set()
    waived_key: str | None = None
    for event in events:
        kind = event.get("type")
        if kind == "findings_queued":
            for finding in event.get("findings") or []:
                if isinstance(finding, dict) and finding.get("digest"):
                    queued.setdefault(finding["digest"], finding)
        elif kind == "finding_issue_opened":
            filed.add(event.get("digest"))
        elif kind == "hitl_approved" and event.get("kind") == "finding_untracked":
            waived, waived_key = set(queued) - filed, event.get("key")
        elif kind == "step_retry" and waived_key is not None and event.get("key") == waived_key:
            waived = set()
    return [f for d, f in queued.items() if d not in filed and d not in waived]
