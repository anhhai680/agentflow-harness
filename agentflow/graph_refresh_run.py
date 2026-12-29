"""The graph refresh pass (K9w): bring the indexes of the workspace's repositories (or of the repositories a starter
names) up to their base commits, in the background, within a small budget.

`graph_refresh.py` holds the pure rules (which repository is due, how many builds, the status record's shape). This
module acts on them: one `git rev-parse` per repository (`graph_git.base_commit`), a delta build of each repository
that moved (`graph_build`, never a download), one relink when anything was built, and a status record
(`refresh.json`) for `status` and the dashboard. A pass never fetches, never writes inside a checkout, never runs in an
agentflow run, and never stops on one repository's failure.

The three machine-wide files live in `<user state root>/graph/`, beside `links.sqlite`: `refresh.lock` (held by a pass
that is running), `refresh.json` (the last pass's status; untrusted when read back) and `refresh.log` (what a spawned
pass printed).

It runs as a script, started detached by `start`: `python graph_refresh_run.py [--repo PATH ...]`.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import json
import math
import os
import re
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

try:
    from agentflow import (
        graph_build,
        graph_git,
        graph_index_version,
        graph_links,
        graph_refresh,
        graph_store,
        graph_workspace,
        layers,
        pack,
        platform_compat,
        safeio,
    )
    from agentflow.config import load_config
except ImportError:  # run as a script: the repo root goes on sys.path, as in flow.py
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from agentflow import (
        graph_build,
        graph_git,
        graph_index_version,
        graph_links,
        graph_refresh,
        graph_store,
        graph_workspace,
        layers,
        pack,
        platform_compat,
        safeio,
    )
    from agentflow.config import load_config

LOCK, STATUS, LOG = "refresh.lock", "refresh.json", "refresh.log"
NOTES_MAX = 50  # notes a pass returns
_SHA = re.compile(r"[0-9a-f]{40}")
_HELD, _BUSY, _ABSENT = "held", "busy", "absent"  # what `_lock` yields


def graph_dir() -> Path:
    """The machine-wide graph folder, beside `links.sqlite`."""
    return pack.user_state_root() / "graph"


# --------------------------------------------------------------------------- the lock


@contextlib.contextmanager
def _lock(*, create: bool) -> Iterator[str]:
    """Try `refresh.lock` without waiting: yields `held` (this process holds it for the block), `busy` (another process
    does) or `absent` (`create` is off and there is no file). Nothing is followed through a symlink; `OSError` when the
    folder or the file cannot be used."""
    directory = graph_dir()
    if create:
        safeio.ensure_dir(directory)
    elif directory.is_symlink():
        raise safeio.SymlinkRefused(f"refusing to use a symlink at {directory}")
    flags = os.O_RDWR | (os.O_CREAT if create else 0)
    try:
        fd: int | None = platform_compat.open_nofollow(directory / LOCK, flags, 0o600, nonblock=True)
    except FileNotFoundError:
        fd = None
    if fd is None:
        yield _ABSENT
        return
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"{directory / LOCK} is not a regular file")
        try:
            platform_compat.lock(fd, blocking=False)
        except BlockingIOError:
            yield _BUSY
            return
        try:
            yield _HELD
        finally:
            platform_compat.unlock(fd)
    finally:
        os.close(fd)


def pass_running() -> bool:
    """Whether a pass holds the lock now: a try that releases it at once and makes no file. False when the lock cannot
    be used."""
    try:
        with _lock(create=False) as state:
            return state == _BUSY
    except OSError:
        return False


# --------------------------------------------------------------------------- the status file


def read_status() -> graph_refresh.Status | None:
    """The last pass's status, or None when there is none or it is not a well-formed record. Never raises: the file
    is untrusted, and a symlink, a huge file, odd bytes or a deeply nested document all read as no file."""
    try:
        raw = safeio.read_bytes(graph_dir() / STATUS, graph_refresh.STATUS_BYTES_MAX)
        if raw is None:
            return None
        return graph_refresh.parse_status(json.loads(raw.decode("utf-8")))
    except (OSError, ValueError, RecursionError, MemoryError):
        return None


def _clean(text: object) -> str:
    """One line of printable characters, cut to a note's length."""
    return "".join(ch if ch.isprintable() else " " for ch in str(text))[: graph_refresh.NOTE_MAX]


