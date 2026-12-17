"""graph_resolve's K9a code edges for C#: `handled_by`, `calls`, `inherits`, `binds` and `stores`, and the references
pass beside them."""

from __future__ import annotations

import dataclasses

import pytest

from agentflow.graph_model import Action, Bind, Call, Convention, Def, Facts, Import, Ref, Route, Wire
from agentflow.graph_pages_csharp import DEFAULT_TEMPLATE
from agentflow.graph_resolve import derived_keys, provided, resolve, wanted
from agentflow.graph_resolve_routes import CONVENTION_FILES_MAX, HANDLER_WINDOW, convention_routes
from agentflow.graph_resolve_core import INHERIT_DEPTH, MAX_LOOKUPS, MAX_SAME_NAME, enclosing_type
from agentflow.tests.test_graph_resolve import Idx, _edges
from agentflow.tests.test_graph_resolve_jvm import CS, Counting


def _cs(package, imports=(), defs=(), refs=(), binds=(), routes=(), wires=(), calls=()):
    return Facts(lang="csharp", package=package, imports=tuple(imports), defs=tuple(defs), refs=tuple(refs),
                 binds=tuple(binds), routes=tuple(routes), wires=tuple(wires), calls=tuple(calls))


def _iface(name, line=1, end=50): return Def(name, "class", line, end, f"public interface {name}", "", True)
def _cls(name, line=1, end=50): return Def(name, "class", line, end, "", "", True)
def _meth(name, line=2, end=None): return Def(name, "method", line, end or line, "", "", True)
def _call(name, line, scope): return Ref(name, line, scope, "call")


def _kind(path, facts, files, kind):
    return sorted((s, d, c) for k, s, d, c in _edges(path, facts, Idx(files)) if k == kind)


def test_enclosing_type():
    own = {d.name: d for d in (_cls("Svc"), _cls("Svc.Inner", 3), _meth("Svc.Run", 5), _meth("Svc.Inner.Go", 6), _meth("Free", 9))}
    assert enclosing_type("Svc", own) == "Svc"
    assert enclosing_type("Svc.Run", own) == "Svc"
    assert enclosing_type("Svc.Inner.Go", own) == "Svc.Inner"
    assert enclosing_type("Free", own) == ""
    assert enclosing_type("", own) == ""
    assert enclosing_type("Nope.Run", own) == ""


def test_calls_through_this_and_a_bare_name():
    svc = _cs("App", defs=[_cls("Svc"), _meth("Svc.Run", 2, 5), _meth("Svc.Save", 6, 9)],
              refs=[_call("this.Save", 3, "Svc.Run"), _call("Save", 4, "Svc.Run")])
    _, edges = resolve("r", "Svc.cs", svc, Idx({"Svc.cs": svc}))
    got = [(e.src.split(":", 2)[2], e.dst.split(":", 2)[2], e.confidence) for e in edges if e.kind == "calls"]
    assert got == [("Svc.cs#Svc.Run", "Svc.cs#Svc.Save", "exact")]


def test_calls_through_a_typed_field_and_a_typed_parameter():
    files = {
        "Orders/IOrderService.cs": _cs("App.Orders", defs=[_cls("IOrderService"), _meth("IOrderService.Place")]),
        "Orders/PlaceOrder.cs": _cs("App.Orders", defs=[_cls("PlaceOrder"), _meth("PlaceOrder.Validate")]),
    }
    ctl = _cs("App.Web", imports=[Import("App.Orders", "*", "", 0, 1)], defs=[_cls("Ctl"), _meth("Ctl.Create", 3, 10)],
              binds=[Bind("Ctl", "_s", "IOrderService", (), "field", 3), Bind("Ctl.Create", "cmd", "PlaceOrder", (), "param", 5)],
              refs=[_call("_s.Place", 6, "Ctl.Create"), _call("cmd.Validate", 7, "Ctl.Create")])
    files["Web/Ctl.cs"] = ctl
    assert _kind("Web/Ctl.cs", ctl, files, "calls") == [
        ("Web/Ctl.cs#Ctl.Create", "Orders/IOrderService.cs#IOrderService.Place", "exact"),
        ("Web/Ctl.cs#Ctl.Create", "Orders/PlaceOrder.cs#PlaceOrder.Validate", "exact")]
    assert _kind("Web/Ctl.cs", ctl, files, "references") == []  # a receiver call makes no `references` edge


def test_a_local_shadows_a_field():
    files = {
        "OrderRepo.cs": _cs("App", defs=[_cls("OrderRepo"), _meth("OrderRepo.Get")]),
        "OrderCache.cs": _cs("App", defs=[_cls("OrderCache"), _meth("OrderCache.Get")]),
    }
    ctl = _cs("App", defs=[_cls("Ctl"), _meth("Ctl.Get", 4, 9)],
              binds=[Bind("Ctl", "orders", "OrderRepo", (), "field", 2), Bind("Ctl.Get", "orders", "OrderCache", (), "local", 5)],
              refs=[_call("orders.Get", 6, "Ctl.Get")])
    files["Ctl.cs"] = ctl
    assert _kind("Ctl.cs", ctl, files, "calls") == [("Ctl.cs#Ctl.Get", "OrderCache.cs#OrderCache.Get", "exact")]
    other = _cs("App", defs=[_cls("Ctl"), _meth("Ctl.Put", 4, 9)], binds=ctl.binds, refs=[_call("orders.Get", 6, "Ctl.Put")])
    files["Ctl.cs"] = other  # a method with no local sees the field
    assert _kind("Ctl.cs", other, files, "calls") == [("Ctl.cs#Ctl.Put", "OrderRepo.cs#OrderRepo.Get", "exact")]


def test_a_static_call_and_a_construct():
    files = {
        "Money.cs": _cs("App", defs=[_cls("Money"), _meth("Money.Of")]),
        "Receipt.cs": _cs("App", defs=[_cls("Receipt")]),
    }
    ep = _cs("App", defs=[_cls("Ep"), _meth("Ep.Post", 3, 9)],
             refs=[_call("Money.Of", 4, "Ep.Post"), Ref("Receipt", 5, "Ep.Post", "construct")])
    files["Ep.cs"] = ep
    assert _kind("Ep.cs", ep, files, "calls") == [
        ("Ep.cs#Ep.Post", "Money.cs#Money.Of", "exact"), ("Ep.cs#Ep.Post", "Receipt.cs#Receipt", "exact")]
    assert _kind("Ep.cs", ep, files, "references") == [  # the references pass is unchanged beside them
        ("Ep.cs#Ep.Post", "Money.cs#Money.Of", "heuristic"), ("Ep.cs#Ep.Post", "Receipt.cs#Receipt", "heuristic")]
    typed = _cs("App", defs=ep.defs, refs=[_call("Money", 4, "Ep.Post"), _call("Money.Nope", 5, "Ep.Post")])
    assert _kind("Ep.cs", typed, {**files, "Ep.cs": typed}, "calls") == []  # only `T.m` where `T.m` is a method


def test_an_inherited_method():
    files = {
        "Svc.cs": _cs("App", defs=[_cls("Svc"), _meth("Svc.Run", 3, 8)],
                      refs=[Ref("BaseSvc", 1, "Svc", "inherit"), _call("this.Log", 4, "Svc.Run"), _call("base.Log", 5, "Svc.Run")]),
        "BaseSvc.cs": _cs("App", defs=[_cls("BaseSvc"), _meth("BaseSvc.Log")]),
    }
    assert _kind("Svc.cs", files["Svc.cs"], files, "calls") == [("Svc.cs#Svc.Run", "BaseSvc.cs#BaseSvc.Log", "exact")]
    cycle = {
        "A.cs": _cs("App", defs=[_cls("A"), _meth("A.M", 3, 8)], refs=[Ref("B", 1, "A", "inherit"), _call("this.Nope", 4, "A.M"),
                                                                        _call("this.Deep", 5, "A.M")]),
        "B.cs": _cs("App", defs=[_cls("B")], refs=[Ref("C", 1, "B", "inherit")]),
        "C.cs": _cs("App", defs=[_cls("C"), _meth("C.Deep")], refs=[Ref("A", 1, "C", "inherit")]),
    }
    assert _kind("A.cs", cycle["A.cs"], cycle, "calls") == [("A.cs#A.M", "C.cs#C.Deep", "exact")]  # two levels up; Nope ends


