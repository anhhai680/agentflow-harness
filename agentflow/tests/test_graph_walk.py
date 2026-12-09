"""graph_walk: resolving a target by lookup and the module view, over a real built index."""

from __future__ import annotations

import builtins
import dataclasses
import os
import re
import sqlite3

import pytest
import test_graph_build as tgb
import test_graph_cli as cli
import test_graph_context as ctx
from conftest import PYTHON_CONFIG, run_git

from agentflow import graph_build, graph_impact, graph_store, graph_walk
from agentflow.config import GraphPolicy, load_config
from agentflow.graph_walk import Ambiguous, DEdge, DNode, Indexed, Missing, Target

graph_repo = ctx.graph_repo  # the trace tests build on the context layer's repositories (backlog, specs, runs)
graph_repo_with_runs = ctx.graph_repo_with_runs

EXTRA = {
    "pkg/pyproject.toml": b'[project]\nname = "toypkg"\nversion = "1"\n',
    "api/routes.py": (b"from fastapi import FastAPI\n\nfrom pkg.cap import RunCapHold\nfrom pkg.slots import lease\n\n"
                      b"app = FastAPI()\n\n\n@app.get(\"/users/{id}\")\ndef get_user(id: str):\n"
                      b"    lease()\n    return RunCapHold().hold()\n"),
    "misc/dup.py": b"def get_user():\n    return 0\n",  # a second `get_user`, which nothing calls
}
ROUTE = "http:GET:/users/:"  # the key the build gives `@app.get("/users/{id}")`


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """The K1 toy repository plus a package, a FastAPI route and a duplicated name, indexed once."""
    root = cli.make_repo(tmp_path_factory.mktemp("walk") / "repo")
    for path, data in EXTRA.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(data)
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "-m", "more")
    graph_build.build(root, load_config(root / ".agentflow" / "config.yaml"), download=False)
    return root


@pytest.fixture(scope="module")
def conn(built):
    handle = graph_store.open_read(cli.store_of(built))
    yield handle
    handle.close()


def file_id(conn, path: str) -> str:
    return next(n.id for n in graph_store.nodes_at(conn, path) if n.kind in ("file", "doc"))


def paths_of(conn, sub) -> dict[str, graph_walk.DNode]:
    """The walk's nodes by file path (every key is a store node id)."""
    out = {}
    for node in sub.nodes:
        found = graph_store.node(conn, node.key)
        assert found is not None
        out[found.path] = node
    return out


def edges_of(conn, sub) -> set[tuple[str, str, str, str, bool]]:
    def path(key: str) -> str:
        return graph_store.node(conn, key).path

    return {(path(e.src), path(e.dst), e.kind, e.label, e.heuristic) for e in sub.edges}


def target(conn, view: str, text: str) -> Target:
    found = graph_walk.resolve(conn, view, text)
    assert isinstance(found, Target), found
    return found


# --- resolve ---


def test_resolve_forms(conn):
    cap = file_id(conn, "pkg/cap.py")
    assert target(conn, "module", cap).node.id == cap
    assert target(conn, "flow", cap).node.id == cap
    route = target(conn, "flow", ROUTE).node
    assert (route.kind, route.name, route.path) == ("route", ROUTE, "api/routes.py")
    assert target(conn, "module", "pkg/cap.py").node.id == cap
    assert target(conn, "module", "pkg") == Target(None, "pkg/")
    assert target(conn, "module", "pkg/") == Target(None, "pkg/")
    assert target(conn, "module", "docs/guide.md").node.kind == "doc"
    package = next(n for n in graph_store.nodes_at(conn, "pkg/pyproject.toml") if n.kind == "package")
    assert target(conn, "module", package.id).node.id == package.id
    symbol = target(conn, "flow", "RunCapHold").node
    assert (symbol.kind, symbol.id) == ("symbol", f"{cap.rsplit(':', 2)[0]}:symbol:pkg/cap.py#RunCapHold")
    assert target(conn, "flow", "pkg/cap.py").node.id == cap


def test_resolve_refusals(conn):
    assert isinstance(graph_walk.resolve(conn, "module", ""), Missing)
    assert isinstance(graph_walk.resolve(conn, "module", "x" * 513), Missing)
    assert graph_walk.resolve(conn, "trace", "pkg/cap.py") == Missing("a file node is not a target of the trace view")
    assert graph_walk.resolve(conn, "module", "nope.py") == Missing("no such target in the index: nope.py")
    assert graph_walk.resolve(conn, "flow", "pkg") == Missing("no such target in the index: pkg")  # a prefix is module only
    assert graph_walk.resolve(conn, "trace", "web") == Missing("no such target in the index: web")
    route = graph_store.nodes_at(conn, "api/routes.py")
    route_id = next(n.id for n in route if n.kind == "route")
    assert graph_walk.resolve(conn, "module", route_id) == Missing("a route node is not a target of the module view")
    package = next(n for n in graph_store.nodes_at(conn, "pkg/pyproject.toml") if n.kind == "package")
    assert graph_walk.resolve(conn, "flow", package.id) == Missing("a package node is not a target of the flow view")
    found = graph_walk.resolve(conn, "flow", "get_user")
    assert isinstance(found, Ambiguous)
    assert len(found.candidates) == 2 and list(found.candidates) == sorted(found.candidates)
    assert all(c.endswith("#get_user") for c in found.candidates)


def test_resolve_cuts_the_text_in_a_missing_message(conn):
    found = graph_walk.resolve(conn, "module", "n\x1b[31m" + "o" * 200)
    assert isinstance(found, Missing)
    assert found.message.startswith("no such target in the index: n\\x1b[31m")
    assert "\x1b" not in found.message
    assert len(found.message) == len("no such target in the index: ") + 80