def _float(text: object) -> float | None:
    try:
        out = float(str(text))
    except (ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


# --------------------------------------------------------------------------- one repository


@dataclass
class _Entry:
    cand: graph_refresh.Candidate
    path: Path
    store: Path
    build: Callable[[], object] | None  # None: nothing to build (refused, or set up with an error)
    setup_error: str | None = None
    commit: str = ""  # what the store indexes now
    built_at: float | None = None
    dropped: int = 0


@dataclass(frozen=True)
class PassResult:
    built: tuple[str, ...]  # ids of the repositories built
    failed: tuple[str, ...]  # ids of the repositories that failed (a busy one is not a failure)
    relinked: bool
    notes: tuple[str, ...]


def _facts(path: Path, store: Path) -> tuple[str, float | None, int, bool]:
    """What the store at `store` says: the commit it indexes ("" when it has none, or is missing or unusable), its
    `built_at`, how many files the extractors cut or dropped, and whether another index version built it (its
    cached facts are then not trusted, so it is rebuilt at the same commit). The store is untrusted input; never
    raises."""
    try:
        conn = graph_store.open_read(store, checkout=pack.checkout_root(path))
    except Exception:
        return "", None, 0, False
    try:
        meta = graph_store.meta(conn)
        commit = meta.get("commit", "")
        return (
            commit if _SHA.fullmatch(commit) else "",
            _float(meta.get("built_at")),
            sum(graph_store.dropped(conn).values()),
            meta.get("index") != graph_index_version.index_version(),
        )
    except Exception:
        return "", None, 0, False
    finally:
        conn.close()


def _entry(ident: str, label: str, path: Path, store: Path, base_branch: str, build: Callable[[], object]) -> _Entry:
    base = graph_git.base_commit(path, base_branch)
    commit, built_at, dropped, stale = _facts(path, store)
    cand = graph_refresh.Candidate(ident, label, built_at, commit or None, base, stale=stale)
    return _Entry(cand, path, store, build, commit=commit, built_at=built_at, dropped=dropped)


def _refused(ident: str, label: str, path: Path, store: Path, note: str) -> _Entry:
    return _Entry(graph_refresh.Candidate(ident, label, None, None, None, note=note), path, store, None)


def _failed_setup(ident: str, label: str, path: Path, why: object) -> _Entry:
    cand = graph_refresh.Candidate(ident, label, None, None, None)
    return _Entry(cand, path, graph_store.path_for(pack.state_dir(path)), None, setup_error=_clean(why))


def _member_entry(place: graph_workspace.Placement) -> _Entry:
    member = place.member
    store = place.store if place.store is not None else graph_store.path_for(pack.state_dir(member.path))
    if place.note is not None:  # nothing is built where it would land in another member
        return _refused(member.id, member.label, member.path, store, place.note)
    try:
        settings = graph_workspace.settings_for(member)
        build = functools.partial(
            graph_build.build_with, member.path, settings, download=False, store=place.store)
        return _entry(member.id, member.label, member.path, store, settings.base_branch, build)
    except Exception as exc:
        why = exc if isinstance(exc, graph_build.BuildError) else f"{type(exc).__name__}: {exc}"
        return _failed_setup(member.id, member.label, member.path, why)


def _label(path: Path, ident: str) -> str:
    name = path.name
    return name if name and len(name) <= graph_workspace.LABEL_MAX and name.isprintable() else ident


def _repo_entry(path: Path) -> _Entry:
    """A repository a starter named: its own pack decides (`graph.enabled`), and it is built as `graph build` builds."""
    ident = graph_workspace.member_id(path)
    label = _label(path, ident)
    try:
        store = graph_store.path_for(pack.state_dir(path))
        config = pack.pack_config_path(path)
        if not config.is_file():
            return _refused(ident, label, path, store, f"{label}: it has no pack: it is not refreshed")
        cfg = load_config(config)
        if not cfg.graph.enabled:
            return _refused(ident, label, path, store, f"{label}: graph.enabled is off: it is not refreshed")
        build = functools.partial(graph_build.build, path, cfg, download=False)
        return _entry(ident, label, path, store, cfg.project.base_branch, build)
    except Exception as exc:
        return _failed_setup(ident, label, path, f"{type(exc).__name__}: {exc}")


def _entries(workspace_on: bool, repos: Sequence[Path], notes: list[str]) -> list[_Entry]:
    if workspace_on:
        placed, found_notes = graph_workspace.placements()
        notes.extend(found_notes)
        return [_member_entry(place) for place in placed if place.member.indexed]
    out: list[_Entry] = []
    seen: set[str] = set()
    for path in repos:
        entry = _repo_entry(Path(path))
        if entry.cand.id not in seen:
            seen.add(entry.cand.id)
            out.append(entry)
    return out


# --------------------------------------------------------------------------- the pass


def _auto() -> bool:
    """Whether `workspace.graph_refresh` is `auto` now; an unreadable user file is `off`."""
    try:
        return layers.load_user_settings().workspace.graph_refresh == "auto"
    except Exception:
        return False


def _row(entry: _Entry, built: bool, error: str | None, behind: int | None) -> graph_refresh.RepoStatus:
    cand = entry.cand
    error = entry.setup_error or error
    state = "failed" if entry.setup_error else graph_refresh.state_of(cand, built, error)
    return graph_refresh.RepoStatus(
        id=cand.id, label=cand.label, commit=entry.commit, built_at=entry.built_at, behind=behind, state=state,
        dropped=entry.dropped, note=_clean(cand.note or error or ""))


def _behind(entry: _Entry) -> int | None:
    base = entry.cand.base
    if base is None or not entry.commit:
        return None
    return 0 if base == entry.commit else graph_git.behind(entry.path, entry.commit, base)


def _write(status: graph_refresh.Status, notes: list[str]) -> None:
    try:
        safeio.write_text(graph_dir() / STATUS, json.dumps(graph_refresh.status_json(status), allow_nan=False))
    except Exception as exc:
        note = f"the status file could not be written: {_clean(exc)}"
        if note not in notes:
            notes.append(note)


def _pass(repos: Sequence[Path], clock: Callable[[], float], now: Callable[[], float]) -> PassResult:
    started, started_at = clock(), now()
    notes: list[str] = []
    if not _auto():
        return PassResult((), (), False, ())
    workspace_on = graph_workspace.enabled()
    entries = _entries(workspace_on, repos, notes)
    by_id = {e.cand.id: e for e in entries}
    errors: dict[str, str] = {}
    built: list[str] = []
    _write(graph_refresh.Status(
        True, started_at, None, tuple(_row(e, False, None, None) for e in entries)), notes)

    for cand in graph_refresh.due([e.cand for e in entries]):
        if not graph_refresh.may_build(len(built), clock() - started) or not _auto():
            break
        entry = by_id[cand.id]
        if entry.build is None:
            continue
        try:
            entry.build()  # no deadline: a started build runs to its end
            built.append(cand.id)
        except graph_build.BuildError as exc:
            errors[cand.id] = _clean(exc)
        except Exception as exc:
            errors[cand.id] = _clean(f"{type(exc).__name__}: {exc}")

    relinked = False
    if built and workspace_on:
        try:
            outcome = graph_workspace.relink(None)
            relinked = True
            notes.extend(outcome.notes)
        except graph_links.LinksBusy:
            notes.append("the links file is in use: it is relinked by a later pass")
        except Exception as exc:
            notes.append(f"the relink failed: {type(exc).__name__}: {_clean(exc)}")

    rows: list[graph_refresh.RepoStatus] = []
    for entry in entries:
        if entry.cand.id in built:
            entry.commit, entry.built_at, entry.dropped, _ = _facts(entry.path, entry.store)
        rows.append(_row(entry, entry.cand.id in built, errors.get(entry.cand.id), _behind(entry)))
    _write(graph_refresh.Status(False, started_at, now(), tuple(rows)), notes)
    failed = tuple(r.id for r in rows if r.state == "failed")
    return PassResult(tuple(built), failed, relinked, tuple(notes[:NOTES_MAX]))


def run_pass(
    repos: Sequence[Path] = (),
    *,
    environ: Mapping[str, str] | None = None,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], float] = time.time,
) -> PassResult | None:
    """One pass. None when it is refused in an agentflow run, or another pass holds the lock (or the lock cannot be
    used); an empty result, with no status written, when `workspace.graph_refresh` is `off`. Nothing escapes but
    `KeyboardInterrupt`."""
    if graph_refresh.refused_here(os.environ if environ is None else environ) is not None:
        return None
    try:
        with _lock(create=True) as state:
            if state != _HELD:
                return None
            try:
                return _pass(repos, clock, now)
            except Exception as exc:  # nothing escapes a pass but an interrupt
                return PassResult((), (), False, (_clean(f"the pass failed: {type(exc).__name__}: {exc}"),))
    except OSError:
        return None


