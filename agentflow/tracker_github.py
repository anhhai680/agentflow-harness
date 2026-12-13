"""The GitHub tracker: every issue call the engine makes through `gh`.

This is the actor behind `agentflow.tracker`: it runs `gh`, and `tracker.for_repo` hands out its one `GitHubTracker`.
The argv, the older-`gh` retries, the parsing and the error text are moved here unchanged from the modules that used to
build them (`intake`, `module_queue`, `backlog`, `issue_status`, `finding_issue_lane`, `finding_issues`); the rules
that decide what to do with a reply stay in those callers. `GitHubTracker`'s methods are thin calls of the functions
below, looked up by name when they run, so a test that patches one of them reaches the tracker too.

A node id from gh's JSON goes into an argv only after it matches `NODE_ID`, as its own `-f` element; the GraphQL text
is the constant `LINK_MUTATION` and nothing is spliced into it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

from agentflow import finding_issues
from typing import TYPE_CHECKING

from agentflow import forge_github
from agentflow.forge_github import GITHUB_COM, GhError, GhHost, _gh, gh_json
from agentflow.tracker import Filed, FindingFormat, Filing

if TYPE_CHECKING:
    from agentflow.integrations import GheConnection

ISSUE_FIELDS = "title,body,url,labels"
ISSUE_LIST_FIELDS = "number,title,labels,url,blockedBy,blocking"
ISSUE_LIST_FIELDS_OLD = "number,title,labels,url"  # what a `gh` without the relationship fields can list
LINK_MUTATION = ("mutation($issue: ID!, $pr: ID!) { addCloseIssueReferences(input: {issueId: $issue, "
                 "pullRequestIds: [$pr]}) { clientMutationId } }")
NODE_ID = re.compile(r"^[A-Za-z0-9_=-]{1,100}$")
NOT_LISTED = "GitHub does not list the link"


def _gh_out(repo: Path, args: list[str], *, host: GhHost = GITHUB_COM) -> str:
    """`gh <args>`'s stdout; a non-zero exit is a `GhError` carrying gh's own message."""
    proc = _gh(args, cwd=repo, host=host)
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or f"gh exited {proc.returncode}")
    return proc.stdout


def _old_gh(exc: GhError) -> bool:
    """Whether `gh` failed because it does not know a `--json` field (one older than the relationship fields)."""
    return "unknown json field" in str(exc).lower()


def create_argv(title: str, body_path: str, labels: list[str]) -> list[str]:
    """The `gh` argv that opens the issue: the body comes from a file, never from the command line."""
    argv = ["issue", "create", "--title", title, "--body-file", body_path]
    for label in labels:
        argv += ["--label", label]
    return argv


def issue(repo: Path, number: str, *, host: GhHost = GITHUB_COM) -> dict:
    data = gh_json(["issue", "view", number, "--json", ISSUE_FIELDS], cwd=Path(repo), host=host)
    if not isinstance(data, dict):
        raise GhError(f"gh issue view {number} printed no issue")
    return data


def issue_state(repo: Path, number: str, *, host: GhHost = GITHUB_COM) -> Any:
    return gh_json(["issue", "view", number, "--json", "state"], cwd=Path(repo), host=host)


def issue_status_facts(repo: Path, number: str, *, host: GhHost = GITHUB_COM) -> tuple[Any, bool]:
    try:
        return gh_json(["issue", "view", number, "--json", "state,labels,blockedBy"], cwd=repo, host=host), False
    except GhError as exc:
        if not _old_gh(exc):
            raise
    return gh_json(["issue", "view", number, "--json", "state,labels"], cwd=repo, host=host), True  # a `gh` without `blockedBy`


def open_issues(repo: Path, label: str | None, limit: int, *, host: GhHost = GITHUB_COM) -> tuple[Any, bool]:
    which = [] if label is None else ["--label", label]
    try:
        return gh_json(["issue", "list", *which, "--state", "open", "--json", ISSUE_LIST_FIELDS,
                        "--limit", str(limit)], cwd=repo, host=host), False
    except GhError as exc:
        if not _old_gh(exc):
            raise
    # a `gh` without the relationship fields: ask once more for the rest
    return gh_json(["issue", "list", *which, "--state", "open", "--json", ISSUE_LIST_FIELDS_OLD,
                    "--limit", str(limit)], cwd=repo, host=host), True


def _json(repo: Path, args: list[str], *, host: GhHost = GITHUB_COM) -> dict:
    """`gh <args>`'s JSON object; anything else is a `ValueError`."""
    reply = json.loads(_gh_out(repo, args, host=host))
    if not isinstance(reply, dict):
        raise ValueError(f"gh {' '.join(args[:2])} printed no JSON object")
    return reply