@pytest.mark.parametrize("view", ["module", "flow", "trace"])
@pytest.mark.parametrize("text", ["../../etc/passwd", "pkg/../pkg/cap.py", "/etc/passwd", "%2e%2e/x", "C:\\x", "pkg/cap.py/"])
def test_resolve_never_treats_text_as_a_path(conn, monkeypatch, view, text):
    def refuse(*args, **kwargs):
        raise AssertionError("resolve touched the file system")

    monkeypatch.setattr(builtins, "open", refuse)
    monkeypatch.setattr(os, "stat", refuse)
    found = graph_walk.resolve(conn, view, text)
    if text == "pkg/cap.py/" and view != "trace":
        assert isinstance(found, Target)  # one trailing slash is dropped: the path is the file's own
    else:
        assert isinstance(found, Missing)
        assert found.message.startswith("no such target in the index: ") or found.message.endswith(f"of the {view} view")


def test_resolve_trace_item_and_spec_doc(graph_repo_with_runs):
    repo = graph_repo_with_runs
    assert repo.node("item:web") is not None
    assert repo.read(lambda c: target(c, "trace", "web").node.id) == "item:web"
    assert repo.read(lambda c: target(c, "trace", "item:web").node.id) == "item:web"
    assert repo.read(lambda c: target(c, "trace", "docs/specs/web.md").node.id) == "item:web"
    assert repo.read(graph_walk.resolve, "trace", "run:20261129-0900-web") == Missing(
        "a run node is not a target of the trace view")


def test_resolve_trace_doc_specifying_two_items_is_ambiguous(graph_repo):
    both = ctx.BACKLOG.replace("docs/specs/core.md", "docs/specs/web.md")
    graph_repo.commit({"backlog.yml": both.encode()})
    graph_repo.build()
    found = graph_repo.read(graph_walk.resolve, "trace", "docs/specs/web.md")
    assert found == Ambiguous(("item:core", "item:web"))


# --- the module view ---


def test_module_of_a_file_depth_1(conn):
    sub = graph_walk.module(conn, target(conn, "module", "pkg/cap.py"), 1, 60)
    assert sub.view == "module" and not sub.stopped
    assert sub.edges and all(e.grains == () for e in sub.edges)
    nodes = paths_of(conn, sub)
    assert set(nodes) == {"pkg/cap.py", "pkg/slots.py", "tests/test_cap.py", "api/routes.py"}
    assert nodes["pkg/cap.py"].layer == 0 and nodes["pkg/cap.py"].group == "module pkg/cap.py"
    for path in ("pkg/slots.py", "tests/test_cap.py", "api/routes.py"):
        assert (nodes[path].layer, nodes[path].group) == (1, "")
    assert all(n.kind == "file" and n.label.startswith("file ") for n in sub.nodes)
    assert nodes["pkg/cap.py"].label == "file pkg/cap.py"
    assert edges_of(conn, sub) == {
        ("pkg/cap.py", "pkg/slots.py", "imports", "imports", False),
        ("pkg/cap.py", "pkg/slots.py", "references", "references", True),  # RunCapHold.hold calls lease
        ("api/routes.py", "pkg/cap.py", "imports", "imports", False),
        ("api/routes.py", "pkg/cap.py", "references", "references", True),  # get_user uses RunCapHold
        ("tests/test_cap.py", "pkg/cap.py", "imports", "imports", False),
        ("tests/test_cap.py", "pkg/cap.py", "tests", "tests", True),
        ("tests/test_cap.py", "pkg/cap.py", "references", "references", True),  # test_hold uses RunCapHold
    }  # api/routes.py imports pkg/slots.py too, but neither end is in the module: no edge
    assert {i.repo for i in sub.indexed} == {""} and len(sub.indexed) == 1


def test_module_of_a_doc_is_one_labelled_node(conn):
    sub = graph_walk.module(conn, target(conn, "module", "README.md"), 1, 60)
    assert [(n.kind, n.label, n.group) for n in sub.nodes] == [("doc", "doc README.md", "module README.md")]
    assert sub.edges == ()


def test_module_of_a_directory_and_a_package(conn):
    package = next(n for n in graph_store.nodes_at(conn, "pkg/pyproject.toml") if n.kind == "package")
    by_dir = graph_walk.module(conn, target(conn, "module", "pkg/"), 1, 60)
    by_package = graph_walk.module(conn, target(conn, "module", package.id), 1, 60)
    assert by_dir == by_package
    nodes = paths_of(conn, by_dir)
    inside = {p for p, n in nodes.items() if n.group}
    assert inside == {"pkg/cap.py", "pkg/pyproject.toml", "pkg/slots.py"}
    assert {nodes[p].group for p in inside} == {"module pkg"}
    assert {p for p, n in nodes.items() if not n.group} == {"api/routes.py", "tests/test_cap.py"}
    assert ("pkg/cap.py", "pkg/slots.py", "imports", "imports", False) in edges_of(conn, by_dir)  # inside the module


