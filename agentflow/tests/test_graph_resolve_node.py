"""graph_resolve for TypeScript and JavaScript (K9a-node): calls, inherits, handled_by and renders, on hand-built facts."""

from __future__ import annotations

from agentflow import graph_resolve_core
from agentflow.graph_model import Bind, Def, Facts, Import, Ref, Route, Wire
from agentflow.graph_resolve import provided, resolve, wanted
from agentflow.graph_resolve_script import NAME_FALLBACK_MAX, ScriptScope, fallback_name
from agentflow.graph_resolve_core import MAX_SAME_NAME, _Lookups
from agentflow.tests.test_graph_resolve import Idx, _edges


def _d(name: str, kind: str = "function", line: int = 1, end: int | None = None) -> Def:
    return Def(name, kind, line, line if end is None else end, name, "", True)


def _class(name: str, line: int = 1, end: int = 1) -> Def:
    return _d(name, "class", line, end)


def _method(name: str, line: int = 1, end: int | None = None) -> Def:
    return _d(name, "method", line, end)


def _f(lang: str = "typescript", **kwargs) -> Facts:
    fields = {key: tuple(value) for key, value in kwargs.items()}
    return Facts(lang=lang, **fields)


def _kinds(edges: set[tuple[str, str, str, str]], *kinds: str) -> set[tuple[str, str, str, str]]:
    return {e for e in edges if e[0] in kinds}


BASE = _f(defs=[_class("Base", 1, 5), _method("Base.log", 2, 3)])
SVC = _f(
    imports=[Import("./base", "Base", "Base", 0, 1)],
    defs=[_class("OrderService", 2, 12), _method("OrderService.place", 3, 6), _method("OrderService.audit", 7, 8),
          _method("OrderService.note", 9, 11)],
    refs=[
        Ref("Base", 2, "OrderService", "inherit"),
        Ref("this.audit", 4, "OrderService.place", "call"),
        Ref("super.log", 5, "OrderService.place", "call"),
        Ref("this.log", 10, "OrderService.note", "call"),
    ],
)


def test_calls_through_this_and_super():
    index = Idx({"svc.ts": SVC, "base.ts": BASE})
    edges = _edges("svc.ts", SVC, index)
    assert ("calls", "svc.ts#OrderService.place", "svc.ts#OrderService.audit", "exact") in edges
    assert ("calls", "svc.ts#OrderService.place", "base.ts#Base.log", "exact") in edges
    assert ("calls", "svc.ts#OrderService.note", "base.ts#Base.log", "exact") in edges
    assert len(_kinds(edges, "calls")) == 3


def test_a_supertype_cycle_across_two_files_ends_with_no_edge():
    a = _f(imports=[Import("./b", "B", "B", 0, 1)], defs=[_class("A", 2, 6), _method("A.run", 3, 5)],
           refs=[Ref("B", 2, "A", "inherit"), Ref("this.missing", 4, "A.run", "call")])
    b = _f(imports=[Import("./a", "A", "A", 0, 1)], defs=[_class("B", 2, 3)], refs=[Ref("A", 2, "B", "inherit")])
    edges = _edges("a.ts", a, Idx({"a.ts": a, "b.ts": b}))
    assert not _kinds(edges, "calls")
    assert ("inherits", "a.ts#A", "b.ts#B", "exact") in edges


def test_calls_through_typed_members():
    repo = _f(defs=[_class("OrderRepo", 1, 4), _method("OrderRepo.save", 2, 3)])
    place = _f(defs=[_class("PlaceOrder", 1, 4), _method("PlaceOrder.validate", 2, 3)])
    svc = _f(
        imports=[Import("./repo", "OrderRepo", "OrderRepo", 0, 1), Import("./place", "PlaceOrder", "PlaceOrder", 0, 1)],
        defs=[_class("OrderService", 2, 12), _method("OrderService.place", 3, 8)],
        refs=[Ref("this.repo.save", 5, "OrderService.place", "call"), Ref("cmd.validate", 6, "OrderService.place", "call")],
        binds=[Bind("OrderService", "repo", "OrderRepo", (), "field", 2),
               Bind("OrderService.place", "cmd", "PlaceOrder", (), "param", 4)],
    )
    edges = _edges("svc.ts", svc, Idx({"svc.ts": svc, "repo.ts": repo, "place.ts": place}))
    assert ("calls", "svc.ts#OrderService.place", "repo.ts#OrderRepo.save", "exact") in edges
    assert ("calls", "svc.ts#OrderService.place", "place.ts#PlaceOrder.validate", "exact") in edges
    assert len(_kinds(edges, "calls")) == 2