def test_a_base_call_skips_the_own_type_and_the_depth_is_bounded():
    files = {"Svc.cs": _cs("App", defs=[_cls("Svc"), _meth("Svc.Log", 2), _meth("Svc.Run", 3, 8)],
                           refs=[Ref("BaseSvc", 1, "Svc", "inherit"), _call("base.Log", 4, "Svc.Run"), _call("this.Log", 5, "Svc.Run")]),
             "BaseSvc.cs": _cs("App", defs=[_cls("BaseSvc"), _meth("BaseSvc.Log")])}
    assert _kind("Svc.cs", files["Svc.cs"], files, "calls") == [
        ("Svc.cs#Svc.Run", "BaseSvc.cs#BaseSvc.Log", "exact"), ("Svc.cs#Svc.Run", "Svc.cs#Svc.Log", "exact")]  # base.Log and this.Log
    chain = {f"T{i}.cs": _cs("App", defs=[_cls(f"T{i}")], refs=[Ref(f"T{i + 1}", 1, f"T{i}", "inherit")])
             for i in range(1, INHERIT_DEPTH + 2)}
    chain["T0.cs"] = _cs("App", defs=[_cls("T0"), _meth("T0.M", 3, 8)], refs=[Ref("T1", 1, "T0", "inherit"), _call("this.Far", 4, "T0.M")])
    last = f"T{INHERIT_DEPTH + 1}"
    chain[f"{last}.cs"] = _cs("App", defs=[_cls(last), _meth(f"{last}.Far")])
    assert _kind("T0.cs", chain["T0.cs"], chain, "calls") == []  # Far is one level past INHERIT_DEPTH
    near = f"T{INHERIT_DEPTH}"
    chain[f"{near}.cs"] = _cs("App", defs=[_cls(near), _meth(f"{near}.Far")], refs=[Ref(last, 1, near, "inherit")])
    assert _kind("T0.cs", chain["T0.cs"], chain, "calls") == [("T0.cs#T0.M", f"{near}.cs#{near}.Far", "exact")]  # the last level


def test_partial_type_members():
    biller = _cs("Acme", defs=[_cls("Biller"), _meth("Biller.Bill", 3, 8)], refs=[_call("this.Audit", 4, "Biller.Bill")])
    one = {"Biller.cs": biller, "Biller.Audit.cs": _cs("Acme", defs=[_cls("Biller"), _meth("Biller.Audit")])}
    assert _kind("Biller.cs", biller, one, "calls") == [("Biller.cs#Biller.Bill", "Biller.Audit.cs#Biller.Audit", "exact")]
    two = {**one, "Biller.Audit2.cs": _cs("Acme", defs=[_cls("Biller"), _meth("Biller.Audit")])}
    assert _kind("Biller.cs", biller, two, "calls") == [
        ("Biller.cs#Biller.Bill", "Biller.Audit.cs#Biller.Audit", "heuristic"),
        ("Biller.cs#Biller.Bill", "Biller.Audit2.cs#Biller.Audit", "heuristic")]
    own = _cs("Acme", defs=[_cls("Biller"), _meth("Biller.Bill", 3, 8), _meth("Biller.Audit", 9)], refs=biller.refs)
    assert _kind("Biller.cs", own, {**two, "Biller.cs": own}, "calls") == [  # the own file decides first
        ("Biller.cs#Biller.Bill", "Biller.cs#Biller.Audit", "exact")]


def test_ambiguous_and_unresolved_make_no_call():
    many = {f"p{i}/Dup.cs": _cs("App", defs=[_cls("Dup"), _meth("Dup.M")]) for i in range(MAX_SAME_NAME + 1)}
    ctl = _cs("App.Web", imports=[Import("App", "*", "", 0, 1)], defs=[_cls("Ctl"), _meth("Ctl.Go", 3, 8)],
              binds=[Bind("Ctl", "_d", "Dup", (), "field", 2), Bind("Ctl", "_s", "Missing", (), "field", 2)],
              refs=[_call("_d.M", 4, "Ctl.Go"), _call("_s.Place", 5, "Ctl.Go")])
    files = {**many, "Ctl.cs": ctl}
    got = _edges("Ctl.cs", ctl, Idx(files))
    assert not [e for e in got if e[0] in ("calls", "references")]
    capped = {k: v for k, v in list(many.items())[:MAX_SAME_NAME]}
    assert len([e for e in _edges("Ctl.cs", ctl, Idx({**capped, "Ctl.cs": ctl})) if e[0] == "calls"]) == MAX_SAME_NAME


def test_inherits():
    files = {"BaseSvc.cs": _cs("App", defs=[_cls("BaseSvc")]), "IAudited.cs": _cs("App", defs=[_cls("IAudited")])}
    svc = _cs("App", defs=[_cls("Svc")], refs=[Ref("BaseSvc", 1, "Svc", "inherit"), Ref("IAudited", 1, "Svc", "inherit")])
    assert _kind("Svc.cs", svc, {**files, "Svc.cs": svc}, "inherits") == [
        ("Svc.cs#Svc", "BaseSvc.cs#BaseSvc", "exact"), ("Svc.cs#Svc", "IAudited.cs#IAudited", "exact")]
    both = {**files, "BaseSvc2.cs": _cs("App", defs=[_cls("BaseSvc")]), "Svc.cs": svc}
    assert _kind("Svc.cs", svc, both, "inherits")[0] == ("Svc.cs#Svc", "BaseSvc.cs#BaseSvc", "heuristic")


def test_an_inherited_field_is_a_receiver():
    files = {
        "Base.cs": _cs("App.Base", defs=[_cls("ApiBase")], binds=[Bind("ApiBase", "Mediator", "IMediator", (), "field", 3)]),
        "IMediator.cs": _cs("App.Base", defs=[_cls("IMediator"), _meth("IMediator.Send")]),
    }
    ctl = _cs("App.Web", imports=[Import("App.Base", "*", "", 0, 1)], defs=[_cls("OrdersCtl"), _meth("OrdersCtl.Get", 3, 8)],
              refs=[Ref("ApiBase", 1, "OrdersCtl", "inherit"), _call("Mediator.Send", 4, "OrdersCtl.Get")])
    files["Ctl.cs"] = ctl
    assert _kind("Ctl.cs", ctl, files, "calls") == [("Ctl.cs#OrdersCtl.Get", "IMediator.cs#IMediator.Send", "exact")]


def test_a_chained_receiver_follows_the_member_types():
    files = {
        "Svc.cs": _cs("App", defs=[_cls("Svc")], binds=[Bind("Svc", "Repo", "OrderRepo", (), "field", 2)]),
        "OrderRepo.cs": _cs("App", defs=[_cls("OrderRepo"), _meth("OrderRepo.Save")]),
    }
    ctl = _cs("App", defs=[_cls("Ctl"), _meth("Ctl.Go", 3, 8)], binds=[Bind("Ctl", "_svc", "Svc", (), "field", 2)],
              refs=[_call("_svc.Repo.Save", 4, "Ctl.Go"), _call("this._svc.Repo.Save", 5, "Ctl.Go"), _call("_svc.Nope.Save", 6, "Ctl.Go")])
    files["Ctl.cs"] = ctl
    assert _kind("Ctl.cs", ctl, files, "calls") == [("Ctl.cs#Ctl.Go", "OrderRepo.cs#OrderRepo.Save", "exact")]


def test_a_supertype_is_resolved_in_its_own_files_scope():
    files = {
        "Other/Repo.cs": _cs("Other", defs=[_cls("Repo"), _meth("Repo.Log")]),
        "Base/Svc.cs": _cs("Base", imports=[Import("Other", "*", "", 0, 1)], defs=[_cls("BaseSvc")],
                           refs=[Ref("Repo", 1, "BaseSvc", "inherit")]),
    }
    svc = _cs("App", imports=[Import("Base", "*", "", 0, 1)], defs=[_cls("Svc"), _meth("Svc.Run", 3, 8)],
              refs=[Ref("BaseSvc", 1, "Svc", "inherit"), _call("this.Log", 4, "Svc.Run")])
    files["Svc.cs"] = svc  # Svc cannot see `Other`, but BaseSvc's file can
    assert _kind("Svc.cs", svc, files, "calls") == [("Svc.cs#Svc.Run", "Other/Repo.cs#Repo.Log", "exact")]


