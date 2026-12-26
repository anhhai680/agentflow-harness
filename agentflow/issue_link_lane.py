"""The two steps a run from an issue takes around its pull request (issue-283): the link, with a note in the description
when GitLab says the merge won't close the issue, and, on GitLab, one more read of the issue before the branch is first
pushed, because it can turn confidential while the run works.

`IssueLinkLane` is a part of `Executor`, which gives it `run`, `cfg`, `worktree` and `write_pr_body`."""

from __future__ import annotations

from collections.abc import Sequence

from agentflow import config_trust, forge, integrations, tracker
from agentflow.forge import HostError
from agentflow.hitl import raise_hitl
from agentflow.issue_status import link


def unclosed_line(events: Sequence[dict]) -> str | None:
    """`GITLAB_WONT_CLOSE` when the run's link is a `mention`, else None."""
    linked = [e for e in events if e["type"] == "issue_linked"]
    if not linked or linked[-1].get("how") != "mention":
        return None
    return integrations.GITLAB_WONT_CLOSE.format(number=linked[-1]["issue"])


class IssueLinkLane:
    def link_issue(self) -> None:
        """`issue_status.link`; when this call recorded a `mention`, the description is written again so the open draft
        says so too. It never raises."""
        linked_before = any(e["type"] == "issue_linked" for e in self.run.events.read())
        link(self.run, self.cfg)
        events = self.run.events.read()
        if linked_before or unclosed_line(events) is None:
            return
        try:
            newest = [e for e in events if e["type"] in ("pr_opened", "pr_updated")][-1]
            body = self.write_pr_body(early=bool(newest.get("early")))  # a draft keeps its "still running" line
            forge.for_repo(self.run.repo, self.cfg).update_pr_body(self.worktree, str(newest["url"]), body)
        except Exception as exc:  # marking the request ready sends the description again
            self.run.emit("issue_status_failed", action="close_note", error=(str(exc) or type(exc).__name__)[:300])

    def issue_refusal(self) -> str | None:
        """None when the run's branch may be pushed, else why not (`GITLAB_NOT_PUSHED`). Only a GitLab run from an
        issue asks, and only while it has no pull request: after that its title and changes are public."""
        number = (self.run.state.get("params") or {}).get("issue")
        if not number or config_trust.run_hosts(self.run).forge not in integrations.GITLAB_KINDS:
            return None
        if any(e["type"] == "pr_opened" for e in self.run.events.read()):
            return None
        try:
            tracker.for_repo(self.run.repo, self.cfg).issue(self.run.repo, str(number))
        except HostError as exc:
            return integrations.GITLAB_NOT_PUSHED.format(reason=exc)
        return None

    def stopped_by_issue(self, key: str) -> bool:
        """Raise `issue_refusal` as the stop of `key`, a person's alone: no session may decide to publish. True when it
        stopped."""
        reason = self.issue_refusal()
        if reason is None:
            return False
        raise_hitl(self.cfg, self.run, "blocked", key, reason, human_only=True)
        return True
