"""Pin one snapshot of the knowledge graph to a run when it starts, and remove it when the run ends.

`pin` builds the live store at the run's fork commit (`state["base_sha"]`) under `graph.build_timeout_s`, without any
download, and copies the published store into the run's directory as `graph.sqlite` (mode `0600`). A run reads that
copy for its whole life, so the base branch moving, or another build, never changes what a session sees (the live
store is replaced by `graph_store.publish`'s rename; the copy is its own file). The snapshot is never rebuilt, refreshed
or replaced.

It fails open: nothing the graph does may stop a run. A build that cannot finish (past its deadline, another build holds
the lock, no FTS5, any error at all) is a `graph_stale` event with its one-line reason, and the run is pinned to the
last published store when that is usable (`graph_pinned` names its commit), else to nothing (`graph_pinned` with nulls).
The run's state holds the result as `state["graph"]`, `None` for a run that never pinned (graph off, or a run started
before the graph was pinned).

`env_snapshot` is the read side: the `agentflow graph` commands a session runs take the snapshot's path from the
environment, and accept only `<runs root>/<run id>/graph.sqlite`.

`release` deletes the file, only ever a regular file directly in the run's own directory.
"""

from __future__ import annotations

import hashlib
import os
import stat
import sys
import time
from pathlib import Path
from collections.abc import Mapping
from typing import TYPE_CHECKING

import agentflow
from agentflow import agents, graph_build, graph_runs, graph_store, pack, safeio
from agentflow.state import Run, runs_root

if TYPE_CHECKING:
    from agentflow.config import Config

SNAPSHOT = "graph.sqlite"  # the pinned copy's file name, in the run's directory
ENV = agents.GRAPH_SNAPSHOT_ENV
COPY_MAX = 1 << 30  # the largest store a run pins (1 GiB): a bigger one is read through the live store's own commands
REASON_MAX = 300
DIGEST_CHARS = 16
_EXEC = 0o111


def entry_command(argv0: str, engine_dir: Path) -> str | None:
    """The absolute `agentflow` executable a session can run, or None.

    The first executable regular file of: `argv0` when its file name is `agentflow`; the `agentflow` console script
    beside the interpreter (`sys.executable`'s folder: a tool or venv install, started as `<python> .../flow.py` by
    the dashboard or the queue); this checkout's `bin/agentflow` (the engine directory's sibling). Else None. Pure
    apart from `os.stat` and reading `sys.executable`."""
    candidates: list[str] = []
    if argv0 and Path(argv0).name == "agentflow":
        candidates.append(os.path.abspath(argv0))
    executable = sys.executable or ""
    if executable and os.path.isabs(executable):
        candidates.append(str(Path(executable).parent / "agentflow"))
    candidates.append(str(Path(engine_dir).parent / "bin" / "agentflow"))
    for candidate in candidates:
        try:
            info = os.stat(candidate)
        except (OSError, ValueError):
            continue
        if stat.S_ISREG(info.st_mode) and info.st_mode & _EXEC:
            return candidate
    return None


def snapshot_path(run: Run) -> Path | None:
    """The run's pinned file when `state["graph"]` names one and it is a regular file (not a link) in the run's
    directory, else None."""
    pinned = run.state.get("graph")
    if not isinstance(pinned, dict) or not isinstance(pinned.get("path"), str) or not pinned["path"]:
        return None
    path = run.dir / SNAPSHOT
    try:
        return path if stat.S_ISREG(os.lstat(path).st_mode) else None
    except (OSError, ValueError):
        return None


def env_snapshot(repo: Path, environ: Mapping[str, str]) -> Path | None:
    """The snapshot `ENV` names, or None when it is unset or empty.

    The value is accepted only when it is an absolute path to a regular file in a run folder (neither a link) that, resolved, is exactly
    `<runs root of repo>/<run id>/graph.sqlite` with a folder name of a run id's shape; any other value is a
    `ValueError`, and a caller never falls back to the live store."""
    value = environ.get(ENV)
    if not value:
        return None
    refused = ValueError(f"{ENV} is not a run's graph snapshot: {value}")
    try:
        if "\0" in value or not os.path.isabs(value):
            raise refused
        if not stat.S_ISREG(os.lstat(value).st_mode) or not stat.S_ISDIR(os.lstat(os.path.dirname(value)).st_mode):
            raise refused  # the file and the run's folder are themselves not links
        resolved = Path(value).resolve(strict=True)
        root = runs_root(repo).resolve(strict=True)
        if (resolved.name != SNAPSHOT or resolved.parent.parent != root or not graph_runs.is_run_id(resolved.parent.name)
                or not stat.S_ISREG(os.lstat(resolved).st_mode)):
            raise refused
    except (OSError, RuntimeError, ValueError):
        raise refused from None
    return resolved