def test_module_depth_2_repeats_from_the_files_depth_1_added(conn):
    root = target(conn, "module", "pkg/slots.py")
    one = graph_walk.module(conn, root, 1, 60)
    assert set(paths_of(conn, one)) == {"pkg/slots.py", "pkg/cap.py", "api/routes.py"}
    assert ("api/routes.py", "pkg/cap.py", "imports", "imports", False) not in edges_of(conn, one)  # both ends outside
    two = graph_walk.module(conn, root, 2, 60)
    nodes = paths_of(conn, two)
    assert set(nodes) == {"pkg/slots.py", "pkg/cap.py", "api/routes.py", "tests/test_cap.py"}
    assert nodes["tests/test_cap.py"].layer == 2
    assert ("api/routes.py", "pkg/cap.py", "imports", "imports", False) in edges_of(conn, two)
    assert ("tests/test_cap.py", "pkg/cap.py", "tests", "tests", True) in edges_of(conn, two)
    assert graph_walk.module(conn, root, 3, 60) == two  # nothing is left to add


def test_module_edges_name_only_nodes_of_the_walk(conn):
    for text in ("pkg/cap.py", "pkg/", "tests/test_cap.py"):
        sub = graph_walk.module(conn, target(conn, "module", text), 2, 60)
        keys = {n.key for n in sub.nodes}
        assert len(keys) == len(sub.nodes)
        assert all(e.src in keys and e.dst in keys and e.src != e.dst for e in sub.edges)


def test_module_labels_are_clean(conn):
    sub = graph_walk.module(conn, target(conn, "module", "b\u202e.py"), 1, 60)
    assert [n.label for n in sub.nodes] == ["file b_.py"]
    assert [n.group for n in sub.nodes] == ["module b_.py"]


def test_module_walk_stops_at_the_hard_stop(conn, monkeypatch):
    monkeypatch.setattr(graph_walk, "HARD_STOP", 1)
    sub = graph_walk.module(conn, target(conn, "module", "pkg/cap.py"), 3, 2)
    assert sub.stopped and len(sub.nodes) == 2
    keys = {n.key for n in sub.nodes}
    assert all(e.src in keys and e.dst in keys for e in sub.edges)
    wide = graph_walk.module(conn, target(conn, "module", "pkg/"), 1, 2)  # three files are in the module itself
    assert wide.stopped and len(wide.nodes) == 2


def test_module_walk_that_fits_is_not_stopped(conn):
    assert not graph_walk.module(conn, target(conn, "module", "pkg/"), 3, 60).stopped


# --- flow ---


def symbol_id(conn, path: str, name: str) -> str:
    """The id of the symbol `name` defined in `path` (the name alone is ambiguous: `misc/dup.py` has a `get_user`)."""
    hits = graph_store.search(conn, name, kind="symbol", limit=graph_store.SEARCH_MAX)
    return next(h.node.id for h in hits if h.node.name == name and h.node.path == path)


def by_label(sub) -> dict[str, graph_walk.DNode]:
    return {n.label: n for n in sub.nodes}


def label_edges(sub) -> set[tuple[str, str, str, bool]]:
    name = {n.key: n.label for n in sub.nodes}
    return {(name[e.src], name[e.dst], e.kind, e.heuristic) for e in sub.edges}


def test_flow_from_a_route_starts_at_its_handler(conn):
    sub = graph_walk.flow(conn, target(conn, "flow", ROUTE), 4, 60, None, "")
    nodes, edges = by_label(sub), label_edges(sub)
    assert nodes["route GET /users/_"].layer == 0 and nodes["symbol get_user"].layer == 0
    assert "file api/routes.py" not in nodes  # no walk starts at a whole file for a route any more
    assert ("route GET /users/_", "symbol get_user", "handled_by", False) in edges  # K9c: the decorator's function, stored, exact
    assert nodes["symbol RunCapHold"].layer == 1  # Python has call facts: building a class is a `calls` step, not a mention
    assert ("symbol get_user", "symbol RunCapHold", "calls", False) in edges
    assert not any(kind == "references" for _, _, kind, _ in edges)
    assert sub.fallback == ()
    assert not sub.stopped and sub.more == 0
    shallow = graph_walk.flow(conn, target(conn, "flow", ROUTE), 0, 60, None, "")  # the walk stops at depth
    assert {n.layer for n in shallow.nodes} == {0} and "symbol RunCapHold" not in by_label(shallow)
    keys = {n.key for n in shallow.nodes}
    assert all(e.src in keys and e.dst in keys for e in shallow.edges)


def test_flow_from_a_symbol_and_a_file(conn):
    from_symbol = graph_walk.flow(conn, target(conn, "flow", symbol_id(conn, "api/routes.py", "get_user")), 4, 60, None, "")
    from_file = graph_walk.flow(conn, target(conn, "flow", "api/routes.py"), 4, 60, None, "")
    assert by_label(from_symbol)["symbol get_user"].layer == 0
    assert by_label(from_file)["file api/routes.py"].layer == 0
    assert by_label(from_file)["symbol get_user"].layer == 0  # a file starts with its top-level symbols
    assert ("file api/routes.py", "symbol get_user", "contains", False) in label_edges(from_file)
    assert "file misc/dup.py" not in by_label(from_symbol)  # the other `get_user` is not this one's file


def test_flow_without_links_stops_at_the_edge(conn):
    sub = graph_walk.flow(conn, target(conn, "flow", ROUTE), 4, 60, None, "app")
    assert {n.kind for n in sub.nodes} <= {"route", "file", "symbol", "doc"}
    assert [i.repo for i in sub.indexed] == [""]


# --- the trace view ---

RUN_ID = ctx.RUN
SPEC_DOC = "docs/specs/web.md"
PLAN_DOC = "docs/plans/2026-01-01-web.md"


def layers_of(sub) -> dict[int, set[str]]:
    out: dict[int, set[str]] = {}
    for node in sub.nodes:
        out.setdefault(node.layer, set()).add(node.label)
    return out


