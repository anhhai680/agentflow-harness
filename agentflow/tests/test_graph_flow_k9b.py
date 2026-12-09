"""graph_walk's K9b flow: the walk out over handled_by, calls, binds, stores and renders, on a hand-made store."""

from __future__ import annotations

import dataclasses
import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml
from conftest import SPARSE_PACK, run_git
from test_graph_build import make_repo, need_grammars, read
from test_graph_languages import short

from agentflow import flow as flow_cli
from agentflow import graph_build, graph_links, graph_mcp, graph_pin, graph_report, graph_store, graph_walk, pack
from agentflow.config import load_config
from agentflow.graph_link import Row
from agentflow.graph_model import COARSE_VERSION, Call, Facts, Node
from agentflow.graph_walk import DEdge, DNode, Indexed, Subgraph, Target, Why


def sym(path: str, name: str, line: int = 1, end: int | None = None) -> Node:
    return Node(f"r:symbol:{path}#{name}", "symbol", name, path, line, line if end is None else end, "code", "", "")


def route(path: str, key: str, line: int = 1) -> Node:
    return Node(f"r:route:{path}#{key}", "route", key, path, line, line, "code", "", "")


def file_node(path: str) -> Node:
    return Node(f"r:file:{path}#", "file", path, path, 1, 1, "code", "", "")


def link(src: Node, dst: Node, kind: str, confidence: str = "exact", origin: str | None = None):
    return (src.id, dst.id, kind, confidence, src.path if origin is None else origin)


@pytest.fixture
def store(tmp_path):
    return graph_store.path_for(tmp_path / "state")


def build(store, nodes, edges=(), files=()):
    """A published store holding `nodes`, the raw edge rows `edges` and a `files` row (with its facts) for each
    `(path, lang, version, calls)`, opened for reading."""
    conn, temp = graph_store.begin(store)
    for path, lang, version, calls in files:
        graph_store.put_file(conn, graph_store.FileRow(path, f"blob-{path}", "100644", lang, "indexed", version, ""))
        graph_store.put_facts(conn, f"blob-{path}", lang, version, Facts(lang=lang, calls=tuple(calls)))
    for path in sorted({n.path for n in nodes}):
        graph_store.replace_graph(conn, path, [n for n in nodes if n.path == path], [])
    conn.executemany("INSERT INTO edges (src, dst, kind, confidence, origin) VALUES (?, ?, ?, ?, ?)", list(edges))
    graph_store.publish(conn, temp, store)
    return graph_store.open_read(store)


def walk(conn, start: Node, depth: int = 4, max_nodes: int = 60, **kwargs):
    return graph_walk.flow(conn, Target(start), depth, max_nodes, None, "", **kwargs)


def labels(sub) -> list[str]:
    """The walk's node labels in the order they were kept: layer 0, then breadth first in step order."""
    return [n.label for n in sub.nodes]


def edge_set(sub) -> set[tuple[str, str, str, bool]]:
    name = {n.key: n.label for n in sub.nodes}
    return {(name[e.src], name[e.dst], e.kind, e.heuristic) for e in sub.edges}


def node_of(sub, label: str) -> graph_walk.DNode:
    return next(n for n in sub.nodes if n.label == label)


# --- layer 0 ---


def test_layer_0_per_target_kind(store):
    rt, handler = route("ctl.cs", "http:GET:/a", 10), sym("ctl.cs", "C.get", 11, 15)
    cls, top = sym("ctl.cs", "C", 1, 30), sym("ctl.cs", "helper", 40, 45)
    conn = build(store, [rt, handler, cls, top, file_node("ctl.cs")], [link(rt, handler, "handled_by")])
    try:
        from_route = walk(conn, rt, depth=0)
        assert labels(from_route) == ["route GET /a", "symbol C.get"]
        assert edge_set(from_route) == {("route GET /a", "symbol C.get", "handled_by", False)}
        assert labels(walk(conn, handler, depth=0)) == ["symbol C.get"]
        from_file = walk(conn, file_node("ctl.cs"), depth=0)
        assert labels(from_file) == ["file ctl.cs", "symbol C", "symbol helper"]  # never `C.get`
        assert edge_set(from_file) == {("file ctl.cs", "symbol C", "contains", False),
                                       ("file ctl.cs", "symbol helper", "contains", False)}
        assert {n.layer for n in from_file.nodes} == {0}
        assert (node_of(from_route, "symbol C.get").path, node_of(from_route, "symbol C.get").line) == ("ctl.cs", 11)
    finally:
        conn.close()


def test_each_step_kind_out(store):
    m, n_ = sym("c.cs", "C.m", 1, 5), sym("d.cs", "D.n")
    e, e_member = sym("e.cs", "E", 1, 9), sym("e.cs", "E.x", 2, 3)
    ent, other = sym("o.cs", "O"), sym("x.cs", "X")
    view, comp, deep = file_node("v.cshtml"), sym("k.cs", "K"), sym("q.cs", "Q")
    conn = build(store, [m, n_, e, e_member, ent, other, view, comp, deep], [
        link(m, n_, "calls"), link(m, e, "calls"), link(m, ent, "stores"), link(m, view, "renders"),
        link(m, comp, "renders"), link(ent, other, "calls"), link(comp, deep, "calls")])
    try:
        sub = walk(conn, m)
        assert labels(sub) == ["symbol C.m", "symbol D.n", "symbol E", "symbol O", "file v.cshtml", "symbol K", "symbol Q"]
        assert edge_set(sub) == {
            ("symbol C.m", "symbol D.n", "calls", False), ("symbol C.m", "symbol E", "calls", False),
            ("symbol C.m", "symbol O", "stores", False), ("symbol C.m", "file v.cshtml", "renders", False),
            ("symbol C.m", "symbol K", "renders", False), ("symbol K", "symbol Q", "calls", False)}
        assert "symbol X" not in labels(sub)  # the entity takes no step out
    finally:
        conn.close()


# --- the interface hop and fan-out ---


@pytest.mark.parametrize("has_um, base_has_m, want", [(True, True, "U.m"), (False, True, "B.m"), (False, False, "U")])
def test_the_interface_hop(store, has_um, base_has_m, want):
    im, i = sym("i.cs", "I.m", 2, 3), sym("i.cs", "I", 1, 5)
    u, base = sym("u.cs", "U", 1, 9), sym("b.cs", "B", 1, 9)
    nodes = [im, i, u, base]
    nodes += [sym("u.cs", "U.m", 2, 3)] if has_um else []
    nodes += [sym("b.cs", "B.m", 2, 3)] if base_has_m else []
    conn = build(store, nodes, [link(i, u, "binds", "heuristic"), link(u, base, "inherits")])
    try:
        sub = walk(conn, im)
        assert labels(sub) == ["symbol I.m", f"symbol {want}"]
        assert edge_set(sub) == {("symbol I.m", f"symbol {want}", "binds", True)}  # the confidence of the I -> U edge
        assert node_of(sub, "symbol I.m").branches == 0  # one target is no fan-out
    finally:
        conn.close()


def test_the_hop_never_visits_a_type_twice_up_a_cycle(store):
    im, i, u, a, b = sym("i.cs", "I.m", 2, 3), sym("i.cs", "I", 1, 5), sym("u.cs", "U"), sym("a.cs", "A"), sym("b.cs", "B")
    conn = build(store, [im, i, u, a, b], [link(i, u, "binds"), link(u, a, "inherits"), link(a, b, "inherits"),
                                           link(b, a, "inherits")])
    try:
        assert labels(walk(conn, im)) == ["symbol I.m", "symbol U"]
    finally:
        conn.close()


