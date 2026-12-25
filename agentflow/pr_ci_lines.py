"""The sections of a pull request's body for CI, the target-branch merge and a person's commits, from the run's events.
Pure: it reads nothing but what it is given."""

from __future__ import annotations

from collections.abc import Sequence

from agentflow import integrations
from agentflow.accept_rules import pr_lines


def history_sections(events: list[dict]) -> list[tuple[str, list[str]]]:
    """`(title, lines)` for what reached the branch other than by the run's own steps; a section with no lines is left
    out by the caller."""
    return [("Merge from the target branch", sync_lines(events)), ("Commits a person accepted", pr_lines(events))]


def sync_lines(events: Sequence[dict]) -> list[str]:
    """What the runner brought in from the target branch: the tip, any conflicts and how they were resolved, the gates."""
    lines = []
    for e in events:
        if e["type"] != "base_synced":
            continue
        files = f"; conflicts resolved in {', '.join(f'`{p}`' for p in e['conflicts'])}" if e.get("conflicts") else ""
        gates = f"; gates: {e['gates']}" if e.get("gates") else ""
        lines.append(f"- `origin/{e.get('branch')}` at `{str(e.get('target'))[:12]}` merged as `{str(e.get('sha'))[:12]}`"
                     f"{files}{gates}")
        lines += [f"  - {' '.join(str(n).split())}" for n in e.get("notes") or []]
    return lines


def ci_lines(events: Sequence[dict]) -> list[str]:
    """One line per `ci_round`; then the jobs of the last `ci_allowed_failures`, if it names any (issue-281, Design §9);
    then, when the last `ci_not_watched` is a GitLab forge's (issue-280, Design §5) and no `ci_watching` follows it,
    that CI of its commit was not watched."""
    lines = [f"- round {e.get('round')}: {e.get('note')}" for e in events if e["type"] == "ci_round"]
    allowed = [e for e in events if e["type"] == "ci_allowed_failures"]
    names = [_inline(name) for name in allowed[-1].get("jobs") or []] if allowed else []
    if any(names):
        lines.append("- Allowed to fail, and failed: " + ", ".join(f"`{name}`" for name in names if name))
    watch = [e for e in events if e["type"] in ("ci_not_watched", "ci_watching")]
    last = watch[-1] if watch else {}
    if last.get("type") == "ci_not_watched" and last.get("reason") in integrations.GITLAB_KINDS:
        lines.append(f"- agentflow did not watch CI for `{str(last.get('sha'))[:12]}`: it can't read GitLab "
                     "pipelines yet. Check the pipeline before you merge.")
    return lines


def _inline(name: object) -> str:
    """A job's name as the text of one inline-code span: on one line, without backticks."""
    return " ".join(str(name).split()).replace("`", "")
