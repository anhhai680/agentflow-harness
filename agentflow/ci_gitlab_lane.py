"""What a GitLab forge adds to the `ci` step's watch (issue-281, C8 and C12, Design §2 and §9), for `ci_lane.CILane`,
and the words the watch uses for each host. On another forge each method does nothing and answers with its empty
value."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from agentflow import forge as forges
from agentflow import integrations
from agentflow.repo_context import HOST_LABELS

if TYPE_CHECKING:
    from agentflow.config import Config
    from agentflow.state import Run


def host_name(forge: str) -> str:
    """What the watch calls the host: a GitLab forge's own label, else `GitHub` (the texts there stay as they were)."""
    return HOST_LABELS[forge] if forge in integrations.GITLAB_KINDS else "GitHub"


def none_yet(forge: str, url: str) -> tuple[str, str]:
    """For a pull request with no check at all: what was missing, and the sentence after the minutes ("" elsewhere)."""
    if forge in integrations.GITLAB_KINDS:  # GitLab hides the pipeline from a token that may not view pipelines
        return (f"{host_name(forge)} reported no pipeline for {url}",
                "If the project has one, check that the token's role may see pipelines.")
    return f"{host_name(forge)} reported no checks for {url}", ""


def job_word(forge: str) -> str:
    """What a check with a log is on this forge."""
    if forge in integrations.GITLAB_KINDS:
        return "a GitLab job"
    return "an Azure Pipelines build" if forge == forges.AZURE_REPOS else "a GitHub Actions job"


class CIGitLabLane:
    """`_note_allowed` and `_awaits_pipeline` for `ci_lane.CILane`; relies on its `cfg`, `run`, `_forge` and
    `_pushed_sha`."""

    cfg: Config
    run: Run

    if TYPE_CHECKING:

        def _forge(self) -> forges.Forge: ...

        def _pushed_sha(self) -> str: ...

    def _on_gitlab(self) -> bool:
        return self.cfg.hosts.forge in integrations.GITLAB_KINDS

    def _note_allowed(self, key: str, checks: Sequence[forges.Check]) -> None:
        """Record the jobs that failed where the pipeline allows it (`ci_allowed_failures`), when their names differ
        from the last event's. No event counts as an empty list."""
        if not self._on_gitlab():
            return
        names = sorted({check.name for check in checks if check.allowed})
        last = [e for e in self.run.events.read() if e["type"] == "ci_allowed_failures"]
        if names != (last[-1].get("jobs") if last else []):
            self.run.emit("ci_allowed_failures", key=key, sha=self._pushed_sha(), jobs=names)

    def _awaits_pipeline(self, checks: Sequence[forges.Check], waited_min: float) -> bool:
        """Passing checks that are commit statuses alone (none has a log) don't pass before `ci.appear_min`: a pipeline
        may still appear (D39)."""
        if not self._on_gitlab() or waited_min >= float(self.cfg.ci["appear_min"]):
            return False
        host = self._forge()
        return all(host.job_of(check) is None for check in checks)
