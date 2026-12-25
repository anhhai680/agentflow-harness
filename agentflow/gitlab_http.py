"""The one HTTPS client for GitLab's REST API (issue-279, C6 and Design §7; issue-280, C2).

An actor module, imported only when a GitLab switch is on. It is `ado_http.py`'s counterpart: the origin is built from a
hostname that is checked again here, each path segment is one quoted segment, a redirect is never followed (so the
`PRIVATE-TOKEN` header goes nowhere else), TLS is verified, a reply is capped and depth-limited, and no `GitLabError`
holds a token, a header or any part of a reply: its text is one fixed message per kind. `send` is the only function that
writes, and the only free text it takes is `gitlab_text.Safe`.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import time
import urllib.request
from typing import TYPE_CHECKING, Callable, Literal, Mapping, Sequence, TypeVar
from urllib.parse import quote, urlencode

from agentflow import gitlab_text, host_http, integrations_gitlab
from agentflow.forge import HostError

if TYPE_CHECKING:
    from agentflow.integrations_gitlab import GitLabConnection

KINDS = ("auth", "scope", "forbidden", "not_found", "conflict", "throttled", "server", "network", "tls", "moved",
         "refused")
MESSAGES: dict[str, str] = {
    "auth": "GitLab refused the token: it may be expired, revoked or for another host.",
    "scope": "The GitLab token is missing a scope that this call needs.",
    "forbidden": "GitLab doesn't let this token do that: its role may be too low.",
    "not_found": "GitLab has no such resource, or the token cannot see it.",
    "conflict": "GitLab refused the change because the resource has changed or is in conflict.",
    "throttled": "GitLab is throttling requests.",
    "server": "GitLab reported a server error.",
    "network": "GitLab could not be reached.",
    "tls": "GitLab's certificate isn't trusted on this machine, or is for another name.",
    "moved": "GitLab says this project has moved; update the repository's `origin`.",
    "refused": "GitLab sent a reply agentflow refuses to use.",
}
REPLY_MAX = 8 * 1024 * 1024
PAGES_MAX = 10
PER_PAGE = 100
PLAIN_FIELDS = ("source_branch", "target_branch")  # the only fields `send` takes a plain `str` for: they name branches
ERROR_BODY_MAX = host_http.ERROR_BODY_MAX  # an error reply is read only to look for a missing scope, never returned
TRACE_READ_MAX = 64 * 1024 * 1024  # as much of a job's log as is read
TRACE_KEEP = 1024 * 1024  # and as much of its end as is kept: the failure is there
TRACE_SECONDS = 120  # for the whole read; `host_http.TIMEOUT_S` covers only one wait

_Trip = TypeVar("_Trip", bound=tuple)
_SEAM = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/")
_NEXT_PAGE = re.compile(r"[0-9]{1,9}")
_REDIRECTS = (301, 302, 303, 307, 308)


class GitLabError(HostError):
    """A call to GitLab failed. `kind` is one of `KINDS`, `status` the HTTP status of a 4xx or 5xx reply (else None),
    `message` the fixed text of the kind, plus Retry-After's wait (whole seconds) for `throttled`."""

    def __init__(self, kind: str, status: int | None = None, wait: int | None = None) -> None:
        message = MESSAGES[kind]
        if kind == "throttled" and wait is not None:
            message = f"{message} Retry after {wait} seconds."
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.message = message


def redact(text: str, token: str) -> str:
    """`text` with the token replaced by `[redacted]`."""
    return host_http.redact(text, [token])


def _seam_port() -> str | None:
    """The port of `AGENTFLOW_GITLAB_BASE` when the test seam is on and the value is exactly `http://127.0.0.1:<port>/`."""
    if os.environ.get("AGENTFLOW_TESTING") != "1":
        return None
    found = _SEAM.fullmatch(os.environ.get("AGENTFLOW_GITLAB_BASE", ""))
    if found is None or int(found.group(1)) > 65535:
        return None
    return found.group(1)


