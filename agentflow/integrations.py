"""Which code hosts a repository uses, what that needs, and the lines that say so (issue-156, slice A2).

This module is pure: it reads no file, clock, process or network, and it imports no host module. Its one import from
another engine module is `forge.HostError`. The actor that reads the user file and `origin` is `integrations_run.py`;
this module only decides from the values it is handed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import unquote, urlsplit

from agentflow.forge import HostError

HOSTS = ("github", "azure_devops", "github_enterprise", "gitlab", "gitlab_enterprise")  # switches, in verdict()'s order
GITLAB_KINDS = ("gitlab", "gitlab_enterprise")
FORGES = ("github", "azure_repos", "github_enterprise", *GITLAB_KINDS)
TRACKERS = ("github", "azure_boards", "github_enterprise", *GITLAB_KINDS)
GHE = "github_enterprise"


@dataclass(frozen=True)
class Switches:
    github: bool
    azure_devops: bool
    github_enterprise: bool = False  # a default, so every existing Switches(a, b) stays valid
    gitlab: bool = False
    gitlab_enterprise: bool = False


DEFAULT_SWITCHES = Switches(github=True, azure_devops=False)  # the engine defaults


@dataclass(frozen=True)
class Hosts:
    forge: str  # one of FORGES
    tracker: str  # one of TRACKERS


GITHUB_ONLY = Hosts("github", "github")  # A1's answer, a cfg of None, a run with no recorded pair


def hub_on(hosts: Hosts, switches: Switches) -> bool:
    """The switch over a repository's `gh` calls (issues, Dependabot alerts, the vuln lane): GitHub Enterprise's on a
    GitHub Enterprise forge, else GitHub's. A GitLab forge makes no `gh` call, so it is always False there."""
    if hosts.forge in GITLAB_KINDS:
        return False
    return switches.github_enterprise if hosts.forge == "github_enterprise" else switches.github


def issue_cards_on(hosts: Hosts, switches: Switches) -> bool:
    """Whether a repository's issues may become cards: on a GitLab forge that kind's switch, elsewhere `hub_on`."""
    return getattr(switches, hosts.forge) if hosts.forge in GITLAB_KINDS else hub_on(hosts, switches)


@dataclass(frozen=True)
class Connection:
    index: int  # its position in azure_devops.connections (messages name it)
    org: str  # lower-cased
    project: str | None  # percent-decoded once; None when the URL names none
    origin: str  # "https://dev.azure.com" or "https://<org>.visualstudio.com", no path
    token: str  # "keychain" | "file" | "env:NAME"
    git_auth: str  # "credential_manager" | "pat"


@dataclass(frozen=True)
class GheConnection:
    index: int  # its position in github_enterprise.connections (messages name it)
    hostname: str  # lower-cased DNS name
    organization: str  # lower-cased
    token: str  # "keychain" | "file" | "env:NAME"
    git_auth: str  # "token" | "credential_manager"


@dataclass(frozen=True)
class Usable:
    pass


@dataclass(frozen=True)
class Parked:
    host: str  # one of HOSTS
    line: str  # PARKED_LINE[host], a NO_..._CONNECTION_LINE or NO_GITLAB_CONNECTION_LINE[host], verbatim


# What a run on a GitLab host is told (issue-280, C6): shown whole, never matched by a part of the text.
GITLAB_HOST_MOVED = ("{run} started on GitLab host {host}, and origin is not on that host now; a run never changes host. "
                     "Put origin back, or cancel the run and start a new one.")
GITLAB_NO_CONFIG = "This run's config could not be loaded, so its GitLab connection is unknown; nothing was sent."
# The fixed texts of GitLab issues (issue-283, C9), shown whole too. None holds a word of an issue.
GITLAB_CONFIDENTIAL = ("Issue #{number} is confidential. agentflow does not start or publish a run from a confidential "
                       "issue.")
GITLAB_ISSUE_NOT_FOUND = "Issue #{number} was not found in this GitLab project. Epics can't start a run."
GITLAB_BAD_LABEL = "That label can't be sent to GitLab: a label is one line without a comma."
GITLAB_MR_PREPARING = "GitLab is still preparing the merge request."
GITLAB_NOT_PUSHED = "The run's branch was not pushed: {reason}"
GITLAB_WONT_CLOSE = "Merging this merge request won't close issue #{number}. Someone has to close it by hand."