def test_handled_by_rules():
    cases = []
    ctl = _cs("App", defs=[_cls("Ctl"), _meth("Ctl.Get", 5, 9)], routes=[Route("http", "GET", "/x", "", 5, "GET /x", "")])
    cases.append((ctl, {}, [("Ctl.cs#http:GET:/x", "Ctl.cs#Ctl.Get", "exact")]))
    orphan = _cs("App", defs=[_meth("Orphan", 7, 9)], routes=[Route("http", "GET", "/o", "", 5, "GET /o", "")])
    cases.append((orphan, {}, [("Ctl.cs#http:GET:/o", "Ctl.cs#Orphan", "heuristic")]))
    far = _cs("App", defs=[_meth("Far", 5 + HANDLER_WINDOW + 1, 20)], routes=[Route("http", "GET", "/f", "", 5, "GET /f", "")])
    cases.append((far, {}, []))
    inline = _cs("App", defs=[_meth("Program.Main", 1, 9), Def("Program.Main.$handler_3", "function", 3, 3, "", "", False)],
                 routes=[Route("http", "GET", "/i", "", 3, "GET /i", "", "Program.Main.$handler_3")])
    cases.append((inline, {}, [("Ctl.cs#http:GET:/i", "Ctl.cs#Program.Main.$handler_3", "exact")]))
    top = _cs("App", defs=[Def("$handler_3", "function", 3, 3, "", "", False)],
              routes=[Route("http", "GET", "/t", "", 3, "GET /t", "", "$handler_3")])
    cases.append((top, {}, [("Ctl.cs#http:GET:/t", "Ctl.cs#$handler_3", "exact")]))
    ends = {"Orders/OrderEndpoints.cs": _cs("Acme.Orders", defs=[_cls("OrderEndpoints"), _meth("OrderEndpoints.Create")])}
    named = _cs("Acme.Api", imports=[Import("Acme.Orders", "*", "", 0, 1)], defs=[_meth("Program.Main", 1, 9)],
                routes=[Route("http", "POST", "/o", "", 4, "POST /o", "", "OrderEndpoints.Create")])
    cases.append((named, ends, [("Ctl.cs#http:POST:/o", "Orders/OrderEndpoints.cs#OrderEndpoints.Create", "exact")]))
    api = _cs("App", defs=[_cls("Api"), _meth("Api.Map", 3, 12), _meth("Api.Remove", 14, 16)],
              routes=[Route("http", "DELETE", "/r", "", 5, "DELETE /r", "", "Remove")])
    cases.append((api, {}, [("Ctl.cs#http:DELETE:/r", "Ctl.cs#Api.Remove", "exact")]))
    local = _cs("App", defs=[_cls("Api"), _meth("Api.Map", 3, 12)],
                routes=[Route("http", "DELETE", "/l", "", 5, "DELETE /l", "", "Local")])
    cases.append((local, {}, []))
    rpc = _cs("App", defs=[_meth("Svc.Say", 4, 6)], routes=[Route("rpc", "Say", "App.Svc/Say", "", 4, "rpc Say", "")])
    cases.append((rpc, {}, []))
    screen = _cs("App", defs=[_meth("Page.Show", 4, 6)], routes=[Route("screen", "", "/s", "", 4, "screen /s", "")])
    cases.append((screen, {}, [("Ctl.cs#screen:/s", "Ctl.cs#Page.Show", "exact")]))
    for facts, others, want in cases:
        got = _kind("Ctl.cs", facts, {**others, "Ctl.cs": facts}, "handled_by")
        assert got == want, (facts.routes, got)


def test_a_route_handler_in_an_unparsed_or_missing_type_makes_no_edge():
    named = _cs("Acme.Api", defs=[_meth("Program.Main", 1, 9)],
                routes=[Route("http", "POST", "/o", "", 4, "POST /o", "", "Nowhere.Create")])
    assert _kind("Api.cs", named, {"Api.cs": named}, "handled_by") == []


def test_references_are_unchanged():
    kinds = {"contains", "imports", "references"}
    for path, facts in CS.items():
        _, edges = resolve("r", path, facts, Idx(CS))
        assert {e.kind for e in edges} <= kinds, path  # facts with no `how` make none of the new kinds
    got = _edges("Billing/Api/Endpoint.cs", CS["Billing/Api/Endpoint.cs"], Idx(CS))
    assert {d for k, _, d, _ in got if k == "imports"} == {"Money/Money.cs#", "Core/Clock.cs#", "Core/Guard.cs#"}
    assert {(d, c) for k, s, d, c in got if k == "references"} == {
        ("Money/Money.cs#Money.Of", "heuristic"), ("Core/Clock.cs#Clock.Now", "heuristic"), ("Core/Guard.cs#Guard.NotNull", "heuristic"),
        ("Billing/Tax.cs#Tax", "heuristic"), ("Billing/Biller.cs#Biller.Bill", "heuristic"), ("Billing/Biller.Load.cs#Biller", "heuristic")}
    # the same files with each ref's `how` written read the same: only `this`, `base` and a bound receiver leave the pass
    hows = {}
    for path, facts in CS.items():
        refs = tuple(Ref(r.name, r.line, r.scope, "call" if "." in r.name else "type") for r in facts.refs)
        hows[path] = Facts(lang="csharp", package=facts.package, imports=facts.imports, defs=facts.defs, refs=refs)
    for path in CS:
        plain = {(k, s, d, c) for k, s, d, c in _edges(path, CS[path], Idx(CS)) if k in ("imports", "references")}
        said = {(k, s, d, c) for k, s, d, c in _edges(path, hows[path], Idx(hows)) if k in ("imports", "references")}
        assert said == plain, path


def test_a_decorate_ref_tries_the_attribute_name_first():
    files = {"Attr.cs": _cs("App", defs=[_cls("AuditAttribute")]), "Audit.cs": _cs("App", defs=[_cls("Audit")]),
             "Plain.cs": _cs("App", defs=[_cls("Plain")])}
    ctl = _cs("App", defs=[_cls("Ctl")], refs=[Ref("Audit", 1, "Ctl", "decorate"), Ref("Plain", 2, "Ctl", "decorate")])
    got = _kind("Ctl.cs", ctl, {**files, "Ctl.cs": ctl}, "references")
    assert got == [("Ctl.cs#Ctl", "Attr.cs#AuditAttribute", "heuristic"), ("Ctl.cs#Ctl", "Plain.cs#Plain", "heuristic")]
    typed = _cs("App", defs=[_cls("Ctl")], refs=[Ref("Audit", 1, "Ctl", "type")])
    assert _kind("Ctl.cs", typed, {**files, "Ctl.cs": typed}, "references") == [("Ctl.cs#Ctl", "Audit.cs#Audit", "heuristic")]


def test_coarse_facts_make_none_of_the_new_kinds():
    svc = _cs("App", defs=[_cls("Svc"), _meth("Svc.Run", 2, 5), _meth("Svc.Save", 6, 9)],
              refs=[_call("this.Save", 3, "Svc.Run"), Ref("Base", 1, "Svc", "inherit")],
              routes=[Route("http", "GET", "/x", "", 2, "GET /x", "")])
    _, edges = resolve("r", "Svc.cs", svc, Idx({"Svc.cs": svc}), coarse=True)
    assert {e.confidence for e in edges} == {"heuristic"}


def test_receiver_calls_spend_no_reference_lookup():
    def count(binds: int) -> int:
        files = {"Svc.cs": _cs("App", defs=[_cls("Svc"), _meth("Svc.M")])}
        ctl = _cs("App.Web", imports=[Import("App", "*", "", 0, 1)], defs=[_cls("Ctl"), _meth("Ctl.Go", 3, 9)],
                  binds=[Bind("Ctl", f"f{i}", "Svc", (), "field", 2) for i in range(binds)],
                  refs=[_call(f"f{i}.M", 4, "Ctl.Go") for i in range(binds)])
        idx = Counting({**files, "Ctl.cs": ctl})
        got = _edges("Ctl.cs", ctl, idx)
        assert ("calls", "Ctl.cs#Ctl.Go", "Svc.cs#Svc.M", "exact") in got
        return idx.asked

    assert count(1000) <= count(1)  # each head would be its own reference lookup if the pass did not skip it


def test_this_and_base_receivers_make_no_references_edge():
    svc = _cs("App", defs=[_cls("Svc"), _meth("Svc.Run", 2, 5), _meth("Svc.Save", 6, 9)],
              refs=[_call("this.Save", 3, "Svc.Run"), _call("base.Save", 4, "Svc.Run")])
    assert _kind("Svc.cs", svc, {"Svc.cs": svc}, "references") == []


@pytest.mark.parametrize("path", ["Billing/Api/Endpoint.cs", "Web/Page.cs"])
def test_every_key_resolve_asks_is_wanted_in_the_plain_facts(path):
    class Spy(Idx):
        asked: set[str] = set()

        def providers(self, key: str) -> list[str]:
            self.asked.add(key)
            return super().providers(key)

    spy = Spy(CS)
    spy.asked = set()
    resolve("r", path, CS[path], spy)
    want = wanted(path, CS[path])
    for key in spy.asked:
        _, lang, name = key.split(":", 2)
        assert key in want or f"ns:{lang}:{name.rpartition('.')[0]}" in want, key