def pin(cfg: Config, repo: Path, run: Run) -> None:
    """Build the graph at the run's fork commit and pin a copy of it to the run. Never raises, and does nothing with
    the graph off; each outcome is a `graph_built`, `graph_stale` and `graph_pinned` event."""
    if not cfg.graph.enabled:
        return
    try:
        _pin(cfg, Path(repo), run)
    except Exception as exc:  # fail open: a graph that cannot be pinned never stops a run
        _stale(run, f"{type(exc).__name__}: {exc}")
        _emit(run, "graph_pinned", commit=None, path=None, digest=None, cmd=_cmd())


def _cmd() -> str | None:
    try:
        return entry_command(sys.argv[0] if sys.argv else "", Path(agentflow.__file__).resolve().parent)
    except Exception:  # an odd argv or a missing module file: no command, no `{graph_cmd}`
        return None


def _emit(run: Run, etype: str, **data: object) -> None:
    try:
        run.emit(etype, **data)
    except Exception:  # the log is out of reach: the run goes on without this event
        pass


def _stale(run: Run, reason: str) -> None:
    _emit(run, "graph_stale", reason=" ".join(str(reason).split())[:REASON_MAX] or "unknown")


def _pin(cfg: Config, repo: Path, run: Run) -> None:
    base = run.state.get("base_sha")
    built = False
    if not isinstance(base, str) or not base:
        _stale(run, "the run has no fork commit to index")
    else:
        try:
            result = graph_build.build(repo, cfg, commit=base, download=False,
                                       deadline=time.monotonic() + cfg.graph.build_timeout_s)
        except graph_build.BuildError as exc:
            _stale(run, str(exc))
        except Exception as exc:
            _stale(run, f"{type(exc).__name__}: {exc}")
        else:
            built = True
            _emit(run, "graph_built", from_commit=result.previous, to_commit=result.commit, parsed=result.parsed,
                  cached=result.cached, resolved=result.resolved, runs_added=result.runs_added, ms=result.ms)
    commit, path, digest = _copy(cfg, repo, run, report=built)
    _emit(run, "graph_pinned", commit=commit, path=path, digest=digest, cmd=_cmd())


def _copy(cfg: Config, repo: Path, run: Run, *, report: bool) -> tuple[str | None, str | None, str | None]:
    """Copy the published store into the run's directory: `(commit, path, digest)`, all None when there is no usable
    store or the copy fails (a `graph_stale` says why, unless the build already did: `report` False)."""
    dest = run.dir / SNAPSHOT
    try:
        checkout = pack.checkout_root(repo)
        live = graph_store.path_for(pack.state_dir(repo))
        graph_store.open_read(live, checkout=checkout).close()  # the live store must pass the same checks a reader makes
        data = safeio.read_bytes(live, COPY_MAX)
        if data is None:
            raise graph_store.Unusable(f"no graph at {live}")
        safeio.replace_file(dest, data)  # a new regular file, opened without following a link, at mode 0600
        conn = graph_store.open_read(dest, checkout=checkout)
        try:
            commit = graph_store.meta(conn).get("commit") or None
        finally:
            conn.close()
        return commit, str(dest), hashlib.sha256(data).hexdigest()[:DIGEST_CHARS]
    except Exception as exc:
        if report:
            _stale(run, f"the index could not be copied: {exc}")
        _remove(dest, run)
        return None, None, None


def release(run: Run) -> None:
    """Remove the run's pinned file. Never raises. Only a regular file (by `lstat`: a link is left alone) whose folder
    is this run's own directory, directly under the runs root, is removed; anything else is left where it is."""
    try:
        _remove(run.dir / SNAPSHOT, run)
    except Exception:
        pass


def _remove(path: Path, run: Run) -> None:
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return
        folder = os.path.realpath(path.parent)
        if folder != os.path.join(os.path.realpath(runs_root(run.repo)), run.id) or folder != os.path.realpath(run.dir):
            return
        os.unlink(path)
    except (OSError, ValueError):
        return
