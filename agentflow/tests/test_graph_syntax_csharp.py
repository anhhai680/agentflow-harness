"""graph_syntax_csharp: C# facts from tree-sitter, in the locked worker and never in the engine."""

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


CS = b'''using System;
using Acme.Money;
using Clock = Acme.Core.SystemClock;
using static Acme.Core.Guard;

namespace Acme.Billing;

/// <summary>Bills one customer.</summary>
[ApiController]
public partial class Biller : BaseBiller, ICharger
{
    public const int Limit = 5;
    internal static readonly string Key = "secret";
    public Biller(Ledger ledger) {}
    [HttpGet("bills/{id}")]
    public Money Bill(string id, int retries = 3) { NotNull(id); return Money.Of(Clock.Now()); }
    private void Audit() {}
    public string Name { get; set; }
}
internal record Line(decimal Amount);
'''


def test_csharp(exact):
    f = exact.parse("Billing/Biller.cs", "csharp", CS)
    assert f.package == "Acme.Billing"
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [
        ("Biller", "class", True), ("Biller.Limit", "constant", True), ("Biller.Key", "constant", False),
        ("Biller.Bill", "method", True), ("Biller.Audit", "method", False), ("Line", "class", False)]
    assert f.defs[0].doc == "Bills one customer." and "ApiController" not in f.defs[0].signature
    assert f.defs[3].signature == "public Money Bill(string id, int retries = ...)"
    assert f.defs[2].signature == ""
    assert [(i.module, i.name, i.alias, i.level) for i in f.imports] == [
        ("System", "*", "", 0), ("Acme.Money", "*", "", 0), ("Acme.Core", "SystemClock", "Clock", 0), ("Acme.Core.Guard", "*", "", 1)]
    assert {(r.name, r.scope) for r in f.refs} >= {
        ("Money.Of", "Biller.Bill"), ("Clock.Now", "Biller.Bill"), ("Ledger", "Biller"), ("BaseBiller", "Biller")}
    assert exact.languages["csharp"] == "1+0.24.0"


def test_lines_signature_and_notes(exact):
    f = exact.parse("Billing/Biller.cs", "csharp", CS)
    by = {d.name: d for d in f.defs}
    assert (by["Biller"].line, by["Biller"].end) == (9, 19)  # the attribute's line starts it
    assert (by["Biller.Bill"].line, by["Biller.Bill"].end) == (15, 16)
    assert by["Biller"].signature == "public partial class Biller : BaseBiller, ICharger"
    assert [i.line for i in f.imports] == [1, 2, 3, 4] and f.notes == ()
    assert ("NotNull", "Biller.Bill") in {(r.name, r.scope) for r in f.refs}  # a `using static` binds plain calls


def test_a_block_namespace_nests_and_joins_with_a_dot(exact):
    f = exact.parse("a.cs", "csharp", b"namespace A { namespace B { class C {} } }\n")
    assert f.package == "A.B" and [d.name for d in f.defs] == ["C"] and f.notes == ()
    f = exact.parse("b.cs", "csharp", b"namespace A.B.C\n{\n  using System.Text;\n  public class K {}\n}\n")
    assert f.package == "A.B.C" and [(i.module, i.name, i.line) for i in f.imports] == [("System.Text", "*", 3)]


def test_types_in_two_namespaces_are_all_defined_and_the_first_provides(exact):
    src = b"namespace A { class X {} }\nnamespace B { class Y {} }\n"
    f = exact.parse("m.cs", "csharp", src)
    assert f.package == "A" and [d.name for d in f.defs] == ["X", "Y"]
    assert f.notes == ("types in more than one namespace: only A provides them",)
    one = exact.parse("o.cs", "csharp", b"namespace A { class X {} namespace B {} }\n")
    assert one.notes == ()


def test_verbatim_names_are_dropped_with_a_note(exact):
    f = exact.parse("v.cs", "csharp", b"namespace A;\nclass @class {}\nclass Ok { void @event() {} void Fine() {} }\n")
    assert [d.name for d in f.defs] == ["Ok", "Ok.Fine"]
    assert f.notes == ("dropped 2 definitions with names outside [A-Za-z0-9_$.]",)


