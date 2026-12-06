"""K9d: gRPC calls and message publishes are call nodes in a flow, in one repository (Task 9)."""
from __future__ import annotations

import dataclasses
import re

import pytest
from test_graph_flow_k9b import build, edge_set, link, node_of, route, sym, walk

from agentflow import graph_links, graph_report, graph_store, graph_walk
from agentflow.graph_link import Row
from agentflow.graph_model import Call, Node
from agentflow.graph_walk import Target


@pytest.fixture
def store(tmp_path):
    return graph_store.path_for(tmp_path / "state")


def msg_world(store, publishers=1):
    """`A.Place` (C#) publishes `orders.placed` at line 5; `B.Handle` consumes it. The stored edge is Task 5's."""
    place, handle = sym("a.cs", "A.Place", 3, 9), sym("b.cs", "B.Handle", 2, 6)
    rt = route("b.cs", "msg:orders.placed", 2)
    calls = [Call("", "orders.placed", 5, "client", "msg")]
    edges = [link(rt, handle, "handled_by"), link(place, rt, "calls", "heuristic")]
    conn = build(store, [place, handle, rt], edges,
                 [("a.cs", "csharp", "3", calls), ("b.cs", "csharp", "3", ())])
    return place, handle, rt, conn


def test_a_publish_is_a_call_node_that_reaches_its_consumer(store):
    place, handle, rt, conn = msg_world(store)
    try:
        sub = walk(conn, place)
        assert edge_set(sub) == {("symbol A.Place", "publishes msg:orders.placed", "msg", True),
                                 ("publishes msg:orders.placed", "route msg:orders.placed", "msg", True),
                                 ("route msg:orders.placed", "symbol B.Handle", "handled_by", False)}
        call = node_of(sub, "publishes msg:orders.placed")
        assert call.kind == "call" and call.key == "msgcall:orders.placed@a.cs:5" and not call.leaves
    finally:
        conn.close()


def test_a_publish_with_no_consumer_leaves(store):
    place = sym("a.cs", "A.Place", 3, 9)
    conn = build(store, [place], [], [("a.cs", "csharp", "3", [Call("", "orders.placed", 5, "client", "msg")])])
    try:
        sub = walk(conn, place)
        assert node_of(sub, "publishes msg:orders.placed").leaves
        assert len(sub.edges) == 1
    finally:
        conn.close()


def test_grpc_call_node_and_label(store):
    caller, handler = sym("a.cs", "A.Reserve", 3, 9), sym("srv.cs", "Srv.Reserve", 4, 8)
    rt, other = route("srv.cs", "grpc:Orders/Reserve", 3), route("srv.cs", "grpc:Billing/Reserve", 3)
    calls = [Call("Reserve", "Orders/Reserve", 6, "client", "grpc")]
    conn = build(store, [caller, handler, rt, other], [link(rt, handler, "handled_by")],
                 [("a.cs", "csharp", "3", calls), ("srv.cs", "csharp", "3", ())])
    try:
        sub = walk(conn, caller)
        call = node_of(sub, "calls Orders/Reserve")
        assert call.key == "grpcsvc:Orders/Reserve@a.cs:6" and not call.leaves
        assert edge_set(sub) == {("symbol A.Reserve", "calls Orders/Reserve", "grpc", True),
                                 ("calls Orders/Reserve", "route Orders/Reserve", "grpc", True),
                                 ("route Orders/Reserve", "symbol Srv.Reserve", "handled_by", False)}
    finally:
        conn.close()