def trace_item(repo, **kwargs):
    def walk(conn):
        return graph_walk.trace(conn, target(conn, "trace", "web"), 60, **kwargs)

    return repo.read(walk)


def test_trace_from_an_item(graph_repo_with_runs):
    sub = trace_item(graph_repo_with_runs)
    layers = layers_of(sub)
    assert sub.view == "trace" and not sub.stopped
    assert layers[0] == {"item core"} and layers[1] == {"item web"}
    assert layers[2] == {f"doc {SPEC_DOC}"}
    assert layers[3] == {"section Web", "section Decisions"}  # the "Use SQLite" decision is not drawn
    assert layers[4] == {f"doc {PLAN_DOC}"}
    assert layers[5] == {f"run {RUN_ID}", "run 20261129-0901-other"}  # both runs are on module `web`
    assert layers[6] == {"PR _7"}  # `#` is not a label character (§3), so clean() gives `_`
    assert layers[7] == {"file pkg/a.py"}
    assert sorted(layers) == list(range(8))
    assert {n.kind for n in sub.nodes}.isdisjoint({"answer", "decision", "question"})
    assert all(not e.heuristic for e in sub.edges)
    assert not any(n.current for n in sub.nodes)
    keys = {n.key for n in sub.nodes}
    assert all(e.src in keys and e.dst in keys for e in sub.edges)
    kinds = {(e.src, e.dst, e.kind) for e in sub.edges}
    repo = graph_repo_with_runs.repo_id
    assert ("item:web", "item:core", "depends_on") in kinds
    assert (f"{repo}:doc:{SPEC_DOC}#", "item:web", "specifies") in kinds
    assert (f"{repo}:doc:{PLAN_DOC}#", "item:web", "implements") in kinds
    assert (f"run:{RUN_ID}", f"{repo}:doc:{PLAN_DOC}#", "implements") in kinds
    assert (f"run:{RUN_ID}", "pr:7", "contains") in kinds
    assert (f"run:{RUN_ID}", f"{repo}:file:pkg/a.py#", "touches") in kinds
    from agentflow import graph_diagram

    text = graph_diagram.mermaid(graph_diagram.build(sub, 60, target="web"))
    assert "flowchart TD" in text


def test_trace_from_a_spec_doc(graph_repo_with_runs):
    repo = graph_repo_with_runs
    root = repo.read(lambda conn: target(conn, "trace", SPEC_DOC))
    assert root.node.id == "item:web"
    assert repo.read(lambda conn: graph_walk.trace(conn, root, 60)) == trace_item(repo)


def test_trace_run_id_marks_current(graph_repo_with_runs):
    sub = trace_item(graph_repo_with_runs, run_id=RUN_ID)
    assert {n.key for n in sub.nodes if n.current} == {f"run:{RUN_ID}", "pr:7"}
    other = trace_item(graph_repo_with_runs, run_id="20261129-0901-other")
    assert {n.key for n in other.nodes if n.current} == {"run:20261129-0901-other"}  # it holds no PR


def test_trace_runs_false_stops_after_plans(graph_repo_with_runs):
    sub = trace_item(graph_repo_with_runs, runs=False)
    assert max(n.layer for n in sub.nodes) == 4
    assert {n.kind for n in sub.nodes}.isdisjoint({"run", "pr", "file"})
    assert "touches" not in {e.kind for e in sub.edges}


def test_trace_from_a_run_root(graph_repo_with_runs):
    repo = graph_repo_with_runs

    def walk(conn):
        root = Target(graph_store.node(conn, f"run:{RUN_ID}"))
        return graph_walk.trace(conn, root, 60, run_id=RUN_ID)

    sub = repo.read(walk)
    layers = layers_of(sub)
    assert layers[0] == {f"doc {SPEC_DOC}", f"doc {PLAN_DOC}"}
    assert layers[1] == {f"run {RUN_ID}"} and layers[2] == {"PR _7"} and layers[3] == {"file pkg/a.py"}
    assert sorted(layers) == [0, 1, 2, 3]
    assert "answer" not in {n.kind for n in sub.nodes}
    assert {n.key for n in sub.nodes if n.current} == {f"run:{RUN_ID}", "pr:7"}
    assert all(not e.heuristic for e in sub.edges)


def test_trace_hard_stop_keeps_the_root_and_says_so(graph_repo_with_runs, monkeypatch):
    repo = graph_repo_with_runs
    monkeypatch.setattr(graph_walk, "HARD_STOP", 4)
    sub = repo.read(lambda conn: graph_walk.trace(conn, target(conn, "trace", "web"), 1))
    assert sub.stopped and len(sub.nodes) == 4
    assert "item:web" in {n.key for n in sub.nodes}
    keys = {n.key for n in sub.nodes}
    assert all(e.src in keys and e.dst in keys for e in sub.edges)


# --- the index's own line ---


def test_indexed_line(conn, built):
    commit = run_git(built, "rev-parse", "HEAD").strip()
    line = graph_walk._indexed(conn, "")
    assert line.repo == "" and line.commit == commit[:8]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", line.indexed_on)
    assert line.indexed_on == graph_impact.indexed_on(graph_store.meta(conn)["built_at"])
    assert graph_walk._indexed(conn, "app").repo == "app"


def test_indexed_line_of_an_odd_store():
    odd = sqlite3.connect(":memory:")
    odd.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    odd.executemany("INSERT INTO meta VALUES (?, ?)", [("commit", "not hex!\n"), ("built_at", "soon")])
    assert graph_walk._indexed(odd, "lib") == Indexed("lib", "", "date unknown")
    empty = sqlite3.connect(":memory:")
    empty.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    assert graph_walk._indexed(empty, "") == Indexed("", "", "date unknown")