def test_every_key_resolve_asks_is_wanted_for_the_k9_facts():
    """Every key asked is wanted or covered by a wanted `ns:` key, except those asked while `TypeScope` resolves a
    supertype's name in the supertype's own file (Decision 3, the accepted gap): that file's imports are not this
    file's wanted keys, so they are exempted by name as `wanted(<that file>)`."""
    class Spy(Idx):
        asked: set[str] = set()

        def providers(self, key: str) -> list[str]:
            self.asked.add(key)
            return super().providers(key)

    files = {
        "Other/Repo.cs": _cs("Other", defs=[_cls("Repo"), _meth("Repo.Log")]),
        "Base/Base.cs": _cs("Base", imports=[Import("Other", "*", "", 0, 1)], defs=[_cls("BaseSvc")],
                            refs=[Ref("Repo", 1, "BaseSvc", "inherit")], binds=[Bind("BaseSvc", "_r", "Repo", (), "field", 2)]),
        "Orders/IOrders.cs": _cs("App.Orders", defs=[_cls("IOrders"), _meth("IOrders.Place")]),
        "Orders/PlaceOrder.cs": _cs("App.Orders", defs=[_cls("PlaceOrder"), _meth("PlaceOrder.Validate")]),
        "Orders/OrderEndpoints.cs": _cs("App.Orders", defs=[_cls("OrderEndpoints"), _meth("OrderEndpoints.Create")]),
        "Money.cs": _cs("App", defs=[_cls("Money"), _meth("Money.Of")]),
        "Svc.Part.cs": _cs("App.Web", defs=[_cls("Svc"), _meth("Svc.Audit")]),
        "Attr.cs": _cs("App", defs=[_cls("AuditAttribute")]),
    }
    svc = _cs("App.Web", imports=[Import("Base", "*", "", 0, 1), Import("App.Orders", "*", "", 0, 2)],
              defs=[_cls("Svc"), _meth("Svc.Run", 3, 12)],
              binds=[Bind("Svc", "_o", "IOrders", (), "field", 2), Bind("Svc.Run", "cmd", "PlaceOrder", (), "param", 3)],
              refs=[Ref("BaseSvc", 1, "Svc", "inherit"), _call("this.Log", 4, "Svc.Run"), _call("this.Audit", 5, "Svc.Run"),
                    _call("_o.Place", 6, "Svc.Run"), _call("cmd.Validate", 7, "Svc.Run"), _call("Money.Of", 8, "Svc.Run"),
                    _call("_r.Log", 9, "Svc.Run"), Ref("Audit", 10, "Svc", "decorate"), Ref("Nowhere", 11, "Svc.Run", "construct")],
              routes=[Route("http", "POST", "/o", "", 4, "POST /o", "", "OrderEndpoints.Create")])
    files["Svc.cs"] = svc
    spy = Spy(files)
    spy.asked = set()
    _, edges = resolve("r", "Svc.cs", svc, spy)
    assert {e.kind for e in edges} >= {"calls", "inherits", "handled_by"}
    def covered(key: str, want: frozenset[str]) -> bool:
        _, lang, name = key.split(":", 2)
        return key in want or f"ns:{lang}:{name.rpartition('.')[0]}" in want

    want = wanted("Svc.cs", svc)
    exempt = wanted("Base/Base.cs", files["Base/Base.cs"])  # the keys asked in BaseSvc's file's scope
    unwanted = {k for k in spy.asked if not covered(k, want)}
    assert all(covered(k, exempt) for k in unwanted), {k for k in unwanted if not covered(k, exempt)}
    assert unwanted, "the fixture should exercise the exemption"


def _binds(resolved):
    return [(e.src.split(":", 2)[2], e.dst.split(":", 2)[2], e.confidence, e.origin) for e in resolved[1] if e.kind == "binds"]


def test_registration_binds():
    files = {
        "IOrderService.cs": _cs("App.Orders", defs=[_iface("IOrderService")]),
        "OrderService.cs": _cs("App.Svc", defs=[_cls("OrderService")]),
    }
    program = _cs("App", imports=[Import("App.Orders", "*", "", 0, 1), Import("App.Svc", "*", "", 0, 2)],
                  wires=[Wire("register", "IOrderService", "OrderService", 4)])
    assert _kind("Program.cs", program, files, "binds") == [
        ("IOrderService.cs#IOrderService", "OrderService.cs#OrderService", "exact")]
    selfish = _cs("App", imports=program.imports, wires=[Wire("register", "OrderService", "OrderService", 4)])
    assert _kind("Program.cs", selfish, files, "binds") == []
    unknown = _cs("App", imports=program.imports, wires=[Wire("register", "IOrderService", "Missing", 4)])
    assert _kind("Program.cs", unknown, files, "binds") == []


def test_several_types_of_one_name_make_heuristic_registration_binds():
    files = {"a/IRepo.cs": _cs("App", defs=[_iface("IRepo")]), "b/IRepo.cs": _cs("App", defs=[_iface("IRepo")]),
             "Repo.cs": _cs("App", defs=[_cls("Repo")])}
    program = _cs("App", wires=[Wire("register", "IRepo", "Repo", 4)])
    assert _kind("Program.cs", program, files, "binds") == [
        ("a/IRepo.cs#IRepo", "Repo.cs#Repo", "heuristic"), ("b/IRepo.cs#IRepo", "Repo.cs#Repo", "heuristic")]


def test_mediator_binds():
    files = {"PlaceOrder.cs": _cs("App.Orders", defs=[_cls("PlaceOrder")])}
    handler = _cs("App.Orders", defs=[_cls("PlaceOrderHandler"), _meth("PlaceOrderHandler.Handle", 3)],
                  wires=[Wire("handles", "PlaceOrder", "PlaceOrderHandler.Handle", 3)])
    assert _kind("PlaceOrderHandler.cs", handler, files, "binds") == [
        ("PlaceOrder.cs#PlaceOrder", "PlaceOrderHandler.cs#PlaceOrderHandler.Handle", "exact")]
    none = _cs("App.Orders", defs=[_cls("PlaceOrderHandler")], wires=[Wire("handles", "PlaceOrder", "PlaceOrderHandler.Handle", 3)])
    assert _kind("PlaceOrderHandler.cs", none, files, "binds") == []  # the handler is not a definition of this file


def _impl(i, package="App.Time", base="IClock", imports=()):
    name = f"Clock{i}"
    return f"Time/{name}.cs", _cs(package, imports=imports, defs=[_cls(name)], refs=[Ref(base, 1, name, "inherit")])


def test_implementations_bind_heuristically():
    clock = _cs("App.Time", defs=[_iface("IClock")])

    def got(*impls, extra=None):
        files = {"Time/IClock.cs": clock, **dict(impls), **(extra or {})}
        return _kind("Time/IClock.cs", clock, files, "binds")

    assert got(_impl(1)) == [("Time/IClock.cs#IClock", "Time/Clock1.cs#Clock1", "heuristic")]
    assert [d for _, d, _ in got(_impl(1), _impl(2))] == ["Time/Clock1.cs#Clock1", "Time/Clock2.cs#Clock2"]
    assert len(got(*[_impl(i) for i in range(MAX_SAME_NAME)])) == MAX_SAME_NAME
    assert got(*[_impl(i) for i in range(MAX_SAME_NAME + 1)]) == []
    # another IClock that this implementer neither imports nor shares a namespace with
    assert got(_impl(1, package="Other.Ns")) == []
    assert [d for _, d, _ in got(_impl(1, package="Other.Ns", imports=[Import("App.Time", "*", "", 0, 1)]))] == ["Time/Clock1.cs#Clock1"]
    assert [d for _, d, _ in got(_impl(1, package="Other.Ns", base="App.Time.IClock"))] == ["Time/Clock1.cs#Clock1"]
    assert got(_impl(1, package="Other.Ns", base="Elsewhere.IClock")) == []
    base =_cs("App.Time", defs=[_cls("Base")])
    sub = {"Time/Sub.cs": _cs("App.Time", defs=[_cls("Sub")], refs=[Ref("Base", 1, "Sub", "inherit")])}
    assert _kind("Time/Base.cs", base, {"Time/Base.cs": base, **sub}, "binds") == []  # a class that is not abstract binds nothing


def test_many_abstract_types_and_many_unrelated_implementers_read_each_file_once():
    names = [f"I{i}" for i in range(30)]
    many = _cs("App.Time", defs=[_iface(n) for n in names])
    # 1,200 files in unrelated namespaces, each inheriting every interface by its bare name: none qualifies
    others = {
        f"Other/C{j}.cs": _cs(f"Other.N{j}", defs=[_cls(f"C{j}")], refs=[Ref(n, 1, f"C{j}", "inherit") for n in names])
        for j in range(1_200)
    }

    class Reads(Counting):
        def __init__(self, facts):
            super().__init__(facts)
            self.reads: list[str] = []

        def facts(self, path):
            self.reads.append(path)
            return super().facts(path)

    idx = Reads({"Time/Many.cs": many, **others})
    got = [e for e in _edges("Time/Many.cs", many, idx) if e[0] == "binds"]
    assert got == []  # no implementer shares the namespace, imports it or writes it qualified
    assert len(idx.reads) == len(set(idx.reads)) <= 1_000  # one read per file, not one per interface and file