def _host_ok(conn: GitLabConnection) -> bool:
    """True when the hostname is one a token may go to: `gitlab.com`, or for a self-managed connection a plain DNS name
    that isn't gitlab.com's."""
    if conn.kind == "gitlab":
        return conn.hostname == integrations_gitlab.GITLAB_COM
    return conn.kind == "gitlab_enterprise" and not integrations_gitlab._hostname_problem(conn.hostname)


def _segments(path: Sequence[str]) -> list[str]:
    if isinstance(path, str) or not path:
        raise ValueError("path is a non-empty list of segments")
    return [host_http.segment(item) for item in path]


def _status_error(status: int, body: bytes, token: str, project: bool) -> GitLabError:
    if status == 401:
        return GitLabError("auth", status)
    if status == 403:
        ok, data = host_http.parse_json(body, [token])
        scope = ok and isinstance(data, dict) and data.get("error") == "insufficient_scope"
        return GitLabError("scope" if scope else "forbidden", status)
    if status == 404:
        return GitLabError("not_found", status)
    if status in (409, 412):
        return GitLabError("conflict", status)
    if status >= 500:
        return GitLabError("server", status)
    if status >= 400:
        return GitLabError("refused", status)
    # a redirect that came back as a status had no usable `Location`; it says the same as a followed one
    return GitLabError("moved" if project and status in _REDIRECTS else "refused")