def test_exact_and_heuristic_to_one_target_is_one_exact_branch(store):
    im, i, a = sym("i.cs", "I.m", 2, 3), sym("i.cs", "I", 1, 5), sym("a.cs", "A", 1, 9)
    am = sym("a.cs", "A.m", 2, 3)
    conn = build(store, [im, i, a, am], [link(i, a, "binds", "heuristic", "x"), link(i, a, "binds", "exact", "y")])
    try:
        sub = walk(conn, im)
        assert labels(sub) == ["symbol I.m", "symbol A.m"]
        assert edge_set(sub) == {("symbol I.m", "symbol A.m", "binds", False)}
        assert node_of(sub, "symbol I.m").branches == 0
    finally:
        conn.close()


def fan_out(store):
    im, i = sym("i.cs", "I.m", 2, 3), sym("i.cs", "I", 1, 5)
    impls = [sym(f"{x.lower()}.cs", f"{x}.m", 2, 3) for x in "AZB"]
    owners = [sym(f"{x.lower()}.cs", x, 1, 9) for x in "AZB"]
    edges = [link(i, owners[0], "binds", "exact"), link(i, owners[1], "binds", "heuristic"),
             link(i, owners[2], "binds", "heuristic")]
    return im, build(store, [im, i, *impls, *owners], edges)


def test_n_implementations_are_n_branches_exact_first(store):
    im, conn = fan_out(store)
    try:
        sub = walk(conn, im)
        assert labels(sub) == ["symbol I.m", "symbol A.m", "symbol B.m", "symbol Z.m"]
        assert node_of(sub, "symbol I.m").branches == 3 and node_of(sub, "symbol I.m").cut == 0
        assert sub.more == 0
        small = walk(conn, im, max_nodes=2)
        assert labels(small) == ["symbol I.m", "symbol A.m"]
        assert node_of(small, "symbol I.m").cut == 2 and node_of(small, "symbol I.m").branches == 3
        assert small.more == 2 and not small.stopped
    finally:
        conn.close()


def test_a_mediator_request_reaches_its_handler(store):
    caller, req, handler = sym("c.cs", "C.send", 1, 5), sym("req.cs", "Req"), sym("h.cs", "ReqHandler.Handle", 3, 6)
    conn = build(store, [caller, req, handler], [link(caller, req, "calls"), link(req, handler, "binds")])
    try:
        sub = walk(conn, caller)
        assert labels(sub) == ["symbol C.send", "symbol Req", "symbol ReqHandler.Handle"]
        assert edge_set(sub) == {("symbol C.send", "symbol Req", "calls", False),
                                 ("symbol Req", "symbol ReqHandler.Handle", "binds", False)}
    finally:
        conn.close()


def test_inherits_and_references_only_with_all_edges(store):
    m, d, r1, r2 = sym("c.cs", "C.m", 1, 5), sym("d.cs", "D.n"), sym("r1.cs", "R1"), sym("r2.cs", "R2")
    k, base, k_member = sym("k.cs", "K", 1, 9), sym("base.cs", "Base"), sym("k.cs", "K.x", 2, 3)
    conn = build(store, [m, d, r1, r2, k, base, k_member], [
        link(m, d, "calls"), link(m, d, "references", "heuristic"), link(m, r1, "references", "heuristic"),
        link(m, r2, "references", "exact"), link(k, base, "inherits", "heuristic")])
    try:
        assert edge_set(walk(conn, m)) == {("symbol C.m", "symbol D.n", "calls", False)}
        assert labels(walk(conn, k)) == ["symbol K"]
        wide = walk(conn, m, all_edges=True)
        assert edge_set(wide) == {("symbol C.m", "symbol D.n", "calls", False), ("symbol C.m", "symbol R1", "references", True),
                                  ("symbol C.m", "symbol R2", "references", False)}  # drawn as stored; D.n is not twice
        assert edge_set(walk(conn, k, all_edges=True)) == {("symbol K", "symbol Base", "inherits", True)}
    finally:
        conn.close()


def test_binds_and_call_cycles_end(store):
    a, b, f, g = sym("a.cs", "A"), sym("b.cs", "B"), sym("f.cs", "f", 1, 3), sym("g.cs", "g", 1, 3)
    conn = build(store, [a, b, f, g], [link(a, b, "binds"), link(b, a, "binds"), link(f, g, "calls"), link(g, f, "calls")])
    try:
        sub = walk(conn, a)
        assert labels(sub) == ["symbol A", "symbol B"]
        assert edge_set(sub) == {("symbol A", "symbol B", "binds", False), ("symbol B", "symbol A", "binds", False)}
        sub = walk(conn, f)
        assert labels(sub) == ["symbol f", "symbol g"]
        assert edge_set(sub) == {("symbol f", "symbol g", "calls", False), ("symbol g", "symbol f", "calls", False)}
        assert all(n.cut == 0 for n in sub.nodes)  # both ends are kept
    finally:
        conn.close()


def test_cut_counts_what_depth_left_out(store):
    a, b, c, d = (sym(f"{x}.cs", x) for x in "abcd")
    conn = build(store, [a, b, c, d], [link(a, b, "calls"), link(b, c, "calls"), link(c, d, "calls")])
    try:
        sub = walk(conn, a, depth=2)
        assert labels(sub) == ["symbol a", "symbol b", "symbol c"]
        assert {n.label: n.cut for n in sub.nodes} == {"symbol a": 0, "symbol b": 0, "symbol c": 1}
        assert [n.layer for n in sub.nodes] == [0, 1, 2] and sub.more == 0
        assert {n.cut for n in walk(conn, a, depth=3).nodes} == {0}
    finally:
        conn.close()


def test_the_hard_stop_ends_the_walk(store, monkeypatch):
    monkeypatch.setattr(graph_walk, "HARD_STOP", 2)
    root = sym("a.cs", "root", 1, 3)
    kids = [sym(f"k{i}.cs", f"k{i}") for i in range(6)]
    conn = build(store, [root, *kids], [link(root, k, "calls") for k in kids])
    try:
        sub = walk(conn, root, max_nodes=2)  # keeps 2, sees 4 at most, then stops
        assert len(sub.nodes) == 2 and sub.stopped and sub.more == 2
    finally:
        conn.close()


# --- handlers and owner ---


def test_a_stored_handled_by_edge_wins(store):
    rt, h, inner = route("ctl.cs", "http:GET:/a", 10), sym("h.cs", "h", 1, 3), sym("ctl.cs", "inner", 8, 12)
    conn = build(store, [rt, h, inner], [link(rt, h, "handled_by", "exact")])
    try:
        assert graph_walk.handlers(conn, rt) == ((h, False),)
    finally:
        conn.close()


def test_handlers_walk_time_rules(store):
    rt = route("ctl.cs", "http:GET:/a", 10)
    outer, inner = sym("ctl.cs", "outer", 1, 30), sym("ctl.cs", "inner", 8, 12)
    conn = build(store, [rt, outer, inner])
    try:
        assert graph_walk.handlers(conn, rt) == ((inner, True),)  # the smallest span that holds the line
    finally:
        conn.close()


@pytest.mark.parametrize("start, want", [(11, "h"), (13, "h"), (14, None)])
def test_handlers_window_below_the_route(store, start, want):
    rt, h = route("ctl.cs", "http:GET:/a", 10), sym("ctl.cs", "h", start, start + 2)
    late = sym("ctl.cs", "later", 20, 22)
    conn = build(store, [rt, h, late])
    try:
        found = graph_walk.handlers(conn, rt)
        assert found == (((h, True),) if want else ())
    finally:
        conn.close()


def test_handlers_window_takes_the_first_by_line_then_id(store, tmp_path):
    rt = route("ctl.cs", "http:GET:/a", 10)
    b, a, low = sym("ctl.cs", "b", 12), sym("ctl.cs", "a", 12), sym("ctl.cs", "z", 11)
    conn = build(store, [rt, a, b, low])
    try:
        assert graph_walk.handlers(conn, rt) == ((low, True),)  # the lower line wins over the lower id
    finally:
        conn.close()
    tie = build(graph_store.path_for(tmp_path / "tie"), [rt, a, b])
    try:
        assert graph_walk.handlers(tie, rt) == ((a, True),)  # the same line: the lower id
    finally:
        tie.close()