# --- K9v: neighbours, paths and counts ---


def raw_node(node_id, kind="file", path="", trust="exact", name=""):
    from agentflow.graph_model import Node

    return Node(node_id, kind, name, path, 1, 1, trust, "", "")


def raw_edge(src, dst, kind="references", confidence="exact", origin="o.py"):
    from agentflow.graph_model import Edge

    return Edge(src, dst, kind, confidence, origin)


def test_neighbours_is_one_hop_each_way(conn):
    root = graph_store.node(conn, file_id(conn, "pkg/cap.py"))
    sub = graph_walk.neighbours(conn, root, 150)
    assert sub.view == "neighbours" and not sub.stopped
    by_key = {n.key: n for n in sub.nodes}
    assert by_key[root.id].current and by_key[root.id].layer == 0 and by_key[root.id].label == "file pkg/cap.py"
    assert all(n.layer == 1 and not n.current for k, n in by_key.items() if k != root.id)
    assert all(n.path and n.path == graph_store.node(conn, n.key).path for n in sub.nodes)
    pairs = {(graph_store.node(conn, e.src).path, graph_store.node(conn, e.dst).path, e.kind) for e in sub.edges}
    assert ("pkg/cap.py", "pkg/slots.py", "imports") in pairs  # out
    assert ("api/routes.py", "pkg/cap.py", "imports") in pairs  # in
    assert all(root.id in (e.src, e.dst) for e in sub.edges)  # one hop: nothing between two neighbours
    assert all(e.src in by_key and e.dst in by_key for e in sub.edges)
    assert [i.repo for i in sub.indexed] == [""]
    assert "neighbours" not in graph_walk.VIEWS


def test_neighbours_leaves_out_answers_and_prs_and_blanks_a_run_path(graph_repo_with_runs):
    def walk(conn):
        root = graph_store.node(conn, f"run:{RUN_ID}")
        raw = {far.kind for _, far in graph_store.neighbours(conn, root.id, 1)}
        return raw, graph_walk.neighbours(conn, root, 150)

    raw, sub = graph_repo_with_runs.read(walk)
    assert "pr" in raw  # the run contains PR 7, so the filter has something to drop
    assert {n.kind for n in sub.nodes}.isdisjoint({"answer", "pr"})
    assert {n.kind for n in sub.nodes} >= {"run", "file"}
    root = next(n for n in sub.nodes if n.current)
    assert root.key == f"run:{RUN_ID}" and root.path == ""  # "/runs/<id>" never reaches a node's path
    assert all(not n.path.startswith("/") for n in sub.nodes)


def test_neighbours_never_shows_a_model_trust_node(monkeypatch, conn):
    far = [raw_node("a", "file", "a.py"), raw_node("b", "file", "b.py", trust="model"), raw_node("c", "answer", "x"),
           raw_node("d", "pr", "y")]
    rows = [(raw_edge("r", n.id, "references"), n) for n in far]
    monkeypatch.setattr(graph_walk.graph_store, "neighbours", lambda c, i, d=1: rows)
    sub = graph_walk.neighbours(conn, raw_node("r", "file", "r.py"), 150)
    assert {n.key for n in sub.nodes} == {"r", "a"}
    assert {(e.src, e.dst) for e in sub.edges} == {("r", "a")}


def test_neighbours_counts_origins_into_one_edge(monkeypatch, conn):
    f, s = raw_node("f", "file", "f.py"), raw_node("s", "symbol", "f.py", name="S")
    rows = [(raw_edge("f", "s", "references", "heuristic", "x.py"), s), (raw_edge("f", "s", "references", "heuristic", "y.py"), s),
            (raw_edge("f", "s", "references", "exact", "z.py"), s), (raw_edge("s", "f", "references", "heuristic", "x.py"), f)]
    monkeypatch.setattr(graph_walk.graph_store, "neighbours", lambda c, i, d=1: rows[:3] if i == "f" else rows)
    sub = graph_walk.neighbours(conn, f, 150)
    assert sorted((e.src, e.dst, e.heuristic, e.count) for e in sub.edges) == [
        ("f", "s", False, 1), ("f", "s", True, 2)]  # a self-loop (s->f when f is the far end of itself) is not here
    assert all(e.label == "references" and e.kind == "references" for e in sub.edges)


def test_neighbours_stops_at_the_hard_stop(monkeypatch, conn):
    hub = raw_node("hub", "file", "hub.py")
    far = [raw_node(f"n{i:02d}", "file", f"n{i:02d}.py") for i in range(30)]
    monkeypatch.setattr(graph_walk.graph_store, "neighbours", lambda c, i, d=1: [(raw_edge("hub", n.id, "imports"), n) for n in far])
    sub = graph_walk.neighbours(conn, hub, 2)
    assert sub.stopped and len(sub.nodes) == graph_walk.HARD_STOP * 2
    assert len(sub.edges) == len(sub.nodes) - 1  # an edge to a node left out is not kept
    fits = graph_walk.neighbours(conn, hub, 150)
    assert not fits.stopped and len(fits.nodes) == 31


