"""graph_card: the repository card (K9b §8) over a hand-made store, and its text and JSON."""

from __future__ import annotations

import json

import pytest

from agentflow import graph_card, graph_report, graph_store
from agentflow.graph_model import Node
from test_graph_flow_k9b import file_node, link, route, store as store, sym

MARKER = "ZZ-PROSE-MARKER"
COMMIT = "0123456789abcdef0123456789abcdef01234567"


def make(path, nodes, edges=(), meta=None):
    """A published store holding `nodes` and the raw edge rows `edges`, opened for reading."""
    conn, temp = graph_store.begin(path)
    for at in sorted({n.path for n in nodes}):
        graph_store.replace_graph(conn, at, [n for n in nodes if n.path == at], [])
    conn.executemany("INSERT INTO edges (src, dst, kind, confidence, origin) VALUES (?, ?, ?, ?, ?)", list(edges))
    graph_store.set_meta(conn, **({"commit": COMMIT, "built_at": "1700000000"} if meta is None else meta))
    graph_store.publish(conn, temp, path)
    return graph_store.open_read(path)


def other(kind: str, path: str, name: str, line: int = 1, trust: str = "code") -> Node:
    return Node(f"r:{kind}:{path}#{name}", kind, name, path, line, line, trust, "", "")


def card_of(conn, label: str = "app"):
    return graph_card.card(conn, label)


def test_owners_group_by_the_handlers_type_else_the_file(store):
    ctl, a, b = sym("ctl.cs", "Ctl", 1, 30), sym("ctl.cs", "Ctl.a", 2, 5), sym("ctl.cs", "Ctl.b", 6, 9)
    ra, rb = route("ctl.cs", "http:GET:/a", 2), route("ctl.cs", "http:GET:/b", 6)
    rp, fn = route("api.py", "http:GET:/p", 3), sym("api.py", "p", 4, 6)
    tester = sym("t/ctl_test.cs", "CtlTest", 1, 9)
    conn = make(store, [ctl, a, b, ra, rb, rp, fn, file_node("ctl.cs"), file_node("api.py"), tester],
                [link(ra, a, "handled_by"), link(rb, b, "handled_by", "heuristic"), link(tester, file_node("ctl.cs"), "tests")])
    try:
        card = card_of(conn)
        assert [(o.kind, o.owner, o.path) for o in card.entry_points] == [("http", "Ctl", "ctl.cs"), ("http", "api.py", "api.py")]
        ctl_rows, py_rows = (o.rows for o in card.entry_points)
        assert [(r.key, r.tests) for r in ctl_rows] == [("http:GET:/a", 1), ("http:GET:/b", 1)]
        assert [(r.handler.label, r.handler.heuristic) for r in ctl_rows] == [("Ctl.a", False), ("Ctl.b", True)]
        [py] = py_rows
        assert (py.key, py.tests, py.handler.label, py.handler.heuristic) == ("http:GET:/p", 0, "p", True)  # walk-time handler
        assert (py.path, py.line) == ("api.py", 3)
    finally:
        conn.close()


def test_caps_and_more(store, tmp_path):
    rows = [route("ctl.cs", f"http:GET:/r{i:02d}", i + 1) for i in range(26)]
    conn = make(store, rows)
    try:
        [owner] = card_of(conn).entry_points
        assert (owner.owner, len(owner.rows), owner.more) == ("ctl.cs", 25, 1)
        assert owner.rows[0].key == "http:GET:/r00"
    finally:
        conn.close()
    files = [route(f"f{i:02d}.py", "http:GET:/x", 1) for i in range(41)]
    conn = make(graph_store.path_for(tmp_path / "second"), files)
    try:
        card = card_of(conn)
        assert (len(card.entry_points), card.owners_more) == (40, 1)
        assert card.counts == {"http": 41}
    finally:
        conn.close()


def test_entities_from_stores_with_docs(store):
    m, ent, other_ent = sym("svc.cs", "S.m", 1, 5), sym("o.cs", "Order", 7, 20), sym("p.cs", "Pay", 2, 9)
    mention, spaced = other("doc", "docs/orders.md", ""), other("doc", "docs/with space.md", "")
    conn = make(store, [m, ent, other_ent, file_node("o.cs"), mention, spaced, file_node("v.cshtml")],
                [link(m, ent, "stores"), link(m, other_ent, "stores"), link(m, file_node("v.cshtml"), "stores"),
                 link(mention, file_node("o.cs"), "mentions"), link(spaced, file_node("o.cs"), "mentions")])
    try:
        card = card_of(conn)
        assert [(e.label, e.path, e.line, e.docs) for e in card.entities] == [
            ("Order", "o.cs", 7, ("docs/orders.md:1",)), ("Pay", "p.cs", 2, ())]  # a file is no entity; a spaced path is dropped
        assert card.entities_more == 0
    finally:
        conn.close()


