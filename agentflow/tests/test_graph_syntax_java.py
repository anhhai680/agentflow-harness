"""graph_syntax_java: Java facts from tree-sitter, in the locked worker and never in the engine."""

from __future__ import annotations

import json
import os
import time

import pytest

from agentflow import graph_model as gm
from agentflow import graph_syntax
from agentflow.graph_parse import Parser


@pytest.fixture(scope="module")
def exact():
    p = Parser(download=bool(os.environ.get("CI")))  # CI may download; a developer machine uses its cache
    if gm.is_coarse(p.languages.get("typescript", gm.COARSE_VERSION)):  # the grammars come as one locked set
        p.close()
        if os.environ.get("CI"):
            pytest.fail("the locked grammars did not start in CI")
        pytest.skip("the tree-sitter grammars are not in uv's cache: run `agentflow graph build` once with network access")
    yield p
    p.close()


JAVA = b'''package org.acme.billing;

import org.acme.money.Money;
import org.acme.core.*;
import static org.acme.core.Checks.require;

/** Bills one customer. */
@Service
public class Biller extends Base implements Charger {
    public static final int LIMIT = 5;
    private final Ledger ledger = null;
    @GetMapping("/bills/{id}")
    public Money bill(@PathVariable("id") String id, Invoice invoice) {
        require(id != null);
        return Money.of(invoice.total());
    }
    private void audit() {}
    static class Line {}
}
class Hidden {}
'''


def test_java(exact):
    f = exact.parse("billing/Biller.java", "java", JAVA)
    assert f.package == "org.acme.billing"
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [
        ("Biller", "class", True), ("Biller.LIMIT", "constant", True), ("Biller.bill", "method", True),
        ("Biller.audit", "method", False), ("Biller.Line", "class", False), ("Hidden", "class", False)]
    biller, bill = f.defs[0], f.defs[2]
    assert biller.doc == "Bills one customer." and "@Service" not in biller.signature
    assert bill.signature == "public Money bill(String id, Invoice invoice)"
    assert f.defs[1].signature == ""
    assert [(i.module, i.name, i.alias, i.level) for i in f.imports] == [
        ("org.acme.money", "Money", "Money", 0), ("org.acme.core", "*", "", 0), ("org.acme.core.Checks", "require", "require", 1)]
    assert {(r.name, r.scope) for r in f.refs} >= {
        ("Money.of", "Biller.bill"), ("Invoice", "Biller.bill"), ("Ledger", "Biller"), ("require", "Biller.bill"), ("Base", "Biller")}
    assert exact.languages["java"] == "2+0.23.5"


def test_java_lines_signature_and_notes(exact):
    f = exact.parse("billing/Biller.java", "java", JAVA)
    by = {d.name: d for d in f.defs}
    assert (by["Biller"].line, by["Biller"].end) == (8, 19)  # the annotation's line starts it
    assert (by["Biller.bill"].line, by["Biller.bill"].end) == (12, 16)
    assert by["Biller"].signature == "public class Biller extends Base implements Charger"
    assert [i.line for i in f.imports] == [3, 4, 5] and f.notes == ()


STATIC = b'''package a.b;
import static a.b.C.*;
import java.util.List;
public interface Repo<T> extends Base<T> {
    int SIZE = 3;
    List<T> all();
    default Status first() { return Status.OPEN; }
    private void hidden() {}
    class Inner {}
}
public enum Color { RED, GREEN; public static final Color BEST = RED; }
public record Point(int x, Coord y) { public static Point of(Coord c) { return new Point(0, (Coord) c.copy()); } }
public @interface Marker { String value() default "zqxcanary7731"; }
'''


def test_interfaces_enums_records_and_static_wildcards(exact):
    f = exact.parse("a/b/Repo.java", "java", STATIC)
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [
        ("Repo", "class", True), ("Repo.SIZE", "constant", True), ("Repo.all", "method", True),
        ("Repo.first", "method", True), ("Repo.hidden", "method", False), ("Repo.Inner", "class", True),
        ("Color", "class", True), ("Color.BEST", "constant", True), ("Point", "class", True), ("Point.of", "method", True),
        ("Marker", "class", True)]
    assert [(i.module, i.name, i.alias, i.level) for i in f.imports] == [
        ("a.b.C", "*", "", 1), ("java.util", "List", "List", 0)]
    refs = {(r.name, r.scope) for r in f.refs}
    assert refs >= {("Base", "Repo"), ("List", "Repo.all"), ("Status.OPEN", "Repo.first"),
                    ("Coord", "Point"), ("Point", "Point.of"), ("Coord", "Point.of")}
    assert ("T", "Repo") not in refs and ("T", "Repo.all") not in refs  # a type parameter names no type
    assert "zqxcanary7731" not in repr(f)
    assert {d.name: d.signature for d in f.defs}["Repo"] == "public interface Repo<T> extends Base<T>"


CANARY = "zqxcanary7731"


def test_no_annotation_or_constant_value_reaches_the_store(exact):
    src = f'''package p;
public class Conf {{
    @Value("${{{CANARY}}}") public static final String KEY = "{CANARY}";
    @Inject @Named(value = "{CANARY}")
    public Conf(@Secret("{CANARY}") String s) {{}}
    @Deprecated public @Nullable String token(@Default("{CANARY}") String t) {{ return t; }}
}}
'''.encode()
    f = exact.parse("p/Conf.java", "java", src)
    assert CANARY not in repr(f.defs)
    assert {d.name: d.signature for d in f.defs} == {
        "Conf": "public class Conf", "Conf.KEY": "", "Conf.token": "public String token(String t)"}


def test_exported_needs_every_enclosing_type_exported(exact):
    src = b'''package p;
class Outer { public static class In { public void m() {} protected void n() {} } }
public class Pub { protected static class In { public void m() {} void k() {} } }
'''
    f = exact.parse("p/Outer.java", "java", src)
    assert [(d.name, d.exported) for d in f.defs] == [
        ("Outer", False), ("Outer.In", False), ("Outer.In.m", False), ("Outer.In.n", False),
        ("Pub", True), ("Pub.In", True), ("Pub.In.m", True), ("Pub.In.k", False)]