def test_an_abstract_class_binds_its_subclasses_and_an_implementer_in_the_same_file_counts():
    shape = Def("Shape", "class", 1, 9, "public abstract class Shape", "", True)
    both = _cs("App", defs=[shape, _cls("Circle", 10, 20)], refs=[Ref("Shape", 10, "Circle", "inherit")])
    assert _kind("Shape.cs", both, {"Shape.cs": both}, "binds") == [("Shape.cs#Shape", "Shape.cs#Circle", "heuristic")]


def test_registration_and_implementation_sit_side_by_side():
    iface = _cs("App", defs=[_iface("IOrderService")])
    impl = _cs("App", defs=[_cls("OrderService")], refs=[Ref("IOrderService", 1, "OrderService", "inherit")])
    program = _cs("App", wires=[Wire("register", "IOrderService", "OrderService", 4)])
    files = {"IOrderService.cs": iface, "OrderService.cs": impl, "Program.cs": program}
    idx = Idx(files)
    by_registration = _binds(resolve("r", "Program.cs", program, idx))
    by_implementation = _binds(resolve("r", "IOrderService.cs", iface, idx))
    assert by_registration == [("IOrderService.cs#IOrderService", "OrderService.cs#OrderService", "exact", "Program.cs")]
    assert by_implementation == [("IOrderService.cs#IOrderService", "OrderService.cs#OrderService", "heuristic", "IOrderService.cs")]


def test_stores_through_a_db_context_and_a_db_set():
    files = {
        "Order.cs": _cs("App", defs=[_cls("Order")]),
        "ShopDb.cs": _cs("App", defs=[_cls("ShopDb")], wires=[Wire("entity", "ShopDb.Orders", "Order", 5)]),
    }
    place = _meth("OrderService.Place", 3, 9)
    through_context = _cs("App", defs=[_cls("OrderService"), place], binds=[Bind("OrderService", "_db", "ShopDb", (), "field", 2)],
                          refs=[_call("_db.Orders.Add", 4, "OrderService.Place")])
    assert _kind("OrderService.cs", through_context, files, "stores") == [
        ("OrderService.cs#OrderService.Place", "Order.cs#Order", "heuristic")]
    through_set = _cs("App", defs=[_cls("OrderService"), place], binds=[Bind("OrderService", "_set", "DbSet", ("Order",), "field", 2)],
                      refs=[_call("_set.Add", 4, "OrderService.Place")])
    assert _kind("OrderService.cs", through_set, files, "stores") == [("OrderService.cs#OrderService.Place", "Order.cs#Order", "heuristic")]
    other_member = _cs("App", defs=through_context.defs, binds=through_context.binds, refs=[_call("_db.Other.Add", 4, "OrderService.Place")])
    assert _kind("OrderService.cs", other_member, files, "stores") == []  # no entity wire for `ShopDb.Other`
    not_a_set = _cs("App", defs=through_set.defs, binds=[Bind("OrderService", "_set", "List", ("Order",), "field", 2)],
                    refs=through_set.refs)
    assert _kind("OrderService.cs", not_a_set, files, "stores") == []
    no_arg = _cs("App", defs=through_set.defs, binds=[Bind("OrderService", "_set", "DbSet", (), "field", 2)], refs=through_set.refs)
    assert _kind("OrderService.cs", no_arg, files, "stores") == []


def test_an_entity_is_resolved_in_the_context_files_scope():
    files = {
        "Domain/Order.cs": _cs("Domain", defs=[_cls("Order")]),
        "Data/ShopDb.cs": _cs("Data", imports=[Import("Domain", "*", "", 0, 1)], defs=[_cls("ShopDb")],
                              wires=[Wire("entity", "ShopDb.Orders", "Order", 5)]),
    }
    svc = _cs("App", imports=[Import("Data", "*", "", 0, 1)], defs=[_cls("Svc"), _meth("Svc.Go", 3, 9)],
              binds=[Bind("Svc", "_db", "ShopDb", (), "field", 2)], refs=[_call("_db.Orders.Add", 4, "Svc.Go")])
    assert _kind("Svc.cs", svc, files, "stores") == [("Svc.cs#Svc.Go", "Domain/Order.cs#Order", "heuristic")]  # Svc cannot see Domain


def test_hostile_wiring():
    cycle_files = {"I.cs": _cs("App", defs=[_iface("I")]), "T.cs": _cs("App", defs=[_cls("T")])}
    cycle = _cs("App", wires=[Wire("register", "I", "T", 1), Wire("register", "T", "I", 2)])
    got = _kind("Program.cs", cycle, cycle_files, "binds")
    assert got == [("I.cs#I", "T.cs#T", "exact"), ("T.cs#T", "I.cs#I", "exact")]
    many = {f"impl/C{i}.cs": _cs("App", defs=[_cls(f"C{i}")], refs=[Ref("I", 1, f"C{i}", "inherit")]) for i in range(500)}
    iface = cycle_files["I.cs"]
    assert _kind("I.cs", iface, {**many, "I.cs": iface}, "binds") == []
    wires = [Wire("register", "I", "I", n) for n in range(100)] + [Wire("register", "I", "T", n) for n in range(100)]
    heavy = _cs("App", wires=wires)
    idx = Counting({**cycle_files, **many, "Program.cs": heavy})
    edges = [e for e in resolve("r", "Program.cs", heavy, idx)[1] if e.kind == "binds"]
    assert len(edges) == 1 and idx.asked <= MAX_LOOKUPS


def test_impl_keys_are_wanted_and_provided():
    clock = _cs("App.Time", defs=[_iface("IClock"), Def("IClock.Nested", "class", 3, 4, "public interface Nested", "", True),
                                  _cls("Plain"), Def("Shape", "class", 9, 10, "public abstract class Shape", "", True)])
    assert {k for k in wanted("IClock.cs", clock) if k.startswith("impl:")} == {
        "impl:csharp:IClock", "impl:csharp:Nested", "impl:csharp:Shape"}
    _, impl = _impl(1)
    assert provided("Clock1.cs", impl) >= {"impl:csharp:IClock"}
    qualified = _cs("Other", defs=[_cls("X")], refs=[Ref("App.Time.IClock", 1, "X", "inherit"), Ref("Other", 2, "X", "type")])
    assert {k for k in provided("X.cs", qualified) if k.startswith("impl:")} == {"impl:csharp:IClock"}
    plain = _cs("Other", defs=[_cls("Y")], refs=[Ref("IClock", 1, "Y", "type")])
    assert not [k for k in provided("Y.cs", plain) if k.startswith("impl:")]  # only a base list provides it
    changed = _cs("App.Time", defs=[_cls("Clock1")], refs=[Ref("IClock", 1, "Clock1", "inherit")])
    unrelated = _cs("App.Time", defs=[_cls("Clock1")], refs=[Ref("IOther", 1, "Clock1", "inherit")])
    assert wanted("IClock.cs", clock) & provided("Clock1.cs", changed)  # a base list that gains IClock re-resolves the interface
    assert not wanted("IClock.cs", clock) & {k for k in provided("Clock1.cs", unrelated) if k.startswith("impl:")}

    class Spy(Idx):
        asked: set[str] = set()

        def providers(self, key: str) -> list[str]:
            self.asked.add(key)
            return super().providers(key)

    files = {"IClock.cs": clock, "Clock1.cs": changed}
    spy = Spy(files)
    spy.asked = set()
    resolve("r", "IClock.cs", clock, spy)
    assert "impl:csharp:IClock" in spy.asked
    assert spy.asked <= wanted("IClock.cs", clock) | {k for k in spy.asked if k.startswith("ns:")}


# --- convention routes (Task 10) ---


def _derived(files):
    """An `Idx` whose providers also hold each file's derived keys, as the build stores them."""
    idx = Idx(files)
    for path, facts in files.items():
        for key in derived_keys(path, facts, idx):
            idx._keys.setdefault(key, set()).add(path)
    return idx


def _mvc(controller_line=5):
    home = _cs("Shop", defs=[_cls("HomeController"), _meth("HomeController.Index", controller_line, controller_line + 2)])
    home = dataclasses.replace(home, actions=(Action("HomeController", "Index", "GET", "", controller_line),))
    program = dataclasses.replace(_cs("Shop"), conventions=(Convention(DEFAULT_TEMPLATE, "", 3),))
    return {"HomeController.cs": home, "Program.cs": program}


