"""The one HTTPS client for Azure DevOps' REST API (issue-156, slice A2; proposal section 6 and C5).

An actor module, imported only when Azure is on. Everything a hostile reply or a hostile project name could do is
closed here: the origin is fixed, each path segment is one quoted segment, a redirect is never followed (so the
`Authorization` header goes nowhere else), TLS is verified, a reply is capped and depth-limited, and no `AdoError`
holds a token, a header or any part of a reply: its text is one fixed message per kind.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import re
import ssl
import time
import urllib.error
import urllib.request
from typing import Mapping, Sequence
from urllib.parse import quote, urlencode

from agentflow.forge import HostError
from agentflow.integrations import AZ_CLI, Connection

TIMEOUT_S = 30
REPLY_MAX = 8 * 1024 * 1024
DEPTH_MAX = 64
PAGES_MAX = 10
API_VERSION = "7.1"
COMMENTS_API_VERSION = "7.1-preview.4"  # the work item comments API (issue-160, C9)
CONNECTION_DATA_API_VERSION = "7.1-preview.1"  # connectionData is preview only: plain 7.1 is a 400 (issue-186)
API_VERSIONS = (API_VERSION, COMMENTS_API_VERSION, CONNECTION_DATA_API_VERSION)
RETRY_AFTER_MAX_S = 60
ERROR_BODY_MAX = 64 * 1024  # an error reply is read only to look for a policy, never returned
CONTINUATION_MAX = 4096

# Microsoft Learn, "Manage personal access tokens using policies"
# (https://learn.microsoft.com/en-us/azure/devops/organizations/accounts/manage-pats-with-policies-for-administrators):
# the organization and tenant policies that refuse a PAT. The page names each policy but quotes no `typeKey` or
# error text, so each pattern matches the policy's name, spelled with spaces or run together as in a `typeKey`
# (`[\s_-]*`), in a 401/403 reply's JSON `typeKey` or `message` (never the raw body). One pattern per refusal.
_PAT = r"(?:personal[\s_-]*access[\s_-]*tokens?|pats?)"
POLICY_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(text, re.IGNORECASE | re.ASCII)
    for text in (
        rf"global[\s_-]*{_PAT}",  # Restrict creation of global PATs
        rf"full[\s_-]*scoped[\s_-]*{_PAT}",  # Restrict creation of full-scoped PATs
        rf"(?:maximum|max)[\s_-]*(?:{_PAT}[\s_-]*)?(?:lifespan|lifetime)",  # Set maximum lifespan for new PATs
        rf"leaked[\s_-]*(?:{_PAT}|tokens?)",  # Revoke leaked PATs automatically
        rf"restrict[\s_-]*{_PAT}[\s_-]*creation",  # Restrict personal access token creation (organization)
    )
)

KINDS = ("auth", "policy", "not_found", "conflict", "throttled", "server", "network", "refused")
MESSAGES: dict[str, str] = {
    "auth": "Azure DevOps refused the token: it may be expired, revoked, for another organization or missing a scope.",
    "policy": "An Azure DevOps organization or tenant policy refused the token.",
    "not_found": "Azure DevOps has no such resource, or the token cannot see it.",
    "conflict": "Azure DevOps refused the change because the resource has changed or is in conflict.",
    "throttled": "Azure DevOps is throttling requests.",
    "server": "Azure DevOps reported a server error.",
    "network": "Azure DevOps could not be reached.",
    "refused": "Azure DevOps sent a reply agentflow refuses to use.",
}

_SEAM = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/")
_RETRY_AFTER = re.compile(r"[0-9]{1,6}")
_ORIGINS = (re.compile(r"https://dev\.azure\.com"), re.compile(r"https://[a-z0-9][a-z0-9-]{0,49}\.visualstudio\.com"))
_METHODS = ("GET", "POST", "PATCH", "DELETE")
_REDACTED = "[redacted]"


class AdoError(HostError):
    """A call to Azure DevOps failed. `kind` is one of `KINDS`, `status` the HTTP status (None for `network` and
    `refused`), `message` the fixed text of the kind, plus Retry-After's wait (whole seconds) for `throttled`."""

    def __init__(self, kind: str, status: int | None = None, wait: int | None = None) -> None:
        message = MESSAGES[kind]
        if kind == "throttled" and wait is not None:
            message = f"{message} Retry after {wait} seconds."
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.message = message


def _seam_port() -> str | None:
    """The port of `AGENTFLOW_ADO_BASE` when the test seam is on and the value is exactly `http://127.0.0.1:<port>/`."""
    if os.environ.get("AGENTFLOW_TESTING") != "1":
        return None
    found = _SEAM.fullmatch(os.environ.get("AGENTFLOW_ADO_BASE", ""))
    if found is None or int(found.group(1)) > 65535:
        return None
    return found.group(1)