def test_a_namespace_the_store_refuses_gives_no_package(exact):
    f = exact.parse("v.cs", "csharp", b"namespace A.@class;\nclass Ok {}\n")
    assert f.package == "" and [d.name for d in f.defs] == ["Ok"]
    assert f.notes == ("dropped 1 packages with names outside [A-Za-z0-9_$.]",)


def test_a_generated_five_megabyte_file_is_one_parse_cut_at_the_cap(exact):
    pad = "// " + "x" * 215
    body = "".join(f"    public int M{i}(int a) {{ {pad}\n return 1; }}\n" for i in range(20_000))
    data = f"namespace Gen;\npublic class Big\n{{\n{body}}}\n".encode()
    assert len(data) > 4_900_000
    t0 = time.monotonic()
    f = exact.parse("Gen/Big.cs", "csharp", data)
    assert time.monotonic() - t0 < 10.0
    assert len(f.defs) == gm.MAX_DEFS and f"cut definitions from 20001 to {gm.MAX_DEFS}" in f.notes
    assert f.defs[0].name == "Big" and f.defs[1].name == "Big.M0"


STATIC = b'''namespace A.B;
using static A.B.C;
public interface IRepo<T> : IBase<T>
{
    int Size { get; }
    List<T> All();
    static readonly int Max = 3;
    Status First() => Status.Open;
    private void Hidden() {}
    class Inner {}
}
public enum Color { Red, Green = Defaults.Green }
public struct Point { public Coord Y; public static Point Of(Coord c) { return new Point(); } }
public delegate Money Handler<T>(T item, Ctx ctx);
public readonly record struct Pair(int X, Foo<Bar> Y = null);
public abstract class Shape<T> where T : IShape, new()
{
    public abstract T Area(T x);
    protected internal void Both() {}
    private protected void Neither() {}
    public static Shape<T> operator +(Shape<T> a, Shape<T> b) => a;
    public static Shape<T> operator -(Shape<T> a) => a;
    public static implicit operator int(Shape<T> a) => 1;
    ~Shape() {}
    public Shape() {}
    public int Prop => 1;
    public event Action Ev;
    public int this[int i] => 1;
}
'''


def test_every_kind_of_type_and_member(exact):
    f = exact.parse("A/B/Repo.cs", "csharp", STATIC)
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [
        ("IRepo", "class", True), ("IRepo.All", "method", True), ("IRepo.Max", "constant", True),
        ("IRepo.First", "method", True), ("IRepo.Hidden", "method", False), ("IRepo.Inner", "class", True),
        ("Color", "class", True), ("Point", "class", True), ("Point.Of", "method", True),
        ("Handler", "class", True), ("Pair", "class", True),
        ("Shape", "class", True), ("Shape.Area", "method", True), ("Shape.Both", "method", True),
        ("Shape.Neither", "method", False), ("Shape.op_Addition", "method", True),
        ("Shape.op_UnaryNegation", "method", True), ("Shape.op_Implicit", "method", True)]
    sigs = {d.name: d.signature for d in f.defs}
    assert sigs["IRepo"] == "public interface IRepo<T> : IBase<T>"
    assert sigs["Handler"] == "public delegate Money Handler<T>(T item, Ctx ctx)"
    assert sigs["Pair"] == "public readonly record struct Pair(int X, Foo<Bar> Y = ...)"
    assert sigs["IRepo.All"] == "List<T> All()"
    assert sigs["Shape.op_Addition"] == "public static Shape<T> operator +(Shape<T> a, Shape<T> b)"
    assert [(i.module, i.name, i.alias, i.level) for i in f.imports] == [("A.B.C", "*", "", 1)]
    refs = {(r.name, r.scope) for r in f.refs}
    assert refs >= {("IBase", "IRepo"), ("List", "IRepo.All"), ("Status.Open", "IRepo.First"), ("Defaults.Green", "Color"),
                    ("Coord", "Point"), ("Point", "Point.Of"), ("Money", "Handler"), ("Ctx", "Handler"),
                    ("Foo", "Pair"), ("Bar", "Pair"), ("IShape", "Shape"), ("Shape", "Shape.op_Addition"),
                    ("Action", "Shape")}
    assert not any(name == "T" or name.startswith("T.") for name, _ in refs)  # a type parameter names no type
    assert not any(name in ("var", "int", "string") for name, _ in refs)