def _answer(
    conn: GitLabConnection,
    token: str,
    path: Sequence[str],
    query: Mapping[str, str] | None,
    trip: Callable[[urllib.request.Request, host_http.Fail, bool], _Trip],
    *,
    method: str = "GET",
    data: bytes | None = None,
) -> _Trip:
    """The checks, the request and the 429 loop that every call shares. `trip(request, fail, direct)` is one round trip
    of `host_http`, whose result starts with (status, headers, body); the result of a 2xx reply is returned whole."""
    parts = _segments(path)
    if not _host_ok(conn):
        raise GitLabError("refused")
    port = _seam_port()
    origin = f"https://{conn.hostname}" if port is None else f"http://127.0.0.1:{port}"
    url = f"{origin}/api/v4/{'/'.join(parts)}"
    if query:
        url += "?" + urlencode(query, quote_via=quote)
    project = path[0] == "projects"

    def fail(kind: str) -> GitLabError:
        return GitLabError("moved" if kind == "refused" and project else kind)  # "refused" is a followed redirect

    headers = {"PRIVATE-TOKEN": token, "Accept": "application/json", "User-Agent": "agentflow"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    for attempt in range(2):
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        answer = trip(request, fail, port is not None)
        status, reply_headers, raw = answer[:3]
        if 200 <= status < 300:
            return answer
        if status != 429:
            raise _status_error(status, raw[:ERROR_BODY_MAX], token, project)
        wait = host_http.retry_after(reply_headers)
        if wait is None or attempt == 1:
            raise GitLabError("throttled", status, wait)
        time.sleep(wait)
    raise GitLabError("throttled", 429)  # unreachable: the second attempt always returns or raises


def _call(
    conn: GitLabConnection,
    token: str,
    path: Sequence[str],
    query: Mapping[str, str] | None,
    limit: int,
    *,
    method: str = "GET",
    data: bytes | None = None,
) -> tuple[object, http.client.HTTPMessage]:
    def trip(request: urllib.request.Request, fail: host_http.Fail, direct: bool):
        return host_http.exchange(request, limit, fail, direct=direct)

    _, reply_headers, raw = _answer(conn, token, path, query, trip, method=method, data=data)
    if len(raw) > limit:
        raise GitLabError("refused")
    ok, parsed = host_http.parse_json(raw, [token])
    if not ok:
        raise GitLabError("refused")
    return parsed, reply_headers


def _log_end(raw: bytes, token: str, cut_front: bool, cut_back: bool) -> str:
    """`raw`, a part of a log, as its last `TRACE_KEEP` bytes of text without the token. Where `raw` was cut from the
    log, a part of the token may be left at that edge: the longest one found there goes too."""
    secret = token.encode("utf-8")
    if secret:
        raw = raw.replace(secret, b"[redacted]")
    lengths = range(len(secret) - 1, 0, -1)
    if cut_front:
        raw = raw[next((n for n in lengths if raw.startswith(secret[-n:])), 0):]
    if cut_back:
        raw = raw[: len(raw) - next((n for n in lengths if raw.endswith(secret[:n])), 0)]
    return raw[-TRACE_KEEP:].decode("utf-8", errors="replace")


def trace(conn: GitLabConnection, token: str, path: Sequence[str]) -> tuple[str, bool]:
    """One `GET /api/v4/<path>` of a job's log, which is plain text: (its last `TRACE_KEEP` bytes, whether its end was
    reached). It reads at most `TRACE_READ_MAX` bytes for at most `TRACE_SECONDS`, and neither limit is an error. The
    path rules, the host check, the retry of a 429 and the errors are `get`'s; a redirect is never followed."""
    keep = TRACE_KEEP + len(token.encode("utf-8"))  # room to see a token that lies across the final cut

    def trip(request: urllib.request.Request, fail: host_http.Fail, direct: bool):
        return host_http.exchange_end(request, keep, TRACE_READ_MAX, TRACE_SECONDS, fail, direct=direct)

    _, _, raw, ended = _answer(conn, token, path, None, trip)
    return _log_end(raw, token, len(raw) >= keep, not ended), ended


def get(
    conn: GitLabConnection,
    token: str,
    path: Sequence[str],
    *,
    query: Mapping[str, str] | None = None,
    limit: int = REPLY_MAX,
) -> object:
    """One `GET /api/v4/<path>`: the parsed JSON reply, or None for an empty 2xx. Each segment of `path` is quoted
    whole. Raises `GitLabError`; a bare string or an empty segment is a `ValueError`, raised before any request."""
    return _call(conn, token, path, query, limit)[0]


def send(
    conn: GitLabConnection,
    token: str,
    method: Literal["POST", "PUT"],
    path: Sequence[str],
    body: Mapping[str, object],
) -> object:
    """One `POST` or `PUT` of `body` as JSON: the parsed reply, or None for an empty 2xx, with `get`'s rules. It fails
    closed on text: a value that isn't a `gitlab_text.Safe`, a `bool`, an `int`, or a plain `str` of a key in
    `PLAIN_FIELDS` is a `ValueError` that names the key and never the value, raised before any request; so is another
    method. A write is not safe to repeat: after `network` or `server` nobody knows whether GitLab did it."""
    if method not in ("POST", "PUT"):
        raise ValueError("`send` takes POST or PUT")
    fields = dict(body)
    for key, value in fields.items():
        if type(value) not in (gitlab_text.Safe, bool, int) and not (type(value) is str and key in PLAIN_FIELDS):
            raise ValueError(f"the value of {key!r} is not one that may be sent to GitLab")
    return _call(conn, token, path, None, REPLY_MAX, method=method, data=json.dumps(fields).encode("utf-8"))[0]


def pages(
    conn: GitLabConnection, token: str, path: Sequence[str], *, query: Mapping[str, str] | None = None
) -> list[object]:
    """The lists of at most `PAGES_MAX` pages, joined; the next page is `x-next-page`, and `Link` is never read. A page
    that isn't a list, a next page that isn't a higher number, or an eleventh page is `GitLabError("refused")`, and an
    error on any page raises. It sets `page` and `per_page` itself: a `query` that holds either is a `ValueError`."""
    asked = dict(query or {})
    if "page" in asked or "per_page" in asked:
        raise ValueError("`pages` sets page and per_page itself")
    values: list[object] = []
    number = 1
    for _ in range(PAGES_MAX):
        found, headers = _call(conn, token, path, {**asked, "per_page": str(PER_PAGE), "page": str(number)}, REPLY_MAX)
        if not isinstance(found, list):
            raise GitLabError("refused")
        values.extend(found)
        more = (headers.get("x-next-page") or "").strip(" \t")
        if not more:
            return values
        if _NEXT_PAGE.fullmatch(more) is None or int(more) <= number:
            raise GitLabError("refused")
        number = int(more)
    raise GitLabError("refused")