def seam_ignored() -> bool:
    """True when `AGENTFLOW_ADO_BASE` is set and the rules of the seam ignore it."""
    return bool(os.environ.get("AGENTFLOW_ADO_BASE")) and _seam_port() is None


def base_url(conn: Connection) -> str:
    """`https://dev.azure.com/<org>/`, `https://<org>.visualstudio.com/`, or with the seam
    `http://127.0.0.1:<port>/<org>/`; always ends with `/`."""
    org = quote(conn.org, safe="")
    port = _seam_port()
    if port is not None:
        return f"http://127.0.0.1:{port}/{org}/"
    if not any(pattern.fullmatch(conn.origin) for pattern in _ORIGINS):
        raise AdoError("refused")
    return conn.origin + ("/" + org if conn.origin == "https://dev.azure.com" else "") + "/"


def _segment(text: object) -> str:
    """One path segment: quoted whole, so `/`, `?`, `#`, `%` and a space can never start another part of the URL."""
    if not isinstance(text, str) or not text:
        raise ValueError("a path segment must be a non-empty string")
    return quote(text, safe="").replace(".", "%2E") if text in (".", "..") else quote(text, safe="")


def _url(
    conn: Connection, path: Sequence[str], query: Mapping[str, str] | None, project: bool, api_version: str = API_VERSION
) -> str:
    if isinstance(path, str):
        raise ValueError("path is a list of segments")
    parts = [_segment(item) for item in path]
    head = base_url(conn)
    if project and conn.project:
        head += _segment(conn.project) + "/"
    items = [("api-version", api_version)] + [(key, value) for key, value in (query or {}).items() if key != "api-version"]
    return head + "_apis/" + "/".join(parts) + "?" + urlencode(items, quote_via=quote)


class _Refuse(urllib.request.HTTPRedirectHandler):
    """A redirect is never followed: the `Authorization` header must not go to another place."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise AdoError("refused")


def _opener() -> urllib.request.OpenerDirector:
    handlers: list[urllib.request.BaseHandler] = [_Refuse(), urllib.request.HTTPSHandler(context=ssl.create_default_context())]
    if _seam_port() is not None:
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


def _forms(token: str) -> list[str]:
    """What must never appear in a reply's text: the token and its base64 forms (alone, and as in the header)."""
    forms = [token]
    for secret in (token, f":{token}"):
        forms.append(base64.b64encode(secret.encode()).decode("ascii").rstrip("="))
    return [form for form in forms if form]


def redact(text: str, token: str) -> str:
    """`text` with the token and its base64 forms replaced by `[redacted]`."""
    for form in _forms(token):
        text = text.replace(form, _REDACTED)
    return text


_redact = redact  # A2's name


def _depth_ok(data: object) -> bool:
    stack = [(data, 1)]
    while stack:
        item, depth = stack.pop()
        if isinstance(item, (dict, list)):
            if depth > DEPTH_MAX:
                return False
            stack.extend((child, depth + 1) for child in (item.values() if isinstance(item, dict) else item))
    return True


def _json(body: bytes, token: str) -> tuple[bool, object]:
    """(ok, data) from a reply body: an empty one is (True, None); anything else that is not valid UTF-8 JSON within
    the depth guard is (False, None). The token is redacted from the text before it is parsed."""
    if not body.strip():
        return True, None
    data: object = None
    ok = False
    try:
        data = json.loads(_redact(body.decode("utf-8"), token))
        ok = True
    except (ValueError, RecursionError):  # UnicodeDecodeError is a ValueError
        pass
    if not ok or not _depth_ok(data):
        return False, None
    return True, data


def _policy(body: bytes, token: str) -> bool:
    ok, data = _json(body, token)
    if not ok or not isinstance(data, dict):
        return False
    texts = [data.get(name) for name in ("typeKey", "message")]
    return any(isinstance(text, str) and pattern.search(text) for text in texts for pattern in POLICY_PATTERNS)


def _wait(headers: http.client.HTTPMessage) -> int | None:
    """Retry-After as whole seconds, 0 to 60 (more is 60), or None: a date, a negative or any text is not retried."""
    value = (headers.get("Retry-After") or "").strip()
    if _RETRY_AFTER.fullmatch(value) is None:
        return None
    return min(int(value), RETRY_AFTER_MAX_S)


def _exchange(request: urllib.request.Request, cap: int) -> tuple[int, http.client.HTTPMessage, bytes]:
    """One round trip: (status, headers, body up to `cap` bytes plus one). Every fault is raised from outside the
    `except` that caught it, so no `AdoError` carries a chained exception that holds a header or a body."""
    fault: str | None = None
    reply = None
    try:
        reply = _opener().open(request, timeout=TIMEOUT_S)
    except urllib.error.HTTPError as exc:
        reply = exc
    except AdoError:
        raise
    except (OSError, http.client.HTTPException, ValueError):  # URLError, TLS and timeouts are OSErrors
        fault = "network"
    if reply is None:
        raise AdoError(fault or "network")
    status, headers, body = 0, None, b""
    try:
        with reply:
            status, headers, body = reply.status, reply.headers, reply.read(cap + 1)
    except (OSError, http.client.HTTPException):
        fault = "network"
    if fault or headers is None:
        raise AdoError("network")
    return status, headers, body


