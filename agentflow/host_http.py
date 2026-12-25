"""One HTTPS round trip and the checks on its reply, for any code host (issue-278, C2).

A redirect is never followed (so the `Authorization` header goes nowhere else), TLS is verified and a reply is capped
and depth-limited. It names no host: the caller builds the URL from its own fixed origin, says which strings are
secrets, and gets back what its `fail(kind)` returns, raised outside any `except` so that nothing is chained to it.
"""

from __future__ import annotations

import http.client
import json
import re
import ssl
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Iterable, TypeVar
from urllib.parse import quote

from agentflow.forge import HostError

TIMEOUT_S = 30
DEPTH_MAX = 64
RETRY_AFTER_MAX_S = 60
ERROR_BODY_MAX = 64 * 1024  # as much of an error reply as `exchange_end` reads

Fail = Callable[[str], HostError]  # called with "refused" (a followed redirect only), "network" or "tls"

_Read = TypeVar("_Read")
_PIECE = 64 * 1024
_RETRY_AFTER = re.compile(r"[0-9]{1,6}")
_REDACTED = "[redacted]"


def segment(text: object) -> str:
    """One path segment: quoted whole, so `/`, `?`, `#`, `%` and a space can never start another part of the URL."""
    if not isinstance(text, str) or not text:
        raise ValueError("a path segment must be a non-empty string")
    return quote(text, safe="").replace(".", "%2E") if text in (".", "..") else quote(text, safe="")


class _Redirected(Exception):
    """Not an `OSError` or a `ValueError`, so that `exchange` can tell a redirect from a transport fault."""


class _Refuse(urllib.request.HTTPRedirectHandler):
    """A redirect is never followed: the `Authorization` header must not go to another place."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise _Redirected


def _opener(direct: bool) -> urllib.request.OpenerDirector:
    handlers: list[urllib.request.BaseHandler] = [_Refuse(), urllib.request.HTTPSHandler(context=ssl.create_default_context())]
    if direct:
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


def redact(text: str, secrets: Iterable[str]) -> str:
    """`text` with each of `secrets` replaced by `[redacted]`, in the order given; an empty one is skipped. `secrets`
    is a collection of strings, never one string: that would redact its single characters."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, _REDACTED)
    return text


def depth_ok(data: object) -> bool:
    """True when lists and objects in `data` nest at most `DEPTH_MAX` deep."""
    stack = [(data, 1)]
    while stack:
        item, depth = stack.pop()
        if isinstance(item, (dict, list)):
            if depth > DEPTH_MAX:
                return False
            stack.extend((child, depth + 1) for child in (item.values() if isinstance(item, dict) else item))
    return True


def parse_json(body: bytes, secrets: Iterable[str]) -> tuple[bool, object]:
    """(ok, data) from a reply body: an empty one is (True, None); anything else that is not valid UTF-8 JSON within
    the depth guard is (False, None). The secrets are redacted from the text before it is parsed."""
    if not body.strip():
        return True, None
    data: object = None
    ok = False
    try:
        data = json.loads(redact(body.decode("utf-8"), secrets))
        ok = True
    except (ValueError, RecursionError):  # UnicodeDecodeError is a ValueError
        pass
    if not ok or not depth_ok(data):
        return False, None
    return True, data


def retry_after(headers: http.client.HTTPMessage) -> int | None:
    """Retry-After as whole seconds, 0 to 60 (more is 60), or None: a date, a negative or any text is not retried."""
    value = (headers.get("Retry-After") or "").strip()
    if _RETRY_AFTER.fullmatch(value) is None:
        return None
    return min(int(value), RETRY_AFTER_MAX_S)


def _untrusted(exc: BaseException) -> bool:
    """True when the server's certificate was not verified: `urlopen` raises that bare or as a `URLError`'s reason."""
    return any(isinstance(item, ssl.SSLCertVerificationError) for item in (exc, getattr(exc, "reason", None)))


def _round_trip(
    request: urllib.request.Request, fail: Fail, direct: bool, read: Callable[[Any], _Read]
) -> tuple[int, http.client.HTTPMessage, _Read]:
    """The part `exchange` and `exchange_end` share: open, apply `read` to the reply whatever its status, close. A
    fault of either step is what `fail` returns; `read` raises `OSError` for a reply that was cut short."""
    fault: str | None = None
    reply = None
    try:
        reply = _opener(direct).open(request, timeout=TIMEOUT_S)
    except urllib.error.HTTPError as exc:
        reply = exc
    except _Redirected:
        fault = "refused"
    except (OSError, http.client.HTTPException, ValueError) as exc:  # URLError, TLS and timeouts are OSErrors
        fault = "tls" if _untrusted(exc) else "network"
    if reply is None:
        raise fail(fault or "network")
    status, headers, result = 0, None, None
    try:
        with reply:
            status, headers, result = reply.status, reply.headers, read(reply)
    except (OSError, http.client.HTTPException, ValueError):  # ValueError: a chunk size no read accepts
        fault = "network"
    if fault or headers is None:
        raise fail("network")
    return status, headers, result


def exchange(
    request: urllib.request.Request, cap: int, fail: Fail, *, direct: bool = False
) -> tuple[int, http.client.HTTPMessage, bytes]:
    """One round trip: (status, headers, body up to `cap` bytes plus one). `direct` ignores the proxy settings.
    `fail` gets "refused" for a redirect, "tls" for an untrusted certificate and "network" for any other fault. Every
    fault is raised from outside the `except` that caught it, so no error carries a chained exception that holds a
    header or a body."""
    return _round_trip(request, fail, direct, lambda reply: reply.read(cap + 1))


def _read_end(reply: Any, keep: int, read_max: int, deadline: float) -> tuple[bytes, bool]:
    """(the last `keep` bytes of what was read, whether the reply ended by itself). `read1` returns what one wait
    brought, so the clock and the count are looked at between the waits of a slow sender."""
    kept = bytearray()
    total = 0
    while True:
        piece = reply.read1(min(_PIECE, read_max + 1 - total))  # one byte more tells whether there is more
        if not piece:
            if getattr(reply, "length", None):  # `read1`, unlike a chunked read, is silent about a missing rest
                raise OSError("the reply was cut short")
            return bytes(kept), True
        over = total + len(piece) > read_max
        kept += piece[: read_max - total]
        total += len(piece)
        del kept[: max(0, len(kept) - keep)]
        if over or time.monotonic() >= deadline:
            return bytes(kept), False


def exchange_end(
    request: urllib.request.Request, keep: int, read_max: int, seconds: float, fail: Fail, *, direct: bool = False
) -> tuple[int, http.client.HTTPMessage, bytes, bool]:
    """`exchange`'s round trip, keeping the end of the reply: (status, headers, the last `keep` bytes, whether the reply
    ended by itself). Reading stops after `read_max` bytes or `seconds` in all, which is no error. A reply whose status
    isn't 2xx gives its first `ERROR_BODY_MAX` bytes at most, whatever `keep` and `read_max` are."""
    deadline = time.monotonic() + seconds

    def read(reply: Any) -> tuple[bytes, bool]:
        if 200 <= reply.status < 300:
            return _read_end(reply, keep, read_max, deadline)
        return _read_end(reply, ERROR_BODY_MAX, ERROR_BODY_MAX, deadline)

    status, headers, (body, ended) = _round_trip(request, fail, direct, read)
    return status, headers, body, ended
