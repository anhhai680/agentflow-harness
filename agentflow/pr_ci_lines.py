"""The CI section of a pull request's body, from the run's events. Pure: it reads nothing but what it is given."""

from __future__ import annotations

from collections.abc import Sequence

from agentflow import integrations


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