def test_handlers_none(store):
    rt = route("ctl.cs", "http:GET:/a", 10)
    conn = build(store, [rt, sym("ctl.cs", "far", 2, 3), sym("other.cs", "o", 11)])
    try:
        assert graph_walk.handlers(conn, rt) == ()
    finally:
        conn.close()


def test_walk_time_handler_skips_an_enclosing_type(store):
    rt, ctl, get = route("Ctl.java", "http:GET:/a", 10), sym("Ctl.java", "Ctl", 1, 30), sym("Ctl.java", "Ctl.get", 11, 15)
    conn = build(store, [rt, ctl, get])
    try:
        assert graph_walk.handlers(conn, rt) == ((get, True),)
        sub = walk(conn, rt, depth=0)
        assert labels(sub) == ["route GET /a", "symbol Ctl.get"]
        assert edge_set(sub) == {("route GET /a", "symbol Ctl.get", "handled_by", True)}
    finally:
        conn.close()


def test_owner(store):
    svc, run, free = sym("s.cs", "Svc", 1, 9), sym("s.cs", "Svc.Run", 2, 3), sym("s.cs", "run", 20, 22)
    other = sym("t.cs", "Svc.Other", 2, 3)  # `Svc` is defined in another file only: no owner here
    conn = build(store, [svc, run, free, other])
    try:
        assert graph_walk.owner(conn, run) == svc
        assert graph_walk.owner(conn, free) is None
        assert graph_walk.owner(conn, other) is None
    finally:
        conn.close()


def test_a_bad_direction_raises(store):
    a = sym("a.cs", "a")
    conn = build(store, [a])
    try:
        with pytest.raises(ValueError):
            walk(conn, a, direction="sideways")
    finally:
        conn.close()


def test_the_store_is_unchanged_by_a_walk(store):
    im, conn = fan_out(store)
    try:
        before = graph_store.dump(conn)
        walk(conn, im, all_edges=True)
        walk(conn, route("a.cs", "http:GET:/zz", 3))
        assert graph_store.dump(conn) == before
    finally:
        conn.close()


# --- fallback files (§3) and HTTP call nodes (§6) ---


def test_java_route_falls_back(store):
    rt, create, place = route("Orders.java", "http:POST:/orders", 5), sym("Orders.java", "create", 6, 9), sym("Svc.java", "place")
    conn = build(store, [rt, create, place], [link(create, place, "references", "exact")],
                 [("Orders.java", "java", "2", ()), ("Svc.java", "java", "2", ())])
    try:
        sub = walk(conn, rt)
        assert labels(sub) == ["route POST /orders", "symbol create", "symbol place"]
        assert edge_set(sub) == {("route POST /orders", "symbol create", "handled_by", True),
                                 ("symbol create", "symbol place", "references", True)}  # dashed whatever was stored
        assert sub.fallback == ("java",)
    finally:
        conn.close()


def test_a_csharp_route_with_an_edge_uses_it(store):
    rt, h, x = route("ctl.cs", "http:GET:/a", 5), sym("ctl.cs", "C.get", 6, 9), sym("x.cs", "X")
    conn = build(store, [rt, h, x], [link(rt, h, "handled_by"), link(h, x, "calls"), link(h, x, "references")],
                 [("ctl.cs", "csharp", "3", ()), ("x.cs", "csharp", "3", ())])
    try:
        sub = walk(conn, rt)
        assert edge_set(sub) == {("route GET /a", "symbol C.get", "handled_by", False),
                                 ("symbol C.get", "symbol X", "calls", False)}
        assert sub.fallback == ()
    finally:
        conn.close()


def test_a_coarse_csharp_file_falls_back(store):
    rt, h, y = route("ctl.cs", "http:GET:/a", 5), sym("ctl.cs", "C.get", 6, 9), sym("y.cs", "Y")
    conn = build(store, [rt, h, y], [link(rt, h, "handled_by"), link(h, y, "references", "exact")],
                 [("ctl.cs", "csharp", COARSE_VERSION, ()), ("y.cs", "csharp", "3", ())])
    try:
        sub = walk(conn, rt)
        assert edge_set(sub) == {("route GET /a", "symbol C.get", "handled_by", False),
                                 ("symbol C.get", "symbol Y", "references", True)}
        assert sub.fallback == ("csharp",)
    finally:
        conn.close()


@pytest.mark.parametrize("lang, step", [("java", "references"), ("csharp", "calls")])
def test_the_defect_is_fixed(store, lang, step):
    """One file holds two routes and their handlers: the flow from route 1 never reaches route 2's callees."""
    path = "Api.java" if lang == "java" else "Api.cs"
    r1, h1, r2, h2 = route(path, "http:GET:/a", 5), sym(path, "h1", 6, 8), route(path, "http:GET:/b", 10), sym(path, "h2", 11, 13)
    c1, c2 = sym("c1.x", "c1"), sym("c2.x", "c2")
    conn = build(store, [r1, h1, r2, h2, c1, c2], [link(h1, c1, step, "heuristic"), link(h2, c2, step, "heuristic")],
                 [(path, lang, "2" if lang == "java" else "3", ())])
    try:
        sub = walk(conn, r1)
        assert labels(sub) == ["route GET /a", "symbol h1", "symbol c1"]
        assert "symbol c2" not in labels(sub) and "symbol h2" not in labels(sub)
    finally:
        conn.close()


def call_world(store):
    cls, m, n = sym("svc.cs", "S", 1, 30), sym("svc.cs", "S.m", 5, 10), sym("svc.cs", "S.n", 12, 20)
    rt, handler = route("ctl.cs", "http:GET:/users/:", 3), sym("ctl.cs", "Ctl.get", 4, 8)
    contract = route("api.yaml", "http:GET:/users/:", 9)
    calls = [Call("GET", "/users/:", 7, "client"), Call("POST", "/v1/payments", 14, "client"),
             Call("GET", "/users/:", 40, "client")]
    conn = build(store, [cls, m, n, rt, handler, contract], [link(rt, handler, "handled_by")],
                 [("svc.cs", "csharp", "3", calls), ("ctl.cs", "csharp", "3", ()), ("api.yaml", "openapi", "1", ())])
    return cls, m, n, conn


def test_call_nodes(store):
    cls, m, n, conn = call_world(store)
    try:
        sub = walk(conn, m)
        assert labels(sub) == ["symbol S.m", "calls GET /users/_", "route GET /users/_", "symbol Ctl.get"]
        assert edge_set(sub) == {("symbol S.m", "calls GET /users/_", "http", True),
                                 ("calls GET /users/_", "route GET /users/_", "http", True),
                                 ("route GET /users/_", "symbol Ctl.get", "handled_by", False)}  # not the contract's route
        call = node_of(sub, "calls GET /users/_")
        assert call.kind == "call" and call.key == "call:GET:/users/:@svc.cs:7" and not call.leaves
        assert (call.path, call.line, call.layer) == ("svc.cs", 7, 1)
        assert sub.fallback == ()
        miss = walk(conn, n)  # no route of this repository matches
        assert labels(miss) == ["symbol S.n", "calls POST /v1/payments"]
        assert node_of(miss, "calls POST /v1/payments").leaves
        assert labels(walk(conn, cls)) == ["symbol S"]  # the calls of S.m and S.n hang under them, not under S
        assert not any(x.kind == "call" for x in walk(conn, file_node("svc.cs")).nodes)  # line 40 is under no symbol
    finally:
        conn.close()


# --- link nodes from a route- or symbol-rooted flow (§1 Links) ---


def link_set(consumer_path: str, grain_key: str = "http:POST:/v1/greetings") -> graph_links.LinkSet:
    repos = {"app": graph_links.RepoRow("app", "app", "", "", ""), "lib": graph_links.RepoRow("lib", "lib", "", "", "")}
    return graph_links.LinkSet(repos, {}, (Row("lib", "toylib/api.py", "toylib/api.py", grain_key, "http", "app",
                                              consumer_path, 3, "heuristic"),))