def test_overloads_share_one_name_and_keep_the_lowest_line(exact):
    src = b"package p;\npublic class O {\n  public void m(int a) {}\n  public void m(String b) {}\n}\n"
    f = exact.parse("p/O.java", "java", src)
    assert [(d.name, d.line) for d in f.defs] == [("O", 2), ("O.m", 3)]


def test_a_broken_file_keeps_the_definitions_before_the_error(exact):
    f = exact.parse("p/Broken.java", "java", b"package p;\npublic class A { public void a() {} }\nclass B { void b( }\n")
    assert "syntax_error" in f.notes
    assert [d.name for d in f.defs][:2] == ["A", "A.a"]


def test_a_file_with_no_package_is_the_default_package(exact):
    f = exact.parse("Main.java", "java", b"public class Main { public static void main(String[] args) {} }\n")
    assert f.package == "" and [d.name for d in f.defs] == ["Main", "Main.main"]


def test_names_the_store_refuses_are_dropped_with_a_note(exact):
    f = exact.parse("p/U.java", "java", "package p;\nclass Café {}\nclass Ok { void été() {} }\n".encode())
    assert [d.name for d in f.defs] == ["Ok"]
    assert f.notes == ("dropped 2 definitions with names outside [A-Za-z0-9_$.]",)


def test_deep_nesting_costs_a_note_and_the_next_parse_still_works(exact):
    deep = b"package p;\nclass A { List<" + b"List<" * 5000 + b"X" + b">" * 5001 + b" x; }\n"
    t0 = time.monotonic()
    f = exact.parse("p/A.java", "java", deep)
    assert time.monotonic() - t0 < 10.0
    assert f.notes or f.defs  # a note (the worker gave up) or a result, never a dead build
    assert not any(note == "worker_error" for note in f.notes)
    assert [d.name for d in exact.parse("billing/Biller.java", "java", JAVA).defs][0] == "Biller"


def test_each_list_is_cut_to_its_cap_with_a_note(exact):
    imports = b"".join(b"import a.b.C%d;\n" % i for i in range(gm.MAX_IMPORTS + 1))
    consts = b"".join(b"static final int C%d = 1;\n" % i for i in range(gm.MAX_DEFS))
    f = exact.parse("p/Big.java", "java", b"package p;\n" + imports + b"public class Big {\n" + consts + b"}\n")
    assert (len(f.imports), len(f.defs)) == (gm.MAX_IMPORTS, gm.MAX_DEFS)
    assert f.notes == (f"cut definitions from {gm.MAX_DEFS + 1} to {gm.MAX_DEFS}",
                       f"cut imports from {gm.MAX_IMPORTS + 1} to {gm.MAX_IMPORTS}")


def test_without_tree_sitter_java_has_no_grammar():
    assert graph_syntax.extract("A.java", b"class A {}\n", "java").notes == ("no_grammar",)


def test_a_member_doc_is_the_javadoc_above_its_annotations(exact):
    src = b"package p;\npublic class D {\n  /** Charges one card.\n   * More. */\n  @Override\n  public void charge() {}\n  // not a doc\n  public void plain() {}\n}\n"
    assert [(d.name, d.doc) for d in exact.parse("p/D.java", "java", src).defs] == [
        ("D", ""), ("D.charge", "Charges one card."), ("D.plain", "")]


N = 10_000


@pytest.mark.parametrize("data", [
    b"class A { void m() { Status" + b".a" * N + b".go(); x" + b".b" * N + b"; } }\n",
    b"class A { void m() { Money.of()" + b".a()" * N + b"; } }\n",
    b"class A { int m() { return " + b"(" * N + b"1" + b")" * N + b"; } }\n",
    b"public class A {" + b" public class B {" * 3000 + b"}" * 3001 + b"\n",
    b"class A { a" + b".B" * N + b" x; }\n",
    b"class A { Object f = " + b"() -> " * N + b"1; }\n",
    b"package " + b"a." * N + b"b;\nimport " + b"a." * N + b"C;\nclass A {}\n",
    b"[" * (10 * N),
])
def test_a_hostile_file_is_linear_and_facts_or_notes(exact, data):
    t0 = time.monotonic()
    f = exact.parse("p/A.java", "java", data)
    assert time.monotonic() - t0 < 2.0
    assert not any(note.startswith(("parser_", "worker_")) for note in f.notes)
    assert all(len(d.name) <= gm.NAME_MAX for d in f.defs)


def test_a_comment_after_an_annotation_never_becomes_the_signature(exact):
    src = b'''package p;
class C {
    @Value("x") // the route
    public void a() {}
    @Deprecated
    /* a note */
    public void b() {}
    @Deprecated /* inline */ public void d() {}
}
'''
    assert {d.name: d.signature for d in exact.parse("p/C.java", "java", src).defs} == {
        "C": "class C", "C.a": "public void a()", "C.b": "public void b()", "C.d": "public void d()"}


# --- K3c: Spring routes, Spring HTTP client calls and Feign and HttpExchange interfaces ---
# `exact.parse` runs the locked worker and `check_facts` on its reply; the brief's `syntax_lang` is this file's `exact`.

LINEAR_S = 2.0
WEB = "import org.springframework.web.bind.annotation.*;\n"

SPRING = """
import org.springframework.web.bind.annotation.*;
@RestController
@RequestMapping("/api/users")
class UsersController {
  @GetMapping("/{id}") User one(@PathVariable long id) { return null; }
  @RequestMapping(value = {"/a/b", "/c/d"}, method = {RequestMethod.GET, RequestMethod.POST}) void two() {}
  @RequestMapping("/any/thing") void any() {}
  @GetMapping(Paths.X) void constant() {}
}
"""
FEIGN = """
import org.springframework.cloud.openfeign.FeignClient;
import org.springframework.web.bind.annotation.GetMapping;
@FeignClient(name = "users", url = "https://bot:s3cret@users", path = "/api")
interface UsersClient { @GetMapping("/users/{id}") User one(long id); }
"""