def test_convention_routes():
    files = _mvc()
    idx = Idx(files)
    got = convention_routes("HomeController.cs", files["HomeController.cs"], idx)
    assert [(r.method, r.path, r.line, name) for r, name in got] == [
        ("GET", "/", 5, "HomeController.Index"), ("GET", "/Home", 5, "HomeController.Index"),
        ("GET", "/Home/Index", 5, "HomeController.Index"), ("GET", "/Home/Index/:", 5, "HomeController.Index")]
    assert convention_routes("Program.cs", files["Program.cs"], idx) == []  # no actions, no routes
    nodes, edges = resolve("r", "HomeController.cs", files["HomeController.cs"], idx)
    assert sorted(n.name for n in nodes if n.kind == "route") == [
        "http:GET:/", "http:GET:/Home", "http:GET:/Home/Index", "http:GET:/Home/Index/:"]
    handled = sorted((s, d, c) for k, s, d, c in _edges("HomeController.cs", files["HomeController.cs"], idx) if k == "handled_by")
    assert handled == [(f"HomeController.cs#{key}", "HomeController.cs#HomeController.Index", "exact")
                       for key in ("http:GET:/", "http:GET:/Home", "http:GET:/Home/Index", "http:GET:/Home/Index/:")]
    contains = {d for k, s, d, c in _edges("HomeController.cs", files["HomeController.cs"], idx) if k == "contains"}
    assert "HomeController.cs#http:GET:/Home/Index" in contains
    assert wanted("HomeController.cs", files["HomeController.cs"]) >= {"conv:csharp"}
    assert "conv:csharp" in provided("Program.cs", files["Program.cs"])
    assert "conv:csharp" not in provided("HomeController.cs", files["HomeController.cs"])
    assert derived_keys("HomeController.cs", files["HomeController.cs"], idx) >= {"http:GET:/Home/Index", "httpseg:home"}


def test_a_call_matches_a_convention_route():
    files = _mvc()
    caller = dataclasses.replace(_cs("Shop.Client"), calls=(Call("GET", "/Home/Index", 2, "client"),))
    files["Caller.cs"] = caller
    idx = _derived(files)
    got = [(d, c) for k, s, d, c in _edges("Caller.cs", caller, idx) if k == "references"]
    assert got == [("HomeController.cs#http:GET:/Home/Index", "heuristic")]
    assert not [e for e in _edges("Caller.cs", caller, Idx(files)) if e[0] == "references"]  # the keys are what finds the file


def test_too_many_convention_files_give_none():
    files = _mvc()
    for i in range(CONVENTION_FILES_MAX):
        files[f"Routes{i}.cs"] = dataclasses.replace(_cs("Shop"), conventions=(Convention(DEFAULT_TEMPLATE, "", 3),))
    idx = Idx(files)
    assert len(idx.providers("conv:csharp")) == CONVENTION_FILES_MAX + 1
    assert convention_routes("HomeController.cs", files["HomeController.cs"], idx) == []
    del files["Routes0.cs"]
    assert len(convention_routes("HomeController.cs", files["HomeController.cs"], Idx(files))) == 4


def test_convention_work_is_bounded_and_memoised(monkeypatch):
    from agentflow import graph_resolve_routes
    calls = []
    real = graph_resolve_routes.expand_convention
    monkeypatch.setattr(graph_resolve_routes, "expand_convention", lambda *a, **k: calls.append(1) or real(*a, **k))
    actions = tuple(Action("BigController", f"A{i}", "GET", "", 5) for i in range(5000))
    big = dataclasses.replace(_cs("Shop"), actions=actions)
    conventions = tuple(Convention(DEFAULT_TEMPLATE, "", i + 1) for i in range(16))
    files = {"Big.cs": big}
    for i in range(CONVENTION_FILES_MAX):
        files[f"Routes{i}.cs"] = dataclasses.replace(_cs("Shop"), conventions=conventions)
    idx = Idx(files)
    assert convention_routes("Big.cs", big, idx) == []  # 5000 x 128 is past the bound
    assert len(calls) <= graph_resolve_routes.CONVENTION_WORK_MAX
    # a file within the bound is expanded once for any number of callers when the index carries a memo
    files = _mvc()
    idx = Idx(files)
    idx.conv_cache = {}
    first = convention_routes("HomeController.cs", files["HomeController.cs"], idx)
    calls.clear()
    for _ in range(200):
        assert convention_routes("HomeController.cs", files["HomeController.cs"], idx) == first
    assert calls == []


# --- Razor resolution and `renders` (Task 11) ---


def _razor(imports=(), refs=(), routes=(), defs=(), package=""):
    return Facts(lang="razor", imports=tuple(imports), refs=tuple(refs), routes=tuple(routes), defs=tuple(defs), package=package)


def _using(module): return Import(module, "*", "", 0, 1)
def _type(name, line=2): return Ref(name, line, "", "type")


def _controller(wire_name="", area=""):
    facts = _cs("Shop.Web", defs=[_cls("HomeController"), _meth("HomeController.Index", 3, 6)],
                wires=[Wire("view", "HomeController.Index", wire_name, 4)])
    if area:
        facts = dataclasses.replace(facts, actions=(Action("HomeController", "Index", "GET", area, 3),))
    return facts


def _renders(files, unparsed=(), path="Controllers/HomeController.cs"):
    return sorted(e for e in _edges(path, files[path], Idx(files, unparsed=unparsed)) if e[0] == "renders")


def test_mvc_action_renders_its_view():
    path = "Controllers/HomeController.cs"
    got = _renders({path: _controller()}, ("Views/Home/Index.cshtml",))
    assert got == [("renders", f"{path}#HomeController.Index", "Views/Home/Index.cshtml#", "exact")]
    got = _renders({path: _controller("Saved")}, ("Views/Shared/Saved.cshtml", "Views/Home/Index.cshtml"))
    assert got == [("renders", f"{path}#HomeController.Index", "Views/Shared/Saved.cshtml#", "exact")]  # a named view, shared
    assert _renders({path: _controller()}) == []  # no view file, no edge
    assert _renders({path: _controller()}, ("Views/Home/Other.cshtml",)) == []
    got = _renders({path: _controller(area="Admin")}, ("Views/Home/Index.cshtml", "Areas/Admin/Views/Home/Index.cshtml"))
    assert got == [("renders", f"{path}#HomeController.Index", "Areas/Admin/Views/Home/Index.cshtml#", "exact")]  # the area's first
    assert {k for k, *_ in _edges(path, _controller(), Idx({path: _controller()}, ("Views/Home/Index.cshtml",)))} >= {"renders"}


def test_a_view_wire_of_an_unknown_method_makes_no_edge():
    path = "Controllers/HomeController.cs"
    facts = dataclasses.replace(_controller(), wires=(Wire("view", "HomeController.Gone", "", 4),))
    assert _renders({path: facts}, ("Views/Home/Gone.cshtml",)) == []  # the action is not a definition of the file


def test_razor_page_handlers_and_render():
    page = _razor(refs=[_type("EditModel")], routes=[Route("http", "ANY", "/Orders/Edit/:", "", 1, "ANY /Orders/Edit/:", "")])
    code = _cs("Shop.Pages.Orders", defs=[_cls("EditModel"), _meth("EditModel.OnGet", 5), _meth("EditModel.OnPostAsync", 9),
                                          _meth("EditModel.Helper", 14)])
    files = {"Pages/Orders/Edit.cshtml": page, "Pages/Orders/Edit.cshtml.cs": code}
    got = sorted(e for e in _edges("Pages/Orders/Edit.cshtml", page, Idx(files)) if e[0] in ("handled_by", "renders"))
    route = "Pages/Orders/Edit.cshtml#http:ANY:/Orders/Edit/:"
    assert got == [("handled_by", route, "Pages/Orders/Edit.cshtml.cs#EditModel.OnGet", "heuristic"),
                   ("handled_by", route, "Pages/Orders/Edit.cshtml.cs#EditModel.OnPostAsync", "heuristic"),
                   ("renders", "Pages/Orders/Edit.cshtml.cs#EditModel", "Pages/Orders/Edit.cshtml#", "heuristic")]
    other = _razor(refs=[_type("Other.Models.EditModel")], routes=page.routes)  # only the last segment of the model counts
    assert [e for e in _edges("Pages/Orders/Edit.cshtml", other, Idx(files)) if e[0] == "handled_by"]
    unnamed = _razor(routes=page.routes)  # no @model: no handler, no render
    assert not [e for e in _edges("Pages/Orders/Edit.cshtml", unnamed, Idx(files)) if e[0] in ("handled_by", "renders")]
    assert not [e for e in _edges("Pages/Orders/Edit.cshtml", page, Idx({"Pages/Orders/Edit.cshtml": page}))
                if e[0] in ("handled_by", "renders")]  # no sibling


def test_a_view_without_a_page_route_is_not_rendered_by_its_model():
    view = _razor(refs=[_type("EditModel")])
    code = _cs("Shop", defs=[_cls("EditModel"), _meth("EditModel.OnGet", 5)])
    files = {"Views/Orders/Edit.cshtml": view, "Views/Orders/Edit.cshtml.cs": code}
    assert not [e for e in _edges("Views/Orders/Edit.cshtml", view, Idx(files)) if e[0] in ("handled_by", "renders")]


