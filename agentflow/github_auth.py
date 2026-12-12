"""Where the GitHub token for git over HTTPS comes from (issue-177, spec section 2 and C1).

An actor module, the GitHub copy of `ado_auth.py`. The user's `github.token` names one source (`keychain`, `file`,
`env:NAME`, `gh` or `none`) and there is no fallback from one to another; with no `github.token`, `gh auth token` is
tried quietly. A token is read from a tool's stdout or a file and handed to the caller: it is never written to a file
or to `os.environ`, never put in argv, and never logged. Nothing here puts a token, its length or a prefix of it in an
error: `GitHubAuthError` names the source only.

`gh` is run here, with an environment built from nothing, because the forge seam's `gh` runner passes the parent
environment (and so `GH_TOKEN`, which `gh auth token` would print instead of the stored login).
"""

from __future__ import annotations

import base64
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
from pathlib import Path

from agentflow import forge, layers, pack, safeio

KEYCHAIN_SERVICE = "agentflow-github"
KEYCHAIN_ACCOUNT = "github.com"  # macOS account; Linux attribute `host github.com`
TOOL_TIMEOUT_S = 10  # the keychain tool
GH_TIMEOUT_S = 5  # gh auth token
FILE_MAX_BYTES = 4096
TOKEN = re.compile(r"[A-Za-z0-9_-]{1,255}")  # fullmatch, after one trailing "\n" is dropped
SOURCE = re.compile(r"keychain|file|gh|none|env:[A-Z_][A-Z0-9_]{0,63}")  # fullmatch; `validate` uses it too
SOURCE_NAMES = ("keychain", "file", "env", "gh", "none")  # every value `source_name` can return
GH_ENV_PASS = ("PATH", "HOME", "GH_CONFIG_DIR", "XDG_CONFIG_HOME", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")
DEFAULT_SCOPE = "https://github.com/"
_ENV_NAME = re.compile(r"[A-Z_][A-Z0-9_]{0,63}")
_SEAM = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/")  # the test seam's one accepted form
_MAC_MISSING = 44  # `security`'s exit status for an item that is not there
_BUS = ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")  # what `secret-tool` needs to reach the session's keyring
_FORMS = "keychain, file, gh, none or env:NAME"
_REASONS = {
    "missing": "no token was found",
    "empty": "the token is empty",
    "malformed": "the token is not 1 to 255 ASCII letters, digits, `_` and `-` on one line",
    "refused_file": "the token file was refused",
    "no_tool": "no keychain tool is available",
    "tool_failed": "the token source failed",
    "no_gh": "gh is not on PATH",
}
_CACHE: dict[tuple[str | None, int | None], str] = {}
_LOCK = threading.Lock()


class GitHubAuthError(forge.HostError):
    """A token could not be found. `kind` is one of missing, empty, malformed, refused_file, no_tool, tool_failed and
    no_gh; `fix` is one line that names the source, never a value."""

    def __init__(self, kind: str, fix: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.fix = fix


def token_file() -> Path:
    """`<user state root>/secrets/github.token`."""
    return pack.user_state_root() / "secrets" / "github.token"


def _platform() -> str:
    return sys.platform


def _tool_name() -> str | None:
    platform = _platform()
    if platform == "darwin":
        return "security"
    if platform.startswith("linux"):
        return "secret-tool"
    return None


def source_name(source: str | None) -> str:
    """What an event or a doctor row may print for a source: a `SOURCE_NAMES` member. Unset is `gh`."""
    if source in ("keychain", "file", "none"):
        return str(source)
    if source is not None and source.startswith("env:"):
        return "env"
    return "gh"


def source_label(source: str | None) -> str:
    """How a message names a source. A value that is no source at all is named by no text of it."""
    if source is None or source == "gh":
        return "gh auth token"
    if source == "keychain":
        return f"the keychain ({KEYCHAIN_SERVICE})"
    if source == "file":
        return "the token file github.token"
    if source == "none":
        return "no source"
    name = source[4:] if source.startswith("env:") else ""
    if name and _ENV_NAME.fullmatch(name):
        return f"the environment variable {name}"
    return "an unknown token source"


def _fix(kind: str, source: str | None) -> str:
    label = source_label(source)
    name = source_name(source)
    if kind == "no_tool":
        tool = _tool_name()
        if tool is None:
            return "This platform has no supported keychain; set github.token to file, gh or env:NAME."
        return f"Install `{tool}` so it is on PATH, or set github.token to file, gh or env:NAME."
    if kind == "no_gh":
        return "Install `gh` and run `gh auth login`, or set github.token to keychain, file or env:NAME."
    if kind == "refused_file":
        return (
            f"Make {label} a regular file (not a symlink) that you own, mode 0600, at most {FILE_MAX_BYTES} bytes."
        )
    if kind == "tool_failed" and name == "gh":
        return "Check that `gh auth token --hostname github.com` works in a terminal, or run `gh auth login`."
    if kind == "tool_failed":
        return "The keychain tool failed; check that the keychain is unlocked, then try again."
    if kind == "malformed" and name == "file":
        return f"Put the token on one line in {label}: ASCII letters, digits, `_` and `-` only, and nothing else."
    if kind == "malformed":
        return f"Replace the token from {label} with one of ASCII letters, digits, `_` and `-` only."
    if name == "gh":
        return "Run `gh auth login` for github.com, or set github.token to keychain, file or env:NAME."
    if name == "env":
        return f"Set {label[len('the environment variable '):]} to a GitHub token in the environment that runs agentflow."
    if name == "file":
        return f"Put a GitHub token on one line in {label} (mode 0600), or change github.token."
    return f"Store a GitHub token in the keychain item {KEYCHAIN_SERVICE} (account {KEYCHAIN_ACCOUNT}), or change github.token."


def _error(kind: str, source: str | None) -> GitHubAuthError:
    reason = _REASONS[kind]
    if kind == "tool_failed":
        reason = "gh auth token failed or timed out" if source_name(source) == "gh" else "the keychain tool failed"
    text = f"GitHub token for git over HTTPS ({source_label(source)}): {reason}."
    return GitHubAuthError(kind, _fix(kind, source), text)


def configured() -> str | None:
    """The user file's `github.token` (one of `SOURCE`), or None when it is unset. A value of any other form is a
    `GitHubAuthError("malformed")` that names the key and never the value; an unreadable user file is the
    `layers.LayerError` of `layers.load_user_settings`."""
    value = layers.load_user_settings().github.get("token")
    if value is None:
        return None
    if isinstance(value, str) and SOURCE.fullmatch(value):
        return value
    raise GitHubAuthError(
        "malformed",
        f"Set github.token in your user config to one of {_FORMS} (NAME in capitals, digits and `_`).",
        f"GitHub token for git over HTTPS (github.token): the value is not {_FORMS}.",
    )


def _checked(text: str, source: str | None) -> str:
    """One trailing newline is dropped, then the whole value must be a `TOKEN`."""
    text = text[:-1] if text.endswith("\n") else text
    if not text:
        raise _error("empty", source)
    if TOKEN.fullmatch(text) is None:
        raise _error("malformed", source)
    return text


def _decoded(raw: bytes, source: str | None) -> str:
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        raise _error("malformed", source) from None
    return _checked(text, source)


def _find(name: str, source: str | None, kind: str) -> str:
    """The tool on `PATH` as an absolute path: a relative entry (a `.`, an empty one) never finds one."""
    found = shutil.which(name)
    if not found or not os.path.isabs(found):
        raise _error(kind, source)
    return found


def _keychain_get(source: str) -> bytes | None:
    """The stored value's bytes, or None when the keychain has none."""
    name = _tool_name()
    if name is None:
        raise _error("no_tool", source)
    exe = _find(name, source, "no_tool")
    env = {"PATH": os.environ.get("PATH", "")}
    if "HOME" in os.environ:
        env["HOME"] = os.environ["HOME"]
    if name == "security":
        args = ["find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", KEYCHAIN_ACCOUNT, "-w"]
    else:
        args = ["lookup", "service", KEYCHAIN_SERVICE, "host", KEYCHAIN_ACCOUNT]
        env.update({key: os.environ[key] for key in _BUS if key in os.environ})
    try:
        done = subprocess.run(
            [exe, *args], capture_output=True, stdin=subprocess.DEVNULL, timeout=TOOL_TIMEOUT_S, env=env)
    except (subprocess.SubprocessError, OSError) as exc:
        raise _error("tool_failed", source) from exc
    if name == "security" and done.returncode == _MAC_MISSING:
        return None
    if name == "secret-tool" and done.returncode == 1 and not done.stdout:
        return None
    if done.returncode != 0:
        raise _error("tool_failed", source)
    return done.stdout


def _read_keychain(source: str) -> str:
    raw = _keychain_get(source)
    if raw is None:
        raise _error("missing", source)
    return _decoded(raw, source)


def _read_file(source: str) -> str:
    path = token_file()
    try:
        before = os.lstat(path)
    except FileNotFoundError:
        raise _error("missing", source) from None
    except OSError:
        raise _error("refused_file", source) from None
    if (
        not stat.S_ISREG(before.st_mode)
        or before.st_uid != os.getuid()
        or stat.S_IMODE(before.st_mode) != 0o600
        or before.st_size > FILE_MAX_BYTES
    ):
        raise _error("refused_file", source)
    try:
        data = safeio.read_bytes(path, FILE_MAX_BYTES)
        after = os.lstat(path)
    except FileNotFoundError:
        raise _error("missing", source) from None
    except (OSError, ValueError):
        raise _error("refused_file", source) from None
    if data is None:
        raise _error("missing", source)
    identity = ("st_ino", "st_dev", "st_mode", "st_uid")
    if [getattr(after, name) for name in identity] != [getattr(before, name) for name in identity]:
        raise _error("refused_file", source)  # swapped between the checks and the read
    return _decoded(data, source)


def _read_gh(source: str | None) -> str:
    """`gh auth token --hostname github.com` with an environment built from nothing (D8), stdout read once."""
    exe = _find("gh", source, "no_gh")
    env = {name: os.environ[name] for name in GH_ENV_PASS if name in os.environ}
    try:
        done = subprocess.run(
            [exe, "auth", "token", "--hostname", KEYCHAIN_ACCOUNT],
            capture_output=True, stdin=subprocess.DEVNULL, timeout=GH_TIMEOUT_S, env=env,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        raise _error("tool_failed", source) from exc
    if done.returncode != 0 or not done.stdout:
        raise _error("missing", source)
    return _decoded(done.stdout, source)


def _read(source: str | None) -> str:
    if source is None or source == "gh":
        return _read_gh(source)
    if source == "keychain":
        return _read_keychain(source)
    if source == "file":
        return _read_file(source)
    name = source[4:] if source.startswith("env:") else ""
    if name and _ENV_NAME.fullmatch(name):
        value = os.environ.get(name)
        if value is None:
            raise _error("missing", source)
        return _checked(value, source)
    raise _error("malformed", source)


def _user_file_mtime() -> int | None:
    try:
        return layers.user_config_path().stat().st_mtime_ns
    except (OSError, RuntimeError):
        return None


def token(source: str | None) -> str | None:
    """The token from exactly `source` (a `configured()` result), or None for `none`, and for an unset source when
    `gh` gives nothing for any reason. An explicit source that gives no valid token raises `GitHubAuthError`. No
    source falls back to another. A token that was found is kept in memory for the process, keyed on the source and
    the user file's mtime; a miss or an error is never kept."""
    if source == "none":
        return None
    key = (source, _user_file_mtime())
    with _LOCK:
        hit = _CACHE.get(key)
    if hit is not None:
        return hit
    try:
        found = _read(source)
    except GitHubAuthError:
        if source is None:
            return None
        raise
    with _LOCK:
        _CACHE[key] = found
    return found


def forget() -> None:
    """Empty the in-memory cache, so the next `token` reads its source again."""
    with _LOCK:
        _CACHE.clear()


def seam_scope() -> str | None:
    """`http://127.0.0.1:<port>/` when the test seam is on (`AGENTFLOW_TESTING` is `1`) and
    `AGENTFLOW_GITHUB_GIT_BASE` is exactly that form with a port from 1 to 65535; None otherwise."""
    if os.environ.get("AGENTFLOW_TESTING") != "1":
        return None
    found = _SEAM.fullmatch(os.environ.get("AGENTFLOW_GITHUB_GIT_BASE", ""))
    if found is None or int(found.group(1)) > 65535:
        return None
    return found.group(0)


def git_env(token: str, index: int = 0, scope: str = DEFAULT_SCOPE) -> dict[str, str]:
    """The three variables that give one `git` subprocess the token for `scope`, through git's environment
    configuration: never argv (where `ps` shows it) and never `.git/config`. The entry sits at `index` (after the
    caller's own `GIT_CONFIG_*` entries) and the count is `index + 1`. Pure."""
    header = base64.b64encode(f"x-access-token:{token}".encode()).decode("ascii")
    return {
        "GIT_CONFIG_COUNT": str(index + 1),
        f"GIT_CONFIG_KEY_{index}": f"http.{scope}.extraheader",
        f"GIT_CONFIG_VALUE_{index}": f"Authorization: Basic {header}",
    }