def test_a_link_hangs_under_a_walked_node_of_the_consumer_file(store):
    rt, h, other = route("Api.java", "http:GET:/a", 5), sym("Api.java", "h", 6, 9), sym("Misc.java", "m", 1, 3)
    conn = build(store, [rt, h, other], [], [("Api.java", "java", "2", ()), ("Misc.java", "java", "2", ())])
    try:
        links = link_set("Api.java")
        for start in (rt, h):  # no file node is walked: the route's handler and a symbol stand for their file
            sub = graph_walk.flow(conn, Target(start), 4, 60, links, "app")
            [node] = [n for n in sub.nodes if n.kind == "link"]
            assert node.key == "link:lib:toylib/api.py:http:POST:/v1/greetings"
            [edge] = [e for e in sub.edges if e.dst == node.key]
            walked = {n.key: n for n in sub.nodes if n.kind != "link"}
            assert edge.src in walked and (edge.kind, edge.heuristic) == ("link", True)
            assert walked[edge.src].path == "Api.java" and node.layer == walked[edge.src].layer + 1
            assert edge.src == min((k for k, n in walked.items() if n.path == "Api.java"), key=lambda k: (walked[k].layer, k))
        far = graph_walk.flow(conn, Target(other), 4, 60, links, "app")  # a walk that never reaches the file has no link
        assert not any(n.kind == "link" for n in far.nodes)
    finally:
        conn.close()


# --- the walk in (§2) ---


def walk_in(conn, start: Node, depth: int = 4, max_nodes: int = 60, **kwargs):
    return walk(conn, start, depth, max_nodes, direction="in", **kwargs)


def test_each_step_kind_in(store):
    """The mirror of `test_each_step_kind_out`: each edge the walk out draws is drawn again, with the same direction and
    confidence, by the walk in from its target."""
    rt, h = route("ctl.cs", "http:GET:/a", 1), sym("ctl.cs", "C.get", 2, 9)
    d_n, e, e_x, ent = sym("d.cs", "D.n"), sym("e.cs", "E", 1, 9), sym("e.cs", "E.x", 2, 3), sym("o.cs", "O")
    view, comp, deep = file_node("v.cshtml"), sym("k.cs", "K"), sym("q.cs", "Q")
    i, i_m, u, u_m = sym("i.cs", "I", 1, 5), sym("i.cs", "I.m", 2, 3), sym("u.cs", "U", 1, 9), sym("u.cs", "U.m", 2, 3)
    req, rh = sym("req.cs", "Req"), sym("rh.cs", "ReqHandler.Handle", 3, 6)
    nodes = [rt, h, d_n, e, e_x, ent, view, comp, deep, i, i_m, u, u_m, req, rh]
    conn = build(store, nodes, [
        link(rt, h, "handled_by"), link(h, d_n, "calls"), link(h, e, "calls", "heuristic"), link(h, ent, "stores"),
        link(h, view, "renders"), link(h, comp, "renders"), link(comp, deep, "calls"), link(h, i_m, "calls"),
        link(i, u, "binds", "heuristic"), link(h, req, "calls"), link(req, rh, "binds")])
    by_label = {graph_walk._flow_label(n): n for n in nodes}
    try:
        out = walk(conn, rt)
        assert {e.kind for e in out.edges} == {"handled_by", "calls", "stores", "renders", "binds"}
        names = {n.key: n.label for n in out.nodes}
        for edge in out.edges:
            back = walk_in(conn, by_label[names[edge.dst]], depth=1)
            want = (names[edge.src], names[edge.dst], edge.kind, edge.heuristic)
            assert want in edge_set(back), want
            assert node_of(back, names[edge.src]).layer == 1
    finally:
        conn.close()


def test_in_from_a_type_includes_its_members(store):
    e, e_x, e_y, helper = sym("e.cs", "E", 1, 9), sym("e.cs", "E.x", 2, 3), sym("e.cs", "E.y", 4, 5), sym("e.cs", "helper", 20, 22)
    caller = sym("c.cs", "C.m", 1, 5)
    conn = build(store, [e, e_x, e_y, helper, caller], [link(caller, e_x, "calls")])
    try:
        sub = walk_in(conn, e)
        assert labels(sub)[:3] == ["symbol E", "symbol E.x", "symbol E.y"]
        assert "symbol helper" not in labels(sub)  # not a member
        assert edge_set(sub) == {("symbol E", "symbol E.x", "contains", False), ("symbol E", "symbol E.y", "contains", False),
                                 ("symbol C.m", "symbol E.x", "calls", False)}
        assert node_of(sub, "symbol E.x").layer == 0 and node_of(sub, "symbol C.m").layer == 1
    finally:
        conn.close()


def test_in_from_a_type_takes_stores_construct_and_binds_sources(store):
    ent, saver, maker, iface = sym("o.cs", "O", 1, 9), sym("s.cs", "S.save"), sym("m.cs", "M.make"), sym("i.cs", "I")
    conn = build(store, [ent, saver, maker, iface], [link(saver, ent, "stores"), link(maker, ent, "calls"),
                                                     link(iface, ent, "binds", "heuristic")])
    try:
        assert edge_set(walk_in(conn, ent)) == {("symbol S.save", "symbol O", "stores", False),
                                                ("symbol M.make", "symbol O", "calls", False),
                                                ("symbol I", "symbol O", "binds", True)}
    finally:
        conn.close()


def test_a_route_is_a_stop(store):
    """A call that matches a route is not walked back into the route's callers (K9d's crossing)."""
    rt, h = route("ctl.cs", "http:GET:/a", 1), sym("ctl.cs", "C.get", 2, 9)
    caller = sym("svc.cs", "S.m", 1, 9)
    conn = build(store, [rt, h, caller], [link(rt, h, "handled_by")],
                 [("svc.cs", "csharp", "3", [Call("GET", "/a", 4, "client")]), ("ctl.cs", "csharp", "3", ())])
    try:
        assert labels(walk_in(conn, rt)) == ["route GET /a"]
        from_handler = walk_in(conn, h)
        assert labels(from_handler) == ["symbol C.get", "route GET /a"]
        assert edge_set(from_handler) == {("route GET /a", "symbol C.get", "handled_by", False)}
        assert not any(n.kind == "call" for n in from_handler.nodes) and "symbol S.m" not in labels(from_handler)
    finally:
        conn.close()


def test_in_through_the_hop_and_a_walk_time_handler(store):
    i, i_m, u, u_m = sym("i.cs", "I", 1, 5), sym("i.cs", "I.m", 2, 3), sym("u.cs", "U", 1, 9), sym("u.cs", "U.m", 2, 3)
    u_n = sym("u.cs", "U.n", 4, 5)
    rt, create, caller = route("Orders.java", "http:POST:/orders", 5), sym("Orders.java", "create", 6, 9), sym("Svc.java", "place", 1, 4)
    cs_caller = sym("cs.cs", "Cs.run", 1, 4)
    conn = build(store, [i, i_m, u, u_m, u_n, rt, create, caller, cs_caller],
                 [link(i, u, "binds"), link(caller, create, "references", "exact"), link(cs_caller, create, "references")],
                 [("Orders.java", "java", "2", ()), ("Svc.java", "java", "2", ()), ("cs.cs", "csharp", "3", ())])
    try:
        hop = walk_in(conn, u_m)  # `I` has `m`: the step is `I.m`
        assert edge_set(hop) == {("symbol I.m", "symbol U.m", "binds", False)}
        assert edge_set(walk_in(conn, u_n)) == {("symbol I", "symbol U.n", "binds", False)}  # no `I.n`: `I` itself
        sub = walk_in(conn, create)
        assert edge_set(sub) == {("route POST /orders", "symbol create", "handled_by", True),  # the walk-time handler
                                 ("symbol place", "symbol create", "references", True)}  # a fallback file's mention
        assert "symbol Cs.run" not in labels(sub)  # a mention from a file with call facts is not a step
        assert sub.fallback == ("java",)
    finally:
        conn.close()