# The only texts for these cases (C8), used by validate, doctor, run, queue, the dashboard and init.
PARKED_LINE: dict[str, str] = {
    "github": "This repository uses GitHub (off). Turn it on in Your settings → Integrations.",
    "azure_devops": "This repository uses Azure DevOps (off). Turn it on in Your settings → Integrations.",
    "github_enterprise": "This repository uses GitHub Enterprise (off). Turn it on in Your settings → Integrations.",
    "gitlab": "This repository uses GitLab (off). Set gitlab.enabled: true in your user config.",
    "gitlab_enterprise": ("This repository uses GitLab Enterprise (off). Set gitlab_enterprise.enabled: true in your "
                          "user config."),
}
NO_CONNECTION_LINE = (
    "Azure DevOps is on, but no connection matches this repository. Add one in Your settings → Integrations."
)
NO_GHE_CONNECTION_LINE = (
    "GitHub Enterprise is on, but no connection matches this repository's host and organization. "
    "Add one in Your settings → Integrations."
)
NO_GITLAB_CONNECTION_LINE: dict[str, str] = {
    "gitlab": ("GitLab is on, but no connection matches this repository. Add one under gitlab.connections in your "
               "user config."),
    "gitlab_enterprise": ("GitLab Enterprise is on, but no connection matches this repository. Add one under "
                          "gitlab_enterprise.connections in your user config."),
}
BOTH_OFF = "At least one integration must stay on."
AZURE_VULN_LANE = "the vuln lane needs GitHub (Dependabot and its advisories); remove vuln from lanes on Azure Repos."
AZURE_VULN_SYNC = "vuln.sync needs GitHub's Dependabot alerts; set it to false on Azure Repos."
AZURE_VULN_REVIEW = "vuln.dependency_review needs GitHub's dependency review; set it to false on Azure Repos."
PAIR_NEEDS_GHE_FORGE = "GitHub Enterprise issues need a GitHub Enterprise forge"
PAIR_GHE_FORGE_TRACKER = "a GitHub Enterprise forge takes a GitHub Enterprise or Azure Boards tracker"
PAIR_GITLAB = ("a GitLab forge and tracker go only with each other; for a repository on GitLab, leave forge.host and "
               "tracker.kind at auto or set both to the same GitLab host")
NOTE_NO_CARDS = ("GitHub issue cards are not synced here: this repository's tracker is Azure Boards; set "
                 "azure_boards.sync_tag to sync work items.")


class HostOff(HostError):
    """A call reached a host whose switch is off. `str(e)` is that host's parked line."""

    def __init__(self, host: str) -> None:
        super().__init__(PARKED_LINE[host])
        self.host = host


class GitLabPairError(ValueError):
    """A pair with a GitLab side that is not one GitLab kind on both (D14). `hosts` is the pair to load instead, so
    that a GitLab repository is parked or refused and never read as a GitHub one."""

    def __init__(self, kind: str) -> None:
        super().__init__(PAIR_GITLAB)
        self.hosts = Hosts(kind, kind)


def resolve_hosts(forge_key: str, tracker_key: str, origin_host: str | None) -> Hosts:
    """The forge and tracker a repository uses. `origin_host` is `forge.host_of(<origin URL>)`, or None."""
    if forge_key != "auto" and forge_key not in FORGES:
        raise ValueError(f"unknown forge.host: {forge_key!r}")
    if tracker_key != "auto" and tracker_key not in TRACKERS:
        raise ValueError(f"unknown tracker.kind: {tracker_key!r}")
    forge = forge_key
    if forge == "auto":
        forge = origin_host if origin_host in ("azure_repos", GHE, *GITLAB_KINDS) else "github"
    tracker = tracker_key
    if tracker == "auto":
        tracker = {"azure_repos": "azure_boards", GHE: GHE, **{kind: kind for kind in GITLAB_KINDS}}.get(forge, "github")
    if forge != tracker and (forge in GITLAB_KINDS or tracker in GITLAB_KINDS):  # before GitHub Enterprise's rules
        raise GitLabPairError(forge if forge in GITLAB_KINDS else tracker)
    if tracker == GHE and forge != GHE:
        raise ValueError(PAIR_NEEDS_GHE_FORGE)
    if forge == GHE and tracker not in (GHE, "azure_boards"):
        raise ValueError(PAIR_GHE_FORGE_TRACKER)
    return Hosts(forge, tracker)


