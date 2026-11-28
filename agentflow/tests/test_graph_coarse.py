"""graph_coarse: definitions by line pattern for any source language, and imports for the tree-sitter ones."""

from __future__ import annotations

import time

import pytest

from agentflow.graph_coarse import LINE_MAX, VERSION, extract
from agentflow.graph_model import COARSE_ONLY, COARSE_VERSION, SYNTAX_LANGS, check_facts, to_json

GO = (b'package billing\n\nimport (\n\t"fmt"\n\tm "example.com/acme/money"\n)\n\nfunc Charge(a int) error {\n\treturn nil\n}\n'
      b'func (s *Service) Refund() {}\ntype Service struct{}\nconst Limit = 5\n')

JAVA = (b"package a.b;\n\nimport a.c.D;\nimport static a.c.E.f;\nimport a.d.*;\nimport static a.c.E.*;\n\n"
        b"public class X {\n  public void m() {\n    return foo(1);\n  }\n  public static final int MAX = 5;\n"
        b"  private int helper(int a) { return a; }\n  public X() {}\n}\n")

CSHARP = (b"namespace A.B;\n\nusing A.C;\nglobal using A.E;\nusing X = A.C.D;\nusing static A.C.F;\n\n"
          b"public class C\n{\n    public void M()\n    {\n        Foo(1);\n    }\n    public const int Max = 5;\n"
          b"    internal int Hidden(int a) => a;\n}\n")

TS = (b'import d, {a as b, c} from "./m";\nimport * as ns from "lib";\nimport "side";\nexport * from "./re";\n'
      b'import {\n  one,\n  two as t,\n} from "./multi";\nconst fs = require("fs");\n'
      b'export function run(a: number) {}\nclass Local {}\nexport const LIMIT = 5;\nexport const go = (x) => x;\n')


def _check(f, lang: str, data: bytes) -> None:
    assert check_facts(to_json(f), lang, data.count(b"\n") + 1) == f


def test_version_and_line_max():
    assert VERSION == COARSE_VERSION and LINE_MAX == 1_000


def test_go_coarse():
    f = extract("billing/charge.go", GO, "go")
    assert f.package == "billing" and f.lang == "go"
    assert [(d.name, d.kind, d.exported, d.signature) for d in f.defs] == [
        ("Charge", "function", True, ""), ("Service.Refund", "method", True, ""), ("Service", "class", True, ""),
        ("Limit", "constant", True, "")]
    assert [(i.module, i.name, i.alias) for i in f.imports] == [("fmt", "", ""), ("example.com/acme/money", "", "m")]
    assert all(d.end == d.line and d.doc == "" for d in f.defs)
    _check(f, "go", GO)


def test_go_import_forms_and_groups():
    data = (b'package p\nimport "a/b"\nimport z "c/d"\nimport . "e/f"\nimport _ "g/h"\nimport (\n\t// c\n\t. "i/j"\n\t_ "k/l"\n)\n'
            b'const (\n\tA = iota\n\tB\n)\nvar (\n\tx = 1\n\tY = 2\n)\nvar V = 1\ntype (\n\tT1 int\n)\nfunc (Svc) Run() {}\nfunc (r *Repo[K]) Get() {}\n'
            b'func lower() {}\nfunc (s *hidden) Pub() {}\n')
    f = extract("p.go", data, "go")
    assert [(i.module, i.name, i.alias, i.level) for i in f.imports] == [
        ("a/b", "", "", 0), ("c/d", "", "z", 0), ("e/f", "*", "", 0), ("g/h", "", "_", 0), ("i/j", "*", "", 0), ("k/l", "", "_", 0)]
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [
        ("A", "constant", True), ("B", "constant", True), ("x", "constant", False), ("Y", "constant", True),
        ("V", "constant", True), ("T1", "class", True), ("Svc.Run", "method", True), ("Repo.Get", "method", True),
        ("lower", "function", False), ("hidden.Pub", "method", False)]
    _check(f, "go", data)


def test_java_coarse():
    f = extract("a/b/X.java", JAVA, "java")
    assert f.package == "a.b"
    assert [(i.module, i.name, i.alias, i.level) for i in f.imports] == [
        ("a.c", "D", "D", 0), ("a.c.E", "f", "f", 1), ("a.d", "*", "", 0), ("a.c.E", "*", "", 1)]
    assert [(d.name, d.kind, d.exported, d.line) for d in f.defs] == [
        ("X", "class", True, 8), ("X.m", "method", True, 9), ("X.MAX", "constant", True, 12), ("X.helper", "method", False, 13)]
    assert all(d.signature == "" and d.doc == "" and d.end == d.line for d in f.defs)
    _check(f, "java", JAVA)


