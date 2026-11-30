"""graph_syntax_go: Go facts from tree-sitter, in the locked worker and never in the engine."""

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


GO = b'''package billing

import (
\t"fmt"
\tm "example.com/acme/money"
\t. "example.com/acme/checks"
\t_ "example.com/acme/drivers"
)

// Charge bills a customer.
//go:noinline
func Charge(id string, amount m.Amount) error {
\tRequire(id != "")
\treturn fmt.Errorf("%v", m.Parse(id))
}

type Service struct{ ledger Ledger }

func (s *Service) Refund() {}
func (s Service) audit() {}

const Limit = 5
var defaultRate = m.Rate{}
'''


def test_go(exact):
    f = exact.parse("billing/charge.go", "go", GO)
    assert f.package == "billing"
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [
        ("Charge", "function", True), ("Service", "class", True), ("Service.Refund", "method", True),
        ("Service.audit", "method", False), ("Limit", "constant", True), ("defaultRate", "constant", False)]
    assert f.defs[0].doc == "Charge bills a customer." and f.defs[4].signature == ""
    assert [(i.module, i.name, i.alias) for i in f.imports] == [
        ("fmt", "", ""), ("example.com/acme/money", "", "m"), ("example.com/acme/checks", "*", ""), ("example.com/acme/drivers", "", "_")]
    assert {(r.name, r.scope) for r in f.refs} >= {
        ("m.Parse", "Charge"), ("m.Amount", "Charge"), ("Require", "Charge"), ("fmt.Errorf", "Charge"), ("Ledger", "Service")}
    assert exact.languages["go"] == "2+0.25.0"


def test_go_lines_signatures_and_notes(exact):
    f = exact.parse("billing/charge.go", "go", GO)
    by = {d.name: d for d in f.defs}
    assert (by["Charge"].line, by["Charge"].end) == (12, 15)
    assert by["Charge"].signature == "func Charge(id string, amount m.Amount) error"
    assert by["Service"].signature == "type Service struct"
    assert by["Service.Refund"].signature == "func (s *Service) Refund()"
    assert (by["Limit"].line, by["Limit"].end) == (22, 22) and by["defaultRate"].signature == ""
    assert [i.line for i in f.imports] == [4, 5, 6, 7] and f.notes == ()


def test_a_generic_receiver_is_its_type_and_a_method_of_an_unexported_type_is_not_exported(exact):
    src = b'''package p
type Set[K comparable] struct{}
type secret struct{}
func (s *Set[K]) Add(k K) {}
func (s Set[K, V]) Both() {}
func (secret) Public() {}
func (s (*secret)) Wrapped() {}
func (s *Set[K]) lower() {}
func Map[T any](x T) []T { return nil }
'''
    f = exact.parse("p/set.go", "go", src)
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [
        ("Set", "class", True), ("secret", "class", False), ("Set.Add", "method", True), ("Set.Both", "method", True),
        ("secret.Public", "method", False), ("secret.Wrapped", "method", False), ("Set.lower", "method", False),
        ("Map", "function", True)]
    assert {d.name: d.signature for d in f.defs}["Set"] == "type Set[K comparable] struct"


GROUPED = b'''package p

type (
\t// Alias names B.
\tA = B
\t// Shape is a thing.
\tShape interface{ Area() Num }
\tG[K comparable] struct{ k K }
\tn int
)

type Handler func(Request) Response

const (
\t// First is one.
\tFirst, second = 1, 2
\tThird int = 3
)

var (
\tA1, B1 = 1, "zqxcanary7731"
\t_      = 2
)
var _ Shape = (*Impl)(nil)
'''


def test_grouped_declarations(exact):
    f = exact.parse("p/g.go", "go", GROUPED)
    assert [(d.name, d.kind, d.exported, d.doc) for d in f.defs] == [
        ("A", "class", True, "Alias names B."), ("Shape", "class", True, "Shape is a thing."), ("G", "class", True, ""),
        ("n", "class", False, ""), ("Handler", "class", True, ""),
        ("First", "constant", True, "First is one."), ("second", "constant", False, "First is one."),
        ("Third", "constant", True, ""), ("A1", "constant", True, ""), ("B1", "constant", True, "")]
    by = {d.name: d for d in f.defs}
    assert by["A"].signature == "type A = B" and by["Shape"].signature == "type Shape interface"
    assert by["G"].signature == "type G[K comparable] struct" and by["Handler"].signature == "type Handler func(Request) Response"
    assert all(by[n].signature == "" for n in ("First", "second", "Third", "A1", "B1"))
    assert (by["Shape"].line, by["Shape"].end) == (7, 7) and (by["First"].line, by["First"].end) == (16, 16)
    assert "zqxcanary7731" not in repr(f)  # a constant's value never reaches the store