def needs(hosts: Hosts) -> frozenset[str]:
    """The switches a pair needs on."""
    found: set[str] = set()
    if "github" in (hosts.forge, hosts.tracker):
        found.add("github")
    if hosts.forge == "azure_repos" or hosts.tracker == "azure_boards":
        found.add("azure_devops")
    if GHE in (hosts.forge, hosts.tracker):
        found.add(GHE)
    found.update(kind for kind in GITLAB_KINDS if kind in (hosts.forge, hosts.tracker))
    return frozenset(found)


def verdict(
    hosts: Hosts,
    switches: Switches,
    connection: Connection | None,
    ghe_connection: GheConnection | None = None,
    gitlab_connection: object | None = None,  # only tested for None: this module does not import its type
) -> Usable | Parked:
    """Usable, or the parked line that says why not."""
    wanted = needs(hosts)
    for host in HOSTS:
        if host in wanted and not getattr(switches, host):
            return Parked(host, PARKED_LINE[host])
    if "azure_devops" in wanted and connection is None:
        return Parked("azure_devops", NO_CONNECTION_LINE)
    if GHE in wanted and ghe_connection is None:
        return Parked(GHE, NO_GHE_CONNECTION_LINE)
    for kind in GITLAB_KINDS:
        if kind in wanted and gitlab_connection is None:
            return Parked(kind, NO_GITLAB_CONNECTION_LINE[kind])
    return Usable()


class Tie(ValueError):
    """Two equally specific connections match."""

    def __init__(self, first: int, second: int) -> None:
        super().__init__(f"connections {first} and {second} match equally")
        self.indexes: tuple[int, int] = (first, second)


MAX_CONNECTIONS = 32
_MAX_DEPTH = 64  # layers.MAX_DEPTH, kept as a literal so this module imports no other engine module
_MAX_NODES = 100_000  # how many values pat_shaped looks at, so a shared-alias bomb costs a bounded walk
_URL_MAX = 512
_ORG = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,49}")
_TOKEN_ENV = re.compile(r"env:[A-Z_][A-Z0-9_]{0,63}")
_ENCODED_SLASH = re.compile(r"%(?:2f|5c)", re.IGNORECASE)
_CLASSIC_PAT = re.compile(r"[a-z2-7]{52}")
_NEW_PAT = re.compile(r"[A-Za-z0-9]{84}")
AZ_CLI = "az_cli"
_TOKEN_SOURCES = ("keychain", "file", AZ_CLI)
_GIT_AUTHS = ("credential_manager", "pat")
_KEYS = ("url", "token", "git_auth")
_AT = "azure_devops.connections"
_VS_SUFFIX = ".visualstudio.com"
_GHE_AT = "github_enterprise.connections"
_GHE_KEYS = ("hostname", "organization", "token", "git_auth")
_GHE_GIT_AUTHS = ("token", "credential_manager")
_GHE_TOKEN_PREFIXES = ("ghp_", "github_pat_", "gho_", "ghs_")
_HEX40 = re.compile(r"[0-9a-fA-F]{40}")
_DNS = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+")
_GHE_OWNER = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}")
_GHE_SHAPED = "looks like a token; store it in the keychain, a file or a variable"


def _pat_value(value: object) -> bool:
    """Is this string one of the two PAT shapes? Length first, so a huge string is never scanned."""
    if not isinstance(value, str):
        return False
    if len(value) == 52:
        return _CLASSIC_PAT.fullmatch(value) is not None
    if len(value) == 84:
        return _NEW_PAT.fullmatch(value) is not None and "AZDO" in value
    return False


def _ghe_token_shaped(value: object) -> bool:
    """Is this string a GitHub token's shape: a known prefix, or 40 hex characters holding a digit? Length first for
    the hex case. The digit keeps a plain 40-letter name such as 'a' * 40 an ordinary bad value; a random token
    has no digit in 40 hex characters with probability (6/16)**40."""
    if not isinstance(value, str):
        return False
    if value.startswith(_GHE_TOKEN_PREFIXES):
        return True
    return len(value) == 40 and _HEX40.fullmatch(value) is not None and any(ch.isdigit() for ch in value)