def _http(exact, src: str | bytes, name: str = "U.java") -> gm.Facts:
    f = exact.parse(name, "java", src.encode() if isinstance(src, str) else src)
    assert f.lang == "java" and "syntax_error" not in f.notes and not any(n.startswith(("parser_", "worker_")) for n in f.notes), f.notes
    return f


def _controller(body: str, head: str = '@RequestMapping("/api")') -> str:
    return f"{WEB}{head}\nclass ItemsController {{\n{body}\n}}\n"


def test_spring_routes(exact):
    facts = _http(exact, SPRING)
    assert [(r.method, r.path) for r in facts.routes] == [
        ("GET", "/api/users/:"), ("GET", "/api/users/a/b"), ("POST", "/api/users/a/b"),
        ("GET", "/api/users/c/d"), ("POST", "/api/users/c/d"), ("ANY", "/api/users/any/thing")]
    assert "routes_skipped: 1" in facts.notes
    assert facts.notes == ("routes_skipped: 1",)


def test_a_feign_interface_gives_calls_not_routes(exact):
    facts = _http(exact, FEIGN, "C.java")
    assert facts.routes == () and [(c.method, c.path, c.how) for c in facts.calls] == [("GET", "/api/users/:", "declared")]
    assert "s3cret" not in json.dumps(gm.to_json(facts))
    assert facts.notes == ()


def test_rest_clients_and_mockmvc(exact):
    src = ('import org.springframework.web.client.RestTemplate;\n'
           'import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;\n'
           'class C { void m(RestTemplate t, RestClient r, long id) {\n'
           '  t.getForObject(base + "/users/{id}", User.class, id);\n'
           '  r.post().uri("/users/" + id + "/orders").retrieve();\n'
           '  mvc.perform(get("/users/1/x"));\n} }\n')
    assert [(c.method, c.path) for c in _http(exact, src, "C.java").calls] == [
        ("GET", "/users/:"), ("POST", "/users/:/orders"), ("GET", "/users/1/x")]


def test_a_route_has_its_lines_signature_and_doc(exact):
    src = (f"{WEB}class PingController {{\n    /** Pings once. */\n    @Deprecated\n    @GetMapping(\"ping/{{n}}\")\n"
           "    public String ping(int n) { return \"\"; }\n}\n")
    (r,) = _http(exact, src).routes
    assert (r.kind, r.method, r.path, r.name, r.line, r.signature, r.doc) == (
        "http", "GET", "/ping/:", "PingController.ping", 4, "GET /ping/{n}", "Pings once.")


def test_a_token_in_a_mapping_never_reaches_the_signature(exact):  # final audit L2
    src = f"{WEB}@RestController\nclass HookController {{\n  @GetMapping(\"/plain/ghp0123456789abcdefABCDEF0123\") void plain() {{}}\n}}\n"
    (r,) = _http(exact, src).routes
    assert (r.path, r.signature) == ("/plain/:", "GET /plain/{}")
    assert "ghp0123456789" not in json.dumps(gm.to_json(_http(exact, src)))


@pytest.mark.parametrize("imp, on", [
    ("import org.springframework.web.bind.annotation.*;", True),
    ("import org.springframework.web.bind.annotation.GetMapping;", True),
    ("import static org.springframework.web.bind.annotation.RequestMethod.GET;", True),
    ("import org.springframework.web.bind.annotationx.*;", False),
    ("import org.springframework.web.bind.*;", False),
    ("import org.springframework.web.bind.AnnotationFoo;", False),
    ("import org.other.web.bind.annotation.*;", False),
    ("", False),
])
def test_the_route_gate_is_the_package(exact, imp, on):
    src = f'{imp}\nclass A {{ @GetMapping("/a/b") int x() {{ return 1; }} }}\n'
    assert [r.path for r in _http(exact, src).routes] == (["/a/b"] if on else [])


def test_a_spring_interface_gives_routes_and_a_nested_type_is_found(exact):
    src = (f'{WEB}interface Api {{ @GetMapping("/a/b") User one(); }}\n'
           'class Outer { @RestController class Inner { @DeleteMapping("q/w") int x() { return 1; } } }\n')
    assert [(r.method, r.path, r.name) for r in _http(exact, src).routes] == [
        ("GET", "/a/b", "Api.one"), ("DELETE", "/q/w", "Outer.Inner.x")]


@pytest.mark.parametrize("annotation, want", [
    ('@GetMapping("/a/b")', ("GET",)), ('@PostMapping("/a/b")', ("POST",)), ('@PutMapping("/a/b")', ("PUT",)),
    ('@DeleteMapping("/a/b")', ("DELETE",)), ('@PatchMapping("/a/b")', ("PATCH",)),
    ('@GetMapping(value = "/a/b")', ("GET",)), ('@GetMapping(path = "/a/b")', ("GET",)),
    ('@GetMapping(value = "/a/b", produces = "text/plain")', ("GET",)),
    ('@GetMapping(produces = "text/plain", path = "/a/b")', ("GET",)),
    ('@GetMapping(path = {"/a/b"})', ("GET",)), ('@GetMapping({"/a/b"})', ("GET",)),
    ('@GetMapping("/a" + "/b")', ("GET",)), ('@GetMapping(path = "/a" + "/" + "b")', ("GET",)),
    ('@org.springframework.web.bind.annotation.GetMapping("/a/b")', ("GET",)),
    ('@RequestMapping(value = "/a/b", method = RequestMethod.PUT)', ("PUT",)),
    ('@RequestMapping(path = "/a/b", method = org.springframework.web.bind.annotation.RequestMethod.HEAD)', ("HEAD",)),
    ('@RequestMapping(method = {RequestMethod.GET, RequestMethod.GET, RequestMethod.TRACE}, path = "/a/b")', ("GET", "TRACE")),
    ('@RequestMapping(method = {}, path = "/a/b")', ("ANY",)),
    ('@RequestMapping("/a/b")', ("ANY",)), ('@RequestMapping(value = "/a/b")', ("ANY",)),
])
def test_every_mapping_form(exact, annotation, want):
    f = _http(exact, _controller(f"  {annotation} void x() {{}}", ""))
    assert [(r.method, r.path) for r in f.routes] == [(m, "/a/b") for m in want] and f.notes == ()