def test_csharp_coarse():
    f = extract("A/B/C.cs", CSHARP, "csharp")
    assert f.package == "A.B"
    assert [(i.module, i.name, i.alias, i.level) for i in f.imports] == [
        ("A.C", "*", "", 0), ("A.E", "*", "", 0), ("A.C", "D", "X", 0), ("A.C.F", "*", "", 1)]
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [
        ("C", "class", True), ("C.M", "method", True), ("C.Max", "constant", True), ("C.Hidden", "method", False)]
    _check(f, "csharp", CSHARP)


def test_csharp_block_namespace_and_nested_types():
    data = (b"namespace A.B {\n    using A.C;\n    public interface IFoo\n    {\n        void Run();\n    }\n"
            b"    internal class Outer\n    {\n        public class Inner\n        {\n            public int Go() { return 1; }\n        }\n"
            b"        public Outer() {}\n        static readonly int Big = 3;\n    }\n}\n")
    f = extract("x.cs", data, "csharp")
    assert f.package == "A.B"
    assert [(i.module, i.name) for i in f.imports] == [("A.C", "*")]
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [
        ("IFoo", "class", True), ("IFoo.Run", "method", True), ("Outer", "class", False), ("Outer.Inner", "class", False),
        ("Outer.Inner.Go", "method", False), ("Outer.Big", "constant", False)]
    _check(f, "csharp", data)


def test_java_nested_and_interface_members():
    data = (b"public interface I {\n  void run();\n  class Nested {\n    protected void x() {}\n  }\n}\n"
            b"enum E { A }\n@interface Ann {}\nrecord R(int a) {}\n")
    f = extract("I.java", data, "java")
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [
        ("I", "class", True), ("I.run", "method", True), ("I.Nested", "class", True), ("I.Nested.x", "method", True),
        ("E", "class", False), ("Ann", "class", False), ("R", "class", False)]
    assert f.package == ""
    _check(f, "java", data)


def test_typescript_coarse():
    f = extract("src/a.ts", TS, "typescript")
    assert [(i.module, i.name, i.alias, i.level, i.line) for i in f.imports] == [
        ("./m", "default", "d", 0, 1), ("./m", "a", "b", 0, 1), ("./m", "c", "c", 0, 1),
        ("lib", "*", "ns", 0, 2), ("side", "", "", 0, 3), ("./re", "*", "", 0, 4),
        ("./multi", "one", "one", 0, 5), ("./multi", "two", "t", 0, 5), ("fs", "default", "fs", 0, 9)]
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [
        ("run", "function", True), ("Local", "class", False), ("LIMIT", "constant", True), ("go", "function", True)]
    _check(f, "typescript", TS)


@pytest.mark.parametrize("lang", ["typescript", "tsx", "javascript"])
def test_js_family_declarations(lang):
    data = (b'export default class Foo {}\nexport interface Props {}\nexport type Id = string;\nexport enum Color { Red }\n'
            b'export default async function* gen() {}\nconst X = 1;\nlet y = 2;\nlet fn = function () {};\n'
            b'export { a as b } from "./other";\nexport * as ns from "./ns";\nimport x = require("./x");\n'
            b'const { p, q: r } = require("./pq");\nrequire("./bare");\nexport const answer = "from";\n')
    f = extract("a", data, lang)
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [
        ("Foo", "class", True), ("Props", "class", True), ("Id", "class", True), ("Color", "class", True),
        ("gen", "function", True), ("X", "constant", False), ("fn", "function", False), ("answer", "constant", True)]
    assert [(i.module, i.name, i.alias) for i in f.imports] == [
        ("./other", "a", "b"), ("./ns", "*", "ns"), ("./x", "default", "x"), ("./pq", "p", "p"), ("./pq", "q", "r"),
        ("./bare", "", "")]
    _check(f, lang, data)


def test_rust_gives_definitions_only():
    f = extract("src2/lib.rs", b"use crate::x;\npub fn run() {}\nstruct Inner;\n", "rust")
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [("run", "function", True), ("Inner", "class", False)]
    assert f.imports == () and f.refs == ()


def test_rust_more_forms():
    data = (b"pub(crate) async fn go() {}\nimpl<T> Inner<T> {\n    pub fn m(&self) {}\n}\nimpl Show for Outer {}\n"
            b"pub enum E {}\npub trait Tr {}\npub struct S;\n")
    f = extract("a.rs", data, "rust")
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [
        ("go", "function", True), ("Inner", "class", False), ("Outer", "class", False), ("E", "class", True),
        ("Tr", "class", True), ("S", "class", True)]


