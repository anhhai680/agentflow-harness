"""The `ci` step of a run whose CI is not watched: mark the pull request ready and say so. For `ci_lane.CILane`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from agentflow.config import Config
    from agentflow.state import Run

Outcome = Literal["done", "skipped", "stopped"]


class CIUnwatchedLane:
    """`_ci_unwatched` for `ci_lane.CILane`; relies on its `cfg`, `run`, `_pushed_sha` and `_ready`."""

    cfg: Config
    run: Run

    if TYPE_CHECKING:

        def _pushed_sha(self) -> str: ...

        def _ready(self, key: str, url: str) -> Outcome: ...

    def _ci_unwatched(self, key: str, url: str) -> Outcome:
        """GitLab takes it until L3 reads its pipelines: record once per pushed sha that no checks were watched, then
        refresh the body and mark the pull request ready. It never merges. Azure Repos took it before its CI was read,
        so the log of an older run may hold a `ci_not_watched` of its own."""
        sha = self._pushed_sha()
        if not any(e["type"] == "ci_not_watched" and e.get("sha") == sha for e in self.run.events.read()):
            self.run.emit("ci_not_watched", key=key, sha=sha, reason=self.cfg.hosts.forge)
        if self._ready(key, url) != "done":
            return "stopped"
        self.run.emit("step_finished", key=key, status="done", summary=f"ready for review: {url}")
        return "done"