def test_a_javascript_field_bind_resolves_like_typescript():
    repo = _f("javascript", defs=[_class("Repo", 1, 4), _method("Repo.save", 2, 3)])
    svc = _f("javascript", imports=[Import("./repo", "Repo", "Repo", 0, 1)], defs=[_class("Svc", 2, 8), _method("Svc.go", 3, 6)],
             refs=[Ref("this.repo.save", 4, "Svc.go", "call")], binds=[Bind("Svc", "repo", "Repo", (), "field", 2)])
    edges = _edges("svc.js", svc, Idx({"svc.js": svc, "repo.js": repo}))
    assert ("calls", "svc.js#Svc.go", "repo.js#Repo.save", "exact") in edges


def test_a_bare_name_never_reaches_a_field():  # Review Focus 4
    repo = _f(defs=[_class("Repo", 1, 4), _method("Repo.find", 2, 3)])
    svc = _f(imports=[Import("./repo", "Repo", "Repo", 0, 1)], defs=[_class("Svc", 2, 8), _method("Svc.go", 3, 6)],
             refs=[Ref("repo.find", 4, "Svc.go", "call")], binds=[Bind("Svc", "repo", "Repo", (), "field", 2)])
    edges = _edges("svc.ts", svc, Idx({"svc.ts": svc, "repo.ts": repo}))
    assert not _kinds(edges, "calls")


def test_static_bare_and_construct():
    money = _f(defs=[_class("Money", 1, 5), _method("Money.of", 2, 3)])
    place = _f(defs=[_d("place", "function", 1, 3)])
    receipt = _f(defs=[_class("Receipt", 1, 3)])
    page = _f(
        imports=[Import("./money", "Money", "Money", 0, 1), Import("./place", "place", "place", 0, 2),
                 Import("./receipt", "Receipt", "Receipt", 0, 3)],
        defs=[_d("run", "function", 4, 9)],
        refs=[Ref("Money.of", 5, "run", "call"), Ref("place", 6, "run", "call"), Ref("Receipt", 7, "run", "construct")],
    )
    edges = _edges("page.ts", page, Idx({"page.ts": page, "money.ts": money, "place.ts": place, "receipt.ts": receipt}))
    assert {("calls", "page.ts#run", "money.ts#Money.of", "exact"), ("calls", "page.ts#run", "place.ts#place", "exact"),
            ("calls", "page.ts#run", "receipt.ts#Receipt", "exact")} == _kinds(edges, "calls")
    assert ("references", "page.ts#run", "receipt.ts#Receipt", "heuristic") in edges  # the references pass is unchanged


def test_a_namespace_import_call_reaches_the_function():
    util = _f(defs=[_d("fmt", "function", 1, 2)])
    page = _f(imports=[Import("./util", "*", "util", 0, 1)], defs=[_d("run", "function", 2, 5)], refs=[Ref("util.fmt", 3, "run", "call")])
    edges = _edges("page.ts", page, Idx({"page.ts": page, "util.ts": util}))
    assert ("calls", "page.ts#run", "util.ts#fmt", "exact") in edges


def test_barrel_hop():  # Review Focus 5
    service = _f(defs=[_class("OrderService", 1, 5), _method("OrderService.place", 2, 3)])
    barrel = _f(imports=[Import("./order.service", "*", "", 0, 1)])
    svc = _f(imports=[Import("./orders", "OrderService", "OrderService", 0, 1)], defs=[_class("Ctl", 2, 8), _method("Ctl.go", 3, 6)],
             refs=[Ref("this.svc.place", 4, "Ctl.go", "call")], binds=[Bind("Ctl", "svc", "OrderService", (), "field", 2)])
    files = {"ctl.ts": svc, "orders/index.ts": barrel, "orders/order.service.ts": service}
    edges = _edges("ctl.ts", svc, Idx(files))
    assert ("calls", "ctl.ts#Ctl.go", "orders/order.service.ts#OrderService.place", "exact") in edges


def test_a_named_re_export_reaches_the_definition_and_two_barrels_end():
    service = _f(defs=[_class("OrderService", 1, 5), _method("OrderService.place", 2, 3)])
    named = _f(imports=[Import("./order.service", "OrderService", "OrderService", 0, 1)])
    svc = _f(imports=[Import("./orders", "OrderService", "OrderService", 0, 1)], defs=[_class("Ctl", 2, 8), _method("Ctl.go", 3, 6)],
             refs=[Ref("this.svc.place", 4, "Ctl.go", "call")], binds=[Bind("Ctl", "svc", "OrderService", (), "field", 2)])
    edges = _edges("ctl.ts", svc, Idx({"ctl.ts": svc, "orders/index.ts": named, "orders/order.service.ts": service}))
    assert ("calls", "ctl.ts#Ctl.go", "orders/order.service.ts#OrderService.place", "exact") in edges
    one = _f(imports=[Import("./two", "*", "", 0, 1)])
    two = _f(imports=[Import("./one", "*", "", 0, 1)])
    cycle = _f(imports=[Import("./one", "OrderService", "OrderService", 0, 1)], defs=[_class("Ctl", 2, 8), _method("Ctl.go", 3, 6)],
               refs=[Ref("this.svc.place", 4, "Ctl.go", "call")], binds=[Bind("Ctl", "svc", "OrderService", (), "field", 2)])
    edges = _edges("ctl.ts", cycle, Idx({"ctl.ts": cycle, "one.ts": one, "two.ts": two}))
    assert not _kinds(edges, "calls")


