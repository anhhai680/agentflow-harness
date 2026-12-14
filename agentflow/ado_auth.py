"""Where an Azure DevOps personal access token (PAT) comes from, and how it is stored, forgotten and sent to git
(issue-156, slice A2; proposal section 5 and C4).

An actor module, imported only when Azure is on. A connection names one source (`keychain`, `file`, `az_cli` or
`env:NAME`) and there is no fallback from one to another. A token is read from a keychain tool's stdout and written
only to its stdin, never put in argv, so `ps` shows nothing. Nothing here puts a token, its length or a prefix of it in
an error: `AdoAuthError` names the source and the organization only.

`az_cli` (issue-163, slice A9) asks the Azure CLI for a Microsoft Entra access token (`az account get-access-token`,
run with an allow-listed environment, `stderr` never read) and keeps it in this process's memory only, until five
minutes before its `expires_on`. Nothing is stored, and no PAT is involved.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

from agentflow import pack, platform_compat, safeio
from agentflow.forge import HostError
from agentflow.integrations import AZ_CLI, Connection

KEYCHAIN_SERVICE = "agentflow-ado"
TOOL_TIMEOUT_S = 10
FILE_MAX_BYTES = 4096
AZ_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"  # Azure DevOps' own Entra application id
AZ_TIMEOUT_S = 30
AZ_STDOUT_MAX = 65536
AZ_TOKEN_MAX = 16384
AZ_EARLY_S = 300  # a kept token is fetched again this long before its `expires_on`
AZ_ENV_NAMES = (
    "PATH",
    "HOME",
    "AZURE_CONFIG_DIR",
    "AZURE_EXTENSION_DIR",
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "NO_PROXY",
    "https_proxy",
    "http_proxy",
    "no_proxy",
    "REQUESTS_CA_BUNDLE",
    "LANG",
    "LC_ALL",
    "TMPDIR",
)
_JWT = re.compile(r"[A-Za-z0-9_-]{1,8192}\.[A-Za-z0-9_-]{1,8192}\.[A-Za-z0-9_-]{1,8192}")  # ASCII only, by `[0-9]`
_EXPIRY = re.compile(r"[0-9]{1,12}")
_ORG = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,49}")
_ENV_NAME = re.compile(r"[A-Z_][A-Z0-9_]{0,63}")
_READ = re.compile(r"[A-Za-z0-9]{1,4096}")  # ASCII letters and digits only (`[0-9]`, never `\d`)
_STORE = re.compile(r"[A-Za-z0-9]{20,256}")
_MAC_MISSING = 44  # `security`'s exit status for an item that is not there
_BUS = ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")  # what `secret-tool` needs to reach the session's keyring
_REASONS = {
    "missing": "no token was found",
    "empty": "the token is empty",
    "malformed": "the token is not ASCII letters and digits only",
    "refused_file": "the token file was refused",
    "no_tool": "no keychain tool is available",
    "tool_failed": "the keychain tool failed",
    "env_source": "a token that comes from an environment variable is never stored",
    "no_az": "the Azure CLI (`az`) is not on PATH",
    "az_failed": "the Azure CLI could not give a token",
    "az_reply": "the Azure CLI's reply is not a token agentflow can use",
    "az_source": "a connection that signs in with the Azure CLI stores no token",
}


class AdoAuthError(HostError):
    """A token could not be found, stored or forgotten. `kind` is one of missing, empty, malformed, refused_file,
    no_tool, tool_failed, env_source, no_az, az_failed, az_reply and az_source; `fix` is one line that names the
    source and the organization, never a value."""

    def __init__(self, kind: str, fix: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.fix = fix


def token_file(org: str) -> Path:
    """`<user state root>/secrets/ado-<org>.token`."""
    return pack.user_state_root() / "secrets" / f"ado-{org}.token"


def _platform() -> str:
    return sys.platform


def _source(conn: Connection) -> tuple[str, str]:
    """(source, label): `keychain`, `file` or `env`, and how messages name it. An unknown source is named by no
    value at all (a connection built by hand could hold anything, even a PAT, in `token`)."""
    if conn.token == "keychain":
        return "keychain", "the keychain"
    if conn.token == "file":
        return "file", f"the token file ado-{conn.org}.token"
    if conn.token == AZ_CLI:
        return "az_cli", "the Azure CLI sign-in"
    name =conn.token[4:] if conn.token.startswith("env:") else ""
    if name and _ENV_NAME.fullmatch(name):
        return "env", f"the environment variable {name}"
    return "unknown", "an unknown token source"


def _tool_name() -> str | None:
    platform = _platform()
    if platform == "darwin":
        return "security"
    if platform.startswith("linux"):
        return "secret-tool"
    return None


def _fix(kind: str, conn: Connection) -> str:
    source, label = _source(conn)
    org = conn.org
    if kind == "env_source":
        return (
            f"Set {label} to the token for organization {org} in the environment of the process that runs agentflow; "
            "a token from there is never stored."
        )
    if kind == "no_az":
        return f"Install the Azure CLI (`az`) so it is on PATH, or set the connection for {org} to keychain, file or env:NAME."
    if kind == "az_failed":
        return (
            "Run `az login` (add `--allow-no-subscriptions` for an account with no Azure subscription, and `--tenant "
            "<the organization's tenant>` when you belong to several), then try again."
        )
    if kind == "az_reply":
        return "Update the Azure CLI (`az upgrade`), then run `az login`."
    if kind == "az_source":
        return (
            f"The connection for {org} signs in with the Azure CLI; nothing is stored. "
            "Change its token source to save a PAT."
        )
    if kind == "no_tool":
        tool = _tool_name()
        if tool is None:
            return f"This platform has no supported keychain; set the connection for {org} to file or env:NAME."
        return f"Install `{tool}` so it is on PATH, or set the connection for {org} to file or env:NAME."
    if kind == "tool_failed":
        return f"The keychain tool failed for organization {org}; check that the keychain is unlocked, then try again."
    if kind == "refused_file":
        return (
            f"Make {label} a regular file (not a symlink) that you own, mode 0600, at most {FILE_MAX_BYTES} bytes, "
            f"for organization {org}."
        )
    if kind == "malformed" and source == "file":
        return f"{label.capitalize()} must hold the token on one line, ASCII letters and digits only, and nothing else."
    if kind == "malformed":
        return f"Replace the token for organization {org} in {label} with one of ASCII letters and digits only."
    where = {"keychain": "Your settings → Integrations", "file": "Your settings → Integrations"}.get(source)
    if where:
        return f"Store a token for organization {org} in {where}; it goes in {label}."
    return f"Set {label} to a token for organization {org}."


def stop_text(exc: AdoAuthError) -> str:
    """The text of an `AdoAuthError` for a stopped run: for an Azure CLI kind (`no_az`, `az_*`) the message and its
    fix ("run `az login`"), which is what the person needs; for any other kind the message alone. Never holds a value."""
    return f"{exc} {exc.fix}" if exc.kind == "no_az" or exc.kind.startswith("az_") else str(exc)


def _error(kind: str, conn: Connection) -> AdoAuthError:
    label = _source(conn)[1]
    text = f"Azure DevOps token for organization {conn.org} ({label}): {_REASONS[kind]}."
    return AdoAuthError(kind, _fix(kind, conn), text)


def _checked(text: str, conn: Connection) -> str:
    if not text:
        raise _error("empty", conn)
    if _READ.fullmatch(text) is None:
        raise _error("malformed", conn)
    return text


def _find(name: str, conn: Connection) -> str:
    """The tool on `PATH` as an absolute path: a relative entry (a `.`, an empty one) never finds one."""
    found = shutil.which(name)
    if not found or not os.path.isabs(found):
        raise _error("no_tool", conn)
    return found


def _run(conn: Connection, args: Sequence[str], stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    """The platform's keychain tool with `args`: bounded, a minimal environment, stdin closed unless given."""
    name = _tool_name()
    if name is None:
        raise _error("no_tool", conn)
    exe = _find(name, conn)
    env = {"PATH": os.environ.get("PATH", "")}
    if "HOME" in os.environ:
        env["HOME"] = os.environ["HOME"]
    if name == "secret-tool":
        env.update({key: os.environ[key] for key in _BUS if key in os.environ})
    try:
        feed = {"stdin": subprocess.DEVNULL} if stdin is None else {"input": stdin}
        return subprocess.run([exe, *args], capture_output=True, timeout=TOOL_TIMEOUT_S, env=env, **feed)
    except (subprocess.SubprocessError, OSError) as exc:
        raise _error("tool_failed", conn) from exc