def _node_id(reply: dict, what: str) -> str:
    """The reply's `id`, once it is a plain node id; otherwise a `ValueError`, before it can reach an argv."""
    node = reply.get("id")
    if not isinstance(node, str) or not NODE_ID.fullmatch(node):
        raise ValueError(f"the {what} reply has no valid node id")
    return node


def _closes(reply: dict, number: str) -> bool:
    """True when the PR's `closingIssuesReferences` lists issue `number`."""
    refs = reply.get("closingIssuesReferences")
    return isinstance(refs, list) and any(isinstance(ref, dict) and str(ref.get("number")) == number for ref in refs)


def _api_link(repo: Path, number: str, url: str, *, host: GhHost = GITHUB_COM) -> str:
    """Link the PR to the issue when its body keyword did not: `keyword` or `api`, or a raise when it can't."""
    pr = _json(repo, ["pr", "view", url, "--json", "id,closingIssuesReferences"], host=host)
    if _closes(pr, number):
        return "keyword"
    pr_id = _node_id(pr, "pull request")
    issue_id = _node_id(_json(repo, ["issue", "view", number, "--json", "id"], host=host), "issue")
    _json(repo, ["api", "graphql", "-f", f"query={LINK_MUTATION}", "-f", f"issue={issue_id}", "-f", f"pr={pr_id}"],
          host=host)
    if not _closes(_json(repo, ["pr", "view", url, "--json", "closingIssuesReferences"], host=host), number):
        raise ValueError(NOT_LISTED)
    return "api"


class GitHubTracker:
    """`tracker.Tracker` for GitHub, over the functions above."""

    finding_format: FindingFormat = "markdown"
    ref_prefix: Literal["#", "AB#"] = "#"

    def __init__(self, host: GhHost = GITHUB_COM) -> None:
        self.host = host
        self.name = "github" if host.hostname is None else "github_enterprise"
        # github.com passes no `host`, so a test that patches a module function below still reaches the tracker
        self._kw: dict[str, GhHost] = {} if host.hostname is None else {"host": host}

    def issue(self, repo: Path, number: str) -> dict:
        return issue(repo, number, **self._kw)

    def issue_state(self, repo: Path, number: str) -> Any:
        return issue_state(repo, number, **self._kw)

    def issue_status_facts(self, repo: Path, number: str) -> tuple[Any, bool]:
        return issue_status_facts(repo, number, **self._kw)

    def open_issues(self, repo: Path, label: str | None, limit: int) -> tuple[Any, bool]:
        return open_issues(repo, label, limit, **self._kw)

    def add_label(self, repo: Path, number: str, label: str) -> None:
        _gh_out(repo, ["issue", "edit", number, "--add-label", label], **self._kw)

    def remove_label(self, repo: Path, number: str, label: str) -> None:
        _gh_out(repo, ["issue", "edit", number, "--remove-label", label], **self._kw)

    def create_label(self, repo: Path, label: str, description: str | None = None) -> None:
        _gh_out(repo, ["label", "create", label, *([] if description is None else ["--description", description])],
                **self._kw)

    def comment(self, repo: Path, number: str, body_file: Path) -> None:
        _gh_out(repo, ["issue", "comment", number, "--body-file", str(body_file)], **self._kw)

    def link_pr(self, repo: Path, number: str, url: str) -> str:
        return _api_link(repo, number, url, **self._kw)

    def create_issue(self, repo: Path, title: str, body_file: Path, labels: Sequence[str]) -> str:
        return _gh_out(repo, create_argv(title, str(body_file), list(labels)), **self._kw).strip()

    def file_finding(self, repo: Path, filing: Filing) -> Filed:
        """The issue `create_issue` opens, with no link: GitHub links through the pull request's `Closes` line, so
        `parent` and `pr_url` stay unused here."""
        url = self.create_issue(repo, filing.title, filing.body_file, filing.labels)
        return Filed(finding_issues.issue_number(url, self.host.hostname), url)

    def closing_line(self, number: str, epic: bool) -> str:
        return f"{'Refs' if epic else 'Closes'} #{number}"


TRACKER = GitHubTracker(GITHUB_COM)


def tracker_for_enterprise(connection: GheConnection) -> GitHubTracker:
    """The tracker for one GitHub Enterprise connection; no token is read until a call runs."""
    return GitHubTracker(forge_github.enterprise_host(connection))