@pytest.mark.parametrize("called, routes, want", [
    ("Orders/Reserve", ["grpc:acme.Orders/Reserve"], ["grpc:acme.Orders/Reserve"]),  # no package on the call: any
    ("acme.Orders/Reserve", ["grpc:acme.Orders/Reserve", "grpc:other.Orders/Reserve"], ["grpc:acme.Orders/Reserve"]),
    ("acme.Orders/Reserve", ["grpc:other.Orders/Reserve"], []),  # a package that differs
    ("Orders/reserve", ["grpc:Orders/Reserve"], ["grpc:Orders/Reserve"]),  # the Node client lower-cases the method
    ("Orders/Reserve", ["grpc:Orders/Cancel"], []),
])
def test_grpc_matching_rule(store, called, routes, want):
    caller = sym("a.cs", "A.Go", 3, 9)
    rts = [route(f"s{i}.cs", key, 3) for i, key in enumerate(routes)]
    conn = build(store, [caller, *rts], [], [("a.cs", "csharp", "3", [Call(called.rpartition("/")[2], called, 6, "client", "grpc")])])
    try:
        sub = walk(conn, caller)
        reached = sorted(n.key.split(":route:", 1)[1].split("#", 1)[1] for n in sub.nodes if n.kind == "route")
        assert reached == sorted(want)
    finally:
        conn.close()


def test_flow_starts_at_a_consumer(store):
    place, handle, rt, conn = msg_world(store)
    try:
        found = graph_walk.resolve(conn, "flow", "msg:orders.placed")
        assert isinstance(found, Target) and found.node.id == rt.id
        sub = graph_walk.flow(conn, found, 4, 60, None, "")
        assert [(n.label, n.layer) for n in sub.nodes] == [("route msg:orders.placed", 0), ("symbol B.Handle", 0)]
    finally:
        conn.close()


def test_in_from_a_consumer_reaches_its_publishers(store):
    place, handle, rt, conn = msg_world(store)
    try:
        sub = walk(conn, handle, direction="in")
        assert [(n.label, n.layer) for n in sub.nodes] == [("symbol B.Handle", 0), ("route msg:orders.placed", 1),
                                                           ("symbol A.Place", 2)]
        assert edge_set(sub) == {("route msg:orders.placed", "symbol B.Handle", "handled_by", False),
                                 ("symbol A.Place", "route msg:orders.placed", "calls", True)}
    finally:
        conn.close()


def test_in_from_an_http_route_is_still_a_stop(store):
    caller, rt = sym("a.cs", "A.Go", 3, 9), route("r.cs", "http:GET:/a/b", 3)
    conn = build(store, [caller, rt], [link(caller, rt, "calls", "heuristic")], [("r.cs", "csharp", "3", ())])
    try:
        assert [n.label for n in walk(conn, rt, direction="in").nodes] == ["route GET /a/b"]
    finally:
        conn.close()


def test_a_calls_edge_to_a_route_is_not_a_step_by_itself(store):
    """The stored `calls` edge of a publisher is shown through its call node, not as a second direct step."""
    place, handle, rt, conn = msg_world(store)
    try:
        sub = walk(conn, place)
        assert not any(e.src.endswith("#A.Place") and e.dst == rt.id for e in sub.edges)
    finally:
        conn.close()


def test_http_call_nodes_unchanged(store):
    caller, rt, handler = sym("svc.cs", "S.m", 5, 10), route("ctl.cs", "http:GET:/a/b", 3), sym("ctl.cs", "Ctl.get", 4, 8)
    conn = build(store, [caller, rt, handler], [link(rt, handler, "handled_by")],
                 [("svc.cs", "csharp", "3", [Call("GET", "/a/b", 7, "client")]), ("ctl.cs", "csharp", "3", ())])
    try:
        sub = walk(conn, caller)
        call = node_of(sub, "calls GET /a/b")
        assert call.key == "call:GET:/a/b@svc.cs:7"
        assert ("symbol S.m", "calls GET /a/b", "http", True) in edge_set(sub)
        assert ("calls GET /a/b", "route GET /a/b", "http", True) in edge_set(sub)
    finally:
        conn.close()


def test_the_json_and_outline_carry_the_checked_want_key(store):
    from agentflow import graph_report

    place, handle, rt, conn = msg_world(store)
    try:
        sub = walk(conn, place)
        keys = {n["label"]: n["key"] for n in graph_report.flow_json(sub, "A.Place", "a" * 40)["nodes"]}
        assert keys["publishes msg:orders.placed"] == "msgcall:orders.placed"
        assert keys["route msg:orders.placed"] == "msg:orders.placed"
        lines = [re.sub(r" +", " ", line) for line in graph_report.flow_lines(sub, "A.Place", "a" * 40)]
        assert any(line.endswith("- msg publishes msg:orders.placed a.cs:5 (heuristic)") for line in lines), lines
    finally:
        conn.close()