def test_view_imports_resolve_the_model():
    view = _razor(refs=[_type("HomeModel", 1)])
    model = _cs("Shop.Web.Models", defs=[_cls("HomeModel")])
    imports = _razor(imports=[_using("Shop.Web.Models")])
    files = {"Views/Home/Index.cshtml": view, "Views/_ViewImports.cshtml": imports, "Models/HomeModel.cs": model}
    got = sorted(e for e in _edges("Views/Home/Index.cshtml", view, Idx(files)) if e[0] == "references")
    assert got == [("references", "Views/Home/Index.cshtml#", "Models/HomeModel.cs#HomeModel", "heuristic")]
    del files["Views/_ViewImports.cshtml"]
    assert not [e for e in _edges("Views/Home/Index.cshtml", view, Idx(files)) if e[0] == "references"]
    own = _razor(imports=[_using("Shop.Web.Models")], refs=[_type("HomeModel", 2)])  # the file's own @using
    assert [e for e in _edges("Views/Home/Index.cshtml", own, Idx(files)) if e[0] == "references"]


def test_a_components_imports_file_is_not_a_views_one():
    model = _cs("Shop.Web.Models", defs=[_cls("HomeModel")])
    component = _razor(refs=[_type("HomeModel", 1)], defs=[Def("Cart", "class", 1, 9, "", "", True)])
    wrong = {"Components/Cart.razor": component, "Components/_ViewImports.cshtml": _razor(imports=[_using("Shop.Web.Models")]),
             "Models/HomeModel.cs": model}
    assert not [e for e in _edges("Components/Cart.razor", component, Idx(wrong)) if e[0] == "references"]
    right = {"Components/Cart.razor": component, "_Imports.razor": _razor(imports=[_using("Shop.Web.Models")]),
             "Models/HomeModel.cs": model}
    assert [e for e in _edges("Components/Cart.razor", component, Idx(right)) if e[0] == "references"]


def test_tag_helper_calls_the_action():
    view = _razor(refs=[Ref("HomeController.Save", 4, "", "call")])
    controller = _cs("Shop.Web", defs=[_cls("HomeController"), _meth("HomeController.Save", 8)])
    files = {"Views/Home/Index.cshtml": view, "Controllers/HomeController.cs": controller}
    got = sorted(e for e in _edges("Views/Home/Index.cshtml", view, Idx(files)) if e[0] == "calls")
    assert got == [("calls", "Views/Home/Index.cshtml#", "Controllers/HomeController.cs#HomeController.Save", "heuristic")]
    files["Controllers/HomeController.cs"] = _cs("Shop.Web", defs=[_cls("HomeController"), _meth("HomeController.Other", 8)])
    assert not [e for e in _edges("Views/Home/Index.cshtml", view, Idx(files)) if e[0] == "calls"]  # it must define the action
    both = {**files, "Views/Controllers/HomeController.cs": controller}  # the nearest file that defines it
    got = [d for k, s, d, c in _edges("Views/Home/Index.cshtml", view, Idx(both)) if k == "calls"]
    assert got == ["Views/Controllers/HomeController.cs#HomeController.Save"]


def test_blazor_screen_is_handled_by_its_component():
    cart = _razor(defs=[Def("Cart", "class", 1, 9, "", "", True)], routes=[Route("screen", "", "/cart", "", 1, "", "")])
    got = sorted(e for e in _edges("Components/Cart.razor", cart, Idx({"Components/Cart.razor": cart})) if e[0] == "handled_by")
    assert got == [("handled_by", "Components/Cart.razor#screen:/cart", "Components/Cart.razor#Cart", "heuristic")]


def test_screen_keys_never_match_calls():
    cart = _razor(defs=[Def("Cart", "class", 1, 9, "", "", True)], routes=[Route("screen", "", "/cart", "", 1, "", "")])
    assert not [k for k in provided("Components/Cart.razor", cart) if k.startswith(("screen:", "http:", "httpseg:"))]
    caller = dataclasses.replace(_cs("Shop.Client"), calls=(Call("GET", "/cart", 2, "client"),))
    files = {"Components/Cart.razor": cart, "Caller.cs": caller}
    assert not [e for e in _edges("Caller.cs", caller, Idx(files)) if e[0] == "references"]


def test_razor_keys_are_wanted():
    view = _razor(imports=[_using("Shop.Web.Models")], refs=[Ref("HomeController.Save", 4, "", "call"), _type("HomeModel")])
    want = wanted("Views/Home/Index.cshtml", view)
    assert want >= {"path:_ViewImports.cshtml", "path:Views/_ViewImports.cshtml", "path:Views/Home/_ViewImports.cshtml",
                    "path:Views/Home/Index.cshtml.cs", "path:Controllers/HomeController.cs", "ns:csharp:Shop.Web.Models"}
    assert not {k for k in want if "_Imports.razor" in k}
    component = wanted("Components/Cart.razor", _razor())
    assert component >= {"path:_Imports.razor", "path:Components/_Imports.razor", "path:Components/Cart.razor.cs"}
    assert not {k for k in component if "_ViewImports" in k}
    imports = wanted("Views/_ViewImports.cshtml", _razor(imports=[_using("A")]))
    assert "path:Views/_ViewImports.cshtml" not in imports  # a file is not its own ancestor
    # a change to the imports file re-resolves the views under it: it provides a key they want
    assert "path:Views/_ViewImports.cshtml" in provided("Views/_ViewImports.cshtml", _razor()) & want
    controller = wanted("Controllers/HomeController.cs", _controller())
    assert controller >= {"path:Views/Home/Index.cshtml", "path:Views/Shared/Index.cshtml", "path:Controllers/Views/Home/Index.cshtml"}
    named = wanted("Controllers/HomeController.cs", _controller("Saved", "Admin"))
    assert named >= {"path:Areas/Admin/Views/Home/Saved.cshtml", "path:Views/Shared/Saved.cshtml"}


def test_every_key_a_razor_file_resolution_asks_is_wanted():
    class Spy(Idx):
        asked: set[str] = set()

        def providers(self, key: str) -> list[str]:
            self.asked.add(key)
            return super().providers(key)

    page = _razor(imports=[_using("Shop.Web.Models")],
                  refs=[_type("EditModel", 1), Ref("HomeController.Save", 4, "", "call")],
                  routes=[Route("http", "ANY", "/Orders/Edit/:", "", 1, "ANY /Orders/Edit/:", "")])
    files = {"Pages/Orders/Edit.cshtml": page, "Models/M.cs": _cs("Shop.Web.Models", defs=[_cls("EditModel")]),
             "Pages/Orders/Edit.cshtml.cs": _cs("Shop", defs=[_cls("EditModel"), _meth("EditModel.OnGet")])}
    spy = Spy(files)
    spy.asked = set()
    resolve("r", "Pages/Orders/Edit.cshtml", page, spy)
    want = wanted("Pages/Orders/Edit.cshtml", page)
    for key in spy.asked:
        assert key in want or key.startswith("type:csharp:") and f"ns:csharp:{key[12:].rpartition('.')[0]}" in want, key


# --------------------------------------------------------------------------- K9d: message and gRPC routes

def _msg(name, line=3, handler=""): return Route("msg", "", name, "", line, f"consume {name}", "", handler)
def _publish(name, line): return Call("", name, line, "client", "msg")
def _grpc_call(path, line): return Call(path.split("/")[1], path, line, "client", "grpc")


def _proto(package="shop", service="Orders", method="Reserve"):
    owner = f"{package}.{service}" if package else service
    return Facts(lang="proto", package=package, routes=(Route("rpc", method, f"{owner}/{method}", "", 3, f"rpc {method}", ""),))


def _js(defs=(), calls=(), routes=()):
    return Facts(lang="javascript", defs=tuple(defs), calls=tuple(calls), routes=tuple(routes))


def test_msg_route_key_and_handled_by():
    consumer = _cs("App", defs=[_cls("OrderConsumer"), _meth("OrderConsumer.Consume", 3, 9)],
                   routes=[_msg("type:OrderPlaced", 3, "OrderConsumer.Consume")])
    nodes, _ = resolve("r", "C.cs", consumer, Idx({"C.cs": consumer}))
    assert "r:route:C.cs#msg:type:OrderPlaced" in {n.id for n in nodes}
    assert _kind("C.cs", consumer, {"C.cs": consumer}, "handled_by") == [
        ("C.cs#msg:type:OrderPlaced", "C.cs#OrderConsumer.Consume", "exact")]
    lambda_ = _cs("App", defs=[_cls("Worker"), _meth("Worker.Run", 3, 9)], routes=[_msg("orders.placed", 5)])
    assert _kind("W.cs", lambda_, {"W.cs": lambda_}, "handled_by") == [("W.cs#msg:orders.placed", "W.cs#Worker.Run", "heuristic")]


