"""The knowledge graph's store: one SQLite file per repository, built as a copy and swapped in by rename.

A build never writes the published file. `begin` copies it (or starts a new schema) into a temp file beside it,
the builder writes through the returned connection, and `publish` commits, closes, syncs and `os.replace`s the temp
file over the published one, so a reader sees the old snapshot or the new one and never a half-written one. A reader
(`open_read`) opens the file with `mode=ro`; one opened before a `publish` keeps reading the snapshot it opened.
The journal is SQLite's default rollback journal, so a snapshot is one self-contained file with no `-wal` or `-shm`.

The tables are `meta`, `files`, `facts` (a cache of what an extractor returned for one blob, kept past the blob's
last use so a revert is not parsed again, but dropped once only left-out rows name the blob), `provides` and `wants` (the keys a file offers and looks up), `nodes`,
`edges`, `ignore_files` and `search`, an FTS5 table whose rows share their rowid with `nodes`. An edge is stored
with the `origin` path whose facts made it, so dropping a file drops what it said, never what others said of it;
an edge whose other end is gone dangles until its origin is resolved again, and `neighbours` skips it.

Everything read from the repository ends up here as bound parameters, never as SQL text. A query is reduced to
`[a-z0-9]` tokens before it reaches FTS5. The directory is `0700` and the file `0600`, since it holds names,
signatures and doc text of the indexed repository. The file itself is untrusted too: every connection is opened with
`trusted_schema` off and, where this `sqlite3` offers it, `SQLITE_DBCONFIG_DEFENSIVE`; `begin` copies a store only
when its `quick_check` passes; and a caller that names the repository's checkout gets `Unusable` for a store inside
it, which the repository itself could have committed.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import secrets
import sqlite3
import stat
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from agentflow import platform_compat, safeio, winpaths
from agentflow.graph_http import CALL, GRPC, HTTP, MSG, split_key, token_shaped
from agentflow.graph_link import (MODULE_ECOSYSTEMS, PROTO_PREFIXES, Ask, GatewayEndpoint, HttpRoute, KeyedRoute, Module, Offer,
                                  Package, Proto, Want, call_lines, import_line, nearest_package, package_index, proto_lines, safe_path)
from agentflow.graph_model import (CLUSTER_NAME, ECOSYSTEMS, ENDPOINT_MATCHES, ENVOY_NOTES, GRPC_WANT, MAX_CALLS, MAX_ROUTES, MSG_NAME,
                                   MSG_WANT, ROUTE_METHODS, SCHEMA_VERSION, Call, Edge, Facts, Node, check_facts, endpoint_prefix_ok,
                                   ident, is_coarse, module, package_name, rpc_path_ok, specifier, to_json)

HAS_NODES = ("indexed", "unparsed")  # the `files` states whose paths have nodes; every other state is left out
RUN_SOURCE = "/runs/"  # a run's nodes have this and its id as their `path`; no git tree path starts with `/`
FACTS_KEEP = 2000  # cached facts kept for blobs no longer in the tree (a revert is then not parsed again)
QUERY_TOKENS = 16
# Common English words a question carries that name nothing: `search` drops them from a query (never from the index),
# unless that would leave it with no word at all. A word that is also a code word (`check`, `file`) is not on it.
QUERY_STOPWORDS = frozenset(
    "a an and are as at be by does do for from how in into is it of on or that the then this to what when where which "
    "who why with".split()
)
TOKEN_MAX = 64  # a query token is cut to this many characters
SEARCH_MAX = 200  # most hits one search returns
NEIGHBOURS_MAX = 200  # most rows one `neighbours` returns
DEPTH_MAX = 3
OFFER_MAX = ASK_MAX = 50_000  # most entries one `offer` or `ask` returns: a sibling's store is untrusted and may be huge
SCAN_FACTOR = 4  # each read of the offer or the ask takes at most this many times its cap of rows from SQLite
LINE_MAX = 10_000_000  # a want's line read from the store is an int in 1..LINE_MAX, else the want drops
WANTED_PACKAGES = ("pkg:npm/", "pkg:go/")  # the package keys a file wants (the package is the module)
ROUTES_MAX = 1000  # the most route nodes `routes_at` reads, whatever cap it is given
CALLS_MAX = 50  # the most calls `calls_of` returns by default (`graph show` lists a file's first 50)
LINK_FACTS_MAX = 262_144  # the longest facts JSON a want's line is read from; a longer one gives line 1
CHECK_EVERY = 1000  # rows an offer or an ask reads between two calls of its `check`
CONTEXT_COUNTED = ("item", "lesson", "run", "pr", "route")  # the context kinds (and routes, K3b) `counts` reports (`answer` is split by trust)
BM25 = "bm25(search, 0.0, 8.0, 6.0, 3.0, 1.0)"  # one weight per column: node_id, name, words, path, text
_CHUNK = 500  # bound parameters per IN list
_TABLES = ("meta", "files", "facts", "provides", "wants", "nodes", "edges", "ignore_files", "search")
_SCHEMA = (
    "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE files (path TEXT PRIMARY KEY, blob TEXT NOT NULL, mode TEXT NOT NULL, lang TEXT NOT NULL,"
    " state TEXT NOT NULL, version TEXT NOT NULL, note TEXT NOT NULL)",
    "CREATE TABLE facts (blob TEXT NOT NULL, lang TEXT NOT NULL, version TEXT NOT NULL, json TEXT NOT NULL,"
    " lines INTEGER NOT NULL, seen INTEGER NOT NULL, PRIMARY KEY (blob, lang, version))",
    "CREATE INDEX facts_seen ON facts (seen)",  # MAX(seen) on every put and hit, and prune's ORDER BY
    "CREATE TABLE provides (key TEXT NOT NULL, path TEXT NOT NULL, PRIMARY KEY (key, path))",
    "CREATE INDEX provides_path ON provides (path)",
    "CREATE TABLE wants (key TEXT NOT NULL, path TEXT NOT NULL, PRIMARY KEY (key, path))",
    "CREATE INDEX wants_path ON wants (path)",
    "CREATE TABLE nodes (id TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, name TEXT NOT NULL, path TEXT NOT NULL,"
    " line INTEGER NOT NULL, end_line INTEGER NOT NULL, trust TEXT NOT NULL, signature TEXT NOT NULL,"
    " text TEXT NOT NULL, blob TEXT NOT NULL)",
    "CREATE INDEX nodes_path ON nodes (path)",
    "CREATE TABLE edges (src TEXT NOT NULL, dst TEXT NOT NULL, kind TEXT NOT NULL, confidence TEXT NOT NULL,"
    " origin TEXT NOT NULL, PRIMARY KEY (src, dst, kind, origin))",
    "CREATE INDEX edges_dst_kind ON edges (dst, kind)",  # K9b: the walk reads a node's edges in by kind
    "CREATE INDEX edges_origin ON edges (origin)",
    "CREATE TABLE ignore_files (directory TEXT PRIMARY KEY, text TEXT NOT NULL)",
    "CREATE VIRTUAL TABLE search USING fts5(node_id UNINDEXED, name, words, path, text, tokenize='unicode61')",
)


ENDPOINTS_TABLE = ("CREATE TABLE IF NOT EXISTS endpoints (node TEXT NOT NULL, path TEXT NOT NULL, line INTEGER NOT NULL,"
                   " match TEXT NOT NULL, prefix TEXT NOT NULL, rewrite TEXT NOT NULL, cluster TEXT NOT NULL)")
ENDPOINTS_INDEX = "CREATE INDEX IF NOT EXISTS endpoints_path ON endpoints (path)"
# K9f: the calls a file's call sites resolve to (made from other files' constants and wrappers, so not in its cached facts)
# and the sites that did not resolve, by file. Both are created on write-open, as `endpoints` is (no schema bump).
RESOLVED_TABLE = ("CREATE TABLE IF NOT EXISTS resolved_calls (path TEXT NOT NULL, method TEXT NOT NULL, template TEXT NOT NULL,"
                  " line INTEGER NOT NULL)")
RESOLVED_INDEX = "CREATE INDEX IF NOT EXISTS resolved_calls_path ON resolved_calls (path)"
COUNTS_TABLE = ("CREATE TABLE IF NOT EXISTS resolve_counts (path TEXT NOT NULL, name TEXT NOT NULL, n INTEGER NOT NULL,"
                " PRIMARY KEY (path, name))")
RESOLVE_COUNT_NAMES = ("calls_unresolved", "calls_no_client")
MAX_ENDPOINTS = MAX_ROUTES  # the most endpoint rows `endpoints_of` takes from one file
MAX_ENDPOINT_ROWS = 5_000  # the most endpoints an `offer` or an `ask` carries, in all of the store's files


class Unusable(Exception):
    """The store is missing, not SQLite, of another schema version, inside the checkout, holds a node or edge row of
    another type (found when the row is read), or this SQLite has no FTS5."""


@functools.cache
def fts5_available() -> bool:
    """Whether this SQLite can create an FTS5 table."""
    try:
        conn = sqlite3.connect(":memory:")
        try:
            conn.execute("CREATE VIRTUAL TABLE probe USING fts5(a)")
        finally:
            conn.close()
    except sqlite3.Error:
        return False
    return True


def path_for(state_dir: Path) -> Path:
    """`<state dir>/graph/graph.sqlite`."""
    return Path(state_dir) / "graph" / "graph.sqlite"


@dataclass(frozen=True)
class FileRow:
    path: str
    blob: str
    mode: str
    lang: str
    state: str
    version: str
    note: str


@dataclass(frozen=True)
class Hit:
    node: Node
    score: float  # bm25: the lower, the better


# --- opening, building, publishing ---


def harden(conn: sqlite3.Connection) -> None:
    """Open `conn` to an untrusted file safely: `trusted_schema` off and, where this `sqlite3` offers it, defensive mode."""
    conn.execute("PRAGMA trusted_schema = OFF")  # a planted file's views and triggers may not call functions
    if hasattr(conn, "setconfig") and hasattr(sqlite3, "SQLITE_DBCONFIG_DEFENSIVE"):  # Python 3.12+
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)  # no writable schema, no shadow-table writes


_realpath = os.path.realpath  # a name of its own, so a test can stand in for a filesystem that aliases paths


def _folded(path: str) -> str:
    """`path` NFC-normalized and casefolded: how a case- and normalization-insensitive filesystem compares names."""
    return unicodedata.normalize("NFC", path).casefold()


def _stat(path: str | Path) -> os.stat_result | None:
    try:
        return os.stat(path)
    except (OSError, ValueError):
        return None


def same_path(a: str | Path, b: str | Path) -> bool:
    """Whether `a` and `b` name one file: equal once resolved, or the same `(st_dev, st_ino)` when both exist (a
    case variant on APFS, a hard link), or, when either does not exist yet, equal once NFC-normalized and casefolded
    (which can only call two paths the same, never two files different)."""
    here, there = _realpath(a), _realpath(b)
    if here == there:
        return True
    one, two = _stat(here), _stat(there)
    if one is not None and two is not None:
        return os.path.samestat(one, two)
    return _folded(here) == _folded(there)


def within(path: str | Path, root: str | Path) -> bool:
    """Whether `path`, resolved, is `root` or lies under it: by its resolved text, by that text NFC-normalized and
    casefolded, or by an existing ancestor of `path` (itself included) that is `root`'s `(st_dev, st_ino)`, so a case
    or normalization variant of `root`'s name on an insensitive filesystem is still inside it."""
    here, top = Path(_realpath(path)), Path(_realpath(root))
    if here == top or top in here.parents:
        return True
    folded, folded_top = _folded(str(here)), _folded(str(top)).rstrip("/")
    if folded == folded_top or folded.startswith(folded_top + "/"):
        return True
    root_stat = _stat(top)
    if root_stat is None:
        return False
    for ancestor in (here, *here.parents):
        found = _stat(ancestor)
        if found is not None and os.path.samestat(found, root_stat):
            return True
    return False