def test_a_wide_barrel_read_for_thousands_of_refs_is_charged_and_bounded():  # hostile input
    import time

    width = 2000
    files = {f"b/m{i}.ts": _f(defs=[_class(f"M{i}", 1, 2)]) for i in range(width)}
    files["b/index.ts"] = _f(imports=[Import(f"./m{i}", "*", "", 0, i + 1) for i in range(width)])
    refs = [Ref(f"X.f{i}", 3, "Ctl.go", "call") for i in range(20_000)]
    ctl = _f(imports=[Import("./b", "X", "X", 0, 1)], defs=[_class("Ctl", 2, 8), _method("Ctl.go", 3, 6)], refs=refs)
    files["ctl.ts"] = ctl
    start = time.monotonic()
    resolve("r", "ctl.ts", ctl, Idx(files))
    assert time.monotonic() - start < 5.0
    index = Idx(files)
    lookups = _Lookups(index)
    scope = ScriptScope("ctl.ts", ctl, index, lookups)
    lookups.charged = True
    scope.symbols("X.f1")
    spent = lookups.spent
    assert spent > 0
    scope.symbols("X.f1")
    assert lookups.spent == spent  # the same name is answered from memory


def _crowd(count: int) -> tuple[Facts, dict[str, Facts]]:
    files = {f"repos/r{i}.ts": _f(defs=[_class("Repo", 1, 4), _method("Repo.save", 2, 3)]) for i in range(count)}
    files["repos/index.ts"] = _f(imports=[Import(f"./r{i}", "*", "", 0, i + 1) for i in range(count)])
    svc = _f(imports=[Import("./repos", "Repo", "Repo", 0, 1)], defs=[_class("Svc", 2, 8), _method("Svc.go", 3, 6)],
             refs=[Ref("this.repo.save", 4, "Svc.go", "call")], binds=[Bind("Svc", "repo", "Repo", (), "field", 2)])
    files["svc.ts"] = svc
    return svc, files


def test_ambiguous_and_unresolved():
    svc, files = _crowd(MAX_SAME_NAME)
    assert len(_kinds(_edges("svc.ts", svc, Idx(files)), "calls")) == MAX_SAME_NAME
    assert {e[3] for e in _kinds(_edges("svc.ts", svc, Idx(files)), "calls")} == {"heuristic"}
    svc, files = _crowd(MAX_SAME_NAME + 1)
    assert not _kinds(_edges("svc.ts", svc, Idx(files)), "calls")
    gone = _f(defs=[_class("Svc", 2, 8), _method("Svc.go", 3, 6)], refs=[Ref("this.repo.find", 4, "Svc.go", "call")],
              binds=[Bind("Svc", "repo", "Gone", (), "field", 2)])
    edges = _edges("svc.ts", gone, Idx({"svc.ts": gone}))
    assert not _kinds(edges, "calls", "references")


def test_inherits_and_renders():
    base = _f(defs=[_class("Base", 1, 2), _class("IAudited", 3, 4)])
    layout = _f("tsx", defs=[_d("Layout", "function", 1, 3)])
    page = _f(
        "tsx",
        imports=[Import("./base", "Base", "Base", 0, 1), Import("./base", "IAudited", "IAudited", 0, 1),
                 Import("./layout", "Layout", "Layout", 0, 2)],
        defs=[_class("OrderService", 3, 6), _d("OrderList", "function", 7, 8), _d("OrdersPage", "function", 9, 14)],
        refs=[Ref("Base", 3, "OrderService", "inherit"), Ref("IAudited", 3, "OrderService", "inherit"),
              Ref("Layout", 10, "OrdersPage", "render"), Ref("OrderList", 11, "OrdersPage", "render")],
    )
    edges = _edges("page.tsx", page, Idx({"page.tsx": page, "base.ts": base, "layout.tsx": layout}))
    assert _kinds(edges, "inherits") == {("inherits", "page.tsx#OrderService", "base.ts#Base", "exact"),
                                         ("inherits", "page.tsx#OrderService", "base.ts#IAudited", "exact")}
    assert _kinds(edges, "renders") == {("renders", "page.tsx#OrdersPage", "layout.tsx#Layout", "exact"),
                                        ("renders", "page.tsx#OrdersPage", "page.tsx#OrderList", "exact")}
    assert not [e for e in _kinds(edges, "references") if e[1] == "page.tsx#OrdersPage"]