def test_neighbours_labels_follow_node_label(monkeypatch, conn):
    route = raw_node("rt", "route", "api.py", name="http:GET:/a")
    sym = raw_node("sy", "symbol", "api.py", name="S")
    sym_odd = raw_node("so", "symbol", "api.py", name='S"]<b>')
    pkg = raw_node("pk", "file", "pkg/a.py")
    rows = [(raw_edge("hub", n.id, "contains"), n) for n in (route, sym, sym_odd, pkg)]
    monkeypatch.setattr(graph_walk.graph_store, "neighbours", lambda c, i, d=1: rows)
    sub = graph_walk.neighbours(conn, raw_node("hub", "file", "hub.py"), 150)
    labels = {n.key: n.label for n in sub.nodes}
    assert labels["rt"] == "route GET /a" and labels["sy"] == "symbol S" and labels["pk"] == "file pkg/a.py"
    assert labels["so"] == "symbol S_b_" and labels["hub"] == "file hub.py"
    assert graph_walk.node_label(route) == "route GET /a" and graph_walk.node_label(pkg) == "file pkg/a.py"


def test_module_and_trace_fill_path(conn, graph_repo_with_runs):
    sub = graph_walk.module(conn, target(conn, "module", "pkg/cap.py"), 2, 60)
    assert all(n.path == graph_store.node(conn, n.key).path and n.path for n in sub.nodes)

    def walk(c):
        return graph_walk.trace(c, target(c, "trace", "web"), 60)

    nodes = {n.key: n for n in graph_repo_with_runs.read(walk).nodes}
    assert nodes[f"run:{RUN_ID}"].path == "" and nodes["pr:7"].path == ""
    assert nodes[f"{graph_repo_with_runs.repo_id}:file:pkg/a.py#"].path == "pkg/a.py"
    assert nodes[f"{graph_repo_with_runs.repo_id}:doc:{SPEC_DOC}#"].path == SPEC_DOC
    assert not any(n.path.startswith("/") for n in nodes.values())


def test_repos_edges_carry_the_group_count():
    from agentflow import graph_links
    from agentflow.graph_link import Row

    def repo(rid):
        return graph_links.RepoRow(rid, rid, "a" * 40, "2026-12-05T00:00:00Z", "d")

    def row(path, grain, key, confidence="exact"):
        return Row("lib", "lib/" + path, "lib/pyproject.toml", key, grain, "app", f"app/{path}", 3, confidence)

    rows = tuple(row(f"m{i}.py", "module", f"py:toylib.m{i}") for i in range(3)) + (
        row("h.py", "module", "py:toylib.h", "heuristic"),)
    sub = graph_walk.repos(graph_links.LinkSet({"lib": repo("lib"), "app": repo("app")}, {}, rows))
    got = {(e.src, e.dst, e.label, e.heuristic, e.count) for e in sub.edges}
    assert got == {("repo:app", "repo:lib", "module x4", False, 4)}
    assert sub.note == graph_walk.NO_SERVICE_LINKS


def _link_repos():
    from agentflow import graph_links

    def repo(rid):
        return graph_links.RepoRow(rid, rid, "a" * 40, "2026-12-05T00:00:00Z", "d")

    return {"lib": repo("lib"), "app": repo("app")}


def test_link_unit_per_grain():
    from agentflow.graph_link import Row

    def r(grain, key="k"):
        return Row("lib", "lib/p", "lib/pyproject.toml", key, grain, "app", "app/a.py", 3, "exact")

    assert graph_walk.link_unit(r("http", "http:GET:/x")) == ("route", "lib", "http:GET:/x")
    assert graph_walk.link_unit(r("grpc")) == ("route", "lib", "k")
    assert graph_walk.link_unit(r("message"))[0] == "route"
    assert graph_walk.link_unit(r("module")) == ("file", "app", "app/a.py")
    assert graph_walk.link_unit(r("package")) == ("key", "lib", "k")
    assert graph_walk.link_unit(r("proto"))[0] == "key"


def test_repos_counts_distinct_things_per_grain():
    from agentflow import graph_links
    from agentflow.graph_link import Row

    rows = tuple(Row("lib", f"lib/m{i}.py", "lib/pyproject.toml", f"py:toylib.m{i}", "module", "app",
                     f"app/m{i % 400}.py", 3, "exact") for i in range(1023))
    rows += (Row("lib", "lib/p", "lib/pyproject.toml", "pkg:pypi/toylib", "package", "app", "app/pyproject.toml", 1,
                 "exact"),)
    sub = graph_walk.repos(graph_links.LinkSet(_link_repos(), {}, rows))
    (edge,) = sub.edges
    assert edge.label == "module x400, package x1" and edge.count == 401
    assert edge.grains == (("module", 400), ("package", 1))


def test_repos_http_counts_provider_routes_not_call_sites():
    from agentflow import graph_links
    from agentflow.graph_link import Row

    rows = tuple(Row("lib", "lib/r", "lib/openapi.yaml", f"http:GET:/r{i % 9}", "http", "app", f"app/c{i}.py", 4,
                     "heuristic") for i in range(50))
    sub = graph_walk.repos(graph_links.LinkSet(_link_repos(), {}, rows))
    (edge,) = sub.edges
    assert (edge.label, edge.count, edge.grains) == ("http x9", 9, (("http", 9),))


def test_repos_unsafe_and_self_rows_count_nowhere():
    from agentflow import graph_links
    from agentflow.graph_link import Row

    rows = (Row("lib", "lib/a", "lib/pyproject.toml", "py:toylib.a", "module", "app", "app/a.py", 3, "exact"),
            Row("lib", "lib/b", "lib/pyproject.toml", "py:toylib.b", "bogus", "app", "app/b.py", 3, "exact"),
            Row("lib", "lib/c", "lib/pyproject.toml", "py:toylib.c", "module", "lib", "lib/c.py", 3, "exact"))
    sub = graph_walk.repos(graph_links.LinkSet(_link_repos(), {}, rows))
    assert [(e.label, e.count) for e in sub.edges] == [("module x1", 1)]