def _clip(value: object) -> str:
    """At most 40 printable ASCII characters of an untrusted name, or a fixed word; never a token-shaped value."""
    if not isinstance(value, str) or _pat_value(value) or _ghe_token_shaped(value):
        return "<hidden>"
    text = "".join(ch if " " <= ch <= "~" else "?" for ch in value[:40])
    return text + ("..." if len(value) > 40 else "")


def _project(segment: str) -> tuple[str | None, str]:
    """(project, problem) for one raw path segment: percent-decoded once, then checked."""
    if not segment:
        return None, "has an empty path segment"
    if "\\" in segment or _ENCODED_SLASH.search(segment):
        return None, "has a project with a slash or backslash"
    try:
        name = unquote(segment, errors="strict")
    except (ValueError, UnicodeError):
        return None, "has a project that is not valid UTF-8"
    if not 1 <= len(name) <= 64:
        return None, "has a project that is not 1 to 64 characters"
    if not name.isprintable() or "/" in name or "\\" in name or ".." in name:
        return None, "has a project with a control character, slash, backslash or '..'"
    return name, ""


def _parse_url(url: str) -> tuple[tuple[str, str, str | None] | None, str]:
    """((org, origin, project), problem) for one connection url."""
    if len(url) > _URL_MAX or not all(" " < ch <= "~" for ch in url):
        return None, "must be a plain ASCII https URL with no spaces or control characters"
    if "\\" in url or "?" in url or "#" in url or "@" in url:
        return None, "must have no userinfo, query, fragment or backslash"
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None, "is not a valid URL"
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host or port is not None or parts.netloc.lower() != host:
        return None, "must be https://dev.azure.com/<org>[/<project>] or https://<org>.visualstudio.com[/<project>]"
    if parts.query or parts.fragment:
        return None, "must have no query or fragment"
    path = parts.path
    if path.endswith("/"):
        path = path[:-1]  # one trailing slash only; a second leaves an empty segment below
    segments = path[1:].split("/") if path else []
    if host == "dev.azure.com":
        if not segments or len(segments) > 2:
            return None, "must name an organization and at most a project"
        org, rest = segments[0], segments[1:]  # an encoded organization fails the pattern below
    elif host.endswith(_VS_SUFFIX):
        if len(segments) > 1:
            return None, "must name at most a project after the host"
        org, rest = host[: -len(_VS_SUFFIX)], segments
    else:
        return None, "must be on dev.azure.com or <org>.visualstudio.com"
    if not _ORG.fullmatch(org):
        return None, "has an organization that is not 1 to 50 letters, digits or hyphens, starting with one"
    project = None
    if rest:
        project, problem = _project(rest[0])
        if problem:
            return None, problem
    origin = "https://dev.azure.com" if host == "dev.azure.com" else f"https://{host}"
    return (org.lower(), origin, project), ""


def parse_connections(raw: object) -> tuple[list[Connection], list[tuple[str, str]]]:
    """The valid connections of `azure_devops.connections`, and (dotted path, message) for everything else.

    It never raises. A bad entry is left out of the list but keeps its place in the indexes. A message names the
    reason, never the value (a name is cut to 40 characters, and a PAT-shaped one is hidden)."""
    errors: list[tuple[str, str]] = []
    if not isinstance(raw, list):
        return [], [(_AT, "must be a list of connections")]
    if len(raw) > MAX_CONNECTIONS:
        errors.append((_AT, f"holds more than {MAX_CONNECTIONS} connections; the rest are not read"))
    found: list[Connection] = []
    seen: set[tuple[str, str | None]] = set()
    for index, entry in enumerate(raw[:MAX_CONNECTIONS]):
        at = f"{_AT}[{index}]"
        if not isinstance(entry, dict):
            errors.append((at, "must be a mapping with url, token and git_auth keys"))
            continue
        bad = False
        for key in entry:
            if key not in _KEYS:
                errors.append((at, f"has an unknown key {_clip(key)!r}"))
                bad = True
        url = entry.get("url")
        parsed = None
        if not isinstance(url, str):
            errors.append((f"{at}.url", "is required and must be a string"))
            bad = True
        else:
            parsed, problem = _parse_url(url)
            if parsed is None:
                errors.append((f"{at}.url", problem))
                bad = True
        token = entry.get("token", "keychain")
        if not isinstance(token, str) or not (token in _TOKEN_SOURCES or _TOKEN_ENV.fullmatch(token)):
            errors.append((f"{at}.token", "must be keychain, file, az_cli, or env:NAME with NAME in capitals, digits and _"))
            bad = True
        git_auth = entry.get("git_auth", "credential_manager")
        if not isinstance(git_auth, str) or git_auth not in _GIT_AUTHS:
            errors.append((f"{at}.git_auth", "must be credential_manager or pat"))
            bad = True
        if bad or parsed is None or not isinstance(token, str) or not isinstance(git_auth, str):
            continue
        org, origin, project = parsed
        identity = (org, project.casefold() if project is not None else None)
        if identity in seen:
            errors.append((at, "repeats the organization and project of an earlier connection"))
            continue
        seen.add(identity)
        found.append(Connection(index, org, project, origin, token, git_auth))
    return found, errors