@pytest.mark.parametrize("want, ok", [
    ("call:GET:/a/b", True), ("grpcsvc:acme.Orders/Reserve", True), ("msgcall:orders.placed", True),
    ("grpcsvc:Orders", False), ("msgcall:has space", False), ("msgcall:", False), ("call:NOPE:/a", False), ("http:GET:/a", False),
])
def test_only_a_want_that_fits_its_grammar_is_a_key(want, ok):
    assert graph_walk.want_ok(want) is ok


# --- continuation across a declared pair (Task 10) ---

KINDS = {
    "msg": dict(call=Call("", "orders.placed", 5, "client", "msg"), key="msg:orders.placed", grain="message", ck="msg",
                call_label="publishes msg:orders.placed", route_label="route msg:orders.placed"),
    "http": dict(call=Call("POST", "/v1/orders", 5, "client"), key="http:POST:/v1/orders", grain="http", ck="http",
                 call_label="calls POST /v1/orders", route_label="route POST /v1/orders"),
    "grpc": dict(call=Call("Reserve", "Orders/Reserve", 5, "client", "grpc"), key="grpc:Orders/Reserve", grain="grpc",
                 ck="grpc", call_label="calls Orders/Reserve", route_label="route Orders/Reserve"),
}


class Opener:
    """A dict-backed `siblings` opener that records each member it is asked for."""

    def __init__(self, conns):
        self.conns = conns
        self.calls: list[str] = []

    def __call__(self, member):
        self.calls.append(member)
        return self.conns.get(member)


def repo_rows(*ids):
    return {i: graph_links.RepoRow(i, i, "", "", "") for i in ids}


def declared(provider, provider_path, key, grain, consumer, consumer_path, line=5, confidence="heuristic"):
    return Row(provider, provider_path, provider_path, key, grain, consumer, consumer_path, line, confidence)


def pair_world(tmp_path, kind="msg", *, with_route=True, with_top=False, route_node=None, extra_backend=(), extra_edges=()):
    """`web`'s `A.Place` (a.cs 3..9; `Top.Run` calls it when `with_top`) makes the call of `kind` at line 5; `backend`'s
    route of that key (b.cs line 2) is handled by `B.Handle`. Returns the two stores and the declared link set."""
    spec = KINDS[kind]
    place, top = sym("a.cs", "A.Place", 3, 9), sym("t.cs", "Top.Run", 1, 4)
    web_nodes = [place, *([top] if with_top else [])]
    web_edges = [link(top, place, "calls")] if with_top else []
    web_files = [("a.cs", "csharp", "3", [spec["call"]]), ("t.cs", "csharp", "3", ())]
    web = build(graph_store.path_for(tmp_path / "web"), web_nodes, web_edges, web_files)
    handle = sym("b.cs", "B.Handle", 2, 6)
    rt = route_node if route_node is not None else route("b.cs", spec["key"], 2)
    nodes = [handle, *([rt] if with_route else []), *extra_backend]
    edges = [link(rt, handle, "handled_by"), *extra_edges] if with_route else list(extra_edges)
    backend = build(graph_store.path_for(tmp_path / "backend"), nodes, edges, [("b.cs", "csharp", "3", ())])
    links = graph_links.LinkSet(repo_rows("web", "backend"), {},
                                (declared("backend", "b.cs", spec["key"], spec["grain"], "web", "a.cs"),))
    return place, top, web, backend, links


def crossed(sub):
    """The edges as `((label, repo), (label, repo), kind, edge label, evidence)`."""
    name = {n.key: (n.label, n.repo) for n in sub.nodes}
    return {(name[e.src], name[e.dst], e.kind, e.label, e.evidence) for e in sub.edges}


def cross(conn, start, links, opener, **kwargs):
    kwargs.setdefault("depth", 12)
    kwargs.setdefault("max_nodes", 60)
    return graph_walk.flow(conn, Target(start), kwargs.pop("depth"), kwargs.pop("max_nodes"), links, "web",
                           siblings=opener, **kwargs)


