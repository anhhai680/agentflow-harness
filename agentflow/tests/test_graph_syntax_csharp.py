"""graph_syntax_csharp: C# facts from tree-sitter, in the locked worker and never in the engine."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from agentflow import graph_model as gm
from agentflow import graph_syntax
from agentflow.graph_model import Arg, CallSite, Part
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
    assert exact.languages["csharp"] == "6+0.24.0"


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
    assert names >= {"x.Y.Z", "a.b", "this.D", "lower.Chain.Go", "Create"}  # an invoked chain with a lower-case head
    assert not names & {"x", "o", "a", "lower", "global", "a.b.C"}  # a head alone, and a chain that is not invoked
    assert {(r.name, r.how) for r in f.refs if r.name in ("x.Y.Z", "a.b", "this.D", "lower.Chain.Go")} == {
        ("x.Y.Z", "call"), ("a.b", "call"), ("this.D", "call"), ("lower.Chain.Go", "call")}
    assert all(r.scope == "P.M" for r in f.refs)


def test_a_type_parameter_is_filtered_only_where_it_is_declared(exact):
    src = (b"class Box<T> { T v; void M(T x, Other o) {} }\n"
           b"class Plain { T w; void N<U>(U u, T t) {} }\n")
    f = exact.parse("b.cs", "csharp", src)
    refs = {(r.name, r.scope) for r in f.refs}
    assert ("Other", "Box.M") in refs and ("T", "Plain") in refs and ("T", "Plain.N") in refs
    assert not any(r[0] == "T" and r[1].startswith("Box") for r in refs) and ("U", "Plain.N") not in refs


FLOW = b'''namespace Shop;
[Serializable] public class OrdersController : ControllerBase, IAudited {
    private readonly IOrderService _orders; private IRepository<Order>? _repo; public IClock Clock { get; }
    public OrdersController(IOrderService orders, IMediator mediator) { _orders = orders; }
    public object Create(PlaceOrder cmd, int n) { var cache = new OrderCache(); cache.Get(); _orders.Place(cmd); this.Save(); Save(); base.Run(); return new Receipt(); }
    void Save() {} }
'''


def test_how_labels(exact):
    f = exact.parse("Shop/OrdersController.cs", "csharp", FLOW)
    got = {(r.name, r.scope, r.how) for r in f.refs}
    assert got >= {
        ("ControllerBase", "OrdersController", "inherit"), ("IAudited", "OrdersController", "inherit"),
        ("Serializable", "OrdersController", "decorate"), ("PlaceOrder", "OrdersController.Create", "type"),
        ("Receipt", "OrdersController.Create", "construct"), ("OrderCache", "OrdersController.Create", "construct")}
    assert f.notes == ()


def test_receiver_calls(exact):
    f = exact.parse("Shop/OrdersController.cs", "csharp", FLOW)
    calls = {r.name for r in f.refs if r.how == "call" and r.scope == "OrdersController.Create"}
    assert calls == {"cache.Get", "_orders.Place", "this.Save", "Save", "base.Run"}


def test_binds(exact):
    f = exact.parse("Shop/OrdersController.cs", "csharp", FLOW)
    assert [(b.owner, b.name, b.type, b.args, b.how) for b in f.binds] == [
        ("OrdersController", "_orders", "IOrderService", (), "field"),
        ("OrdersController", "_repo", "IRepository", ("Order",), "field"),
        ("OrdersController", "Clock", "IClock", (), "field"),
        ("OrdersController", "orders", "IOrderService", (), "param"),
        ("OrdersController", "mediator", "IMediator", (), "param"),
        ("OrdersController.Create", "cmd", "PlaceOrder", (), "param"),
        ("OrdersController.Create", "cache", "OrderCache", (), "local")]
    assert [b.line for b in f.binds] == [3, 3, 3, 4, 4, 5, 5]


def test_a_verbatim_identifier_used_as_a_parameter_and_a_receiver_is_read_without_its_at_sign(exact):
    src = (b"namespace Acme.Bus;\n"
           b"public class Bus\n{\n"
           b"    public void Publish(IntegrationEvent @event, string queueName)\n"
           b"    {\n        var t = @event.GetType();\n    }\n}\n"
           b"public static class Ext\n{\n"
           b"    public static string Name(this object @object) => @object.GetType().Name;\n}\n")
    f = exact.parse("Bus.cs", "csharp", src)
    assert [(b.owner, b.name, b.type, b.how) for b in f.binds] == [
        ("Bus.Publish", "event", "IntegrationEvent", "param")]  # `object` is predefined, so `@object` binds nothing
    assert f.notes == ()  # no "dropped N references" or "dropped N binds" for a name the language allows


def test_a_primary_constructor_parameter_binds_to_its_type(exact):
    f = exact.parse("p.cs", "csharp", b"class D(IClock clock, int n) : Base(clock) { }\n")
    assert [(b.owner, b.name, b.type, b.how) for b in f.binds] == [("D", "clock", "IClock", "param")]
    assert ("Base", "D", "inherit") in {(r.name, r.scope, r.how) for r in f.refs}


def test_generic_arguments_of_an_inherited_type_are_types(exact):
    f = exact.parse("g.cs", "csharp", b"class R : Repo<Order>, IFoo<Bar.Baz> { }\n")
    assert {(r.name, r.how) for r in f.refs} == {("Repo", "inherit"), ("Order", "type"), ("IFoo", "inherit"),
                                                 ("Bar.Baz", "type")}


def test_no_bind_for_untyped_or_shapeless_types(exact):
    src = (b"class C { void M() { var x = Make(); int[] a; (int, int) t; dynamic d; object o; var arr = new Foo[2]; } }\n")
    f = exact.parse("n.cs", "csharp", src)
    assert f.binds == ()
    q = exact.parse("q.cs", "csharp", b"class C { void M() { Shop.Core.IClock c = null; Foo? n = null; } }\n")
    assert [(b.name, b.type) for b in q.binds] == [("c", "Shop.Core.IClock"), ("n", "Foo")]


def test_bind_args_are_cut_to_the_cap_and_only_plain_or_qualified_names(exact):
    src = b"class C { Dictionary<A, List<B>> m; Map<A, B, C, D, E, F> big; Opt<int, X.Y> q; }\n"
    f = exact.parse("a.cs", "csharp", src)
    assert [(b.name, b.args) for b in f.binds] == [
        ("m", ("A",)), ("big", ("A", "B", "C", "D")), ("q", ("X.Y",))]
    assert len(f.binds[1].args) == gm.BIND_ARGS_MAX


def test_a_declarator_list_binds_each_name_and_an_invalid_name_is_dropped_and_counted(exact):
    f = exact.parse("d.cs", "csharp", "class C { Foo a, b; Bar café; Baz @class; }\n".encode())
    assert [(b.name, b.type) for b in f.binds] == [("a", "Foo"), ("b", "Foo"), ("class", "Baz")]
    assert f.notes == ("dropped 1 binds with names outside [A-Za-z0-9_$.]",)


def test_an_at_that_is_not_the_single_leading_one_is_still_dropped_and_counted(exact):  # issue 141
    from types import SimpleNamespace

    from agentflow.graph_model import ident
    from agentflow.graph_syntax_csharp import Walk

    def name(text: str) -> str:
        return Walk.name_text(SimpleNamespace(text=lambda _node: text), None)

    assert name("@event") == "event" and ident(name("@event")) == "event"
    for written in ("@@x", "a@b", "x@"):
        assert ident(name(written)) is None  # only one leading `@` is stripped, so these still fail `ident`


def test_minimal_api_lambda_is_a_definition(exact):
    src = b'using System;\n\napp.MapGet("/x", (IOrderService s) => s.Find(1));\n'  # the lambda is on line 3
    f = exact.parse("Program.cs", "csharp", src)
    handler = [d for d in f.defs if d.name == "$handler_3"]
    assert [(d.kind, d.line, d.exported) for d in handler] == [("function", 3, False)]
    assert [(b.owner, b.name, b.type, b.args, b.how, b.line) for b in f.binds] == [
        ("$handler_3", "s", "IOrderService", (), "param", 3)]
    assert ("s.Find", "$handler_3", "call") in {(r.name, r.scope, r.how) for r in f.refs}
    assert ("IOrderService", "$handler_3", "type") in {(r.name, r.scope, r.how) for r in f.refs}


def test_a_map_methods_handler_is_its_third_argument_and_other_calls_define_nothing(exact):
    src = (b'class Api { void Wire(WebApplication app) {\n'
           b'  app.MapMethods("/y", new[] { "GET" }, (IThing t) => t.Go());\n'
           b'  app.MapPost("/z", Handle);\n'
           b'  app.Other("/w", (IThing u) => u.Go());\n'
           b'} }\n')
    f = exact.parse("Api.cs", "csharp", src)
    assert [d.name for d in f.defs if d.kind == "function"] == ["Api.Wire.$handler_2"]
    assert [(b.owner, b.name, b.type) for b in f.binds] == [
        ("Api.Wire", "app", "WebApplication"), ("Api.Wire.$handler_2", "t", "IThing")]  # `u`'s lambda is no handler
    scopes = {r.name: r.scope for r in f.refs if r.how == "call"}
    assert scopes["t.Go"] == "Api.Wire.$handler_2" and scopes["u.Go"] == "Api.Wire" and scopes["app.MapPost"] == "Api.Wire"


def test_a_ten_thousand_link_chain_is_bounded(exact):
    chain = "a" + ".b" * 10_000
    t0 = time.monotonic()
    f = exact.parse("c.cs", "csharp", f"class C {{ void M() {{ {chain}(); }} }}\n".encode())
    assert time.monotonic() - t0 < 2.0
    assert [r for r in f.refs if r.how == "call"] == []
    assert "dropped 1 references with names outside [A-Za-z0-9_$.]" in f.notes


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


# --- K3c: ASP.NET Core routes, HttpClient calls and Refit interfaces ---
# `exact.parse` runs the locked worker and `check_facts` on its reply; the brief's `syntax_lang` is this file's `exact`.

LINEAR_S = 2.0

ASPNET = '''
using Microsoft.AspNetCore.Mvc;
[ApiController]
[Route("api/[controller]")]
public class UsersController : ControllerBase {
    [HttpGet("{id:int}")] public IActionResult One(int id) => Ok();
    [HttpPost] public IActionResult Add() => Ok();
    [Route("~/health/live")] public IActionResult Live() => Ok();
    [AcceptVerbs("GET", "HEAD", Route = "x/y")] public IActionResult Both() => Ok();
    [HttpGet("[area]/z")] public IActionResult Area() => Ok();
}
'''


def _http(exact, src: str | bytes, name: str = "U.cs") -> gm.Facts:
    f = exact.parse(name, "csharp", src.encode() if isinstance(src, str) else src)
    assert f.lang == "csharp" and "syntax_error" not in f.notes and not any(n.startswith(("parser_", "worker_")) for n in f.notes), f.notes
    return f


def _controller(body: str, head: str = "[Route(\"api/[controller]\")]") -> str:
    return f"{head}\npublic class ItemsController : ControllerBase {{\n{body}\n}}\n"


def test_aspnet_routes(exact):
    facts = _http(exact, ASPNET)
    assert [(r.method, r.path, r.name) for r in facts.routes] == [
        ("GET", "/api/Users/:", "UsersController.One"), ("POST", "/api/Users", "UsersController.Add"),
        ("ANY", "/health/live", "UsersController.Live"),
        ("GET", "/api/Users/x/y", "UsersController.Both"), ("HEAD", "/api/Users/x/y", "UsersController.Both")]
    assert "routes_skipped: 1" in facts.notes
    assert facts.notes == ("routes_skipped: 1",)


def test_httpclient_calls(exact):
    src = ('class C { async Task M(HttpClient c, int id) {\n'
           '  await c.GetFromJsonAsync<User>($"api/users/{id}");\n'
           '  await c.SendAsync(new HttpRequestMessage(HttpMethod.Delete, "/api/users/1/x"));\n} }\n')
    assert [(c.method, c.path) for c in _http(exact, src, "C.cs").calls] == [
        ("GET", "/api/users/:"), ("DELETE", "/api/users/1/x")]


def test_refit_methods_are_declared_calls(exact):
    src = 'using Refit;\npublic interface IUsers { [Get("/users/{id}")] Task<User> One(int id); }\n'
    facts = _http(exact, src, "I.cs")
    assert facts.routes == () and [(c.method, c.path, c.how) for c in facts.calls] == [("GET", "/users/:", "declared")]


def test_a_route_has_its_lines_signature_and_doc(exact):
    src = ('namespace A;\n[ApiController]\npublic class PingController : ControllerBase {\n'
           '    /// <summary>Pings once.</summary>\n    [Authorize]\n    [HttpGet("ping/{n}")]\n    public IActionResult Ping(int n) => Ok();\n}\n')
    (r,) = _http(exact, src).routes
    assert (r.kind, r.method, r.path, r.name, r.line, r.signature, r.doc) == (
        "http", "GET", "/ping/:", "PingController.Ping", 5, "GET /ping/{n}", "Pings once.")


def test_a_token_in_a_route_template_never_reaches_the_signature(exact):  # final audit L2
    src = ('[ApiController]\npublic class HookController : ControllerBase {\n'
           '    [HttpGet("plain/ghp0123456789abcdefABCDEF0123")] public IActionResult Plain() => Ok();\n}\n')
    (r,) = _http(exact, src).routes
    assert (r.path, r.signature) == ("/plain/:", "GET /plain/{}")
    assert "ghp0123456789" not in json.dumps(gm.to_json(_http(exact, src)))


def test_the_controller_gate(exact):
    plain = 'public class Helper { [HttpGet("a/b")] public int X() => 1; }\n'
    assert _http(exact, plain).routes == ()
    by_name = 'public class ThingController { [HttpGet("a/b")] public int X() => 1; }\n'
    assert [(r.path, r.name) for r in _http(exact, by_name).routes] == [("/a/b", "ThingController.X")]
    by_attr = '[ApiController] public class Thing { [HttpGet("a/[controller]")] public int X() => 1; }\n'
    assert [(r.path, r.name) for r in _http(exact, by_attr).routes] == [("/a/Thing", "Thing.X")]
    nested = 'class Outer { [ApiController] public class Inner { [HttpDelete("q/w")] public int X() => 1; } }\n'
    assert [(r.method, r.path, r.name) for r in _http(exact, nested).routes] == [("DELETE", "/q/w", "Outer.Inner.X")]
    assert _http(exact, 'public interface IThingController { [HttpGet("a/b")] int X(); }\n').routes == ()


def test_attribute_names_are_matched_by_their_last_name_without_the_suffix(exact):
    body = ('    [Microsoft.AspNetCore.Mvc.HttpGetAttribute("a/b")] public int A() => 1;\n'
            '    [HttpPostAttribute("c/d")] public int B() => 1;\n'
            '    [Mine.HttpGetter("e/f")] public int C() => 1;\n')
    f = _http(exact, _controller(body, ""))
    assert [(r.method, r.path, r.name) for r in f.routes] == [("GET", "/a/b", "ItemsController.A"), ("POST", "/c/d", "ItemsController.B")]


@pytest.mark.parametrize("attr, want", [
    ('[HttpGet("a/b")]', ("GET", "/a/b")), ('[HttpPost("a/b")]', ("POST", "/a/b")), ('[HttpPut("a/b")]', ("PUT", "/a/b")),
    ('[HttpDelete("a/b")]', ("DELETE", "/a/b")), ('[HttpPatch("a/b")]', ("PATCH", "/a/b")), ('[HttpHead("a/b")]', ("HEAD", "/a/b")),
    ('[HttpOptions("a/b")]', ("OPTIONS", "/a/b")), ('[HttpGet(template: "a/b")]', ("GET", "/a/b")),
    ('[HttpGet("a/b", Name = "x")]', ("GET", "/a/b")), ('[HttpGet(Name = "x")]', ("GET", "")), ('[Route("a/b")]', ("ANY", "/a/b")),
    ('[HttpGet("a" + "/" + "b")]', ("GET", "/a/b")), ('[HttpGet(@"a/b")]', ("GET", "/a/b")),
    ('[HttpGet("""a/b""")]', ("GET", "/a/b")), ('[HttpGet("{*rest}/x")]', ("GET", "/:/x")), ('[HttpGet("v/{id?}")]', ("GET", "/v/:")),
    ('[HttpGet("/abs/path")]', ("GET", "/abs/path")), ('[HttpGet("~/abs/path")]', ("GET", "/abs/path")),
    ('[HttpGet("p[action]/[controller]")]', ("GET", "/pDo/Items")), ('[HttpGet("a/[bogus]")]', None),
    ('[HttpGet("a/[[x]")]', None),
])
def test_every_verb_attribute_and_template_form(exact, attr, want):
    f = _http(exact, _controller(f"    {attr} public int Do() => 1;", "[ApiController]"))  # a conventional class has actions, not these routes
    if want is None:
        assert f.routes == () and f.notes == ("routes_skipped: 1",)
        return
    method, path = want
    assert [(r.method, r.path) for r in f.routes] == [(method, path or "/")] and f.notes == ()


def test_prefixes_join_and_a_rooted_template_ignores_them(exact):
    body = ('    [HttpGet] public int A() => 1;\n    [HttpGet("")] public int B() => 1;\n    [HttpGet("/r")] public int C() => 1;\n'
            '    [HttpGet("[action]")] public int D() => 1;\n    [Route("~/r2")] public int E() => 1;\n')
    f = _http(exact, _controller(body, '[Route("/api/v1/[controller]/")]'))
    assert [(r.method, r.path) for r in f.routes] == [
        ("GET", "/api/v1/Items"), ("GET", "/api/v1/Items"), ("GET", "/r"), ("GET", "/api/v1/Items/D"), ("ANY", "/r2")]
    root = _http(exact, _controller('    [HttpGet] public int A() => 1;', "[ApiController]"))
    assert [r.path for r in root.routes] == ["/"]


def test_several_class_routes_and_method_routes_give_one_route_each(exact):
    body = '    [HttpGet("a/{id}")] public int A() => 1;\n    [Route("b"), Route("c")] public int B() => 1;\n'
    f = _http(exact, _controller(body, '[Route("v1")] [Route("v2")]'))
    assert [(r.method, r.path, r.name) for r in f.routes] == [
        ("GET", "/v1/a/:", "ItemsController.A"), ("GET", "/v2/a/:", "ItemsController.A"),
        ("ANY", "/v1/b", "ItemsController.B"), ("ANY", "/v2/b", "ItemsController.B"),
        ("ANY", "/v1/c", "ItemsController.B"), ("ANY", "/v2/c", "ItemsController.B")]
    assert f.notes == ()


def test_a_route_with_a_verb_attribute_without_a_template_takes_the_route_templates(exact):
    body = '    [Route("list")] [HttpGet] public int A() => 1;\n    [HttpPost("one")] [Route("two")] public int B() => 1;\n'
    f = _http(exact, _controller(body))
    assert [(r.method, r.path, r.name) for r in f.routes] == [
        ("GET", "/api/Items/list", "ItemsController.A"),
        ("POST", "/api/Items/one", "ItemsController.B"), ("ANY", "/api/Items/two", "ItemsController.B")]


def test_accept_verbs_forms(exact):
    body = ('    [AcceptVerbs("post", "Put")] public int A() => 1;\n    [AcceptVerbs("GET", "FROB", Route = "z/y")] public int B() => 1;\n'
            '    [AcceptVerbs(v)] public int C() => 1;\n    [AcceptVerbs("GET", Route = r)] public int D() => 1;\n')
    f = _http(exact, _controller(body))
    assert [(r.method, r.path, r.name) for r in f.routes] == [
        ("POST", "/api/Items", "ItemsController.A"), ("PUT", "/api/Items", "ItemsController.A"),
        ("GET", "/api/Items/z/y", "ItemsController.B")]
    assert f.notes == ("routes_skipped: 3",)  # FROB, the variable verb, and the field-reference template


def test_unreadable_routes_are_counted(exact):
    body = ('    [HttpGet($"a/{X}")] public int A() => 1;\n    [HttpGet(Routes.Users)] public int B() => 1;\n'
            '    [HttpGet(Const)] public int C() => 1;\n    [HttpGet("a/*")] public int D() => 1;\n'
            '    [HttpGet("{id:regex(^[0-9]+$)}")] public int E() => 1;\n    [HttpGet("ok/path")] public int F() => 1;\n')
    f = _http(exact, _controller(body, ""))
    assert [(r.path, r.name) for r in f.routes] == [("/ok/path", "ItemsController.F")]
    assert f.notes == ("routes_skipped: 5",)


def test_an_unreadable_class_prefix_drops_each_route_with_a_count(exact):
    body = '    [HttpGet("a/b")] public int A() => 1;\n    [HttpGet("/rooted/x")] public int B() => 1;\n'
    f = _http(exact, _controller(body, '[Route($"api/{V}")]'))
    assert [r.path for r in f.routes] == ["/rooted/x"] and f.notes == ("routes_skipped: 1",)


def test_the_controller_token_needs_a_name(exact):
    src = '[ApiController] public class Controller { [HttpGet("a/[controller]")] public int X() => 1; [HttpGet("b/c")] public int Y() => 1; }\n'
    f = _http(exact, src)
    assert [r.path for r in f.routes] == ["/b/c"] and f.notes == ("routes_skipped: 1",)


def test_a_method_with_no_name_stores_no_junk(exact):
    # a method's name node can be missing in a broken file; a real one is always an identifier
    f = _http(exact, _controller('    [HttpGet("a/b")] public int Do() => 1;', ""))
    assert [r.name for r in f.routes] == ["ItemsController.Do"]


def test_route_templates_are_capped_at_eight(exact):
    def facts(n: int):
        attrs = "".join(f'[Route("a/p{i}")] ' for i in range(n))
        return _http(exact, _controller(f"    {attrs}public int X() => 1;", ""))
    f = facts(8)
    assert len(f.routes) == 8 and f.notes == ()
    f = facts(9)
    assert [r.path for r in f.routes] == [f"/a/p{i}" for i in range(8)] and f.notes == ("routes_skipped: 1",)


def test_class_prefixes_are_capped_at_eight(exact):
    def facts(n: int):
        head = "".join(f'[Route("p{i}")] ' for i in range(n))
        return _http(exact, _controller('    [HttpGet("x/y")] public int X() => 1;', head))
    f = facts(8)
    assert len(f.routes) == 8 and f.notes == ()
    f = facts(9)
    assert [r.path for r in f.routes] == [f"/p{i}/x/y" for i in range(8)] and f.notes == ("routes_skipped: 1",)


def test_a_handler_gives_at_most_sixteen_routes(exact):
    def facts(n: int):
        attrs = "".join(f'[HttpGet("a/p{i}")] ' for i in range(n))
        return _http(exact, _controller(f"    {attrs}public int X() => 1;", ""))
    f = facts(16)
    assert len(f.routes) == 16 and f.notes == ()
    f = facts(17)
    assert len(f.routes) == 16 and f.notes == ("routes_skipped: 1",)
    f = facts(30)
    assert len(f.routes) == 16 and f.notes == ("routes_skipped: 1",)


def test_prefixes_times_templates_over_sixteen_is_one_skip(exact):
    head = "".join(f'[Route("p{i}")] ' for i in range(8))
    f = _http(exact, _controller('    [HttpGet("a")] [HttpPost("b")] [HttpPut("c")] public int X() => 1;', head))
    assert len(f.routes) == 16 and f.notes == ("routes_skipped: 1",)


def test_thousands_of_stacked_attributes_are_bounded(exact):
    attrs = "".join(f'[HttpGet("a/p{n}")] ' for n in range(5000))
    t0 = time.monotonic()
    f = _http(exact, _controller(f"    {attrs}public int X() => 1;", ""))
    assert time.monotonic() - t0 < LINEAR_S
    assert len(f.routes) == 16 and f.notes == ("routes_skipped: 2",)  # the attribute cut, and the handler's cap


def test_thousands_of_attribute_lists_on_a_class_cost_one_skip_not_time(exact):
    head = "[Foo] " * 5000 + '[Route("a")]'
    t0 = time.monotonic()
    f = _http(exact, _controller('    [HttpGet("x/y")] public int X() => 1;', head))
    assert time.monotonic() - t0 < LINEAR_S
    assert f.notes == ("routes_skipped: 1",)  # the Route is past what is read: it is counted, not silently lost


def test_a_huge_argument_list_is_cut_fast(exact):
    args = ", ".join('"GET"' for _ in range(20000))
    t0 = time.monotonic()
    f = _http(exact, _controller(f"    [AcceptVerbs({args})] public int X() => 1;", "[ApiController]"))
    assert time.monotonic() - t0 < LINEAR_S
    assert [(r.method, r.path) for r in f.routes] == [("GET", "/")] and f.notes == ("routes_skipped: 1",)


def test_a_long_plus_chain_in_a_route_is_counted_not_walked_deep(exact):
    chain = " + ".join(['"a"'] * 5000)
    t0 = time.monotonic()
    f = _http(exact, _controller(f"    [HttpGet({chain})] public int X() => 1;", ""))
    assert time.monotonic() - t0 < LINEAR_S
    assert f.routes == () and f.notes == ("routes_skipped: 1",)


def test_the_route_concatenation_boundary_is_sixteen_operands(exact):
    def facts(n: int):
        chain = " + ".join(['"a/b"'] + ['"b"'] * (n - 1))
        return _http(exact, _controller(f"    [HttpGet({chain})] public int X() => 1;", ""))
    f = facts(16)
    assert [r.path for r in f.routes] == ["/a/b" + "b" * 15] and f.notes == ()
    over = facts(17)
    assert over.routes == () and over.notes == ("routes_skipped: 1",)


def test_a_variable_operand_in_a_route_drops_it(exact):
    f = _http(exact, _controller('    [HttpGet("a/" + Part)] public int X() => 1;', ""))
    assert f.routes == () and f.notes == ("routes_skipped: 1",)


def test_a_non_controller_with_many_attributes_is_bounded(exact):
    head = "[Foo] " * 5000
    t0 = time.monotonic()
    f = _http(exact, f"{head}\npublic class Plain {{ [HttpGet(\"a/b\")] public int X() => 1; }}\n")
    assert time.monotonic() - t0 < LINEAR_S
    assert f.routes == () and f.notes == ("routes_skipped: 1",)


@pytest.mark.parametrize("call, want", [
    ('c.GetAsync("/a/b")', ("GET", "/a/b")), ('c.GetStringAsync("a/b")', ("GET", "/a/b")),
    ('c.GetStreamAsync("a/b")', ("GET", "/a/b")), ('c.GetByteArrayAsync("a/b")', ("GET", "/a/b")),
    ('c.GetFromJsonAsync<T>("a/b")', ("GET", "/a/b")), ('c.PostAsync("a/b", x)', ("POST", "/a/b")),
    ('c.PostAsJsonAsync("a/b", x)', ("POST", "/a/b")), ('c.PutAsync("a/b", x)', ("PUT", "/a/b")),
    ('c.PutAsJsonAsync("a/b", x)', ("PUT", "/a/b")), ('c.PatchAsync("a/b", x)', ("PATCH", "/a/b")),
    ('c.PatchAsJsonAsync("a/b", x)', ("PATCH", "/a/b")), ('c.DeleteAsync("a/b")', ("DELETE", "/a/b")),
    ('c.DeleteFromJsonAsync<T>("a/b")', ("DELETE", "/a/b")), ('c?.GetAsync("a/b")', ("GET", "/a/b")),
    ('this.http.Client.GetAsync("a/b/c")', ("GET", "/a/b/c")), ('c.GetAsync(requestUri: "a/b")', ("GET", "/a/b")),
    ('c.GetAsync(@"a/b")', ("GET", "/a/b")), ('c.GetAsync("""a/b""")', ("GET", "/a/b")),
    ('c.GetAsync("https://h:8080/a/b?k=v#f")', ("GET", "/a/b")), ('c.GetAsync($"{baseUrl}/a/{id}/b")', ("GET", "/a/:/b")),
    ('c.GetAsync($@"a/{id}\\b")', None), ('c.GetAsync($"a/{id:N}/{n,5}")', ("GET", "/a/:/:")),
    ('c.GetAsync("a/" + id + "/b")', ("GET", "/a/:/b")), ('c.GetAsync(b ? "a/b" : "c/d")', "unresolved"),
    ('c.GetAsync(url)', "unresolved"), ('c.GetAsync(obj.Url)', "silent"), ('c.GetAsync(Build())', "unresolved"),
    ('c.GetAsync(("a/b"))', "unresolved"), ('c.GetAsync()', "silent"), ('c.GetAsync(cancellationToken: ct)', "silent"),
    ('c.Get("a/b")', "silent"), ('GetAsync("a/b")', "silent"),
])
def test_httpclient_call_forms(exact, call, want):
    f = _http(exact, f"class C {{ async Task M() {{\n  await {call};\n}} }}\n", "C.cs")
    if want == "silent":  # `obj.Url` is a pending reference: a call site, no call and no count
        assert f.calls == () and f.notes == ()
    elif want == "unresolved":
        assert f.calls == () and f.sites == () and f.notes == ("calls_unresolved: 1",)
    elif want is None:
        assert f.calls == () and f.notes == ("calls_skipped: 1",)
    else:
        assert [(c.method, c.path, c.how, c.line) for c in f.calls] == [(*want, "client", 2)] and f.notes == ()


def test_a_path_with_no_literal_text_is_counted(exact):
    src = 'class C { void M() {\n  c.GetAsync($"{x}");\n  c.GetAsync(a + b);\n  c.GetAsync($"{a}{b}");\n  c.GetAsync(url);\n  c.GetAsync("");\n} }\n'
    f = _http(exact, src, "C.cs")
    assert f.calls == () and f.notes == ("calls_skipped: 4", "calls_unresolved: 1")  # `""` has no segment to match


def test_http_request_message_forms(exact):
    src = '''class C { void M() {
  new HttpRequestMessage(HttpMethod.Get, "/a/b");
  new System.Net.Http.HttpRequestMessage(System.Net.Http.HttpMethod.Post, $"/a/{id}");
  new HttpRequestMessage(HttpMethod.Patch, "a/" + x + "/c");
  new HttpRequestMessage(HttpMethod.Connect, "/d/e");
  new HttpRequestMessage(method, "/f/g");
  new HttpRequestMessage(new HttpMethod("PUT"), "/h/i");
  new HttpRequestMessage(HttpMethod.Get, uri);
  new HttpRequestMessage(HttpMethod.Get);
  new HttpRequestMessage { Method = HttpMethod.Get };
  new Other(HttpMethod.Get, "/j/k");
  c.SendAsync(new(HttpMethod.Get, "/l/m"));
} }
'''
    f = _http(exact, src, "C.cs")
    assert [(c.method, c.path, c.line) for c in f.calls] == [("GET", "/a/b", 2), ("POST", "/a/:", 3), ("PATCH", "/a/:/c", 4)]
    assert f.notes == ("calls_skipped: 1", "calls_unresolved: 1")  # Connect is no route method; `uri` is a plain name


def test_a_declared_call_keeps_no_secret_and_a_client_call_keeps_no_host(exact):
    src = ('class C { void M() { c.GetAsync("https://bot:s3cret@h:8080/v1/x?key=abc");\n'
           'c.GetAsync("https://h/services/T0123/B0456/XyZ8aBc9dEf0gHi1jKl2"); } }\n')
    f = _http(exact, src, "C.cs")
    assert [c.path for c in f.calls] == ["/v1/x", "/services/T0123/B0456/:"]
    assert "s3cret" not in json.dumps(gm.to_json(f))


def test_the_call_concatenation_boundary_is_sixteen_operands(exact):
    def facts(n: int):
        chain = " + ".join(['"/a/b"'] + ['"b"'] * (n - 1))
        return _http(exact, f"class C {{ void M() {{ c.GetAsync({chain}); }} }}\n", "C.cs")
    f = facts(16)
    assert [c.path for c in f.calls] == ["/a/b" + "b" * 15] and f.notes == ()
    over = facts(17)
    assert over.calls == () and over.notes == ("calls_skipped: 1",)


def test_a_long_call_chain_is_skipped_not_walked_deep(exact):
    chain = " + ".join(['"/a"'] * 5000)
    t0 = time.monotonic()
    f = _http(exact, f"class C {{ void M() {{ c.GetAsync({chain}); }} }}\n", "C.cs")
    assert time.monotonic() - t0 < LINEAR_S
    assert f.calls == () and f.notes == ("calls_skipped: 1",)


def test_an_interpolated_string_with_many_parts_is_skipped(exact):
    f = _http(exact, 'class C { void M() { c.GetAsync($"/a' + "{x}/b" * 40 + '"); } }\n', "C.cs")
    assert f.calls == () and f.notes == ("calls_skipped: 1",)


def test_a_huge_argument_list_on_a_call_is_read_boundedly(exact):
    args = ", ".join(["x"] * 20000)
    t0 = time.monotonic()
    f = _http(exact, f'class C {{ void M() {{ c.PostAsync("/a/b", {args}); }} }}\n', "C.cs")
    assert time.monotonic() - t0 < LINEAR_S
    assert [(c.method, c.path) for c in f.calls] == [("POST", "/a/b")]


def test_hostile_nesting_around_calls_is_linear_and_still_found(exact):
    deep = "c.GetAsync(" + "(" * 3000 + '"/a/b"' + ")" * 3000 + ');\nc.GetAsync("/c/d");\n'
    t0 = time.monotonic()
    f = _http(exact, f"class C {{ void M() {{ {deep} }} }}\n", "C.cs")
    assert time.monotonic() - t0 < LINEAR_S
    assert [c.path for c in f.calls] == ["/c/d"] and f.notes == ("calls_unresolved: 1",)  # a parenthesised path is no path expression


def test_a_file_of_many_calls_is_cut_at_the_cap(exact):
    src = "class C { void M() {\n" + "".join(f'c.GetAsync("/a/p{n}");\n' for n in range(gm.MAX_CALLS + 1)) + "} }\n"
    t0 = time.monotonic()
    f = _http(exact, src, "C.cs")
    assert time.monotonic() - t0 < 5 * LINEAR_S
    assert len(f.calls) == gm.MAX_CALLS and f.notes == ("calls_cut: 1",)


def test_refit_forms(exact):
    src = '''using Refit;
public interface IApi {
    [Get("/users/{id}")] Task<User> One(int id);
    [Post("/users")] Task Add(User u);
    [Put("/users/{id}/x")] Task A(int id);
    [Delete("users/{id}?force=true")] Task B(int id);
    [Patch("/p/q")] Task C();
    [Head("/h/i")] Task D();
    [Options("/o/p")] Task E();
    [Get] Task F();
    [Get(Routes.Users)] Task G();
    [Get("/{id}")] Task H(int id);
    [Headers("A: b")] Task I();
    Task J();
}
[Mine("/z/y")] public class NotAnInterface { [Get("/n/m")] public Task K() => null; }
'''
    f = _http(exact, src, "I.cs")
    assert f.routes == ()
    assert [(c.method, c.path, c.how, c.line) for c in f.calls] == [
        ("GET", "/users/:", "declared", 3), ("POST", "/users", "declared", 4), ("PUT", "/users/:/x", "declared", 5),
        ("DELETE", "/users/:", "declared", 6), ("PATCH", "/p/q", "declared", 7), ("HEAD", "/h/i", "declared", 8),
        ("OPTIONS", "/o/p", "declared", 9)]
    assert f.notes == ("calls_skipped: 2",)  # a constant path, and a path with no literal segment; `[Get]` has no path


def test_refit_needs_its_using(exact):
    src = 'public interface IApi { [Get("/users/{id}")] Task<User> One(int id); }\n'
    f = _http(exact, src, "I.cs")
    assert f.routes == () and f.calls == () and f.notes == ()
    f = _http(exact, "using Refit.HttpClientFactory;\n" + src, "I.cs")
    assert [(c.method, c.path, c.how) for c in f.calls] == [("GET", "/users/:", "declared")]


def test_a_refit_method_gives_at_most_sixteen_calls(exact):
    attrs = "".join(f'[Get("/a/p{i}")] ' for i in range(20))
    f = _http(exact, f"using Refit;\ninterface IApi {{ {attrs}Task X(); }}\n", "I.cs")
    assert len(f.calls) == 16 and f.notes == ("calls_skipped: 1",)


def test_a_refit_interface_is_found_nested_and_in_a_namespace(exact):
    src = 'using Refit;\nnamespace N { class Holder { public interface IApi { [Get("/a/b")] Task X(); } } }\n'
    assert [(c.path, c.how) for c in _http(exact, src, "I.cs").calls] == [("/a/b", "declared")]


def test_a_controller_and_a_client_in_one_file_give_both(exact):
    src = '''public class MixController : ControllerBase {
    [HttpGet("mix/{id}")] public async Task<int> Get(int id) { await _c.GetAsync($"/other/{id}/x"); return 1; }
}
'''
    f = _http(exact, src, "M.cs")
    assert [(r.method, r.path) for r in f.routes] == [("GET", "/mix/:")]
    assert [(c.method, c.path) for c in f.calls] == [("GET", "/other/:/x")]


# --- minimal APIs ---


MINIMAL = '''var app = builder.Build();
var api = app.MapGroup("/api"); var v1 = api.MapGroup("v1");
v1.MapGet("/orders/{id:int}", (int id, IOrderService s) => s.Find(id));
api.MapPost("/orders", OrderEndpoints.Create);
app.MapGroup("/admin").MapDelete("/orders/{id}", Remove);
app.MapMethods("/ping", new[] { "GET", "HEAD" }, () => "ok");
'''


def test_minimal_api_routes_and_handlers(exact):
    f = _http(exact, MINIMAL, "Program.cs")
    assert [(r.kind, r.method, r.path, r.name, r.handler) for r in f.routes] == [
        ("http", "GET", "/api/v1/orders/:", "", "$handler_3"),
        ("http", "POST", "/api/orders", "", "OrderEndpoints.Create"),
        ("http", "DELETE", "/admin/orders/:", "", "Remove"),
        ("http", "GET", "/ping", "", "$handler_6"),
        ("http", "HEAD", "/ping", "", "$handler_6")]
    assert [(r.line, r.signature) for r in f.routes][:2] == [(3, "GET /api/v1/orders/{id:int}"), (4, "POST /api/orders")]
    assert f.notes == ()


def test_a_minimal_api_lambda_in_a_method_names_its_scope(exact):
    src = 'class Api { void Wire(WebApplication app) {\n  app.MapGet("/x", () => 1);\n} }\n'
    (r,) = _http(exact, src, "Api.cs").routes
    assert r.handler == "Api.Wire.$handler_2"


def test_minimal_api_prefix_only_from_the_same_scope(exact):
    src = ('class P {\n'
           'static void A(WebApplication app) { var g = app.MapGroup("/a"); g.MapGet("/one", H); }\n'
           'static void B() { g.MapGet("/two", H); }\n'
           'static void C(WebApplication app) { var h = app.MapGroup("/c"); h = app.MapGroup("/d"); h.MapGet("/three", H); }\n'
           'static void D(string path) { app.MapGet(path, H); }\n'
           '}\n')
    f = _http(exact, src, "P.cs")
    assert [(r.path, r.handler) for r in f.routes] == [("/a/one", "H"), ("/two", "H"), ("/three", "H")]
    assert f.notes == ("routes_skipped: 2",)


def test_attribute_routes_have_no_handler_name(exact):
    routes = _http(exact, ASPNET).routes
    assert routes and all(r.handler == "" for r in routes)


def test_a_thousand_groups_are_bounded(exact):
    body = "".join(f'var g{i} = app.MapGroup("/g{i}");\n' for i in range(1000))
    start = time.monotonic()
    f = _http(exact, body + 'g999.MapGet("/x", H);\ng0.MapGet("/y", H);\n', "Big.cs")
    assert time.monotonic() - start < 2
    assert [r.path for r in f.routes] == ["/x", "/g0/y"]
    assert f.notes == ("routes_skipped: 936",)  # each group past the 64 kept; `g999` is one of them, so its route has no prefix


def test_attributes_stay_out_of_definitions_and_references(exact):
    f = _http(exact, ASPNET)
    assert [d.name for d in f.defs] == [
        "UsersController", "UsersController.One", "UsersController.Add", "UsersController.Live", "UsersController.Both",
        "UsersController.Area"]
    assert all("Http" not in d.signature and "Route" not in d.signature for d in f.defs)


def test_without_tree_sitter_there_are_no_routes_and_no_calls():
    f = graph_syntax.extract("U.cs", ASPNET.encode(), "csharp")
    assert f.notes == ("no_grammar",) and f.routes == () and f.calls == ()


def test_the_csharp_http_reader_imports_only_the_standard_library_and_the_graph_vocabulary():
    import agentflow.graph_http_csharp as hc

    with open(hc.__file__, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    assert not any("yaml" in line or "tree_sitter" in line for line in lines)
    engine = [line for line in lines if line.startswith(("from agentflow", "import agentflow"))]
    assert engine == ["from agentflow.graph_bind import (", "from agentflow.graph_http import (",
                      "from agentflow.graph_model import (", "from agentflow.graph_paths_csharp import ("]
    with open(graph_syntax.__file__.replace("graph_syntax.py", "graph_syntax_csharp.py"), encoding="utf-8") as fh:
        assert "from agentflow.graph_http_csharp import read as read_http" in fh.read().splitlines()


def test_the_csharp_path_reader_imports_only_the_standard_library_and_the_graph_vocabulary():
    import agentflow.graph_paths_csharp as pc

    with open(pc.__file__, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    assert not any("yaml" in line or "tree_sitter" in line for line in lines)
    engine = [line for line in lines if line.startswith(("from agentflow", "import agentflow"))]
    assert sorted(line.split(" import")[0] for line in engine) == ["from agentflow.graph_http", "from agentflow.graph_model"]


def ref(name: str) -> Part:
    return Part("ref", name)


HOLE = Part("hole", "")

ACTION_URL = '''namespace Shop.Urls {
  public static class ActionUrl {
    public const string API_Product = "Product";
    public const string Product_X_ListByIds = "/v1/x/listbyids?{0}";
    public static readonly string Item = "/v1/x/" + "item/{0}";
    public const string Verbatim = @"/v1/x/verbatim";
    public const string Mime = "application/json";
    public const string Key = "0123456789abcdef0123456789abcdef01234567";
    public const string Base = "https://u:p@h.example/v1/x";
    public static class Nested { public const string Deep = "/v1/x/deep"; }
  }
  public static class A { public static class Inner { public const string X = "/a/x"; } }
  public static class B { public static class Inner { public const string X = "/b/x"; } }
}
'''


def test_csharp_constants(exact):
    f = _http(exact, ACTION_URL, "ActionUrl.cs")
    assert {(c.name, c.value, c.shape) for c in f.consts} == {
        ("ActionUrl.Product_X_ListByIds", "/v1/x/listbyids", "path"),
        ("ActionUrl.Item", "/v1/x/item/:", "path"),
        ("ActionUrl.Verbatim", "/v1/x/verbatim", "path"),
        ("ActionUrl.Base", "/v1/x", "url"),
        ("Nested.Deep", "/v1/x/deep", "path")}  # Inner.X is defined twice: nothing


SERVICE = '''using Shop.Urls;
public class ProductService {
  private readonly HttpClient _http; private readonly UrlHelper _urls;
  public async Task A() { await _http.GetAsync(ActionUrl.Product_X_ListByIds); }
  public async Task B() { var url = ActionUrl.Item; await _http.PostAsync(url, null); }
  public async Task C(string args) { var url = _urls.GetFullLink(ActionUrl.API_Product, ActionUrl.Product_X_ListByIds, args); await _http.GetAsync(url); }
  public async Task D(string id) { await _http.GetAsync($"{ActionUrl.Base}/items/{id}"); }
}
'''


def test_pending_client_calls_become_sites(exact):
    f = _http(exact, SERVICE, "ProductService.cs")
    assert f.calls == ()
    assert set(f.sites) == {
        CallSite("", "GET", (Arg(0, (ref("ActionUrl.Product_X_ListByIds"),)),), 4),
        CallSite("", "POST", (Arg(0, (ref("ActionUrl.Item"),)),), 5),
        CallSite("", "GET", (Arg(0, (Part("helper", "ActionUrl.API_Product,ActionUrl.Product_X_ListByIds"),)),), 6),
        CallSite("", "GET", (Arg(0, (ref("ActionUrl.Base"), Part("text", "/items/"), HOLE)),), 7)}


def test_a_helper_invocation_records_no_site_of_its_own(exact):
    f = _http(exact, SERVICE, "ProductService.cs")
    assert all(s.name != "GetFullLink" for s in f.sites)


CALLER = '''public class Caller {
  private readonly ApiRequest _api;
  public async Task A() { await _api.CallAPIGetAsync(ActionUrl.Product_X_ListByIds); }
  public async Task B() { await _api.CallAPIGetAsync("/v1/x/listbyids?id=1", 5); }
  public void C(string s) { Log(s); Log("hello"); Log(name: ActionUrl.Item); }
}
'''


def test_non_client_invocations_record_sites(exact):
    f = _http(exact, CALLER, "Caller.cs")
    assert set(f.sites) == {
        CallSite("CallAPIGetAsync", "", (Arg(0, (ref("ActionUrl.Product_X_ListByIds"),)),), 3),
        CallSite("CallAPIGetAsync", "", (Arg(0, (Part("text", "/v1/x/listbyids"),)), Arg(1, (HOLE,))), 4)}


PLAIN = '''public class P {
  private readonly HttpClient _http;
  public async Task A(string uri) { await _http.GetAsync(uri); }
  public async Task B() { var u = ActionUrl.Item; u = Other(); await _http.GetAsync(u); }
  public async Task C(string[] a) { await _http.GetAsync(a[0]); }
  public async Task D() { await _http.GetAsync(unknownName); }
}
'''


def test_a_plain_variable_now_counts_unresolved(exact):
    f = _http(exact, PLAIN, "P.cs")
    assert f.sites == () and f.calls == ()
    # A forwards its parameter, so it is a wrapper and counts nothing; B (a reassigned local), C (an element) and D (a name) count
    assert [w.name for w in f.wrappers] == ["A"]
    assert "calls_unresolved: 3" in f.notes and not any(n.startswith("calls_skipped") for n in f.notes)


@pytest.mark.parametrize("change", [
    "u += \"x\";", "u++;", "Fill(ref u);", "Fill(out u);", "foreach (var u in all) { }", "string u = \"/a/b\";",
    "Func<string, int> f = u => 1;", "if (z is string u) { }", "{ string u = \"/z/y\"; }"])
def test_a_local_that_is_changed_or_bound_again_is_no_local(exact, change):
    src = f'class L {{ async Task M(HttpClient c, string z, string[] all) {{\n  var u = ActionUrl.Item;\n  {change}\n  await c.GetAsync(u);\n}} }}\n'
    f = _http(exact, src, "L.cs")
    assert f.sites == () and f.calls == () and f.notes == ("calls_unresolved: 1",)


def test_a_local_function_does_not_see_the_locals_of_its_method(exact):
    src = ('class L { async Task M(HttpClient c) {\n  var u = ActionUrl.Item;\n'
           '  async Task Inner() { await c.GetAsync(u); }\n  await c.GetAsync(u);\n} }\n')
    f = _http(exact, src, "L.cs")
    assert f.sites == (CallSite("", "GET", (Arg(0, (ref("ActionUrl.Item"),)),), 4),)
    assert f.notes == ("calls_unresolved: 1",)


def test_a_local_bound_to_a_literal_is_a_finished_call_and_a_local_of_a_local_is_a_hole(exact):
    src = ('class L { async Task M(HttpClient c) {\n'
           '  var a = "/v1/a/b";\n  await c.GetAsync(a);\n'
           '  var b = a;\n  await c.GetAsync(b);\n} }\n')
    f = _http(exact, src, "L.cs")
    assert [(c.method, c.path, c.line) for c in f.calls] == [("GET", "/v1/a/b", 3)]
    assert f.notes == ("calls_unresolved: 1",)


def test_a_same_file_constant_of_the_enclosing_type_is_a_bare_reference(exact):
    src = ('class S { const string Root = "/v1/r"; async Task M(HttpClient c) {\n'
           '  await c.GetAsync(Root);\n  await c.GetAsync(Elsewhere);\n} }\n')
    f = _http(exact, src, "S.cs")
    assert f.sites == (CallSite("", "GET", (Arg(0, (ref("S.Root"),)),), 2),)
    assert f.notes == ("calls_unresolved: 1",)


def test_a_request_message_with_a_pending_path_is_a_site_at_index_one(exact):
    src = 'class R { void M() { new HttpRequestMessage(HttpMethod.Put, ActionUrl.Item); } }\n'
    f = _http(exact, src, "R.cs")
    assert f.sites == (CallSite("", "PUT", (Arg(1, (ref("ActionUrl.Item"),)),), 1),)


def test_a_named_argument_records_no_wrapper_site_and_a_named_client_path_is_counted(exact):
    src = ('class Q { async Task M(HttpClient c, string u) {\n'
           '  Log(name: ActionUrl.Item);\n  await c.GetAsync(requestUri: u);\n} }\n')
    f = _http(exact, src, "Q.cs")
    assert f.sites == () and f.notes == ("calls_unresolved: 1",)


API_REQUEST = '''public class ApiRequest {
  private readonly HttpClient _client; private readonly string _base;
  public async Task<string> CallAPIGetAsync(string pURI) { var r = await _client.GetAsync(pURI); return await r.Content.ReadAsStringAsync(); }
  public Task CallAPIPostAsync(string pURI, object body = null) => _client.PostAsync($"{_base}{pURI}", body);
  public Task Suffix(string p) => _client.GetAsync(p + "/x");
  public Task Inner(string p) => _client.GetAsync(Encode(p));
  public Task Many(params string[] p) => _client.GetAsync(p[0]);
  public Task Local(string p) { var u = $"{_base}{p}"; return _client.DeleteAsync(u); }
  public Task Msg(string p) => _client.SendAsync(new HttpRequestMessage(HttpMethod.Put, p));
  public static Task Ext(this HttpClient c, string p) => c.GetAsync(p);
}
'''


def test_csharp_wrappers(exact):
    f = _http(exact, API_REQUEST, "ApiRequest.cs")
    assert {(w.name, w.index, w.min_args, w.max_args, w.verb) for w in f.wrappers} == {
        ("CallAPIGetAsync", 0, 1, 1, "GET"), ("CallAPIPostAsync", 0, 1, 2, "POST"),
        ("Local", 0, 1, 1, "DELETE"), ("Msg", 0, 1, 1, "PUT")}
    assert {w.name: w.line for w in f.wrappers} == {"CallAPIGetAsync": 3, "CallAPIPostAsync": 4, "Local": 8, "Msg": 9}


def test_the_forwarding_call_is_neither_a_call_nor_a_count(exact):
    f = _http(exact, API_REQUEST, "ApiRequest.cs")
    assert [(c.method, c.path) for c in f.calls] == [("GET", "/x")]   # Suffix: K3c's hole + text, as before
    assert f.sites == ()
    assert "calls_unresolved: 2" in f.notes   # Inner (a helper with no chain argument) and Many (an element access); Ext forwards, so it counts nothing


def test_wrappers_are_cut_with_a_note(exact):
    methods = "".join(f"Task W{i}(string p) => _c.GetAsync(p);\n" for i in range(gm.MAX_WRAPPERS + 3))
    f = _http(exact, "class W { HttpClient _c;\n" + methods + "}\n", "W.cs")
    assert len(f.wrappers) == gm.MAX_WRAPPERS and "wrappers_cut: 3" in f.notes


@pytest.mark.parametrize("body", [
    "Task M(string p, string q) { _c.GetAsync(p); return _c.PostAsync(q, null); }",  # two forwarding calls disagree
    "Task M(string p, string q) { _c.GetAsync(p); return _c.GetAsync(q); }",         # ... on the index
    "Task M(string p = \"/x\") => _c.GetAsync(p);",                                    # a defaulted path parameter
    "Task M(string p) => _c.GetAsync(requestUri: p);",                                 # a named argument has no position
    "Task M(string p, string a, string b, string c, string d, string e, string f, string g, string h, string i) => _c.GetAsync(p);",
])
def test_a_method_that_is_no_wrapper_gives_none(exact, body):
    f = _http(exact, "class W { HttpClient _c;\n" + body + "\n}\n", "W.cs")
    assert f.wrappers == ()


def test_a_wrapper_forwards_after_leading_references_only(exact):
    src = ('class W { HttpClient _c; const string Root = "/v1";\n'
           '  Task A(string p) => _c.GetAsync(Root + p);\n'
           '  Task B(string p) => _c.GetAsync("/v1" + p);\n'
           '  Task C(string p) => _c.GetAsync($"/v1/{p}");\n}\n')
    f = _http(exact, src, "W.cs")
    assert [(w.name, w.index) for w in f.wrappers] == [("A", 0)]


def test_the_wrapper_index_is_the_parameter_position(exact):
    src = 'class W { HttpClient _c; Task M(int id, string p, object b = null) => _c.PutAsync(p, b); }\n'
    f = _http(exact, src, "W.cs")
    assert [(w.name, w.index, w.min_args, w.max_args, w.verb) for w in f.wrappers] == [("M", 1, 2, 3, "PUT")]


def test_ten_thousand_constants_are_cut_with_a_note(exact):
    body = "".join(f'public const string C{i} = "/v1/c{i}";\n' for i in range(N))
    t0 = time.monotonic()
    f = _http(exact, "public static class K {\n" + body + "}\n", "K.cs")
    assert time.monotonic() - t0 < 5 * LINEAR_S
    assert len(f.consts) == gm.MAX_CONSTS and f"consts_cut: {N - gm.MAX_CONSTS}" in f.notes


def test_one_huge_plus_initializer_used_many_times_is_linear(exact):
    # the initializer is over the operand cap, so each use is unreadable: it must cost a bounded step, not its size
    big = " + ".join(['"/a"'] * 2500)
    calls = "".join("  await c.GetAsync(u);\n" for _ in range(800))
    src = f"class U {{ async Task M(HttpClient c) {{\n  var u = {big};\n{calls}}} }}\n"
    t0 = time.monotonic()
    f = _http(exact, src, "U.cs")
    assert time.monotonic() - t0 < 5 * LINEAR_S
    assert f.sites == () and f.calls == ()


def test_a_huge_plus_chain_in_a_site_argument_is_cut_fast(exact):
    # each chain is 20000 operands deep, but the file stays under graph.max_file_kb's default (512 KB), the largest a
    # build hands the worker: a larger one spends the worker's PARSE_TIMEOUT_S on the tree walks, not on the site's cut
    big = " + ".join(['"/a"'] * 20000)
    src = "class U { void M() {\n" + "".join(f"  Call({big});\n" for _ in range(3)) + "} }\n"
    assert len(src.encode()) < 512 * 1024
    t0 = time.monotonic()
    f = _http(exact, src, "U.cs")
    assert time.monotonic() - t0 < 5 * LINEAR_S and f.sites == ()


def test_a_huge_argument_list_records_no_site(exact):
    src = "class H { void M() { F(" + ", ".join(["ActionUrl.Item"] * 100_000) + "); } }\n"
    t0 = time.monotonic()
    f = _http(exact, src, "H.cs")
    assert time.monotonic() - t0 < 5 * LINEAR_S and f.sites == ()


# --- dependency injection, mediator handlers and EF Core entity sets (Task 6) ---


def _wires(exact, src: str) -> list[tuple[str, str, str]]:
    return [(w.how, w.src, w.dst) for w in _http(exact, src).wires]


def test_register_wires(exact):
    src = ('class Startup { void Configure(IServiceCollection services) {\n'
           '    services.AddScoped<IOrderService, OrderService>();\n'
           '    services.AddSingleton(typeof(IClock), typeof(SystemClock));\n'
           '    services.AddScoped<OrderService>();\n'
           '    services.AddScoped<Foo, Foo>();\n'
           '} }\n')
    f = _http(exact, src)
    assert [(w.how, w.src, w.dst, w.line) for w in f.wires] == [
        ("register", "IOrderService", "OrderService", 2), ("register", "IClock", "SystemClock", 3),
        ("register", "Foo", "Foo", 5)]
    assert f.notes == ()


def test_register_wires_by_method_name_and_receiver(exact):
    src = ('class S { void C() {\n'
           '    b.Services.TryAddTransient<IA, A>();\n'
           '    services.AddHttpClient<IB, B>();\n'
           '    services.AddOther<IC, C>();\n'
           '    services.AddScoped(typeof(IRepo<>), typeof(Repo<>));\n'
           '    services.AddScoped(typeof(ID), sp => new D());\n'
           '    services.AddSingleton<Acme.IE, Acme.E>();\n'
           '    AddScoped<IF, F>();\n'
           '} }\n')
    assert _wires(exact, src) == [
        ("register", "IA", "A"), ("register", "IB", "B"), ("register", "IRepo", "Repo"), ("register", "Acme.IE", "Acme.E")]


def test_handles_wires(exact):
    src = ('class PlaceOrderHandler : IRequestHandler<PlaceOrder, OrderDto> {\n'
           '    public Task<OrderDto> Handle(PlaceOrder r, CancellationToken c) { return null; }\n'
           '}\n'
           'class NoHandle : IRequestHandler<Cancel, Unit> { }\n'
           'class Told : INotificationHandler<OrderPlaced> { public Task Handle(OrderPlaced n, CancellationToken c) => null; }\n'
           'class Many : IRequestHandler<A, B, C> { }\n'
           'class Plain : IRequestHandler { }\n'
           'class Other : IHandler<X, Y> { }\n')
    f = _http(exact, src)
    assert [(w.how, w.src, w.dst, w.line) for w in f.wires] == [
        ("handles", "PlaceOrder", "PlaceOrderHandler.Handle", 1), ("handles", "Cancel", "NoHandle", 4),
        ("handles", "OrderPlaced", "Told.Handle", 5)]


def test_a_nested_handler_is_named_through_its_outer_type(exact):
    src = ('class Outer { class H : IRequestHandler<Q, R> { public R Handle(Q q) => null; } }\n')
    assert _wires(exact, src) == [("handles", "Q", "Outer.H.Handle")]


def test_entity_wires(exact):
    src = ('class ShopDb : DbContext {\n'
           '    public DbSet<Order> Orders { get; set; }\n'
           '    public DbSet<Line> Lines => Set<Line>();\n'
           '    public DbSet<Tag> Tags, More;\n'
           '    public List<Order> Not { get; set; }\n'
           '}\n'
           'class Idy : IdentityDbContext<User> { public DbSet<Role> Roles { get; set; } }\n'
           'class NotDb { public DbSet<Order> Orders { get; set; } }\n')
    assert _wires(exact, src) == [
        ("entity", "ShopDb.Orders", "Order"), ("entity", "ShopDb.Lines", "Line"), ("entity", "ShopDb.Tags", "Tag"),
        ("entity", "ShopDb.More", "Tag"), ("entity", "Idy.Roles", "Role")]


def test_view_wires_come_before_these(exact):
    src = ('class HomeController : Controller { IActionResult I() { return View(); } }\n'
           'class S { void C() { services.AddScoped<IA, A>(); } }\n')
    assert _wires(exact, src) == [("view", "HomeController.I", ""), ("register", "IA", "A")]


def test_a_wire_name_the_model_would_refuse_is_dropped_and_counted(exact):
    src = ('class S { void C() { services.AddScoped<string, A>(); services.AddScoped<int[], B>(); '
           'services.AddScoped<IA, A>(); } }\n')
    f = _http(exact, src)
    assert [(w.src, w.dst) for w in f.wires] == [("IA", "A")]
    assert f.notes == ("wires_skipped: 2",)


def test_a_hostile_registration_file_is_bounded(exact):
    body = "".join(f"services.AddScoped<I{i}, T{i}>();\n" for i in range(10000))
    start = time.monotonic()
    f = _http(exact, f"class S {{ void C() {{\n{body}}} }}\n", "Big.cs")
    assert time.monotonic() - start < 3
    assert len(f.wires) == gm.MAX_WIRES and (f.wires[0].src, f.wires[-1].src) == ("I0", f"I{gm.MAX_WIRES - 1}")
    assert f"cut wires from 10000 to {gm.MAX_WIRES}" in f.notes


# --- K9e: EF Core model snapshots and `[Table]` ---------------------------------------------------------------------------------

EFCORE = Path(__file__).parent / "fixtures" / "graph" / "k9e-efcore"


def _efcore(exact, rel: str, name: str | None = None) -> gm.Facts:
    return _http(exact, (EFCORE / rel).read_bytes(), name or rel)


def test_model_snapshot_gives_tables_and_fks(exact):
    f = _efcore(exact, "Data/Migrations/ShopContextModelSnapshot.cs")
    assert {(t.name, t.model) for t in f.tables} == {("Invoices", "Invoice"), ("Payments", "Payment")}
    assert {(k.src, k.dst) for k in f.fks} == {("Payment", "Invoice")}


def test_a_snapshot_shape_in_another_file_is_not_read(exact):
    body = (EFCORE / "Data/Migrations/ShopContextModelSnapshot.cs").read_bytes()
    f = _http(exact, body, "Data/Other.cs")  # the same body under a file name that is not `*ModelSnapshot.cs`
    assert f.tables == () and f.fks == ()


def test_a_snapshot_file_whose_class_has_no_model_snapshot_base_is_not_read(exact):
    body = (EFCORE / "Data/Migrations/ShopContextModelSnapshot.cs").read_bytes().replace(b": ModelSnapshot", b": Plain")
    f = _http(exact, body, "Data/Migrations/ShopContextModelSnapshot.cs")
    assert f.tables == () and f.fks == ()


def test_the_snapshot_readers_notes_reach_the_facts(exact):
    body = (EFCORE / "Data/Migrations/ShopContextModelSnapshot.cs").read_bytes().replace(b'b.ToTable("Payments");', b"")
    f = _http(exact, body, "Data/Migrations/ShopContextModelSnapshot.cs")
    assert [t.name for t in f.tables] == ["Invoices"] and "schema: 1 entities with no table skipped" in f.notes


def test_table_attribute_wire_needs_its_using(exact):
    f = _efcore(exact, "Models/Invoice.cs")
    assert [(w.how, w.src, w.dst) for w in f.wires if w.how == "table"] == [("table", "Shop.Models.Invoice", "invoices")]
    bare = (EFCORE / "Models/Invoice.cs").read_bytes().replace(b"using System.ComponentModel.DataAnnotations.Schema;", b"")
    assert not [w for w in _http(exact, bare, "M.cs").wires if w.how == "table"]


def test_table_attribute_forms(exact):
    src = ('using System.ComponentModel.DataAnnotations.Schema;\nnamespace N;\n'
           '[Table("a")] class A { }\n'
           '[TableAttribute("b", Schema = "s")] class B { }\n'
           '[Table(Name)] class C { }\n'
           '[Table("bad name")] class D { }\n'
           '[Table("")] class E { }\n'
           'class Outer { [Table("f")] class F { } }\n'
           '[Other("g")] class G { }\n')
    got = [(w.src, w.dst) for w in _http(exact, src).wires if w.how == "table"]
    assert got == [("N.A", "a"), ("N.B", "b"), ("N.Outer.F", "f")]


def test_a_table_name_outside_the_rule_is_dropped_and_never_stored(exact):
    src = 'using System.ComponentModel.DataAnnotations.Schema;\n[Table("a-b")] class A { }\n'
    f = _http(exact, src)
    assert not [w for w in f.wires if w.how == "table"]
    assert all("a-b" not in repr(x) for x in (f.wires, f.tables, f.notes))