def _ghe_field(entry: dict, key: str, at: str, errors: list[tuple[str, str]]) -> str | None:
    """The string value of a required key, or None after one error (a token-shaped value is never echoed)."""
    value = entry.get(key)
    if not isinstance(value, str):
        errors.append((f"{at}.{key}", "is required and must be a string"))
        return None
    if _ghe_token_shaped(value):
        errors.append((f"{at}.{key}", _GHE_SHAPED))
        return None
    return value


def _ghe_hostname_problem(host: str) -> str:
    if len(host) > 253 or _DNS.fullmatch(host) is None:
        return "must be a DNS name with no scheme, port, path or userinfo"
    if host == "github.com" or host.endswith(".github.com"):
        return "names GitHub itself; use the GitHub integration"
    return ""


def parse_ghe_connections(raw: object) -> tuple[list[GheConnection], list[tuple[str, str]]]:
    """The valid connections of `github_enterprise.connections`, and (dotted path, message) for everything else.

    It never raises. A bad entry is left out of the list but keeps its place in the indexes. A message names the
    reason, never the value (a name is cut to 40 characters, and a token-shaped one is hidden)."""
    errors: list[tuple[str, str]] = []
    if not isinstance(raw, list):
        return [], [(_GHE_AT, "must be a list of connections")]
    if len(raw) > MAX_CONNECTIONS:
        errors.append((_GHE_AT, f"holds more than {MAX_CONNECTIONS} connections; the rest are not read"))
    found: list[GheConnection] = []
    seen: set[tuple[str, str]] = set()
    for index, entry in enumerate(raw[:MAX_CONNECTIONS]):
        at = f"{_GHE_AT}[{index}]"
        if not isinstance(entry, dict):
            errors.append((at, "must be a mapping with hostname, organization, token and git_auth keys"))
            continue
        before = len(errors)
        for key, value in entry.items():
            if key not in _GHE_KEYS:
                errors.append((at, f"has an unknown key {_clip(key)!r}"))
                if _ghe_token_shaped(value):
                    errors.append((f"{at}.{_clip(key)}", _GHE_SHAPED))
        hostname = _ghe_field(entry, "hostname", at, errors)
        if hostname is not None:
            hostname = hostname.lower()
            problem = _ghe_hostname_problem(hostname)
            if problem:
                errors.append((f"{at}.hostname", problem))
                hostname = None
        organization = _ghe_field(entry, "organization", at, errors)
        if organization is not None and _GHE_OWNER.fullmatch(organization) is None:
            errors.append((f"{at}.organization", "must be a GitHub owner name (letters, digits and -, 1 to 39)"))
            organization = None
        token = _ghe_field(entry, "token", at, errors)
        if token is not None and not (token in ("keychain", "file") or _TOKEN_ENV.fullmatch(token)):
            errors.append((f"{at}.token", "must be keychain, file, or env:NAME with NAME in capitals, digits and _"))
            token = None
        git_auth = entry.get("git_auth", "token")
        if not isinstance(git_auth, str) or git_auth not in _GHE_GIT_AUTHS:
            errors.append((f"{at}.git_auth", "must be token or credential_manager"))
            git_auth = None
        if len(errors) > before or hostname is None or organization is None or token is None or git_auth is None:
            continue
        identity = (hostname, organization.lower())
        if identity in seen:
            errors.append((at, "repeats the hostname and organization of an earlier connection"))
            continue
        seen.add(identity)
        found.append(GheConnection(index, hostname, organization.lower(), token, git_auth))
    return found, errors