def test_var_and_predefined_types_are_not_references(exact):
    src = b"class C { void M() { var a = 1; int b = 2; string c = null; var d = new Baz(); var e = typeof(Qux); } }\n"
    f = exact.parse("c.cs", "csharp", src)
    assert {(r.name, r.scope) for r in f.refs} == {("Baz", "C.M"), ("Qux", "C.M")}


EXPRS = b'''class P
{
    void M(object o, Item it)
    {
        if (o is Foo f) {}
        var a = o as Baz;
        foreach (Item i in xs) {}
        try {} catch (MyEx e) {}
        Foo? n = null; Foo[] arr = new Foo[3]; (int, Tup) tt;
        Util.Do<Gen>(1); List<int>.Count.ToString(); var q = (Cst)o; var z = default(Dfl);
        x?.Y.Z(); a.b().C(); this.D(); lower.Chain.Go(); global::G.H(); Create<Mk>(1);
        int Local(Typ z) => 1;
        var d = new Dictionary<string, Val>(); System.IO.File.ReadAllText("x");
    }
}
'''


def test_type_positions_and_upper_case_chains(exact):
    f = exact.parse("p.cs", "csharp", EXPRS)
    names = {r.name for r in f.refs}
    assert names >= {"Item", "Foo", "Baz", "MyEx", "Tup", "Util.Do", "Gen", "List", "List", "Cst", "Dfl", "Typ",
                     "Dictionary", "Val", "System.IO.File.ReadAllText", "Create", "Mk"}
    assert not names & {"lower.Chain.Go", "this.D", "a.b", "x", "o"}
    assert all(r.scope == "P.M" for r in f.refs)


def test_a_type_parameter_is_filtered_only_where_it_is_declared(exact):
    src = (b"class Box<T> { T v; void M(T x, Other o) {} }\n"
           b"class Plain { T w; void N<U>(U u, T t) {} }\n")
    f = exact.parse("b.cs", "csharp", src)
    refs = {(r.name, r.scope) for r in f.refs}
    assert ("Other", "Box.M") in refs and ("T", "Plain") in refs and ("T", "Plain.N") in refs
    assert not any(r[0] == "T" and r[1].startswith("Box") for r in refs) and ("U", "Plain.N") not in refs


CANARY = "zqxcanary7731"


def test_no_attribute_default_or_constant_value_reaches_the_store(exact):
    src = f'''namespace P;
public class Conf
{{
    [Value("{CANARY}")] public const string Key = "{CANARY}";
    [Inject] [Named(Name = "{CANARY}")]
    public Conf([Secret("{CANARY}")] string s = "{CANARY}") {{}}
    [Obsolete("{CANARY}")] public string Token([Default("{CANARY}")] string t = "{CANARY}", int n = 77) {{ return t; }}
}}
'''.encode()
    f = exact.parse("P/Conf.cs", "csharp", src)
    assert CANARY not in repr(f)
    assert {d.name: d.signature for d in f.defs} == {
        "Conf": "public class Conf", "Conf.Key": "", "Conf.Token": "public string Token(string t = ..., int n = ...)"}


def test_a_comment_after_an_attribute_never_becomes_the_signature(exact):
    src = b'''class C
{
    [HttpGet("x")] // the route
    public void A() {}
    [Obsolete]
    // a note
    /* and another */
    public void B() {}
    [Obsolete] /* inline */ public void D() {}
}
'''
    assert {d.name: d.signature for d in exact.parse("c.cs", "csharp", src).defs} == {
        "C": "class C", "C.A": "public void A()", "C.B": "public void B()", "C.D": "public void D()"}