@pytest.mark.parametrize(("lang", "src", "want"), [
    ("kotlin", b"package x\nimport y.Z\nclass A\nopen class B\nobject O\ninterface I\npublic fun top() {}\nfun String.ext() {}\n"
               b"data class D(val a: Int)\n    fun nested() {}\n",
     [("A", "class", False), ("B", "class", False), ("O", "class", False), ("I", "class", False), ("top", "function", True),
      ("ext", "function", False), ("D", "class", False)]),
    ("ruby", b"require 'x'\nclass Foo < Bar\n  def inner; end\nend\nmodule M::N\nend\ndef top(a)\nend\ndef self.cls\nend\n",
     [("Foo", "class", False), ("M.N", "class", False), ("top", "function", False), ("cls", "function", False)]),
    ("php", b"<?php\nnamespace X;\nuse Y\\Z;\nabstract class A {}\ninterface I {}\ntrait T {}\nfunction f($a) {}\n    function g() {}\n",
     [("A", "class", False), ("I", "class", False), ("T", "class", False), ("f", "function", False)]),
    ("swift", b"import Foundation\npublic struct S {}\nclass C {}\nenum E {}\nprotocol P {}\n@objc public final class Q {}\nfunc f() {}\n",
     [("S", "class", True), ("C", "class", False), ("E", "class", False), ("P", "class", False), ("Q", "class", True),
      ("f", "function", False)]),
    ("scala", b"package x\nimport a.b\nclass A\ncase class B(x: Int)\nobject O\ntrait T\ndef f = 1\nsealed trait S\n",
     [("A", "class", False), ("B", "class", False), ("O", "class", False), ("T", "class", False), ("f", "function", False),
      ("S", "class", False)]),
    ("c", b"#include <a.h>\nstruct node { int a; };\nint add(int a, int b) {\n  return a + b;\n}\nstatic char *name(void)\n{\n"
          b"int proto(int);\nif (x) {\nenum color { RED };\ntypedef struct pt { int x; } pt_t;\n",
     [("node", "class", False), ("add", "function", False), ("name", "function", False), ("color", "class", False),
      ("pt", "class", False)]),
    ("cpp", b"namespace n {}\nclass Widget : public Base {\n};\nenum class Mode { A };\nvoid Widget::draw(int x) {\n}\n"
            b"std::string make(int a) {\n}\nvoid f(int);\n",
     [("Widget", "class", False), ("Mode", "class", False), ("Widget.draw", "function", False), ("make", "function", False)]),
])
def test_coarse_only_languages(lang, src, want):
    f = extract("f", src, lang)
    assert [(d.name, d.kind, d.exported) for d in f.defs] == want
    assert f.imports == () and f.refs == () and f.package == ""
    assert all(d.signature == "" and d.doc == "" and d.end == d.line for d in f.defs)
    _check(f, lang, src)


@pytest.mark.parametrize("lang", [*SYNTAX_LANGS, *COARSE_ONLY])
def test_a_hostile_file_costs_linear_time_and_passes_the_check(lang):
    data = (b"class " + b"A" * 2_000 + b"(" * 5_000 + b"\n") * 100
    started = time.monotonic()
    f = extract("x", data, lang)
    assert time.monotonic() - started < 1.0
    assert check_facts(to_json(f), lang, data.count(b"\n") + 1) == f


@pytest.mark.parametrize("lang", [*SYNTAX_LANGS, *COARSE_ONLY])
@pytest.mark.parametrize("line", [
    b"import " + b" " * 5_000 + b"{" + b"a," * 3_000,
    b"export " + b"export " * 1_000,
    b"public " * 2_000 + b"class X",
    b"@a" * 3_000 + b" public void m()",
    b"\t" * 5_000 + b"func f(" + b"(" * 3_000,
    b"using " + b"a." * 3_000,
    b"[" * 4_000 + b"]" * 4_000 + b" class X",
    b"func (" + b" " * 5_000 + b"x) y",
    b"const " + b"a" * 4_000 + b" = require(" + b'"' * 100,
    b"fn" + b" " * 5_000 + b"x" + b"<" * 3_000,
])
def test_hostile_shapes_stay_fast_and_checked(lang, line):
    data = (line + b"\n") * 512
    started = time.monotonic()
    f = extract("x", data, lang)
    assert time.monotonic() - started < 1.0
    assert check_facts(to_json(f), lang, data.count(b"\n") + 1) == f


def test_a_512_kb_hostile_single_line_is_cut():
    data = b"class " + b"A" * 524_288
    started = time.monotonic()
    f = extract("x", data, "java")
    assert time.monotonic() - started < 1.0
    assert f.defs == () and any("definitions" in n for n in f.notes)