def test_packages_pass_safe_id(store):
    pkgs = [other("package", "", "pkg:pypi/zed"), other("package", "", "bad name!"), other("package", "", "pkg:npm/express")]
    conn = make(store, [file_node("pyproject.toml"), *pkgs],
                [link(file_node("pyproject.toml"), p, "depends_on") for p in pkgs])
    try:
        card = card_of(conn)
        assert card.packages == ("pkg:npm/express", "pkg:pypi/zed") and card.packages_more == 0
    finally:
        conn.close()


def test_a_model_trust_route_is_no_entry_point(store):
    conn = make(store, [route("ctl.cs", "http:GET:/a"), other("route", "x.md", "http:GET:/fake", trust="model"),
                        other("route", "y.cs", "weird:thing")])
    try:
        card = card_of(conn)
        assert card.counts == {"http": 1}  # neither a model's route nor a key of no family
        assert [r.key for o in card.entry_points for r in o.rows] == ["http:GET:/a"]
    finally:
        conn.close()


def test_a_library_says_what_it_looked_for(store):
    conn = make(store, [sym("lib.py", "f", 1, 2)])
    try:
        card = card_of(conn, "")
        assert card.entry_points == () and card.counts == {}
        lines = graph_report.card_lines(card)
        assert lines == [f"card this repository   (index {COMMIT[:12]}, 2023-11-14)",
                         "entry points: none found (looked for: http, grpc, screen, msg, gw, cmd, job)",
                         "entities: 0", "packages: none", "tests: 0"]
    finally:
        conn.close()


def test_counts_are_never_cut(store):
    nodes = [route("a.py", f"http:GET:/r{i:02d}", 1) for i in range(26)] + [
        route("s.cs", "screen:Home", 1), route("g.cs", "grpc:pkg.Svc/Do", 2)]
    conn = make(store, nodes)
    try:
        card = card_of(conn)
        assert card.counts == {"http": 26, "grpc": 1, "screen": 1}
        assert list(card.counts) == ["http", "grpc", "screen"]  # the order of FAMILIES
        assert [o.kind for o in card.entry_points] == ["http", "grpc", "screen"]
        assert graph_report.card_lines(card)[1] == "entry points: 28 (http 26, grpc 1, screen 1)"
    finally:
        conn.close()


def world(first: bool):
    ctl, a = sym("ctl.cs", "Ctl", 1, 30), sym("ctl.cs", "Ctl.a", 2, 5)
    ra, rp = route("ctl.cs", "http:GET:/users/:", 2), route("api.py", "http:POST:/p", 3)
    ent, pkg = sym("o.cs", "Order", 7, 20), other("package", "", "pkg:npm/express")
    nodes = [ctl, a, ra, rp, ent, pkg, file_node("ctl.cs"), file_node("o.cs"), file_node("package.json")]
    edges = [link(ra, a, "handled_by"), link(a, ent, "stores"), link(file_node("package.json"), pkg, "depends_on"),
             link(sym("t/x.cs", "T", 1, 3), file_node("ctl.cs"), "tests")]
    nodes.append(sym("t/x.cs", "T", 1, 3))
    return (nodes, edges) if first else (nodes[::-1], edges[::-1])


def test_card_is_deterministic(store, tmp_path):
    results = []
    for first, path in ((True, store), (False, graph_store.path_for(tmp_path / "other"))):
        conn = make(path, *world(first))
        try:
            card = card_of(conn)
            results.append((graph_report.card_lines(card), json.dumps(graph_report.card_json(card))))
        finally:
            conn.close()
    assert results[0] == results[1]
    conn = make(graph_store.path_for(tmp_path / "again"), *world(True))
    try:
        again = card_of(conn)
        assert (graph_report.card_lines(again), json.dumps(graph_report.card_json(again))) == results[0]
    finally:
        conn.close()


def test_card_lines_text(store):
    conn = make(store, *world(True))
    try:
        assert graph_report.card_lines(card_of(conn, "app")) == [
            "card app   (index 0123456789ab, 2023-11-14)",
            "entry points: 2 (http 2)",
            "  http  Ctl  ctl.cs",
            "    GET /users/_  ctl.cs:2  handler Ctl.a (exact)  tests: 1",
            "  http  api.py  api.py",
            "    POST /p  api.py:3  handler none  tests: 0",
            "entities: 1",
            "  Order  o.cs:7  docs: none",
            "packages: pkg:npm/express",
            "tests: 1"]
    finally:
        conn.close()


