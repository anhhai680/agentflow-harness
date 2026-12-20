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

With the user's `workspace.graph` on and this repository's `graph.share` not `none`, a run that pinned a snapshot is
also pinned its cross-repository links: the workspace is relinked with this repository as its focus, under the same
deadline as the build, and the rows it provides, with its pairs and the repository rows they name
(`graph_links.slice_for`), are saved as `links.sqlite` in the run's directory (mode `0600`). That file, too, is never
rebuilt, refreshed or replaced, so a sibling that moves on never changes what the run sees. A relink that cannot finish
is a `graph_stale` event with a fixed `links: ...` reason (never the error's text or a sibling's value), and the run is
pinned the rows the links file already held for it, or none. `graph_pinned.links` holds the counts, None when the step
did not run.

`pin_copy` is the same pin with no build, for the `ask` record: it copies the store as it is, pins the links, and
returns a reason instead of emitting a `graph_stale`, because an ask with no graph has nothing to read.

`release` deletes both files, only ever regular files directly in the run's own directory.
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
from agentflow import agents, graph_build, graph_links, graph_runs, graph_store, graph_workspace, layers, pack, safeio, winpaths
from agentflow.state import Run, runs_root

if TYPE_CHECKING:
    from agentflow.config import Config

SNAPSHOT = "graph.sqlite"  # the pinned copy's file name, in the run's directory
ENV = agents.GRAPH_SNAPSHOT_ENV
COPY_MAX = 1 << 30  # the largest store a run pins (1 GiB): a bigger one is read through the live store's own commands
REASON_MAX = 300
DIGEST_CHARS = 16
_EXEC = 0o111


def entry_command(argv0: str, engine_dir: Path, *, windows: bool | None = None) -> str | None:
    """The absolute `agentflow` executable a session can run, or None.

    The first executable regular file of: `argv0` when its file name is `agentflow`; the `agentflow` console script
    beside the interpreter (`sys.executable`'s folder: a tool or venv install, started as `<python> .../flow.py` by
    the dashboard or the queue); this checkout's `bin/agentflow` (the engine directory's sibling). Else None. Pure
    apart from `os.stat` and reading `sys.executable`.

    On Windows (`windows` defaults to this platform) the file is `agentflow.exe` (a regular file is enough: there is
    no exec bit), the checkout's `bin/agentflow` script is not a candidate, and the path is returned with `/` for
    `\\` (`winpaths.forward_slashes`), the form `agents.GRAPH_CMD` takes."""
    windows = winpaths.is_windows() if windows is None else windows
    names = ("agentflow.exe",) if windows else ("agentflow",)
    candidates: list[str] = []
    if argv0 and Path(argv0).name in ("agentflow", *names):
        # a Windows console script can be started as `agentflow`: the file beside it is `agentflow.exe`
        candidates.append(os.path.abspath(argv0 + ".exe" if windows and Path(argv0).name == "agentflow" else argv0))
    executable = sys.executable or ""
    if executable and os.path.isabs(executable):
        candidates.extend(str(Path(executable).parent / name) for name in names)
    if not windows:
        candidates.append(str(Path(engine_dir).parent / "bin" / "agentflow"))
    for candidate in candidates:
        try:
            info = os.stat(candidate)
        except (OSError, ValueError):
            continue
        if stat.S_ISREG(info.st_mode) and (windows or info.st_mode & _EXEC):
            return winpaths.forward_slashes(candidate, windows=windows)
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


def links_path(run: Run) -> Path | None:
    """The run's pinned links file when `state["graph"]["links"]` holds its counts and it is a regular file (not a
    link) in the run's directory, else None."""
    pinned = run.state.get("graph")
    if not isinstance(pinned, dict) or not isinstance(pinned.get("links"), dict):
        return None
    path = run.dir / graph_links.RUN_FILE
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
        _emit(run, "graph_pinned", commit=None, path=None, digest=None, cmd=_cmd(), links=None)


def pin_copy(cfg: Config, repo: Path, run: Run) -> str | None:
    """Pin a copy of the live store to `run` with no build and no download (`agentflow ask`'s record): the store as it
    is is copied to the run's `graph.sqlite`, its links are pinned by `_links`' own gates, and one `graph_pinned` event
    says so, as `pin` does. Returns None, or one line saying why there is no copy; then whatever was written is
    removed and no `graph_pinned` is emitted. Never raises."""
    dest = run.dir / SNAPSHOT
    try:
        commit, path, digest = _copy_store(Path(repo), dest)
        links = _links(cfg, Path(repo), run, time.monotonic() + cfg.graph.build_timeout_s)
    except Exception as exc:
        _remove(dest, run)
        _remove(run.dir / graph_links.RUN_FILE, run)
        return " ".join(f"{type(exc).__name__}: {exc}".split())[:REASON_MAX]
    _emit(run, "graph_pinned", commit=commit, path=path, digest=digest, cmd=_cmd(), links=links)
    return None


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
    deadline = time.monotonic() + cfg.graph.build_timeout_s  # the build's, and then the relink's
    if not isinstance(base, str) or not base:
        _stale(run, "the run has no fork commit to index")
    else:
        try:
            result = graph_build.build(repo, cfg, commit=base, download=False, deadline=deadline)
        except graph_build.BuildError as exc:
            _stale(run, str(exc))
        except Exception as exc:
            _stale(run, f"{type(exc).__name__}: {exc}")
        else:
            built = True
            _emit(run, "graph_built", from_commit=result.previous, to_commit=result.commit, parsed=result.parsed,
                  cached=result.cached, resolved=result.resolved, runs_added=result.runs_added, ms=result.ms)
    commit, path, digest = _copy(cfg, repo, run, report=built)
    links = _links(cfg, repo, run, deadline) if path is not None else None
    _emit(run, "graph_pinned", commit=commit, path=path, digest=digest, cmd=_cmd(), links=links)


