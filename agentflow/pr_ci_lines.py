"""The CI section of a pull request's body, from the run's events. Pure: it reads nothing but what it is given."""

from __future__ import annotations

from collections.abc import Sequence

from agentflow import integrations


def ci_lines(events: Sequence[dict]) -> list[str]:
    """One line per `ci_round`, then, when the last `ci_not_watched` is a GitLab forge's (issue-280, Design §5), that CI
    of its commit was not watched."""
    lines = [f"- round {e.get('round')}: {e.get('note')}" for e in events if e["type"] == "ci_round"]
    unwatched = [e for e in events if e["type"] == "ci_not_watched"]
    if unwatched and unwatched[-1].get("reason") in integrations.GITLAB_KINDS:
        lines.append(f"- agentflow did not watch CI for `{str(unwatched[-1].get('sha'))[:12]}`: it can't read GitLab "
                     "pipelines yet. Check the pipeline before you merge.")
    return lines