def test_doc_is_the_summary_of_the_triple_slash_lines_above(exact):
    src = b'''class D
{
    /// <summary>
    /// Charges one <see cref="Card"/>.
    /// More text.
    /// </summary>
    /// <param name="c">c</param>
    [Obsolete]
    public void Charge(Card c) {}
    // not a doc
    public void Plain() {}
    /// <summary>Stale.</summary>
    // broken chain
    public void Chain() {}
    //// four slashes
    public void Four() {}
    /// no summary tag
    public void NoTag() {}

    /// <summary>Detached by a blank line.</summary>

    public void Gap() {}
    /// <summary>Const doc.</summary>
    public const int K = 1, L = 2;
}
'''
    assert [(d.name, d.doc) for d in exact.parse("d.cs", "csharp", src).defs] == [
        ("D", ""), ("D.Charge", "Charges one ."), ("D.Plain", ""), ("D.Chain", ""), ("D.Four", ""), ("D.NoTag", ""),
        ("D.Gap", ""), ("D.K", "Const doc."), ("D.L", "")]


def test_exported_needs_every_enclosing_type_exported(exact):
    src = b'''namespace p;
class Outer { public class In { public void M() {} protected void N() {} } }
public class Pub { protected class In { public void M() {} void K() {} } private class Hid { public void Z() {} } }
'''
    f = exact.parse("p/Outer.cs", "csharp", src)
    assert [(d.name, d.exported) for d in f.defs] == [
        ("Outer", False), ("Outer.In", False), ("Outer.In.M", False), ("Outer.In.N", False),
        ("Pub", True), ("Pub.In", True), ("Pub.In.M", True), ("Pub.In.K", False), ("Pub.Hid", False), ("Pub.Hid.Z", False)]


def test_overloads_share_one_name_and_keep_the_lowest_line(exact):
    src = b"public class O\n{\n  public void M(int a) {}\n  public void M(string b) {}\n}\n"
    assert [(d.name, d.line) for d in exact.parse("O.cs", "csharp", src).defs] == [("O", 1), ("O.M", 3)]


def test_a_partial_type_is_defined_in_each_file(exact):
    a = exact.parse("A.cs", "csharp", b"namespace N;\npartial class P { void A() {} }\n")
    b = exact.parse("B.cs", "csharp", b"namespace N;\npartial class P { void B() {} }\n")
    assert [d.name for d in a.defs] == ["P", "P.A"] and [d.name for d in b.defs] == ["P", "P.B"]


def test_usings_in_every_form(exact):
    src = (b"global using Acme.Money;\nglobal using static Acme.Core.Guard;\nusing X = Acme.Core.Thing;\n"
           b"using Y = Acme;\nusing Z = int;\nusing W = A.B<int>;\nusing System.Linq;\nclass C {}\n")
    f = exact.parse("u.cs", "csharp", src)
    assert [(i.module, i.name, i.alias, i.level, i.line) for i in f.imports] == [
        ("Acme.Money", "*", "", 0, 1), ("Acme.Core.Guard", "*", "", 1, 2), ("Acme.Core", "Thing", "X", 0, 3),
        ("System.Linq", "*", "", 0, 7)]
    assert f.notes == ("dropped 3 imports with names outside [A-Za-z0-9_$.]",)


def test_a_broken_file_keeps_the_definitions_before_the_error(exact):
    f = exact.parse("Broken.cs", "csharp", b"namespace p;\npublic class A { public void a() {} }\nclass B { void b( }\n")
    assert "syntax_error" in f.notes
    assert [d.name for d in f.defs][:2] == ["A", "A.a"]


def test_a_file_with_no_namespace_has_an_empty_package_and_top_level_statements_define_nothing(exact):
    f = exact.parse("Program.cs", "csharp", b"using System;\nConsole.WriteLine(Helper.Name());\nclass Program { static void Main() {} }\n")
    assert f.package == "" and [d.name for d in f.defs] == ["Program", "Program.Main"]
    assert ("Helper.Name", "") in {(r.name, r.scope) for r in f.refs}