@pytest.mark.parametrize("kind", ["msg", "http", "grpc"])
def test_a_call_crosses_into_the_providers_route_and_handler(tmp_path, kind):
    spec = KINDS[kind]
    place, _, web, backend, links = pair_world(tmp_path, kind)
    try:
        sub = cross(web, place, links, Opener({"backend": backend}))
        assert crossed(sub) == {
            (("symbol A.Place", ""), (spec["call_label"], ""), spec["ck"], spec["ck"], ""),
            ((spec["call_label"], ""), (spec["route_label"], "backend"), "link", spec["grain"], "declared"),
            ((spec["route_label"], "backend"), ("symbol B.Handle", "backend"), "handled_by", "", ""),
        }
        [crossing] = [e for e in sub.edges if e.kind == "link"]
        assert crossing.heuristic and crossing.dst == "backend|r:route:b.cs#" + spec["key"]
        landed = next(n for n in sub.nodes if n.key == crossing.dst)
        assert (landed.path, landed.line, landed.layer) == ("b.cs", 2, 2)
        assert not any(n.kind == "link" for n in sub.nodes)  # the row is handled at the call node, not shown twice
        assert {i.repo for i in sub.indexed} == {"", "backend"}
    finally:
        web.close()
        backend.close()


def test_without_an_opener_k9b_link_nodes_are_unchanged(tmp_path):
    place, _, web, backend, links = pair_world(tmp_path)
    try:
        sub = graph_walk.flow(web, Target(place), 12, 60, links, "web")
        [node] = [n for n in sub.nodes if n.kind == "link"]
        assert (node.key, node.label, node.layer) == ("link:backend:b.cs:msg:orders.placed", "backend: b.cs msg:orders.placed", 1)
        [edge] = [e for e in sub.edges if e.dst == node.key]
        assert (edge.src, edge.kind, edge.label, edge.heuristic, edge.evidence) == (place.id, "link", "message", True, "")
        assert sub.here == "" and {n.repo for n in sub.nodes} == {""}
        assert graph_walk.flow(web, Target(place), 12, 60, links, "web", siblings=None) == sub
    finally:
        web.close()
        backend.close()


def test_an_opener_returning_none_keeps_a_terminal_link_at_the_call(tmp_path):
    place, _, web, backend, links = pair_world(tmp_path)
    try:
        opener = Opener({})
        sub = cross(web, place, links, opener)
        assert opener.calls == ["backend"]
        [node] = [n for n in sub.nodes if n.kind == "link"]
        assert (node.label, node.layer) == ("backend: b.cs msg:orders.placed", 2)
        [edge] = [e for e in sub.edges if e.dst == node.key]
        assert sub.edges and next(n for n in sub.nodes if n.key == edge.src).label == "publishes msg:orders.placed"
        assert (edge.kind, edge.label, edge.evidence) == ("link", "message", "")
        assert sub.here == "" and {i.repo for i in sub.indexed} == {"", "backend"}
    finally:
        web.close()
        backend.close()


def test_a_missing_route_says_so(tmp_path):
    place, _, web, backend, links = pair_world(tmp_path, with_route=False)
    try:
        sub = cross(web, place, links, Opener({"backend": backend}))
        [node] = [n for n in sub.nodes if n.kind == "link"]
        assert node.label == "backend: b.cs msg:orders.placed (sibling index has no such route)"
        assert not any(n.repo == "backend" for n in sub.nodes)
    finally:
        web.close()
        backend.close()