def test_a_mapping_with_no_path_is_the_prefix_alone_and_with_neither_it_is_a_slash(exact):
    body = '  @GetMapping void a() {}\n  @PostMapping("") void b() {}\n  @PutMapping({}) void c() {}\n'
    assert [(r.method, r.path) for r in _http(exact, _controller(body)).routes] == [
        ("GET", "/api"), ("POST", "/api"), ("PUT", "/api")]
    assert [(r.method, r.path) for r in _http(exact, _controller(body, "")).routes] == [
        ("GET", "/"), ("POST", "/"), ("PUT", "/")]


def test_prefixes_come_from_value_path_or_an_array_and_join_with_one_slash(exact):
    body = '  @GetMapping("x/y") void a() {}\n  @GetMapping("/z/") void b() {}\n'
    for head in ('@RequestMapping("/api/")', '@RequestMapping(value = "api")', '@RequestMapping(path = "/api")',
                 '@RequestMapping(path = {"/api"})'):
        assert [r.path for r in _http(exact, _controller(body, head)).routes] == ["/api/x/y", "/api/z"]
    f = _http(exact, _controller('  @GetMapping("x/y") void a() {}', '@RequestMapping({"/p", "q"})'))
    assert [r.path for r in f.routes] == ["/p/x/y", "/q/x/y"]


def test_a_request_mapping_method_that_is_not_request_method_x_is_counted(exact):
    body = ('  @RequestMapping(path = "/a/b", method = GET) void a() {}\n'
            '  @RequestMapping(path = "/c/d", method = Verbs.GET) void b() {}\n'
            '  @RequestMapping(path = "/e/f", method = RequestMethod.FROB) void c() {}\n'
            '  @RequestMapping(path = "/g/h", method = {RequestMethod.GET, VERB}) void d() {}\n')
    f = _http(exact, _controller(body, ""))
    assert [(r.method, r.path) for r in f.routes] == [("GET", "/g/h")]
    assert f.notes == ("routes_skipped: 4",)


def test_unreadable_routes_are_counted(exact):
    body = ('  @GetMapping(Paths.USERS) void a() {}\n  @GetMapping(PATH) void b() {}\n'
            '  @GetMapping("a/" + PART) void c() {}\n  @GetMapping("a/**") void d() {}\n'
            '  @GetMapping("{id:\\\\d{3}}") void e() {}\n  @GetMapping("/a\\tb") void f() {}\n'
            '  @GetMapping("ok/path") void g() {}\n')
    f = _http(exact, _controller(body, ""))
    assert [(r.path, r.name) for r in f.routes] == [("/ok/path", "ItemsController.g")]
    assert f.notes == ("routes_skipped: 6",)


def test_a_text_block_is_not_a_path(exact):
    f = _http(exact, _controller('  @GetMapping("""\n    /a/b\n    """) void a() {}', ""))
    assert f.routes == () and f.notes == ("routes_skipped: 1",)


def test_an_unreadable_class_prefix_drops_each_route_with_a_count(exact):
    body = '  @GetMapping("a/b") void a() {}\n  @PostMapping("c/d") void b() {}\n'
    f = _http(exact, _controller(body, "@RequestMapping(Paths.API)"))
    assert f.routes == () and f.notes == ("routes_skipped: 2",)


def test_a_handler_name_is_qualified_by_its_type(exact):
    f = _http(exact, _controller('  @GetMapping("a/b") public int Do() { return 1; }', ""))
    assert [r.name for r in f.routes] == ["ItemsController.Do"]


def test_route_paths_are_capped_at_eight(exact):
    def facts(n: int):
        paths = ", ".join(f'"/a/p{i}"' for i in range(n))
        return _http(exact, _controller(f"  @GetMapping({{{paths}}}) int x() {{ return 1; }}", ""))
    f = facts(8)
    assert len(f.routes) == 8 and f.notes == ()
    f = facts(9)
    assert [r.path for r in f.routes] == [f"/a/p{i}" for i in range(8)] and f.notes == ("routes_skipped: 1",)


def test_class_prefixes_are_capped_at_eight(exact):
    def facts(n: int):
        head = "@RequestMapping({" + ", ".join(f'"/p{i}"' for i in range(n)) + "})"
        return _http(exact, _controller('  @GetMapping("x/y") int x() { return 1; }', head))
    f = facts(8)
    assert len(f.routes) == 8 and f.notes == ()
    f = facts(9)
    assert [r.path for r in f.routes] == [f"/p{i}/x/y" for i in range(8)] and f.notes == ("routes_skipped: 1",)


def test_a_handler_gives_at_most_sixteen_routes(exact):
    def facts(n: int):
        attrs = "".join(f'@GetMapping("/a/p{i}") ' for i in range(n))
        return _http(exact, _controller(f"  {attrs}int x() {{ return 1; }}", ""))
    f = facts(16)
    assert len(f.routes) == 16 and f.notes == ()
    f = facts(17)
    assert len(f.routes) == 16 and f.notes == ("routes_skipped: 1",)
    f = facts(30)
    assert len(f.routes) == 16 and f.notes == ("routes_skipped: 1",)


