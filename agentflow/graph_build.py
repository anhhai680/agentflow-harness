"""Build the knowledge graph of one commit as a delta over the last snapshot, parsing only the blobs that changed.

`build` indexes the base branch's commit (`origin/<base_branch>`, else the local branch) or the commit it is given.
It holds `<graph dir>/build.lock` before it touches the store (`graph_store.begin` removes every temp file beside the
store, so a second builder must be refused first), copies the published store into a temp file, applies what changed
and swaps the copy in with `graph_store.publish`. Any failure discards the copy, so the old snapshot stays readable;
an expected one is a `BuildError` with a one-line message, never a traceback.

The steps, in order:

1. **The change list.** `git diff-tree` between the stored commit and the new one. When git cannot diff them (the old
   commit was rewritten and pruned), the new tree is compared with the stored rows by blob id and mode. A first
   build, a `full` one (a repair from a new schema, keeping nothing) and one whose settings (`graph.exclude`,
   `graph.max_file_kb`, the doc roots, the repository id, the index version (`graph_index_version`), whose selection and resolution rules
   may differ) differ from the last build's take every listed path.
2. **`.gitignore`.** When a commit changes any ignore file, the tree's ignore files are taken shallowest first, and
   one in a folder the shallower files ignore (`generated/.gitignore` under a `generated/` pattern) is never read, as
   git never loads it (a pattern that matches the ignore file itself, such as `.*`, does not stop git loading it); the others are read from their blobs (or kept from the store when unchanged). One over
   `graph_ignore.MAX_FILE_BYTES` is never read: it is stored as `OVER_CAP`, and every path below its folder is judged
   ignored, as for the other caps (`graph_ignore` fails closed). When the set of texts moved, every listed path is judged again and those whose state moved join the change list; otherwise only
   the changed paths are judged. A path that is not `indexed` (ignored, secret, vendored, excluded, a symlink or a
   submodule) is never read.
3. **Facts.** A changed blob's facts come from the cache by blob id, language and extractor version, else from the
   parser worker, which runs in a child process; nothing in the repository is ever executed.
4. **Resolution.** Every changed path, and every path that wants a key a changed path provided before or provides now,
   is resolved again from stored facts. An affected path is never re-read, whatever its key set did. A C# file's
   conventional routes are made from other files' conventions, so a changed file's keys are completed with `derived_keys` before any path is resolved, and each other
   file's after it is resolved: the stored keys become `provided` plus `derived_keys`, and when they differ from what the file provided before, the
   `http:` and `httpseg:` keys of both sets are collected. After the loop, the paths that want any of those and were not
   resolved after the last such change are resolved once more: one wave, which never starts another.

5. **Context.** The backlog file and the lessons file become item and lesson nodes (`graph_backlog`), and every
   finished run in the state dir becomes a run node with its answers, pull request and touched files (`graph_runs`).
   A run's nodes are keyed by the pseudo-path `/runs/<id>`, read once (when its `state.json` first says it is
   terminal) and kept until its folder is gone.

**The deadline.** A caller may pass `deadline`, a `time.monotonic()` value (a run's start gives its build
`graph.build_timeout_s`). It is checked for each blob read, each path resolved and each run read; past it the build
raises `BuildError(TIMED_OUT)`, so the copy is discarded and the published store stays as it was.

A blob git fails to give (`graph_git.ReadFailed`: git failed or timed out, or the object is not in the store) is a
`BuildError`, never data: storing it as "not read" would be a verdict no later build revisits, since the blob id
does not change. A full disk or a failed `COMMIT` (`sqlite3.OperationalError`, `OSError`) is a `BuildError` too.

**When the parser starts, and what is extracted again.** Each `files` row records the extractor version its facts
came from (`""` when no extractor gave a verdict: `no_grammar`, `parser_unavailable`), and `meta.languages` records
the versions the last build's parser offered (trusted only for the same index version and where its extractor part
equals `EXTRACTOR_VERSIONS`, or where it is `COARSE_VERSION`). Every worker offers each source language either exactly
(`<extractor>+<grammar>`) or coarsely (`COARSE_VERSION`, read by line pattern). The parser starts when a changed blob
has no cached facts under those versions, or when a *parse candidate* (an indexed row, or an unparsed one the parser
failed on) records another version than that map for its language, or is a coarse row of a `SYNTAX_LANGS` language:
a language the last parser did not offer, a grammar that came later, may be offered now. Once it runs, every
candidate whose language it offers at another version is extracted again, except that exact facts never give way to
coarse ones: a machine that lost its grammars keeps its exact rows until their blobs change. A language it does not
offer keeps its stored facts. On a machine that lacks a grammar, a repository with files in that language so starts
the parser once per build to look again, and parses nothing when the grammar is still missing. The parser tries the
`uv` worker only when a queued blob or a candidate is in `SYNTAX_LANGS`; otherwise it starts the stdlib worker, which
offers the same versions for every other language, so such a repository never waits on uv or the network. Every edge
resolved from coarse facts is `heuristic`.

**The store.** A store the repository could have written (`paths.state_dir` inside its checkout) is refused before
anything is made; one whose `quick_check` fails is not copied, and the build starts from a new schema. A damaged
page the build meets anyway is a `BuildError` (`sqlite3.DatabaseError`), never a traceback. Each build records
`meta.link_digest` (`graph_store.link_digest`), so a workspace relink can skip a repository whose offer and ask
did not move.

**The inputs.** A build reads `Settings`, not a `Config`: `build` takes them from a loaded pack (`Settings.of`) once
`graph.enabled` holds, and `build_with(repo, Settings.engine(repo))` builds a repository with no pack from the engine
defaults, writing nothing in its checkout.
"""