def _route(handler: str = "", name: str = "", line: int = 3, kind: str = "http", path: str = "/orders/:") -> Route:
    return Route(kind, "" if kind == "screen" else "GET", path, name, line, "", "", handler)


def test_handled_by_rules():
    controller = _f(defs=[_d("show", "function", 1, 3)])
    ctl_class = _f(defs=[_class("OrdersController", 1, 6), _method("OrdersController.create", 2, 4)])
    orders = _f("tsx", defs=[_d("Orders", "function", 1, 4)])
    routes = (_route("ctrl.show"), _route("$handler_6", path="/b"), _route("ordersController.create", path="/c"),
              _route("Orders", kind="screen", path="/orders"), _route("", kind="screen", path="/none"))
    app = _f(
        "tsx",
        imports=[Import("./orders.controller", "*", "ctrl", 0, 1), Import("./orders.class", "OrdersController", "OrdersController", 0, 2),
                 Import("./orders", "Orders", "Orders", 0, 3)],
        defs=[_d("$handler_6", "function", 8, 9)],
        binds=[Bind("", "ordersController", "OrdersController", (), "local", 2)],
        routes=routes,
    )
    index = Idx({"app.tsx": app, "orders.controller.ts": controller, "orders.class.ts": ctl_class, "orders.tsx": orders})
    _, found = resolve("r", "app.tsx", app, index)
    handled = {(e.src.split(":", 2)[2], e.dst.split(":", 2)[2], e.confidence) for e in found if e.kind == "handled_by"}
    assert handled == {
        ("app.tsx#http:GET:/orders/:", "orders.controller.ts#show", "exact"),
        ("app.tsx#http:GET:/b", "app.tsx#$handler_6", "exact"),
        ("app.tsx#http:GET:/c", "orders.class.ts#OrdersController.create", "exact"),
        ("app.tsx#screen:/orders", "orders.tsx#Orders", "exact"),
    }


def test_a_nest_route_is_handled_by_the_method_named_like_it():
    ctl = _f(defs=[_class("UsersController", 1, 12), _method("UsersController.list", 8, 10), _method("UsersController.other", 3, 4)],
             routes=[_route("", "UsersController.list", 4, path="/users")])
    _, found = resolve("r", "users.ts", ctl, Idx({"users.ts": ctl}))
    handled = {(e.dst.split(":", 2)[2], e.confidence) for e in found if e.kind == "handled_by"}
    assert handled == {("users.ts#UsersController.list", "exact")}


def test_a_screen_class_component_is_accepted():
    page = _f("tsx", defs=[_class("OrdersPage", 1, 4)])
    app = _f("tsx", imports=[Import("./page", "OrdersPage", "OrdersPage", 0, 1)], routes=[_route("OrdersPage", kind="screen", path="/o")])
    _, found = resolve("r", "app.tsx", app, Idx({"app.tsx": app, "page.tsx": page}))
    assert {e.dst.split(":", 2)[2] for e in found if e.kind == "handled_by"} == {"page.tsx#OrdersPage"}


def test_references_are_unchanged():
    files = {
        "api/client.ts": _f(defs=[_d("get")]),
        "helper.ts": _f(defs=[_d("help")]),
        "lib/index.ts": _f(defs=[_d("lib")]),
        "m.ts": _f(defs=[_d("x")]),
        "side.ts": _f(defs=[_d("x")]),
        "src/main.ts": _f(
            imports=[Import("../api/client", "get", "fetch", 0, 1), Import("../helper.js", "", "", 0, 2), Import("../lib", "*", "lib", 0, 3),
                     Import("react", "x", "x", 0, 4), Import("../m", "default", "x", 0, 5), Import("../side", "", "", 0, 6)],
            refs=[Ref("fetch", 5, ""), Ref("lib.lib", 6, ""), Ref("this.x", 7, ""), Ref("super.x", 8, ""), Ref("nope.x", 9, "")],
        ),
        "src/main.test.ts": _f(imports=[Import("./main", "", "", 0, 1)]),
    }
    index = Idx(files)
    e = _edges("src/main.ts", files["src/main.ts"], index)
    assert {x for x in e if x[0] in ("imports", "references", "tests")} == {
        ("imports", "src/main.ts#", "api/client.ts#", "exact"), ("imports", "src/main.ts#", "helper.ts#", "exact"),
        ("imports", "src/main.ts#", "lib/index.ts#", "exact"), ("imports", "src/main.ts#", "m.ts#", "exact"),
        ("imports", "src/main.ts#", "side.ts#", "exact"),
        ("references", "src/main.ts#", "api/client.ts#get", "heuristic"), ("references", "src/main.ts#", "lib/index.ts#lib", "heuristic"),
    }
    assert {x for x in _edges("src/main.test.ts", files["src/main.test.ts"], index) if x[0] in ("imports", "tests")} == {
        ("imports", "src/main.test.ts#", "src/main.ts#", "exact"), ("tests", "src/main.test.ts#", "src/main.ts#", "heuristic")}