def _copy(cfg: Config, repo: Path, run: Run, *, report: bool) -> tuple[str | None, str | None, str | None]:
    """Copy the published store into the run's directory: `(commit, path, digest)`, all None when there is no usable
    store or the copy fails (a `graph_stale` says why, unless the build already did: `report` False)."""
    dest = run.dir / SNAPSHOT
    try:
        return _copy_store(repo, dest)
    except Exception as exc:
        if report:
            _stale(run, f"the index could not be copied: {exc}")
        _remove(dest, run)
        return None, None, None


def _copy_store(repo: Path, dest: Path) -> tuple[str | None, str, str]:
    """Copy the published store to `dest` and read it back: `(commit, path, digest)`. Raises when there is no usable
    store or the copy fails, and the caller removes what was written."""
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


def _user_file_readable() -> bool:
    try:
        layers.load_user_settings()
    except Exception:
        return False
    return True


def _links(cfg: Config, repo: Path, run: Run, deadline: float) -> dict | None:
    """Relink the workspace with this repository as its focus and save the rows it provides as the run's links:
    `{"rows": n, "repos": m}` (`m` the consuming repositories), or None when the step does not run (`graph.share`
    `none`, `workspace.graph` off or unreadable, this repository not among the members linked now) or the run's file
    cannot be written. Only rows of consumers linked now are pinned, so a row the links file still holds after a
    relink that did not finish is gated again. Never raises; each failure is one `graph_stale` with a fixed
    reason."""
    if cfg.graph.share == "none":
        return None
    if not graph_workspace.enabled():
        if not _user_file_readable():  # off or malformed both read False: only the second is worth an event
            _stale(run, "links: the user config file cannot be read")
        return None
    try:
        rid = graph_workspace.member_id(pack.checkout_root(repo))  # the id the links file uses for this repository
    except Exception:
        _stale(run, "links: this repository has no id to link")
        return None
    linked = graph_workspace.linked_ids()
    if rid not in linked:  # not in the workspace, past its cap, or its share read as `none`: nothing to pin
        return None
    try:
        result = graph_workspace.relink(rid, deadline=deadline)
    except graph_links.LinksBusy:
        _stale(run, "links: another relink is running")
    except graph_build.BuildError as exc:
        _stale(run, "links: timed out" if str(exc) == graph_build.TIMED_OUT else "links: the relink did not finish")
    except graph_store.Unusable:
        _stale(run, "links: the links file cannot be used")
    except Exception as exc:  # the type only: an error's text may quote a sibling's value or path
        _stale(run, f"links: the relink failed ({type(exc).__name__})")
    else:
        _skipped(run, getattr(result, "skipped", 0))
    try:
        held = graph_links.load(graph_links.links_path())
    except Exception:
        _stale(run, "links: the links file cannot be read")
        held = graph_links.EMPTY
    dest = run.dir / graph_links.RUN_FILE
    try:
        held = graph_links.http_gated(graph_links.restricted(held, linked), graph_workspace.allowed_calls())
        pinned = graph_links.slice_for(held, rid)  # held rows: re-gated now, HTTP rows by the lines declared now
        graph_links.save(dest, pinned, topology=False)  # a new file, mode 0600, renamed into place; a link there is replaced
    except Exception:
        _stale(run, "links: the run's links could not be written")
        _remove(dest, run)
        return None
    return {"rows": len(pinned.rows), "repos": len({row.consumer for row in pinned.rows})}


def _skipped(run: Run, count: object) -> None:
    """One `graph_stale` naming how many of the workspace's repositories the relink skipped (a store that is
    missing, damaged, of another schema or refused), as a count only: a note's text names a sibling."""
    if type(count) is int and count > 0:
        _stale(run, "links: 1 repository of the workspace was skipped" if count == 1
               else f"links: {count} repositories of the workspace were skipped")


def release(run: Run) -> None:
    """Remove the run's pinned files (the snapshot and the links). Never raises. Only a regular file (by `lstat`: a
    link is left alone) whose folder is this run's own directory, directly under the runs root, is removed; anything
    else is left where it is."""
    for name in (SNAPSHOT, graph_links.RUN_FILE):
        try:
            _remove(run.dir / name, run)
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
