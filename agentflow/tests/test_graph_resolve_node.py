"""graph_resolve for TypeScript and JavaScript (K9a-node): calls, inherits, handled_by and renders, on hand-built facts."""

from __future__ import annotations

from agentflow.graph_model import Bind, Def, Facts, Import, Ref, Route
from agentflow.graph_resolve import MAX_SAME_NAME, ScriptScope, _Lookups, resolve, wanted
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