def test_the_doc_is_the_first_line_comment_directly_above(exact):
    src = b'''package p

// Lone is documented.
func Lone() {}

// Gap is not.

func Gap() {}

//go:generate stringer -type=T
func OnlyDirective() {}

// Multi starts here.
// More text.
//nolint:funlen
func Multi() {}

/* Block is not a line comment. */
func Block() {}

var Last = 1 // trailing remark
func AfterTrailing() {}

// Doc of Real.
func Real() {} // trailing too
func Next() {}

//Spaceless works too.
func Spaceless() {}

//nolint:all
// Directive first then text.
func DirFirst() {}
'''
    f = exact.parse("p/d.go", "go", src)
    assert [(d.name, d.doc) for d in f.defs] == [
        ("Lone", "Lone is documented."), ("Gap", ""), ("OnlyDirective", ""), ("Multi", "Multi starts here."),
        ("Block", ""), ("Last", ""), ("AfterTrailing", ""), ("Real", "Doc of Real."), ("Next", ""),
        ("Spaceless", "Spaceless works too."), ("DirFirst", "Directive first then text.")]


def test_a_trailing_comment_in_a_group_is_not_the_next_specs_doc(exact):
    src = b"package p\nconst (\n\tA = 1 // about A\n\tB = 2\n\t// Doc of C.\n\tC = 3\n)\nconst ( // open\n\tD = 4\n)\n"
    assert [(d.name, d.doc) for d in exact.parse("p/t.go", "go", src).defs] == [
        ("A", ""), ("B", ""), ("C", "Doc of C."), ("D", "")]


def test_blank_names_are_not_definitions_and_repeated_init_keeps_the_first(exact):
    src = b"package p\nvar _ I = (*T)(nil)\nfunc init() {}\nfunc init() {}\nvar x, _ = 1, 2\n"
    f = exact.parse("p/i.go", "go", src)
    assert [(d.name, d.line) for d in f.defs] == [("init", 3), ("x", 5)]


def test_imports_and_their_bindings(exact):
    src = b'''package p
import "os"
import z "example.com/a/b"
import "example.com/c/d/v2"
import (
\t. "example.com/e"
\t_ "example.com/f"
\t"example.com/go-thing"
)
func F() {
\tos.Exit(1)
\tz.Do()
\td.Run()
\tc := w.Run()
\tgo_thing.Run()
\tb.Nope()
\tNameFromDot()
}
'''
    f = exact.parse("p/i.go", "go", src)
    assert [(i.module, i.name, i.alias, i.level, i.line) for i in f.imports] == [
        ("os", "", "", 0, 2), ("example.com/a/b", "", "z", 0, 3), ("example.com/c/d/v2", "", "", 0, 4),
        ("example.com/e", "*", "", 0, 6), ("example.com/f", "", "_", 0, 7), ("example.com/go-thing", "", "", 0, 8)]
    refs = {r.name for r in f.refs}
    assert refs == {"os.Exit", "z.Do", "d.Run", "NameFromDot"}  # `b` is not bound (z is), `w` is no import


def test_references_are_calls_literals_type_uses_and_import_chains(exact):
    src = b'''package p
import m "x/money"
type S struct {
\tembedded Emb
\tptr      *Ptr
\tmany     []Item
\tby       map[Key]Val
\tfn       func(In) Out
\tq        m.Qual
}
func F[T any](a T, b Other) (R, error) {
\tvar v Var
\tx := Lit{A: 1}
\tg := Gen[int]{}
\tk := Conv(1)
\ty := GenericFn[int](2)
\tm.Rate.Add(1)
\tm.New().Do()
\tobj.Method()
\tobj.field.Deeper()
\tfunc() { Inner() }()
\treturn nil, nil
}
'''
    f = exact.parse("p/r.go", "go", src)
    got = {(r.name, r.scope) for r in f.refs}
    assert got >= {("Emb", "S"), ("Ptr", "S"), ("Item", "S"), ("Key", "S"), ("Val", "S"), ("In", "S"), ("Out", "S"),
                   ("m.Qual", "S"), ("Other", "F"), ("R", "F"), ("Var", "F"), ("Lit", "F"), ("Gen", "F"),
                   ("Conv", "F"), ("GenericFn", "F"), ("m.Rate.Add", "F"), ("m.New", "F"), ("Inner", "F")}
    names = {r.name for r in f.refs}
    # no predeclared noise, no type parameter, no local object chain, and every record is once per (name, scope)
    assert not names & {"string", "int", "error", "any", "nil", "true", "T", "obj", "obj.Method", "obj.field.Deeper"}
    assert len(f.refs) == len({(r.name, r.scope) for r in f.refs})
    assert {r.line for r in f.refs if r.name == "Lit"} == {13}