def _keychain_get(conn: Connection) -> bytes | None:
    """The stored value's bytes, or None when the keychain has none for this organization."""
    if _tool_name() == "security":
        done = _run(conn, ["find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", conn.org, "-w"])
        if done.returncode == _MAC_MISSING:
            return None
    else:
        done = _run(conn, ["lookup", "service", KEYCHAIN_SERVICE, "org", conn.org])
        if done.returncode == 1 and not done.stdout:
            return None
    if done.returncode != 0:
        raise _error("tool_failed", conn)
    return done.stdout


def _read_keychain(conn: Connection) -> str:
    raw = _keychain_get(conn)
    if raw is None:
        raise _error("missing", conn)
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        raise _error("malformed", conn) from None
    return _checked(text[:-1] if text.endswith("\n") else text, conn)


def _read_file(conn: Connection) -> str:
    path = token_file(conn.org)
    try:
        before = os.lstat(path)
    except FileNotFoundError:
        raise _error("missing", conn) from None
    except OSError:
        raise _error("refused_file", conn) from None
    if (
        not stat.S_ISREG(before.st_mode)
        or not platform_compat.owner_only(before, path)
        or before.st_size > FILE_MAX_BYTES
    ):
        raise _error("refused_file", conn)
    try:
        data = safeio.read_bytes(path, FILE_MAX_BYTES)
        after = os.lstat(path)
    except FileNotFoundError:
        raise _error("missing", conn) from None
    except (OSError, ValueError):
        raise _error("refused_file", conn) from None
    if data is None:
        raise _error("missing", conn)
    identity = ("st_ino", "st_dev", "st_mode", "st_uid")
    if [getattr(after, name) for name in identity] != [getattr(before, name) for name in identity]:
        raise _error("refused_file", conn)  # swapped between the checks and the read
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        raise _error("malformed", conn) from None
    # exactly one trailing newline is dropped; a CR, a blank line or a second line stays and fails `_checked`
    return _checked(text[:-1] if text.endswith("\n") else text, conn)


