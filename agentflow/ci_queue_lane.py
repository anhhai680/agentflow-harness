"""The `ci` step's Azure Repos polls: queueing the builds of a draft pull request
(`docs/agentflow-issue-158-proposal.md`, section 4) and recording the policies that are no check.

Azure runs a branch policy's build for a pull request only on its own schedule, and not at all for a draft, so the
runner asks for it: at each poll of the `ci` step (`queue_builds`) and once for the early draft (`queue_early`). The
rules of which policy is due are `azure_checks.to_queue`; this mixin reads the pull request, calls the forge and
records what came of it. A build Azure refuses to queue for a draft is the one case that publishes the pull request
with a `[WIP]` title (`ci_queue_refused`, then `ci_wip_published`); that choice is made from recorded events only,
never by the model. The early draft's queue is best effort: it records `early_pr_failed` and never stops the run.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from agentflow import azure_checks
from agentflow.forge import HostError, Policy
from agentflow.hitl import clean_fact

if TYPE_CHECKING:
    from pathlib import Path

    from agentflow.config import Config
    from agentflow.state import Run

WIP = "[WIP] "


class CIQueueLane:
    """`queue_builds`, `queue_early` and `_record_policies` for `lanes.Executor`; relies on its `cfg`, `run`,
    `worktree`, `_forge`, `_on_azure`, `_pushed_sha`, `_ci_raise` and `_pr_title`."""

    cfg: Config
    run: Run
    worktree: Path

    def _record_policies(self, key: str, url: str) -> None:
        """Azure Repos only: record the non-check policies (`ci_policies`, no reviewer identity) when their list differs
        from the last one recorded (none counts as empty, so an empty first list records nothing). A failed read
        records nothing and never stops the run."""
        if not self._on_azure():
            return
        try:
            listed = self._forge().policies(self.worktree, url)
        except HostError:
            return
        rows = azure_checks.other_rows(listed or [])
        last = [e for e in self.run.events.read() if e["type"] == "ci_policies"]
        before = last[-1].get("policies") if last else []
        if rows != (before if isinstance(before, list) else []):
            self.run.emit("ci_policies", key=key, sha=self._pushed_sha(), policies=rows)

    def queue_builds(self, key: str, url: str) -> Literal["ok", "stopped"]:
        """One poll's queueing for the sha the runner pushed last. "stopped" only when a human is needed: the host
        refused the token, or the `[WIP]` publish after a refused queue failed."""
        events = self.run.events.read()
        if any(e["type"] == "ci_wip_published" for e in events):  # Azure builds a published pull request itself
            return "ok"
        # an early draft's refusal and a post-publish requeue's (`ready`) are not the draft's `[WIP]` fallback
        refused = [e for e in events if e["type"] == "ci_queue_refused" and not e.get("early") and not e.get("ready")]
        if refused:  # a publish that failed and was approved: publish from the recorded refusal
            return self._publish(key, url, str(refused[-1]["sha"]))
        sha = self._pushed_sha()
        if not sha:
            return "ok"
        try:
            due = self._due(key, url, sha)
        except HostError:  # the host being unreachable for a moment is no verdict: the next poll tries again
            return "ok"
        return self._requeue(key, url, sha, due, early=False)

    def queue_early(self, key: str, url: str, sha: str) -> None:
        """The same queueing once for the early draft's `sha`. A refusal records `ci_queue_refused` with `early` and
        takes no fallback. Never raises and never stops the run: any failure is `early_pr_failed`."""
        try:
            self._requeue(key, url, sha, self._due(key, url, sha), early=True)
        except Exception as exc:
            self.run.emit("early_pr_failed", phase=key.split("/")[0], reason=clean_fact(str(exc) or type(exc).__name__),
                          queue=True)

    def requeue_expired(self, key: str, url: str, sha: str) -> None:
        """After the pull request is published, the builds of an auto-merge lane may be expired (Azure re-evaluates on
        publish): ask again for each blocking expired build, at most `QUEUE_MAX` queues per policy and sha in all (the
        draft's own count). Never raises and never stops: a refusal is `ci_queue_refused` with `ready` and takes no
        `[WIP]` fallback, and a host error is left for the next state read, which fails the same way."""
        try:
            host = self._forge()
            listed = host.policies(self.worktree, url)
            due = [one for one in azure_checks.to_queue(listed or [], self._queued_for(key, sha), sha)
                   if one.expired and one.blocking]
            for one in due:
                verdict = host.requeue(self.worktree, url, one.evaluation)
                if verdict.verdict == "queued":
                    self.run.emit("ci_queued", key=key, sha=sha, evaluation=one.evaluation, name=one.name, why="expired")
                elif verdict.verdict == "refused":
                    status = verdict.status if verdict.status is not None else 0
                    self.run.emit("ci_queue_refused", key=key, sha=sha, evaluation=one.evaluation, name=one.name,
                                  status=status, ready=True)
                # `retry` (and any other word) records nothing: the next read asks again
        except HostError:
            return

    def _queued_for(self, key: str, sha: str) -> list[str]:
        """The evaluation of each `ci_queued` event for `sha` under any key, since the last approval of `key`'s stop,
        one entry per event."""
        events = self.run.events.read()
        for index in range(len(events) - 1, -1, -1):
            if events[index]["type"] == "hitl_approved" and events[index].get("key") == key:
                events = events[index + 1 :]
                break
        return [str(e["evaluation"]) for e in events if e["type"] == "ci_queued" and e.get("sha") == sha]

    def _due(self, key: str, url: str, sha: str) -> list[Policy]:
        """The build policies to queue now: none unless the pull request is a draft at `sha` that can build. Raises
        `HostError` when the pull request or its policies cannot be read."""
        host = self._forge()
        state = host.pr_merge_state(self.worktree, url)
        if not state.draft or state.head.lower() != sha.lower() or state.mergeable == "CONFLICTING":
            return []
        listed = host.policies(self.worktree, url)
        if listed is None:  # Azure creates the evaluations after the pull request: none to queue yet
            return []
        return azure_checks.to_queue(listed, self._queued_for(key, sha), sha)

    def _requeue(self, key: str, url: str, sha: str, due: list[Policy], *, early: bool) -> Literal["ok", "stopped"]:
        """Ask for each due policy's build and record the verdict. An early draft's `HostError` propagates to
        `queue_early`; a poll's is a `blocked` stop."""
        host = self._forge()
        for one in due:
            try:
                verdict = host.requeue(self.worktree, url, one.evaluation)
            except HostError as exc:
                if early:
                    raise
                self._ci_raise("blocked", key, str(exc))
                return "stopped"
            if verdict.verdict == "queued":
                why = "early" if early else "expired" if one.expired else "draft"
                self.run.emit("ci_queued", key=key, sha=sha, evaluation=one.evaluation, name=one.name, why=why)
            elif verdict.verdict == "refused":
                status = verdict.status if verdict.status is not None else 0
                self.run.emit("ci_queue_refused", key=key, sha=sha, evaluation=one.evaluation, name=one.name,
                              status=status, **({"early": True} if early else {}))
                if not early:
                    return self._publish(key, url, sha)
            # `retry` (and any other word) records nothing: the next poll asks again
        return "ok"

    def _publish(self, key: str, url: str, sha: str) -> Literal["ok", "stopped"]:
        """The fallback: publish the draft with a `[WIP]` title so Azure builds it, and queue nothing more."""
        try:
            self._forge().publish_wip(self.worktree, url, WIP + self._pr_title())
        except HostError as exc:
            self._ci_raise("blocked", key,
                           f"Could not publish the pull request after Azure refused to queue its build: {exc}")
            return "stopped"
        self.run.emit("ci_wip_published", key=key, url=url, sha=sha)
        return "ok"