def outside(path: Path, checkout: Path | None) -> None:
    """`Unusable` when `path`, resolved, lies inside `checkout` (`within`, so a case variant counts too): a repository
    that sets `paths.state_dir` to a folder of its own could commit a crafted store there. Nothing is checked when
    `checkout` is None."""
    if checkout is None:
        return
    if within(path, checkout):
        raise Unusable(f"{path} lies inside the repository's checkout, where a store could be committed: "
                       "set paths.state_dir to a folder outside the repository")


def open_read(path: Path, *, checkout: Path | None = None) -> sqlite3.Connection:
    """`path` opened read-only; `Unusable` when it is not a regular file, not a store of this schema, has no FTS5,
    or lies inside `checkout` (the repository's main checkout, when the caller names one)."""
    path = Path(path)
    if not fts5_available():
        raise Unusable("this SQLite has no FTS5")
    outside(path, checkout)
    try:
        info = os.lstat(path)
        absolute = os.path.abspath(path)
    except (OSError, ValueError) as exc:
        raise Unusable(f"no graph at {path}") from exc
    if not stat.S_ISREG(info.st_mode):
        raise Unusable(f"{path} is not a regular file")
    # The path is percent-encoded so a `?` or `#` in a directory name cannot add URI parameters.
    uri = f"file:{quote(absolute, safe='/')}?mode=ro"
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(uri, uri=True)
        harden(conn)
        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if not set(_TABLES) <= names:
            raise Unusable(f"{path} is not a graph store")
        row = conn.execute("SELECT value FROM meta WHERE key = 'schema'").fetchone()
        if row is None or row[0] != str(SCHEMA_VERSION):
            raise Unusable(f"{path} has another schema version")
        conn.execute("SELECT 1 FROM search LIMIT 1").fetchall()
    except (sqlite3.Error, ValueError) as exc:
        if conn is not None:
            conn.close()
        raise Unusable(f"{path} cannot be read as a graph store: {exc}") from exc
    except Unusable:
        if conn is not None:
            conn.close()
        raise
    return conn


def _private_dir(directory: Path) -> None:
    """Make `directory` exist as a real directory of mode 0700 (its parents are made as ordinary directories)."""
    directory = Path(directory)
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


def _temp_prefix(path: Path) -> str:
    return f"{path.name}.tmp-"


def _remove_stale(path: Path) -> None:
    """Remove what killed builds left beside `path`: its temp files and their journals, nothing else."""
    prefix = _temp_prefix(path)
    try:
        names = os.listdir(path.parent)
    except OSError:
        return
    for name in names:
        if not name.startswith(prefix):
            continue
        stale = path.parent / name
        try:
            if not stat.S_ISDIR(os.lstat(stale).st_mode):
                stale.unlink()
        except OSError:
            pass


def _create_temp(path: Path) -> Path:
    """A new empty temp file beside `path`, created exclusively with mode 0600 (never wider, whatever the umask)."""
    for _ in range(8):
        temp = path.parent / f"{_temp_prefix(path)}{os.getpid()}-{secrets.token_hex(6)}"
        try:
            fd = platform_compat.open_nofollow(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, nonblock=False)
        except FileExistsError:
            continue
        os.close(fd)
        return temp
    raise OSError(f"cannot create a temp file beside {path}")


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def _intact(conn: sqlite3.Connection) -> bool:
    """Whether `PRAGMA quick_check` finds every page sound; a damaged page would otherwise be copied forward."""
    try:
        return conn.execute("PRAGMA quick_check").fetchall() == [("ok",)]
    except sqlite3.Error:
        return False


def begin(path: Path, fresh: bool = False, *, checkout: Path | None = None) -> tuple[sqlite3.Connection, Path]:
    """A writable copy of the store at `path`, as a temp file beside it, with a transaction open.

    A new schema when `fresh`, when `path` is `Unusable`, or when its `quick_check` finds a damaged page. Temp files
    of killed builds are removed first: one builder runs at a time. Hand the result to `publish` or `discard`.
    `Unusable` when this SQLite has no FTS5 or `path` lies inside `checkout` (nothing is created then).
    """
    path = Path(path)
    if not fts5_available():
        raise Unusable("this SQLite has no FTS5")
    outside(path, checkout)
    _private_dir(path.parent)
    _remove_stale(path)
    source: sqlite3.Connection | None = None
    if not fresh:
        try:
            source = open_read(path)
        except Unusable:
            source = None
        if source is not None and not _intact(source):
            source.close()
            source = None
    conn: sqlite3.Connection | None = None
    temp: Path | None = None
    try:
        temp = _create_temp(path)
        conn = sqlite3.connect(str(temp), isolation_level=None)
        harden(conn)
        conn.execute("PRAGMA journal_mode = DELETE")
        conn.execute("PRAGMA secure_delete = ON")  # a dropped row's text is overwritten, not left on a free page
        if source is not None:
            source.backup(conn)
        else:
            for statement in _SCHEMA:
                conn.execute(statement)
            conn.execute("INSERT INTO meta (key, value) VALUES ('schema', ?)", (str(SCHEMA_VERSION),))
        conn.execute("PRAGMA synchronous = OFF")  # `publish` syncs the file once, at the end
        conn.execute("BEGIN")
        conn.execute("CREATE INDEX IF NOT EXISTS edges_dst_kind ON edges (dst, kind)")  # a store of before K9b has `edges_dst`
        conn.execute("DROP INDEX IF EXISTS edges_dst")
        conn.execute(ENDPOINTS_TABLE)  # K9d-topology: a store of before it has none (no schema bump)
        conn.execute(ENDPOINTS_INDEX)
        conn.execute(RESOLVED_TABLE)  # K9f: likewise
        conn.execute(RESOLVED_INDEX)
        conn.execute(COUNTS_TABLE)
    except BaseException:
        if conn is not None:
            conn.close()
        if temp is not None:
            _unlink(temp)
            _unlink(temp.with_name(temp.name + "-journal"))
        raise
    finally:
        if source is not None:
            source.close()
    return conn, temp


def _fsync(path: Path, flags: int = os.O_RDWR) -> None:  # Windows refuses to fsync a read-only descriptor (#246)
    fd = os.open(path, flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(conn: sqlite3.Connection, temp: Path, path: Path) -> None:
    """Commit and close `conn`, sync `temp`, rename it over `path` and sync the directory.

    On any failure `temp` is removed and `path` is untouched.
    """
    temp, path = Path(temp), Path(path)
    try:
        if conn.in_transaction:
            conn.execute("COMMIT")
        conn.close()
        _fsync(temp)
        winpaths.replace(temp, path)  # on Windows waits out a reader that holds the index open
    except BaseException:
        discard(conn, temp)
        raise
    try:
        platform_compat.fsync_dir(path.parent)
    except OSError:
        pass  # the rename is done; a filesystem that cannot sync a directory is not a failed build


def discard(conn: sqlite3.Connection, temp: Path) -> None:
    """Close `conn` and remove `temp` (and its journal); the published file is not touched."""
    temp = Path(temp)
    try:
        conn.close()
    except sqlite3.Error:
        pass
    _unlink(temp)
    _unlink(temp.with_name(temp.name + "-journal"))


# --- meta, files, ignore files ---


def meta(conn: sqlite3.Connection) -> dict[str, str]:
    return {key: value for key, value in conn.execute("SELECT key, value FROM meta")}


def set_meta(conn: sqlite3.Connection, **values: str) -> None:
    conn.executemany("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", [(k, str(v)) for k, v in values.items()])


def files(conn: sqlite3.Connection) -> dict[str, FileRow]:
    rows = conn.execute("SELECT path, blob, mode, lang, state, version, note FROM files")
    return {row[0]: FileRow(*row) for row in rows}


def put_file(conn: sqlite3.Connection, row: FileRow) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO files (path, blob, mode, lang, state, version, note) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (row.path, row.blob, row.mode, row.lang, row.state, row.version, row.note),
    )
    conn.execute("UPDATE nodes SET blob = ? WHERE path = ?", (row.blob, row.path))


def ignore_files(conn: sqlite3.Connection) -> dict[str, str]:
    return {directory: text for directory, text in conn.execute("SELECT directory, text FROM ignore_files")}


def set_ignore_file(conn: sqlite3.Connection, directory: str, text: str | None) -> None:
    if text is None:
        conn.execute("DELETE FROM ignore_files WHERE directory = ?", (directory,))
    else:
        conn.execute("INSERT OR REPLACE INTO ignore_files (directory, text) VALUES (?, ?)", (directory, text))


# --- the facts cache ---


def _max_line(facts: Facts) -> int:
    lines = [1]
    for d in facts.defs:
        lines += [d.line, d.end]
    for s in facts.sections:
        lines += [s.line, s.end]
    lines += [i.line for i in facts.imports]
    lines += [r.line for r in facts.refs]
    lines += [link.line for link in facts.links]
    lines += [route.line for route in facts.routes]
    lines += [call.line for call in facts.calls]
    for extra in (facts.binds, facts.wires, facts.conventions, facts.actions):
        lines += [record.line for record in extra]
    return max(lines)


