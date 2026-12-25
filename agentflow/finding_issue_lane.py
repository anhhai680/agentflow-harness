"""Filing the queued review findings as issues or work items once `finish` has opened the pull request.

`autonomy.residual_findings: issue` queues the medium and high findings a review leaves open (`findings_queued`); the
rules of what an issue holds are `finding_issues.py`'s. `file_findings` is the step that acts on them: it creates the
labels, opens one issue per owed finding (its body written to a file in the run's dir, never put on the command line),
links them into the pull request's description, and stops as `finding_untracked` for what it could not file. A run in
the vuln pipeline or on a security path files nothing and hands the findings to a person.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from agentflow import finding_issues, forge, integrations_run, overlays, safeio, tracker
from agentflow.autonomy import finding_line
from agentflow.config import Config
from agentflow.forge import HostError
from agentflow.hitl import raise_hitl

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from agentflow.conditions import Ctx
    from agentflow.state import Run

Outcome = Literal["done", "stopped"]
ERROR_CAP = 300


class FindingIssueLane:
    """`file_findings` for `lanes.Executor`; relies on its `cfg`, `run`, `ctx`, `worktree` and `write_pr_body`."""

    cfg: Config
    run: Run
    ctx: Ctx
    worktree: Path
    write_pr_body: Callable[..., Path]  # provided by `FeatureLane`; an annotation only, so it never shadows it

    def file_findings(self, key: str) -> Outcome:
        """File each queued finding still owed as an issue, after the pull request is open: "done" when none is left
        owed, "stopped" when a person has to decide (a security or vuln run, a failure to file, the PR body)."""
        events = self.run.events.read()
        owed = finding_issues.pending(events)
        if not owed:
            return "done"
        if self.run.state["pipeline"] == "vuln" or overlays.security_path(self.cfg, self.ctx):
            return self._untracked(key, owed, "this run's findings need a person: they are not filed as issues or work items here.")
        attempts = _attempts(events)
        host = tracker.for_repo(self.run.repo, self.cfg)
        labels = self._labels(owed, host)
        opened = 0
        unfiled: list[dict] = []
        why = ""  # a tracker that files nothing yet says so in the stop
        for finding in owed:
            try:
                self._file(host, finding, labels, attempts.get(str(finding.get("digest")), 1))
            except (HostError, OSError, ValueError) as exc:
                self.run.emit("finding_issue_failed", digest=finding["digest"], error=str(exc)[:ERROR_CAP])
                unfiled.append(finding)
                if getattr(host, "unbuilt", False):
                    why = f" {exc}"
            else:
                opened += 1
        if opened:  # the issues are open: write the links into the pull request's description
            try:
                body = self.write_pr_body()
                forge.for_repo(self.run.repo, self.cfg).update_pr_body(
                    self.worktree, str(self.run.state.get("pr_url") or ""), body)
            except HostError as exc:
                raise_hitl(self.cfg, self.run, "blocked", key,
                           f"Findings were filed as issues, but the pull request's description could not be updated: {exc}")
                return "stopped"
        if unfiled:
            return self._untracked(key, unfiled,
                                   f"{len(unfiled)} finding(s) could not be filed as issues or work items.{why}")
        return "done"

    # ------------------------------------------------------------------ steps

    def _untracked(self, key: str, findings: list[dict], summary: str) -> Outcome:
        raise_hitl(self.cfg, self.run, "finding_untracked", key, summary,
                   extra="\n".join(finding_line(f) for f in findings))
        return "stopped"

    def _labels(self, findings: list[dict], host: tracker.Tracker) -> set[str]:
        """The labels the issues will carry that exist after this call: each is created once (a label that already
        exists is no failure), and one that could not be created is left off, never the reason an issue is not filed."""
        wanted = dict.fromkeys(label for f in findings for label in finding_issues.labels(f))
        usable: set[str] = set()
        if integrations_run.tracker_unbuilt(self.run, host, "create_label"):
            return usable
        for label in wanted:
            try:
                host.create_label(self.worktree, label)
            except HostError as exc:
                error = str(exc)
            else:
                error = ""
            if error and "already exists" not in error:
                self.run.emit("finding_label_failed", label=label, error=error[:ERROR_CAP])
            else:
                usable.add(label)
        return usable

    def _file(self, host: tracker.Tracker, finding: dict, usable: set[str], attempts: int) -> None:
        """File one issue or work item for `finding` and record it; raises `HostError`, `OSError` or `ValueError` when
        it cannot. A link the host refused is an event (`finding_link_failed`), never a failure: the item exists."""
        run = self.run
        digest = str(finding["digest"])
        params = run.state.get("params") or {}
        source = f"{host.ref_prefix}{params['issue']}" if params.get("issue") else (
            f"Backlog item {params['module']}" if params.get("module") else "")
        pr_url = str(run.state.get("pr_url") or "")
        ctx = {"run_id": run.id, "pr_url": pr_url, "source": source, "attempts": attempts}
        if host.finding_format == "html":
            path = safeio.write_text(run.dir / "finding-issues" / f"{digest}.html", finding_issues.html_body(finding, ctx))
        else:
            path = safeio.write_text(run.dir / "finding-issues" / f"{digest}.md", finding_issues.body(finding, ctx))
        labels = tuple(label for label in finding_issues.labels(finding) if label in usable)
        filing = tracker.Filing(finding_issues.title(finding), path, labels,
                                str(params["issue"]) if params.get("issue") else "", pr_url)
        filed = host.file_finding(self.worktree, filing)
        run.emit("finding_issue_opened", digest=digest, issue=filed.number, url=filed.url, key=finding.get("key"),
                 severity=finding.get("severity"), link=filed.link)
        if filed.link == "failed":
            run.emit("finding_link_failed", digest=digest, error=filed.error[:ERROR_CAP])


def _attempts(events: list[dict]) -> dict[str, int]:
    """Each queued finding's fix attempts: the rejections of the phase that queued it, 1 for a task's own review."""
    attempts: dict[str, int] = {}
    for event in events:
        if event.get("type") != "findings_queued":
            continue
        if event.get("key"):
            count = 1
        else:
            count = sum(1 for e in events if e.get("type") == "phase_rejected" and e.get("phase") == event.get("phase"))
        for finding in event.get("findings") or []:
            if isinstance(finding, dict) and finding.get("digest"):
                attempts.setdefault(str(finding["digest"]), count)
    return attempts