def test_in_takes_references_and_inherits_only_with_all_edges(store):
    k, base, sub_type = sym("k.cs", "K", 1, 9), sym("base.cs", "Base"), sym("sub.cs", "Sub")
    m, r = sym("c.cs", "C.m"), sym("r.cs", "R")
    conn = build(store, [k, base, sub_type, m, r], [link(sub_type, k, "inherits"), link(r, k, "references", "heuristic"),
                                                    link(m, k, "calls")])
    try:
        assert edge_set(walk_in(conn, k)) == {("symbol C.m", "symbol K", "calls", False)}
        assert edge_set(walk_in(conn, k, all_edges=True)) == {
            ("symbol C.m", "symbol K", "calls", False), ("symbol Sub", "symbol K", "inherits", False),
            ("symbol R", "symbol K", "references", True)}
    finally:
        conn.close()


def test_in_from_a_busy_node_reports_cut(store):
    log = sym("log.cs", "Log.write", 1, 3)
    callers = [sym(f"c{i:03d}.cs", f"C{i:03d}.m") for i in range(300)]
    conn = build(store, [log, *callers], [link(c, log, "calls") for c in callers])
    try:
        sub = walk_in(conn, log, max_nodes=60)
        assert len(sub.nodes) == 60 and not sub.stopped
        read = graph_store.NEIGHBOURS_MAX  # one read of the edges takes at most this many
        assert sub.more == read - 59  # the callers found past the cap
        assert node_of(sub, "symbol Log.write").cut == read - 59
        assert sub.more + node_of(sub, "symbol Log.write").cut <= 2 * read
    finally:
        conn.close()


# --- tests are pointers (§4) ---


def test_tests_are_pointers(store):
    svc, place = sym("svc.py", "place", 3, 9), file_node("svc.py")
    t1, t2, t3 = sym("tests/t_b.py", "test_b", 7), sym("tests/t_a.py", "test_a", 3), sym("tests/t_c.py", "test_c", 5)
    conn = build(store, [svc, place, t1, t2, t3], [link(t1, place, "tests"), link(t2, svc, "tests"), link(t3, place, "tests")])
    try:
        sub = walk_in(conn, svc)
        assert sub.tests == ("tests/t_a.py:3", "tests/t_b.py:7", "tests/t_c.py:5") and sub.tests_total == 3
        assert not any(n.path.startswith("tests/") for n in sub.nodes)  # a pointer, never a node
        assert walk(conn, svc).tests == () and walk(conn, svc).tests_total == 0
        assert walk(conn, svc, include_tests=True).tests == sub.tests
    finally:
        conn.close()


def test_tests_are_cut_to_the_first_twenty_by_name(store):
    place = sym("svc.py", "place", 3, 9)
    tests = [sym(f"tests/t{i:02d}.py", f"test_{i:02d}", 2) for i in range(25)]
    conn = build(store, [place, *tests], [link(t, place, "tests") for t in tests])
    try:
        sub = walk_in(conn, place)
        assert len(sub.tests) == graph_walk.TESTS_MAX == 20 and sub.tests_total == 25
        assert sub.tests == tuple(f"tests/t{i:02d}.py:2" for i in range(20))
    finally:
        conn.close()


# --- why pointers (§4) ---

MARKER = "ZZ-PROSE-MARKER"


def doc(path: str, line: int = 1, text: str = "") -> Node:
    return Node(f"r:doc:{path}#", "doc", path, path, line, line, "code", "", text)


def other(kind: str, path: str, name: str, line: int = 1, trust: str = "code") -> Node:
    return Node(f"r:{kind}:{path}#{name}", kind, name, path, line, line, trust, "", "")


def why_world(store, mentioning: list[Node], spec_mentions: bool = False):
    rt, h, file_ = route("ctl.cs", "http:GET:/a", 1), sym("ctl.cs", "C.get", 2, 9), file_node("ctl.cs")
    spec, plan = doc("docs/spec.md", 1, MARKER), doc("docs/plan.md")
    decision = other("decision", "docs/spec.md", "d1", 7)
    item, run = other("item", "backlog.yml", "k9", 4), other("run", "/runs/r1", "r1")
    pr, answer = other("pr", "/runs/r1", "pr1"), other("answer", "/runs/r1", "a1", trust="human")
    nodes = [rt, h, file_, spec, plan, decision, item, run, pr, answer, *mentioning]
    edges = [link(run, file_, "touches"), link(run, item, "implements"), link(spec, item, "specifies"),
             link(plan, item, "implements"), link(run, pr, "contains"), link(run, answer, "contains"),
             *[link(d, file_, "mentions") for d in mentioning], *([link(spec, file_, "mentions")] if spec_mentions else [])]
    conn = build(store, nodes, edges, [("ctl.cs", "csharp", "3", ())])
    return conn, h, item, run, spec


def test_why_pointers(store):
    conn, h, item, _, _ = why_world(store, [], spec_mentions=True)
    try:
        sub = walk(conn, h, why=True)
        assert [(w.kind, w.ref) for w in node_of(sub, "symbol C.get").why] == [
            ("specifies", "docs/spec.md:1"), ("decision", "docs/spec.md:7"), ("item", item.id)]  # at most 3
        assert all(n.why == () for n in walk(conn, h).nodes)  # only with why=True
        assert MARKER not in repr(sub)
    finally:
        conn.close()


def test_why_order_and_the_kinds_it_never_carries(store, monkeypatch):
    monkeypatch.setattr(graph_walk, "WHY_PER_NODE", 10)
    spaced, notes = doc("docs/with space.md"), doc("docs/notes.md", 2, MARKER)
    conn, h, item, run, _ = why_world(store, [notes, spaced])
    try:
        sub = walk(conn, h, why=True)
        found = [(w.kind, w.ref) for w in node_of(sub, "symbol C.get").why]
        assert found == [("specifies", "docs/spec.md:1"), ("specifies", "docs/notes.md:2"), ("decision", "docs/spec.md:7"),
                         ("item", item.id), ("run", run.id)]  # specs, docs, decisions, items, runs
        text = repr(sub)
        assert "plan" not in text and "pr1" not in text and "a1" not in text  # plans, prs and answers are never used
        assert "with space" not in text and MARKER not in text
    finally:
        conn.close()


def test_why_is_looked_up_only_for_kept_nodes(store, monkeypatch):
    seen: list[str] = []
    real = graph_store.why

    def spy(conn, ids, *args, **kwargs):
        seen.extend(ids)
        return real(conn, ids, *args, **kwargs)

    monkeypatch.setattr(graph_store, "why", spy)
    a, b, c = sym("a.cs", "A.m"), sym("b.cs", "B.m"), sym("c.cs", "C.m")
    conn = build(store, [a, b, c, file_node("a.cs"), file_node("b.cs"), file_node("c.cs")],
                 [link(a, b, "calls"), link(b, c, "calls")])
    try:
        sub = walk(conn, a, max_nodes=2, why=True)
        assert len(sub.nodes) == 2 and sub.more == 1
        assert seen and not any("C.m" in i or "c.cs" in i for i in seen)
        seen.clear()
        walk(conn, a, max_nodes=2)
        assert seen == []
    finally:
        conn.close()


def test_a_route_gets_its_contract_first(store, monkeypatch):
    monkeypatch.setattr(graph_walk, "WHY_PER_NODE", 10)
    rt, h = route("ctl.cs", "http:GET:/users/:", 3), sym("ctl.cs", "C.get", 4, 8)
    oas, proto_twin, code_twin = route("api.yaml", "http:GET:/users/:", 9), route("a.proto", "http:GET:/users/:", 6), \
        route("other.py", "http:GET:/users/:", 2)
    conn = build(store, [rt, h, oas, proto_twin, code_twin], [link(rt, h, "handled_by")],
                 [("ctl.cs", "csharp", "3", ()), ("api.yaml", "openapi", "1", ()), ("a.proto", "proto", "1", ()),
                  ("other.py", "python", "3", ())])
    try:
        sub = walk(conn, rt, why=True)
        assert [(w.kind, w.ref) for w in node_of(sub, "route GET /users/_").why] == [
            ("contract", "a.proto:6"), ("contract", "api.yaml:9")]  # a code route of the same name is no contract
        assert node_of(sub, "symbol C.get").why == ()
    finally:
        conn.close()