def test_prefixes_times_paths_over_sixteen_is_one_skip(exact):
    head = "@RequestMapping({" + ", ".join(f'"/p{i}"' for i in range(8)) + "})"
    f = _http(exact, _controller('  @GetMapping("a") @PostMapping("b") @PutMapping("c") int x() { return 1; }', head))
    assert len(f.routes) == 16 and f.notes == ("routes_skipped: 1",)


def test_thousands_of_stacked_annotations_are_bounded(exact):
    attrs = "".join(f'@GetMapping("a/p{n}") ' for n in range(5000))
    t0 = time.monotonic()
    f = _http(exact, _controller(f"  {attrs}int x() {{ return 1; }}", ""))
    assert time.monotonic() - t0 < LINEAR_S
    assert len(f.routes) == 16 and f.notes == ("routes_skipped: 2",)  # the annotation cut, and the handler's cap


def test_thousands_of_annotations_on_a_class_cost_one_skip_not_time(exact):
    head = "@Foo " * 5000 + '@RequestMapping("/a")'
    t0 = time.monotonic()
    f = _http(exact, _controller('  @GetMapping("x/y") int x() { return 1; }', head))
    assert time.monotonic() - t0 < LINEAR_S
    assert [r.path for r in f.routes] == ["/x/y"] and f.notes == ("routes_skipped: 1",)  # the prefix is past what is read


def test_a_plain_type_with_many_annotations_is_bounded(exact):
    head = "@Foo " * 5000
    t0 = time.monotonic()
    f = _http(exact, f'{WEB}{head}\nclass Plain {{ @GetMapping("a/b") int x() {{ return 1; }} }}\n')
    assert time.monotonic() - t0 < LINEAR_S
    assert [r.path for r in f.routes] == ["/a/b"] and f.notes == ("routes_skipped: 1",)


def test_a_huge_path_array_is_cut_fast(exact):
    paths = ", ".join(f'"/a/p{i}"' for i in range(20000))
    t0 = time.monotonic()
    f = _http(exact, _controller(f"  @GetMapping({{{paths}}}) int x() {{ return 1; }}", ""))
    assert time.monotonic() - t0 < LINEAR_S
    assert [r.path for r in f.routes] == [f"/a/p{i}" for i in range(8)] and f.notes == ("routes_skipped: 1",)


def test_a_huge_method_array_is_cut_fast(exact):
    verbs = ", ".join("RequestMethod.GET" for _ in range(20000))
    t0 = time.monotonic()
    f = _http(exact, _controller(f'  @RequestMapping(path = "/a/b", method = {{{verbs}}}) int x() {{ return 1; }}', ""))
    assert time.monotonic() - t0 < LINEAR_S
    assert [(r.method, r.path) for r in f.routes] == [("GET", "/a/b")] and f.notes == ("routes_skipped: 1",)


def test_a_huge_argument_list_on_a_mapping_is_cut_fast(exact):
    pairs = ", ".join(f'k{i} = "v"' for i in range(20000))
    t0 = time.monotonic()
    f = _http(exact, _controller(f'  @GetMapping({pairs}, path = "/a/b") int x() {{ return 1; }}', ""))
    assert time.monotonic() - t0 < LINEAR_S
    assert f.routes == () and f.notes == ("routes_skipped: 1",)  # the path is past what is read: counted, not guessed


def test_a_long_plus_chain_in_a_route_is_counted_not_walked_deep(exact):
    chain = " + ".join(['"a"'] * 5000)
    t0 = time.monotonic()
    f = _http(exact, _controller(f"  @GetMapping({chain}) int x() {{ return 1; }}", ""))
    assert time.monotonic() - t0 < LINEAR_S
    assert f.routes == () and f.notes == ("routes_skipped: 1",)


def test_the_route_concatenation_boundary_is_sixteen_operands(exact):
    def facts(n: int):
        chain = " + ".join(['"a/b"'] + ['"b"'] * (n - 1))
        return _http(exact, _controller(f"  @GetMapping({chain}) int x() {{ return 1; }}", ""))
    f = facts(16)
    assert [r.path for r in f.routes] == ["/a/b" + "b" * 15] and f.notes == ()
    over = facts(17)
    assert over.routes == () and over.notes == ("routes_skipped: 1",)


def test_a_route_is_read_in_a_file_with_a_hostile_amount_of_nesting_around_it(exact):
    deep = "(" * 3000 + '"/a/b"' + ")" * 3000
    f = _http(exact, _controller(f'  @GetMapping("/c/d") int x() {{ return {deep}; }}', ""))
    assert [r.path for r in f.routes] == ["/c/d"] and f.notes == ()


# --- declarative clients ---


def test_a_feign_client_prefix_comes_from_its_path_and_a_type_request_mapping(exact):
    src = '''import org.springframework.cloud.openfeign.FeignClient;
import org.springframework.web.bind.annotation.*;
@FeignClient(name = "n", path = "/v1")
@RequestMapping("/users")
interface UsersClient {
  @GetMapping("/{id}") User one(long id);
  @RequestMapping(value = "/x", method = {RequestMethod.PUT, RequestMethod.DELETE}) void two();
  @PostMapping void three();
  @PatchMapping(Paths.X) void four();
  void five();
}
'''
    f = _http(exact, src, "C.java")
    assert f.routes == ()
    assert [(c.method, c.path, c.how, c.line) for c in f.calls] == [
        ("GET", "/v1/users/:", "declared", 6), ("PUT", "/v1/users/x", "declared", 7),
        ("DELETE", "/v1/users/x", "declared", 7), ("POST", "/v1/users", "declared", 8)]
    assert f.notes == ("calls_skipped: 1",)


