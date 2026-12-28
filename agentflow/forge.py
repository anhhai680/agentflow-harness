"""The forge: what a code host's pull requests and CI look like to the engine.

This module is pure. It reads no file, no clock, no environment and no network, and it runs no program: it must not
import `subprocess`, `os` or `socket`, nor `forge_github` or `tracker_github` (the host modules import it, never the
other way round). `agentflow/tests/test_forge.py` pins that with an AST check.

It holds the records a code host's pull requests and CI are read into (`MergeState`, `Check`, `CommitChecks`,
`PrRef`), the `Forge` protocol a host implements, `for_repo` (which host a repository uses) and the remote URL parser
(docs/agentflow-issue-155-proposal.md §1 and §4). A remote URL is untrusted input, so `Remote.parse` is string
handling only and answers `None` for anything it does not recognise exactly: it never normalises a hostile form into a
valid one.
"""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, Protocol

if TYPE_CHECKING:
    from agentflow.config import Config

GITHUB = "github"
AZURE_REPOS = "azure_repos"
GITHUB_ENTERPRISE = "github_enterprise"
GITLAB = "gitlab"
GITLAB_ENTERPRISE = "gitlab_enterprise"

_GITHUB_HOST = "github.com"
_GITLAB_HOST = "gitlab.com"
_AZURE_HTTPS_HOST = "dev.azure.com"
_AZURE_SSH_HOST = "ssh.dev.azure.com"
_VS_SSH_HOST = "vs-ssh.visualstudio.com"
_VS_SUFFIX = ".visualstudio.com"

# `user@host:path`, the scp form of an ssh remote; only a built-in or a named host is turned into an ssh:// URL.
_SCP = re.compile(r"^(?P<user>[^@/:]+)@(?P<host>[^@/:]+):(?P<path>.*)$")
# The part of a netloc after the userinfo: a host and, for ssh only, a decimal port.
_HOSTPORT = re.compile(r"^(?P<host>[^:]+)(?::(?P<port>[0-9]{1,5}))?$")
_ORG_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
_ENCODED_SLASH = re.compile(r"%(?:2f|5c)", re.IGNORECASE)


class HostError(Exception):
    """A call to the code host (or its issue tracker) failed. `forge_github.GhError` is the GitHub one."""


class MergeTimeout(HostError):
    """A merge the host accepted did not finish in time. `cancelled` says whether the host was asked to cancel the
    completion (so the pull request is known to be still open) or the cancel itself did not go through."""

    def __init__(self, message: str, cancelled: bool) -> None:
        super().__init__(message)
        self.cancelled = bool(cancelled)