from __future__ import annotations

import contextlib
import json
import os
import itertools
import posixpath
import sqlite3
import stat
import time
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from agentflow import (detect, graph_backlog, graph_git, graph_index_version, graph_parse, graph_runs, graph_store,
                       layers, lessons, pack, platform_compat, safeio)
from agentflow.graph_git import Entry
from agentflow.graph_ignore import MAX_FILE_BYTES as IGNORE_MAX_BYTES
from agentflow.graph_ignore import OVER_CAP, Ignore
from agentflow.graph_model import (
    EXTRACTOR_VERSIONS,
    LANGUAGES,
    NOTE_MAX,
    SYNTAX_LANGS,
    Facts,
    empty,
    gw_key,
    is_coarse,
    node_id,
)
from agentflow.graph_report import DISABLED, language_states
from agentflow.graph_resolve import Resolved, derived_keys, derived_wants, file_node, provided, resolve, resolved_calls, wanted
from agentflow.graph_select import parses, state
from agentflow.graph_store import HAS_NODES, FileRow, run_source
from agentflow.state import TERMINAL, replay, runs_root

if TYPE_CHECKING:
    from agentflow.config import Config

LOCK = "build.lock"
TIMED_OUT = "timed out"  # the message of the `BuildError` a build past its deadline raises
NOTES_MAX = 50
SNIFF_BYTES = 8000  # a NUL among a file's first bytes makes it binary: a file node, never parsed
PROVIDERS_CACHE_MAX = 100_000  # provider lookups one build keeps; past it the cache starts again empty
TOO_BIG, BINARY = "over_max_file_kb", "binary"  # the notes of a file over `graph.max_file_kb` and of a binary one
_REGULAR = ("100644", "100755")
_NO_VERDICT = frozenset({"no_grammar", "parser_unavailable"})  # stored with version "": tried again by a later parser
_PARSE_FAILED = _NO_VERDICT | {"too_large", "parser_timeout", "parser_memory", "parser_crashed", "parser_reply"}
_NOT_PATHS = ("spec_file", "done_status")  # `project.docs` keys whose values are a pattern, not a path


class BuildError(Exception):
    """A build that cannot run or finish for an expected reason; its message is one line for a person."""


@dataclass(frozen=True)
class Result:
    commit: str
    previous: str | None  # the commit the store was built at before, None for a first or `full` build
    full: bool  # every listed path was handled, not only the changed ones
    parsed: int  # blobs handed to the parser
    cached: int  # blobs whose facts came from the cache
    resolved: int  # paths whose nodes and edges were made again
    removed: int  # paths that had nodes and have none now
    left_out: dict[str, int]  # `files` rows by state, for every state but `indexed` and `unparsed`
    languages: dict[str, str]  # each language a file with nodes has: "exact", "coarse" or "not parsed"
    notes: tuple[str, ...]
    ms: int
    runs_added: int = 0  # finished runs given nodes this build
    runs_dropped: int = 0  # runs whose folder is gone and whose nodes were removed


def doc_roots(docs: Mapping[str, object]) -> tuple[str, ...]:
    """The folders `project.docs` names: each value's directory part (its folder when it names a file)."""
    roots: set[str] = set()
    for key, value in docs.items():
        if key in _NOT_PATHS or not isinstance(value, str) or "{" in value:
            continue
        text = value.strip().strip("/")
        path = posixpath.normpath(text) if text else ""
        if "." in posixpath.basename(path):
            path = posixpath.dirname(path)
        if path and path != "." and not path.startswith(".."):
            roots.add(path)
    return tuple(sorted(roots))


def _target(repo: Path, base_branch: str, commit: str | None) -> str:
    if commit is not None:
        if not graph_git.is_commit(repo, commit):
            raise BuildError(f"{commit!r} is not the full id of a commit in this repository")
        return commit
    found = graph_git.base_commit(repo, base_branch)
    if found is None:
        raise BuildError(f"no commit to index: neither origin/{base_branch} nor {base_branch} names one")
    return found