def test_a_feign_client_with_no_prefix_and_a_path_only_prefix(exact):
    src = ('import org.springframework.cloud.openfeign.FeignClient;\nimport org.springframework.web.bind.annotation.GetMapping;\n'
           '@FeignClient("users") interface A { @GetMapping("/a/b") void x(); }\n'
           '@FeignClient(name = "users", path = "/p") interface B { @GetMapping void y(); @GetMapping("q") void z(); }\n')
    f = _http(exact, src, "C.java")
    assert [(c.method, c.path) for c in f.calls] == [("GET", "/a/b"), ("GET", "/p"), ("GET", "/p/q")] and f.notes == ()


def test_an_unreadable_feign_path_drops_each_call_with_a_count(exact):
    src = ('import org.springframework.cloud.openfeign.FeignClient;\nimport org.springframework.web.bind.annotation.GetMapping;\n'
           '@FeignClient(name = "u", path = Paths.API) interface A { @GetMapping("/a/b") void x(); @GetMapping("/c/d") void y(); }\n')
    f = _http(exact, src, "C.java")
    assert f.routes == () and f.calls == () and f.notes == ("calls_skipped: 2",)


def test_a_feign_client_needs_both_imports(exact):
    mapping = "import org.springframework.web.bind.annotation.GetMapping;\n"
    feign = "import org.springframework.cloud.openfeign.FeignClient;\n"
    body = '@FeignClient(name = "u") interface A { @GetMapping("/a/b") void x(); }\n'
    f = _http(exact, feign + body, "C.java")
    assert f.routes == () and f.calls == () and f.notes == ()
    f = _http(exact, mapping + body, "C.java")  # without the Feign import the annotation is nobody's: a mapping is a route
    assert [(r.method, r.path) for r in f.routes] == [("GET", "/a/b")] and f.calls == ()


def test_a_feign_client_url_and_name_are_never_read(exact):
    src = ('import org.springframework.cloud.openfeign.FeignClient;\nimport org.springframework.web.bind.annotation.GetMapping;\n'
           '@FeignClient(url = "https://bot:s3cret@users/zzseg/yy", name = "/nnseg/mm") interface A { @GetMapping("/a/b") void x(); }\n')
    f = _http(exact, src, "C.java")
    assert [c.path for c in f.calls] == ["/a/b"]
    dump = json.dumps(gm.to_json(f))
    assert "s3cret" not in dump and "zzseg" not in dump and "nnseg" not in dump


def test_http_exchange_interfaces(exact):
    src = '''import org.springframework.web.service.annotation.*;
@HttpExchange("/v1")
interface UsersApi {
  @GetExchange("/users/{id}") User one(long id);
  @PostExchange("/users") User add();
  @PutExchange(url = "/users/{id}") void put(long id);
  @DeleteExchange(value = "/users/{id}") void del(long id);
  @PatchExchange("/users/{id}/x") void patch(long id);
  @HttpExchange(method = "HEAD", url = "/h/i") void head();
  @HttpExchange("/o/p") void any();
  @HttpExchange(method = "FROB", url = "/q/r") void frob();
  @HttpExchange(method = VERB, url = "/s/t") void verb();
  @GetExchange void bare();
  @GetExchange(Paths.X) void constant();
}
'''
    f = _http(exact, src, "C.java")
    assert f.routes == ()
    assert [(c.method, c.path, c.how, c.line) for c in f.calls] == [
        ("GET", "/v1/users/:", "declared", 4), ("POST", "/v1/users", "declared", 5), ("PUT", "/v1/users/:", "declared", 6),
        ("DELETE", "/v1/users/:", "declared", 7), ("PATCH", "/v1/users/:/x", "declared", 8), ("HEAD", "/v1/h/i", "declared", 9),
        ("ANY", "/v1/o/p", "declared", 10), ("ANY", "/v1/s/t", "declared", 12), ("GET", "/v1", "declared", 13)]
    assert f.notes == ("calls_skipped: 2",)  # a method that is no HTTP verb, and a constant path


def test_http_exchange_needs_its_import_and_gives_no_routes(exact):
    body = '@HttpExchange("/v1") interface A { @GetExchange("/a/b") void x(); }\n'
    f = _http(exact, "import org.springframework.web.bind.annotation.*;\n" + body, "C.java")
    assert f.routes == () and f.calls == () and f.notes == ()
    both = ("import org.springframework.web.service.annotation.*;\nimport org.springframework.web.bind.annotation.*;\n"
            '@HttpExchange("/v1") interface A { @GetExchange("/a/b") void x(); @GetMapping("/c/d") void y(); }\n')
    f = _http(exact, both, "C.java")
    assert f.routes == () and [(c.method, c.path) for c in f.calls] == [("GET", "/v1/a/b")]


def test_an_absolute_exchange_url_keeps_no_host(exact):
    src = ('import org.springframework.web.service.annotation.*;\n@HttpExchange("https://bot:s3cret@h:8080/v1")\n'
           'interface A { @GetExchange("/a/{id}") void x(); @GetExchange("https://other/z/y") void y(); }\n')
    f = _http(exact, src, "C.java")
    assert [c.path for c in f.calls] == ["/v1/a/:", "/z/y"]
    assert "s3cret" not in json.dumps(gm.to_json(f))


def test_an_exchange_method_in_a_type_with_no_exchange_annotation_is_a_declared_call(exact):
    src = 'import org.springframework.web.service.annotation.GetExchange;\ninterface A { @GetExchange("/a/b") void x(); }\n'
    assert [(c.method, c.path, c.how) for c in _http(exact, src, "C.java").calls] == [("GET", "/a/b", "declared")]


def test_a_declared_method_gives_at_most_sixteen_calls(exact):
    attrs = "".join(f'@GetExchange("/a/p{i}") ' for i in range(20))
    f = _http(exact, f"import org.springframework.web.service.annotation.*;\ninterface A {{ {attrs}void x(); }}\n", "C.java")
    assert len(f.calls) == 16 and f.notes == ("calls_skipped: 1",)