def test_predeclared_identifiers_are_not_references(exact):
    src = b'''package p
type T struct{ a int; b string; c error; d any; e []byte; f map[string]rune; g comparable }
func F(x float64, y uint8, z bool) (i int64, ok bool) {
\tlen(make([]int, 0))
\tappend(nil, string(x))
\tpanic(new(int))
\tvar u uintptr = iota
\treturn
}
func len2() {}
'''
    f = exact.parse("p/pre.go", "go", src)
    assert f.refs == ()


def test_a_type_parameter_hides_only_inside_its_own_declaration(exact):
    src = b'''package p
type K struct{}
type Box[K any] struct{ v K }
type Plain struct{ k K }
func Id[K any](k K) K { return k }
func Use(k K) {}
func (b Box[K]) Get() K { var z K; return z }
func (p Plain) Other() K { return p.k }
'''
    f = exact.parse("p/tp.go", "go", src)
    assert {(r.name, r.scope) for r in f.refs} == {("K", "Plain"), ("K", "Use"), ("K", "Plain.Other")}


def test_a_broken_file_keeps_the_definitions_before_the_error(exact):
    f = exact.parse("p/broken.go", "go", b"package p\nfunc A() {}\nfunc B( {\nfunc C() {}\n")
    assert "syntax_error" in f.notes
    assert [d.name for d in f.defs][:1] == ["A"]


def test_a_file_without_a_package_clause_has_an_empty_package(exact):
    f = exact.parse("p/np.go", "go", b"func A() {}\n")
    assert f.package == "" and [d.name for d in f.defs] == ["A"]


def test_names_the_store_refuses_are_dropped_with_a_note(exact):
    f = exact.parse("p/u.go", "go", "package p\ntype Café struct{}\nfunc été() {}\nfunc Ok() { Ünï() }\n".encode())
    assert [d.name for d in f.defs] == ["Ok"]
    assert f.notes == ("dropped 2 definitions with names outside [A-Za-z0-9_$.]",
                       "dropped 1 references with names outside [A-Za-z0-9_$.]")


def test_a_package_name_the_store_refuses_is_dropped_with_a_note(exact):
    f = exact.parse("p/u.go", "go", "package café\nfunc A() {}\n".encode())
    assert f.package == "" and f.notes == ("dropped 1 packages with names outside [A-Za-z0-9_$.]",)


def test_an_import_path_the_store_refuses_is_dropped_with_a_note(exact):
    f = exact.parse("p/u.go", "go", b'package p\nimport "a\\x41b"\nimport `x/\xc3\xa9`\nimport "ok/path"\n')
    assert [i.module for i in f.imports] == ["ok/path"]
    assert f.notes == ("dropped 2 imports with names outside [A-Za-z0-9_$.]",)


CANARY = "zqxcanary7731"


def test_no_literal_value_reaches_the_store(exact):
    src = f'''package p
import "fmt"
// Key names a setting.
const Key = "{CANARY}"
var Token, Other = "{CANARY}", []string{{"{CANARY}"}}
type Conf struct {{
\tName string `json:"{CANARY}"`
}}
func Load(opt struct{{ A string `json:"{CANARY}"` }}, n [3]int) error {{
\treturn fmt.Errorf("{CANARY}")
}}
'''.encode()
    f = exact.parse("p/c.go", "go", src)
    assert CANARY not in repr(f.defs) and f.defs[0].doc == "Key names a setting."
    sigs = {d.name: d.signature for d in f.defs}
    assert CANARY not in "".join(sigs.values())
    assert sigs["Key"] == sigs["Token"] == "" and sigs["Conf"] == "type Conf struct"
    assert sigs["Load"] == "func Load(opt struct{ A string ... }, n [3]int) error"
    assert CANARY not in repr((f.imports, f.refs, f.notes))


