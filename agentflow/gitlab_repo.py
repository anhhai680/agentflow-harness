"""What the GitLab forge and tracker share: `origin`, the connection, the token and the reads of one merge request
(issue-283, C7). Only `forge_gitlab` and `tracker_gitlab` import it, so the exact-host rules exist once.

`GitLabRepo` does nothing at construction. `origin` and the connection are resolved once, on first use, and the token is
a local of each call. A merge request URL is untrusted input: it is checked against the repository's own `origin` before
any token read or request. This module runs no process, and every text of its errors is fixed.
"""

from __future__ import annotations

import contextlib
import re
import urllib.parse
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

from agentflow import gitlab_auth, gitlab_http, integrations, integrations_run, layers
from agentflow.forge import GITLAB, HostError, Remote

if TYPE_CHECKING:
    from agentflow.config import Config
    from agentflow.integrations_gitlab import GitLabConnection

NOT_GITLAB_ORIGIN = "origin is not a GitLab remote of this repository's host, so agentflow will not call GitLab for it."
OTHER_PROJECT_URL = "That merge request URL is not one of this repository's, so agentflow will not use it."
BODY_UNREADABLE = "The merge request description file could not be read."

_IID = r"[1-9][0-9]{0,18}"
_ID_MAX = 10**19
_TAIL = re.compile(rf"/-/merge_requests/(?P<id>{_IID})\Z")
_NOTHING = re.compile(r"(?!)")  # the URL pattern of a repository whose `origin` is not on this GitLab


def _refused() -> gitlab_http.GitLabError:
    return gitlab_http.GitLabError("refused")


def _positive(value: object) -> int | None:
    """`value` when it is a positive integer and no boolean, else None."""
    if not isinstance(value, int) or isinstance(value, bool) or not 0 < value < _ID_MAX:
        return None
    return value


def _read_body(body_file: Path) -> str:
    try:
        return Path(body_file).read_text(encoding="utf-8")
    except (OSError, ValueError):
        raise HostError(BODY_UNREADABLE) from None


class GitLabRepo:
    def __init__(self, repo: Path, cfg: Config) -> None:
        self.name: str = cfg.hosts.forge  # `gitlab` or `gitlab_enterprise`
        self._repo = repo
        self._cfg = cfg
        self._resolved: tuple[Remote, GitLabConnection] | None = None

    # ------------------------------------------------------------------ resolution

    def _remote(self) -> Remote:
        """`origin`'s remote on this pair's kind of host, else `NOT_GITLAB_ORIGIN`. It reads no token, and the user file
        only to know the self-managed hosts, so a `gitlab.com` origin needs no user file. Once `_where` has resolved it,
        it is that one."""
        if self._resolved is not None:
            return self._resolved[0]
        url = integrations_run._origin_url(self._repo)
        remote = Remote.parse(url)
        if remote is None or remote.host != GITLAB:
            try:
                remote = Remote.parse(url, integrations_run.enterprise_hosts(), integrations_run.gitlab_hosts())
            except layers.LayerError as exc:
                raise HostError(str(exc)) from None
        if remote is None or remote.host != self.name:
            raise HostError(NOT_GITLAB_ORIGIN)
        return remote

    def _where(self) -> tuple[Remote, GitLabConnection]:
        """`origin`'s remote and the user's connection for it, resolved once per object."""
        if self._resolved is None:
            remote = self._remote()
            try:
                conn = integrations_run.gitlab_connection_for(self._repo, self._cfg)
            except layers.LayerError as exc:
                raise HostError(str(exc)) from None
            if conn is None:
                raise HostError(integrations.NO_GITLAB_CONNECTION_LINE[self.name])
            self._resolved = (remote, conn)
        return self._resolved

    @contextlib.contextmanager
    def _session(self) -> Iterator[tuple[GitLabConnection, str]]:
        """The connection and its token, for one method. A refused token leaves the cache, so the next call reads it."""
        conn = self._where()[1]
        token = gitlab_auth.token(conn)
        try:
            yield conn, token
        except gitlab_http.GitLabError as exc:
            if exc.kind == "auth":
                gitlab_auth.drop_cached(conn)
            raise

    def _project(self) -> str:
        """`origin`'s whole project path, which the client quotes as one segment."""
        remote = self._where()[0]
        return f"{remote.owner}/{remote.name}"

    def _mrs(self, *more: str) -> list[str]:
        return ["projects", self._project(), "merge_requests", *more]

    @staticmethod
    def _web_path(remote: Remote) -> str:
        parts = [*remote.owner.split("/"), remote.name]
        return f"https://{remote.hostname}/{'/'.join(urllib.parse.quote(part, safe='') for part in parts)}"

    def _iid(self, url: str) -> int:
        """The `iid` of `url`, which must be one of this repository's merge requests (else `OTHER_PROJECT_URL`)."""
        self._where()
        match = self.pr_url_pattern().fullmatch(url) if isinstance(url, str) else None
        if match is None:
            raise HostError(OTHER_PROJECT_URL)
        return int(match["iid"])

    # ------------------------------------------------------------------ reads

    def _read(self, conn: GitLabConnection, token: str, iid: int) -> dict:
        reply = gitlab_http.get(conn, token, self._mrs(str(iid)))
        if not isinstance(reply, dict) or _positive(reply.get("iid")) != iid:
            raise _refused()
        return reply

    # ------------------------------------------------------------------ links

    def pr_url_pattern(self) -> re.Pattern[str]:
        """This repository's own merge request URLs, letter case ignored; it matches nothing when `origin` is not on this
        GitLab. Never raises and reads no token."""
        try:
            remote = self._remote()
        except HostError:
            return _NOTHING
        prefix = re.escape(f"{self._web_path(remote)}/-/merge_requests/")
        return re.compile(f"{prefix}(?P<iid>{_IID})", re.IGNORECASE | re.ASCII)  # ASCII: no look-alike letters
