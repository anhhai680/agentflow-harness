"""The tracker of a GitLab repository (issue-283, C1), and the placeholder it replaces (the issue-280 spec, C5).

An actor module, imported only when a GitLab switch is on. `GitLabTracker` acts and `gitlab_issues` decides: every
request goes through `gitlab_http`, all text that is written through `gitlab_text`, and every reply is checked before
use. A confidential issue is refused here, so no caller can start from one. No request closes, reopens, edits or deletes
an issue. Every text of its errors is fixed: none of a reply's words are shown.

`UnbuiltGitLabTracker` is what `tracker.for_repo` still hands out: it makes no request and reads no token. A caller that
would write asks `integrations_run.tracker_unbuilt` first. Reading an issue and filing a finding raise a fixed line, so
nothing is ever made up.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from agentflow import gitlab_http, gitlab_issues, gitlab_repo, gitlab_text, integrations
from agentflow.forge import HostError
from agentflow.integrations import GITLAB_NO_FINDINGS, GITLAB_NO_ISSUES
from agentflow.tracker import Filed, Filing, FindingFormat

if TYPE_CHECKING:
    from agentflow.config import Config

_CARDS_MAX = 100  # one page of cards
_LABEL_COLOUR = "#6699cc"
_PREPARE_PAUSES = (1, 2, 4)  # the seconds between the reads of a merge request GitLab is still preparing
_UNKNOWN = {"blockedBy": None, "blocking": None}


def _issue_number(number: str) -> int:
    """`number` as the integer that is sent; anything that is no positive number is `GitLabError("refused")`."""
    if not (isinstance(number, str) and number.isascii() and number.isdigit() and len(number) <= 19 and int(number)):
        raise gitlab_repo._refused()
    return int(number)


def _label(name: str) -> gitlab_text.Safe:
    try:
        return gitlab_text.label(name)
    except ValueError:
        raise HostError(integrations.GITLAB_BAD_LABEL) from None


def _labels(names: Sequence[str]) -> gitlab_text.Safe:
    for name in names:
        _label(name)
    return gitlab_text.labels(names)


class GitLabTracker(gitlab_repo.GitLabRepo):
    """`tracker.Tracker` for a GitLab pair. It is bound to one repository, so the `repo` of each method is ignored. It
    checks `origin`, the connection and what it was handed before it reads a token."""

    finding_format: FindingFormat = "markdown"
    ref_prefix: Literal["#", "AB#"] = "#"

    def _issues(self, *more: str) -> list[str]:
        return ["projects", self._project(), "issues", *more]

    def _issue_url(self, number: int) -> str:
        return f"{self._web_path(self._where()[0])}/-/issues/{number}"

    # ------------------------------------------------------------------ reads

    def _get_issue(self, number: int) -> object:
        with self._session() as (conn, token):
            return gitlab_http.get(conn, token, self._issues(str(number)))

    def _open_issue(self, number: str) -> tuple[int, dict, dict]:
        """`(number, reply, fields)` of an issue that everyone who sees the project may see."""
        self._where()
        asked = _issue_number(number)
        try:
            reply = self._get_issue(asked)
        except gitlab_http.GitLabError as exc:
            if exc.kind != "not_found":
                raise
            raise HostError(integrations.GITLAB_ISSUE_NOT_FOUND.format(number=asked)) from None
        if not isinstance(reply, dict):
            raise gitlab_repo._refused()
        if not gitlab_issues.is_open_to_all(reply):
            raise HostError(integrations.GITLAB_CONFIDENTIAL.format(number=asked))
        fields = gitlab_issues.issue(reply, asked, self._web_path(self._where()[0]))
        if fields is None:
            raise gitlab_repo._refused()
        return asked, reply, fields

    def issue(self, repo: Path, number: str) -> dict:
        return self._open_issue(number)[2]

    def issue_state(self, repo: Path, number: str) -> Any:
        self._where()
        asked = _issue_number(number)
        word = gitlab_issues.state(self._get_issue(asked), asked)
        if word is None:
            raise gitlab_repo._refused()
        return {"state": word}

    def issue_status_facts(self, repo: Path, number: str) -> tuple[Any, bool]:
        """`blockedBy` is None when the issue was read and its links weren't."""
        asked, reply, fields = self._open_issue(number)
        word = gitlab_issues.state(reply, asked)
        try:
            blocked = self._blockers(number)["blockedBy"]
        except HostError:
            blocked = None
        return {"state": word, "labels": fields["labels"], "blockedBy": blocked}, False

    def _blockers(self, number: str) -> dict[str, dict]:
        """Both blocker lists of one issue, from its links."""
        asked = _issue_number(number)
        with self._session() as (conn, token):
            links = gitlab_http.pages(conn, token, self._issues(str(asked), "links"))
            lists = gitlab_issues.blockers(links, conn.hostname)
        if lists is None:
            raise gitlab_repo._refused()
        return lists

    def read_blockers(self, numbers: Sequence[str], *, seconds: float = 30) -> dict[str, dict]:
        """The blocker lists of each card, in the order given; both are None for a card whose own read failed. A round
        ends after `seconds`, or at an error that is not one card's: the cards it didn't reach are left out. It never
        raises a `HostError`."""
        found: dict[str, dict] = {}
        started = time.monotonic()
        try:
            self._where()
            for number in numbers:
                if time.monotonic() - started >= seconds:
                    break
                try:
                    found[number] = self._blockers(number)
                except gitlab_http.GitLabError as exc:
                    if exc.kind not in ("not_found", "refused"):
                        break
                    found[number] = dict(_UNKNOWN)
        except HostError:  # no `origin`, connection or token
            pass
        return found

    def open_issues(self, repo: Path, label: str | None, limit: int) -> tuple[Any, bool]:
        self._where()
        query = {"state": "opened", "issue_type": "issue", "confidential": "false", "order_by": "created_at",
                 "sort": "desc", "per_page": str(min(limit, _CARDS_MAX))}
        if label is not None:
            query["labels"] = _label(label)
        with self._session() as (conn, token):
            reply = gitlab_http.get(conn, token, self._issues(), query=query)
        rows = gitlab_issues.card_rows(reply, label, self._web_path(self._where()[0]))
        if rows is None:
            raise gitlab_repo._refused()
        return rows, False

    # ------------------------------------------------------------------ labels and comments

    def add_label(self, repo: Path, number: str, label: str) -> None:
        self._relabel(number, "add_labels", label)

    def remove_label(self, repo: Path, number: str, label: str) -> None:
        self._relabel(number, "remove_labels", label)

    def _relabel(self, number: str, field: str, label: str) -> None:
        self._where()
        sent = {field: _label(label)}
        asked = _issue_number(number)
        with self._session() as (conn, token):
            gitlab_http.send(conn, token, "PUT", self._issues(str(asked)), sent)

    def create_label(self, repo: Path, label: str, description: str | None = None) -> None:
        """A label that is there already counts as created."""
        self._where()
        sent = {"name": _label(label), "color": gitlab_text.safe(_LABEL_COLOUR)}
        if description:
            sent["description"] = gitlab_text.safe(description)
        with self._session() as (conn, token):
            try:
                gitlab_http.send(conn, token, "POST", ["projects", self._project(), "labels"], sent)
            except gitlab_http.GitLabError as exc:
                if exc.status != 409:
                    raise

    def comment(self, repo: Path, number: str, body_file: Path) -> None:
        """Sent once: after `network` or `server` nobody knows whether GitLab took it."""
        self._where()
        asked = _issue_number(number)
        body = gitlab_text.safe(gitlab_repo._read_body(body_file))
        with self._session() as (conn, token):
            gitlab_http.send(conn, token, "POST", self._issues(str(asked), "notes"), {"body": body})

    # ------------------------------------------------------------------ the merge request and findings

    def link_pr(self, repo: Path, number: str, url: str) -> str:
        """`keyword` when GitLab lists the issue among those the merge closes, else `mention`. It only reads."""
        iid = self._iid(url)
        asked = _issue_number(number)
        with self._session() as (conn, token):
            for pause in (*_PREPARE_PAUSES, None):
                mr = self._read(conn, token, iid)
                prepared = mr.get("prepared_at")
                if isinstance(prepared, str) and prepared:
                    break
                if pause is None:
                    raise HostError(integrations.GITLAB_MR_PREPARING)
                time.sleep(pause)
            project_id = gitlab_repo._positive(mr.get("project_id"))
            if project_id is None:
                raise gitlab_repo._refused()
            entries = gitlab_http.pages(conn, token, self._mrs(str(iid), "closes_issues"))
        return "keyword" if gitlab_issues.closes(entries, asked, project_id) else "mention"

    def file_finding(self, repo: Path, filing: Filing) -> Filed:
        """The issue is created once. A link to the run's issue that fails leaves it filed."""
        self._where()
        sent = {"title": gitlab_text.title(filing.title, draft=False),
                "description": gitlab_text.safe(gitlab_repo._read_body(filing.body_file))}
        if filing.labels:
            sent["labels"] = _labels(filing.labels)
        with self._session() as (conn, token):
            reply = gitlab_http.send(conn, token, "POST", self._issues(), sent)
        number = gitlab_repo._positive(reply.get("iid")) if isinstance(reply, dict) else None
        if number is None:
            raise gitlab_repo._refused()
        url = self._issue_url(number)
        if not filing.parent:
            return Filed(number, url, "none")
        try:
            self._relate(number, filing.parent)
        except HostError as exc:
            return Filed(number, url, "failed", str(exc))
        return Filed(number, url, "related")

    def _relate(self, number: int, parent: str) -> None:
        """A `relates_to` link from issue `number` to issue `parent` of this project."""
        link = {"target_project_id": gitlab_text.safe(self._project()), "target_issue_iid": _issue_number(parent),
                "link_type": gitlab_text.safe("relates_to")}
        with self._session() as (conn, token):
            gitlab_http.send(conn, token, "POST", self._issues(str(number), "links"), link)

    def closing_line(self, number: str, epic: bool) -> str:
        return f"{'Related to' if epic else 'Closes'} #{number.lstrip('0')}"


def tracker_for(repo: Path, cfg: Config) -> GitLabTracker:
    """The tracker of `repo`. It reads nothing: no file, no `origin`, no token."""
    return GitLabTracker(repo, cfg)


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