def test_depth_and_cap_hold_across_the_boundary(tmp_path):
    audit = sym("b.cs", "B.Audit", 8, 9)
    place, top, web, backend, links = pair_world(
        tmp_path, with_top=True, extra_backend=[audit], extra_edges=[link(sym("b.cs", "B.Handle", 2, 6), audit, "calls")])
    try:
        opener = Opener({"backend": backend})
        shallow = cross(web, top, links, opener, depth=2)  # Top.Run 0, A.Place 1, the call 2: the route is a step too far
        call = node_of(shallow, "publishes msg:orders.placed")
        assert call.layer == 2 and call.cut == 1
        assert not any(n.repo == "backend" for n in shallow.nodes) and shallow.here == ""
        full = cross(web, top, links, opener, depth=3)
        assert [n.label for n in full.nodes if n.repo == "backend"] == ["route msg:orders.placed"]
        assert node_of(full, "route msg:orders.placed").cut == 1  # B.Handle is one more
        capped = cross(web, top, links, opener, max_nodes=3)  # the three walked here fill the cap: the route is past it
        assert [n.label for n in capped.nodes if n.repo == "backend"] == []
        assert capped.more == 1 and node_of(capped, "publishes msg:orders.placed").cut == 1 and capped.here == ""
        capped = cross(web, top, links, opener, max_nodes=4)  # the route fits, so its handler is the one past the cap
        assert [n.label for n in capped.nodes if n.repo == "backend"] == ["route msg:orders.placed"]
        assert capped.more == 1 and node_of(capped, "route msg:orders.placed").cut == 1
        assert len(capped.nodes) == 4 and capped.here == "web"
    finally:
        web.close()
        backend.close()


def test_a_chain_of_eleven_opens_at_most_eight(tmp_path):
    ids = [f"m{i}" for i in range(11)]
    conns, rows = {}, []
    for i, member in enumerate(ids):
        nodes, files = [], []
        if i > 0:  # the route this member provides, handled by its own method
            nodes.append(route("r.cs", f"msg:hop{i - 1}", 2))
        go = sym(f"f{i}.cs", f"S{i}.Go", 3, 9)
        nodes.append(go)
        files.append((f"f{i}.cs", "csharp", "3", [Call("", f"hop{i}", 5, "client", "msg")] if i < 10 else []))
        edges = [link(nodes[0], go, "handled_by")] if i > 0 else []
        conns[member] = build(graph_store.path_for(tmp_path / member), nodes, edges, files)
        if i < 10:
            rows.append(declared(ids[i + 1], "r.cs", f"msg:hop{i}", "message", member, f"f{i}.cs"))
    links = graph_links.LinkSet(repo_rows(*ids), {}, tuple(rows))
    try:
        opener = Opener({m: c for m, c in conns.items() if m != "m0"})
        sub = graph_walk.flow(conns["m0"], Target(sym("f0.cs", "S0.Go", 3, 9)), 80, 300, links, "m0", siblings=opener)
        assert graph_walk.SIBLINGS_MAX == 8
        assert sorted(opener.calls) == sorted(ids[1:9]) and len(opener.calls) == 8
        assert {n.repo for n in sub.nodes if n.repo} == set(ids[1:9])
        [end] = [n for n in sub.nodes if n.kind == "link"]
        assert end.label == "m9: r.cs msg:hop8"
        assert next(n for n in sub.nodes if n.key == [e.src for e in sub.edges if e.dst == end.key][0]).repo == "m8"
    finally:
        for conn in conns.values():
            conn.close()


def test_in_never_calls_the_opener(tmp_path):
    place, _, web, backend, links = pair_world(tmp_path)

    def refuse(member):
        raise AssertionError("opened " + member)

    try:
        sub = graph_walk.flow(web, Target(place), 12, 60, links, "web", direction="in", siblings=refuse)
        assert sub.here == "" and {n.repo for n in sub.nodes} == {""}
    finally:
        web.close()
        backend.close()


def test_a_sibling_node_carries_no_text_or_why(tmp_path):
    handle = sym("b.cs", "B.Handle", 2, 6)
    checker = sym("bt.cs", "T.Check", 1, 5)
    spec = Node("r:doc:docs/spec.md#", "doc", "docs/spec.md", "docs/spec.md", 1, 1, "code", "", "")
    file_ = Node("r:file:b.cs#", "file", "b.cs", "b.cs", 1, 1, "code", "", "")
    place, _, web, backend, links = pair_world(
        tmp_path, extra_backend=[checker, spec, file_],
        extra_edges=[link(checker, handle, "tests"), link(spec, file_, "mentions")])
    try:
        sub = cross(web, place, links, Opener({"backend": backend}), why=True, include_tests=True)
        assert [n.label for n in sub.nodes if n.repo] == ["route msg:orders.placed", "symbol B.Handle"]
        assert all(n.why == () for n in sub.nodes if n.repo)
        assert "bt.cs" not in repr(sub) and "docs/spec.md" not in repr(sub)
        assert sub.tests == () and sub.tests_total == 0
    finally:
        web.close()
        backend.close()