@dataclass(frozen=True)
class AzToken:
    """An Entra access token and its expiry in POSIX seconds (None when `az` gave no usable `expires_on`). The token
    is out of `repr`, so no log or traceback shows it."""

    token: str = field(repr=False)
    expires_on: int | None


_AZ_LOCK = threading.Lock()  # held while `az` runs: two threads never start two for one organization
_KEPT: dict[tuple[str, str], AzToken] = {}  # (origin, org) -> the token kept in this process's memory, and nowhere else
_KNOWN: dict[tuple[str, str], bool] = {}  # (origin, org) -> did the last successful fetch carry a usable expires_on


def _now() -> float:
    return time.time()


def _expiry(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 <= value < 10**12 else None
    if isinstance(value, str) and _EXPIRY.fullmatch(value):
        return int(value)
    return None


def parse_az(raw: bytes) -> AzToken | None:
    """`az account get-access-token`'s stdout as an `AzToken`, or None for any other shape. Pure. Only the token and
    `expires_on` are read (never `expiresOn`), and the token must be ASCII `header.payload.signature` base64url."""
    if len(raw) > AZ_STDOUT_MAX:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):  # UnicodeDecodeError is a ValueError
        return None
    if not isinstance(data, dict):
        return None
    found = data.get("accessToken")
    if not isinstance(found, str) or len(found) > AZ_TOKEN_MAX or _JWT.fullmatch(found) is None:
        return None
    if data.get("tokenType", "Bearer") != "Bearer":
        return None
    return AzToken(found, _expiry(data.get("expires_on")))


