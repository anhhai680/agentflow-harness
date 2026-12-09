"""graph_choices: the aggregate counts the repos view reads from a store (K9v §4), over hand-made stores."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from test_graph_flow_k9b import file_node, link, route, store as store, sym

from agentflow import graph_choices, graph_store
from agentflow.graph_model import Node
from agentflow.graph_workspace import Member

COMMIT = "0123456789abcdef0123456789abcdef01234567"


def make(path, nodes, files, meta=None, edges=()):
    """A published store holding `nodes`, the raw edge rows `edges` and a `files` row for each `(path, lang, state)`,
    opened for reading."""
    conn, temp = graph_store.begin(path)
    for name, lang, state in files:
        graph_store.put_file(conn, graph_store.FileRow(name, f"blob-{name}", "100644", lang, state, 1, ""))
    for at in sorted({n.path for n in nodes}):
        graph_store.replace_graph(conn, at, [n for n in nodes if n.path == at], [])
    conn.executemany("INSERT INTO edges (src, dst, kind, confidence, origin) VALUES (?, ?, ?, ?, ?)", list(edges))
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


def test_aggregate_buckets_routes_by_screen_contract_server(store):
    model_route = Node("r:route:a.py#http:GET:/model", "route", "http:GET:/model", "a.py", 1, 1, "model", "", "")
    nodes = [route("a.py", "http:GET:/a"), route("a.py", "grpc:x.S/M"), route("a.py", "msg:orders"),
             route("web.tsx", "screen:/home"), route("api.yaml", "http:GET:/a"), route("svc.proto", "grpc:x.S/M"),
             route("orphan.py", "http:GET:/o"), model_route]  # orphan.py has no files row
    files = [("a.py", "python", "indexed"), ("web.tsx", "tsx", "indexed"), ("api.yaml", "openapi", "indexed"),
             ("svc.proto", "proto", "indexed"), ("README.md", "markdown", "indexed"),
             ("pyproject.toml", "manifest", "indexed")]
    conn = make(store, nodes, files)
    try:
        agg = graph_choices.aggregate(conn)
    finally:
        conn.close()
    assert (agg.server_routes, agg.screen_routes, agg.manifests, agg.markdown, agg.readable) == (4, 1, 1, 1, True)


class _Hostile:
    """A connection whose bucket query answers `rows`; every other statement is the real one."""

    def __init__(self, conn, rows):
        self.conn, self.rows = conn, rows

    def execute(self, sql, *args):
        if "AS bucket" in sql:
            return _Rows(self.rows)
        return self.conn.execute(sql, *args)


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return list(self.rows)


def test_aggregate_skips_hostile_bucket_rows(store):
    conn = make(store, [], [("a.py", "python", "indexed")])
    try:
        rows = [("server", "9"), ("evil", 4), ("screen", -1), ("screen", True), ("server", 2)]
        agg = graph_choices.aggregate(_Hostile(conn, rows))
    finally:
        conn.close()
    assert (agg.server_routes, agg.screen_routes, agg.readable) == (2, 0, True)


def test_role_rules_in_order():
    import dataclasses

    def A(**kw):
        return dataclasses.replace(graph_choices.EMPTY, readable=True, **kw)

    role = graph_choices.role
    assert role(graph_choices.EMPTY, True) == ""  # rule 1
    assert role(A(langs=(("openapi", 2),), files=2), False) == "contracts"  # rule 2
    assert role(A(langs=(("tsx", 9),), server_routes=2, screen_routes=3), False) == "web"
    assert role(A(langs=(("tsx", 9),), server_routes=3, screen_routes=3), False) == "service"  # tie
    assert role(A(langs=(("tsx", 6), ("javascript", 4)), files=10), False) == "web"  # 2*tsx > code
    assert role(A(langs=(("tsx", 5), ("javascript", 5)), files=10), False) == ""  # not more than half
    assert role(A(langs=(("tsx", 9), ("openapi", 1)), screen_routes=1), False) == "web"  # vendored openapi.yaml
    assert role(A(langs=(("csharp", 9),), server_routes=1), False) == "service"
    assert role(A(langs=(("python", 9),)), True) == "library"
    assert role(A(files=3, manifests=2, markdown=1), False) == "deploy"
    assert role(A(files=2, markdown=2), False) == ""  # markdown only
    assert role(A(), False) == ""  # an empty readable store
    assert role(A(langs=(("python", 9),)), False) == ""  # a CLI tool nothing imports
    assert not graph_choices.EMPTY.readable  # a failed read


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


# --- the four lists (K9v §5) ---

KEYS = {"id", "key", "label", "kind", "inferred", "counts", "indexed_on"}


def member(ident, label=None, pack=True):
    return Member(ident, label or ident, Path("/x") / ident, pack, pack, "interface", True, True)


def rows_of(body):
    return [row for group in body["groups"] for row in group["rows"]]


def py(*paths):
    return [(path, "python", "indexed") for path in paths]


def doc_node(path):
    return Node(f"r:doc:{path}#", "doc", path, path, 1, 1, "code", "", "")


def choose(name, conn, label="app", serving="app"):
    return graph_choices.choices(name, {serving: conn}, None, [member(serving, label)], serving=serving)


def test_rows_have_every_key(store, tmp_path):
    ra, fa, caller = route("a.py", "http:GET:/a", 3), sym("a.py", "f", 3, 5), sym("b.py", "g", 2, 3)
    nodes = [ra, fa, caller, file_node("a.py"), file_node("b.py")]
    conn = make(store, nodes, py("a.py", "b.py"), edges=[link(ra, fa, "handled_by"), link(caller, fa, "calls")])
    other = make(graph_store.path_for(tmp_path / "other"), [], py("c.py"))
    try:
        bodies = {name: choose(name, conn) for name in ("dirs", "entries", "targets")}
        bodies["repos"] = graph_choices.choices("repos", {"app": conn, "lib": other}, None,
                                                [member("app"), member("lib", pack=False)])
    finally:
        conn.close()
        other.close()
    for name, body in bodies.items():
        assert body["list"] == name and rows_of(body), name
        for row in rows_of(body):
            assert KEYS <= set(row), (name, row)
            assert set(row["counts"]) == {"files", "routes", "tests"}
            assert set(row) - KEYS == ({"language", "has_pack", "cluster"} if name == "repos" else set())


def test_repos_list_groups_pack_then_git_only_and_cluster_is_empty(store, tmp_path):
    app = make(store, [route("a.py", "http:GET:/a"), file_node("a.py")], py("a.py", "b.py"))
    lib = make(graph_store.path_for(tmp_path / "lib"), [], [("l.go", "go", "indexed")])
    members = [member("z", "zed"), member("b", "app"), member("a", "app"), member("lib", "lib", pack=False),
               member("w", "<b>web</b>")]
    try:
        body = graph_choices.choices("repos", {"a": app, "lib": lib}, None, members)
    finally:
        app.close()
        lib.close()
    assert [g["label"] for g in body["groups"]] == ["pack", "git only"]
    packed, git_only = (g["rows"] for g in body["groups"])
    assert [r["id"] for r in packed] == ["w", "a", "b", "z"]  # by cleaned label ("_b_web_/b_" < "app" < "zed"), then id
    assert [r["id"] for r in git_only] == ["lib"]
    first = packed[1]
    assert (first["language"], first["counts"], first["indexed_on"], first["has_pack"]) == (
        "python", {"files": 2, "routes": 1, "tests": 0}, "2023-11-14", True)
    assert git_only[0]["language"] == "go" and git_only[0]["has_pack"] is False
    zed = packed[-1]  # no store: zeros and no date
    assert (zed["language"], zed["counts"], zed["indexed_on"]) == ("", {"files": 0, "routes": 0, "tests": 0}, "")
    assert all((r["kind"], r["key"], r["cluster"], r["inferred"]) == ("repo", "", "", False) for r in rows_of(body))
    assert next(r["label"] for r in packed if r["id"] == "w") == "_b_web_/b_"


def test_dirs_list_is_a_flat_tree_without_the_root(store):
    nodes = [file_node("a/b/x.py"), route("a/b/x.py", "http:GET:/1"), route("a/b/x.py", "http:GET:/2"),
             file_node("a/y.py"), doc_node("z.md")]
    conn = make(store, nodes, [*py("a/b/x.py", "a/y.py"), ("z.md", "markdown", "indexed")])
    try:
        body = choose("dirs", conn)
    finally:
        conn.close()
    assert [g["label"] for g in body["groups"]] == ["Directories"]
    assert [(r["id"], r["kind"], r["label"], r["counts"]["files"], r["counts"]["routes"]) for r in rows_of(body)] == [
        ("a/", "dir", "a", 2, 2), ("a/b/", "dir", "b", 1, 2), ("r:file:a/b/x.py#", "file", "x.py", 1, 2),
        ("r:file:a/y.py#", "file", "y.py", 1, 0), ("r:doc:z.md#", "doc", "z.md", 1, 0)]
    assert (body["more"], body["looked_for"]) == (0, "")


def test_dirs_skips_a_path_that_is_not_a_repository_path(store):
    names = ["ok/a.py", "/abs/b.py", "../c.py", "d/../e.py", "f/./g.py", "h\x01.py", "i//j.py"]
    conn = make(store, [file_node(name) for name in names], py(*names))
    try:
        body = choose("dirs", conn)
    finally:
        conn.close()
    assert [r["id"] for r in rows_of(body)] == ["ok/", "r:file:ok/a.py#"]


def entry_world():
    ctl, a, b = sym("ctl.cs", "Ctl", 1, 30), sym("ctl.cs", "Ctl.a", 2, 5), sym("ctl.cs", "Ctl.b", 6, 9)
    ra, rb = route("ctl.cs", "http:GET:/a", 2), route("ctl.cs", "http:GET:/b", 6)
    rp, fn = route("api.py", "http:GET:/p", 3), sym("api.py", "p", 4, 6)
    nodes = [ctl, a, b, ra, rb, rp, fn, file_node("ctl.cs"), file_node("api.py"), file_node("t/ctl_test.cs")]
    edges = [link(ra, a, "handled_by"), link(rb, b, "handled_by", "heuristic"),
             link(file_node("t/ctl_test.cs"), file_node("ctl.cs"), "tests")]
    files = [("api.py", "python", "indexed"), ("ctl.cs", "csharp", "indexed"), ("t/ctl_test.cs", "csharp", "indexed")]
    return nodes, files, edges


def test_entries_group_by_owner_with_tests(store):
    nodes, files, edges = entry_world()
    conn = make(store, nodes, files, edges=edges)
    try:
        body = choose("entries", conn)
    finally:
        conn.close()
    assert [g["label"] for g in body["groups"]] == ["Ctl", "api.py", "Roots (inferred)", "Start from code"]
    ctl, api, roots, start = (g["rows"] for g in body["groups"])
    assert [(r["id"], r["key"], r["label"], r["kind"], r["inferred"], r["counts"]["tests"]) for r in ctl] == [
        ("r:route:ctl.cs#http:GET:/a", "http:GET:/a", "route GET /a", "route", False, 1),
        ("r:route:ctl.cs#http:GET:/b", "http:GET:/b", "route GET /b", "route", False, 1)]
    assert [(r["key"], r["counts"]["tests"]) for r in api] == [("http:GET:/p", 0)]
    assert [(r["id"], r["kind"], r["inferred"], r["key"]) for r in roots] == [
        ("r:file:api.py#", "file", True, ""), ("r:symbol:api.py#p", "symbol", True, ""),
        ("r:symbol:ctl.cs#Ctl", "symbol", True, ""), ("r:symbol:ctl.cs#Ctl.a", "symbol", True, ""),
        ("r:symbol:ctl.cs#Ctl.b", "symbol", True, "")]
    assert [(r["id"], r["kind"], r["inferred"]) for r in start] == [
        ("r:file:api.py#", "file", False), ("r:file:ctl.cs#", "file", False), ("r:file:t/ctl_test.cs#", "file", False)]
    assert (body["more"], body["looked_for"]) == (0, "")


def test_entries_of_a_library_say_what_was_looked_for(store):
    conn = make(store, [file_node("a.py"), file_node("b.py")], py("a.py", "b.py"))
    try:
        body = choose("entries", conn, label="lib", serving="lib")
    finally:
        conn.close()
    assert [g["label"] for g in body["groups"]] == ["Roots (inferred)", "Start from code"]
    assert body["looked_for"] == "No entry points found in lib (python). Looked for: FastAPI and Flask routes."


def test_looked_for_with_no_source_files_or_no_reader(store, tmp_path):
    bare = make(store, [], [])
    odd = make(graph_store.path_for(tmp_path / "odd"), [], [("a.go", "go", "indexed")])
    try:
        assert choose("entries", bare)["looked_for"] == (
            "No entry points found in app (no source files). Looked for: no reader for these languages.")
        assert choose("entries", odd)["looked_for"] == (
            "No entry points found in app (go). Looked for: no reader for these languages.")
    finally:
        bare.close()
        odd.close()


def test_looked_for_lists_each_reader_once_in_language_order(store):
    files = [("a.ts", "typescript", "indexed"), ("b.ts", "typescript", "indexed"), ("c.js", "javascript", "indexed"),
             ("d.py", "python", "indexed")]
    conn = make(store, [], files)
    try:
        text = choose("entries", conn)["looked_for"]
    finally:
        conn.close()
    scripts = "Express, Fastify, Koa and NestJS routes, Next.js, React Router, Angular and Vue screens"
    assert text == f"No entry points found in app (typescript, javascript, python). Looked for: {scripts}, FastAPI and Flask routes."


def test_roots_exclude_test_files_and_are_capped(store, tmp_path):
    nodes = [file_node("a.py"), sym("a.py", "f"), file_node("t/test_a.py"), sym("t/test_a.py", "test_x")]
    conn = make(store, nodes, py("a.py", "t/test_a.py"), edges=[link(file_node("t/test_a.py"), file_node("a.py"), "tests")])
    many = make(graph_store.path_for(tmp_path / "many"), [file_node(f"u{i:02d}.py") for i in range(60)],
                py(*[f"u{i:02d}.py" for i in range(60)]))
    try:
        small = choose("entries", conn)
        big = choose("entries", many)
    finally:
        conn.close()
        many.close()
    [roots] = [g["rows"] for g in small["groups"] if g["label"] == "Roots (inferred)"]
    assert [r["id"] for r in roots] == ["r:symbol:a.py#f"]  # a.py is a test target, the test file and its symbols are out
    [crowd] = [g["rows"] for g in big["groups"] if g["label"] == "Roots (inferred)"]
    assert len(crowd) == graph_choices.ROOTS_MAX == 50 and all(r["inferred"] and r["kind"] == "file" for r in crowd)
    assert [r["id"] for r in crowd][:2] == ["r:file:u00.py#", "r:file:u01.py#"]


def test_roots_skip_referenced_files_and_symbols(store):
    f, g, h = sym("a.py", "f"), sym("a.py", "g", 5), sym("b.py", "h")
    nodes = [file_node("a.py"), file_node("b.py"), file_node("c.py"), f, g, h]
    edges = [link(file_node("c.py"), file_node("a.py"), "imports"), link(h, f, "calls"), link(h, g, "references")]
    conn = make(store, nodes, py("a.py", "b.py", "c.py"), edges=edges)
    try:
        [roots] = [grp["rows"] for grp in choose("entries", conn)["groups"] if grp["label"] == "Roots (inferred)"]
    finally:
        conn.close()
    assert [r["id"] for r in roots] == ["r:file:b.py#", "r:file:c.py#", "r:symbol:b.py#h"]


def test_targets_groups_and_first_group_wins(store):
    s, i, t, c = sym("e.py", "S"), sym("i.py", "I"), sym("t.py", "T"), sym("t.py", "T.c", 3)
    m1, m2, m3 = sym("m.py", "M1"), sym("m.py", "M2", 2), sym("m.py", "M3", 3)
    c1, c2 = sym("c.py", "c1"), sym("c.py", "c2", 2)
    handled = route("r.py", "http:GET:/r")
    edges = [link(c1, s, "stores"), link(c1, s, "calls"), link(c1, i, "binds"), link(c1, t, "inherits"),
             link(t, c, "contains"), link(handled, c, "handled_by"),
             link(c1, m1, "calls"), link(c2, m1, "calls"), link(c1, m2, "calls"), link(c1, m3, "calls"), link(c2, m3, "calls")]
    conn = make(store, [s, i, t, c, m1, m2, m3, c1, c2, handled], [], edges=edges)
    try:
        body = choose("targets", conn)
    finally:
        conn.close()
    assert [(g["label"], [r["id"] for r in g["rows"]]) for g in body["groups"]] == [
        ("Entities", ["r:symbol:e.py#S"]), ("Interfaces", ["r:symbol:i.py#I"]),
        ("Methods", ["r:symbol:m.py#M1", "r:symbol:m.py#M3", "r:symbol:m.py#M2"])]  # in-degree 2, 2, 1
    assert all((r["kind"], r["key"], r["inferred"]) == ("symbol", "", False) for r in rows_of(body))
    assert rows_of(body)[0]["label"] == "symbol S"


def test_rows_are_capped_at_200_with_more(store):
    names = [f"f{i:03d}.py" for i in range(260)]
    conn = make(store, [file_node(name) for name in names], py(*names))
    try:
        body = choose("dirs", conn)
    finally:
        conn.close()
    assert len(rows_of(body)) == graph_choices.ROWS_MAX == 200 and body["more"] == 60


def test_dirs_cap_never_hides_a_directory_behind_a_big_sibling(store):
    big = [f"Tests/t{i:03d}.cs" for i in range(250)]
    small = [f"Zeta.Api/a{i}.cs" for i in range(3)]
    names = ["README.md", *big, *small]
    conn = make(store, [file_node(name) for name in names], [(n, "csharp", "indexed") for n in names])
    try:
        body = choose("dirs", conn)
    finally:
        conn.close()
    dirs = [row["label"] for row in rows_of(body) if row["kind"] == "dir"]
    assert "Tests" in dirs and "Zeta.Api" in dirs


def test_start_from_code_fills_the_room_left(store):
    names = [f"f{i:03d}.py" for i in range(250)]
    conn = make(store, [file_node(name) for name in names], py(*names))
    try:
        body = choose("entries", conn)
    finally:
        conn.close()
    assert [(g["label"], len(g["rows"])) for g in body["groups"]] == [("Roots (inferred)", 50), ("Start from code", 150)]
    assert body["more"] == 100  # 50 roots + 250 files = 300 rows, 200 shown


def test_the_cap_runs_across_groups_and_drops_a_group_with_no_room(store):
    files = [f"c{i}.py" for i in range(8)]
    routes = [route(name, f"http:GET:/r{j:02d}", j + 1) for name in files for j in range(25)]  # 8 owners x 25 rows
    conn = make(store, [*routes, *[file_node(name) for name in files]], py(*files))
    try:
        body = choose("entries", conn)
    finally:
        conn.close()
    assert [g["label"] for g in body["groups"]] == files  # 200 rows: no room for Roots (8) or Start from code (8)
    assert len(rows_of(body)) == 200 and body["more"] == 16 and body["looked_for"] == ""


def test_hostile_labels_come_back_cleaned(store):
    evil = sym("h.py", "\x00<img src=x>" + "y" * 10_000)
    conn = make(store, [file_node("h.py"), evil, route("h.py", "http:GET:/<script>")], py("h.py"))
    try:
        body = choose("entries", conn)
    finally:
        conn.close()
    labels = [r["label"] for r in rows_of(body)]
    assert any(label.startswith("symbol _img src=x_yyy") and label.endswith("...") for label in labels)
    assert all("<" not in label and all(ord(ch) >= 32 for ch in label) and len(label) <= 80 for label in labels)
    assert all(r["key"] == "" or r["key"].startswith("http:") for r in rows_of(body))


def test_choices_empty_store_is_no_error(store):
    conn = make(store, [], [])
    try:
        assert choose("dirs", conn) == {"list": "dirs", "groups": [], "more": 0, "looked_for": ""}
        entries = choose("entries", conn)
        assert choose("targets", conn)["groups"] == []
    finally:
        conn.close()
    assert entries["groups"] == [] and entries["looked_for"].startswith("No entry points found in app")


def test_choices_without_a_serving_store_is_empty(store):
    assert graph_choices.choices("dirs", {}, None, [member("app")], serving="app") == {
        "list": "dirs", "groups": [], "more": 0, "looked_for": ""}


# --- the entities list (K9e §8) ---


def table(path, name):
    return Node(f"r:table:{path}#table:{name}", "table", f"table:{name}", path, 1, 1, "code", "", "")


def state(path, name):
    return Node(f"r:state:{path}#{name}", "state", name, path, 1, 1, "code", "", "")


def entity_world():
    """`Order` (stored by a handler, joined to `orders`), a table `audit` no entity joins, a client store `cart`."""
    order, handler = sym("m/order.py", "Order", 3, 9), sym("h.py", "make", 1, 2)
    orders, audit, cart = table("db/a.sql", "orders"), table("db/a.sql", "audit"), state("web/cart.ts", "cart")
    nodes = [order, handler, orders, audit, cart]
    edges = [link(handler, order, "stores"), link(order, orders, "maps")]
    return nodes, edges


def test_entities_list_is_grouped_sorted_and_capped(store):
    nodes, edges = entity_world()
    conn = make(store, nodes, [], edges=edges)
    try:
        body = choose("entities", conn)
    finally:
        conn.close()
    assert body["list"] == "entities" and body["more"] == 0 and body["looked_for"] == ""
    assert [g["label"] for g in body["groups"]] == ["Entities", "Tables", "Client state"]
    entities, tables, states = (g["rows"] for g in body["groups"])
    assert entities == [{"id": "r:symbol:m/order.py#Order", "key": "", "label": "Order (orders)", "kind": "symbol",
                         "inferred": False, "counts": {"files": 0, "routes": 0, "tests": 0}, "indexed_on": ""}]
    assert tables == [{"id": "r:table:db/a.sql#table:audit", "key": "table:audit", "label": "audit", "kind": "table",
                       "inferred": False, "counts": {"files": 0, "routes": 0, "tests": 0}, "indexed_on": ""}]
    assert states[0]["kind"] == "state" and states[0]["key"] == "" and states[0]["label"] == "cart"
    assert all(set(row) == KEYS for row in rows_of(body))


def test_entities_are_sorted_by_label_then_id_and_cut_with_more(store):
    nodes = [table(f"db/{i % 2}.sql", f"t{i:03d}") for i in range(260)]
    conn = make(store, nodes, [])
    try:
        body = choose("entities", conn)
    finally:
        conn.close()
    labels = [row["label"] for row in rows_of(body)]
    assert labels == [f"t{i:03d}" for i in range(200)] and body["more"] == 60


def test_an_unjoined_entity_symbol_is_labelled_like_a_flow_node(store):
    order, handler = sym("m/order.py", "Order", 3, 9), sym("h.py", "make", 1, 2)
    conn = make(store, [order, handler], [], edges=[link(handler, order, "stores")])
    try:
        body = choose("entities", conn)
    finally:
        conn.close()
    assert [(g["label"], [r["label"] for r in g["rows"]]) for g in body["groups"]] == [("Entities", ["symbol Order"])]


def test_entities_labels_are_cleaned_and_a_model_node_is_left_out(store):
    evil = table("db/a.sql", "<img src=x>")
    cart = state("web/cart.ts", "\x00cart")
    ghost = Node("r:table:db/g.sql#table:ghost", "table", "table:ghost", "db/g.sql", 1, 1, "model", "", "")
    conn = make(store, [evil, cart, ghost], [])
    try:
        body = choose("entities", conn)
    finally:
        conn.close()
    assert [r["label"] for r in rows_of(body)] == ["_img src=x_", "_cart"]
    assert [r["key"] for r in rows_of(body)] == ["", ""]  # a name that fails SAFE_ID gives no key


def test_entities_without_a_store_or_with_an_empty_one_is_empty(store):
    assert graph_choices.choices("entities", {}, None, [member("app")], serving="app")["groups"] == []
    conn = make(store, [], [])
    try:
        assert choose("entities", conn) == {"list": "entities", "groups": [], "more": 0, "looked_for": ""}
    finally:
        conn.close()