def _call(
    conn: Connection,
    token: str,
    method: str,
    path: Sequence[str],
    query: Mapping[str, str] | None,
    body: object | None,
    project: bool,
    limit: int,
    patch: bool = False,
    api_version: str | None = None,
) -> tuple[object, http.client.HTTPMessage]:
    if method not in _METHODS:
        raise ValueError(f"unsupported method {method!r}")
    if body is not None and method not in ("POST", "PATCH"):
        raise ValueError("only POST and PATCH carry a body")
    if patch and not (method in ("PATCH", "POST") and isinstance(body, list)):  # a POST creates a work item
        raise ValueError("a JSON Patch is a PATCH or a POST with a list body")
    if api_version is not None and api_version not in API_VERSIONS:
        raise ValueError(f"unsupported api-version {api_version!r}")
    url = _url(conn, path, query, project, api_version or API_VERSION)
    data = None
    if body is not None:
        try:
            data = json.dumps(body).encode("utf-8")
        except (TypeError, ValueError, RecursionError):
            raise ValueError("the body is not JSON data") from None
    if conn.token == AZ_CLI:
        authorization = f"Bearer {token}"
    else:
        authorization = "Basic " + base64.b64encode(f":{token}".encode()).decode("ascii")
    headers = {"Authorization": authorization, "Accept": "application/json", "User-Agent": "agentflow"}
    if data is not None:
        headers["Content-Type"] = "application/json-patch+json" if patch else "application/json"
    for attempt in range(2):
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        status, reply_headers, raw = _exchange(request, limit)
        if 200 <= status < 300:
            if len(raw) > limit:
                raise AdoError("refused")
            ok, parsed = _json(raw, token)
            if not ok:
                raise AdoError("refused")
            return parsed, reply_headers
        if status == 429:
            wait = _wait(reply_headers)
            if wait is None or attempt == 1:
                raise AdoError("throttled", status, wait)
            time.sleep(wait)
            continue
        error = _status_error(status, raw[:ERROR_BODY_MAX], token)
        if error.kind in ("auth", "policy") and conn.token == AZ_CLI:
            from agentflow import ado_auth  # here: only an az_cli failure needs the kept token

            ado_auth.drop_cached(conn, token)  # the next call asks `az` again; this one is never retried
        raise error
    raise AdoError("throttled", 429)  # unreachable: the second attempt always returns or raises


def _status_error(status: int, body: bytes, token: str) -> AdoError:
    if status in (401, 403):
        return AdoError("policy" if _policy(body, token) else "auth", status)
    if status == 404:
        return AdoError("not_found", status)
    if status in (409, 412):
        return AdoError("conflict", status)
    if status >= 500:
        return AdoError("server", status)
    return AdoError("refused", None if status < 400 else status)  # a 3xx, or any other 4xx, is refused


def request(
    conn: Connection,
    token: str,
    method: str,
    path: Sequence[str],
    *,
    query: Mapping[str, str] | None = None,
    body: object | None = None,
    project: bool = True,
    limit: int = REPLY_MAX,
    patch: bool = False,
    api_version: str | None = None,
) -> object:
    """One call: the parsed JSON reply, or None for an empty 2xx. `body` (POST and PATCH only) is sent as JSON, or
    with `patch=True` (a PATCH, or a POST that creates a work item, with a list body) as a JSON Patch. `api_version` is
    one of `API_VERSIONS` (None is `API_VERSION`). Raises `AdoError`; a call that is wrong in itself (a bad method, a
    body on a GET, a patch that is not a PATCH or POST with a list, an api-version outside `API_VERSIONS`) raises
    `ValueError` first."""
    return _call(conn, token, method, path, query, body, project, limit, patch, api_version)[0]


def pages(
    conn: Connection,
    token: str,
    path: Sequence[str],
    *,
    query: Mapping[str, str] | None = None,
    project: bool = True,
) -> list[object]:
    """The `value` lists of at most `PAGES_MAX` pages, joined. A page that is not an object with a list `value`, or a
    continuation past the last page allowed, is `AdoError("refused")`."""
    values: list[object] = []
    asked = dict(query or {})
    for _ in range(PAGES_MAX):
        page, headers = _call(conn, token, "GET", path, asked, None, project, REPLY_MAX)
        if not isinstance(page, dict) or not isinstance(page.get("value"), list):
            raise AdoError("refused")
        values.extend(page["value"])
        more = headers.get("x-ms-continuationtoken")
        if not more:
            return values
        if len(more) > CONTINUATION_MAX:
            raise AdoError("refused")
        asked["continuationToken"] = more
    raise AdoError("refused")
