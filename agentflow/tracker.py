"""The tracker: what an issue tracker looks like to the engine.

This module is pure. It reads no file, no clock, no environment and no network, and it runs no program: it must not
import `subprocess`, `os` or `socket`, nor `forge_github` or `tracker_github` (the host modules import it, never the
other way round). `agentflow/tests/test_tracker.py` pins that with an AST check.

It holds `WorkItem` (the record a later slice reads an issue into), the `Tracker` protocol a host implements and
`for_repo` (which tracker a repository uses) (docs/agentflow-issue-155-proposal.md §2 and C2). The rules stay in the
callers: a method here only asks the host, and a failure of the host is a `HostError`.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol

from agentflow.forge import HostError

if TYPE_CHECKING:
    from agentflow.config import Config

__all__ = ["Filed", "Filing", "FindingFormat", "FindingLink", "HostError", "Tracker", "WorkItem", "for_repo"]

FindingFormat = Literal["markdown", "html"]  # how a tracker renders a finding's body
# how a filed finding relates to the item the run started from: "" (no link was tried), a `parent` or `related` link,
# `none` (nothing to link to) or `failed` (the host refused it; the finding itself is filed)
FindingLink = Literal["", "parent", "related", "none", "failed"]


@dataclass(frozen=True)
class WorkItem:
    """One work item of a tracker (an issue). `state` is the state category, `parent` and `predecessors` are item ids."""

    id: str
    title: str
    kind: str
    state: str
    tags: tuple[str, ...] = ()
    parent: str = ""
    predecessors: tuple[str, ...] = ()
    url: str = ""
    text: str = ""


@dataclass(frozen=True)
class Filing:
    """What the engine hands a tracker to file one review finding: a `title`, the file holding the `body` (in the
    tracker's `finding_format`, never put on a command line), the `labels` it carries, the work item the run started
    from (`parent`, "" for none) and the run's pull request (`pr_url`, "" for none)."""

    title: str
    body_file: Path
    labels: tuple[str, ...]
    parent: str = ""
    pr_url: str = ""


@dataclass(frozen=True)
class Filed:
    """What a tracker made of a `Filing`: the new item's `number` and `url`, and how it was linked (`link`; `error` is
    the host's reason when `link` is `failed`)."""

    number: int
    url: str
    link: FindingLink = ""
    error: str = ""


class Tracker(Protocol):
    """What the engine asks of an issue tracker. `repo` is the directory the host's command runs in. Every method
    raises `HostError` when the host call fails, unless its line says otherwise."""

    name: str
    finding_format: FindingFormat
    ref_prefix: Literal["#", "AB#"]  # what a reference to an item of this tracker starts with

    def issue(self, repo: Path, number: str) -> dict:
        """The issue's fields as the host reports them; raises when the reply is no object."""
        ...

    def issue_state(self, repo: Path, number: str) -> Any:
        """The host's raw reply for the issue's state."""
        ...

    def issue_status_facts(self, repo: Path, number: str) -> tuple[Any, bool]:
        """`(reply, old_host)`: the issue's state, labels and blockers; `old_host` is True when the host does not know
        the blocker field and `reply` came from the retry without it."""
        ...

    def open_issues(self, repo: Path, label: str | None, limit: int) -> tuple[Any, bool]:
        """`(reply, old_host)` for the open issues carrying `label` (every open issue when it is None), at most
        `limit`; `old_host` as for `issue_status_facts`."""
        ...

    def add_label(self, repo: Path, number: str, label: str) -> None: ...

    def remove_label(self, repo: Path, number: str, label: str) -> None: ...

    def create_label(self, repo: Path, label: str, description: str | None = None) -> None: ...

    def comment(self, repo: Path, number: str, body_file: Path) -> None: ...

    def link_pr(self, repo: Path, number: str, url: str) -> str:
        """Link the pull request to the issue: `keyword` when its body already did, else `api`, or `mention` on a host
        that lists the issue among those the merge does not close. Besides `HostError` (also while the host is still
        preparing the pull request) it raises `ValueError` (an odd reply, a bad node id, a link the host does not list)
        or `RecursionError`."""
        ...

    def file_finding(self, repo: Path, filing: Filing) -> Filed:
        """File one review finding as an issue or work item and link it as far as the host allows. A failure to create
        it raises `HostError` (or `ValueError` for a reply that names no item); a failure only of the link is
        `Filed.link == "failed"`, never a raise, because the item exists."""
        ...

    def closing_line(self, number: str, epic: bool) -> str:
        """The line of a pull request's body that names the issue; it calls nothing."""
        ...


def for_repo(repo: Path | str, cfg: Config | None = None) -> Tracker:
    """The tracker a repository uses, behind the user's host switches (docs/agentflow-issue-156-proposal.md). `cfg`
    None (or a stand-in with no `hosts` or `switches`) means GitHub with the default switches. A host whose switch is
    off raises `integrations.HostOff`; Azure Boards with its switch on is `tracker_azure`'s tracker (issue-160), which
    reads its connection and token only at its first call. Every `HostOff` comes before any import of a host module.
    GitLab with its switch on is `tracker_gitlab`'s tracker (issue-283), which reads `origin`, its connection and token
    only at a call. The GitHub Enterprise branch reads `origin` and the user file, never a token, and raises `HostError`
    when no connection serves the repository; the other branches run no process and read no file. `integrations` is
    imported here because it imports `forge`, which this module imports."""
    from agentflow import integrations

    hosts = getattr(cfg, "hosts", integrations.GITHUB_ONLY)
    switches = getattr(cfg, "switches", integrations.DEFAULT_SWITCHES)
    if hosts.tracker == "azure_boards":
        if not switches.azure_devops:
            raise integrations.HostOff("azure_devops")
        from agentflow import tracker_azure

        return tracker_azure.for_config(Path(repo), cfg)
    if hosts.tracker == "github_enterprise":
        if not switches.github_enterprise:
            raise integrations.HostOff("github_enterprise")
        from agentflow import forge_github, tracker_github

        return tracker_github.tracker_for_enterprise(forge_github.enterprise_connection(Path(repo), cfg))
    if hosts.tracker in integrations.GITLAB_KINDS:  # before the fall-through: `gh` never stands in for GitLab
        if not getattr(switches, hosts.tracker):
            raise integrations.HostOff(hosts.tracker)
        from agentflow import tracker_gitlab

        return tracker_gitlab.tracker_for(Path(repo), cfg)
    if not switches.github:
        raise integrations.HostOff("github")
    from agentflow import tracker_github

    return tracker_github.TRACKER