def test_names_the_store_refuses_are_dropped_with_a_note(exact):
    f = exact.parse("U.cs", "csharp", "namespace p;\nclass Café {}\nclass Ok { void été() {} }\n".encode())
    assert [d.name for d in f.defs] == ["Ok"]
    assert f.notes == ("dropped 2 definitions with names outside [A-Za-z0-9_$.]",)


def test_each_list_is_cut_to_its_cap_with_a_note(exact):
    imports = b"".join(b"using A.B%d;\n" % i for i in range(gm.MAX_IMPORTS + 1))
    consts = b"".join(b"const int C%d = 1;\n" % i for i in range(gm.MAX_DEFS))
    f = exact.parse("Big.cs", "csharp", imports + b"public class Big {\n" + consts + b"}\n")
    assert (len(f.imports), len(f.defs)) == (gm.MAX_IMPORTS, gm.MAX_DEFS)
    assert f.notes == (f"cut definitions from {gm.MAX_DEFS + 1} to {gm.MAX_DEFS}",
                       f"cut imports from {gm.MAX_IMPORTS + 1} to {gm.MAX_IMPORTS}")


def test_without_tree_sitter_csharp_has_no_grammar():
    assert graph_syntax.extract("A.cs", b"class A {}\n", "csharp").notes == ("no_grammar",)


def test_deep_nesting_costs_a_note_and_the_next_parse_still_works(exact):
    deep = b"class A { List<" + b"List<" * 5000 + b"X" + b">" * 5001 + b" x; }\n"
    t0 = time.monotonic()
    f = exact.parse("A.cs", "csharp", deep)
    assert time.monotonic() - t0 < 10.0
    assert f.notes or f.defs  # a note (the worker gave up) or a result, never a dead build
    assert not any(note == "worker_error" for note in f.notes)
    assert [d.name for d in exact.parse("Billing/Biller.cs", "csharp", CS).defs][0] == "Biller"


N = 10_000


@pytest.mark.parametrize("data", [
    b"class A { void M() { Status" + b".a" * N + b".Go(); x" + b".b" * N + b"; } }\n",
    b"class A { void M() { Money.Of()" + b".A()" * N + b"; } }\n",
    b"class A { int M() { return " + b"(" * N + b"1" + b")" * N + b"; } }\n",
    b"public class A {" + b" public class B {" * 3000 + b"}" * 3001 + b"\n",
    b"namespace A {" + b" namespace B {" * 3000 + b" class C {}" + b"}" * 3001 + b"\n",
    b"class A { a" + b".B" * N + b" x; }\n",
    b"class A { object f = " + b"() => " * N + b"1; }\n",
    b"namespace " + b"a." * N + b"b;\nusing " + b"a." * N + b"C;\nclass A {}\n",
    b"/// <summary>" + b"<" * (4 * N) + b"\nclass A {}\n",
    b"[" * (10 * N),
])
def test_a_hostile_file_is_linear_and_facts_or_notes(exact, data):
    t0 = time.monotonic()
    f = exact.parse("p/A.cs", "csharp", data)
    assert time.monotonic() - t0 < 2.0
    assert not any(note.startswith(("parser_", "worker_")) for note in f.notes)
    assert all(len(d.name) <= gm.NAME_MAX for d in f.defs)


def test_a_primary_constructor_base_call_keeps_no_literal_and_names_its_base(exact):
    src = b'''namespace P;
public class D(string s) : Base("sk-live-SECRET"), IFoo { }
public record R(string X = "recdefault-secret") : Q("recbase-secret");
'''
    f = exact.parse("P/D.cs", "csharp", src)
    dump = json.dumps(gm.to_json(f))
    for secret in ("sk-live-SECRET", "recbase-secret", "recdefault-secret"):
        assert secret not in dump
    sigs = {d.name: d.signature for d in f.defs}
    assert sigs == {"D": "public class D(string s) : Base, IFoo", "R": 'public record R(string X = ...) : Q'}
    assert {("Base", "D"), ("IFoo", "D"), ("Q", "R")} <= {(r.name, r.scope) for r in f.refs}
