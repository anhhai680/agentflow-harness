"""graph_syntax_java: Java facts from tree-sitter, in the locked worker and never in the engine."""

from __future__ import annotations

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
    assert exact.languages["java"] == "1+0.23.5"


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