def test_every_key_resolve_asks_is_wanted():
    """Keys asked while resolving are wanted by the file, but those of an `own_file=False` scope (a supertype's or a
    barrel's file, whose imports are not this file's wanted keys: the plan's Decision 3 gap), which are that file's own."""
    asked: list[str] = []

    class Spy(Idx):
        def providers(self, key: str) -> list[str]:
            asked.append(key)
            return super().providers(key)

    svc, files = _crowd(3)
    base = _f(defs=[_class("Base", 1, 2)])
    svc = _f(imports=[*svc.imports, Import("./base", "Base", "Base", 0, 3)], defs=svc.defs, binds=svc.binds,
             refs=[*svc.refs, Ref("Base", 2, "Svc", "inherit")])
    files = {**files, "svc.ts": svc, "base.ts": base}
    spy = Spy(files)
    asked.clear()
    resolve("r", "svc.ts", svc, spy)
    here = wanted("svc.ts", svc)
    gap = wanted("repos/index.ts", files["repos/index.ts"])
    assert set(asked) - here <= gap  # the exemption: only the barrel file's own keys
    assert set(asked) - here  # and the barrel was in fact read through
    asked.clear()
    plain = _f(imports=[Import("./base", "Base", "Base", 0, 1)], defs=[_class("X", 2, 5), _method("X.m", 3, 4)],
               refs=[Ref("Base", 2, "X", "inherit"), Ref("this.m", 4, "X.m", "call")])
    resolve("r", "x.ts", plain, Spy({"x.ts": plain, "base.ts": base}))
    assert set(asked) <= wanted("x.ts", plain)


def test_the_script_scope_names_what_a_file_imports_and_charges_other_files():
    base = _f(imports=[Import("./b", "B", "B", 0, 1)])
    b = _f(defs=[_class("B", 1, 2)])
    svc = _f(imports=[Import("./base", "*", "base", 0, 1)])
    index = Idx({"svc.ts": svc, "base.ts": base, "b.ts": b})
    lookups = _Lookups(index)
    scope = ScriptScope("svc.ts", svc, index, lookups)
    assert scope.imported == ["base.ts"]
    assert lookups.spent == 0  # the file's own imports are free
    assert scope.symbols("base.B") == [("b.ts", "B")]  # `base.ts` holds no `B`, but re-exports it: one hop
    assert lookups.spent > 0  # the hop read the barrel's imports in an `own_file=False` scope, which are charged
    fresh = _Lookups(index)
    other = ScriptScope("base.ts", base, index, fresh, own_file=False)
    assert other.imported == ["b.ts"]
    assert fresh.spent > 0 and not fresh.charged


# --- the name fallback of plain JavaScript (the plan's Decision 1) ---


def _svc(cls: str = "OrderService", method: str = "placeOrder") -> Facts:
    return _f(defs=[_class(cls, 1, 5), _method(f"{cls}.{method}", 2, 3)])


def _app(lang: str, *refs: Ref, binds=()) -> Facts:
    return _f(lang, defs=[_d("run", "function", 1, 9)], refs=list(refs), binds=list(binds))


def _fallbacks(path: str, facts: Facts, files: dict[str, Facts]) -> set[tuple[str, str, str, str]]:
    return _kinds(_edges(path, facts, Idx({path: facts, **files})), "calls")


def test_fallback_unique_name():
    app = _app("javascript", Ref("x.placeOrder", 3, "run", "call"))
    assert _fallbacks("app.js", app, {"svc.ts": _svc()}) == {("calls", "app.js#run", "svc.ts#OrderService.placeOrder", "heuristic")}


def test_fallback_three_way_fan_out():
    app = _app("javascript", Ref("x.charge", 3, "run", "call"))
    files = {f"c{i}.js": _svc(f"C{i}", "charge") for i in range(3)}
    assert _fallbacks("app.js", app, files) == {("calls", "app.js#run", f"c{i}.js#C{i}.charge", "heuristic") for i in range(3)}


