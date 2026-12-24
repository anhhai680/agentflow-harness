"""The `Security advisory` section of a vuln run's pull request, written at `finish`; `vuln` holds the facts it
reads."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agentflow.vuln import (
    CVE_ID,
    ECOSYSTEMS,
    GHSA_ID,
    SEVERITIES,
    TARGET_MAX,
    AlertError,
    _accepted_by,
    _reviews,
    _url,
    read_alert,
)

if TYPE_CHECKING:
    from agentflow.state import Run

SCOPE_SHOWN = 10  # paths the code-change line names before `and <n> more`


def code(text: object) -> str:
    """`text` as inline code, with no backtick of its own that could close the span early."""
    return "`" + str(text).replace("`", "") + "`"


def _last_ok(events: list[dict], expect: str, before: int | None = None) -> dict | None:
    found = [e for e in events if e.get("type") == "expectation_checked" and e.get("expect") == expect
             and e.get("ok") is True and not e.get("forbidden") and (before is None or e["seq"] < before)]
    return found[-1] if found else None


def _probe_line(events: list[dict], pushed_tree: str) -> str:
    """`Probe: present (<ids>) → cleared` from the last passing cleared check on `pushed_tree` (the tree of the head
    the pull request shows) and the last passing present check before it. A passing pair on another tree only (a CI
    fix or a re-sync changed the head since) is `Probe: not re-checked on the pushed head`; no passing pair at all is
    `Probe: not cleared`. Only an id of the advisory patterns is shown."""
    from agentflow.config import ADVISORY_CLEARED, ADVISORY_PRESENT

    def pair(tree: str | None) -> tuple[dict, dict] | None:
        for cleared in reversed([e for e in events if e.get("type") == "expectation_checked"
                                 and e.get("expect") == ADVISORY_CLEARED and e.get("ok") is True
                                 and not e.get("forbidden") and (tree is None or e.get("tree") == tree)]):
            present = _last_ok(events, ADVISORY_PRESENT, cleared["seq"])
            if present is not None:
                return present, cleared
        return None

    found = pair(pushed_tree) if pushed_tree else None
    if found is None:
        return "Probe: not re-checked on the pushed head" if pair(None) else "Probe: not cleared"
    ids = [str(i) for i in found[0].get("matched") or [] if GHSA_ID.fullmatch(str(i)) or CVE_ID.fullmatch(str(i))]
    return f"Probe: present ({', '.join(ids)}) → cleared"


def _versions(facts: object) -> str:
    """`Target: <from> → <to>` from the triage's cleaned facts, each as inline code cut to `TARGET_MAX`, or `unknown`;
    `Target: unknown` when neither is known."""
    from agentflow.hitl import clean_fact

    def one(field: str) -> str:
        text = clean_fact(str(facts.get(field) or "") if isinstance(facts, dict) else "")[:TARGET_MAX]
        return code(text) if text.replace("`", "").strip() else "unknown"

    old, new = one("current_version"), one("target_version")
    return "Target: unknown" if old == new == "unknown" else f"Target: {old} → {new}"


def _review_line(events: list[dict], pushed_sha: str) -> str:
    """The `Dependency review:` line, from the `dependency_reviewed` events alone ("" when there is none: the check is
    off, or has not run yet). The last review of `pushed_sha` (the head the body goes out with) says `no new advisory
    at or above <floor>`, or `accepted by <by> (<ids>)` when a person approved its stop; reviews of other heads only
    say `not checked on the pushed head`. Only GHSA ids and a known severity name are shown."""
    from agentflow.hitl import clean_fact

    if not any(e.get("type") == "dependency_reviewed" for e in events):
        return ""
    mine = _reviews(events, pushed_sha)
    if not mine:
        return "Dependency review: not checked on the pushed head"
    last = mine[-1]
    if last.get("ok") is True:
        floor = str(last.get("floor") or "")
        return f"Dependency review: no new advisory at or above {floor if floor in SEVERITIES else 'unknown'}"
    ids = list(dict.fromkeys(str(a.get("ghsa")) for a in last.get("advisories") or []
                             if isinstance(a, dict) and GHSA_ID.fullmatch(str(a.get("ghsa")))))
    named = ", ".join(ids) or "unchecked"
    by = _accepted_by(events, last)
    if by is not None:
        return f"Dependency review: accepted by {clean_fact(by)[:100]} ({named})"
    if last.get("verdict") == "new_advisory":
        return f"Dependency review: new advisory on the pushed head ({named})"
    return "Dependency review: could not be read on the pushed head"


def pr_lines(run: Run, pushed_tree: str = "", pushed_sha: str = "") -> list[str]:
    """The lines of the pull request's `Security advisory` section; [] for a run with no readable `alert.json`.

    They come from the facts intake validated (`alert.json`), the probe's `expectation_checked` events (`cleared`
    only for a check on `pushed_tree`, the tree of the head the body goes out with; "" never shows it), the triage's
    cleaned facts (`triage_rendered`, the current and target versions as inline code, each cut to `TARGET_MAX`) and
    the last `vuln_scope`, and the `dependency_reviewed` events (`_review_line`, for `pushed_sha`, the head's commit).
    The advisory's summary and description never go in, and each line passes `hitl.clean_fact`, so no
    text from outside the run or from a model can start a heading, a list item or a line of its own."""
    from agentflow.hitl import clean_fact

    try:
        alert = read_alert(run.dir)
    except AlertError:
        return []
    events = run.events.read()
    advisories = [a for a in alert.get("advisories") or [] if isinstance(a, dict)]
    lines = [f"Advisories: {', '.join(i for i in alert['ids'])}"]
    severity = str(alert.get("severity") or "")
    lines.append(f"Severity: {severity if severity in SEVERITIES else 'unknown'}")
    ecosystem = str(alert.get("ecosystem") or "")
    lines.append(f"Package: {code(alert.get('package') or '')} ({ecosystem if ecosystem in ECOSYSTEMS else 'unknown'}) in "
                 f"{code(alert.get('manifest') or '')}")
    ranges = dict.fromkeys((str(a.get("vulnerable_range") or "?"), str(a.get("patched") or "?")) for a in advisories)
    lines += [f"Vulnerable: {vulnerable} · patched in {patched}" for vulnerable, patched in ranges]
    triage = [e for e in events if e.get("type") == "triage_rendered"]
    lines.append(_versions((triage[-1].get("facts") if triage else None) or {}))
    label = "Advisory" if alert.get("source") == "advisory" else "Alert"  # an advisory run has no alert number
    shown: set[str] = set()
    for advisory in advisories:
        url, number = _url(str(advisory.get("url") or "")), advisory.get("number")
        if url:
            text = f"{label}: {url}"
        elif isinstance(number, int) and not isinstance(number, bool) and number > 0:
            text = f"{label}: #{number}"
        else:
            continue
        if text not in shown:  # one advisory can name the package twice
            shown.add(text)
            lines.append(text)
    lines += [f"Supersedes #{n} (Dependabot)" for n in alert.get("dependabot_prs") or []
              if isinstance(n, int) and not isinstance(n, bool) and n > 0]
    lines.append(_probe_line(events, pushed_tree))
    review = _review_line(events, pushed_sha)
    if review:
        lines.append(review)
    scopes = [e for e in events if e.get("type") == "vuln_scope"]
    paths = [str(p) for p in (scopes[-1].get("code_paths") or [] if scopes else [])]
    if paths:
        more = f" and {len(paths) - SCOPE_SHOWN} more" if len(paths) > SCOPE_SHOWN else ""
        lines.append(f"Code changed outside dependency files: {', '.join(code(p) for p in paths[:SCOPE_SHOWN])}{more}")
    return [clean_fact(line) for line in lines]
