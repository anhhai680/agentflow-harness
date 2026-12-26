"""The parsing of synced issues into the Backlog's cards, and the host they are checked against (issue-283, C8).

A tracker's reply and the board's cache file are both untrusted input: only checked numbers, state words, repository
paths, URLs and a cleaned title come out. Which URLs and paths are good is the repository's own host's, held in one
`IssueHost`. It makes no request and reads no token; `host_for` reads `origin` and, for a self-managed host, the user
file.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from agentflow import intake, integrations, integrations_run, layers
from agentflow.events import nfc
from agentflow.forge import GITLAB, Remote

if TYPE_CHECKING:
    from agentflow.config import Config

LABEL_MAX = 80
ISSUES_MAX = 100  # the most synced issues the Backlog shows
TITLE_MAX = 200
REFS_MAX = 100  # more nodes than this, or a `totalCount` above the nodes kept, is an incomplete list
REF_URL_MAX = 512
ISSUE_URL = re.compile(r"https://[A-Za-z0-9.-]+(?::\d{1,5})?/[\w.-]+/[\w.-]+/issues/(\d+)")
ISSUE_REF_URL = re.compile(r"https://[A-Za-z0-9.-]+(?::\d{1,5})?/([\w.-]+/[\w.-]+)/issues/(\d+)", re.ASCII)
REPO_NAME = re.compile(r"[\w.-]+/[\w.-]+", re.ASCII)
REPO_MAX = 200
# why an issue's blocked-by / blocking lists are not known: the only words a cached `deps_note` may carry
UNKNOWN_OLD_GH = "update gh"
UNKNOWN_CACHE = "refresh the board to read them"
UNKNOWN_TRUNCATED = "the list is longer than GitHub returned"
UNKNOWN_BAD = "a blocker could not be read"
UNKNOWN_GITLAB = "GitLab did not answer for every card; it is asked again at the next refresh"
UNKNOWN_TRUNCATED_GITLAB = "the list is longer than agentflow reads"
UNKNOWN_REASONS = (UNKNOWN_OLD_GH, UNKNOWN_CACHE, UNKNOWN_TRUNCATED, UNKNOWN_BAD, UNKNOWN_GITLAB,
                   UNKNOWN_TRUNCATED_GITLAB)

_NOTHING = re.compile(r"(?!)")  # the URL pattern of a repository whose `origin` is not on its GitLab


class IssueHost(NamedTuple):
    """The patterns and texts of the host a repository's issues are on."""

    name: str  # "GitHub" or "GitLab", for the texts
    own: re.Pattern[str]  # a card's own URL; group 1 is the number
    ref: re.Pattern[str]  # an issue's URL in any repository; group 1 its path, group 2 the number
    repo: re.Pattern[str]  # a repository's path, as a cached ref holds it
    repo_max: int
    truncated: str  # the `deps_note` of a list that is too long


GITHUB_HOST = IssueHost("GitHub", ISSUE_URL, ISSUE_REF_URL, REPO_NAME, REPO_MAX, UNKNOWN_TRUNCATED)


def host_for(cfg: Config, repo: Path) -> IssueHost:
    """`GITHUB_HOST` for every tracker but GitLab's. For GitLab, the patterns of `origin`'s host and project; they match
    nothing when `origin` is not on the tracker's own kind of host, or the user file cannot be read. It never raises
    for either, and reads no token."""
    kind = getattr(getattr(cfg, "hosts", None), "tracker", None)
    if kind not in integrations.GITLAB_KINDS:
        return GITHUB_HOST
    from agentflow import gitlab_issues  # here: only a GitLab repository loads it

    url = integrations_run._origin_url(repo)
    remote = Remote.parse(url)
    if remote is None or remote.host != GITLAB:  # a gitlab.com origin needs no user file
        try:
            remote = Remote.parse(url, integrations_run.enterprise_hosts(), integrations_run.gitlab_hosts())
        except layers.LayerError:
            remote = None
    own = ref = _NOTHING
    if remote is not None and remote.host == kind:
        own = gitlab_issues.own_url(remote.hostname, f"{remote.owner}/{remote.name}")
        ref = gitlab_issues.any_url(remote.hostname)
    return IssueHost("GitLab", own, ref, gitlab_issues.PROJECT, gitlab_issues.PROJECT_MAX, UNKNOWN_TRUNCATED_GITLAB)


def _one_line(text: str, limit: int = LABEL_MAX) -> str:
    line = " ".join(text.split())
    return line if len(line) <= limit else line[: limit - 1] + "…"


def _fold(name: str) -> str:
    """A label name as GitHub compares it: without case (NFC first, as `intake.is_epic` does)."""
    return nfc(name).casefold()


def _clean_title(value: Any) -> str:
    """An issue title fit to show: printable, one line, at most `TITLE_MAX` characters. It is only ever shown."""
    if not isinstance(value, str):
        return ""
    return _one_line("".join(ch if ch.isprintable() else " " for ch in nfc(value)), TITLE_MAX)


def _here(url: str, host: IssueHost = GITHUB_HOST) -> str | None:
    """The repository path of a synced issue's own URL, or None when it is not an issue URL of `host`."""
    match = host.ref.fullmatch(url) if isinstance(url, str) and len(url) <= REF_URL_MAX else None
    return match.group(1) if match else None