def test_a_controller_and_a_declared_client_in_one_file_give_both(exact):
    src = '''import org.springframework.web.bind.annotation.*;
import org.springframework.web.service.annotation.*;
@RestController class A { @GetMapping("/mix/{id}") int x() { return 1; } }
interface B { @GetExchange("/other/{id}/x") void y(); }
'''
    f = _http(exact, src, "M.java")
    assert [(r.method, r.path) for r in f.routes] == [("GET", "/mix/:")]
    assert [(c.method, c.path) for c in f.calls] == [("GET", "/other/:/x")]


# --- client calls ---

CALLS = "import org.springframework.web.client.RestTemplate;\n"
MOCK = "import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;\n"


def _calls(exact, body: str, head: str = CALLS) -> gm.Facts:
    return _http(exact, f"{head}class C {{ void m() {{\n{body}\n}} }}\n", "C.java")


@pytest.mark.parametrize("call, want", [
    ('t.getForObject("/a/b", X.class)', ("GET", "/a/b")), ('t.getForEntity("/a/b", X.class)', ("GET", "/a/b")),
    ('t.postForObject("/a/b", e, X.class)', ("POST", "/a/b")), ('t.postForEntity("/a/b", e, X.class)', ("POST", "/a/b")),
    ('t.postForLocation("/a/b", e)', ("POST", "/a/b")), ('t.put("/a/b", e)', ("PUT", "/a/b")),
    ('t.delete("/a/b")', ("DELETE", "/a/b")), ('t.patchForObject("/a/b", e, X.class)', ("PATCH", "/a/b")),
    ('t.headForHeaders("/a/b")', ("HEAD", "/a/b")), ('t.optionsForAllow("/a/b")', ("OPTIONS", "/a/b")),
    ('t.exchange("/a/b", HttpMethod.POST, e, X.class)', ("POST", "/a/b")),
    ('t.exchange("/a/b", org.springframework.http.HttpMethod.DELETE, e, X.class)', ("DELETE", "/a/b")),
    ('this.rest.getForObject("/a/b", X.class)', ("GET", "/a/b")), ('getForObject("/a/b", X.class)', ("GET", "/a/b")),
    ('t.getForObject(base + "/a/" + id, X.class)', ("GET", "/a/:")),
    ('t.getForObject("https://h:8080/a/b?k=v#f", X.class)', ("GET", "/a/b")),
    ('t.getForObject("/a/{id}/b", X.class, id)', ("GET", "/a/:/b")), ('t.getForObject("/a/" + "b", X.class)', ("GET", "/a/b")),
    ('r.get().uri("/a/b").retrieve()', ("GET", "/a/b")), ('r.post().uri("/a/b", id).retrieve()', ("POST", "/a/b")),
    ('r.put().uri("/a/b")', ("PUT", "/a/b")), ('r.delete().uri("/a/b")', ("DELETE", "/a/b")),
    ('r.patch().uri("/a/b")', ("PATCH", "/a/b")), ('r.head().uri("/a/b")', ("HEAD", "/a/b")),
    ('r.options().uri("/a/b")', ("OPTIONS", "/a/b")),
    ('r.method(HttpMethod.PUT).uri("/a/b")', ("PUT", "/a/b")), ('r.method(HttpMethod.TRACE).uri("/a/" + id)', ("TRACE", "/a/:")),
    ('mvc.perform(get("/a/b"))', ("GET", "/a/b")), ('mvc.perform(post("/a/b").content(x))', ("POST", "/a/b")),
    ('mvc.perform(put("/a/b"))', ("PUT", "/a/b")), ('mvc.perform(delete("/a/b"))', ("DELETE", "/a/b")),
    ('mvc.perform(patch("/a/b"))', ("PATCH", "/a/b")), ('mvc.perform(head("/a/b"))', ("HEAD", "/a/b")),
    ('mvc.perform(options("/a/b"))', ("OPTIONS", "/a/b")),
    ('mvc.perform(MockMvcRequestBuilders.get("/a/b"))', ("GET", "/a/b")),
    ('mvc.perform(get("/a/" + id + "/b"))', ("GET", "/a/:/b")),
    ('t.getForObject(url, X.class)', "silent"), ('t.getForObject(obj.url, X.class)', "silent"),
    ('t.getForObject(build(), X.class)', "silent"), ('t.getForObject(("/a/b"), X.class)', "silent"),
    ('t.getForObject()', "silent"), ('t.exchange(url, HttpMethod.GET, e, X.class)', "silent"),
    ('t.exchange("/a/b", method, e, X.class)', "silent"), ('t.exchange(request, X.class)', "silent"),
    ('t.exchange("/a/b")', "silent"),
    ('r.get().uri(u -> u.path("/a/b").build())', "silent"), ('r.get().uri(url)', "silent"), ('r.get().uri()', "silent"),
    ('r.get().header("x", "y").uri("/a/b")', "silent"), ('r.method(verb).uri("/a/b")', "silent"),
    ('r.uri("/a/b")', "silent"), ('r.get("/a/b")', "silent"), ('t.get("/a/b")', "silent"), ('mvc.perform(get(url))', "silent"),
    ('t.getFor("/a/b")', "silent"), ('t.put()', "silent"),
    ('t.getForObject(base + id, X.class)', None), ('t.getForObject("", X.class)', None),
    ('t.getForObject(base + "?q=1", X.class)', None),
    ('r.method(HttpMethod.CONNECT).uri("/a/b")', None), ('t.exchange("/a/b", HttpMethod.CONNECT, e, X.class)', None),
])
def test_client_call_forms(exact, call, want):
    f = _calls(exact, f"  {call};", CALLS + MOCK)
    if want == "silent":
        assert f.calls == () and f.notes == ()
    elif want is None:
        assert f.calls == () and f.notes == ("calls_skipped: 1",)
    else:
        assert [(c.method, c.path, c.how, c.line) for c in f.calls] == [(*want, "client", 4)] and f.notes == ()