def test_fallback_past_the_cap_or_on_the_stoplist():
    app = _app("javascript", Ref("x.charge", 3, "run", "call"))
    files = {f"c{i}.js": _svc(f"C{i}", "charge") for i in range(NAME_FALLBACK_MAX + 1)}
    assert not _fallbacks("app.js", app, files)
    assert not _fallbacks("app.js", _app("javascript", Ref("x.save", 3, "run", "call")), {"repo.ts": _svc("Repo", "save")})
    many = {"big.js": _f("javascript", defs=[_class("A", 1, 20), *(_method(f"{c}.charge", 2 + i, 2 + i) for i, c in enumerate("ABCD"))])}
    assert not _fallbacks("app.js", app, many)  # four methods in one file are past the cap too


def test_typescript_never_falls_back():
    ref = Ref("x.placeOrder", 3, "run", "call")
    for lang in ("typescript", "tsx"):
        assert not _fallbacks("app.ts", _app(lang, ref), {"svc.ts": _svc()})
        bound = _app(lang, ref, binds=[Bind("", "x", "Gone", (), "local", 1)])
        assert not _fallbacks("app.ts", bound, {"svc.ts": _svc()})


def test_a_typed_call_does_not_fall_back():
    app = _f("javascript", imports=[Import("./svc", "OrderService", "OrderService", 0, 1)],
             defs=[_class("Ctl", 2, 8), _method("Ctl.go", 3, 6)], refs=[Ref("this.repo.placeOrder", 4, "Ctl.go", "call")],
             binds=[Bind("Ctl", "repo", "OrderService", (), "field", 2)])
    other = {"other.js": _svc("Other", "placeOrder")}
    assert _fallbacks("app.js", app, {"svc.ts": _svc(), **other}) == {
        ("calls", "app.js#Ctl.go", "svc.ts#OrderService.placeOrder", "exact")}


def test_a_fallback_makes_no_reference_edge():
    app = _app("javascript", Ref("x.placeOrder", 3, "run", "call"))
    edges = _edges("app.js", app, Idx({"app.js": app, "svc.ts": _svc()}))
    assert not _kinds(edges, "references")


def test_fallback_name():
    assert fallback_name(Ref("x.placeOrder", 1, "", "call")) == "placeOrder"
    assert fallback_name(Ref("a.b.placeOrder", 1, "", "call")) == "placeOrder"
    assert fallback_name(Ref("placeOrder", 1, "", "call")) is None  # one segment
    assert fallback_name(Ref("x.save", 1, "", "call")) is None  # on the stoplist
    assert fallback_name(Ref("x.placeOrder", 1, "", "construct")) is None
    assert fallback_name(Ref("x.placeOrder", 1, "", "")) is None


def test_fallback_keys():
    svc = _f(defs=[_class("OrderService", 1, 9), _method("OrderService.placeOrder", 2, 3), _method("OrderService.constructor", 4, 5),
                   _method("OrderService.Inner.deep", 6, 7), _d("free", "function", 8, 8)])
    assert {k for k in provided("svc.ts", svc) if k.startswith("method:")} == {"method:js:placeOrder"}
    ref = Ref("x.placeOrder", 3, "run", "call")
    assert "method:js:placeOrder" in wanted("app.js", _app("javascript", ref))
    assert "method:js:placeOrder" not in wanted("app.ts", _app("typescript", ref))
    assert "method:js:save" not in wanted("app.js", _app("javascript", Ref("x.save", 3, "run", "call")))
    app = _app("javascript", Ref("x.charge", 3, "run", "call"))
    files = {f"c{i}.js": _svc(f"C{i}", "charge") for i in range(NAME_FALLBACK_MAX)}
    assert len(_fallbacks("app.js", app, files)) == NAME_FALLBACK_MAX
    files["extra.js"] = _svc("Extra", "charge")  # a fourth provider of the key changes app.js's edges
    assert not _fallbacks("app.js", app, files)


def test_fallback_is_bounded(monkeypatch):  # hostile input: a file of thousands of distinct names
    count = 2000
    lib = _f("javascript", defs=[_class("K", 1, count + 2), *(_method(f"K.m{i}", i + 2, i + 2) for i in range(count))])
    app = _app("javascript", *(Ref(f"x.m{i}", 3, "run", "call") for i in range(count)))
    asked: list[str] = []

    class Spy(Idx):
        def providers(self, key: str) -> list[str]:
            asked.append(key)
            return super().providers(key)

    index = Spy({"app.js": app, "lib.js": lib})
    asked.clear()
    _, edges = resolve("r", "app.js", app, index)
    assert len([k for k in asked if k.startswith("method:js:")]) == count
    assert len([e for e in edges if e.kind == "calls"]) == count
    monkeypatch.setattr(graph_resolve_core, "MAX_LOOKUPS", 50)
    asked.clear()
    _, edges = resolve("r", "app.js", app, index)
    assert len([k for k in asked if k.startswith("method:js:")]) == 50
    assert len([e for e in edges if e.kind == "calls"]) == 50