def test_repos_note_tells_a_declared_pair_with_no_matched_call_from_an_undeclared_one():
    from agentflow import graph_links

    def repo(rid):
        return graph_links.RepoRow(rid, rid, "a" * 40, "2026-12-05T00:00:00Z", "d")

    pair = graph_links.Pair("lib", "app", "d", "d", "", calls=True)  # keyed (provider, consumer)
    links = graph_links.LinkSet({"lib": repo("lib"), "app": repo("app")}, {("lib", "app"): pair}, ())
    assert graph_walk.repos(links, {("app", "lib")}).note == graph_walk.NO_CALLS_MATCHED
    # the line was removed since the relink: the pair still says calls=True, but nothing declares it now
    assert graph_walk.repos(links, frozenset()).note == graph_walk.NO_SERVICE_LINKS
    assert graph_walk.repos(links).note == graph_walk.NO_SERVICE_LINKS


def test_repos_edge_is_one_per_pair_and_a_declared_row_clears_the_note():
    from agentflow import graph_links
    from agentflow.graph_link import Row

    def repo(rid):
        return graph_links.RepoRow(rid, rid, "a" * 40, "2026-12-05T00:00:00Z", "d")

    rows = (Row("lib", "lib/a", "lib/pyproject.toml", "py:toylib.a", "module", "app", "app/a.py", 3, "exact"),
            Row("lib", "lib/r", "lib/openapi.yaml", "http:GET:/x/y", "http", "app", "app/b.py", 4, "heuristic"))
    sub = graph_walk.repos(graph_links.LinkSet({"lib": repo("lib"), "app": repo("app")}, {}, rows))
    assert [(e.label, e.heuristic, e.count) for e in sub.edges] == [("http x1, module x1", False, 2)]
    assert sub.note == ""


# --- the collapsed module and the shared cut (K9e §6) ---

SMALL = {
    "src/a/x.py": b"from src.b.y import f\n",
    "src/b/y.py": b"def f():\n    return 1\n",
    "src/b/z/w.py": b"def w():\n    return 2\n",
    "docs/r.md": b"# R\n",
    "top.py": b"from src.a.x import f\n",
}


@pytest.fixture(scope="module")
def small(tmp_path_factory):
    root = tgb.make_repo(tmp_path_factory.mktemp("small"), SMALL)
    cfg = dataclasses.replace(load_config(PYTHON_CONFIG), graph=GraphPolicy(enabled=True))
    graph_build.build(root, cfg, download=False)
    handle = graph_store.open_read(cli.store_of(root))
    yield handle
    handle.close()


def drawn(sub) -> dict[str, DNode]:
    return {n.key: n for n in sub.nodes}


def test_a_directory_target_without_expand_is_the_old_walk(small):
    sub = graph_walk.module(small, target(small, "module", "src"), 1, 60)
    assert sub.attrs == {} and sub.dropped == () and sub.more == 0
    assert {n.kind for n in sub.nodes} == {"file"}  # files only: no dir node
    assert {n.path for n in sub.nodes if n.group} == {"src/a/x.py", "src/b/y.py", "src/b/z/w.py"}
    assert {n.path for n in sub.nodes} == {"src/a/x.py", "src/b/y.py", "src/b/z/w.py", "top.py"}
    assert all(n.group == "module src" for n in sub.nodes if n.layer == 0)


def test_the_whole_repository_draws_top_level_dirs_and_root_files(small):
    sub = graph_walk.module(small, None, 1, 60)
    assert {(n.kind, n.label) for n in sub.nodes} == {("dir", "src"), ("dir", "docs"), ("file", "file top.py")}
    assert sub.attrs["dir:src"] == {"path": "src/", "files": 3, "dirs": 2}
    assert sub.attrs["dir:docs"] == {"path": "docs/", "files": 1, "dirs": 0}
    src = drawn(sub)["dir:src"]
    assert (src.kind, src.path, src.layer) == ("dir", "src", 0)
    top = next(n for n in sub.nodes if n.kind == "file")
    assert [(e.src, e.dst, e.kind, e.count) for e in sub.edges] == [(top.key, "dir:src", "imports", 1)]
    assert sub.view == "module" and not sub.stopped and sub.more == 0 and sub.dropped == ()


def test_expand_opens_in_place_nested(small):
    sub = graph_walk.module(small, None, 1, 60, expand=("src/", "src/b"))
    assert {n.key for n in sub.nodes if n.kind == "dir"} == {"dir:docs", "dir:src/a", "dir:src/b/z"}
    assert {n.path for n in sub.nodes if n.kind == "file"} == {"top.py", "src/b/y.py"}
    assert sub.attrs["dir:src/b/z"] == {"path": "src/b/z/", "files": 1, "dirs": 0}
    out = [x for x in sub.edges if x.src == "dir:src/a"]
    assert [(x.kind, x.count) for x in out] == [("imports", 1)]
    assert [n.label for n in sub.nodes if n.key == "dir:src/a"] == ["a"]


def test_a_lifted_reference_is_dropped_beside_an_import_between_the_same_nodes_and_kept_alone(small, monkeypatch):
    node = lambda path: target(small, "module", path).node  # noqa: E731 - a throwaway lookup in a test
    x, y, top = node("src/a/x.py"), node("src/b/y.py"), node("top.py")
    real = graph_walk._links_of

    def with_refs(conn, here):
        linked, refs = real(conn, here)
        # x -> y repeats the imports pair (src/a, src/b); top -> y is a pair with no import (top, src/b)
        return linked, refs + ([(x, y)] if here.id == x.id else []) + ([(top, y)] if here.id == top.id else [])

    monkeypatch.setattr(graph_walk, "_links_of", with_refs)
    sub = graph_walk.module(small, None, 1, 60, expand=("src/",))
    kinds = {(e.src, e.dst, e.kind) for e in sub.edges}
    assert ("dir:src/a", "dir:src/b", "imports") in kinds
    assert ("dir:src/a", "dir:src/b", "references") not in kinds
    top_key = next(n.key for n in sub.nodes if n.path == "top.py")
    assert (top_key, "dir:src/b", "references") in kinds