# --- the outline and the flow JSON (§7, C2): hand-built Subgraphs, no store ---

INDEXED = (Indexed("", "1a2b3c4d", "2026-12-05"),)
COMMIT = "0123456789abcdef0123"


def dn(key: str, label: str, layer: int, path: str = "", line: int = 0, **kwargs) -> DNode:
    return DNode(key, kwargs.pop("kind", "symbol"), label, layer, path=path, line=line, **kwargs)


def de(src: str, dst: str, kind: str, heuristic: bool = False, label: str | None = None) -> DEdge:
    return DEdge(src, dst, kind, kind if label is None else label, heuristic)


def collapse(lines) -> list[str]:
    return [re.sub(r" +", " ", line) for line in lines]


SPEC_EXAMPLE = """\
flow out from route POST /api/orders   (index 1a2b3c4d, 2026-12-05)
route POST /api/orders                    Api/Orders.cs:12        why: specifies docs/orders.md:12
`- handled_by OrdersController.Create     Api/Orders.cs:14        (exact)
   |- calls   IOrderService.Place         Core/IOrderService.cs:5 (exact)  (2 bindings; showing 2)
   |  |- binds OrderService.Place         Core/OrderService.cs:18 (exact)  why: item ORD-14
   |  |  |- stores Order                  Core/Order.cs:7         (heuristic)
   |  |  `- http  calls POST /payments    Core/OrderService.cs:30 (heuristic)  -> leaves repository
   |  `- binds FakeOrderService.Place     Tests/Fakes.cs:9        (heuristic)
   `- calls   PlaceOrder                  Core/PlaceOrder.cs:3    (exact)  cut: 1
tests reaching this flow: 4 (Tests/OrdersTests.cs:10, :31, :58, Tests/ServiceTests.cs:22)
"""


def spec_example() -> Subgraph:
    nodes = (
        dn("rt", "route POST /api/orders", 0, "Api/Orders.cs", 12, kind="route", why=(Why("specifies", "docs/orders.md:12"),)),
        dn("ctl", "symbol OrdersController.Create", 1, "Api/Orders.cs", 14),
        dn("ios", "symbol IOrderService.Place", 2, "Core/IOrderService.cs", 5, branches=2),
        dn("pco", "symbol PlaceOrder", 2, "Core/PlaceOrder.cs", 3, cut=1),
        dn("os", "symbol OrderService.Place", 3, "Core/OrderService.cs", 18, why=(Why("item", "ORD-14"),)),
        dn("fake", "symbol FakeOrderService.Place", 3, "Tests/Fakes.cs", 9),
        dn("order", "symbol Order", 4, "Core/Order.cs", 7),
        dn("pay", "calls POST /payments", 4, "Core/OrderService.cs", 30, kind="call", leaves=True))
    edges = (de("rt", "ctl", "handled_by"), de("ctl", "ios", "calls"), de("ctl", "pco", "calls"), de("ios", "os", "binds"),
             de("ios", "fake", "binds", True), de("os", "order", "stores", True), de("os", "pay", "http", True))
    return Subgraph("flow", nodes, edges, INDEXED, False, "out",
                    tests=("Tests/OrdersTests.cs:10", "Tests/OrdersTests.cs:31", "Tests/OrdersTests.cs:58",
                           "Tests/ServiceTests.cs:22"), tests_total=4)


def test_outline_matches_the_spec_example():
    lines = graph_report.flow_lines(spec_example(), "http:POST:/api/orders", COMMIT)
    assert collapse(lines) == collapse(SPEC_EXAMPLE.splitlines())
    assert all(line == line.rstrip() for line in lines)  # no trailing spaces
    cols = {line.index("Api/Orders.cs") for line in lines[1:3]}
    assert len(cols) == 1 and lines[2].startswith("`- handled_by")  # the path column is aligned to the widest cell


def test_outline_repeat_says_see_above():
    nodes = (dn("a", "symbol A", 0, "a.cs", 1), dn("b", "symbol B", 1, "b.cs", 2), dn("c", "symbol C", 1, "c.cs", 3))
    edges = (de("a", "b", "calls"), de("a", "c", "calls"), de("c", "b", "calls"), de("b", "a", "calls"))
    lines = graph_report.flow_lines(Subgraph("flow", nodes, edges, INDEXED, False), "A", COMMIT)
    assert collapse(lines) == ["flow out from symbol A (index 1a2b3c4d, 2026-12-05)", "symbol A a.cs:1",
                               "|- calls B b.cs:2 (exact)", "| `- calls A (see above)",
                               "`- calls C c.cs:3 (exact)", " `- calls B (see above)"]
    assert "(see above)" not in lines[1] and all("b.cs" not in line for line in lines[4:])


def test_outline_in_head_and_entry_points():
    nodes = (dn("log", "symbol Log.write", 0, "log.cs", 3),
             dn("svc", "symbol Svc.run", 1, "svc.cs", 8),
             dn("r:route:ctl.cs#http:GET:/a", "route GET /a", 2, "ctl.cs", 1, kind="route"),
             dn("h", "symbol Ctl.get", 2, "ctl.cs", 4))
    edges = (de("svc", "log", "calls"), de("h", "svc", "calls"), de("r:route:ctl.cs#http:GET:/a", "h", "handled_by", True))
    sub = Subgraph("flow", nodes, edges, INDEXED, False, "in")
    lines = graph_report.flow_lines(sub, "Log.write", COMMIT)
    assert collapse(lines) == ["flow in to symbol Log.write (index 1a2b3c4d, 2026-12-05)", "symbol Log.write log.cs:3",
                               "`- <- calls Svc.run svc.cs:8 (exact)", " `- <- calls Ctl.get ctl.cs:4 (exact)",
                               " `- <- handled_by route GET /a ctl.cs:1 (heuristic)",
                               "tests reaching this flow: 0", "entry points: 1 (http:GET:/a ctl.cs:1)"]
    out = graph_report.flow_lines(Subgraph("flow", nodes[:2], edges[:1], INDEXED, False, "out"), "Log.write", COMMIT)
    assert out[0].startswith("flow out from ") and not any(line.startswith("tests reaching") for line in out)


def test_outline_fallback_note_once():
    nodes = (dn("a", "symbol A", 0, "a.py", 1), dn("b", "symbol B", 1, "b.py", 2))
    sub = Subgraph("flow", nodes, (de("a", "b", "references", True),), INDEXED, False, fallback=("csharp", "python"))
    notes = [line for line in graph_report.flow_lines(sub, "A", COMMIT) if line.startswith("note:")]
    assert notes == ["note: no call facts for csharp, python yet; steps from these files are references (heuristic)"]
    quiet = Subgraph("flow", nodes, (de("a", "b", "calls"),), INDEXED, False)
    assert not any("note:" in line for line in graph_report.flow_lines(quiet, "A", COMMIT))


def test_outline_more_line():
    nodes = (dn("a", "symbol A", 0, "a.cs", 1),)
    for stopped, text in ((False, "more: 5 nodes past --max-nodes"), (True, "more: 5+ nodes past --max-nodes")):
        lines = graph_report.flow_lines(Subgraph("flow", nodes, (), INDEXED, stopped, more=5), "A", COMMIT)
        assert lines[-1] == text
    assert not any(line.startswith("more:") for line in graph_report.flow_lines(Subgraph("flow", nodes, (), INDEXED, True), "A", COMMIT))