def _parse_refs(field: Any, here: str | None, host: IssueHost = GITHUB_HOST) -> tuple[list[dict], str]:
    """A `blockedBy` / `blocking` value as refs `{number, state, repo}` and why the list is not known ("" when
    it is complete). `repo` is None for an issue of `here` (compared without case), else its repository path. The
    reply is untrusted: only a number, a state word and a repo name are kept, never a title or any other text, and
    a node that cannot be read makes the whole list unknown (the good nodes are still returned)."""
    if not isinstance(field, dict):
        return [], UNKNOWN_BAD
    nodes, total = field.get("nodes"), field.get("totalCount")
    if not isinstance(nodes, list) or isinstance(total, bool) or not isinstance(total, int) or total < 0:
        return [], UNKNOWN_BAD
    refs: list[dict] = []
    bad = False
    for node in nodes[:REFS_MAX]:
        number = node.get("number") if isinstance(node, dict) else None
        url = node.get("url") if isinstance(node, dict) else None
        match = host.ref.fullmatch(url) if isinstance(url, str) and len(url) <= REF_URL_MAX else None
        if (isinstance(number, bool) or not isinstance(number, int) or number <= 0 or match is None
                or match.group(2) != str(number)):
            bad = True
            continue
        try:
            ident = intake.issue_number(str(number))
        except ValueError:
            bad = True
            continue
        repo = match.group(1)
        state = node.get("state")
        refs.append({"number": ident, "state": "closed" if isinstance(state, str) and state.upper() == "CLOSED" else "open",
                     "repo": None if here is not None and repo.casefold() == here.casefold() else repo})
    if bad:
        return refs, UNKNOWN_BAD
    return refs, host.truncated if len(nodes) > REFS_MAX or total > len(refs) else ""


def _cached_refs(value: Any, host: IssueHost = GITHUB_HOST) -> list[dict] | None:
    """A cached ref list, checked again as untrusted input (the cache file can be edited): each ref has exactly
    the shape `_parse_refs` writes, or the whole list is None."""
    if not isinstance(value, list) or len(value) > REFS_MAX:
        return None
    out: list[dict] = []
    for ref in value:
        if not (isinstance(ref, dict) and set(ref) == {"number", "state", "repo"}):
            return None
        number, state, repo = ref["number"], ref["state"], ref["repo"]
        if not isinstance(number, str) or state not in ("open", "closed"):
            return None
        try:
            if intake.issue_number(number) != number:
                return None
        except ValueError:
            return None
        if repo is not None and not (isinstance(repo, str) and len(repo) <= host.repo_max and host.repo.fullmatch(repo)):
            return None
        out.append({"number": number, "state": state, "repo": repo})
    return out


def _parse_issues(cfg: Config, reply: Any, *, with_deps: bool = True, host: IssueHost = GITHUB_HOST) -> list[dict]:
    """`gh issue list`'s reply as `{number, title, lane, in_progress, url, blocked_by, blocks, deps_complete,
    deps_note}` entries. Label names are compared and then dropped; an entry with no usable number or no lane is
    left out. With `with_deps` False (an old `gh` was asked without the relationship fields) every entry has no
    refs and its lists are unknown. A reply that is not a list is a `ValueError`."""
    if not isinstance(reply, list):
        raise ValueError("gh issue list printed no list")
    pol = cfg.issues
    by_label = [(_fold(name), lane) for name, lane in pol.lane_labels.items() if lane in cfg.lanes]
    fallback = pol.sync_lane if pol.sync_lane in cfg.lanes else None
    taken = _fold(pol.in_progress_label) if pol.in_progress_label else None
    out: list[dict] = []
    seen: set[str] = set()
    for entry in reply:
        if len(out) >= ISSUES_MAX:
            break
        if not isinstance(entry, dict):
            continue
        number = entry.get("number")
        if isinstance(number, bool) or not isinstance(number, int) or number <= 0:
            continue
        try:
            ident = intake.issue_number(str(number))
        except ValueError:
            continue
        if ident in seen:
            continue
        labels = entry.get("labels")
        names = {_fold(label["name"]) for label in (labels if isinstance(labels, list) else [])
                 if isinstance(label, dict) and isinstance(label.get("name"), str)}
        lane = next((lane for name, lane in by_label if name in names), fallback)
        if lane is None:
            continue
        url = entry.get("url")
        match = host.own.fullmatch(url) if isinstance(url, str) else None
        seen.add(ident)
        url = url if match and match.group(1) == ident else ""
        if with_deps:
            here = _here(url, host)
            blocked_by, why_by = _parse_refs(entry.get("blockedBy"), here, host)
            blocks, why_blocks = _parse_refs(entry.get("blocking"), here, host)
            why = UNKNOWN_BAD if UNKNOWN_BAD in (why_by, why_blocks) else why_by or why_blocks
        else:
            blocked_by, blocks, why = [], [], UNKNOWN_OLD_GH
        out.append({"number": ident, "title": _clean_title(entry.get("title")), "lane": lane,
                    "in_progress": taken is not None and taken in names, "url": url,
                    "blocked_by": blocked_by, "blocks": blocks, "deps_complete": not why, "deps_note": why})
    return out
