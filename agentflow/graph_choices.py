"""What the dashboard's Graph tab offers to pick (K9v), starting with the aggregate counts of a store.

`aggregate` reads three small facts of one store (how many files and routes it holds, the languages of its files, the
commit and date it indexes) and nothing else: three bounded queries, no node text, no path. A sibling repository's
store is hostile input, so each value is checked against a fixed shape (a language must be one `graph_select` can
assign, a commit must be hex) and a store that cannot be read, or is interrupted, gives `EMPTY`. It never raises.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from agentflow import graph_impact, graph_links, graph_store
from agentflow.graph_select import LANGUAGES

IGNORED_LANGS = ("markdown", "manifest")  # counted as files, never named as a repository's language
LANGS_MAX = 64  # the most `files.lang` groups read
COMMIT_CHARS = 8
VALUE_CHARS = 65  # the longest part of a language, commit or date read (a commit is at most 64 characters)
_FAILURES = (sqlite3.Error, graph_store.Unusable, ValueError, TypeError, OverflowError, MemoryError)


@dataclass(frozen=True)
class Aggregate:
    files: int
    routes: int
    language: str  # the source language with the most files, or ""
    langs: tuple[tuple[str, int], ...]  # source languages by count (descending), then name
    commit: str  # 8 hex, or ""
    indexed_on: str  # `YYYY-MM-DD`, or `graph_impact.DATE_UNKNOWN`


EMPTY = Aggregate(0, 0, "", (), "", graph_impact.DATE_UNKNOWN)


def _count(value: object) -> int:
    return value if type(value) is int and value >= 0 else 0


def aggregate(conn: sqlite3.Connection) -> Aggregate:
    """The counts of `conn`'s store: three queries, each bounded. A value of the wrong type is skipped, and a language
    outside `graph_select.LANGUAGES` is dropped. `EMPTY` on any failure of the read."""
    try:
        marks = ", ".join("?" * len(graph_store.HAS_NODES))
        # A value is cut to `VALUE_CHARS` in SQL, so a hostile store cannot make this read a long text into memory.
        groups = conn.execute(
            f"SELECT substr(lang, 1, {VALUE_CHARS}) AS name, COUNT(*) FROM files WHERE state IN ({marks}) "
            f"GROUP BY name ORDER BY 2 DESC, 1 LIMIT {LANGS_MAX}",
            graph_store.HAS_NODES,
        ).fetchall()
        routes = conn.execute("SELECT COUNT(*) FROM nodes WHERE kind = 'route' AND trust != 'model'").fetchone()
        meta = dict(conn.execute(
            f"SELECT key, substr(value, 1, {VALUE_CHARS}) FROM meta WHERE key IN ('commit', 'built_at')").fetchall())
        counts = {lang: n for lang, n in groups if isinstance(lang, str) and lang in LANGUAGES and type(n) is int}
        langs = tuple(sorted(((lang, n) for lang, n in counts.items() if lang not in IGNORED_LANGS),
                             key=lambda item: (-item[1], item[0])))
        commit, built_at = meta.get("commit"), meta.get("built_at")
        short = commit[:COMMIT_CHARS] if isinstance(commit, str) and graph_links.COMMIT.fullmatch(commit) else ""
        dated = built_at if isinstance(built_at, str) and graph_links.EPOCH.fullmatch(built_at) else None
        return Aggregate(sum(counts.values()), _count(routes[0] if routes else 0), langs[0][0] if langs else "", langs,
                         short, graph_impact.indexed_on(dated))
    except _FAILURES:
        return EMPTY