def _next_seen() -> str:
    return "COALESCE((SELECT MAX(seen) FROM facts), 0) + 1"


def facts(conn: sqlite3.Connection, blob: str, lang: str, version: str, *, max_json: int | None = None) -> Facts | None:
    """The cached facts of `blob`, or None on a miss or when the stored row no longer passes `check_facts`; with
    `max_json`, also None when its JSON is longer than that many bytes (SQLite measures it; it is never loaded)."""
    query = "SELECT json, lines FROM facts WHERE blob = ? AND lang = ? AND version = ?"
    params: tuple = (blob, lang, version)
    if max_json is not None:
        query += " AND length(CAST(json AS BLOB)) <= ?"
        params = (*params, max_json)
    row = conn.execute(query, params).fetchone()
    if row is None:
        return None
    try:
        found = check_facts(json.loads(row[0]), lang, row[1], cached=True)
    except (ValueError, RecursionError):
        return None
    if found is not None:
        try:  # a read-only connection cannot note that the row was used; that is no reason to fail
            conn.execute(
                f"UPDATE facts SET seen = {_next_seen()} WHERE blob = ? AND lang = ? AND version = ?", (blob, lang, version)
            )
        except sqlite3.OperationalError:
            pass
    return found


def put_facts(conn: sqlite3.Connection, blob: str, lang: str, version: str, facts: Facts) -> None:
    """Cache `facts` for `blob`. The row keeps the highest line the facts name, as the line count `check_facts` needs."""
    payload = json.dumps(to_json(facts), sort_keys=True)
    conn.execute(
        f"INSERT OR REPLACE INTO facts (blob, lang, version, json, lines, seen) VALUES (?, ?, ?, ?, ?, {_next_seen()})",
        (blob, lang, version, payload, _max_line(facts)),
    )


def prune_facts(conn: sqlite3.Connection) -> int:
    """Drop the cached facts of every blob that only left-out rows name (`ignored`, `secret` and the rest: a path now
    left out keeps none of its text), then those past `FACTS_KEEP` for blobs no `files` row names, least recently seen
    first; the count dropped. The facts of a blob an `indexed` or `unparsed` row names are always kept."""
    marks = ", ".join("?" * len(HAS_NODES))
    left_out = conn.execute(
        f"DELETE FROM facts WHERE blob IN (SELECT blob FROM files) AND blob NOT IN "
        f"(SELECT blob FROM files WHERE state IN ({marks}))",
        HAS_NODES,
    )
    orphan = "blob NOT IN (SELECT blob FROM files)"
    cursor = conn.execute(
        f"DELETE FROM facts WHERE {orphan} AND rowid NOT IN "
        f"(SELECT rowid FROM facts WHERE {orphan} ORDER BY seen DESC, blob, lang, version LIMIT ?)",
        (FACTS_KEEP,),
    )
    return max(left_out.rowcount, 0) + max(cursor.rowcount, 0)


# --- keys ---


def set_keys(conn: sqlite3.Connection, path: str, provided: Iterable[str], wanted: Iterable[str]) -> None:
    conn.execute("DELETE FROM provides WHERE path = ?", (path,))
    conn.execute("DELETE FROM wants WHERE path = ?", (path,))
    conn.executemany("INSERT OR IGNORE INTO provides (key, path) VALUES (?, ?)", [(key, path) for key in provided])
    conn.executemany("INSERT OR IGNORE INTO wants (key, path) VALUES (?, ?)", [(key, path) for key in wanted])


def set_wants(conn: sqlite3.Connection, path: str, wanted: Iterable[str]) -> None:
    """Replace the keys `path` wants (its provided keys stay)."""
    conn.execute("DELETE FROM wants WHERE path = ?", (path,))
    conn.executemany("INSERT OR IGNORE INTO wants (key, path) VALUES (?, ?)", [(key, path) for key in wanted])


def set_provides(conn: sqlite3.Connection, path: str, provided: Iterable[str]) -> None:
    """Replace the keys `path` provides (its wanted keys stay)."""
    conn.execute("DELETE FROM provides WHERE path = ?", (path,))
    conn.executemany("INSERT OR IGNORE INTO provides (key, path) VALUES (?, ?)", [(key, path) for key in provided])


def set_resolved(conn: sqlite3.Connection, path: str, calls: Sequence[Call], counts: Mapping[str, int]) -> None:
    """Replace the resolved calls and the resolve counts of `path`. Only a name of `RESOLVE_COUNT_NAMES` with `n > 0` is kept."""
    conn.execute("DELETE FROM resolved_calls WHERE path = ?", (path,))
    conn.execute("DELETE FROM resolve_counts WHERE path = ?", (path,))
    conn.executemany("INSERT INTO resolved_calls (path, method, template, line) VALUES (?, ?, ?, ?)",
                     [(path, c.method, c.path, c.line) for c in calls])
    conn.executemany("INSERT INTO resolve_counts (path, name, n) VALUES (?, ?, ?)",
                     [(path, name, counts[name]) for name in RESOLVE_COUNT_NAMES if counts.get(name, 0) > 0])