def test_publish_calls_each_consumer_in_the_repository():
    place = _cs("App", defs=[_cls("A"), _meth("A.Place", 2, 8)], calls=[_publish("orders.placed", 5)])
    other = _cs("App", defs=[_cls("B"), _meth("B.On", 2, 8)], routes=[_msg("orders.placed", 3, "B.On")])
    files = {"A.cs": place, "B.cs": other}
    assert _kind("A.cs", place, files, "calls") == [("A.cs#A.Place", "B.cs#msg:orders.placed", "heuristic")]
    outside = _cs("App", defs=[_cls("A"), _meth("A.Place", 2, 8)], calls=[_publish("orders.placed", 20)])
    files = {"A.cs": outside, "B.cs": other}
    assert _kind("A.cs", outside, files, "calls") == []
    assert _kind("A.cs", outside, files, "references") == [("A.cs#", "B.cs#msg:orders.placed", "heuristic")]
    own = _cs("App", defs=[_cls("A"), _meth("A.Place", 2, 8), _meth("A.On", 10, 12)],
              routes=[_msg("orders.placed", 10, "A.On")], calls=[_publish("orders.placed", 5)])
    assert _kind("A.cs", own, {"A.cs": own}, "calls") == [("A.cs#A.Place", "A.cs#msg:orders.placed", "heuristic")]  # this file too


def test_a_literal_name_never_matches_a_type_name():
    place = _cs("App", defs=[_cls("A"), _meth("A.Place", 2, 8)], calls=[_publish("OrderPlaced", 5)])
    other = _cs("App", defs=[_cls("B"), _meth("B.On", 2, 8)], routes=[_msg("type:OrderPlaced", 3, "B.On")])
    files = {"A.cs": place, "B.cs": other}
    got = _edges("A.cs", place, Idx(files))
    assert not [e for e in got if e[0] in ("calls", "references") and "msg:" in e[2]]


def test_grpc_call_matches_with_the_first_letter_folded():
    files = {"orders.proto": _proto()}
    for written, want in (("Orders/reserve", [("client.js#run", "orders.proto#grpc:shop.Orders/Reserve", "heuristic")]),
                          ("Orders/Reserve", [("client.js#run", "orders.proto#grpc:shop.Orders/Reserve", "heuristic")]),
                          ("Orders/reServe", [])):
        client = _js(defs=[Def("run", "function", 1, 9, "", "", False)], calls=[_grpc_call(written, 3)])
        assert _kind("client.js", client, {**files, "client.js": client}, "calls") == want, written
    named = _js(defs=[Def("run", "function", 1, 9, "", "", False)], calls=[_grpc_call("other.Orders/reserve", 3)])
    assert _kind("client.js", named, {**files, "client.js": named}, "calls") == []  # a named package must be the route's
    right = _js(defs=[Def("run", "function", 1, 9, "", "", False)], calls=[_grpc_call("shop.Orders/reserve", 3)])
    assert len(_kind("client.js", right, {**files, "client.js": right}, "calls")) == 1


def _server(handler="OrdersService.Reserve"):
    return _cs("App", defs=[_cls("OrdersService"), _meth("OrdersService.Reserve", 4, 8)],
               routes=[Route("rpc", "Reserve", "Orders/Reserve", "", 4, "rpc Reserve", "", handler)])


def test_server_override_with_and_without_the_proto():
    server = _server()
    alone = {"Svc.cs": server}
    nodes, edges = resolve("r", "Svc.cs", server, Idx(alone))
    assert "r:route:Svc.cs#grpc:Orders/Reserve" in {n.id for n in nodes}
    assert derived_keys("Svc.cs", server, Idx(alone)) == {"grpc:Orders/Reserve", "grpcm:Orders/reserve"}
    assert _kind("Svc.cs", server, alone, "handled_by") == [("Svc.cs#grpc:Orders/Reserve", "Svc.cs#OrdersService.Reserve", "exact")]
    both = {"Svc.cs": server, "orders.proto": _proto()}
    nodes, edges = resolve("r", "Svc.cs", server, Idx(both))
    assert not [n for n in nodes if n.kind == "route"] and not [e for e in edges if e.dst.endswith("grpc:Orders/Reserve")]
    assert derived_keys("Svc.cs", server, Idx(both)) == frozenset()
    assert _kind("Svc.cs", server, both, "handled_by") == [
        ("orders.proto#grpc:shop.Orders/Reserve", "Svc.cs#OrdersService.Reserve", "exact")]
    several = {**both, "more.proto": _proto("other")}
    assert _kind("Svc.cs", server, several, "handled_by") == [
        ("more.proto#grpc:other.Orders/Reserve", "Svc.cs#OrdersService.Reserve", "heuristic"),
        ("orders.proto#grpc:shop.Orders/Reserve", "Svc.cs#OrdersService.Reserve", "heuristic")]
    nameless = _server(handler="")  # no handler: the route stands, and nothing is handled
    assert _kind("Svc.cs", nameless, {"Svc.cs": nameless}, "handled_by") == []


def test_wants_and_provides_of_the_new_kinds():
    publisher = _cs("App", defs=[_cls("A"), _meth("A.Place", 2, 8)],
                    calls=[_publish("orders.placed", 5), _grpc_call("shop.Orders/Reserve", 6)])
    assert {"msgcall:orders.placed", "msg:orders.placed", "grpcsvc:shop.Orders/Reserve", "grpcm:Orders/reserve"} <= wanted("A.cs", publisher)
    assert not any(key.startswith("call:") for key in wanted("A.cs", publisher))  # neither is an HTTP call
    assert "grpcm:Orders/reserve" in wanted("Svc.cs", _server())  # a code route asks whether a proto owns its method
    assert "grpcm:Orders/reserve" in provided("orders.proto", _proto())
    assert "grpcm:Orders/reserve" in provided("orders.proto", _proto(package=""))
    assert "grpc:shop.Orders/Reserve" in provided("orders.proto", _proto())
    consumer = _cs("App", routes=[_msg("orders.placed")])
    assert "msg:orders.placed" in provided("B.cs", consumer)
    assert "grpc:Orders/Reserve" not in provided("Svc.cs", _server())  # a code route's keys are derived, not plain


def test_every_new_key_resolve_asks_is_wanted():
    class Spy(Idx):
        asked: set[str] = set()

        def providers(self, key: str) -> list[str]:
            self.asked.add(key)
            return super().providers(key)

    both = _cs("App", defs=[_cls("A"), _meth("A.Place", 2, 8), _cls("OrdersService"), _meth("OrdersService.Reserve", 20, 25)],
               calls=[_publish("orders.placed", 5), _grpc_call("shop.Orders/Reserve", 6)],
               routes=[Route("rpc", "Reserve", "Orders/Reserve", "", 20, "rpc Reserve", "", "OrdersService.Reserve")])
    spy = Spy({"A.cs": both})
    spy.asked = set()
    resolve("r", "A.cs", both, spy)
    assert {"msg:orders.placed", "grpcm:Orders/reserve"} <= spy.asked
    assert spy.asked <= wanted("A.cs", both)


def test_coarse_facts_make_no_message_or_grpc_edges():
    place = _cs("App", defs=[_cls("A"), _meth("A.Place", 2, 8)], calls=[_publish("orders.placed", 5)])
    other = _cs("App", defs=[_cls("B"), _meth("B.On", 2, 8)], routes=[_msg("orders.placed", 3, "B.On")])
    _, edges = resolve("r", "A.cs", place, Idx({"A.cs": place, "B.cs": other}), coarse=True)
    assert not [e for e in edges if e.dst.endswith("msg:orders.placed")]
    _, edges = resolve("r", "B.cs", other, Idx({"A.cs": place, "B.cs": other}), coarse=True)
    assert not [e for e in edges if e.kind == "handled_by"]


def test_resolve_bounds_hold_for_5000_consumers():
    from agentflow.graph_http import ROUTES_PER_CALL

    place = _cs("App", defs=[_cls("A"), _meth("A.Place", 2, 8)], calls=[_publish("orders.placed", 5)])
    many = {f"c{i}.cs": _cs("App", defs=[_cls("B"), _meth("B.On", 2, 8)], routes=[_msg("orders.placed", 3, "B.On")])
            for i in range(5000)}
    got = _kind("A.cs", place, {"A.cs": place, **many}, "calls")
    assert len(got) == ROUTES_PER_CALL
    one = _cs("App", defs=[_cls("B"), _meth("B.On", 2, 8)],
              routes=[_msg("orders.placed", 3 + i % 5, "B.On") for i in range(5000)])
    assert len(_kind("A.cs", place, {"A.cs": place, "B.cs": one}, "calls")) == 1
    assert len(_kind("B.cs", one, {"A.cs": place, "B.cs": one}, "handled_by")) == 1