# --- binds and stores (NestJS, CQRS, implementations, ORM entities) ---


def _iface(name: str, signature: str = "") -> Def:
    return Def(name, "class", 1, 3, signature or f"interface {name}", "", True)


def _implementer(iface: str, origin: str, cls: str = "Impl", lang: str = "typescript") -> Facts:
    return _f(lang, imports=[Import(origin, iface, iface, 0, 1)], defs=[_class(cls, 2, 5)], refs=[Ref(iface, 2, cls, "inherit")])


def _binds(path: str, facts: Facts, files: dict[str, Facts]) -> set[tuple[str, str, str, str]]:
    return _kinds(_edges(path, facts, Idx({path: facts, **files})), "binds")


def test_nest_registration_binds():
    port = _f(defs=[_iface("OrdersPort")])
    service = _f(defs=[_class("OrderService", 1, 5)])
    module = _f(imports=[Import("./orders.port", "OrdersPort", "OrdersPort", 0, 1), Import("./order.service", "OrderService", "OrderService", 0, 2)],
                wires=[Wire("register", "OrdersPort", "OrderService", 4)])
    got = _binds("app.module.ts", module, {"orders.port.ts": port, "order.service.ts": service})
    assert got == {("binds", "orders.port.ts#OrdersPort", "order.service.ts#OrderService", "exact")}


def test_cqrs_binds():
    message = _f(defs=[_class("PlaceOrder", 1, 3)])
    handler = _f(imports=[Import("./place-order", "PlaceOrder", "PlaceOrder", 0, 1)],
                 defs=[_class("PlaceOrderHandler", 2, 8), _method("PlaceOrderHandler.execute", 3, 5)],
                 wires=[Wire("handles", "PlaceOrder", "PlaceOrderHandler.execute", 3)])
    got = _binds("handler.ts", handler, {"place-order.ts": message})
    assert got == {("binds", "place-order.ts#PlaceOrder", "handler.ts#PlaceOrderHandler.execute", "exact")}


def test_hostile_registrations_are_bounded():
    both = _f(imports=[Import("./a", "A", "A", 0, 1), Import("./b", "B", "B", 0, 2)],
              wires=[Wire("register", "A", "B", 3), Wire("register", "B", "A", 4), Wire("register", "A", "A", 5)])
    files = {"a.ts": _f(defs=[_class("A", 1, 2)]), "b.ts": _f(defs=[_class("B", 1, 2)])}
    assert _binds("m.ts", both, files) == {("binds", "a.ts#A", "b.ts#B", "exact"), ("binds", "b.ts#B", "a.ts#A", "exact")}


def test_implementations_bind_heuristically():  # Success criterion 4
    clock = _f(defs=[_iface("IClock")])
    one = {"sys.ts": _implementer("IClock", "./clock", "SystemClock")}
    assert _binds("clock.ts", clock, one) == {("binds", "clock.ts#IClock", "sys.ts#SystemClock", "heuristic")}
    two = {**one, "fake.ts": _implementer("IClock", "./clock", "FakeClock")}
    assert len(_binds("clock.ts", clock, two)) == 2
    crowd = {f"i{n}.ts": _implementer("IClock", "./clock", f"C{n}") for n in range(MAX_SAME_NAME)}
    assert len(_binds("clock.ts", clock, crowd)) == MAX_SAME_NAME
    crowd[f"i{MAX_SAME_NAME}.ts"] = _implementer("IClock", "./clock", "Extra")
    assert not _binds("clock.ts", clock, crowd)
    other = {"other.ts": _f(defs=[_iface("IClock")]), "mine.ts": _implementer("IClock", "./other", "Mine")}
    assert not _binds("clock.ts", clock, other)  # a same-named IClock of another file
    base = {"b.js": _implementer("IClock", "./clock", "Base", "javascript")}
    js_clock = _f("javascript", defs=[Def("IClock", "class", 1, 3, "class IClock", "", True)])
    assert not _binds("clock.js", js_clock, base)  # a JavaScript base class is never abstract
    same = _f(imports=[], defs=[_iface("IClock"), _class("Local", 4, 6)], refs=[Ref("IClock", 4, "Local", "inherit")])
    assert _binds("clock.ts", same, {}) == {("binds", "clock.ts#IClock", "clock.ts#Local", "heuristic")}