@contextlib.contextmanager
def _locked(directory: Path) -> Iterator[None]:
    """Hold `<directory>/build.lock` (made `0700` and `0600`); `BuildError` at once when another build holds it."""
    try:
        if directory.is_symlink():
            raise safeio.SymlinkRefused(f"refusing to use a symlink at {directory}")
        safeio.ensure_dir(directory.parent)
        with contextlib.suppress(FileExistsError):
            os.mkdir(directory, 0o700)
        if directory.is_symlink() or not directory.is_dir():
            raise safeio.SymlinkRefused(f"{directory} is not a directory")
        fd = platform_compat.open_nofollow(directory / LOCK, os.O_RDWR | os.O_CREAT, 0o600, nonblock=True)
    except OSError as exc:
        raise BuildError(f"cannot lock the graph directory {directory}: {exc}") from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise BuildError(f"{directory / LOCK} is not a regular file")
        try:
            platform_compat.lock(fd, blocking=False)
        except BlockingIOError:
            raise BuildError("another build is running") from None
        except OSError as exc:  # a filesystem that cannot lock (`ENOLCK`, `EOPNOTSUPP`)
            raise BuildError(f"cannot lock {directory / LOCK}: {exc}") from exc
        yield
    finally:
        os.close(fd)


@dataclass(frozen=True)
class Settings:
    """What a build reads of a repository's config: a value, so a repository with no pack can be built too."""

    base_branch: str
    docs: Mapping[str, object]  # `project.docs`, whose folders are the doc roots
    exclude: tuple[str, ...]  # `graph.exclude`
    max_file_kb: int  # `graph.max_file_kb`
    backlog_path: str  # the backlog file of a `backlog` work source, else ""
    cfg: Config | None = field(default=None, compare=False, repr=False)  # picks the forge a run's PR URLs are read with

    @classmethod
    def of(cls, cfg: Config) -> Settings:
        """The settings of a loaded pack."""
        source = cfg.work_source
        return cls(
            base_branch=cfg.project.base_branch, docs=cfg.project.docs, exclude=tuple(cfg.graph.exclude),
            max_file_kb=cfg.graph.max_file_kb,
            backlog_path=source.path if source is not None and source.kind == "backlog" else "", cfg=cfg,
        )

    @classmethod
    def engine(cls, repo: Path) -> Settings:
        """The settings of a repository with no pack: the engine defaults (the user file may set none of these keys,
        and no starter is named), the base branch `detect.default_branch` finds, and no backlog."""
        merged, _ = layers.merge(layers.base_layers(None))
        graph = merged.get("graph") if isinstance(merged.get("graph"), dict) else {}
        project = merged.get("project") if isinstance(merged.get("project"), dict) else {}
        docs = project.get("docs") if isinstance(project.get("docs"), dict) else {}
        exclude = graph.get("exclude") if isinstance(graph.get("exclude"), list) else []
        kb = graph.get("max_file_kb")
        return cls(
            base_branch=detect.default_branch(Path(repo))[0], docs=dict(docs),
            exclude=tuple(str(pattern) for pattern in exclude),
            max_file_kb=kb if type(kb) is int and kb > 0 else 512, backlog_path="",
        )


def build(repo: Path, cfg: Config, *, full: bool = False, download: bool = True, commit: str | None = None,
          deadline: float | None = None) -> Result:
    """Index `commit` (default: the base branch's) into the repository's store; see the module docstring.

    `deadline` is a `time.monotonic()` value: a build still working past it raises `BuildError(TIMED_OUT)`."""
    if not cfg.graph.enabled:
        raise BuildError(DISABLED)
    return build_with(repo, Settings.of(cfg), full=full, download=download, commit=commit, deadline=deadline)


def build_with(repo: Path, settings: Settings, *, full: bool = False, download: bool = True,
               commit: str | None = None, deadline: float | None = None, store: Path | None = None) -> Result:
    """`build` from `settings`, whatever `graph.enabled` says: the caller decided the repository is built. The store
    is `store` when given (the path a workspace member's placement was checked at), else at `pack.state_dir`'s place
    (the default for a repository with no pack); nothing is written in the checkout."""
    started = time.monotonic()
    if not graph_store.fts5_available():
        raise BuildError("this Python's SQLite has no FTS5: use a Python whose SQLite has FTS5")
    repo = Path(repo)
    target = _target(repo, settings.base_branch, commit)
    store = Path(store) if store is not None else graph_store.path_for(pack.state_dir(repo))
    checkout = pack.checkout_root(repo)
    try:  # before the lock: nothing is made inside the checkout
        graph_store.outside(store, checkout)
    except graph_store.Unusable as exc:
        raise BuildError(f"cannot build: {exc}") from exc
    with _locked(store.parent):
        try:
            conn, temp = graph_store.begin(store, fresh=full, checkout=checkout)
        except (graph_store.Unusable, OSError, sqlite3.DatabaseError) as exc:
            raise BuildError(f"cannot start a build of {store}: {exc}") from exc
        try:
            try:
                result = _Build(repo, settings, conn, target, fresh=full, download=download, deadline=deadline).run(started)
                graph_store.publish(conn, temp, store)
            except graph_git.ReadFailed as exc:
                raise BuildError(f"git could not read a blob of {target[:12]}: {exc}") from exc
            except (OSError, sqlite3.DatabaseError) as exc:  # a directory at the store path, a full disk, a bad page
                raise BuildError(f"cannot write the index at {store}: {exc}") from exc
        except BaseException:
            graph_store.discard(conn, temp)
            raise
    return result


