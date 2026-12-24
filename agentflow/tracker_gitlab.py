"""The tracker of a GitLab repository until its issues are built (the issue-280 spec, C5): a placeholder that makes no
request, reads no token and imports neither the GitLab client nor `gh`.

A caller that would write asks `integrations_run.tracker_unbuilt` first. Reading an issue and filing a finding raise a
fixed line, so nothing is ever made up."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from agentflow.forge import HostError
from agentflow.integrations import GITLAB_NO_FINDINGS, GITLAB_NO_ISSUES
from agentflow.tracker import Filed, Filing, FindingFormat


class UnbuiltGitLabTracker:
    """`tracker.Tracker` for a GitLab pair; `name` is the pair's (`gitlab` or `gitlab_enterprise`)."""

    unbuilt = True  # nothing is written: `integrations_run.tracker_unbuilt` reads it
    finding_format: FindingFormat = "markdown"
    ref_prefix: Literal["#", "AB#"] = "#"

    def __init__(self, name: str) -> None:
        self.name = name

    def issue(self, repo: Path, number: str) -> dict:
        raise HostError(GITLAB_NO_ISSUES)

    def issue_state(self, repo: Path, number: str) -> Any:
        raise HostError(GITLAB_NO_ISSUES)

    def issue_status_facts(self, repo: Path, number: str) -> tuple[Any, bool]:
        raise HostError(GITLAB_NO_ISSUES)

    def open_issues(self, repo: Path, label: str | None, limit: int) -> tuple[Any, bool]:
        return [], False

    def add_label(self, repo: Path, number: str, label: str) -> None:
        return None

    def remove_label(self, repo: Path, number: str, label: str) -> None:
        return None

    def create_label(self, repo: Path, label: str, description: str | None = None) -> None:
        return None

    def comment(self, repo: Path, number: str, body_file: Path) -> None:
        return None

    def link_pr(self, repo: Path, number: str, url: str) -> str:
        return ""

    def file_finding(self, repo: Path, filing: Filing) -> Filed:
        raise HostError(GITLAB_NO_FINDINGS)

    def closing_line(self, number: str, epic: bool) -> str:
        return ""