def test_a_sibling_route_with_an_unsafe_path_is_not_landed_on(tmp_path):
    place, _, web, backend, links = pair_world(tmp_path, route_node=route("../b.cs", "msg:orders.placed", 2))
    try:
        sub = cross(web, place, links, Opener({"backend": backend}))
        assert not any(n.repo for n in sub.nodes)
        assert "../b.cs" not in repr(sub)
        assert [n.kind for n in sub.nodes if n.kind == "link"] == ["link"]
    finally:
        web.close()
        backend.close()


def test_a_model_trust_sibling_route_is_not_landed_on(tmp_path):
    rt = dataclasses.replace(route("b.cs", "msg:orders.placed", 2), trust="model")
    place, _, web, backend, links = pair_world(tmp_path, route_node=rt)
    try:
        sub = cross(web, place, links, Opener({"backend": backend}))
        assert not any(n.repo for n in sub.nodes)
        [node] = [n for n in sub.nodes if n.kind == "link"]
        assert node.label.endswith(" (sibling index has no such route)")
    finally:
        web.close()
        backend.close()


def test_a_chain_back_into_this_repository_reuses_its_store_and_ends(tmp_path):
    audit_route = route("a.cs", "msg:orders.audited", 1)
    place, handle = sym("a.cs", "A.Place", 3, 9), sym("b.cs", "B.Handle", 2, 6)
    web = build(graph_store.path_for(tmp_path / "web2"), [place, audit_route], [link(audit_route, place, "handled_by")],
                [("a.cs", "csharp", "3", [Call("", "orders.placed", 5, "client", "msg")])])
    backend = build(graph_store.path_for(tmp_path / "backend2"), [route("b.cs", "msg:orders.placed", 2), handle],
                    [link(route("b.cs", "msg:orders.placed", 2), handle, "handled_by")],
                    [("b.cs", "csharp", "3", [Call("", "orders.audited", 4, "client", "msg")])])
    links = graph_links.LinkSet(repo_rows("web", "backend"), {}, (
        declared("backend", "b.cs", "msg:orders.placed", "message", "web", "a.cs"),
        declared("web", "a.cs", "msg:orders.audited", "message", "backend", "b.cs", 4)))
    try:
        opener = Opener({"backend": backend})
        sub = cross(web, place, links, opener)
        assert opener.calls == ["backend"]
        keys = [n.key for n in sub.nodes]
        assert len(keys) == len(set(keys))
        edges = crossed(sub)
        assert (("publishes msg:orders.audited", "backend"), ("route msg:orders.audited", ""), "link", "message", "declared") in edges
        assert (("route msg:orders.audited", ""), ("symbol A.Place", ""), "handled_by", "", "") in edges
        assert sub.here == "web"
    finally:
        web.close()
        backend.close()


def test_subgraph_here_set_only_on_a_crossing(tmp_path):
    place, _, web, backend, links = pair_world(tmp_path)
    try:
        assert cross(web, place, links, Opener({"backend": backend})).here == "web"
        assert cross(web, place, links, Opener({})).here == ""
        assert graph_walk.flow(web, Target(place), 12, 60, links, "web").here == ""
        assert cross(web, place, links, Opener({"backend": backend}), direction="in").here == ""
    finally:
        web.close()
        backend.close()


# --- the outline and the flow JSON across a crossing (Task 12) ---

K9B_COMMIT = "0123456789abcdef0123"


def crossing_walk(tmp_path, kind="msg", **world):
    place, top, web, backend, links = pair_world(tmp_path, kind, **world)
    try:
        return cross(web, place, links, Opener({"backend": backend}))
    finally:
        web.close()
        backend.close()