def test_non_utf8_is_one_note():
    f = extract("a.go", b"package x\n\xff\xfe func F() {}\n", "go")
    assert f.defs == () and f.imports == () and f.package == "" and len(f.notes) == 1
    assert f.lang == "go"


def test_a_name_outside_the_name_set_is_dropped_with_a_note():
    data = "package p\nfunc Ok() {}\nfunc Café() {}\nfunc " + "A" * 300 + "() {}\n"
    f = extract("a.go", data.encode(), "go")
    assert [d.name for d in f.defs] == ["Ok"]
    assert len(f.notes) == 1 and "dropped 2 definitions" in f.notes[0]
    _check(f, "go", data.encode())


def test_an_import_outside_the_module_set_is_dropped_with_a_note():
    data = b'package p\nimport "a b/c"\nimport "ok/path"\nimport "../up"\n'
    f = extract("a.go", data, "go")
    assert [i.module for i in f.imports] == ["ok/path"]
    assert any("dropped 2 imports" in n for n in f.notes)
    _check(f, "go", data)


def test_duplicate_names_keep_the_first_line():
    f = extract("a.rb", b"def f\nend\ndef f\nend\n", "ruby")
    assert [(d.name, d.line) for d in f.defs] == [("f", 1)]


def test_the_definition_cap_is_noted():
    data = b"".join(b"def f%d\nend\n" % n for n in range(5_100))
    f = extract("a.rb", data, "ruby")
    assert len(f.defs) == 5_000 and any("cut definitions" in n for n in f.notes)
    _check(f, "ruby", data)


def test_crlf_and_bom_and_blank_input():
    f = extract("a.go", b"\xef\xbb\xbfpackage p\r\nimport \"a/b\"\r\nfunc F() {}\r\n", "go")
    assert f.package == "p" and [i.module for i in f.imports] == ["a/b"] and [d.name for d in f.defs] == ["F"]
    assert extract("a.go", b"", "go").defs == ()


def test_an_unknown_language_is_a_note_not_an_error():
    f = extract("a.zz", b"class X\n", "cobol")
    assert f.defs == () and len(f.notes) == 1


def test_a_second_namespace_does_not_replace_the_package():
    f = extract("x.cs", b"namespace A;\nnamespace B {\n}\n", "csharp")
    assert f.package == "A"


def test_a_file_with_no_package_has_an_empty_one():
    f = extract("x.java", b"class X {}\n", "java")
    assert f.package == "" and [d.name for d in f.defs] == ["X"]


@pytest.mark.parametrize("lang", ["c", "cpp"])
def test_c_type_uses_and_forward_declarations_are_not_definitions(lang):
    data = (b"struct stat st;\nstruct foo;\nenum color c;\nclass Widget;\nclass Widget {\n};\n"
            b"struct P { int x; };\nunion U { int a; };\n")
    f = extract("a.h", data, lang)
    assert [(d.name, d.kind, d.line) for d in f.defs] == [("Widget", "class", 5), ("P", "class", 7), ("U", "class", 8)]
    _check(f, lang, data)


def test_a_java_constructor_fixes_the_member_indent():
    data = (b"public class X {\n  public X() {\n    new Thread(r).start();\n    assert check(a);\n    Thread t = make(1);\n  }\n"
            b"  public void run() {\n  }\n}\n")
    f = extract("X.java", data, "java")
    assert [(d.name, d.kind) for d in f.defs] == [("X", "class"), ("X.run", "method")]
    _check(f, "java", data)


def test_a_csharp_constructor_fixes_the_member_indent():
    data = (b"namespace N;\npublic class Svc\n{\n    public Svc()\n    {\n        new Thread(Run).Start();\n"
            b"        void Local() {}\n        Task<int> Inner(int a) { return 1; }\n    }\n    public void Run()\n    {\n    }\n}\n")
    f = extract("Svc.cs", data, "csharp")
    assert [(d.name, d.kind) for d in f.defs] == [("Svc", "class"), ("Svc.Run", "method")]
    _check(f, "csharp", data)


@pytest.mark.parametrize("lang", ["java", "csharp"])
def test_a_pyramid_of_nested_types_keeps_its_qualified_names_small(lang):
    import tracemalloc

    data = "\n".join(" " * i + "class " + "A" * (994 - i) for i in range(995)).encode()
    tracemalloc.start()
    started = time.monotonic()
    try:
        f = extract("x", data, lang)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert time.monotonic() - started < 1.0
    assert peak < 50_000_000, peak
    assert check_facts(to_json(f), lang, data.count(b"\n") + 1) == f
