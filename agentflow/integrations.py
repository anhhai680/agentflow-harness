"""Which code hosts a repository uses, what that needs, and the lines that say so (issue-156, slice A2).

This module is pure: it reads no file, clock, process or network, and it imports no host module. Its one import from
another engine module is `forge.HostError`. The actor that reads the user file and `origin` is `integrations_run.py`;
this module only decides from the values it is handed.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from agentflow.forge import HostError

HOSTS = ("github", "azure_devops")  # the switch names, in the order verdict() checks them
FORGES = ("github", "azure_repos")
TRACKERS = ("github", "azure_boards")


@dataclass(frozen=True)
class Switches:
    github: bool
    azure_devops: bool


DEFAULT_SWITCHES = Switches(github=True, azure_devops=False)  # the engine defaults


@dataclass(frozen=True)
class Hosts:
    forge: str  # one of FORGES
    tracker: str  # one of TRACKERS


GITHUB_ONLY = Hosts("github", "github")  # A1's answer, a cfg of None, a run with no recorded pair


@dataclass(frozen=True)
class Connection:
    index: int  # its position in azure_devops.connections (messages name it)
    org: str  # lower-cased
    project: str | None  # percent-decoded once; None when the URL names none
    origin: str  # "https://dev.azure.com" or "https://<org>.visualstudio.com", no path
    token: str  # "keychain" | "file" | "env:NAME"
    git_auth: str  # "credential_manager" | "pat"


@dataclass(frozen=True)
class Usable:
    pass


@dataclass(frozen=True)
class Parked:
    host: str  # one of HOSTS
    line: str  # PARKED_LINE[host] or NO_CONNECTION_LINE, verbatim


# The only texts for these cases (C8), used by validate, doctor, run, queue, the dashboard and init.
PARKED_LINE: dict[str, str] = {
    "github": "This repository uses GitHub (off). Turn it on in Your settings → Integrations.",
    "azure_devops": "This repository uses Azure DevOps (off). Turn it on in Your settings → Integrations.",
}
NO_CONNECTION_LINE = (
    "Azure DevOps is on, but no connection matches this repository. Add one in Your settings → Integrations."
)
NOT_YET_FORGE = "Azure Repos runs are not supported yet; they arrive in a later release."
NOT_YET_ISSUE = "Reading Azure Boards work items arrives in a later release."
BOTH_OFF = "At least one integration must stay on."
NOT_YET_FINDINGS = "Filing findings as Azure Boards work items arrives in a later release; use `human` or `carry`."
NOTE_NO_CARDS = "GitHub issue cards are not synced here: this repository's tracker is Azure Boards."


class HostOff(HostError):
    """A call reached a host whose switch is off. `str(e)` is that host's parked line."""

    def __init__(self, host: str) -> None:
        super().__init__(PARKED_LINE[host])
        self.host = host


def resolve_hosts(forge_key: str, tracker_key: str, origin_host: str | None) -> Hosts:
    """The forge and tracker a repository uses. `origin_host` is `forge.host_of(<origin URL>)`, or None."""
    if forge_key != "auto" and forge_key not in FORGES:
        raise ValueError(f"unknown forge.host: {forge_key!r}")
    if tracker_key != "auto" and tracker_key not in TRACKERS:
        raise ValueError(f"unknown tracker.kind: {tracker_key!r}")
    forge = forge_key
    if forge == "auto":
        forge = "azure_repos" if origin_host == "azure_repos" else "github"
    tracker = tracker_key
    if tracker == "auto":
        tracker = "azure_boards" if forge == "azure_repos" else "github"
    return Hosts(forge, tracker)


def needs(hosts: Hosts) -> frozenset[str]:
    """The switches a pair needs on."""
    found: set[str] = set()
    if "github" in (hosts.forge, hosts.tracker):
        found.add("github")
    if hosts.forge == "azure_repos" or hosts.tracker == "azure_boards":
        found.add("azure_devops")
    return frozenset(found)


def verdict(hosts: Hosts, switches: Switches, connection: Connection | None) -> Usable | Parked:
    """Usable, or the parked line that says why not. Never looks at `not_yet`."""
    wanted = needs(hosts)
    for host in HOSTS:
        if host in wanted and not getattr(switches, host):
            return Parked(host, PARKED_LINE[host])
    if "azure_devops" in wanted and connection is None:
        return Parked("azure_devops", NO_CONNECTION_LINE)
    return Usable()


def not_yet(hosts: Hosts, issue: bool) -> str | None:
    """The line for a pair A2 does not run yet; callers ask only after `verdict` is `Usable`."""
    if hosts.forge == "azure_repos":
        return NOT_YET_FORGE
    if hosts.tracker == "azure_boards" and issue:
        return NOT_YET_ISSUE
    return None


class UnbuiltTracker:
    """The `tracker.Tracker` for `azure_boards` until a later slice builds it. It touches nothing.

    A caller that writes checks `isinstance(tracker, UnbuiltTracker)` first and records `tracker_unsupported`."""

    name = "azure_boards"

    def issue(self, repo: Path, number: str) -> dict:
        raise HostError(NOT_YET_ISSUE)

    def issue_state(self, repo: Path, number: str) -> Any:
        return None

    def issue_status_facts(self, repo: Path, number: str) -> tuple[Any, bool]:
        return None, False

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

    def create_issue(self, repo: Path, title: str, body_file: Path, labels: Sequence[str]) -> str:
        raise HostError(NOT_YET_FINDINGS)

    def closing_line(self, number: str, epic: bool) -> str:
        return ""