def match_ghe(conns: Sequence[GheConnection], hostname: str, owner: str) -> GheConnection | None:
    """The connection whose hostname and organization equal these, ignoring case. Never a prefix or suffix match."""
    host, org = hostname.lower(), owner.lower()
    for conn in conns:
        if conn.hostname == host and conn.organization == org:
            return conn
    return None


def _one(candidates: list[Connection]) -> Connection | None:
    """The one connection, None for none; Tie with the two lowest indexes for several."""
    ordered = sorted(candidates, key=lambda c: c.index)
    if len(ordered) > 1:
        raise Tie(ordered[0].index, ordered[1].index)
    return ordered[0] if ordered else None


def match(conns: Sequence[Connection], org: str, project: str | None) -> Connection | None:
    """The connection for an `azure_repos` forge: organization, and project when the connection names one.

    The one with a project wins over one without it; a tie at the most specific level raises `Tie`."""
    wanted = org.lower()
    same = [c for c in conns if c.org == wanted]
    if project is not None:
        exact = [c for c in same if c.project is not None and c.project.casefold() == project.casefold()]
        if exact:
            return _one(exact)
    return _one([c for c in same if c.project is None])


def match_project(conns: Sequence[Connection], project: str) -> Connection | None:
    """The connection for a GitHub forge with an `azure_boards` tracker: by project alone (a connection without
    a project never matches). `Tie` when two organizations hold it."""
    wanted = project.casefold()
    return _one([c for c in conns if c.project is not None and c.project.casefold() == wanted])


def pat_shaped(data: object) -> list[str]:
    """The sorted dotted keys (`a.b[2].c`) of every string in `data` that has a PAT's shape. It walks mappings
    and lists only, never deeper than `_MAX_DEPTH`, and never returns a value."""
    found: list[str] = []
    stack: list[tuple[object, str, int]] = [(data, "", 0)]
    budget = _MAX_NODES
    while stack and budget > 0:
        node, path, depth = stack.pop()
        budget -= 1
        if isinstance(node, dict):
            if depth < _MAX_DEPTH:
                for key, value in node.items():
                    stack.append((value, f"{path}.{key}" if path else str(key), depth + 1))
        elif isinstance(node, list):
            if depth < _MAX_DEPTH:
                for i, value in enumerate(node):
                    stack.append((value, f"{path}[{i}]", depth + 1))
        elif path and _pat_value(node):
            found.append(path)
    return sorted(found)


def pending(events: Sequence[dict]) -> list[dict]:
    """The `host_write_pending` events of one run's log, in log order, with no later `host_write_done` of the same
    host, what and target."""
    owed: list[dict] = []
    for event in events:
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind not in ("host_write_pending", "host_write_done"):
            continue
        key = (event.get("host"), event.get("what"), event.get("target"))
        if kind == "host_write_pending":
            owed.append(event)
        else:
            owed = [e for e in owed if (e.get("host"), e.get("what"), e.get("target")) != key]
    return owed


class UnbuiltTracker:
    """The part of `tracker.Tracker` for `azure_boards` that has no Boards reply: the GitHub-shaped issue listing and
    status facts, which no Boards caller reaches (slice A7's `AzureTracker.read_cards` and `status` are the Boards reads,
    and `issue_state` is `AzureTracker`'s). It touches nothing.
    `tracker_azure.AzureTracker` inherits it and adds the rest (issue-160, issue-161).

    A caller that writes checks `isinstance(tracker, UnbuiltTracker)` first and records `tracker_unsupported`."""

    name = "azure_boards"

    def issue_status_facts(self, repo: Path, number: str) -> tuple[Any, bool]:
        return None, False

    def open_issues(self, repo: Path, label: str | None, limit: int) -> tuple[Any, bool]:
        return [], False
