"""The workspace's links file: `<user state root>/graph/links.sqlite`, written whole under a lock and read hardened.

The file holds the repositories a relink joined (`repos`), one note per joined pair (`pairs`, with the `calls` flag the
pair was joined with: 1 when a `workspace.calls` line let HTTP rows join it) and the rows of every pair (`rows`). A
file written before that column (the schema is still 1) reads every pair's `calls` as 0. It is written like a store
(`graph_store`): under its own lock (`links.lock` beside it), to a temp copy that is synced and renamed over the file,
mode 0600. It is read `mode=ro` with `graph_store.harden`, and it is untrusted at read time, since anything that can
write the user's state dir can rewrite it: a symlink or a file of another schema is `Unusable`, and a value of the
wrong type, a row that is not one this module writes, or a row past a cap is dropped, never a crash. The rows are data
(labels, repo-relative paths, keys), never text a sibling wrote.
"""

from __future__ import annotations

import fcntl
import os
import re
import sqlite3
import stat
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

from agentflow import graph_store, pack, safeio
from agentflow.graph_link import ROWS_PER_PAIR, SAFE, Row, safe_path

RUN_FILE = "links.sqlite"
LOCK_FILE = "links.lock"
LINKS_SCHEMA = 1
MAX_REPOS = 50  # repositories in a workspace's links
MAX_PAIRS = MAX_REPOS * (MAX_REPOS - 1)  # an ordered pair of two different repositories
MAX_ROWS = 250_000  # rows read in all: 50 repositories' worth of pairs rarely hold more, and 250k rows are some 50 MB
MAX_TEXT = 500  # the longest value a row, repository or pair may hold
GRAINS = ("package", "module", "proto", "http", "grpc", "message")
GATED_GRAINS = ("http", "grpc", "message")  # the grains of rows that exist only for a pair `workspace.calls` declares
CONFIDENCES = ("exact", "heuristic")
# C0 and C1 controls, bidi overrides and isolates, and the line and paragraph separators.
_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")
ID = re.compile(r"[A-Za-z0-9_.@+-]{1,100}")  # pack.repo_id is `<dir name>-<8 hex>`: a dir name of other characters is not linkable
COMMIT = re.compile(r"[0-9a-f]{7,64}")
EPOCH = re.compile(r"[0-9]{1,12}")  # `built_at` is epoch seconds
KEY = SAFE  # a key's character set; `graph_store.link_key_fits` is its grammar
_TABLES = (
    "meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "repos (id TEXT PRIMARY KEY, label TEXT NOT NULL, commit_id TEXT NOT NULL, built_at TEXT NOT NULL, "
    "digest TEXT NOT NULL)",
    "pairs (provider TEXT NOT NULL, consumer TEXT NOT NULL, provider_digest TEXT NOT NULL, "
    "consumer_digest TEXT NOT NULL, note TEXT NOT NULL, calls INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (provider, consumer))",
    "rows (provider TEXT NOT NULL, provider_path TEXT NOT NULL, package_path TEXT NOT NULL, key TEXT NOT NULL, "
    "grain TEXT NOT NULL, consumer TEXT NOT NULL, consumer_path TEXT NOT NULL, line INTEGER NOT NULL, "
    "confidence TEXT NOT NULL)",
)
_ROW_COLUMNS = "provider, provider_path, package_path, key, grain, consumer, consumer_path, line, confidence"


class LinksBusy(Exception):
    """Another process holds the links lock."""


@dataclass(frozen=True)
class RepoRow:
    id: str
    label: str
    commit: str
    built_at: str
    digest: str


@dataclass(frozen=True)
class Pair:
    provider: str
    consumer: str
    provider_digest: str
    consumer_digest: str
    note: str
    calls: bool = False  # the `http` the pair was joined with (`graph_link.link`)


@dataclass(frozen=True)
class LinkSet:
    repos: Mapping[str, RepoRow] = field(default_factory=dict)
    pairs: Mapping[tuple[str, str], Pair] = field(default_factory=dict)
    rows: tuple[Row, ...] = ()

    def rows_of(self, provider: str) -> tuple[Row, ...]:
        """The rows where `provider` is the provider, in file order."""
        return tuple(row for row in self.rows if row.provider == provider)


EMPTY = LinkSet()


def links_path() -> Path:
    """`<user state root>/graph/links.sqlite`."""
    return pack.user_state_root() / "graph" / RUN_FILE


# --- reading ---


def open_read(path: Path) -> sqlite3.Connection:
    """`path` opened read-only and hardened; `Unusable` when it is not a regular file (a symlink included) or not a
    links file of this schema."""
    path = Path(path)
    try:
        info = os.lstat(path)
        absolute = os.path.abspath(path)
    except (OSError, ValueError) as exc:
        raise graph_store.Unusable(f"no links file at {path}") from exc
    if not stat.S_ISREG(info.st_mode):
        raise graph_store.Unusable(f"{path} is not a regular file")
    uri = f"file:{quote(absolute, safe='/')}?mode=ro"  # percent-encoded so a `?` or `#` adds no URI parameter
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(uri, uri=True)
        graph_store.harden(conn)
        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if not {table.split(" ", 1)[0] for table in _TABLES} <= names:
            raise graph_store.Unusable(f"{path} is not a links file")
        row = conn.execute("SELECT value FROM meta WHERE key = 'schema'").fetchone()
        if row is None or row[0] != str(LINKS_SCHEMA):
            raise graph_store.Unusable(f"{path} has another schema version")
        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise graph_store.Unusable(f"{path} is damaged")
    except (sqlite3.Error, ValueError) as exc:
        if conn is not None:
            conn.close()
        raise graph_store.Unusable(f"{path} cannot be read as a links file: {exc}") from exc
    except graph_store.Unusable:
        if conn is not None:
            conn.close()
        raise
    return conn


def _text(value: object) -> str | None:
    """`value` when it is a short string with no control character, else None."""
    if isinstance(value, str) and 0 < len(value) <= MAX_TEXT and not _CONTROL.search(value):
        return value
    return None


def _optional_text(value: object) -> str | None:
    """Like `_text`, but an empty string is allowed (a pair's note)."""
    return value if value == "" else _text(value)


def _fullmatch(pattern: re.Pattern[str], value: object) -> str | None:
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


def _repo(raw: Sequence) -> RepoRow | None:
    """A repository row whose `id`, `commit` and `built_at` are of their fixed shapes, since they reach prompts and
    PR bodies. `label` is free text here: it is cleaned and quoted where it is shown (`graph_impact.label`)."""
    ident, label = _fullmatch(ID, raw[0]), _text(raw[1])
    commit, built_at = _fullmatch(COMMIT, raw[2]), _fullmatch(EPOCH, raw[3])
    digest = _text(raw[4])
    if None in (ident, label, commit, built_at, digest):
        return None
    return RepoRow(ident, label, commit, built_at, digest)  # type: ignore[arg-type]


def _pair(raw: Sequence) -> Pair | None:
    provider, consumer = _fullmatch(ID, raw[0]), _fullmatch(ID, raw[1])
    digests, note = [_text(value) for value in raw[2:4]], _optional_text(raw[4])  # the note is the relink's own count
    calls = raw[5]
    if provider is None or consumer is None or provider == consumer or None in digests or note is None:
        return None
    if type(calls) is not int or calls not in (0, 1):
        return None
    return Pair(provider, consumer, digests[0], digests[1], note, calls == 1)  # type: ignore[arg-type]


def _row(raw: Sequence) -> Row | None:
    provider, consumer = _fullmatch(ID, raw[0]), _fullmatch(ID, raw[5])
    paths = [raw[i] if safe_path(raw[i]) else None for i in (1, 2, 6)]
    key, line = _fullmatch(KEY, raw[3]), raw[7]
    grain, confidence = raw[4], raw[8]
    if None in (provider, consumer, key, *paths) or provider == consumer or type(line) is not int:
        return None
    if not 0 <= line < 2**31 or grain not in GRAINS or confidence not in CONFIDENCES:
        return None
    if not graph_store.link_key_fits(key, grain):  # a `pkg:` key is a package row, a module key a module row, and so on
        return None
    return Row(provider, paths[0], paths[1], key, grain, consumer, paths[2], line, confidence)  # type: ignore[arg-type]


def load(path: Path) -> LinkSet:
    """The links at `path`: `EMPTY` when there is no file, `Unusable` when it is not a links file of this schema.

    Rows that fail a check drop out, and a pair or row naming a repository that is not among the valid `repos` goes
    with it. A row of a `GATED_GRAINS` grain (`http`, `grpc`, `message`) loads only when its pair was joined with `calls`
    (a `workspace.calls` line's consent), and a row of a grain this engine does not know never loads. At
    most `MAX_REPOS` repositories, `MAX_PAIRS` pairs, `ROWS_PER_PAIR` rows for one provider and consumer and
    `MAX_ROWS` rows in all are read."""
    path = Path(path)
    try:
        os.lstat(path)
    except FileNotFoundError:
        return EMPTY
    except (OSError, ValueError) as exc:
        raise graph_store.Unusable(f"cannot read {path}: {exc}") from exc
    conn = open_read(path)
    try:
        repos: dict[str, RepoRow] = {}
        for raw in conn.execute("SELECT id, label, commit_id, built_at, digest FROM repos LIMIT ?", (MAX_REPOS * 4,)):
            repo = _repo(raw)
            if repo is not None and repo.id not in repos and len(repos) < MAX_REPOS:
                repos[repo.id] = repo
        pairs: dict[tuple[str, str], Pair] = {}
        columns = {row[1] for row in conn.execute("PRAGMA table_info(pairs)")}
        calls = "calls" if "calls" in columns else "0"  # a file written before K3c: every pair was joined with none
        for raw in conn.execute(
            f"SELECT provider, consumer, provider_digest, consumer_digest, note, {calls} FROM pairs LIMIT ?", (MAX_PAIRS * 2,)
        ):
            pair = _pair(raw)
            if pair is not None and pair.provider in repos and pair.consumer in repos and len(pairs) < MAX_PAIRS:
                pairs.setdefault((pair.provider, pair.consumer), pair)
        rows: list[Row] = []
        per_pair: dict[tuple[str, str], int] = {}
        for raw in conn.execute(f"SELECT {_ROW_COLUMNS} FROM rows ORDER BY rowid LIMIT ?", (MAX_ROWS * 4,)):
            row = _row(raw)
            if row is None or row.provider not in repos or row.consumer not in repos:
                continue  # a row of a repository that was dropped (or never listed) is dropped with it
            if row.grain in GATED_GRAINS and not getattr(pairs.get((row.provider, row.consumer)), "calls", False):
                continue  # an HTTP, gRPC or message row needs the consent its pair was joined with
            ends = (row.provider, row.consumer)
            if per_pair.get(ends, 0) >= ROWS_PER_PAIR:
                continue
            per_pair[ends] = per_pair.get(ends, 0) + 1
            rows.append(row)
            if len(rows) >= MAX_ROWS:
                break
    except sqlite3.Error as exc:
        raise graph_store.Unusable(f"{path} cannot be read as a links file: {exc}") from exc
    finally:
        conn.close()
    return LinkSet(repos, pairs, tuple(rows))


def slice_for(links: LinkSet, provider: str) -> LinkSet:
    """The part of `links` a run in `provider` needs: its rows, the pairs it provides, and the repositories rows of
    `provider` and of every consumer it has a row or pair for."""
    rows = links.rows_of(provider)
    pairs = {ends: pair for ends, pair in links.pairs.items() if pair.provider == provider}
    wanted = {provider} | {row.consumer for row in rows} | {consumer for _, consumer in pairs}
    return LinkSet({rid: repo for rid, repo in links.repos.items() if rid in wanted}, pairs, rows)


def restricted(links: LinkSet, keep: set[str] | frozenset[str]) -> LinkSet:
    """`links` with only the repositories in `keep`: a pair or a row goes with either of its ends."""
    return LinkSet({rid: repo for rid, repo in links.repos.items() if rid in keep},
                   {ends: pair for ends, pair in links.pairs.items() if ends[0] in keep and ends[1] in keep},
                   tuple(row for row in links.rows if row.provider in keep and row.consumer in keep))


def http_gated(links: LinkSet, calls: set[tuple[str, str]] | frozenset[tuple[str, str]]) -> LinkSet:
    """`links` without the rows of every grain in `GATED_GRAINS` (`http`, `grpc`, `message`) whose `(consumer, provider)`
    is not in `calls` (`graph_workspace.allowed_calls`): a `workspace.calls` line removed since the rows were joined
    takes its consent with it where they are read. The name is the K3c one, kept for its callers."""
    rows = tuple(row for row in links.rows if row.grain not in GATED_GRAINS or (row.consumer, row.provider) in calls)
    return links if len(rows) == len(links.rows) else LinkSet(links.repos, links.pairs, rows)


# --- writing ---


def _private_dir(directory: Path) -> None:
    """`directory` as a real directory of mode 0700, `Unusable` when it, or a parent, is a symlink."""
    directory = Path(directory)
    try:
        if directory.is_symlink():
            raise safeio.SymlinkRefused(f"refusing to use a symlink at {directory}")
        safeio.ensure_dir(directory.parent)
        try:
            os.mkdir(directory, 0o700)
        except FileExistsError:
            pass
        if directory.is_symlink() or not directory.is_dir():
            raise safeio.SymlinkRefused(f"{directory} is not a directory")
        os.chmod(directory, 0o700)
    except OSError as exc:
        raise graph_store.Unusable(f"cannot use {directory} for the links file: {exc}") from exc


@contextmanager
def locked(directory: Path) -> Iterator[None]:
    """Hold `<directory>/links.lock` exclusively without waiting: `LinksBusy` when another process holds it,
    `Unusable` when the lock is a symlink or not a regular file. The lock goes when the body ends."""
    directory = Path(directory)
    _private_dir(directory)
    lock = directory / LOCK_FILE
    try:
        fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    except OSError as exc:
        raise graph_store.Unusable(f"cannot open the links lock {lock}: {exc}") from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise graph_store.Unusable(f"{lock} is not a regular file")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise LinksBusy(f"another process is writing {directory / RUN_FILE}") from exc
        yield
    finally:
        os.close(fd)  # closing the descriptor drops the flock


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def _fsync(path: Path, flags: int = os.O_RDONLY) -> None:
    fd = os.open(path, flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _create_temp(path: Path) -> Path:
    """A new empty temp file beside `path`, created exclusively with mode 0600 whatever the umask."""
    for attempt in range(8):
        temp = path.parent / f"{path.name}.tmp-{os.getpid()}-{attempt}-{os.urandom(6).hex()}"
        try:
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            continue
        os.close(fd)
        return temp
    raise OSError(f"cannot create a temp file beside {path}")


def _remove_stale(path: Path) -> None:
    """Remove the temp files killed writers left beside `path` (the caller holds the lock)."""
    try:
        names = os.listdir(path.parent)
    except OSError:
        return
    for name in names:
        if name.startswith(f"{path.name}.tmp-"):
            try:
                if not stat.S_ISDIR(os.lstat(path.parent / name).st_mode):
                    (path.parent / name).unlink()
            except OSError:
                pass


def save(path: Path, links: LinkSet) -> None:
    """Write `links` whole to a temp file beside `path`, then rename it over `path`: mode 0600, and `path` is
    untouched when anything fails. The caller holds `locked(path.parent)`. A symlink at `path` is replaced by the
    new file, never written through."""
    path = Path(path)
    _private_dir(path.parent)
    _remove_stale(path)
    temp = _create_temp(path)
    journal = temp.with_name(temp.name + "-journal")
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(str(temp), isolation_level=None)
        conn.execute("PRAGMA journal_mode = DELETE")
        conn.execute("PRAGMA secure_delete = ON")
        conn.execute("BEGIN")
        for table in _TABLES:
            conn.execute(f"CREATE TABLE {table}")
        conn.execute("INSERT INTO meta (key, value) VALUES ('schema', ?)", (str(LINKS_SCHEMA),))
        conn.executemany(
            "INSERT INTO repos VALUES (?, ?, ?, ?, ?)",
            [(r.id, r.label, r.commit, r.built_at, r.digest) for r in links.repos.values()],
        )
        conn.executemany(
            "INSERT INTO pairs VALUES (?, ?, ?, ?, ?, ?)",
            [(p.provider, p.consumer, p.provider_digest, p.consumer_digest, p.note, int(p.calls))
             for p in links.pairs.values()],
        )
        conn.executemany(
            f"INSERT INTO rows ({_ROW_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(r.provider, r.provider_path, r.package_path, r.key, r.grain, r.consumer, r.consumer_path, r.line,
              r.confidence) for r in links.rows],
        )
        conn.execute("COMMIT")
        conn.close()
        conn = None
        _fsync(temp)
        os.replace(temp, path)
    except BaseException:
        if conn is not None:
            conn.close()
        _unlink(temp)
        _unlink(journal)
        raise
    try:
        _fsync(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError:
        pass  # the rename is done; a filesystem that cannot sync a directory is not a failed save