def start(repos: Sequence[Path]) -> bool:
    """Spawn a detached pass (`python graph_refresh_run.py --repo=PATH ...`, a new session, its output appended to
    `refresh.log`) and return True; False, and nothing spawned, when it is refused in a run, the user file does not
    load, `workspace.graph_refresh` is not `auto`, `workspace.graph` is off with no `repos`, or a pass is running.
    Never raises."""
    try:
        if graph_refresh.refused_here(os.environ) is not None:
            return False
        workspace = layers.load_user_settings().workspace
        if workspace.graph_refresh != "auto" or not (workspace.graph or repos) or pass_running():
            return False
        safeio.ensure_dir(graph_dir())
        log = safeio.open_append(graph_dir() / LOG)
        try:
            subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), *(f"--repo={p}" for p in repos)],
                cwd=graph_dir(), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                **platform_compat.detach_options())
        finally:
            log.close()  # the child has its own copy
        return True
    except Exception:
        return False


def main(argv: Sequence[str]) -> int:
    """`--repo PATH` (repeatable): one pass, one line for each repository, then the notes. 0 when it ran or another
    pass holds the lock, 2 when it is refused in a run."""
    from agentflow.doctor import printable

    parser = argparse.ArgumentParser(prog="graph_refresh_run", description="One graph refresh pass.")
    parser.add_argument("--repo", action="append", default=[], metavar="PATH", help="a repository to refresh")
    args = parser.parse_args(list(argv))
    if (why := graph_refresh.refused_here(os.environ)) is not None:
        print(f"graph refresh: not run: {why}")
        return 2
    result = run_pass([Path(p) for p in args.repo])
    if result is None:
        print("graph refresh: not run: another pass holds the lock, or the lock cannot be used")
        return 0
    status = read_status()
    print(f"graph refresh: {time.strftime('%Y-%m-%dT%H:%M:%S')}: built {len(result.built)}, "
          f"failed {len(result.failed)}, {'relinked' if result.relinked else 'not relinked'}")
    for row in status.repos if status is not None else ():
        tail = f" ({printable(row.note)})" if row.note else ""
        print(f"{printable(row.label)}: {row.state}{tail}")
    for note in result.notes:
        print(f"note: {printable(note)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