def test_a_namespace_imported_interface_is_implemented_too():
    clock = _f(defs=[_iface("IClock")])
    impl = _f(imports=[Import("./clock", "*", "clk", 0, 1)], defs=[_class("SystemClock", 2, 5)], refs=[Ref("clk.IClock", 2, "SystemClock", "inherit")])
    assert _binds("clock.ts", clock, {"sys.ts": impl}) == {("binds", "clock.ts#IClock", "sys.ts#SystemClock", "heuristic")}


def test_five_hundred_implementers_make_no_edge_within_the_budget():
    clock = _f(defs=[_iface("IClock")])
    files = {f"i{n}.ts": _implementer("IClock", "./clock", f"C{n}") for n in range(500)}
    asked: list[str] = []

    class Spy(Idx):
        def providers(self, key: str) -> list[str]:
            asked.append(key)
            return super().providers(key)

    index = Spy({"clock.ts": clock, **files})
    asked.clear()
    _, edges = resolve("r", "clock.ts", clock, index)
    assert not [e for e in edges if e.kind == "binds"]
    assert len(set(asked)) <= graph_resolve_core.MAX_LOOKUPS


def _store_service(origin: str, how: str = "field", ref: str = "this.repo.save") -> Facts:
    owner = "OrderService" if how == "field" else "OrderService.place"
    return _f(imports=[Import(origin, "Repository", "Repository", 0, 1), Import("./order.entity", "Order", "Order", 0, 2)],
              defs=[_class("OrderService", 2, 9), _method("OrderService.place", 3, 8)], refs=[Ref(ref, 5, "OrderService.place", "call")],
              binds=[Bind(owner, "repo", "Repository", ("Order",), how, 3)])


def _stores(path: str, facts: Facts, files: dict[str, Facts]) -> set[tuple[str, str, str, str]]:
    return _kinds(_edges(path, facts, Idx({path: facts, **files})), "stores")


def test_stores():
    entity = {"order.entity.ts": _f(defs=[_class("Order", 1, 4)])}
    want = {("stores", "svc.ts#OrderService.place", "order.entity.ts#Order", "heuristic")}
    assert _stores("svc.ts", _store_service("typeorm"), entity) == want
    assert _stores("svc.ts", _store_service("typeorm", "param", "repo.find"), entity) == want
    assert not _stores("svc.ts", _store_service("./repo"), entity)  # a project's own `Repository`
    model = {"order.model.ts": _f(defs=[_d("OrderModel", "constant", 1, 1), _class("OrderDoc", 2, 4)],
                                  wires=[Wire("entity", "OrderModel", "OrderDoc", 5)])}
    caller = _f(imports=[Import("./order.model", "OrderModel", "OrderModel", 0, 1)], defs=[_d("run", "function", 2, 6)],
                refs=[Ref("OrderModel.find", 3, "run", "call")])
    assert _stores("app.ts", caller, model) == {("stores", "app.ts#run", "order.model.ts#OrderDoc", "heuristic")}
    sequelize = {"order.ts": _f(defs=[_class("Order", 1, 4)], wires=[Wire("entity", "Order", "Order", 1)])}
    caller = _f(imports=[Import("./order", "Order", "Order", 0, 1)], defs=[_d("run", "function", 2, 6)],
                refs=[Ref("Order.findAll", 3, "run", "call")])
    assert _stores("app.ts", caller, sequelize) == {("stores", "app.ts#run", "order.ts#Order", "heuristic")}
    plain = {"order.ts": _f(defs=[_class("Order", 1, 4)])}  # no entity wire: not an entity
    assert not _stores("app.ts", caller, plain)


def test_impl_keys_are_wanted_and_provided():
    clock = _f(defs=[_iface("IClock"), _class("Plain", 4, 6)])
    impl = _implementer("IClock", "./clock", "SystemClock")
    assert provided("sys.ts", impl) >= {"impl:js:IClock"}
    assert "impl:js:IClock" in wanted("clock.ts", clock)
    assert "impl:js:Plain" not in wanted("clock.ts", clock)
    assert not [k for k in wanted("clock.js", _f("javascript", defs=[Def("IClock", "class", 1, 3, "class IClock", "", True)]))
                if k.startswith("impl:")]
    qualified = _f(imports=[Import("./clock", "*", "clk", 0, 1)], refs=[Ref("clk.IClock", 2, "X", "inherit")])
    assert "impl:js:IClock" in provided("q.ts", qualified)
    changed = _implementer("IOther", "./clock", "SystemClock")
    assert "impl:js:IClock" not in provided("sys.ts", changed)  # the interface's file wants the key, so it is re-resolved
