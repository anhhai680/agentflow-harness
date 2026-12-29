"""No test reaches a real host. `conftest.py` calls `install()`, which adds an audit hook that refuses every
connection, send and name lookup that isn't local: `127.0.0.0/8`, `::1`, `localhost`, an empty host and Unix sockets.
Each refused host is recorded, and `conftest.py` fails the test in teardown, also when the code under test handled the
error. A test can't undo an audit hook. `conftest.py` also sets `GIT_ALLOW_PROTOCOL=file:http`, so git can't use HTTPS
or SSH.

Not covered:
- child processes other than git: an `agentflow` command, `uv`, `node`;
- git over plain `http` to a real host, and a git call whose environment the engine sets itself (`doctor_azure.py` sets
  `GIT_ALLOW_PROTOCOL=https:http`);
- a proxy on loopback, if the developer's environment names one;
- `socket.connect` or `sendto` given a name rather than an address: CPython looks the name up before it raises the
  audit event, so the lookup leaves the machine, and a name that doesn't resolve fails without being recorded. The
  standard library's clients look up through `getaddrinfo`, which is refused first.
"""

from __future__ import annotations

import collections
import ipaddress
import socket
import sys

# The hook sees every audit event of the process, so it looks at these only.
_SENDS = frozenset({"socket.connect", "socket.sendto", "socket.sendmsg"})  # arguments: the socket, then an address
_LOOKUPS = frozenset({"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"})  # the host comes first
_EVENTS = _SENDS | _LOOKUPS

_attempts: collections.deque[str] = collections.deque()
_installed = False


class Blocked(OSError):
    """What a refused connection, send or lookup raises; its text names the host."""


def _is_local(host: str) -> bool:
    if host == "" or host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False  # a name


def _hook(event: str, args: tuple) -> None:
    if event not in _EVENTS:
        return
    if event in _SENDS:
        sock, address = args
        if sock.family not in (socket.AF_INET, socket.AF_INET6):
            return
        if address is None:  # `sendmsg` on a connected socket: its `connect` was checked
            return
        host = address[0]
    else:
        host = args[0]
    if host is None:
        return
    if isinstance(host, (bytes, bytearray)):
        host = host.decode("utf-8", "replace")
    if _is_local(host):
        return
    _attempts.append(host)
    raise Blocked(f"a test may not reach a real host: {host}")


def install() -> None:
    """Add the audit hook; a second call does nothing."""
    global _installed
    if not _installed:
        sys.addaudithook(_hook)
        _installed = True


def take_attempts() -> list[str]:
    """The hosts refused since the last call, oldest first, and forget them. It takes only what is there when it is
    called, so a thread that keeps trying can't hold it."""
    return [_attempts.popleft() for _ in range(len(_attempts))]