def test_lines_stay_inside_the_files_line_count(exact):
    for src in (b"package p\nfunc A() {", b"package p\nfunc A() {}", b"package p\r\nfunc A() {}\r\n", b"func A() {}"):
        f = exact.parse("p/l.go", "go", src)
        assert all(1 <= d.line <= d.end <= src.count(b"\n") + 1 for d in f.defs)


def test_each_list_is_cut_to_its_cap_with_a_note(exact):
    imports = b"".join(b'import "a/b/c%d"\n' % i for i in range(gm.MAX_IMPORTS + 1))
    consts = b"".join(b"const C%d = 1\n" % i for i in range(gm.MAX_DEFS))
    f = exact.parse("p/big.go", "go", b"package p\n" + imports + consts)
    assert (len(f.imports), len(f.defs)) == (gm.MAX_IMPORTS, gm.MAX_DEFS)
    assert f.notes == (f"cut imports from {gm.MAX_IMPORTS + 1} to {gm.MAX_IMPORTS}",)


def test_definitions_are_cut_to_their_cap_with_a_note(exact):
    consts = b"".join(b"const C%d = 1\n" % i for i in range(gm.MAX_DEFS + 1))
    f = exact.parse("p/big.go", "go", b"package p\n" + consts)
    assert len(f.defs) == gm.MAX_DEFS and f.notes == (f"cut definitions from {gm.MAX_DEFS + 1} to {gm.MAX_DEFS}",)


def test_references_are_cut_to_their_cap_with_a_note(exact):
    calls = b"".join(b"\tF%d()\n" % i for i in range(gm.MAX_REFS + 1))
    f = exact.parse("p/refs.go", "go", b"package p\nfunc A() {\n" + calls + b"}\n")
    assert len(f.refs) == gm.MAX_REFS
    assert f.notes == (f"cut references from {gm.MAX_REFS + 1} to {gm.MAX_REFS}",)


def test_without_tree_sitter_go_has_no_grammar():
    assert graph_syntax.extract("a.go", b"package p\n", "go").notes == ("no_grammar",)


N = 10_000


@pytest.mark.parametrize("data", [
    b"package p\nfunc F() { x" + b".a" * N + b".go() }\n",
    b"package p\nfunc F() { m.New()" + b".a()" * N + b" }\n",
    b"package p\nfunc F() int { return " + b"(" * N + b"1" + b")" * N + b" }\n",
    b"package p\nvar x = " + b"[]" * N + b"int{}\n",
    b"package p\nvar x " + b"*" * N + b"T\n",
    b"package p\nfunc (s " + b"(" * N + b"T" + b")" * N + b") M() {}\n",
    b"package p\nfunc F() { " + b"func() { " * 3000 + b"}() " * 3000 + b"}\n",
    b"package p\nimport m \"x/m\"\nvar x = m" + b".a" * N + b"\n",
    b"package p\n" + b"// c\n" * N + b"func F() {}\n",
    b"package p\n" + b"type T struct { " * 2000 + b"}" * 2000 + b"\n",
    b"{" * (10 * N),
])
def test_a_hostile_file_is_linear_and_facts_or_notes(exact, data):
    t0 = time.monotonic()
    f = exact.parse("p/a.go", "go", data)
    assert time.monotonic() - t0 < 2.0
    assert not any(note.startswith(("parser_", "worker_")) for note in f.notes)
    assert all(len(d.name) <= gm.NAME_MAX for d in f.defs)
    assert exact.parse("billing/charge.go", "go", GO).defs[0].name == "Charge"  # the next parse still works


def test_no_literal_reaches_a_signature_through_an_array_length(exact):
    src = b'''package p
type X = [len("SECRETG4")]int
type Y [len(`SECRETRAW`)]byte
func F(x [len("SECRETF1")]int, r [len(string('S'))]rune) {}
'''
    f = exact.parse("p/x.go", "go", src)
    dump = json.dumps(gm.to_json(f))
    for secret in ("SECRETG4", "SECRETRAW", "SECRETF1", "'S'"):
        assert secret not in dump
    sigs = {d.name: d.signature for d in f.defs}
    assert sigs["X"] == "type X = [len(...)]int" and sigs["F"] == "func F(x [len(...)]int, r [len(string(...))]rune)"
