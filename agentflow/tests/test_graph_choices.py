"""graph_choices: the aggregate counts the repos view reads from a store (K9v §4), over hand-made stores."""

from __future__ import annotations

import sqlite3

from test_graph_flow_k9b import file_node, route, store as store, sym

from agentflow import graph_choices, graph_store
from agentflow.graph_model import Node

COMMIT = "0123456789abcdef0123456789abcdef01234567"


def make(path, nodes, files, meta=None):
    """A published store holding `nodes` and a `files` row for each `(path, lang, state)`, opened for reading."""
    conn, temp = graph_store.begin(path)
    for name, lang, state in files:
        graph_store.put_file(conn, graph_store.FileRow(name, f"blob-{name}", "100644", lang, state, 1, ""))
    for at in sorted({n.path for n in nodes}):
        graph_store.replace_graph(conn, at, [n for n in nodes if n.path == at], [])
    graph_store.set_meta(conn, **({"commit": COMMIT, "built_at": "1700000000"} if meta is None else meta))
    graph_store.publish(conn, temp, path)
    return graph_store.open_read(path)


def test_aggregate_reads_counts_language_commit_and_date(store):
    model_route = Node("r:route:b.py#http:GET:/model", "route", "http:GET:/model", "b.py", 1, 1, "model", "", "")
    nodes = [route("a.py", "http:GET:/a"), route("b.py", "http:GET:/b"), model_route, sym("a.py", "f"), file_node("a.py")]
    files = [("a.py", "python", "indexed"), ("b.py", "python", "indexed"), ("c.py", "python", "unparsed"),
             ("README.md", "markdown", "indexed"), ("pyproject.toml", "manifest", "indexed"),
             ("old.py", "python", "ignored")]
    conn = make(store, nodes, files)
    try:
        agg = graph_choices.aggregate(conn)
    finally:
        conn.close()
    assert (agg.files, agg.routes, agg.language) == (5, 2, "python")
    assert agg.langs == (("python", 3),) and agg.commit == COMMIT[:8] and agg.indexed_on == "2023-11-14"


def test_aggregate_orders_languages_by_count_then_name(store):
    files = [("a.go", "go", "indexed"), ("b.go", "go", "indexed"), ("a.py", "python", "indexed"),
             ("b.py", "python", "indexed"), ("a.ts", "typescript", "indexed")]
    conn = make(store, [], files)
    try:
        agg = graph_choices.aggregate(conn)
    finally:
        conn.close()
    assert agg.langs == (("go", 2), ("python", 2), ("typescript", 1)) and agg.language == "go"


def test_aggregate_drops_hostile_languages(store):
    files = [("a", "<script>", "indexed"), ("b", "x" * 10_000, "indexed"), ("c", "python\n", "indexed")]
    conn = make(store, [], files)
    conn.close()
    raw = sqlite3.connect(str(store))
    raw.execute("INSERT INTO files (path, blob, mode, lang, state, version, note) VALUES ('d', 'b', '100644', 7, 'indexed', 1, '')")
    raw.commit()
    raw.close()
    conn = graph_store.open_read(store)
    try:
        agg = graph_choices.aggregate(conn)
    finally:
        conn.close()
    assert (agg.language, agg.langs, agg.files) == ("", (), 0)


def test_aggregate_drops_a_malformed_commit_and_date(store):
    conn = make(store, [], [("a.py", "python", "indexed")], meta={"commit": "<script>", "built_at": "soon"})
    try:
        agg = graph_choices.aggregate(conn)
    finally:
        conn.close()
    assert (agg.commit, agg.indexed_on, agg.files) == ("", "date unknown", 1)


def test_aggregate_reads_only_three_tables(store):
    conn = make(store, [route("a.py", "http:GET:/a")], [("a.py", "python", "indexed")])
    seen: set[str] = set()

    def authorize(action, first, second, db, trigger):
        if action == sqlite3.SQLITE_READ:
            seen.add(first)
        return sqlite3.SQLITE_OK

    conn.set_authorizer(authorize)
    try:
        graph_choices.aggregate(conn)
    finally:
        conn.close()
    assert seen and seen <= {"files", "nodes", "meta"}


def test_aggregate_of_a_broken_store_is_empty(store, tmp_path):
    conn = make(store, [], [("a.py", "python", "indexed")])
    conn.set_progress_handler(lambda: 1, 1)  # every statement is interrupted
    try:
        assert graph_choices.aggregate(conn) == graph_choices.EMPTY
    finally:
        conn.close()
    path = graph_store.path_for(tmp_path / "other")
    conn = make(path, [], [("a.py", "python", "indexed")])
    conn.close()
    raw = sqlite3.connect(str(path))
    raw.execute("DROP TABLE files")
    raw.commit()
    raw.close()
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        assert graph_choices.aggregate(conn) == graph_choices.EMPTY
    finally:
        conn.close()