def endpoint_rows(repo_id: str, path: str, facts: Facts | None) -> list[graph_store.StoredEndpoint]:
    """The `endpoints` rows of a file: one for each Envoy endpoint in its facts, naming the route node `resolve` makes for it."""
    if facts is None:
        return []
    return [graph_store.StoredEndpoint(node_id(repo_id, "route", path, gw_key(e.match, e.prefix)), path, e.line, e.match, e.prefix,
                                       e.rewrite, e.cluster) for e in facts.endpoints]


class _Index:
    """`graph_resolve.Index` over the store: this build's facts first, then the cached facts of unchanged rows."""

    def __init__(self, conn, rows: Mapping[str, FileRow], fresh: Mapping[str, Facts | None],
                 versions: Mapping[str, str]) -> None:
        self.conn, self.rows, self.fresh, self.versions = conn, rows, fresh, versions
        self._facts: dict[str, Facts | None] = {}
        self._providers: dict[str, list[str]] = {}
        self.conv_cache: dict = {}  # `graph_resolve.convention_routes`' memo

    def forget(self) -> None:
        """Drop the provider cache: keys were stored since it was filled (`_Build._derive`)."""
        self._providers.clear()
        self.conv_cache.clear()

    def providers(self, key: str) -> Sequence[str]:
        found = self._providers.get(key)
        if found is None:
            if len(self._providers) >= PROVIDERS_CACHE_MAX:
                self._providers.clear()  # a cache only: a key asked again is read from the store again
            found = self._providers[key] = graph_store.providers(self.conn, key)
        return found

    def facts(self, path: str) -> Facts | None:
        if path in self.fresh:
            return self.fresh[path]
        if path not in self._facts:
            row = self.rows.get(path)
            indexed = row is not None and row.state == "indexed"
            self._facts[path] = graph_store.facts(self.conn, row.blob, row.lang, row.version) if indexed else None
        return self._facts[path]

    def coarse(self, path: str) -> bool:
        """Whether the facts of `path` came from the coarse extractor: the version this build recorded, else the row's."""
        if path in self.versions:
            return is_coarse(self.versions[path])
        row = self.rows.get(path)
        return row is not None and is_coarse(row.version)


def _again(stored: str, offered: str) -> bool:
    """Whether a parse candidate stored at version `stored` is extracted again by a parser that offers `offered`: when
    they differ, except that exact facts never give way to coarse ones (a machine that lost its grammars)."""
    return stored != offered and not (is_coarse(offered) and stored and not is_coarse(stored))


def _judged(state_name: str) -> str:
    """A row's state as `graph_select.state` gives it: `unparsed` is an indexed path the parser did not read."""
    return "indexed" if state_name == "unparsed" else state_name


