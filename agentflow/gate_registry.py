"""The machine-wide list of the full-tier gates that are running now, so a run can see that another one holds the same
machine before it starts a long gate of its own.

A runner `enter`s the registry when a full-tier gate starts and `leave`s it when the gate ends. An entry is one small
file, `<user_state_root()>/gates_running/<pid>-<token>.json`, holding `{"pid", "repo", "run", "gate", "started_at"}`.
`running` lists the entries of live processes, and removes the file of a process that is gone (a crash leaves no
entry behind for long).

The registry is advice, not a lock or a security boundary, and it fails open: a folder that can't be used (a symlink,
any `OSError`) or a file that can't be written means nothing is registered, said once per process on stderr, and a
file that can't be read (a symlink, a FIFO, over `ENTRY_MAX_BYTES`, not JSON, the wrong shape) is skipped. Every file
in the folder is untrusted data, whoever wrote it. Nothing here raises into a run.

Only `pack` and `safeio` are imported at module level: `gates` imports this module.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from agentflow import pack, safeio

REGISTRY_DIR = "gates_running"
ENTRY_MAX_BYTES = 4096
_warned = False  # the first fail-open of the process says so on stderr; later ones stay silent


@dataclass(frozen=True)
class Entry:
    """One running full-tier gate: the process that runs it, the repository, the run and the gate's name."""
    pid: int
    repo: str
    run: str
    gate: str
    started_at: str


def _folder(root: Path | None) -> Path:
    return Path(root if root is not None else pack.user_state_root()) / REGISTRY_DIR


def _fail_open(reason: str) -> None:
    global _warned
    if not _warned:
        _warned = True
        with contextlib.suppress(Exception):
            print(f"agentflow: the running-gates list can't be used ({reason}); gates are not listed", file=sys.stderr)


def enter(repo: str, run: str, gate: str, root: Path | None = None) -> Path | None:
    """Register a running gate and return its entry's path, to give to `leave`; None when it can't be registered."""
    try:
        folder = _folder(root)
        if folder.is_symlink():
            raise safeio.SymlinkRefused(f"{folder} is a symlink")
        safeio.ensure_dir(folder)
        pid = os.getpid()
        text = json.dumps({"pid": pid, "repo": repo, "run": run, "gate": gate,
                           "started_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")})
        return safeio.write_new(folder / f"{pid}-{secrets.token_hex(4)}.json", text, mode=0o600)
    except (OSError, ValueError) as exc:
        _fail_open(str(exc) or type(exc).__name__)
        return None


def leave(path: Path | None) -> None:
    """Remove the entry `enter` returned; nothing for None, and never raises."""
    if path is None:
        return
    with contextlib.suppress(OSError):
        safeio.remove(path)


def _alive(pid: int) -> bool:
    """False only when no process has `pid`; a process we may not signal is alive."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _read(path: Path) -> Entry | None:
    """The entry in `path`; None for a file that is not a small regular file holding the expected JSON object."""
    try:
        data = safeio.read_bytes(path, ENTRY_MAX_BYTES)
        raw = json.loads(data) if data is not None else None
    except (OSError, ValueError, RecursionError):  # RecursionError: a file of nested brackets
        return None
    if not isinstance(raw, dict):
        return None
    pid = raw.get("pid")
    fields = [raw.get(key) for key in ("repo", "run", "gate", "started_at")]
    if isinstance(pid, bool) or not isinstance(pid, int) or not 0 < pid < 2**31 or not all(isinstance(f, str) for f in fields):
        return None
    return Entry(pid, *fields)


def running(exclude_run: str | None = None, root: Path | None = None) -> list[Entry]:
    """The entries of live processes, oldest first, without those of the run `exclude_run`. The file of a dead
    process is removed. An unusable folder gives []."""
    try:
        folder = _folder(root)
        if folder.is_symlink() or not folder.is_dir():
            return []
        paths = sorted(folder.iterdir())
    except OSError:
        return []
    found: list[Entry] = []
    for path in paths:
        entry = _read(path)
        if entry is None:
            continue
        if not _alive(entry.pid):
            leave(path)
            continue
        if entry.run != exclude_run:
            found.append(entry)
    return sorted(found, key=lambda e: (e.started_at, e.pid))