def test_flow_lines_marks_a_crossing(tmp_path):
    sub = crossing_walk(tmp_path)
    lines = [re.sub(r" +", " ", line) for line in graph_report.flow_lines(sub, "A.Place", K9B_COMMIT)]
    [crossing] = [line for line in lines if "link message" in line]
    assert "`- link message [backend] route msg:orders.placed" in crossing
    assert crossing.endswith("(heuristic, declared web -> backend)")
    [handler] = [line for line in lines if "handled_by" in line]
    assert "handled_by [backend] B.Handle" in handler and handler.endswith("(exact)")  # an edge inside the sibling names no declaration
    assert not any("[backend]" in line for line in lines if "A.Place" in line or "publishes" in line)


def test_flow_lines_names_this_repository_on_a_crossing_back(tmp_path):
    place, handle = sym("a.cs", "A.Place", 3, 9), sym("b.cs", "B.Handle", 2, 6)
    audit = route("a.cs", "msg:orders.audited", 1)
    web = build(graph_store.path_for(tmp_path / "web3"), [place, audit], [link(audit, place, "handled_by")],
                [("a.cs", "csharp", "3", [Call("", "orders.placed", 5, "client", "msg")])])
    back = route("b.cs", "msg:orders.placed", 2)
    backend = build(graph_store.path_for(tmp_path / "backend3"), [back, handle], [link(back, handle, "handled_by")],
                    [("b.cs", "csharp", "3", [Call("", "orders.audited", 4, "client", "msg")])])
    links = graph_links.LinkSet(repo_rows("web", "backend"), {}, (
        declared("backend", "b.cs", "msg:orders.placed", "message", "web", "a.cs"),
        declared("web", "a.cs", "msg:orders.audited", "message", "backend", "b.cs", 4)))
    try:
        sub = cross(web, place, links, Opener({"backend": backend}))
    finally:
        web.close()
        backend.close()
    cells = [re.sub(r" +", " ", line) for line in graph_report.flow_lines(sub, "A.Place", K9B_COMMIT)]
    assert any(line.endswith("(heuristic, declared web -> backend)") for line in cells)
    [back_line] = [line for line in cells if "route msg:orders.audited" in line and "link message" in line]
    assert "link message route msg:orders.audited" in back_line  # this repository's node has no prefix
    assert back_line.endswith("(heuristic, declared backend -> web)")


def test_flow_json_names_sibling_nodes_by_repo_and_id(tmp_path):
    sub = crossing_walk(tmp_path)
    got = graph_report.flow_json(sub, "A.Place", K9B_COMMIT)
    [landed] = [n for n in got["nodes"] if n["repo"] == "backend" and n["kind"] == "route"]
    assert landed["id"] == "r:route:b.cs#msg:orders.placed"  # the bare store id, no `backend|`
    assert not any("|" in n["id"] for n in got["nodes"])
    assert [n["repo"] for n in got["nodes"]].count("") == 2
    [crossing] = [e for e in got["edges"] if e["kind"] == "link"]
    assert (crossing["src_repo"], crossing["dst_repo"], crossing["grain"], crossing["evidence"]) == ("", "backend", "message", "declared")
    assert crossing["dst"] == landed["id"]
    others = [e for e in got["edges"] if e["kind"] != "link"]
    assert others and all(e["evidence"] == "" for e in others)
    [inside] = [e for e in others if e["kind"] == "handled_by"]
    assert (inside["src_repo"], inside["dst_repo"], inside["src"]) == ("backend", "backend", landed["id"])


def test_k9b_outputs_unchanged():
    from test_graph_flow_k9b import SPEC_EXAMPLE, collapse, json_world, spec_example

    assert collapse(graph_report.flow_lines(spec_example(), "http:POST:/api/orders", K9B_COMMIT)) == collapse(SPEC_EXAMPLE.splitlines())
    got = graph_report.flow_json(json_world(), "GET /a", K9B_COMMIT)
    assert all(n["repo"] == "" for n in got["nodes"])
    assert [n["id"] for n in got["nodes"]] == [n.key for n in json_world().nodes]
    assert all(e["src_repo"] == "" and e["dst_repo"] == "" and e["evidence"] == "" for e in got["edges"])
    assert [e["src"] for e in got["edges"]] == [e.src for e in json_world().edges]