def test_card_lines_cut_lists_at_their_caps(store, tmp_path):
    routes = [route("ctl.cs", f"http:GET:/r{i:02d}", i + 1) for i in range(26)]
    conn = make(store, routes)
    try:
        lines = graph_report.card_lines(card_of(conn))
        assert lines[1] == "entry points: 26 (http 26)" and "    ... and 1 more" in lines
    finally:
        conn.close()
    files = [route(f"f{i:02d}.py", "http:GET:/x", 1) for i in range(41)]
    conn = make(graph_store.path_for(tmp_path / "second"), files)
    try:
        assert "  ... and 1 more owners" in graph_report.card_lines(card_of(conn))
    finally:
        conn.close()
    pkgs = [other("package", "", f"pkg:npm/p{i:02d}") for i in range(52)]
    conn = make(graph_store.path_for(tmp_path / "third"), [file_node("package.json"), *pkgs],
                [link(file_node("package.json"), p, "depends_on") for p in pkgs])
    try:
        [line] = [x for x in graph_report.card_lines(card_of(conn)) if x.startswith("packages:")]
        assert line.endswith(" ... and 2 more") and line.count("pkg:npm/") == 50
    finally:
        conn.close()


def test_card_json_shape(store):
    conn = make(store, *world(True))
    try:
        got = graph_report.card_json(card_of(conn, "app"))
        assert json.loads(json.dumps(got, allow_nan=False)) == got
        assert list(got) == ["repo", "commit", "indexed_on", "counts", "entry_points", "owners_more", "entities", "entities_more",
                             "packages", "packages_more", "tests", "calls", "called_by"]
        assert (got["repo"], got["commit"], got["indexed_on"], got["counts"]) == ("app", COMMIT[:12], "2023-11-14", {"http": 2})
        assert (got["calls"], got["called_by"], got["tests"], got["packages"]) == ([], [], 1, ["pkg:npm/express"])
        with_handler, without = got["entry_points"]
        assert list(with_handler) == ["kind", "owner", "path", "more", "rows"]
        [row] = with_handler["rows"]
        assert row["handler"] == {"id": "r:symbol:ctl.cs#Ctl.a", "label": "Ctl.a", "path": "ctl.cs", "line": 2, "confidence": "exact"}
        assert (row["key"], row["path"], row["line"], row["tests"]) == ("http:GET:/users/:", "ctl.cs", 2, 1)
        assert without["rows"][0]["handler"] is None and without["owner"] == "api.py"
        assert got["entities"] == [{"id": "r:symbol:o.cs#Order", "label": "Order", "path": "o.cs", "line": 7, "docs": []}]
    finally:
        conn.close()


def test_card_json_handler_is_null_without_one(store):
    conn = make(store, [route("a.py", "http:GET:/x", 1)])
    try:
        assert graph_report.card_json(card_of(conn))["entry_points"][0]["rows"][0]["handler"] is None
    finally:
        conn.close()


def test_an_index_without_a_commit_says_unknown(store):
    conn = make(store, [sym("a.py", "f", 1, 2)], meta={"commit": "not a hash", "built_at": "x"})
    try:
        card = card_of(conn)
        assert card.commit == "" and card.indexed_on == "date unknown"
        assert graph_report.card_lines(card)[0] == "card app   (index unknown, date unknown)"
    finally:
        conn.close()


def test_no_text_reaches_the_card(store):
    rt = Node("r:route:ctl.cs#http:GET:/a", "route", "http:GET:/a", "ctl.cs", 2, 2, "code", MARKER, MARKER)
    a = Node("r:symbol:ctl.cs#Ctl.a", "symbol", "Ctl.a", "ctl.cs", 2, 5, "code", MARKER, MARKER)
    ent = Node("r:symbol:o.cs#Order", "symbol", "Order", "o.cs", 7, 9, "code", MARKER, MARKER)
    conn = make(store, [rt, a, ent], [link(rt, a, "handled_by"), link(a, ent, "stores")])
    try:
        card = card_of(conn)
        assert card.entities and card.entry_points
        text = "\n".join(graph_report.card_lines(card)) + json.dumps(graph_report.card_json(card))
        assert MARKER not in text
    finally:
        conn.close()


@pytest.mark.parametrize("family", ["http", "grpc", "screen", "msg", "gw", "cmd", "job"])
def test_every_family_is_an_entry_point(store, family):
    conn = make(store, [other("route", "x.cs", f"{family}:Name")])
    try:
        assert card_of(conn).counts == {family: 1}
    finally:
        conn.close()


def test_card_lists_endpoints_under_gw(store):
    conn = make(store, [other("route", "envoy.yaml", f"gw:prefix:/v1/r{i}", line=i + 1) for i in range(3)])
    try:
        card = card_of(conn)
        assert card.counts == {"gw": 3}
        assert graph_card.FAMILIES[graph_card.FAMILIES.index("msg") + 1] == "gw"
    finally:
        conn.close()