class _Build:
    """One build's working state over the temp copy of the store."""

    def __init__(self, repo: Path, given: Settings, conn, commit: str, *, fresh: bool, download: bool,
                 deadline: float | None = None) -> None:
        self.repo, self.conn, self.commit, self.fresh_store, self.download = repo, conn, commit, fresh, download
        self.deadline = deadline
        self.repo_id = pack.repo_id(pack.checkout_root(repo))
        self.doc_roots = doc_roots(given.docs)
        self.limit = given.max_file_kb * 1024
        self.backlog_path = given.backlog_path
        self.cfg = given.cfg
        self.exclude = Ignore({"": "\n".join(given.exclude)})
        self.settings = json.dumps({"exclude": list(given.exclude), "max_file_kb": given.max_file_kb,
                                    "doc_roots": list(self.doc_roots), "repo_id": self.repo_id,
                                    "backlog": self.backlog_path,
                                    "index": graph_index_version.index_version()}, sort_keys=True)
        self.meta = graph_store.meta(conn)
        self.rows = graph_store.files(conn)  # as the last snapshot left them
        self.changed: dict[str, Entry | None] = {}  # None: deleted
        self.old_keys: dict[str, set[str]] = {}
        self.fresh: dict[str, Facts | None] = {}  # the paths given nodes this build, with their facts (None: unparsed)
        self.versions: dict[str, str] = {}  # the extractor version of each path indexed this build
        self.queue: list[tuple[str, Entry, str]] = []  # (path, entry, language) to extract
        self.notes: list[str] = []
        self.file_notes: list[str] = []
        self.parsed = self.cached = self.removed = 0
        self.runs_added = self.runs_dropped = 0
        self.left_out_now = False  # a path that had nodes is left out now: its words leave the search index too
        self._listed: dict[str, Entry] | None = None
        self.resolved_paths: set[str] = set()  # the paths `_resolve` made nodes for this build

    def _check_deadline(self) -> None:
        if self.deadline is not None and time.monotonic() > self.deadline:
            raise BuildError(TIMED_OUT)

    def run(self, started: float) -> Result:
        previous = self.meta.get("commit") or None
        everything = self.fresh_store or previous is None or self.meta.get("settings") != self.settings
        self._change_list(previous, everything)
        ignore = self._ignore_files(everything)
        for path in sorted(self.changed):
            self._place(path, ignore)
        offered = self._extract()
        resolved = self._resolve()
        self._context_files()
        self._runs()
        graph_store.set_meta(self.conn, commit=self.commit, built_at=f"{time.time():.0f}", engine=pack.ENGINE_VERSION,
                             index=graph_index_version.index_version(),
                             languages=json.dumps(offered, sort_keys=True), settings=self.settings,
                             link_digest=graph_store.link_digest(self.conn))
        graph_store.prune_facts(self.conn)
        if self.left_out_now:
            graph_store.purge_search(self.conn)
        final = graph_store.files(self.conn)
        left_out = Counter(row.state for row in final.values() if row.state not in HAS_NODES)
        notes = [*self.notes, *sorted(self.file_notes), *ignore.notes, *self.exclude.notes]
        if len(notes) > NOTES_MAX:
            notes = [*notes[: NOTES_MAX - 1], f"{len(notes) - NOTES_MAX + 1} more note(s)"]
        return Result(
            commit=self.commit, previous=previous, full=everything, parsed=self.parsed, cached=self.cached,
            resolved=resolved, removed=self.removed, left_out=dict(sorted(left_out.items())),
            languages=language_states(final.values(), offered),
            notes=tuple(notes), ms=int((time.monotonic() - started) * 1000),
            runs_added=self.runs_added, runs_dropped=self.runs_dropped,
        )

    # --- 1. what changed ---

    def _listing(self) -> dict[str, Entry]:
        if self._listed is None:
            got = graph_git.listing(self.repo, self.commit)
            if got is None:
                raise BuildError(f"git cannot list the tree of {self.commit[:12]}")
            self._listed = {entry.path: entry for entry in got[0]}
            self.notes.extend(got[1])
        return self._listed

    def _mark(self, path: str, entry: Entry | None) -> None:
        """`path` joins the change list; the keys it provided are kept first, for the paths that wanted them."""
        if path in self.rows and path not in self.old_keys:
            self.old_keys[path] = graph_store.provided_by(self.conn, path)
        self.changed[path] = entry

    def _change_list(self, previous: str | None, everything: bool) -> None:
        diff = None
        if not everything and previous != self.commit:
            diff = graph_git.changes(self.repo, previous, self.commit)
        if diff is not None:
            for change in diff[0]:
                self._mark(change.path, None if change.new is None else Entry(change.path, change.mode, change.new))
            self.notes.extend(diff[1])
            return
        if not everything and previous == self.commit:
            return
        listed = self._listing()
        for path, entry in listed.items():
            row = self.rows.get(path)
            if everything or row is None or (row.blob, row.mode) != (entry.blob, entry.mode):
                self._mark(path, entry)
        for path in self.rows:
            if path not in listed:
                self._mark(path, None)

    # --- 2. the ignore files, and judging the paths again ---

    def _ignore_files(self, everything: bool) -> Ignore:
        """The ignore files of the commit, kept in the store; every path judged again when their texts moved."""
        stored = graph_store.ignore_files(self.conn)
        if not everything and not any(posixpath.basename(path) == ".gitignore" for path in self.changed):
            return Ignore(stored)
        listed = self._listing()
        found = sorted((path for path, entry in listed.items()
                        if posixpath.basename(path) == ".gitignore" and entry.mode in _REGULAR),
                       key=lambda path: (path.count("/"), path))
        texts: dict[str, str] = {}
        for _, level in itertools.groupby(found, key=lambda path: path.count("/")):
            above = Ignore(texts)  # the shallower files: git loads no ignore file in a folder they ignore
            loaded = [path for path in level if not above.folder_ignored(posixpath.dirname(path))]
            unread = [path for path in loaded if path in self.changed or posixpath.dirname(path) not in stored]
            blobs = [listed[path].blob for path in unread]
            got = dict(graph_git.read_blobs(self.repo, blobs, IGNORE_MAX_BYTES)) if blobs else {}
            for path in loaded:
                directory = posixpath.dirname(path)
                if path not in unread:
                    texts[directory] = stored[directory]
                elif (data := got.get(listed[path].blob)) is None:
                    texts[directory] = OVER_CAP  # never read: every path below its folder is judged ignored, with a note
                else:
                    texts[directory] = data.decode("utf-8", "replace")
        moved = False
        for directory in sorted({*stored, *texts}):
            if stored.get(directory) != texts.get(directory):
                graph_store.set_ignore_file(self.conn, directory, texts.get(directory))
                moved = True
        ignore = Ignore(texts)
        if moved and not everything:
            for path, entry in listed.items():
                row = self.rows.get(path)
                if path not in self.changed and (row is None or _judged(row.state) != self._state(path, entry, ignore)):
                    self._mark(path, entry)
        return ignore

    def _state(self, path: str, entry: Entry, ignore: Ignore) -> str:
        return state(path, entry.mode, ignore=ignore, exclude=self.exclude)

    # --- 3. each changed path: dropped, left out, a file node, or queued for its facts ---

    def _place(self, path: str, ignore: Ignore) -> None:
        entry, row = self.changed[path], self.rows.get(path)
        had_nodes = row is not None and row.state in HAS_NODES
        if entry is None:
            graph_store.drop_file(self.conn, path)
            self.removed += had_nodes
            return
        verdict = self._state(path, entry, ignore)
        if verdict != "indexed":
            graph_store.drop_file(self.conn, path)
            graph_store.put_file(self.conn, FileRow(path, entry.blob, entry.mode, "", verdict, "", ""))
            self.removed += had_nodes
            self.left_out_now |= had_nodes
            return
        lang = parses(path, self.doc_roots)
        if lang is None:
            self._unparsed(path, entry, "", "", "")
        else:
            self.queue.append((path, entry, lang))

    def _unparsed(self, path: str, entry: Entry, lang: str, version: str, note: str) -> None:
        graph_store.put_file(self.conn, FileRow(path, entry.blob, entry.mode, lang, "unparsed", version, note))
        self.fresh[path] = None
        if note:
            self.file_notes.append(f"{path}: {note}")

    def _indexed(self, path: str, entry: Entry, lang: str, version: str, facts: Facts) -> None:
        note = "; ".join(facts.notes)[:NOTE_MAX]
        graph_store.put_file(self.conn, FileRow(path, entry.blob, entry.mode, lang, "indexed", version, note))
        self.fresh[path] = facts
        self.versions[path] = version

    def _known(self) -> dict[str, str]:
        """The versions the last build's parser offered, where this engine can trust them; {} otherwise. A version is
        trusted when its extractor part equals `EXTRACTOR_VERSIONS`, or when it is `COARSE_VERSION`."""
        if self.meta.get("index") != graph_index_version.index_version():
            return {}
        try:
            raw = json.loads(self.meta.get("languages", "{}"))
        except (ValueError, RecursionError):
            return {}
        if not isinstance(raw, dict):
            return {}
        return {lang: version for lang, version in raw.items()
                if lang in LANGUAGES and isinstance(version, str)
                and (is_coarse(version) or version.split("+")[0] == EXTRACTOR_VERSIONS.get(lang))}

    def _candidates(self) -> list[FileRow]:
        """The unchanged rows whose facts a parser gave or could give: indexed, or unparsed after a parser failure."""
        return [row for path, row in sorted(self.rows.items()) if path not in self.changed and row.lang
                and (row.state == "indexed" or (row.state == "unparsed" and row.note in _PARSE_FAILED))]

    def _extract(self) -> dict[str, str]:
        """Give every queued path its facts; the versions this build's parser offered (or, unstarted, the last one's)."""
        known = self._known()
        hits: dict[str, Facts] = {}
        for path, entry, lang in self.queue:
            version = known.get(lang)
            found = graph_store.facts(self.conn, entry.blob, lang, version) if version is not None else None
            if found is not None:
                hits[path] = found
        candidates = self._candidates()
        # a coarse row of a language tree-sitter parses always looks again: its grammar may have arrived
        start = len(hits) < len(self.queue) or any(row.version != known.get(row.lang)
                                                    or (row.lang in SYNTAX_LANGS and is_coarse(row.version))
                                                    for row in candidates)
        # Only the tree-sitter languages need the uv worker's grammars: without them the stdlib worker offers the same
        # versions, and a build never waits on uv (or the network) for a repository it gains nothing from.
        uv = any(lang in SYNTAX_LANGS for _, _, lang in self.queue) or any(row.lang in SYNTAX_LANGS for row in candidates)
        parsing = graph_parse.Parser(download=self.download, uv=uv) if start else contextlib.nullcontext()
        with parsing as parser:
            offered = dict(parser.languages) if parser is not None else known
            for row in candidates:
                if row.lang in offered and _again(row.version, offered[row.lang]):
                    entry = Entry(row.path, row.mode, row.blob)
                    self._mark(row.path, entry)
                    self.queue.append((row.path, entry, row.lang))
            reuse = {lang for lang, version in offered.items() if known.get(lang) == version}
            for (path, entry, lang), data in self._read(self.queue):
                if data is None:
                    self._unparsed(path, entry, lang, "", TOO_BIG)
                elif b"\0" in data[:SNIFF_BYTES]:
                    self._unparsed(path, entry, lang, "", BINARY)
                else:
                    self._facts(parser, path, entry, lang, data, offered, hits if lang in reuse else {})
        return offered

    def _read(self, queue: Sequence[tuple[str, Entry, str]]) -> Iterator[tuple[tuple[str, Entry, str], bytes | None]]:
        """Each queued item with its blob's bytes (None: over `max_file_kb`), from one `read_blobs`."""
        by_blob: dict[str, list[tuple[str, Entry, str]]] = {}
        for item in queue:
            by_blob.setdefault(item[1].blob, []).append(item)
        if not by_blob:
            return
        for blob, data in graph_git.read_blobs(self.repo, list(by_blob), self.limit):
            self._check_deadline()
            for item in by_blob.pop(blob, ()):
                yield item, data
        if by_blob:  # `read_blobs` answers for every id it is given; an id it skipped is a failed read, not data
            raise graph_git.ReadFailed(f"no answer for blob {next(iter(by_blob))}")

    def _facts(self, parser, path: str, entry: Entry, lang: str, data: bytes, offered: Mapping[str, str],
               hits: Mapping[str, Facts]) -> None:
        version = offered.get(lang)
        if version is None:
            self._unparsed(path, entry, lang, "", "no_grammar")
            return
        facts = hits.get(path) or graph_store.facts(self.conn, entry.blob, lang, version)
        if facts is not None:
            self.cached += 1
        else:
            facts = parser.parse(path, lang, data) if parser is not None else empty(lang, "parser_unavailable")
            self.parsed += parser is not None
            failed = facts.notes[0] if len(facts.notes) == 1 and facts.notes[0] in _PARSE_FAILED else None
            if failed is not None and facts == empty(lang, failed):
                self._unparsed(path, entry, lang, "" if failed in _NO_VERDICT else version, failed)
                return
            graph_store.put_facts(self.conn, entry.blob, lang, version, facts)
            self.file_notes.extend(f"{path}: {note}" for note in facts.notes)
        self._indexed(path, entry, lang, version, facts)

    # --- 4. keys and resolution ---

    def _resolve(self) -> int:
        """Set the keys of the changed paths, then resolve them and every path that wanted a key they touched."""
        given = sorted(path for path in self.changed if path in self.fresh)
        touched: set[str] = set().union(*self.old_keys.values())
        for path in given:
            self._check_deadline()
            facts = self.fresh[path]
            keys = provided(path, facts)
            touched |= keys
            graph_store.set_keys(self.conn, path, keys, wanted(path, facts) if facts is not None else ())
            graph_store.set_endpoints(self.conn, path, endpoint_rows(self.repo_id, path, facts))
        affected = graph_store.wanting(self.conn, touched) - set(self.changed)
        index = _Index(self.conn, self.rows, self.fresh, self.versions)
        order: dict[str, int] = {}  # each path resolved this build, by its place in the run
        differ: set[str] = set()  # the route keys a derived key change touched (`_derive`)
        for path in given:  # the loop above reset these files' keys to `provided`: put their derived keys back before any path looks one up
            self._derive(path, index, differ)
        stamp = 0  # the place at which `differ` last grew
        count = 0
        for path in sorted({*given, *affected}):
            self._check_deadline()
            if self._resolve_one(path, index):
                order[path] = len(order) + 1
                count += 1
                if self._derive(path, index, differ):
                    stamp = len(order)
        wave = sorted(p for p in graph_store.wanting(self.conn, differ) if order.get(p, 0) <= stamp) if differ else []
        index.forget()
        for path in wave:
            self._check_deadline()
            if self._resolve_one(path, index):
                count += 1
                self._derive(path, index, None)
        return count

    def _resolve_one(self, path: str, index: _Index) -> bool:
        """Make `path`'s nodes and edges from its facts; False when its cached facts are gone and its graph is left as it was."""
        facts = index.facts(path)
        if facts is not None:
            notes: list[str] = []
            coarse = index.coarse(path)
            resolved = Resolved((), 0, 0) if coarse or not facts.sites else resolved_calls(path, facts, index)
            nodes, edges = resolve(self.repo_id, path, facts, index, coarse=coarse, notes=notes, resolved=resolved)
            self.file_notes.extend(line for line in (f"{path}: {note}" for note in notes) if line not in self.file_notes)
            graph_store.set_resolved(self.conn, path, resolved.calls,
                                     {"calls_unresolved": resolved.unresolved, "calls_no_client": resolved.no_client})
            # the keys the resolution made from other files' constants and wrappers: `_derive` never rewrites them
            graph_store.set_wants(self.conn, path, wanted(path, facts) | derived_wants(path, facts, index, resolved))
        elif path in self.fresh:
            nodes, edges = [file_node(self.repo_id, path, None)], []
            graph_store.set_resolved(self.conn, path, (), {})
        else:  # an affected row whose cached facts are gone: its graph is left as it was
            self.file_notes.append(f"{path}: its cached facts are missing, not resolved again")
            return False
        graph_store.replace_graph(self.conn, path, nodes, edges)
        self.resolved_paths.add(path)
        return True

    def _derive(self, path: str, index: _Index, differ: set[str] | None) -> bool:
        """Store the keys a C# file's conventional routes give it (`provided` plus `derived_keys`, which other files'
        conventions decide). With `differ`, a change against the keys the file provided before this build adds the `http:`
        and `httpseg:` keys of both sets (a key that is still provided may have lost the route a call matched); whether it
        did is the answer."""
        facts = index.facts(path)
        if facts is None or (facts.lang != "csharp" and not any(r.kind == "rpc" for r in facts.routes)):
            return False
        keys = provided(path, facts) | derived_keys(path, facts, index)
        stored = graph_store.provided_by(self.conn, path)
        before = self.old_keys.get(path, stored)
        if keys != stored:
            graph_store.set_provides(self.conn, path, keys)  # its wants (derived ones too) are `_resolve_one`'s
            index.forget()  # a lookup made before this is out of date
        if differ is None or keys == before:
            return False
        differ.update(key for key in keys | before if key.startswith(("http:", "httpseg:", "grpc:", "grpcm:")))
        return True

    # --- 5. the context files: the backlog's items and the pack's lessons ---

    def _context_files(self) -> None:
        """Give the backlog file and the lessons file their item and lesson nodes, when this build made them again.

        A file is read only when `_resolve` just gave it its nodes (it changed, or was resolved again), and only when
        it has nodes at all: an ignored, secret, over-the-cap or deleted file has none. What goes wrong is a note,
        never a stop; the file keeps the node `_resolve` gave it.
        """
        wanted_paths = [path for path in (self.backlog_path, pack.LESSONS_FILE)
                        if path and path in self.resolved_paths]
        if not wanted_paths:
            return
        rows = graph_store.files(self.conn)
        for path in wanted_paths:
            row = rows.get(path)
            if row is None or row.state not in HAS_NODES:
                continue
            data = next((got for _, got in graph_git.read_blobs(self.repo, [row.blob], self.limit)), None)
            if data is None:
                self.file_notes.append(f"{path}: over graph.max_file_kb, so its context was not read")
                continue
            try:
                body = data.decode("utf-8")
            except UnicodeDecodeError:
                self.file_notes.append(f"{path}: is not UTF-8, so its context was not read")
                continue
            if path == self.backlog_path:
                nodes, edges, notes = graph_backlog.backlog_graph(self.repo_id, path, body, self.doc_roots)
            else:
                nodes, edges, notes = graph_backlog.lessons_graph(path, body)
            graph_store.replace_graph(self.conn, path, [file_node(self.repo_id, path, row.lang or None), *nodes], edges)
            self.file_notes.extend(notes)

    # --- 6. the runs: finished runs from the state dir ---

    def _runs(self) -> None:
        """Give each finished run that has no nodes yet its run, answer and pull request nodes, and drop the nodes of a
        run whose folder is gone.

        The state dir is writable by agents, so a folder is read only when its name is a run id, it is a real
        directory (not a link) and its files pass `graph_runs`' checks; a run that cannot be read is a note and has no
        nodes. A held run is never read again: a finished run's log does not change. A run whose `state.json` does not
        say it is terminal costs that one small read per build, and its log is not opened.
        """
        root = runs_root(self.repo)
        held = graph_store.held_runs(self.conn)
        found: dict[str, Path] = {}
        try:
            names = sorted(os.listdir(root))
        except FileNotFoundError:
            names = []
        except OSError as exc:
            self.file_notes.append(f"{root}: cannot be listed ({type(exc).__name__}), so the runs were left as they were")
            return
        for name in names:
            if not graph_runs.is_run_id(name):
                continue
            folder = root / name
            if folder.is_symlink():
                self.file_notes.append(f"{name}: is a symbolic link, so the run is not indexed")
            elif folder.is_dir():
                found[name] = folder
        for run_id in sorted(held - found.keys()):
            graph_store.drop_file(self.conn, run_source(run_id))
            self.runs_dropped += 1
        held &= found.keys()
        for run_id, folder in found.items():
            if run_id in held:
                continue
            if len(held) + self.runs_added >= graph_runs.RUNS_MAX:
                self.file_notes.append(f"only {graph_runs.RUNS_MAX} runs are indexed, so the newer ones were left out "
                                       f"(the limit is {graph_runs.RUNS_MAX})")
                break
            self._one_run(run_id, folder)

    def _one_run(self, run_id: str, folder: Path) -> None:
        self._check_deadline()
        status, note = graph_runs.read_status(folder)
        if note is not None:
            self.file_notes.append(note)
        if status not in TERMINAL:
            return
        events, note = graph_runs.read_events(folder)
        if events is None:
            self.file_notes.append(note or f"{run_id}: cannot be read")
            return
        try:
            reduced = replay(events)
        except lessons.RUN_ERRORS as exc:
            self.file_notes.append(f"{run_id}: its log cannot be replayed ({type(exc).__name__}), so the run is not indexed")
            return
        module = (reduced.get("params") or {}).get("module") if isinstance(reduced.get("params"), dict) else None
        item = graph_backlog.item_id(module) if isinstance(module, str) else ""
        touched = self._touched(run_id, reduced.get("base_sha"), graph_runs.last_commit(events))
        docs = (graph_store.incoming(self.conn, item, ("specifies", "implements"), origin_not_under=graph_store.RUN_SOURCE)
                if item else [])
        nodes, edges, notes = graph_runs.run_graph(run_id, events, touched=touched, item_docs=docs,
                                                  cfg=self.cfg)
        self.file_notes.extend(notes)
        if nodes:
            graph_store.replace_graph(self.conn, run_source(run_id), nodes, edges)
            self.runs_added += 1

    def _touched(self, run_id: str, base: object, last: str | None) -> list[str]:
        """The node ids of the files a run changed, from the diff of its fork commit and its last commit: at most one
        more than `graph_runs.TOUCHED_MAX`, so `run_graph` can say it cut the list. A commit git cannot diff is a note."""
        if last is None:
            return []
        diff = graph_git.changes(self.repo, base, last) if isinstance(base, str) else None
        if diff is None:
            self.file_notes.append(f"{run_id}: its commits cannot be diffed, so the files it touched are not linked")
            return []
        found: list[str] = []
        for change in sorted(diff[0], key=lambda c: c.path):
            if change.new is None:
                continue
            ids = [n.id for n in graph_store.nodes_at(self.conn, change.path) if n.kind in ("file", "doc")]
            found.extend(ids[:1])
            if len(found) > graph_runs.TOUCHED_MAX:
                break
        return found
