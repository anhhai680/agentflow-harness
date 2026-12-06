"""K9d: gRPC calls and message publishes are call nodes in a flow, in one repository (Task 9)."""
from __future__ import annotations

import re

import pytest
from test_graph_flow_k9b import build, edge_set, link, node_of, route, sym, walk

from agentflow import graph_store, graph_walk
from agentflow.graph_model import Call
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
