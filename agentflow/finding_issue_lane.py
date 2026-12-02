"""Filing the queued review findings as GitHub issues once `finish` has opened the pull request.

`autonomy.residual_findings: issue` queues the medium and high findings a review leaves open (`findings_queued`); the
rules of what an issue holds are `finding_issues.py`'s. `file_findings` is the step that acts on them: it creates the
labels, opens one issue per owed finding (its body written to a file in the run's dir, never put on the command line),
links them into the pull request's description, and stops as `finding_untracked` for what it could not file. A run in
the vuln pipeline or on a security path files nothing and hands the findings to a person.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from agentflow import finding_issues, overlays, safeio
from agentflow.autonomy import finding_line
from agentflow.config import Config
from agentflow.gitops import GhError, _gh, update_pr_body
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
            return self._untracked(key, owed, "this run's findings need a person: they are not filed as issues here.")
        attempts = _attempts(events)
        labels = self._labels(owed)
        opened = 0
        unfiled: list[dict] = []
        for finding in owed:
            try:
                self._file(finding, labels, attempts.get(str(finding.get("digest")), 1))
            except (GhError, OSError, ValueError) as exc:
                self.run.emit("finding_issue_failed", digest=finding["digest"], error=str(exc)[:ERROR_CAP])
                unfiled.append(finding)
            else:
                opened += 1
        if opened:  # the issues are open: write the links into the pull request's description
            try:
                body = self.write_pr_body()
                update_pr_body(self.worktree, str(self.run.state.get("pr_url") or ""), body)
            except GhError as exc:
                raise_hitl(self.cfg, self.run, "blocked", key,
                           f"Findings were filed as issues, but the pull request's description could not be updated: {exc}")
                return "stopped"
        if unfiled:
            return self._untracked(key, unfiled, f"{len(unfiled)} finding(s) could not be filed as GitHub issues.")
        return "done"

    # ------------------------------------------------------------------ steps

    def _untracked(self, key: str, findings: list[dict], summary: str) -> Outcome:
        raise_hitl(self.cfg, self.run, "finding_untracked", key, summary,
                   extra="\n".join(finding_line(f) for f in findings))
        return "stopped"

    def _labels(self, findings: list[dict]) -> set[str]:
        """The labels the issues will carry that exist after this call: each is created once (a label that already
        exists is no failure), and one that could not be created is left off, never the reason an issue is not filed."""
        wanted = dict.fromkeys(label for f in findings for label in finding_issues.labels(f))
        usable: set[str] = set()
        for label in wanted:
            try:
                proc = _gh(["label", "create", label], self.worktree)
            except GhError as exc:
                error = str(exc)
            else:
                error = proc.stderr.strip() or f"gh exited {proc.returncode}"
                if proc.returncode == 0:
                    error = ""
            if error and "already exists" not in error:
                self.run.emit("finding_label_failed", label=label, error=error[:ERROR_CAP])
            else:
                usable.add(label)
        return usable

    def _file(self, finding: dict, usable: set[str], attempts: int) -> None:
        """Open one issue for `finding` and record it; raises `GhError`, `OSError` or `ValueError` when it cannot."""
        run = self.run
        digest = str(finding["digest"])
        params = run.state.get("params") or {}
        source = f"#{params['issue']}" if params.get("issue") else (
            f"Backlog item {params['module']}" if params.get("module") else "")
        ctx = {"run_id": run.id, "pr_url": run.state.get("pr_url") or "", "source": source, "attempts": attempts}
        path = safeio.write_text(run.dir / "finding-issues" / f"{digest}.md", finding_issues.body(finding, ctx))
        labels = [label for label in finding_issues.labels(finding) if label in usable]
        proc = _gh(finding_issues.create_argv(finding_issues.title(finding), str(path), labels), self.worktree)
        if proc.returncode != 0:
            raise GhError(proc.stderr.strip() or f"gh exited {proc.returncode}")
        url = proc.stdout.strip()
        number = finding_issues.issue_number(url)
        run.emit("finding_issue_opened", digest=digest, issue=number, url=url, key=finding.get("key"),
                 severity=finding.get("severity"))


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