def test_expand_that_names_no_drawn_dir_changes_nothing(small):
    plain = graph_walk.module(small, None, 1, 60)
    assert graph_walk.module(small, None, 1, 60, expand=("src/b/",)) == plain  # src is not open
    assert graph_walk.module(small, None, 1, 60, expand=("src/", "src/")) == graph_walk.module(
        small, None, 1, 60, expand=("src/",))


def test_a_directory_root_draws_its_children_and_the_outside_as_top_level_nodes(small):
    sub = graph_walk.module(small, target(small, "module", "src/b"), 1, 60, expand=("src/b/",))
    assert {n.key for n in sub.nodes if n.kind == "dir"} == {"dir:src/b/z", "dir:src"}  # src: x.py reaches y.py
    inside = {n.path for n in sub.nodes if n.layer == 0}
    assert inside == {"src/b/y.py", "src/b/z"}
    assert [n.layer for n in sub.nodes if n.key == "dir:src"] == [1]
    assert {(e.src, e.dst, e.kind) for e in sub.edges if e.dst != e.src} == {
        ("dir:src", next(n.key for n in sub.nodes if n.path == "src/b/y.py"), "imports")}


def test_an_outside_file_at_the_repository_root_is_drawn_as_itself(small):
    sub = graph_walk.module(small, target(small, "module", "src/a"), 1, 60, expand=("src/a/",))
    assert {n.path for n in sub.nodes} == {"src/a/x.py", "top.py", "src"}
    assert [n.key for n in sub.nodes if n.path == "src"] == ["dir:src"]


def test_expand_on_a_file_target_or_unknown_dir_raises(small):
    with pytest.raises(ValueError, match="expand needs a directory target"):
        graph_walk.module(small, target(small, "module", "top.py"), 1, 60, expand=("src/",))
    for bad in (("nope/",), ("../x",), ("",), ("src/a/x.py",), tuple(f"src/{i}/" for i in range(9))):
        with pytest.raises(ValueError, match="expand must name a directory the index holds"):
            graph_walk.module(small, None, 1, 60, expand=bad)
    graph_walk.module(small, None, 1, 60, expand=("src/", "src", "docs/") * 3)  # duplicates count once


def test_expand_held_and_normal_expand(small):
    assert graph_walk.expand_held(small, "src") and graph_walk.expand_held(small, "src/b/")
    assert not graph_walk.expand_held(small, "sr") and not graph_walk.expand_held(small, "src/a/x.py")
    assert not graph_walk.expand_held(small, "../src")


def test_normal_expand():
    assert graph_walk.normal_expand("a") == graph_walk.normal_expand("a/") == "a/"
    assert graph_walk.normal_expand("a/b") == "a/b/"
    assert [graph_walk.normal_expand(v) for v in ("", "/a", "a//b", "./a", "a/../b", "x" * 513, "/", "a//")] == [None] * 8
    assert graph_walk.normal_expand("x" * 512) == "x" * 512 + "/"


def test_the_collapsed_walk_cuts_by_degree_and_keeps_the_targets_children(small, monkeypatch):
    sub = graph_walk.module(small, None, 1, 2)
    assert len(sub.nodes) == 2 and sub.more == 1
    assert {n.key for n in sub.nodes} == {"dir:src", next(n.key for n in sub.nodes if n.kind == "file")}  # degree 1: docs cut
    assert sub.dropped == ((".", 1),)  # a top-level dir clusters under "." like a file at the root
    assert all(e.src in drawn(sub) and e.dst in drawn(sub) for e in sub.edges)


def test_the_cut_keeps_every_edge_between_kept_nodes_and_counts_per_cluster():
    nodes = [DNode(f"n{i}", "file", f"n{i}", path=f"p{i % 3}/q/f{i}.py") for i in range(10)]
    edges = [DEdge("n0", f"n{i}", "imports", "", False) for i in range(1, 10)] + [DEdge("n1", "n2", "imports", "", False)]
    kept, kept_edges, cut_count, dropped = graph_walk.cut(nodes, edges, 3)
    assert [n.key for n in kept] == ["n0", "n1", "n2"] and len(kept_edges) == 3 and cut_count == 7
    assert dropped == (("p0/q", 3), ("p1/q", 2), ("p2/q", 2))  # n3 n6 n9 / n4 n7 / n5 n8


def test_the_cut_counts_edge_weights_and_puts_first_ahead():
    nodes = [DNode(k, "file", k, path=f"{k}/f.py") for k in ("a", "b", "c", "d")]
    edges = [DEdge("a", "b", "imports", "", False, count=5), DEdge("c", "d", "imports", "", False, count=1)]
    kept, _, more, _ = graph_walk.cut(nodes, edges, 2)
    assert [n.key for n in kept] == ["a", "b"] and more == 2  # weight, not edge count
    kept, _, _, _ = graph_walk.cut(nodes, edges, 2, first=("c", "d"))
    assert [n.key for n in kept] == ["c", "d"]
    kept, _, more, dropped = graph_walk.cut(nodes, edges, 9)
    assert len(kept) == 4 and more == 0 and dropped == ()