def _table(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def resolved_of(conn: sqlite3.Connection, path: str, cap: int = MAX_CALLS) -> tuple[Call, ...]:
    """The stored resolved calls of `path`, in line order, at most `cap`. The store is untrusted, so each row is checked
    again: a method of `ROUTE_METHODS`, a `call:` key that passes `_call_key` and a line that is an int in `1..LINE_MAX`;
    a row that fails is dropped. A store with no `resolved_calls` table has none. `sqlite3.Error` propagates."""
    if cap <= 0 or not _table(conn, "resolved_calls"):
        return ()
    out: list[Call] = []
    for method, template, line in conn.execute(
            "SELECT method, template, line FROM resolved_calls WHERE path = ? ORDER BY line, method, template LIMIT ?",
            (path, cap * SCAN_FACTOR)):
        if not _typed((method, template, line), (str, str, int)) or not 1 <= line <= LINE_MAX:
            continue
        if method in ROUTE_METHODS and _call_key(f"{CALL}{method}:{template}") is not None:
            out.append(Call(method, template, line, "client"))
            if len(out) >= cap:
                break
    return tuple(out)


@dataclass(frozen=True)
class StoredEndpoint:
    """One Envoy endpoint as the `endpoints` table holds it: the route node's id and where the route is written."""

    node: str
    path: str
    line: int
    match: str
    prefix: str
    rewrite: str
    cluster: str


def set_endpoints(conn: sqlite3.Connection, path: str, rows: Sequence[StoredEndpoint]) -> None:
    """Replace the endpoint rows of `path` with `rows` (none, for a file that has none)."""
    conn.execute("DELETE FROM endpoints WHERE path = ?", (path,))
    conn.executemany("INSERT INTO endpoints (node, path, line, match, prefix, rewrite, cluster) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     [(r.node, path, r.line, r.match, r.prefix, r.rewrite, r.cluster) for r in rows])


def _stored_endpoint(row: Sequence) -> StoredEndpoint | None:
    """The row as a `StoredEndpoint`, or None when any value is of the wrong type or outside the Endpoint grammar: the
    store is untrusted, so each row is checked again on the way out."""
    if len(row) != 7:
        return None
    node, path, line, match, prefix, rewrite, cluster = row
    if not (isinstance(node, str) and isinstance(path, str) and isinstance(line, int) and not isinstance(line, bool)):
        return None
    if not all(isinstance(v, str) for v in (match, prefix, rewrite, cluster)) or line < 1 or not safe_path(path):
        return None
    if match not in ENDPOINT_MATCHES or not endpoint_prefix_ok(prefix) or (rewrite != "" and not endpoint_prefix_ok(rewrite, root=True)):
        return None
    if not CLUSTER_NAME.fullmatch(cluster) or token_shaped(cluster):
        return None
    return StoredEndpoint(node, path, line, match, prefix, rewrite, cluster)


def endpoints_of(conn: sqlite3.Connection, path: str | None = None, *, limit: int = -1) -> tuple[StoredEndpoint, ...]:
    """The stored endpoints of `path` (of every file when None), sorted (path, line, node), each row checked again and a
    bad one dropped, at most `MAX_ENDPOINTS` for one file; `limit` bounds the rows read from SQLite (a sibling's store is
    untrusted; negative reads them all). A store with no `endpoints` table has none. `sqlite3.Error` propagates."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'endpoints'").fetchone() is None:
        return ()
    query = "SELECT node, path, line, match, prefix, rewrite, cluster FROM endpoints"
    cursor = (conn.execute(query + " WHERE path = ? LIMIT ?", (path, limit)) if path is not None
              else conn.execute(query + " LIMIT ?", (limit,)))
    kept: dict[str, list[StoredEndpoint]] = {}
    for raw in cursor:
        found = _stored_endpoint(raw)
        if found is not None and len(kept.setdefault(found.path, [])) < MAX_ENDPOINTS:
            kept[found.path].append(found)
    return tuple(sorted((e for rows in kept.values() for e in rows), key=lambda e: (e.path, e.line, e.node)))


def provided_by(conn: sqlite3.Connection, path: str) -> set[str]:
    return {row[0] for row in conn.execute("SELECT key FROM provides WHERE path = ?", (path,))}


def wanting(conn: sqlite3.Connection, keys: Iterable[str]) -> set[str]:
    """The paths that want any of `keys`."""
    keys = sorted(set(keys))
    found: set[str] = set()
    for start in range(0, len(keys), _CHUNK):
        chunk = keys[start : start + _CHUNK]
        marks = ",".join("?" * len(chunk))
        found.update(row[0] for row in conn.execute(f"SELECT path FROM wants WHERE key IN ({marks})", chunk))
    return found


def providers(conn: sqlite3.Connection, key: str) -> list[str]:
    return [row[0] for row in conn.execute("SELECT path FROM provides WHERE key = ? ORDER BY path", (key,))]


# --- the graph ---


def _drop_nodes(conn: sqlite3.Connection, path: str) -> None:
    conn.execute("DELETE FROM search WHERE rowid IN (SELECT rowid FROM nodes WHERE path = ?)", (path,))
    conn.execute("DELETE FROM nodes WHERE path = ?", (path,))


def run_source(run_id: str) -> str:
    """The `path` that keys the nodes and edges of the run `run_id`."""
    return RUN_SOURCE + run_id


def held_runs(conn: sqlite3.Connection) -> set[str]:
    """The ids of the runs that have nodes: the part after `RUN_SOURCE` of every `nodes.path` that starts with it."""
    cut = len(RUN_SOURCE)
    return {row[0][cut:] for row in conn.execute("SELECT DISTINCT path FROM nodes WHERE substr(path, 1, ?) = ?",
                                                 (cut, RUN_SOURCE))}


def incoming(conn: sqlite3.Connection, node_id: str, kinds: Sequence[str], *, origin_not_under: str = "") -> list[str]:
    """The `src` of every edge of one of `kinds` that ends at `node_id`, sorted; an end that has no node is included.

    With `origin_not_under` set, an edge whose `origin` starts with it is left out (`RUN_SOURCE`: what runs said)."""
    marks = ", ".join("?" for _ in kinds)
    rows = conn.execute(f"SELECT DISTINCT src FROM edges WHERE dst = ? AND kind IN ({marks})"
                        " AND (? = '' OR substr(origin, 1, length(?)) != ?) ORDER BY src",
                        (node_id, *kinds, origin_not_under, origin_not_under, origin_not_under))
    return [row[0] for row in rows]


_EDGE_COLUMNS = "src, dst, kind, confidence, origin"


def _edges_at(conn: sqlite3.Connection, near: str, far: str, node_id: str, kinds: Sequence[str],
              cap: int) -> tuple[list[Edge], int]:
    """The edges that touch `node_id` at the `near` column, one per (`far` end, kind) with `exact` kept over any other
    confidence, sorted by kind and far end; the first `cap` of them and how many there were. A row of another type is
    skipped, never raised."""
    if not kinds:
        return [], 0
    marks = ", ".join("?" for _ in kinds)
    rows = conn.execute(f"SELECT {_EDGE_COLUMNS} FROM edges WHERE {near} = ? AND kind IN ({marks})"
                        f" ORDER BY kind, {far}, (confidence = 'exact') DESC, origin", (node_id, *kinds))
    out: list[Edge] = []
    total = 0
    last: tuple[str, str] | None = None
    for row in rows:
        if not _typed(row, _EDGE_TYPES):
            continue
        edge = Edge(*row)
        key = (edge.kind, edge.dst if far == "dst" else edge.src)
        if key == last:
            continue
        last = key
        total += 1
        if len(out) < cap:
            out.append(edge)
    return out, total


def edges_from(conn: sqlite3.Connection, node_id: str, kinds: Sequence[str],
               cap: int = NEIGHBOURS_MAX) -> tuple[list[Edge], int]:
    """The edges starting at `node_id` of one of `kinds`, sorted (kind, dst, origin), one per (dst, kind) keeping
    `exact` over `heuristic`: at most `cap`, and the number there were. A row of another type is skipped."""
    return _edges_at(conn, "src", "dst", node_id, kinds, cap)


def edges_to(conn: sqlite3.Connection, node_id: str, kinds: Sequence[str],
             cap: int = NEIGHBOURS_MAX) -> tuple[list[Edge], int]:
    """`edges_from` for the edges ending at `node_id`, sorted (kind, src, origin) (`edges_dst_kind` serves it)."""
    return _edges_at(conn, "dst", "src", node_id, kinds, cap)


def file_row(conn: sqlite3.Connection, path: str) -> FileRow | None:
    """The `files` row of `path`; `None` when there is none, or when it holds a value of another type."""
    row = conn.execute("SELECT path, blob, mode, lang, state, version, note FROM files WHERE path = ?", (path,)).fetchone()
    if row is None or not _typed(row, (str,) * 7):
        return None
    return FileRow(*row)


def nodes_of(conn: sqlite3.Connection, kind: str, *, name: str | None = None, cap: int) -> list[Node]:
    """The nodes of `kind` (and `name`, when given) whose trust is not `model`, sorted by id, at most `cap`. A row of
    another type is skipped."""
    sql = f"SELECT {_NODE} FROM nodes WHERE kind = ? AND trust != 'model'"
    params: list[object] = [kind]
    if name is not None:
        sql += " AND name = ?"
        params.append(name)
    out: list[Node] = []
    for row in conn.execute(sql + " ORDER BY id", params):
        if len(out) >= cap:
            break
        if _typed(row, _NODE_TYPES):
            out.append(Node(*row))
    return out


def distinct_ends(conn: sqlite3.Connection, kind: str, end: str, cap: int) -> tuple[list[str], int]:
    """The distinct ids at the `end` (`"src"` or `"dst"`) of the edges of `kind`, sorted, at most `cap`, and how many
    there were. A value that is not text is skipped."""
    if end not in ("src", "dst"):
        raise ValueError("end is src or dst")
    ids = [row[0] for row in conn.execute(f"SELECT DISTINCT {end} FROM edges WHERE kind = ? ORDER BY {end}", (kind,))
           if type(row[0]) is str]
    return ids[:cap], len(ids)


def edges_of(conn: sqlite3.Connection, kind: str, cap: int) -> tuple[list[Edge], int]:
    """The edges of one `kind`, sorted (src, dst, origin), one per (src, dst) keeping `exact` over `heuristic`: at most
    `cap`, and the number there were. A row of another type is skipped."""
    rows = conn.execute(f"SELECT {_EDGE_COLUMNS} FROM edges WHERE kind = ? ORDER BY src, dst, (confidence = 'exact') DESC, origin",
                        (kind,))
    out: list[Edge] = []
    total = 0
    last: tuple[str, str] | None = None
    for row in rows:
        if not _typed(row, _EDGE_TYPES):
            continue
        edge = Edge(*row)
        if (edge.src, edge.dst) == last:
            continue
        last = (edge.src, edge.dst)
        total += 1
        if len(out) < cap:
            out.append(edge)
    return out, total


def file_ids(conn: sqlite3.Connection) -> dict[str, tuple[str, str]]:
    """The `(node id, kind)` of each path's `file` or `doc` node whose trust is not `model`; a path with several keeps
    the first by id. A row of another type is skipped."""
    out: dict[str, tuple[str, str]] = {}
    for row in conn.execute("SELECT path, id, kind FROM nodes WHERE kind IN ('file', 'doc') AND trust != 'model' ORDER BY id"):
        if _typed(row, (str, str, str)) and row[0] not in out:
            out[row[0]] = (row[1], row[2])
    return out


def route_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """The number of `route` nodes (trust not `model`) at each path. A row of another type is skipped."""
    return {row[0]: row[1] for row in conn.execute(
        "SELECT path, COUNT(*) FROM nodes WHERE kind = 'route' AND trust != 'model' GROUP BY path") if _typed(row, (str, int))}


def roots(conn: sqlite3.Connection, cap: int) -> list[Node]:
    """The inferred roots of the index, at most `cap`, trust never `model` (K9v §5 "Roots (inferred)"): first the `file`
    nodes that are not the source of a `tests` edge and not the target of an `imports`, `references` or `tests` edge, by
    path; then the symbols that are not in a test file (a `file` node that is the source of a `tests` edge) and not the
    target of a `calls` or `references` edge, by path, then line. A row of another type is skipped."""
    out: list[Node] = []
    files = (f"SELECT {_NODE} FROM nodes n WHERE n.kind = 'file' AND n.trust != 'model'"
             " AND NOT EXISTS (SELECT 1 FROM edges e WHERE e.src = n.id AND e.kind = 'tests')"
             " AND NOT EXISTS (SELECT 1 FROM edges e WHERE e.dst = n.id AND e.kind IN ('imports', 'references', 'tests'))"
             " ORDER BY n.path, n.id")
    symbols = (f"SELECT {_NODE} FROM nodes n WHERE n.kind = 'symbol' AND n.trust != 'model'"
               " AND n.path NOT IN (SELECT t.path FROM nodes t WHERE t.kind = 'file'"
               " AND EXISTS (SELECT 1 FROM edges e WHERE e.src = t.id AND e.kind = 'tests'))"
               " AND NOT EXISTS (SELECT 1 FROM edges e WHERE e.dst = n.id AND e.kind IN ('calls', 'references'))"
               " ORDER BY n.path, n.line, n.id")
    for sql in (files, symbols):
        for row in conn.execute(sql):
            if len(out) >= cap:
                return out
            if _typed(row, _NODE_TYPES):
                out.append(Node(*row))
    return out


def drop_file(conn: sqlite3.Connection, path: str) -> None:
    """Forget `path`: its row, its nodes and search rows, the edges it originated and its keys. Cached facts stay."""
    _drop_nodes(conn, path)
    conn.execute("DELETE FROM edges WHERE origin = ?", (path,))
    conn.execute("DELETE FROM provides WHERE path = ?", (path,))
    conn.execute("DELETE FROM wants WHERE path = ?", (path,))
    conn.execute("DELETE FROM endpoints WHERE path = ?", (path,))
    conn.execute("DELETE FROM resolved_calls WHERE path = ?", (path,))
    conn.execute("DELETE FROM resolve_counts WHERE path = ?", (path,))
    conn.execute("DELETE FROM files WHERE path = ?", (path,))


_WORDS = (re.compile(r"([a-z0-9])([A-Z])"), re.compile(r"([A-Z]+)([A-Z][a-z])"))


def _tokens(text: str) -> list[str]:
    """Lower-case `[a-z0-9]` words of `text`, split at camel-case boundaries first (`RunCapHold` is run, cap, hold)."""
    for pattern in _WORDS:
        text = pattern.sub(r"\1 \2", text)
    return re.findall(r"[a-z0-9]+", text.lower())


def _words(n: Node) -> list[str]:
    """The words a node is searched by: its name's, and for a route its signature's too (its operationId, its
    template as written, an RPC's argument types)."""
    return _tokens(n.name) + (_tokens(n.signature) if n.kind == "route" else [])


def replace_graph(conn: sqlite3.Connection, path: str, nodes: Sequence[Node], edges: Sequence[Edge]) -> None:
    """Make `nodes` the nodes of `path` and `edges` the edges `path` originated, replacing what was there.

    A node whose `path` or an edge whose `origin` is another path is a caller bug (`ValueError`, nothing changed).
    A repeated node id keeps the last node; a repeated edge keeps the last one.
    """
    if any(n.path != path for n in nodes) or any(e.origin != path for e in edges):
        raise ValueError(f"replace_graph({path!r}) was given a node or an edge of another path")
    _drop_nodes(conn, path)
    conn.execute("DELETE FROM edges WHERE origin = ?", (path,))
    row = conn.execute("SELECT blob FROM files WHERE path = ?", (path,)).fetchone()
    blob = row[0] if row else ""
    for n in sorted({n.id: n for n in nodes}.values(), key=lambda n: n.id):
        old = conn.execute("SELECT rowid FROM nodes WHERE id = ?", (n.id,)).fetchone()
        if old is not None:  # the id is another path's: it moves here, and its search row goes with the old node
            conn.execute("DELETE FROM search WHERE rowid = ?", (old[0],))
            conn.execute("DELETE FROM nodes WHERE rowid = ?", (old[0],))
        cursor = conn.execute(
            "INSERT INTO nodes (id, kind, name, path, line, end_line, trust, signature, text, blob) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (n.id, n.kind, n.name, n.path, n.line, n.end, n.trust, n.signature, n.text, blob),
        )
        conn.execute(
            "INSERT INTO search (rowid, node_id, name, words, path, text) VALUES (?, ?, ?, ?, ?, ?)",
            (cursor.lastrowid, n.id, n.name, " ".join(_words(n)), n.path, n.text),
        )
    conn.executemany(
        "INSERT OR REPLACE INTO edges (src, dst, kind, confidence, origin) VALUES (?, ?, ?, ?, ?)",
        [(e.src, e.dst, e.kind, e.confidence, e.origin) for e in edges],
    )


def purge_search(conn: sqlite3.Connection) -> None:
    """Rewrite the search index as one segment. A deleted FTS5 row leaves its words in the old segments until they
    are merged; this drops them, so the words of a path now left out are in no table (`secure_delete` zeroes the
    freed pages)."""
    conn.execute("INSERT INTO search (search) VALUES ('optimize')")


# --- reading the graph ---

_NODE = "id, kind, name, path, line, end_line, trust, signature, text"


_NODE_TYPES = (str, str, str, str, int, int, str, str, str)
_EDGE_TYPES = (str, str, str, str, str)


def _typed(row: Sequence, types: tuple[type, ...]) -> bool:
    """Whether `row` holds exactly one value of each of `types` (a `bool` is never an `int` here)."""
    return len(row) == len(types) and all(type(value) is kind for value, kind in zip(row, types))


def _node(row: Sequence) -> Node:
    """A node from a row of `_NODE`. The store is untrusted, and SQLite keeps a value of another type in any column
    (a blob anywhere, text in `line`): such a row makes the store `Unusable`, never a node of the wrong types."""
    if not _typed(row, _NODE_TYPES):
        raise Unusable("a node row holds a value of another type")
    return Node(*row)


def _edge(row: Sequence) -> Edge:
    """An edge from a `src, dst, kind, confidence, origin` row, checked as `_node` checks a node row."""
    if not _typed(row, _EDGE_TYPES):
        raise Unusable("an edge row holds a value of another type")
    return Edge(*row)


def node(conn: sqlite3.Connection, node_id: str) -> Node | None:
    row = conn.execute(f"SELECT {_NODE} FROM nodes WHERE id = ?", (node_id,)).fetchone()
    return _node(row) if row else None


def nodes_at(conn: sqlite3.Connection, path: str) -> list[Node]:
    return [_node(row) for row in conn.execute(f"SELECT {_NODE} FROM nodes WHERE path = ? ORDER BY line, id", (path,))]


def search(conn: sqlite3.Connection, query: str, kind: str | None = None, limit: int = 10) -> list[Hit]:
    """Nodes matching any word of `query`, best first (bm25, then node id). `kind` keeps one node kind.

    The query becomes at most `QUERY_TOKENS` distinct `[a-z0-9]` words (camel case split, `QUERY_STOPWORDS` dropped), each double-quoted and
    joined with OR, as one bound `MATCH` parameter; a query with no word finds nothing. It never raises on odd text.
    """
    words = list(dict.fromkeys(token[:TOKEN_MAX] for token in _tokens(query)))
    tokens = ([w for w in words if w not in QUERY_STOPWORDS] or words)[:QUERY_TOKENS]
    limit = min(int(limit), SEARCH_MAX)
    if not tokens or limit <= 0:
        return []
    match = " OR ".join(f'"{token}"' for token in tokens)
    sql = (
        f"SELECT n.id, n.kind, n.name, n.path, n.line, n.end_line, n.trust, n.signature, n.text, {BM25} AS score "
        "FROM search JOIN nodes n ON n.rowid = search.rowid WHERE search MATCH ?"
    )
    params: list[object] = [match]
    if kind is not None:
        sql += " AND n.kind = ?"
        params.append(kind)
    sql += " ORDER BY score, n.id LIMIT ?"
    params.append(limit)
    return [Hit(_node(row[:9]), float(row[9])) for row in conn.execute(sql, params)]


def neighbours(conn: sqlite3.Connection, node_id: str, depth: int = 1) -> list[tuple[Edge, Node]]:
    """The edges within `depth` (1 to 3) hops of `node_id`, either direction, each with the node at its far end.

    Breadth first, level by level, each level in edge order, so the result is deterministic; at most
    `NEIGHBOURS_MAX` rows. An edge whose far end is not a node is skipped.
    """
    depth = max(1, min(int(depth), DEPTH_MAX))
    if node(conn, node_id) is None:
        return []
    seen_nodes = {node_id}
    seen_edges: set[tuple[str, str, str, str]] = set()
    frontier = [node_id]
    out: list[tuple[Edge, Node]] = []
    for _ in range(depth):
        found: list[tuple[tuple[str, str, str, str, str], str]] = []
        for here in frontier:
            for column, other in (("src", "dst"), ("dst", "src")):
                for row in conn.execute(
                    f"SELECT src, dst, kind, confidence, origin FROM edges WHERE {column} = ? ORDER BY src, dst, kind, origin LIMIT ?",
                    (here, NEIGHBOURS_MAX),
                ):
                    _edge(row)  # checked before its ids are sorted or looked up
                    found.append((row, row[1] if other == "dst" else row[0]))
        next_frontier: list[str] = []
        for row, far in sorted(found):
            key = (row[0], row[1], row[2], row[4])
            if key in seen_edges:
                continue
            target = node(conn, far)
            if target is None:
                continue
            seen_edges.add(key)
            out.append((_edge(row), target))
            if len(out) >= NEIGHBOURS_MAX:
                return out
            if far not in seen_nodes:
                seen_nodes.add(far)
                next_frontier.append(far)
        frontier = sorted(next_frontier)
        if not frontier:
            break
    return out


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    """`nodes`, `edges`, `files` (all), `files:<state>` for each state in use, `nodes:<kind>` for each context kind
    (`CONTEXT_COUNTED`) in use, `answers:human` / `answers:model` for each trust an answer node has, and `calls` (the
    `wants` rows whose key starts `call:`, one a file and key) when there is one."""
    out = {
        "nodes": conn.execute("SELECT COUNT(*) FROM nodes").fetchone()[0],
        "edges": conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0],
        "files": conn.execute("SELECT COUNT(*) FROM files").fetchone()[0],
    }
    for state, number in conn.execute("SELECT state, COUNT(*) FROM files GROUP BY state"):
        out[f"files:{state}"] = number
    for kind, number in conn.execute(f"SELECT kind, COUNT(*) FROM nodes WHERE kind IN ({', '.join('?' for _ in CONTEXT_COUNTED)})"
                                     " GROUP BY kind", CONTEXT_COUNTED):
        out[f"nodes:{kind}"] = number
    for trust, number in conn.execute("SELECT trust, COUNT(*) FROM nodes WHERE kind = 'answer' AND trust IN ('human', 'model')"
                                      " GROUP BY trust"):
        out[f"answers:{trust}"] = number
    calls = conn.execute("SELECT COUNT(*) FROM wants WHERE key >= 'call:' AND key < 'call;'").fetchone()[0]  # the key index
    if calls:
        out["calls"] = calls
    endpoints = _endpoint_count(conn)
    if endpoints:
        out["endpoints"] = endpoints
    for name, number in _resolve_counts(conn).items():
        out[name] = number
    return out


_UNRESOLVED_PART = re.compile(r"calls_unresolved: (\d{1,9})")


def _resolve_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """`calls_unresolved`: the call sites that named a client or a wrapper and gave no call: the `calls_unresolved: <n>`
    parts of the file notes (the worker's count; split at `; `, a number of at most nine digits, a part cut short or spelled
    another way counts nothing) plus the `resolve_counts` rows of that name (the resolution's). `calls_no_client`: those
    rows' sum, for a site of no wrapper whose argument was a path constant. Each is given only when not 0."""
    out: dict[str, int] = {}
    for (note,) in conn.execute("SELECT note FROM files WHERE note LIKE '%calls_unresolved%'"):
        for part in note.split("; ") if isinstance(note, str) else ():
            hit = _UNRESOLVED_PART.fullmatch(part)
            if hit is not None:
                out["calls_unresolved"] = out.get("calls_unresolved", 0) + int(hit.group(1))
    if _table(conn, "resolve_counts"):
        for name, number in conn.execute("SELECT name, SUM(n) FROM resolve_counts WHERE name IN (?, ?) GROUP BY name", RESOLVE_COUNT_NAMES):
            if type(number) is int and number > 0:
                out[name] = out.get(name, 0) + number
    return {name: number for name, number in out.items() if number}


def _endpoint_count(conn: sqlite3.Connection) -> int:
    """The rows of the `endpoints` table; 0 for a store that has none."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'endpoints'").fetchone() is None:
        return 0
    return conn.execute("SELECT COUNT(*) FROM endpoints").fetchone()[0]


_ENVOY_PART = re.compile(r"([a-z_]{1,32}): (\d{1,9})")


def envoy_dropped(conn: sqlite3.Connection) -> dict[str, int]:
    """What the Envoy reader left out, summed from the notes of the `envoy` files (each split at `; `): a part
    `<name>: <n>` adds n to `<name>` when the name is one of `ENVOY_NOTES` or starts `yaml_`. A part cut short by the
    note's length cap, or spelled any other way, counts nothing. The notes are untrusted text, so each number is at most
    nine digits."""
    out: dict[str, int] = {}
    for (note,) in conn.execute("SELECT note FROM files WHERE lang = 'envoy' AND note != ''"):
        for part in note.split("; ") if isinstance(note, str) else ():
            hit = _ENVOY_PART.fullmatch(part)
            if hit is not None and (hit.group(1) in ENVOY_NOTES or hit.group(1).startswith("yaml_")):
                out[hit.group(1)] = out.get(hit.group(1), 0) + int(hit.group(2))
    return {name: n for name, n in out.items() if n}


_DROPPED = re.compile(r"dropped (\d{1,9}) ([a-z_]{1,32}) with names outside")
_CUT = re.compile(r"cut [a-z_]{1,32} (?:from \d{1,9} )?to \d{1,9}")


def dropped(conn: sqlite3.Connection) -> dict[str, int]:
    """What the extractors left out of the indexed files, summed from the files' notes (each split at `; `):
    `dropped <N> <kind> with names outside ...` adds N to `<kind>`, and `cut <kind> from <N> to <M>` or
    `cut <kind> to <M>` adds 1 to `cut`. A part that is cut short by the note's length cap, or spelled any other
    way, counts nothing. The notes are untrusted text, so each number is at most nine digits."""
    out: dict[str, int] = {}
    for (note,) in conn.execute("SELECT note FROM files WHERE note != ''"):
        for part in note.split("; ") if isinstance(note, str) else ():
            if (hit := _DROPPED.match(part)) is not None:
                out[hit.group(2)] = out.get(hit.group(2), 0) + int(hit.group(1))
            elif _CUT.fullmatch(part) is not None:
                out["cut"] = out.get("cut", 0) + 1
    return {kind: n for kind, n in out.items() if n}


WHY_GROUPS = ("docs", "runs", "items", "specs", "plans", "decisions", "prs", "answers")
WHY_CAP = 20


def _sources(conn: sqlite3.Connection, dsts: Sequence[str], kind: str) -> set[str]:
    """The `src` of every edge of `kind` that ends at one of `dsts`."""
    found: set[str] = set()
    for at in range(0, len(dsts), _CHUNK):
        part = dsts[at:at + _CHUNK]
        marks = ", ".join("?" for _ in part)
        found.update(row[0] for row in conn.execute(f"SELECT DISTINCT src FROM edges WHERE kind = ? AND dst IN ({marks})", (kind, *part)))
    return found


def _targets(conn: sqlite3.Connection, srcs: Sequence[str], kind: str) -> set[str]:
    """The `dst` of every edge of `kind` that starts at one of `srcs`."""
    found: set[str] = set()
    for at in range(0, len(srcs), _CHUNK):
        part = srcs[at:at + _CHUNK]
        marks = ", ".join("?" for _ in part)
        found.update(row[0] for row in conn.execute(f"SELECT DISTINCT dst FROM edges WHERE kind = ? AND src IN ({marks})", (kind, *part)))
    return found


def _rows(conn: sqlite3.Connection, ids: Iterable[str], kinds: Sequence[str], *, trust: str | None = None) -> list[Node]:
    """The nodes among `ids` that exist, are of one of `kinds` (and `trust`), sorted by id."""
    found: list[Node] = []
    for node_id in sorted(set(ids)):
        row = node(conn, node_id)
        if row is not None and row.kind in kinds and (trust is None or row.trust == trust):
            found.append(row)
    return found


def why(conn: sqlite3.Connection, node_ids: Sequence[str], cap: int = WHY_CAP) -> dict[str, tuple[list[Node], int]]:
    """What explains the nodes `node_ids` (a file's, or a doc's): each group of `WHY_GROUPS` as its rows, sorted by
    id and cut to `cap`, with the number there were before the cut.

    `docs`: the docs with a `mentions` edge to one of them. `runs`: the runs that `touches` one. `items`: those runs'
    items. `specs` and `plans`: the docs that `specifies` and `implements` those items. `decisions`: the decision
    nodes in the spec docs. `prs`: the pull requests those runs contain. `answers`: the `human` answers they contain
    (a model's answer is not a precedent). Only an edge that has nodes at both ends counts."""
    ids = list(dict.fromkeys(node_ids))
    docs = _rows(conn, _sources(conn, ids, "mentions"), ("doc", "file"))
    runs = _rows(conn, _sources(conn, ids, "touches"), ("run",))
    run_ids = [r.id for r in runs]
    items = _rows(conn, _targets(conn, run_ids, "implements"), ("item",))
    item_ids = [i.id for i in items]
    specs = _rows(conn, _sources(conn, item_ids, "specifies"), ("doc", "file"))
    plans = _rows(conn, _sources(conn, item_ids, "implements"), ("doc", "file"))
    decisions = sorted({d.id: d for spec in specs for d in nodes_at(conn, spec.path) if d.kind == "decision"}.values(),
                       key=lambda d: d.id)
    contained = _targets(conn, run_ids, "contains")
    prs = _rows(conn, contained, ("pr",))
    answers = _rows(conn, contained, ("answer",), trust="human")
    groups = (docs, runs, items, specs, plans, decisions, prs, answers)
    return {name: (rows[:max(cap, 0)], len(rows)) for name, rows in zip(WHY_GROUPS, groups, strict=True)}


IMPORT_EDGES = ("imports", "references", "tests")


def importers(conn: sqlite3.Connection, paths: Sequence[str], cap: int, kinds: Sequence[str] = IMPORT_EDGES) -> list[tuple[str, str, str]]:
    """`(source path, edge kind, target path)` for each edge of `kinds` (`IMPORT_EDGES`, or a subset: the cap cuts only
    the rows of those) that ends at the file node, or at a symbol or route node (a `references` edge ends at one), of
    one of `paths` and starts in another file, once per source file, kind and target file, sorted and cut to `cap`.

    `sqlite3.Error` propagates: the caller catches it."""
    found: set[tuple[str, str, str]] = set()
    marked = ", ".join("?" for _ in kinds)
    for at in range(0, len(paths), _CHUNK):
        part = list(paths[at:at + _CHUNK])
        marks = ", ".join("?" for _ in part)
        query = (f"SELECT DISTINCT s.path, e.kind, d.path FROM edges e JOIN nodes d ON d.id = e.dst"
                 f" JOIN nodes s ON s.id = e.src WHERE e.kind IN ({marked}) AND d.kind IN ('file', 'symbol', 'route') AND d.path IN ({marks})"
                 " AND s.path != d.path ORDER BY s.path, e.kind, d.path LIMIT ?")
        found.update(row for row in conn.execute(query, (*kinds, *part, max(cap, 0))) if _typed(row, (str, str, str)))
    return sorted(found)[:max(cap, 0)]


def routes_at(conn: sqlite3.Connection, paths: Sequence[str], cap: int) -> list[tuple[str, str, int]]:
    """`(key, path, line)` of each `route` node at one of `paths` (its name is the key), sorted by path, line and key and
    cut to `cap` (and to `ROUTES_MAX`). Only the stored node rows are read, never a signature or a text, and a node whose
    trust is `model` is not one. A row of another type is skipped; the key is not checked here (the view rebuilds
    the line from it with `graph_http.key_text`, which does).

    `sqlite3.Error` propagates: the caller catches it."""
    cap = min(max(cap, 0), ROUTES_MAX)
    found: list[tuple[str, str, int]] = []
    if cap == 0:
        return found
    for at in range(0, len(paths), _CHUNK):
        part = list(paths[at:at + _CHUNK])
        marks = ", ".join("?" for _ in part)
        query = ("SELECT name, path, line FROM nodes WHERE kind = 'route' AND trust != 'model' AND"
                 f" path IN ({marks}) ORDER BY path, line, name LIMIT ?")
        found += [(row[0], row[1], row[2]) for row in conn.execute(query, (*part, cap)) if _typed(row, (str, str, int))]
    return sorted(found, key=lambda r: (r[1], r[2], r[0]))[:cap]


def calls_of(conn: sqlite3.Connection, path: str, cap: int = CALLS_MAX) -> list[tuple[str, int]]:
    """`(want key, line)` of each call in the stored facts of the file at `path`, of every kind (`call:`, `grpcsvc:`,
    `msgcall:`): one a key, with its lowest line, sorted by line and key and cut to `cap`. The calls the file's call sites
    resolve to (K9f, `resolved_of`) are merged in, the lowest line of a key winning, so a file with no facts row still lists
    them. Facts past `LINK_FACTS_MAX` or facts that fail `check_facts` give no facts' calls, and a key that fails its
    grammar (`_call_key`) is dropped.

    `sqlite3.Error` propagates: the caller catches it."""
    if cap <= 0:
        return []
    row = conn.execute("SELECT blob, lang, version FROM files WHERE path = ?", (path,)).fetchone()
    found = facts(conn, row[0], row[1], row[2], max_json=LINK_FACTS_MAX) if row is not None and _typed(row, (str, str, str)) else None
    lines = call_lines(found) if found is not None else {}
    for key, line in _resolved_lines(conn, path).items():
        lines[key] = min(line, lines.get(key, line))
    ordered = sorted(((line, key) for key, line in lines.items() if _call_key(key) is not None))
    return [(key, line) for line, key in ordered[:cap]]


def _resolved_lines(conn: sqlite3.Connection, path: str) -> dict[str, int]:
    """The lowest line of each `call:` key of `path`'s resolved calls."""
    out: dict[str, int] = {}
    for call in resolved_of(conn, path):
        key = f"{CALL}{call.method}:{call.path}"
        out[key] = min(call.line, out.get(key, call.line))
    return out


# --- what other repositories may link to: the offer and the ask ---
#
# Another repository's build sessions can rewrite its store, so every value read here is checked as data: a key
# must be a package key (`pkg:<ecosystem>/<name>`) or a module key (`MODULE_ECOSYSTEMS`) of the safe character set,
# a path `graph_link.safe_path`, a line an int in `1..LINE_MAX`. A value that fails drops its row. Each query takes
# at most `SCAN_FACTOR` times its cap of matching rows (an inner `LIMIT`, sorted only after it), so a store of junk
# rows costs a bounded walk, and the entries kept stop at the cap. `sqlite3.Error` still propagates: a damaged page
# (`DatabaseError`), or invalid UTF-8 in a TEXT cell (`OperationalError`); a caller reading another repository's
# store catches it.


def _package_key(value: object) -> str | None:
    """`value` when it is `pkg:<ecosystem>/<name>` of a known ecosystem and the safe character set, else None."""
    key = package_name(value)
    if key is None or not key.startswith("pkg:"):
        return None
    ecosystem, _, name = key[4:].partition("/")
    return key if ecosystem in ECOSYSTEMS and ecosystem and name else None


def _module_key(value: object) -> str | None:
    """`value` when it is a module key (`py:`, `ns:` or `type:` and a safe module name), else None."""
    if not isinstance(value, str):
        return None
    for prefix in MODULE_ECOSYSTEMS:
        if value.startswith(prefix):
            return value if module(value[len(prefix):]) is not None else None
    return None


def _proto_key(value: object) -> str | None:
    """`value` when it is a proto key of 2 segments or more: `protofile:` and a `specifier` path that ends `.proto`,
    has no leading `./` or `../` and no empty segment, or `proto:` and a dotted `ident` with no empty part. Else None;
    a one-segment key never leaves the repository, so the floor is held here, where keys are read."""
    if not isinstance(value, str):
        return None
    if value.startswith("protofile:"):
        path = value[len("protofile:"):]
        parts = path.split("/")
        ok = (specifier(path) is not None and path.endswith(".proto") and len(parts) >= 2 and all(parts)
              and parts[0] not in (".", ".."))
        return value if ok else None
    if value.startswith("proto:"):
        package = value[len("proto:"):]
        return value if ident(package) is not None and "." in package and all(package.split(".")) else None
    return None


def _http_key(value: object) -> str | None:
    """`value` when it is a route key `http:<METHOD>:<template>`: a method of `ROUTE_METHODS` and a template of K3b's
    grammar (ASCII only, `graph_http.split_key`), else None."""
    return value if isinstance(value, str) and split_key(value, HTTP) is not None else None


def _grpc_key(value: object) -> str | None:
    """`value` when it is a gRPC method key `grpc:<package>.<Service>/<Method>` (`rpc_path_ok`), else None."""
    return value if isinstance(value, str) and value.startswith(GRPC) and rpc_path_ok(value[len(GRPC):]) else None


def _msg_key(value: object) -> str | None:
    """`value` when it is a message key `msg:<name>` with a name that fits `MSG_NAME`, else None."""
    return value if isinstance(value, str) and value.startswith(MSG) and MSG_NAME.fullmatch(value[len(MSG):]) else None


def _grpcsvc_key(value: object) -> str | None:
    """`value` when it is a gRPC call's want `grpcsvc:<package>.<Service>/<Method>`, checked as `_grpc_key`, else None."""
    return value if isinstance(value, str) and value.startswith(GRPC_WANT) and rpc_path_ok(value[len(GRPC_WANT):]) else None


def _msgcall_key(value: object) -> str | None:
    """`value` when it is a message call's want `msgcall:<name>`, checked as `_msg_key`, else None."""
    return value if isinstance(value, str) and value.startswith(MSG_WANT) and MSG_NAME.fullmatch(value[len(MSG_WANT):]) else None


def _call_key(value: object) -> str | None:
    """`value` when it is a call's want: `call:<METHOD>:<template>` (checked as `_http_key` checks a route key),
    `grpcsvc:` or `msgcall:`, else None."""
    if isinstance(value, str) and split_key(value, CALL) is not None:
        return value
    return _grpcsvc_key(value) or _msgcall_key(value)


def _wanted_key(value: object) -> str | None:
    """A want's key that may link: a module key, a proto key, a call's want (`call:`, `grpcsvc:`, `msgcall:`), or a
    `pkg:npm/` or `pkg:go/` package key."""
    key = _module_key(value)
    if key is not None:
        return key
    key = _proto_key(value)
    if key is not None:
        return key
    key = _call_key(value)
    if key is not None:
        return key
    key = _package_key(value)
    return key if key is not None and key.startswith(WANTED_PACKAGES) else None


def _gw_key(value: object) -> str | None:
    """`value` when it is a gateway endpoint's key `gw:<match>:<prefix>`: a match of `ENDPOINT_MATCHES` and a prefix of
    the Endpoint grammar (never `/` alone, never a trailing `/`), else None."""
    if not isinstance(value, str) or not value.startswith("gw:"):
        return None
    match, _, prefix = value[3:].partition(":")
    return value if match in ENDPOINT_MATCHES and endpoint_prefix_ok(prefix) else None


def link_key_fits(key: object, grain: object) -> bool:
    """Whether a link row's `key` is of the store's grammar for its `grain`: a package key (`_package_key`) for
    `package`, a module key (`_module_key`) for `module`, a proto key (`_proto_key`) for `proto`, a route key
    (`_http_key`) or a gateway key (`_gw_key`) for `http`, a gRPC method key (`_grpc_key`) for `grpc`, a message key (`_msg_key`) for `message`.
    A links file is read again with this, since anything that can write the user's state dir
    can rewrite it."""
    if grain == "package":
        return _package_key(key) is not None
    if grain == "module":
        return _module_key(key) is not None
    if grain == "proto":
        return _proto_key(key) is not None
    if grain == "http":
        return (_http_key(key) or _gw_key(key)) is not None
    if grain == "grpc":
        return _grpc_key(key) is not None
    if grain == "message":
        return _msg_key(key) is not None
    return False


def _prefixed(column: str, prefixes: Sequence[str]) -> tuple[str, list[str]]:
    """An SQL test that `column` starts with one of `prefixes`, and its bound parameters."""
    sql = " OR ".join(f"substr({column}, 1, {len(prefix)}) = ?" for prefix in prefixes)
    return f"({sql})", list(prefixes)


class _Ticks:
    """Call `check` once every `CHECK_EVERY` rows (a deadline's test: it raises to stop the read)."""

    def __init__(self, check: Callable[[], None] | None) -> None:
        self.check, self.rows = check, 0

    def __call__(self) -> None:
        self.rows += 1
        if self.check is not None and self.rows % CHECK_EVERY == 0:
            self.check()


def _manifest_rows(conn: sqlite3.Connection, kind: str, cap: int,
                   tick: Callable[[], None] | None = None) -> list[tuple[str, str, bool]]:
    """`(key, path, coarse)` of each `provides` or `needs` node that passes its checks, at most `cap`, sorted."""
    found: dict[tuple[str, str], bool] = {}
    query = ("SELECT n.name, n.path, f.version FROM (SELECT name, path FROM nodes WHERE kind = ? LIMIT ?) n"
             " LEFT JOIN files f ON f.path = n.path ORDER BY n.path, n.name")
    for name, path, version in conn.execute(query, (kind, cap * SCAN_FACTOR)):
        if tick is not None:
            tick()
        key = _package_key(name)
        if key is None or not safe_path(path) or (key, path) in found:
            continue
        found[(key, path)] = is_coarse(version)
        if len(found) >= cap:
            break
    return [(key, path, coarse) for (key, path), coarse in found.items()]


def _gateway_endpoints(conn: sqlite3.Connection, cap: int, tick: Callable[[], None]) -> tuple[GatewayEndpoint, ...]:
    """The store's Envoy endpoints as `GatewayEndpoint`s (`endpoints_of`: each row checked), at most `cap`."""
    found = []
    for stored in endpoints_of(conn, limit=cap * SCAN_FACTOR)[:cap]:
        tick()
        found.append(GatewayEndpoint(stored.path, stored.line, stored.match, stored.prefix, stored.rewrite, stored.cluster))
    return tuple(found)


def offer(conn: sqlite3.Connection, repo_id: str, *, check: Callable[[], None] | None = None) -> Offer:
    """What the store's repository offers: the packages its manifests declare, and each module key a file provides
    under the nearest package of the key's ecosystem (a module with no package is left out), each proto key a file
    provides (`_proto_key`), each HTTP route key a file provides (`_http_key`: an OpenAPI document's or code's), then each
    gRPC method key (`_grpc_key`) and message key (`_msg_key`); at most `OFFER_MAX` in all. A `grpcm:` key is never offered.
    Packages are indexed by their manifest's folder, so a module costs its path's depth. `check` is called every
    `CHECK_EVERY` rows read, and what it raises stops the read (a caller's deadline).

    `sqlite3.Error` propagates (a damaged page, invalid UTF-8 in a TEXT cell): the caller catches it."""
    cap = OFFER_MAX
    tick = _Ticks(check)
    packages = tuple(Package(key, path) for key, path, _ in _manifest_rows(conn, "provides", cap, tick))
    index = package_index(packages)
    where, params = _prefixed("key", list(MODULE_ECOSYSTEMS))
    modules: list[Module] = []
    seen: set[tuple[str, str]] = set()
    protos: list[Proto] = []
    if len(packages) < cap:
        query = (f"SELECT p.key, p.path, f.version FROM (SELECT key, path FROM provides WHERE {where} LIMIT ?) p"
                 " LEFT JOIN files f ON f.path = p.path ORDER BY p.path, p.key")
        for key, path, version in conn.execute(query, [*params, cap * SCAN_FACTOR]):
            tick()
            if _module_key(key) is None or not safe_path(path) or (key, path) in seen:
                continue
            ecosystem = next(eco for prefix, eco in MODULE_ECOSYSTEMS.items() if key.startswith(prefix))
            package = nearest_package(path, index, ecosystem)
            if package is None:
                continue
            seen.add((key, path))
            modules.append(Module(key, path, package.key, is_coarse(version)))
            if len(packages) + len(modules) >= cap:
                break
    where, params = _prefixed("key", PROTO_PREFIXES)
    if len(packages) + len(modules) < cap:
        query = f"SELECT key, path FROM (SELECT key, path FROM provides WHERE {where} LIMIT ?) ORDER BY path, key"
        for key, path in conn.execute(query, [*params, cap * SCAN_FACTOR]):
            tick()
            if _proto_key(key) is None or not safe_path(path) or (key, path) in seen:
                continue
            seen.add((key, path))
            protos.append(Proto(key, path))
            if len(packages) + len(modules) + len(protos) >= cap:
                break
    found: dict[str, list] = {HTTP: [], GRPC: [], MSG: []}
    checks = ((HTTP, _http_key, HttpRoute), (GRPC, _grpc_key, KeyedRoute), (MSG, _msg_key, KeyedRoute))
    for prefix, fits, make in checks:  # HTTP routes, then gRPC methods, then messages: each inside what the others leave
        taken = len(packages) + len(modules) + len(protos) + sum(len(rows) for rows in found.values())
        if taken >= cap:
            break
        query = ("SELECT p.key, p.path, f.version FROM (SELECT key, path FROM provides WHERE substr(key, 1, ?) = ? LIMIT ?) p"
                 " LEFT JOIN files f ON f.path = p.path ORDER BY p.path, p.key")
        for key, path, version in conn.execute(query, [len(prefix), prefix, cap * SCAN_FACTOR]):
            tick()
            if fits(key) is None or not safe_path(path) or (key, path) in seen:
                continue
            seen.add((key, path))
            found[prefix].append(make(key, path, is_coarse(version)))
            taken += 1
            if taken >= cap:
                break
    return Offer(repo_id, packages, tuple(modules), tuple(protos), tuple(found[HTTP]), tuple(found[GRPC]), tuple(found[MSG]),
                 _gateway_endpoints(conn, MAX_ENDPOINT_ROWS, tick))


def _line(conn: sqlite3.Connection, row: tuple, key: str, cache: dict[str, Facts | None],
          protos: dict[str, dict[str, int]], calls: dict[str, dict[str, int]] | None = None) -> int | None:
    """The line of the want `key` in the file `row` (`path, blob, lang, version`): the import that names it (for a
    `call:`, `grpcsvc:` or `msgcall:` key, the lowest line of a call with that key, resolved calls (K9f) included), else 1 (also when the file's facts are past
    `LINK_FACTS_MAX`); None when the line read is not an int in `1..LINE_MAX`. `protos` holds the last file's
    `proto_lines` and `calls` its `call_lines`, so its `proto:` and call wants cost one lookup each."""
    path, blob, lang, version = row
    if path not in cache:
        cache[path] = None
        if all(isinstance(value, str) for value in (blob, lang, version)):
            try:
                cache[path] = facts(conn, blob, lang, version, max_json=LINK_FACTS_MAX)
            except (TypeError, ValueError, RecursionError):
                cache[path] = None
    found = cache[path]
    if key.startswith((CALL, GRPC_WANT, MSG_WANT)):
        if calls is None:
            calls = {}
        if path not in calls:
            calls.clear()  # the wants come by path: only the file being read is kept
            calls[path] = call_lines(found) if found is not None else {}
            for resolved, at in _resolved_lines(conn, path).items():  # K9f: the calls its call sites resolve to, merged
                calls[path][resolved] = min(at, calls[path].get(resolved, at))
        line = calls[path].get(key, 1)
        return line if type(line) is int and 1 <= line <= LINE_MAX else None
    lines = None
    if found is not None and key.startswith("proto:"):
        if path not in protos:
            protos.clear()  # the wants come by path: only the file being read is kept
            protos[path] = proto_lines(found)
        lines = protos[path]
    line = import_line(found, key, lines) if found is not None else 1
    return line if type(line) is int and 1 <= line <= LINE_MAX else None


def ask(conn: sqlite3.Connection, repo_id: str, *, check: Callable[[], None] | None = None) -> Ask:
    """What the store's repository asks of others: each dependency its manifests declare (at line 1), and each key
    a file wants that may link and that no file of this store provides (at the import's line; a `call:`, `grpcsvc:` or
    `msgcall:` key, which no file provides, at its lowest call's line, even when the store provides the route itself);
    at most `ASK_MAX`. The call keys are read last, in a query of their own, for what the needs and the other wants leave
    of `ASK_MAX` (as `offer` reads routes last), so a repository's many calls never crowd out its package, module and
    proto wants. A `grpcm:` key or a `msg:` want is never asked.
    `check` is called every `CHECK_EVERY` rows read, and what it raises stops the read (a caller's deadline).

    The needs are not filtered against the store's own provides: a manifest that needs a package the repository
    also declares keeps that need. `sqlite3.Error` propagates (a damaged page, invalid UTF-8 in a TEXT cell): the
    caller catches it."""
    cap = ASK_MAX
    tick = _Ticks(check)
    needs = tuple(Want(key, path, 1, coarse) for key, path, coarse in _manifest_rows(conn, "needs", cap, tick))
    wants: list[Want] = []
    seen: set[tuple[str, str]] = set()
    cache: dict[str, Facts | None] = {}
    protos: dict[str, dict[str, int]] = {}
    calls: dict[str, dict[str, int]] = {}
    for prefixes in ([*MODULE_ECOSYSTEMS, *PROTO_PREFIXES, *WANTED_PACKAGES], [CALL, GRPC_WANT, MSG_WANT]):
        if len(needs) + len(wants) >= cap:
            break
        where, params = _prefixed("v.key", prefixes)
        query = ("SELECT w.key, w.path, f.blob, f.lang, f.version FROM (SELECT key, path FROM wants v"
                 f" WHERE {where} AND NOT EXISTS (SELECT 1 FROM provides p WHERE p.key = v.key) LIMIT ?) w"
                 " LEFT JOIN files f ON f.path = w.path ORDER BY w.path, w.key")
        for key, path, blob, lang, version in conn.execute(query, [*params, cap * SCAN_FACTOR]):
            tick()
            if _wanted_key(key) is None or not safe_path(path) or (key, path) in seen:
                continue
            line = _line(conn, (path, blob, lang, version), key, cache, protos, calls)
            if line is None:
                continue
            seen.add((key, path))
            wants.append(Want(key, path, line, is_coarse(version)))
            if len(needs) + len(wants) >= cap:
                break
    return Ask(repo_id, needs, tuple(wants), _gateway_endpoints(conn, MAX_ENDPOINT_ROWS, tick))


TYPE_NAMES_MAX = OFFER_MAX  # most names one `type_names` returns
_TYPE_WORDS = ("class", "interface", "record", "struct")
_TYPE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,199}")


def type_names(conn: sqlite3.Connection, cap: int = TYPE_NAMES_MAX) -> frozenset[str]:
    """The names of the types the store declares, at most `cap` (the first by name): a symbol with no `.` in its name
    whose signature, before its first `(`, has the word `class`, `interface`, `record` or `struct`, and the last segment
    of each `type:` key a file provides. Each name fully matches `[A-Za-z_][A-Za-z0-9_]{0,199}`: a value that does not is
    left out. Each query takes at most `SCAN_FACTOR` times `cap` rows.

    `sqlite3.Error` propagates: the caller catches it."""
    cap = max(cap, 0)
    names: set[str] = set()
    if cap == 0:
        return frozenset()
    words = " OR ".join(f"instr(signature, '{word}') > 0" for word in _TYPE_WORDS)
    query = ("SELECT name, signature FROM (SELECT name, signature FROM nodes WHERE kind = 'symbol' AND instr(name, '.') = 0"
             f" AND ({words}) LIMIT ?)")
    for name, signature in conn.execute(query, (cap * SCAN_FACTOR,)):
        if not _typed((name, signature), (str, str)) or "." in name or _TYPE_NAME.fullmatch(name) is None:
            continue
        if any(word in _TYPE_WORDS for word in re.findall(r"[A-Za-z_]+", signature.split("(", 1)[0])):
            names.add(name)
    for (key,) in conn.execute("SELECT key FROM (SELECT key FROM provides WHERE substr(key, 1, 5) = 'type:' LIMIT ?)",
                               (cap * SCAN_FACTOR,)):
        if isinstance(key, str):
            last = re.split(r"[.:]", key[len("type:"):])[-1]
            if _TYPE_NAME.fullmatch(last) is not None:
                names.add(last)
    return frozenset(sorted(names)[:cap])


def link_digest(conn: sqlite3.Connection) -> str:
    """16 hex of the sha256 over the sorted `(key, path, blob, version)` rows the offer and the ask are read from, in
    one query, each with its file's blob id and extractor version: it moves when a package, a module, a need or a
    linkable want comes or goes, and on any edit to a file that holds one (a moved import line, a coarse or exact
    read of it), since those set a want's line and a row's confidence. An edit to a file with none leaves it. HTTP
    route keys (`http:`, `grpc:`, `msg:`; provided) and call keys (`call:`, `grpcsvc:`, `msgcall:`; wanted) count;
    `httpseg:` and `grpcm:` keys never do. So does each Envoy endpoint (`endpoints`: match, prefix, rewrite, cluster and
    line, with its file), which the links' gateway rows and proposals are read from."""
    modules, module_params = _prefixed("x.key", [*MODULE_ECOSYSTEMS, *PROTO_PREFIXES, HTTP, GRPC, MSG])
    wanted, wanted_params = _prefixed("x.key", [*MODULE_ECOSYSTEMS, *PROTO_PREFIXES, *WANTED_PACKAGES, CALL, GRPC_WANT, MSG_WANT])
    file = "LEFT JOIN files f ON f.path = x.path"
    query = (
        f"SELECT 'p', x.name, x.path, f.blob, f.version FROM nodes x {file} WHERE x.kind = 'provides'"
        f" UNION ALL SELECT 'n', x.name, x.path, f.blob, f.version FROM nodes x {file} WHERE x.kind = 'needs'"
        f" UNION ALL SELECT 'm', x.key, x.path, f.blob, f.version FROM provides x {file} WHERE {modules}"
        f" UNION ALL SELECT 'w', x.key, x.path, f.blob, f.version FROM wants x {file} WHERE {wanted}"
        " AND NOT EXISTS (SELECT 1 FROM provides p WHERE p.key = x.key)"
    )
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'endpoints'").fetchone() is not None:
        query += (" UNION ALL SELECT 'e', x.match || ' ' || x.prefix || ' ' || x.rewrite || ' ' || x.cluster || ' ' || x.line,"
                  f" x.path, f.blob, f.version FROM endpoints x {file}")  # a gateway's route moves its digest too
    query += " ORDER BY 1, 2, 3, 4, 5"
    digest = hashlib.sha256()
    for row in conn.execute(query, [*module_params, *wanted_params]):
        key = str(row[1])
        if row[0] in ("m", "w") and key.startswith(PROTO_PREFIXES) and _proto_key(row[1]) is None:
            continue  # a proto key under the floor or off the grammar is never read, so it moves nothing
        if (row[0] == "m" and key.startswith(HTTP) and _http_key(row[1]) is None) or (
                row[0] == "m" and key.startswith(GRPC) and _grpc_key(row[1]) is None) or (
                row[0] == "m" and key.startswith(MSG) and _msg_key(row[1]) is None) or (
                row[0] == "w" and key.startswith((CALL, GRPC_WANT, MSG_WANT)) and _call_key(row[1]) is None):
            continue  # nor does a route or call key off the grammar
        digest.update(json.dumps([str(value) for value in row]).encode("utf-8") + b"\n")
    return digest.hexdigest()[:16]


_DUMPED = {
    "meta": "key, value",
    "files": "path, blob, mode, lang, state, version, note",
    "facts": "blob, lang, version, json, lines",
    "provides": "key, path",
    "wants": "key, path",
    "nodes": "id, kind, name, path, line, end_line, trust, signature, text, blob",
    "edges": "src, dst, kind, confidence, origin",
    "ignore_files": "directory, text",
    "search": "node_id, name, words, path, text",
    "resolved_calls": "line, method, path, template",
    "resolve_counts": "n, name, path",
}


def dump(conn: sqlite3.Connection) -> dict[str, list[tuple]]:
    """Every table's rows, sorted, with no rowid, counter or insertion order in them: stores built by different
    routes (a full build, a delta) hold the same graph exactly when their dumps are equal. `facts` is a cache that
    depends on history, and `meta` holds `built_at`; a comparison that wants only the graph skips those two."""
    return {table: sorted(tuple(row) for row in conn.execute(f"SELECT {columns} FROM {table}")) for table, columns in _DUMPED.items()}