def test_outline_is_ascii_for_a_non_ascii_path():
    path = "src/über café.py"
    nodes = (dn("a", "symbol Ä", 0, path, 4), dn("b", "symbol B", 1, "b.py", 2))
    sub = Subgraph("flow", nodes, (de("a", "b", "calls"),), INDEXED, False, tests=("tests/tést.py:3",), tests_total=1)
    lines = graph_report.flow_lines(sub, "über", COMMIT)
    assert all(line.isascii() for line in lines)
    assert any("src/_ber caf_.py:4" in line for line in lines)
    assert graph_report.flow_json(sub, "über", COMMIT)["nodes"][0]["path"] == path  # the JSON keeps the raw path


def json_world() -> Subgraph:
    nodes = (
        DNode("r:route:ctl.cs#http:GET:/a", "route", "route GET /a", 0, path="ctl.cs", line=1),
        DNode("r:symbol:ctl.cs#C.get", "symbol", "symbol C.get", 1, path="ctl.cs", line=2, branches=2, cut=3),
        DNode("call:GET:/users/:@ctl.cs:5", "call", "calls GET /users/:", 2, path="ctl.cs", line=5, leaves=True),
        DNode("link:lib:api.py:http:POST:/x", "link", "lib: api.py http:POST:/x", 2))
    edges = (DEdge("r:route:ctl.cs#http:GET:/a", "r:symbol:ctl.cs#C.get", "handled_by", "", False),
             DEdge("r:symbol:ctl.cs#C.get", "call:GET:/users/:@ctl.cs:5", "http", "http", True),
             DEdge("r:symbol:ctl.cs#C.get", "link:lib:api.py:http:POST:/x", "link", "http", True))
    return Subgraph("flow", nodes, edges, INDEXED, True, "out", tests=("t/a.py:3",), tests_total=4, fallback=("python",), more=2)


def test_flow_json_shape():
    got = graph_report.flow_json(json_world(), "GET /a" + "x" * 100, COMMIT)
    assert json.loads(json.dumps(got, allow_nan=False)) == got
    assert list(got) == ["commit", "target", "direction", "indexed", "nodes", "edges", "tests", "tests_total", "fallback",
                         "more", "more_plus"]
    assert got["commit"] == "0123456789ab" and len(got["target"]) == 80 and got["direction"] == "out"
    assert got["indexed"] == [{"repo": "", "commit": "1a2b3c4d", "indexed_on": "2026-12-05"}]
    assert (got["tests"], got["tests_total"], got["fallback"], got["more"], got["more_plus"]) == (["t/a.py:3"], 4, ["python"], 2, True)
    route_, handler, call, linked = got["nodes"]
    assert route_ == {"id": "r:route:ctl.cs#http:GET:/a", "repo": "", "kind": "route", "label": "route GET /a", "path": "ctl.cs",
                      "line": 1, "key": "http:GET:/a", "layer": 0, "leaves": False, "branches": 0, "cut": 0}
    assert (handler["key"], handler["branches"], handler["cut"]) == ("", 2, 3)
    assert (call["kind"], call["key"], call["leaves"]) == ("call", "call:GET:/users/:", True)
    assert (linked["kind"], linked["key"], linked["path"], linked["line"]) == ("link", "", "", 0)
    assert got["edges"][0] == {"src": "r:route:ctl.cs#http:GET:/a", "src_repo": "", "dst": "r:symbol:ctl.cs#C.get", "dst_repo": "",
                               "kind": "handled_by", "confidence": "exact", "proposed": False, "grain": "", "evidence": ""}
    assert [(e["kind"], e["confidence"], e["grain"]) for e in got["edges"][1:]] == [("http", "heuristic", ""),
                                                                                       ("link", "heuristic", "http")]


def test_flow_json_has_no_why_without_why():
    sub = json_world()
    assert not any("why" in node for node in graph_report.flow_json(sub, "x", COMMIT)["nodes"])
    nodes = (dataclasses.replace(sub.nodes[0], why=(Why("contract", "api.yaml:9"),)), *sub.nodes[1:])
    got = graph_report.flow_json(Subgraph("flow", nodes, sub.edges, INDEXED, False), "x", COMMIT)
    assert got["nodes"][0]["why"] == [{"kind": "contract", "ref": "api.yaml:9"}]
    assert not any("why" in node for node in got["nodes"][1:])


# --- the fixtures, end to end (Success criteria 1 to 6): real git, real grammars, `graph_build.build` ---

K9B = Path(__file__).parent / "fixtures" / "graph" / "k9b"
K9_CSHARP = Path(__file__).parent / "fixtures" / "graph" / "k9-csharp"
EXPECTED_FILES = ("expected_edges.yaml", "expected_flow.yaml", ".DS_Store")
ROUTE = "http:POST:/api/Orders"  # OrdersController.Create: calls IOrderService and builds PlaceOrder
PROSE = "MARKER-ORDERS-PROSE"
FALLBACK_NOTE = "note: no call facts for java yet; steps from these files are references (heuristic)"
REPO_ROOT = Path(__file__).resolve().parents[2]


def tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and p.name not in EXPECTED_FILES and "__pycache__" not in p.parts}


def pack_bytes() -> bytes:
    config = {**SPARSE_PACK, "graph": {"enabled": True}, "paths": {"state_dir": "../graph-state"},
              "project": {"base_branch": "main"}}
    return yaml.safe_dump(config, sort_keys=False).encode("utf-8")


def indexed_repo(where: Path, files: dict[str, bytes]) -> Path:
    """`files` and a pack in a git repository `where/repo`, indexed (the state dir is `where/graph-state`)."""
    repo = make_repo(where, {**files, ".agentflow/config.yaml": pack_bytes()})
    graph_build.build(repo, load_config(repo / ".agentflow" / "config.yaml"), download=False)
    return repo


@pytest.fixture(scope="module")
def csharp(tmp_path_factory) -> Path:
    """K9a-cs's C# repository with K9b's overlay laid over it."""
    need_grammars()
    return indexed_repo(tmp_path_factory.mktemp("k9b-cs"), {**tree(K9_CSHARP), **tree(K9B / "csharp")})


@pytest.fixture(scope="module")
def java_repo(tmp_path_factory) -> Path:
    need_grammars()
    return indexed_repo(tmp_path_factory.mktemp("k9b-java"), tree(K9B / "java"))


@pytest.fixture(autouse=True)
def outside_a_run(monkeypatch):
    """The suite may itself run inside an agentflow session: the CLI would then read that run's snapshot."""
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)
    monkeypatch.delenv(graph_pin.ENV, raising=False)


def expected(name: str) -> dict:
    return yaml.safe_load((K9B / name / "expected_flow.yaml").read_text(encoding="utf-8"))


def walked(repo: Path, target: str, direction: str = "out", **kwargs) -> Subgraph:
    def run(conn):
        found = graph_walk.resolve(conn, "flow", target)
        assert isinstance(found, Target), found
        return graph_walk.flow(conn, found, 4, 60, None, "", direction=direction, **kwargs)

    return read(repo, run)


def node_id(repo: Path, short_id: str) -> str:
    return f"{pack.repo_id(repo)}:{short_id}"


def edges_of_sub(repo: Path, sub: Subgraph) -> set[tuple[str, str, str, str]]:
    return {(short(repo, e.src), short(repo, e.dst), e.kind, "heuristic" if e.heuristic else "exact") for e in sub.edges}


def keys_of(repo: Path, sub: Subgraph) -> list[str]:
    return [short(repo, n.key) for n in sub.nodes]


def want_edges(rows) -> set[tuple[str, str, str, str]]:
    return {tuple(row) for row in rows}


def cli(capsys, repo: Path, *argv: str) -> tuple[int, str]:
    code = flow_cli.main(["-C", str(repo), "graph", *argv])
    return code, capsys.readouterr().out


def test_the_fixture_files_are_laid_over_the_k9a_repository(csharp):
    assert not set(tree(K9_CSHARP)) & set(tree(K9B / "csharp")) - {"docs/orders.md"}  # the overlay only adds files
    assert set(expected("csharp")) == {"target", "entity", "out", "never", "in"}