def _az_exe(conn: Connection) -> str:
    """`az` on `PATH` as an absolute path: a relative entry (a `.`, an empty one) never finds one."""
    found = shutil.which("az")
    if not found or not os.path.isabs(found):
        raise _error("no_az", conn)
    return found


def _az_env() -> dict[str, str]:
    """`az`'s environment, built from scratch: `PATH` and the other allow-listed names only when they are set."""
    env = {"PATH": os.environ.get("PATH", "")}
    env.update({name: os.environ[name] for name in AZ_ENV_NAMES[1:] if name in os.environ})
    return env


def _az(conn: Connection, args: Sequence[str]) -> subprocess.CompletedProcess[bytes]:
    """`az` with `args`: bounded, the allow-listed environment, stdin closed. Its `stderr` is never read."""
    exe = _az_exe(conn)
    try:
        return subprocess.run(
            [exe, *args], stdin=subprocess.DEVNULL, capture_output=True, timeout=AZ_TIMEOUT_S, env=_az_env()
        )
    except (subprocess.SubprocessError, OSError) as exc:
        raise _error("az_failed", conn) from exc


def _az_token(conn: Connection) -> str:
    key = (conn.origin, conn.org)
    with _AZ_LOCK:
        kept = _KEPT.get(key)
        if kept is not None and kept.expires_on is not None and kept.expires_on - AZ_EARLY_S > _now():
            return kept.token
        done = _az(conn, ["account", "get-access-token", "--resource", AZ_RESOURCE, "--output", "json"])
        if done.returncode != 0:
            raise _error("az_failed", conn)
        found = parse_az(done.stdout)
        if found is None:
            raise _error("az_reply", conn)
        _KNOWN[key] = found.expires_on is not None
        if found.expires_on is None:
            _KEPT.pop(key, None)  # never kept: the next call fetches again
        else:
            _KEPT[key] = found
        return found.token


def drop_cached(conn: Connection, token: str) -> None:
    """Forget the kept Entra token of the connection's organization, only when it is `token` (a call that failed with
    an old token never drops a newer one). Nothing for any other source."""
    if conn.token != AZ_CLI:
        return
    key = (conn.origin, conn.org)
    with _AZ_LOCK:
        kept = _KEPT.get(key)
        if kept is not None and kept.token == token:
            del _KEPT[key]


def last_expiry_known(conn: Connection) -> bool | None:
    """Whether the last successful `az` fetch for the organization carried a usable `expires_on`; None before one."""
    return _KNOWN.get((conn.origin, conn.org))


def az_signed_in(conn: Connection) -> bool:
    """True when `az account show` succeeds; False on a failure, a timeout or a start failure; `no_az` when `az` is
    not found. Reads no output and keeps nothing."""
    try:
        return _az(conn, ["account", "show", "--output", "none"]).returncode == 0
    except AdoAuthError as exc:
        if exc.kind == "no_az":
            raise
        return False


def token(conn: Connection) -> str:
    """The connection's token from its own source, or `AdoAuthError`."""
    source = _source(conn)[0]
    if source == "az_cli":
        return _az_token(conn)
    if source == "keychain":
        return _read_keychain(conn)
    if source == "file":
        return _read_file(conn)
    if source == "env":
        value = os.environ.get(conn.token[4:])
        if value is None:
            raise _error("missing", conn)
        return _checked(value, conn)
    raise _error("malformed", conn)