class MergeSkipped(HostError):
    """The host was not asked to merge, or refused, for a reason that leaves the pull request ready for a person.
    `reason` is one of `auto_merge.SKIP_REASONS`; the message is the skip's detail."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason


class ChecksNotReady(HostError):
    """`checks` has no pipeline that counts yet and can say why: one line for a person, without a full stop. A plain
    `HostError` says the host could not be read."""


@dataclass(frozen=True)
class MergeState:
    """What the host says about a pull request's merge state, upper-cased (GitHub's words)."""

    mergeable: str  # MERGEABLE | CONFLICTING | UNKNOWN
    merge_state: str  # CLEAN | HAS_HOOKS | BEHIND | BLOCKED | UNSTABLE | DIRTY | UNKNOWN | DRAFT | FAILING | PENDING
    head: str
    title: str
    number: int
    state: str  # OPEN | MERGED | CLOSED
    draft: bool = False  # GitHub's `isDraft`
    branch: str = ""  # the pull request's head branch (`headRefName`)


@dataclass(frozen=True)
class ManualJob:
    """A CI job that nobody has started and that only a person starts (GitLab)."""

    pipeline: int  # the pipeline that holds the job (the child's, for a job of a child)
    job: int
    name: str
    required: bool  # False when the job has `allow_failure`
    trigger: str = ""  # the trigger job's name, for a job of a child pipeline


class ManualJobFailed(HostError):
    """A manual job that was seen has failed or was cancelled where a retry would run it again. `message` is the whole
    text of the stop."""

    def __init__(self, message: str, job: ManualJob) -> None:
        super().__init__(message)
        self.job = job


@dataclass(frozen=True)
class Check:
    """One CI check of a pull request. `bucket` is `pass`, `fail`, `pending`, `skipping` or `cancel`; `detail` is set
    only on a check the runner judged itself, never on one the host reported."""

    name: str
    bucket: str
    link: str = ""
    detail: str = ""
    manual: tuple[ManualJob, ...] = ()  # manual jobs of this check that nobody has started
    held: bool = False  # pending, and nothing moves it until a person acts
    allowed: bool = False  # it failed, and the pipeline allows that (its bucket is `skipping`)


class CommitChecks(NamedTuple):
    """The checks of one commit as the row shapes `ci_evidence.judge` reads; a side that cannot be read is None.
    `unproven` names the required checks the host could not prove for the commit (empty on GitHub)."""

    check_runs: list[dict] | None
    statuses: list[dict] | None
    unproven: tuple[str, ...] = ()


@dataclass(frozen=True)
class Policy:
    """One policy evaluation of a pull request (Azure Repos branch policies). `evaluation` is the host's id of the
    evaluation, `kind` is `build` or `status`, `state` is the host's word for where it stands, `blocking` says whether
    the policy blocks completion, `expired` whether its build no longer matches the head and `build` is the id of
    the build it points at, if any."""

    evaluation: str
    kind: str
    name: str
    state: str
    blocking: bool = True
    expired: bool = False
    build: int | None = None


class Requeue(NamedTuple):
    """What asking the host to run a policy's build again came to: `verdict` is `queued`, `refused`, `retry` or
    `none` (the host's words are mapped by the host module) and `status` is the HTTP status behind it, if any."""

    verdict: str
    status: int | None = None


@dataclass(frozen=True)
class PrRef:
    """A pull request named by an event's URL; `url` is `""` when the URL is not one that may be kept as a link."""

    number: str
    url: str


class Forge(Protocol):
    """What the engine asks of a code host. `wt` is the directory the host's command runs in (a worktree or the
    repository). Every method raises `HostError` when the host call fails, unless its line says otherwise."""

    name: str

    def create_draft_pr(
        self, wt: Path, base: str, branch: str, title: str, body_file: Path, *, work_item: str | None = None
    ) -> str:
        """Open a draft pull request and return its URL. `work_item` is a work item number to link (Azure Repos
        only; the GitHub forge ignores it)."""
        ...

    def update_pr_body(self, wt: Path, url: str, body_file: Path) -> None: ...

    def body_thread(self, wt: Path, url: str) -> str:
        """The id (1 to 10 digits) of the runner's full-description thread on the pull request, `""` when the host
        keeps none or it cannot be found; never raises."""
        ...

    def pr_head(self, wt: Path, url: str) -> str:
        """The sha the host has for the pull request's head, `""` when it names none."""
        ...

    def pr_merge_state(self, wt: Path, url: str, *, policies: bool = False) -> MergeState:
        """The pull request's merge state. `policies` asks a host with branch policies to fold its blocking policy
        evaluations into `merge_state` (`FAILING` or `PENDING`); GitHub ignores it."""
        ...

    def pr_mergeable(self, wt: Path, url: str) -> str:
        """`MERGEABLE`, `CONFLICTING` or `UNKNOWN`; never raises (a failed call is `UNKNOWN`)."""
        ...

    def merge(
        self, wt: Path, url: str, sha: str, method: str, title: str, number: int, trailer: str, *, transition: bool = False
    ) -> None:
        """Merge the pull request at exactly `sha`. `transition` asks Azure Repos to complete the work items linked to the
        pull request with it (the others ignore it). Raises `MergeTimeout` when the host accepted the merge but it did
        not finish in time, `MergeSkipped` when the pull request is left ready for a person (only the GitLab forge), and
        `HostError` for any other refusal or failure."""
        ...

    def comment(self, wt: Path, url: str, body: str) -> None: ...

    def mark_ready(self, wt: Path, url: str, *, title: str | None = None) -> None:
        """Mark the draft pull request ready. `title` is the title to set with it (Azure Repos only, after a `[WIP]`
        publish; GitHub refuses it)."""
        ...

    def checks(self, wt: Path, url: str) -> list[Check] | None:
        """The pull request's checks, in the host's order; None when none are reported yet."""
        ...

    def checks_at(self, wt: Path, sha: str, *, url: str = "") -> CommitChecks:
        """The checks of one commit; never raises (an unreadable side is None). `url` is the pull request's URL, for
        a host that reads a commit's checks through the pull request (GitHub ignores it)."""
        ...

    def policies(self, wt: Path, url: str) -> list[Policy] | None:
        """The pull request's policy evaluations; None on a host with no policies."""
        ...

    def requeue(self, wt: Path, url: str, evaluation: str) -> Requeue:
        """Ask the host to run one policy evaluation's build again (Azure Repos only)."""
        ...

    def publish_wip(self, wt: Path, url: str, title: str) -> None:
        """Publish the draft with `title` so the host's policies run on it (Azure Repos only)."""
        ...

    def job_of(self, check: Check) -> str | None:
        """The handle of the check's log; None when it has no log to fetch."""
        ...

    def failed_log(self, wt: Path, check: Check) -> str: ...

    def early_log(self, wt: Path, check: Check) -> str | None:
        """The failed check's log while other checks still run, or None when it can't be read yet. Never raises."""
        ...

    def rerun(self, wt: Path, checks: Sequence[Check], *, seen_manual: Sequence[ManualJob] = ()) -> None:
        """Run the given checks again, each distinct run once, in sorted order. `seen_manual` is the manual jobs seen so
        far: GitLab raises `ManualJobFailed` before retrying when one of them would run again; GitHub and Azure Repos
        ignore it."""
        ...

    def merged_branches(self, wt: Path, limit: int) -> set[str]:
        """The head branch names of the most recent merged pull requests."""
        ...

    def branch_merged(self, wt: Path, branch: str) -> bool: ...

    def pr_url_pattern(self) -> re.Pattern[str]:
        """The pattern a pull request URL must match fully to be rendered as a link."""
        ...

    def pr_ref(self, url: str) -> PrRef | None:
        """The pull request an event's URL names; None when it names none."""
        ...


def for_repo(repo: Path | str, cfg: Config | None = None) -> Forge:
    """The forge a repository uses, behind the user's host switches (docs/agentflow-issue-156-proposal.md). `cfg` None
    (or a stand-in with no `hosts` or `switches`) means GitHub with the default switches. A host whose switch is off
    raises `integrations.HostOff`; Azure Repos and GitLab with their switch on get a new `forge_azure.AzureForge` or
    `forge_gitlab.GitLabForge` per call (it holds the repository and the config, and runs nothing until a method is
    called). Every `HostOff` comes before any import of a host module, and a GitLab repository never falls through to
    GitHub. The GitHub Enterprise branch (switch on, no `github` switch needed) reads `origin` and the user
    file, never a token; it raises `HostError` when no connection serves the repository. The other branches run no
    process and read no file. `integrations` is imported here because it imports this module."""
    from agentflow import integrations

    hosts = getattr(cfg, "hosts", integrations.GITHUB_ONLY)
    switches = getattr(cfg, "switches", integrations.DEFAULT_SWITCHES)
    if hosts.forge == "azure_repos":
        if not switches.azure_devops:
            raise integrations.HostOff("azure_devops")
        from agentflow import forge_azure

        return forge_azure.forge_for(Path(repo), cfg)
    if hosts.forge == GITHUB_ENTERPRISE:
        if not switches.github_enterprise:
            raise integrations.HostOff(GITHUB_ENTERPRISE)
        from agentflow import forge_github

        return forge_github.forge_for_enterprise(forge_github.enterprise_connection(Path(repo), cfg))
    if hosts.forge in integrations.GITLAB_KINDS:  # before the fall-through: `gh` never stands in for GitLab
        if not getattr(switches, hosts.forge):
            raise integrations.HostOff(hosts.forge)
        from agentflow import forge_gitlab

        return forge_gitlab.forge_for(Path(repo), cfg)
    if not switches.github:
        raise integrations.HostOff("github")
    from agentflow import forge_github

    return forge_github.FORGE


def _has_control(text: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)


def _segment(raw: str) -> str | None:
    """One path segment, percent-decoded once; None when the raw or the decoded text is hostile."""
    if raw in ("", ".", "..") or "\\" in raw or _ENCODED_SLASH.search(raw) or _has_control(raw):
        return None
    try:
        text = urllib.parse.unquote(raw, errors="strict")
    except ValueError:
        return None
    if text in ("", ".", "..") or "\\" in text or "/" in text or _has_control(text):
        return None
    return text


def _segments(path: str) -> list[str] | None:
    """The path's segments after the leading `/` and at most one trailing `/`, each checked."""
    if not path.startswith("/"):
        return None
    body = path[1:]
    if body.endswith("/"):
        body = body[:-1]
    out = []
    for raw in body.split("/"):
        text = _segment(raw)
        if text is None:
            return None
        out.append(text)
    return out


def _github(segments: list[str]) -> "Remote | None":
    if len(segments) != 2:
        return None
    owner, name = segments
    name = name.removesuffix(".git")
    if not name:
        return None
    return Remote(host=GITHUB, owner=owner, name=name)


def _azure_https(segments: list[str]) -> "Remote | None":
    if len(segments) != 4 or segments[2] != "_git":
        return None
    return Remote(host=AZURE_REPOS, org=segments[0], project=segments[1], repo=segments[3])


def _azure_visualstudio(org: str, segments: list[str]) -> "Remote | None":
    if len(segments) == 4 and segments[0].lower() == "defaultcollection":
        segments = segments[1:]
    if len(segments) != 3 or segments[1] != "_git":
        return None
    return Remote(host=AZURE_REPOS, org=org, project=segments[0], repo=segments[2])


def _azure_ssh(segments: list[str]) -> "Remote | None":
    if len(segments) != 4 or segments[0] != "v3":
        return None
    return Remote(host=AZURE_REPOS, org=segments[1], project=segments[2], repo=segments[3])


def _gitlab(segments: list[str], kind: str, hostname: str) -> "Remote | None":
    """A GitLab project path: `owner` is the group and every subgroup, `-` marks a page inside a project."""
    if len(segments) < 2 or "-" in segments:
        return None
    *groups, name = segments
    name = name.removesuffix(".git")
    if not name:
        return None
    return Remote(host=kind, owner="/".join(groups), name=name, hostname=hostname)


@dataclass(frozen=True)
class Remote:
    """A parsed git remote URL. The fields a host does not use are `""`; userinfo is never kept."""

    host: str
    org: str = ""
    project: str = ""
    repo: str = ""
    owner: str = ""
    name: str = ""
    hostname: str = ""  # lower-cased; set only for a GitHub Enterprise or a GitLab host

    @staticmethod
    def parse(
        url: object, enterprise_hosts: frozenset[str] = frozenset(), gitlab_hosts: frozenset[str] = frozenset()
    ) -> "Remote | None":
        """The remote `url` names, or None for anything that is not exactly a recognised form. A host named in
        `enterprise_hosts` (compared lower-case, exactly) is read as a GitHub Enterprise remote, and one named in
        `gitlab_hosts` as a GitLab Enterprise remote (a host in both is GitHub Enterprise); the built-in hosts,
        `gitlab.com` among them, are never taken for either."""
        if not isinstance(url, str) or not url or _has_control(url) or url != url.strip():
            return None
        if "\\" in url or "?" in url or "#" in url:
            return None
        enterprise = frozenset(h.lower() for h in enterprise_hosts)
        self_managed = frozenset(h.lower() for h in gitlab_hosts)
        if "://" not in url:
            match = _SCP.match(url)
            if match is None or not match["host"].isascii() or match["host"].lower() not in (
                _GITHUB_HOST,
                _AZURE_SSH_HOST,
                _VS_SSH_HOST,
                _GITLAB_HOST,
                *enterprise,
                *self_managed,
            ):
                return None
            url = f"ssh://{match['user']}@{match['host']}/{match['path']}"
        try:
            parts = urllib.parse.urlsplit(url)
        except ValueError:
            return None
        if parts.query or parts.fragment or not parts.netloc.isascii():
            return None
        scheme = parts.scheme.lower()
        if scheme not in ("https", "ssh"):
            return None
        userinfo, at, hostport = parts.netloc.rpartition("@")
        match = _HOSTPORT.match(hostport)
        if match is None:
            return None
        host = match["host"].lower()
        port = match["port"]
        if port is not None and (scheme != "ssh" or not 0 < int(port) < 65536):
            return None
        segments = _segments(parts.path)
        if segments is None:
            return None
        if scheme == "https":
            if host == _GITHUB_HOST:
                return _github(segments)
            if host == _AZURE_HTTPS_HOST:
                return _azure_https(segments)
            org = host.removesuffix(_VS_SUFFIX)
            if host.endswith(_VS_SUFFIX) and org != "vs-ssh" and _ORG_LABEL.match(org):
                return _azure_visualstudio(org, segments)
            if host == _GITLAB_HOST:
                return _gitlab(segments, GITLAB, host)
            if host in enterprise:
                return _enterprise(segments, host)
            if host in self_managed:
                return _gitlab(segments, GITLAB_ENTERPRISE, host)
            return None
        if host == _GITHUB_HOST and userinfo == "git" and at:
            return _github(segments)
        if host == _AZURE_SSH_HOST and userinfo == "git" and at:
            return _azure_ssh(segments)
        if host == _VS_SSH_HOST and userinfo and at:
            return _azure_ssh(segments)
        if host == _GITLAB_HOST and userinfo == "git" and at:
            return _gitlab(segments, GITLAB, host)
        if host in enterprise and userinfo == "git" and at:
            return _enterprise(segments, host)
        if host in self_managed and userinfo == "git" and at:
            return _gitlab(segments, GITLAB_ENTERPRISE, host)
        return None


def _enterprise(segments: list[str], hostname: str) -> "Remote | None":
    remote = _github(segments)
    return replace(remote, host=GITHUB_ENTERPRISE, hostname=hostname) if remote else None


def host_of(
    url: object, enterprise_hosts: frozenset[str] = frozenset(), gitlab_hosts: frozenset[str] = frozenset()
) -> str | None:
    """The host kind (`"github"`, `"azure_repos"`, `"github_enterprise"`, `"gitlab"` or `"gitlab_enterprise"`) of a
    remote URL, or None; `Remote.parse(url, enterprise_hosts, gitlab_hosts).host`."""
    remote = Remote.parse(url, enterprise_hosts, gitlab_hosts)
    return remote.host if remote else None