def test_csharp_flow_out_matches_expected(csharp):
    """Criterion 1: through the interface to the registered implementation (`exact`, first) and any other
    (`heuristic`), through the mediator to the handler, down to the stored entity, and no sibling endpoint's callee."""
    spec = expected("csharp")
    sub = walked(csharp, spec["target"])
    missing = want_edges(spec["out"]) - edges_of_sub(csharp, sub)
    assert not missing, missing
    keys = keys_of(csharp, sub)
    assert not set(spec["never"]) & set(keys)
    registered = keys.index("symbol:Shop.Core/Orders/SystemClock.cs#SystemClock.Now")
    assert registered < keys.index("symbol:Shop.Core/Orders/FrozenClock.cs#FrozenClock.Now")
    assert sub.fallback == () and not sub.stopped and sub.more == 0


def test_a_sibling_route_in_the_same_file_shares_no_callee(csharp):
    """The defect (K9 criterion 1): `Program.cs` holds two routes; the flow of each holds the other's callee in neither."""
    posted = keys_of(csharp, walked(csharp, "http:POST:/api/orders"))
    got = keys_of(csharp, walked(csharp, "http:GET:/api/orders/:"))
    assert "symbol:Shop.Api/Endpoints/OrderEndpoints.cs#OrderEndpoints.Create" in posted
    assert not any("$handler_" in key or key.endswith("#IOrderService.Find") for key in posted)
    assert any("$handler_" in key for key in got) and "symbol:Shop.Core/Orders/IOrderService.cs#IOrderService.Find" in got
    assert not any(key.endswith(("#OrderEndpoints.Create", "#IOrderService.Place", "#OrderService.Place")) for key in got)


def test_in_is_the_inverse_of_out(csharp):
    """Criterion 2: every edge of the expected flow is drawn again, as stored, by the walk in from its target."""
    for src, dst, kind, confidence in expected("csharp")["out"]:
        back = walked(csharp, node_id(csharp, dst), "in")
        assert (src, dst, kind, confidence) in edges_of_sub(csharp, back), (src, dst, kind)
        assert src in keys_of(csharp, back)


def test_in_from_the_entity_reaches_the_endpoints_and_their_tests(csharp):
    spec = expected("csharp")
    sub = walked(csharp, node_id(csharp, spec["entity"]), "in")
    keys = keys_of(csharp, sub)
    assert set(spec["in"]) <= set(keys), set(spec["in"]) - set(keys)
    assert sub.tests and sub.tests_total >= len(sub.tests)
    assert all(re.fullmatch(r"Shop\.Tests/[A-Za-z]+\.cs:[0-9]+", t) for t in sub.tests), sub.tests


def test_why_names_the_spec_and_in_lists_tests(csharp, capsys):
    """Criterion 3: `--why` on the endpoint has a `specifies` pointer to the doc; `in` from `Order` lists the endpoint's
    route and a non-empty `tests`; no line of the doc's prose reaches any output."""
    spec = expected("csharp")
    sub = walked(csharp, spec["target"], why=True)
    handler = next(n for n in sub.nodes if short(csharp, n.key).endswith("#OrdersController.Create"))
    assert [w for w in handler.why if w.kind == "specifies"] == [Why("specifies", "docs/orders.md:1")]
    assert not any(w.kind in ("plan", "pr", "answer") for n in sub.nodes for w in n.why)
    outputs = []
    for argv in (["flow", ROUTE, "--why"], ["flow", ROUTE, "--why", "--json"], ["flow", "Order", "--direction", "in", "--why"],
                 ["flow", "Order", "--direction", "in", "--json", "--include-tests"], ["card"], ["card", "--json"]):
        code, out = cli(capsys, csharp, *argv)
        assert code == 0, (argv, out)
        outputs.append(out)
    assert "docs/orders.md:1" in outputs[0] and "docs/orders.md:1" in outputs[1]
    outline_in = outputs[2]
    assert "route POST /api/Orders" in outline_in
    assert re.search(r"^tests reaching this flow: [1-9][0-9]* \(Shop\.Tests/", outline_in, re.M), outline_in
    assert json.loads(outputs[3])["tests_total"] > 0
    for out in outputs:
        assert PROSE not in out and "clerk" not in out and "basket" not in out


def test_java_flow_falls_back(java_repo, capsys):
    """Criterion 4: the flow starts at the annotated method (K9c: `exact`, stored on the route), every step is
    `heuristic`, and the outline says so once; the flow from the other route holds no `place`."""
    spec = expected("java")
    posted = walked(java_repo, spec["post_target"])
    assert want_edges(spec["post"]) <= edges_of_sub(java_repo, posted)
    assert {c for _, _, kind, c in edges_of_sub(java_repo, posted) if kind != "handled_by"} == {"heuristic"}
    assert posted.fallback == ("java",)
    got = walked(java_repo, spec["get_target"])
    assert want_edges(spec["get"]) <= edges_of_sub(java_repo, got)
    assert not set(spec["never_in_get"]) & set(keys_of(java_repo, got))
    code, out = cli(capsys, java_repo, "flow", spec["post_target"])
    assert code == 0 and out.splitlines().count(FALLBACK_NOTE) == 1
    assert "place" in out and "fetch" not in out


def test_card_on_the_fixtures(csharp, tmp_path, capsys):
    """Criterion 5: owners, an entity with its doc, the packages, the test count and the commit; a library says what it
    looked for."""
    code, out = cli(capsys, csharp, "card")
    assert code == 0
    assert re.search(r"^  http  OrdersController  Shop\.Api/Controllers/OrdersController\.cs$", out, re.M)
    assert re.search(r"^  http  HomeController  Shop\.Web/Controllers/HomeController\.cs$", out, re.M)
    assert re.search(r"^  Order  Shop\.Core/Orders/Order\.cs:[0-9]+  docs: docs/orders\.md:[0-9]+$", out, re.M), out
    assert re.search(r"^packages: .*MediatR.*Microsoft\.EntityFrameworkCore", out, re.M), out
    assert int(re.search(r"^tests: ([0-9]+)$", out, re.M).group(1)) > 0
    head = run_git(csharp, "rev-parse", "HEAD").strip()
    assert f"(index {head[:12]}," in out.splitlines()[0]
    assert cli(capsys, csharp, "card")[1] == out  # two runs, the same bytes
    library = indexed_repo(tmp_path, {"lib.py": b"def helper():\n    return 1\n"})
    code, out = cli(capsys, library, "card")
    assert code == 0 and "entry points: none found (looked for: http, grpc, screen, msg, gw, cmd, job)" in out


def test_outline_is_a_third_of_the_json(csharp, capsys, monkeypatch):
    """Criterion 6, the size part: the outline of the fixture flow, on the CLI and on MCP, against its JSON."""
    code, outline = cli(capsys, csharp, "flow", ROUTE)
    code_json, as_json = cli(capsys, csharp, "flow", ROUTE, "--json")
    assert code == code_json == 0 and len(outline) * 3 <= len(as_json), (len(outline), len(as_json))
    monkeypatch.chdir(csharp)
    answered = graph_mcp.call_tool(csharp, None, "graph_flow", {"target": ROUTE})
    exact = graph_mcp.call_tool(csharp, None, "graph_flow", {"target": ROUTE, "format": "json"})
    assert answered["isError"] is False and exact["isError"] is False
    mcp_outline, mcp_json = answered["content"][0]["text"], exact["content"][0]["text"]
    assert mcp_outline == outline.rstrip("\n") and mcp_json == as_json.rstrip("\n")
    assert len(mcp_outline) * 3 <= len(mcp_json)


def test_explain_goldens_untouched():
    done = subprocess.run(["git", "diff", "--exit-code", "--", "agentflow/tests/fixtures/explain/"], cwd=REPO_ROOT,
                          capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stdout[:500]