@pytest.mark.parametrize("imp, on", [
    ("import org.springframework.web.client.RestTemplate;", True),
    ("import org.springframework.web.client.*;", True),
    ("import org.springframework.web.reactive.function.client.WebClient;", True),
    ("import org.springframework.test.web.servlet.request.MockMvcRequestBuilders;", True),
    ("import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;", True),
    ("import org.springframework.web.clientx.RestTemplate;", False),
    ("import org.springframework.web.reactive.function.*;", False),
    ("import org.springframework.test.web.servlet.*;", False),
    ("import org.other.web.client.RestTemplate;", False),
    ("import org.springframework.web.bind.annotation.*;", False),
    ("", False),
])
def test_the_call_gate_is_the_package(exact, imp, on):
    f = _http(exact, f'{imp}\nclass C {{ void m() {{ t.getForObject("/a/b", X.class); }} }}\n', "C.java")
    assert [c.path for c in f.calls] == (["/a/b"] if on else []) and f.notes == ()


def test_a_call_inside_a_handler_gives_a_route_and_a_call(exact):
    src = f'{WEB}{CALLS}@RestController class A {{ @GetMapping("/a/b") int x() {{ t.getForObject("/c/d", X.class); return 1; }} }}\n'
    f = _http(exact, src)
    assert [r.path for r in f.routes] == ["/a/b"] and [c.path for c in f.calls] == ["/c/d"]


def test_a_chain_call_is_at_the_line_of_its_uri_call(exact):
    f = _calls(exact, '  r\n    .post()\n    .uri("/a/b")\n    .retrieve();')
    assert [(c.method, c.line) for c in f.calls] == [("POST", 5)]


def test_a_client_call_keeps_no_host_and_no_token(exact):
    f = _calls(exact, '  t.getForObject("https://bot:s3cret@h:8080/v1/x?key=abc", X.class);\n'
                      '  t.getForObject("https://h/services/T0123/B0456/XyZ8aBc9dEf0gHi1jKl2", X.class);')
    assert [c.path for c in f.calls] == ["/v1/x", "/services/T0123/B0456/:"]
    assert "s3cret" not in json.dumps(gm.to_json(f))


def test_the_call_concatenation_boundary_is_sixteen_operands(exact):
    def facts(n: int):
        chain = " + ".join(['"/a/b"'] + ['"b"'] * (n - 1))
        return _calls(exact, f"  t.getForObject({chain}, X.class);")
    f = facts(16)
    assert [c.path for c in f.calls] == ["/a/b" + "b" * 15] and f.notes == ()
    over = facts(17)
    assert over.calls == () and over.notes == ("calls_skipped: 1",)


def test_a_long_call_chain_is_skipped_not_walked_deep(exact):
    chain = " + ".join(['"/a"'] * 5000)
    t0 = time.monotonic()
    f = _calls(exact, f"  t.getForObject({chain}, X.class);")
    assert time.monotonic() - t0 < LINEAR_S
    assert f.calls == () and f.notes == ("calls_skipped: 1",)


def test_a_huge_argument_list_on_a_call_is_read_boundedly(exact):
    args = ", ".join(["x"] * 20000)
    t0 = time.monotonic()
    f = _calls(exact, f'  t.postForObject("/a/b", {args});')
    assert time.monotonic() - t0 < LINEAR_S
    assert [(c.method, c.path) for c in f.calls] == [("POST", "/a/b")]


def test_hostile_nesting_around_calls_is_linear_and_still_found(exact):
    deep = "t.getForObject(" + "(" * 3000 + '"/a/b"' + ")" * 3000 + ');\nt.getForObject("/c/d");\n'
    t0 = time.monotonic()
    f = _calls(exact, deep)
    assert time.monotonic() - t0 < LINEAR_S
    assert [c.path for c in f.calls] == ["/c/d"] and f.notes == ()  # a parenthesised path is no path expression


def test_a_deep_uri_chain_is_read(exact):
    chain = "r.get()" + ".header(h)" * 3000 + '.uri("/a/b");\nr.get().uri("/c/d");'
    t0 = time.monotonic()
    f = _calls(exact, chain)
    assert time.monotonic() - t0 < LINEAR_S
    assert [c.path for c in f.calls] == ["/c/d"] and f.notes == ()


def test_a_file_of_many_calls_is_cut_at_the_cap(exact):
    body = "".join(f't.getForObject("/a/p{n}", X.class);\n' for n in range(gm.MAX_CALLS + 1))
    t0 = time.monotonic()
    f = _calls(exact, body)
    assert time.monotonic() - t0 < 5 * LINEAR_S
    assert len(f.calls) == gm.MAX_CALLS and f.notes == ("calls_cut: 1",)


def test_annotations_stay_out_of_definitions_and_references(exact):
    f = _http(exact, SPRING)
    assert [d.name for d in f.defs] == [
        "UsersController", "UsersController.one", "UsersController.two", "UsersController.any", "UsersController.constant"]
    assert all("@" not in d.signature and "Mapping" not in d.signature for d in f.defs)


def test_without_tree_sitter_there_are_no_routes_and_no_calls():
    f = graph_syntax.extract("U.java", SPRING.encode(), "java")
    assert f.notes == ("no_grammar",) and f.routes == () and f.calls == ()


def test_the_java_http_reader_imports_only_the_standard_library_and_the_graph_vocabulary():
    import agentflow.graph_http_java as hj

    with open(hj.__file__, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    assert not any("yaml" in line or "tree_sitter" in line for line in lines)
    engine = [line for line in lines if line.startswith(("from agentflow", "import agentflow"))]
    assert engine[0] == "from agentflow.graph_http import ("
    assert engine[1].startswith("from agentflow.graph_model import ") and len(engine) == 2
    with open(graph_syntax.__file__.replace("graph_syntax.py", "graph_syntax_java.py"), encoding="utf-8") as fh:
        assert "from agentflow.graph_http_java import read as read_http" in fh.read().splitlines()
