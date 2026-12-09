"""The tracker: what an issue tracker looks like to the engine.

This module is pure. It reads no file, no clock, no environment and no network, and it runs no program: it must not
import `subprocess`, `os` or `socket`, nor `forge_github` or `tracker_github` (the host modules import it, never the
other way round). `agentflow/tests/test_tracker.py` pins that with an AST check.

It holds `WorkItem` (the record a later slice reads an issue into), the `Tracker` protocol a host implements and
`for_repo` (which tracker a repository uses) (docs/agentflow-issue-155-proposal.md §2 and C2). The rules stay in the
callers: a method here only asks the host, and a failure of the host is a `HostError`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from agentflow.forge import HostError

if TYPE_CHECKING:
    from agentflow.config import Config

__all__ = ["HostError", "Tracker", "WorkItem", "for_repo"]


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


class Tracker(Protocol):
    """What the engine asks of an issue tracker. `repo` is the directory the host's command runs in. Every method
    raises `HostError` when the host call fails, unless its line says otherwise."""

    name: str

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
        """Link the pull request to the issue: `keyword` when its body already did, else `api`. Besides `HostError` it
        raises `ValueError` (an odd reply, a bad node id, a link the host does not list) or `RecursionError`."""
        ...

    def create_issue(self, repo: Path, title: str, body_file: Path, labels: Sequence[str]) -> str:
        """Open an issue and return its URL."""
        ...

    def closing_line(self, number: str, epic: bool) -> str:
        """The line of a pull request's body that names the issue; it calls nothing."""
        ...


_UNBUILT: Tracker | None = None  # the one Azure Boards stand-in, made on first use


def for_repo(repo: Path | str, cfg: Config | None = None) -> Tracker:
    """The tracker a repository uses, behind the user's host switches (docs/agentflow-issue-156-proposal.md). `cfg`
    None (or a stand-in with no `hosts` or `switches`) means GitHub with the default switches. A host whose switch is
    off raises `integrations.HostOff`; Azure Boards with its switch on is the `UnbuiltTracker` until a later slice
    builds it. Every refusal comes before any import of a host module, and this runs no process and reads no file.
    `integrations` is imported here because it imports `forge`, which this module imports."""
    global _UNBUILT
    from agentflow import integrations

    hosts = getattr(cfg, "hosts", integrations.GITHUB_ONLY)
    switches = getattr(cfg, "switches", integrations.DEFAULT_SWITCHES)
    if hosts.tracker == "azure_boards":
        if not switches.azure_devops:
            raise integrations.HostOff("azure_devops")
        if _UNBUILT is None:
            _UNBUILT = integrations.UnbuiltTracker()
        return _UNBUILT
    if not switches.github:
        raise integrations.HostOff("github")
    from agentflow import tracker_github

    return tracker_github.TRACKER