def store(conn: Connection, pat: str) -> None:
    """Save `pat` in the connection's source (never an `env:NAME`). A PAT that is not 20 to 256 ASCII letters and
    digits is refused before any process runs or file is made, so nothing in it can break out of a tool's input."""
    if not isinstance(pat, str) or _STORE.fullmatch(pat) is None:
        raise _error("malformed", conn)
    source = _source(conn)[0]
    if source == "env":
        raise _error("env_source", conn)
    if source == "az_cli":
        raise _error("az_source", conn)
    if source == "file":
        _store_file(conn, pat)
        return
    if source != "keychain" or _ORG.fullmatch(conn.org) is None:
        raise _error("malformed", conn)
    if _tool_name() == "security":
        line = f"add-generic-password -U -s {KEYCHAIN_SERVICE} -a {conn.org} -w {pat}\n"
        done = _run(conn, ["-i"], line.encode("ascii"))
    else:
        label = f"agentflow Azure DevOps {conn.org}"
        args = ["store", "--label", label, "service", KEYCHAIN_SERVICE, "org", conn.org]
        done = _run(conn, args, pat.encode("ascii"))
    if done.returncode != 0:
        raise _error("tool_failed", conn)


def _store_file(conn: Connection, pat: str) -> None:
    path = token_file(conn.org)
    try:
        safeio.ensure_dir(path.parent)
        platform_compat.make_owner_only(path.parent, directory=True)
        try:
            safeio.write_new(path, pat + "\n", 0o600)
        except FileExistsError:
            safeio.replace_file(path, (pat + "\n").encode("ascii"))
        platform_compat.make_owner_only(path, directory=False)
    except (OSError, ValueError):
        raise _error("refused_file", conn) from None


def forget(conn: Connection, remaining: Sequence[Connection]) -> bool:
    """Remove the connection's stored token: True when one was removed, False when it was kept (a connection in
    `remaining` names the same organization and source: the token is per organization) or there was none. An
    `env:NAME` is never touched. An `az_cli` connection stores nothing: only its kept token is dropped, and the answer
    is False."""
    source = _source(conn)[0]
    if source == "az_cli":
        with _AZ_LOCK:
            _KEPT.pop((conn.origin, conn.org), None)
        return False
    if source in ("env", "unknown"):
        return False
    if any(other.org == conn.org and other.token == conn.token for other in remaining):
        return False
    if source == "file":
        path = token_file(conn.org)
        try:
            if not os.path.lexists(path):
                return False
            safeio.remove(path)
        except OSError:
            raise _error("tool_failed", conn) from None
        return True
    if _tool_name() == "security":
        done = _run(conn, ["delete-generic-password", "-s", KEYCHAIN_SERVICE, "-a", conn.org])
        if done.returncode == _MAC_MISSING:
            return False
    else:
        if _keychain_get(conn) is None:
            return False
        done = _run(conn, ["clear", "service", KEYCHAIN_SERVICE, "org", conn.org])
    if done.returncode != 0:
        raise _error("tool_failed", conn)
    return True


def git_env(conn: Connection, token: str, index: int = 0) -> dict[str, str]:
    """The three variables that give one `git` subprocess the PAT (or, for `token: az_cli`, the Entra token as a Bearer) for the organization's URL, through git's
    environment configuration: never argv (where `ps` shows it) and never `.git/config`. The entry sits at `index`
    (after the caller's own `GIT_CONFIG_*` entries), and the count is `index + 1`. Pure."""
    scope = conn.origin + (f"/{conn.org}" if conn.origin == "https://dev.azure.com" else "")
    if conn.token == AZ_CLI:
        value = f"Authorization: Bearer {token}"
    else:
        value = "Authorization: Basic " + base64.b64encode(f":{token}".encode()).decode("ascii")
    return {
        "GIT_CONFIG_COUNT": str(index + 1),
        f"GIT_CONFIG_KEY_{index}": f"http.{scope}/.extraheader",
        f"GIT_CONFIG_VALUE_{index}": value,
    }
