"""graph_syntax's TypeScript, TSX and JavaScript walker (K9a-node): how a name is used, receiver calls, typed members and
JSX, read in the locked worker and never in the engine."""

from __future__ import annotations

import ast
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from agentflow import graph_model as gm
from agentflow import graph_http_script, graph_parse, graph_screens, graph_syntax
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


TS = b'''import { Injectable } from "@nestjs/common";
import { Repository } from "typeorm";
import { Base, IAudited } from "./base";
@Injectable() export class OrderService extends Base implements IAudited {
  private clock: IClock | null; private cache = new Map();
  constructor(private readonly repo: Repository<Order>, svc: Mailer, n: number) { super(); }
  async place(cmd: PlaceOrder) { const r = new Receipt(); r.print(); await this.repo?.save(cmd); this.repo!.find(); super.log(); this.audit(); }
  create = async (req: Request) => { this.place(req.body); };
  audit() {} }
'''

JS = b'''const Repo = require("./repo");
class Svc { constructor(repo) { this.repo = new Repo(); repo.close(); } run(x) { this.repo.find(); x.go(); console.log(x); } }
'''

TSX = b'''export default function OrdersPage() { return <Layout><Ui.Card/><div/><OrderList items={[]}/></Layout>; }
'''


def _refs(facts: gm.Facts, scope: str | None = None, how: str | None = None) -> set[tuple[str, str, str]]:
    return {(r.name, r.scope, r.how) for r in facts.refs
            if (scope is None or r.scope == scope) and (how is None or r.how == how)}


def test_how_labels(exact):
    f = exact.parse("api/orders.ts", "typescript", TS)
    assert _refs(f) >= {("Base", "OrderService", "inherit"), ("IAudited", "OrderService", "inherit"),
                        ("Injectable", "OrderService", "decorate"), ("Receipt", "OrderService.place", "construct")}
    assert "syntax_error" not in f.notes


def test_receiver_calls(exact):
    f = exact.parse("api/orders.ts", "typescript", TS)
    calls = {name for name, _, _ in _refs(f, "OrderService.place", "call")}
    assert calls == {"r.print", "this.repo.save", "this.repo.find", "super.log", "this.audit"}


def test_arrow_field_is_a_method(exact):
    f = exact.parse("api/orders.ts", "typescript", TS)
    kinds = {d.name: d.kind for d in f.defs}
    assert kinds["OrderService.create"] == "method"
    assert ("this.place", "OrderService.create", "call") in _refs(f)


def test_binds(exact):
    f = exact.parse("api/orders.ts", "typescript", TS)
    assert [(b.owner, b.name, b.type, b.args, b.how) for b in f.binds] == [
        ("OrderService", "clock", "IClock", (), "field"),
        ("OrderService", "repo", "Repository", ("Order",), "field"),
        ("OrderService.constructor", "svc", "Mailer", (), "param"),
        ("OrderService.place", "cmd", "PlaceOrder", (), "param"),
        ("OrderService.place", "r", "Receipt", (), "local"),
        ("OrderService.create", "req", "Request", (), "param"),
    ]


def test_type_shapes_that_give_a_bind_and_those_that_give_none(exact):
    src = b'''class K { constructor(a: ns.sub.Foo<Bar, Baz[], q.Qux>, b: A | B, c: A[], d: [A, B], e: () => A, f: { x: A },
  g: any, h: unknown, i: string, j: undefined | Maybe, k?: Opt, l: Promise<void> | null) {} }
function f(m: Map<string, Q>, ...rest: R[]) { let u: Late | undefined; const v: V = make(); const { w }: W = z; }
'''
    f = exact.parse("api/shapes.ts", "typescript", src)
    assert [(b.owner, b.name, b.type, b.args, b.how) for b in f.binds] == [
        ("K.constructor", "a", "ns.sub.Foo", ("Bar", "q.Qux"), "param"),
        ("K.constructor", "j", "Maybe", (), "param"),
        ("K.constructor", "k", "Opt", (), "param"),
        ("K.constructor", "l", "Promise", (), "param"),
        ("f", "m", "Map", ("Q",), "param"),
        ("f", "u", "Late", (), "local"),
        ("f", "v", "V", (), "local"),
    ]


def test_a_top_level_local_has_no_owner_and_new_without_a_type_binds_the_class(exact):
    f = exact.parse("api/main.ts", "typescript", b"const svc = new Mailer<Smtp>();\nconst n = new ns.Pool();\nconst x = make();\n")
    assert [(b.owner, b.name, b.type, b.args, b.how) for b in f.binds] == [
        ("", "svc", "Mailer", ("Smtp",), "local"), ("", "n", "ns.Pool", (), "local")]


def test_a_typed_arrow_const_binds_its_parameters_not_itself(exact):
    f = exact.parse("api/h.ts", "typescript", b"export const handle: Handler = async (req: Request) => { return req; };\n")
    assert [(b.owner, b.name, b.type, b.how) for b in f.binds] == [("handle", "req", "Request", "param")]


def test_javascript_constructor_binds(exact):
    f = exact.parse("lib/svc.js", "javascript", JS)
    assert [(b.owner, b.name, b.type, b.args, b.how) for b in f.binds] == [("Svc", "repo", "Repo", (), "field")]


def test_javascript_keeps_untyped_receiver_calls(exact):
    f = exact.parse("lib/svc.js", "javascript", JS)
    calls = _refs(f, how="call")
    assert ("repo.close", "Svc.constructor", "call") in calls
    assert {("this.repo.find", "Svc.run", "call"), ("x.go", "Svc.run", "call")} <= calls
    assert "console.log" not in {name for name, _, _ in _refs(f)}


def test_typescript_drops_untyped_receiver_calls(exact):
    src = JS.replace(b'const Repo = require("./repo");', b'import Repo from "./repo";')
    f = exact.parse("lib/svc.ts", "typescript", src)
    names = {name for name, _, _ in _refs(f)}
    assert "repo.close" not in names and "x.go" not in names
    assert "this.repo.find" in names and "console.log" not in names


def test_a_typed_head_keeps_its_receiver_call_in_typescript_only_where_it_is_visible(exact):
    src = b"class K { a(x: Foo) { x.go(); } b() { x.go(); } }\nfunction g(y: Bar) { y.stop(); }\n"
    f = exact.parse("lib/vis.ts", "typescript", src)
    assert _refs(f, how="call") == {("x.go", "K.a", "call"), ("y.stop", "g", "call")}


def test_jsx_renders(exact):
    f = exact.parse("web/orders.tsx", "tsx", TSX)
    assert _refs(f, how="render") == {("Layout", "OrdersPage", "render"), ("Ui.Card", "OrdersPage", "render"),
                                      ("OrderList", "OrdersPage", "render")}
    assert "div" not in {name for name, _, _ in _refs(f)}


def _default_name(exact, lang: str, src: str) -> str:
    """`_Walk.default_name` after a walk, read where the grammars are: a child of the same locked packages."""
    uv = shutil.which("uv")
    code = ("import sys\nfrom agentflow import graph_syntax as g\n"
            "body = sys.argv[2].encode()\nw = g._WALKERS[sys.argv[1]](body, sys.argv[1], body.count(b'\\n') + 1)\n"
            "w.facts(g._load()[sys.argv[1]].parse(body).root_node, 'x.' + sys.argv[1])\nprint(repr(w.default_name))\n")
    pins = [arg for k, v in graph_syntax.PINS.items() for arg in ("--with", f"{k}=={v}")]
    offline = ["--offline"] if exact.mode == "offline" else []
    argv = [uv, "run", "--quiet", "--no-project", "--no-config", *offline, "--python", sys.executable, *pins,
            "python", "-c", code, lang, src]
    env = {**graph_parse.worker_env(), "PYTHONPATH": str(Path(graph_syntax.__file__).resolve().parent.parent)}
    out = subprocess.run(argv, capture_output=True, env=env, timeout=120, text=True)
    assert out.returncode == 0, out.stderr
    return ast.literal_eval(out.stdout.strip())  # the repr of one str, printed by the code above


@pytest.mark.parametrize("lang,src,want", [
    ("typescript", "export default class { }", "default"),
    ("typescript", "const A = () => null; export default A;", "A"),
    ("typescript", "export default connect(m)(A);", ""),
    ("typescript", "import B from './b'; export default B;", ""),
    ("typescript", "export default class Page { }", "Page"),
    ("javascript", "export default function () {}", "default"),
    ("tsx", TSX.decode(), "OrdersPage"),
    ("typescript", "export function other() {}", ""),
])
def test_default_name_forms(exact, lang, src, want):
    assert _default_name(exact, lang, src) == want


def test_hostile_jsx_and_chains_are_bounded(exact):
    t0 = time.monotonic()
    f = exact.parse("web/deep.tsx", "tsx", b"export function P() { return " + b"<A>" * 5000 + b"</A>" * 5000 + b"; }\n")
    assert time.monotonic() - t0 < 2.0
    assert f.defs and not any(n.startswith("parser_") for n in f.notes)
    t0 = time.monotonic()
    f = exact.parse("api/chain.ts", "typescript", b"class K { m() { this" + b".a" * 10_000 + b"(); this.ok(); } }\n")
    assert time.monotonic() - t0 < 2.0
    assert "dropped 1 references with names outside [A-Za-z0-9_$.]" in f.notes
    assert _refs(f, how="call") == {("this.ok", "K.m", "call")}


def test_a_long_implements_list_is_linear(exact):
    src = b"interface I {}\nclass C implements " + b", ".join(b"A%d" % i for i in range(20_000)) + b" { m() {} }\n"
    t0 = time.monotonic()
    f = exact.parse("api/many.ts", "typescript", src)
    assert time.monotonic() - t0 < 2.0
    assert not any(n.startswith("parser_") for n in f.notes)
    assert {"C", "C.m"} <= {d.name for d in f.defs}


# --- Express, Fastify and Koa routers (Task 2) ---

# `place` is imported on line 2, so the references inside the arrow function are facts and the lines stay put
EXPRESS = b'''import express, { Router } from "express";
import * as ctrl from "./orders.controller"; import { place } from "./orders";
const app = express();
const orders = Router();
orders.get("/:id", auth, validate(schema), ctrl.show);
orders.post("/", (req, res) => { res.json(place(req.body)); });
app.use("/api/orders", orders);
app.get("env");
app.get("/health", health);
'''


def _routes(f: gm.Facts) -> list[tuple[str, str, str, int]]:
    return [(r.method, r.path, r.handler, r.line) for r in f.routes]


def test_express_routes(exact):
    f = exact.parse("api/orders.routes.ts", "typescript", EXPRESS)
    assert _routes(f) == [("GET", "/api/orders/:", "ctrl.show", 5), ("POST", "/api/orders", "$handler_6", 6),
                          ("GET", "/health", "health", 9)]
    assert [(r.kind, r.name) for r in f.routes] == [("http", "ctrl.show"), ("http", "$handler_6"), ("http", "health")]
    assert not any("routes_skipped" in n for n in f.notes)


def test_inline_handler_is_a_definition(exact):
    f = exact.parse("api/orders.routes.ts", "typescript", EXPRESS)
    assert [(d.name, d.kind, d.line, d.end) for d in f.defs if d.name.startswith("$handler")] == [
        ("$handler_6", "function", 6, 6)]
    assert ("place", "$handler_6", "call") in _refs(f)
    assert {r.name for r in f.refs if r.scope == "" and r.line == 6} == {"orders.post"}  # the call, not its handler body


def test_inline_handler_inside_a_function_is_scoped_to_it(exact):
    src = (b'import { Router } from "express";\nconst r = Router();\n'
           b'export function mount(svc: Svc) {\n  r.get("/a", (req: Request) => { svc.go(req); });\n}\n')
    f = exact.parse("api/mount.ts", "typescript", src)
    assert _routes(f) == [("GET", "/a", "mount.$handler_4", 4)]
    assert ("mount.$handler_4", "function", 4, 4) in {(d.name, d.kind, d.line, d.end) for d in f.defs}
    assert [(b.owner, b.name, b.type) for b in f.binds if b.how == "param"] == [
        ("mount", "svc", "Svc"), ("mount.$handler_4", "req", "Request")]
    assert ("svc.go", "mount.$handler_4", "call") in _refs(f)


def test_koa_prefix_and_fastify_forms(exact):
    koa = b'import Router from "@koa/router"; const r = new Router({ prefix: "/v1" }); r.get("/items", list);\n'
    f = exact.parse("api/koa.ts", "typescript", koa)
    assert [(r.method, r.path, r.handler) for r in f.routes] == [("GET", "/v1/items", "list")]
    fastify = b'''import Fastify from "fastify";
const f = Fastify();
f.route({ method: ["GET", "HEAD"], url: "/p", handler: show });
f.register(plugin, { prefix: "/x" });
async function plugin(app) { app.get("/y", { schema: s }, yHandler); }
'''
    f = exact.parse("api/fastify.ts", "typescript", fastify)
    assert sorted((r.method, r.path, r.handler) for r in f.routes) == [
        ("GET", "/p", "show"), ("GET", "/x/y", "yHandler"), ("HEAD", "/p", "show")]


def test_express_route_chains(exact):
    src = b'import express from "express";\nconst app = express();\napp.route("/books").get(list).post((req, res) => {});\n'
    f = exact.parse("api/books.ts", "typescript", src)
    assert sorted(_routes(f)) == [("GET", "/books", "list", 3), ("POST", "/books", "$handler_3", 3)]
    assert ("$handler_3", "function", 3, 3) in {(d.name, d.kind, d.line, d.end) for d in f.defs}


def test_typed_parameter_and_plugin_receivers(exact):
    typed = b'import { Router } from "express"; export function mount(r: Router) { r.delete("/z", del); }\n'
    f = exact.parse("api/typed.ts", "typescript", typed)
    assert [(r.method, r.path, r.handler) for r in f.routes] == [("DELETE", "/z", "del")]
    plugin = b'import fp from "fastify-plugin"; export default fp(async (f) => { f.get("/q", q); });\n'
    f = exact.parse("api/plugin.ts", "typescript", plugin)
    assert [(r.method, r.path, r.handler) for r in f.routes] == [("GET", "/q", "q")]


def test_a_typed_plugin_receiver_is_one_definition_and_keeps_its_prefix(exact):
    named = b'''import Fastify, { FastifyInstance } from "fastify";
const f = Fastify();
f.register(plugin, { prefix: "/x" });
async function plugin(app: FastifyInstance) { app.get("/y", yHandler); }
'''
    inline = b'''import Fastify, { FastifyInstance } from "fastify";
const f = Fastify();
f.register(async (app: FastifyInstance) => { app.get("/y", yHandler); }, { prefix: "/x" });
'''
    wrapped = b'''import fp from "fastify-plugin";
import { FastifyInstance } from "fastify";
export default fp(async (f: FastifyInstance) => { f.get("/y", yHandler); });
'''
    for src, want in ((named, "/x/y"), (inline, "/x/y"), (wrapped, "/y")):
        f = exact.parse("api/plugin.ts", "typescript", src)
        assert [(r.method, r.path, r.handler) for r in f.routes] == [("GET", want, "yHandler")]
        assert not any("routes_skipped" in n for n in f.notes)


def test_no_router_without_the_import(exact):
    f = exact.parse("api/orders.routes.ts", "typescript", EXPRESS.split(b"\n", 1)[1])
    assert f.routes == ()


COMMONJS = b'''const express = require("express");
const Router = require("@koa/router");
const app = express();
const router = express.Router();
const koa = new Router({ prefix: "/v2" });
router.post("/:id/items", add);
koa.get("/total", (ctx) => { ctx.body = 0; });
app.use("/api", router);
app.get("/health", (req, res) => { res.json({}); });
'''


def test_routes_of_a_commonjs_file_are_read_with_its_require_imports(exact):
    """`require` imports gate the routers like `import` does, and each one is an import once."""
    f = exact.parse("legacy/server.js", "javascript", COMMONJS)
    assert sorted(_routes(f)) == [("GET", "/health", "$handler_9", 9), ("GET", "/v2/total", "$handler_7", 7),
                                  ("POST", "/api/:/items", "add", 6)]
    assert [(i.module, i.name, i.alias) for i in f.imports] == [("express", "default", "express"), ("@koa/router", "default", "Router")]
    assert {("$handler_9", "function", 9, 9), ("$handler_7", "function", 7, 7)} <= {(d.name, d.kind, d.line, d.end) for d in f.defs}


def test_a_nested_require_is_an_import_once(exact):
    src = b'function load() { const express = require("express"); return express; }\nconst fs = require("fs");\n'
    f = exact.parse("legacy/load.js", "javascript", src)
    assert sorted((i.module, i.alias) for i in f.imports) == [("express", "express"), ("fs", "fs")]


def test_an_abstract_method_is_a_method_of_its_class(exact):
    """An abstract method has no body, but a call through the abstract type lands on it, so it is a definition;
    an overload signature written before the body is not one more."""
    src = (b'export abstract class Port {\n  abstract find(id: string): Promise<number>;\n'
           b'  get(a: string): number;\n  get(a: any): number { return 1; }\n}\n')
    f = exact.parse("api/port.ts", "typescript", src)
    assert [(d.name, d.kind, d.line, d.end, d.signature) for d in f.defs if d.kind == "method"] == [
        ("Port.find", "method", 2, 2, "abstract find(id: string): Promise<number>"), ("Port.get", "method", 4, 4,
                                                                                          "get(a: any): number")]


def test_a_router_mounted_twice_has_a_route_under_each_prefix(exact):
    src = (b'import express, { Router } from "express";\nconst app = express(); const r = Router();\n'
           b'app.use("/v1", r); app.use("/v2", r); r.get("/ping", ping);\n')
    f = exact.parse("api/twice.ts", "typescript", src)
    assert sorted(r.path for r in f.routes) == ["/v1/ping", "/v2/ping"]


def test_a_receiver_assigned_twice_loses_its_prefix_and_is_counted(exact):
    src = (b'import express, { Router } from "express";\nconst app = express(); let r = Router(); r = Router();\n'
           b'const r2 = Router(); function f() { const r2 = Router(); }\n'
           b'app.use("/v1", r2); r2.get("/ping", ping);\n')
    f = exact.parse("api/dup.ts", "typescript", src)
    assert [r.path for r in f.routes] == ["/ping"]
    assert "routes_skipped: 2" in f.notes  # `r` and `r2` are each assigned twice


def test_a_non_literal_path_is_counted_and_a_call_with_one_argument_is_not_a_route(exact):
    src = b'import express from "express";\nconst app = express();\napp.get(base + "/x", h);\napp.get(path, h);\napp.get("/ok", h);\napp.get("env");\n'
    f = exact.parse("api/paths.ts", "typescript", src)
    assert _routes(f) == [("GET", "/ok", "h", 5)]
    assert "routes_skipped: 2" in f.notes


def test_a_router_call_is_not_also_an_axios_call(exact):
    src = b'import axios from "axios";\nimport express from "express";\nconst app = express();\napp.get("/health", h);\naxios.get("/users");\n'
    f = exact.parse("api/mixed.ts", "typescript", src)
    assert [(r.path) for r in f.routes] == ["/health"]
    assert [(c.method, c.path) for c in f.calls] == [("GET", "/users")]


def test_router_hostile_input(exact):
    head = b'import express, { Router } from "express";\nconst a = express(); const b = Router();\n'
    t0 = time.monotonic()
    f = exact.parse("api/cycle.ts", "typescript", head + b'a.use("/a", b); b.use("/b", a); a.get("/x", h); b.get("/y", h);\n')
    assert time.monotonic() - t0 < 3.0
    assert f.routes and all(len(r.path.split("/")) - 2 <= graph_http_script.ROUTER_PREFIX_DEPTH for r in f.routes)
    many = b"".join(b'app.get("/x%d", h);\n' % i for i in range(10_000))
    t0 = time.monotonic()
    f = exact.parse("api/many.ts", "typescript", b'import express from "express";\nconst app = express();\n' + many)
    assert time.monotonic() - t0 < 3.0
    assert len(f.routes) == gm.MAX_ROUTES
    assert any(n.startswith("routes_cut: ") for n in f.notes)
    t0 = time.monotonic()
    chain = b"mw, " * 10_000
    f = exact.parse("api/chain.ts", "typescript", b'import express from "express";\nconst app = express();\napp.get("/m", ' + chain + b"h);\n")
    assert time.monotonic() - t0 < 3.0
    assert [(r.path, r.handler) for r in f.routes] == [("/m", "")]


# --- screens ---


def _screens(f: gm.Facts) -> list[tuple[str, str]]:
    return [(r.path, r.handler) for r in f.routes if r.kind == "screen"]


def test_next_pages_need_a_gate(exact):
    plain = b"export default function About() { return <div/>; }\n"
    assert _screens(exact.parse("pages/about.tsx", "tsx", plain)) == []
    with_data = plain + b"export async function getStaticProps() { return { props: {} }; }\n"
    f = exact.parse("pages/about.tsx", "tsx", with_data)
    assert _screens(f) == [("/about", "About")]
    assert [(r.kind, r.method, r.line) for r in f.routes] == [("screen", "", 1)]
    gated = b'import Link from "next/link";\n' + plain
    assert _screens(exact.parse("pages/about.tsx", "tsx", gated)) == [("/about", "About")]


def test_next_app_pages_need_no_gate_and_other_files_give_none(exact):
    src = b"export default function Page() { return <div/>; }\n"
    assert _screens(exact.parse("app/orders/[id]/page.tsx", "tsx", src)) == [("/orders/:", "Page")]
    assert _screens(exact.parse("app/orders/layout.tsx", "tsx", src)) == []
    assert _screens(exact.parse("src/components/page.tsx", "tsx", src)) == []
    anon = b"export default () => <div/>;\n"
    assert _screens(exact.parse("app/page.tsx", "tsx", anon)) == [("/", "default")]


REACT_ROUTES = b'''import { Routes, Route } from "react-router-dom";
export const App = () => (
  <Routes><Route path="/orders" element={<Orders/>}><Route path=":id" element={<Order/>}/></Route></Routes>
);
'''

REACT_OBJECTS = b'''import { createBrowserRouter } from "react-router-dom";
const router = createBrowserRouter([{ path: "/", Component: Home, children: [{ path: "cart", element: <Cart/> }] }]);
'''


def test_react_router_elements_and_objects(exact):
    f = exact.parse("src/App.tsx", "tsx", REACT_ROUTES)
    assert _screens(f) == [("/orders", "Orders"), ("/orders/:", "Order")]
    assert [r.line for r in f.routes] == [3, 3]
    f = exact.parse("src/router.tsx", "tsx", REACT_OBJECTS)
    assert _screens(f) == [("/", "Home"), ("/cart", "Cart")]


def test_react_router_layouts_index_and_lazy_routes(exact):
    src = (b'import { Route, Routes as R } from "react-router";\n'
           b'const x = <R><Route element={<Layout/>}><Route index element={<Home/>}/>'
           b'<Route path="about" lazy={() => import("./about")}/>'
           b'<Route path="u" Component={Profile}/></Route></R>;\n')
    assert _screens(exact.parse("src/x.tsx", "tsx", src)) == [("/", "Home"), ("/about", ""), ("/u", "Profile")]


def test_angular_and_vue_tables(exact):
    ng = (b'import { Routes } from "@angular/router";\n'
          b'const routes: Routes = [{ path: "orders/:id", component: OrderComponent },'
          b' { path: "", redirectTo: "orders", pathMatch: "full" },'
          b' { path: "lazy", loadComponent: () => import("./l").then(m => m.L) }];\n')
    assert _screens(exact.parse("src/app.routes.ts", "typescript", ng)) == [("/orders/:", "OrderComponent"), ("/lazy", "")]
    forroot = (b'import { RouterModule } from "@angular/router";\n'
               b'@NgModule({ imports: [RouterModule.forRoot([{ path: "a", component: A, children: [{ path: "b", component: B }] }])] })\n'
               b'export class M {}\n')
    assert _screens(exact.parse("src/m.ts", "typescript", forroot)) == [("/a", "A"), ("/a/b", "B")]
    vue = (b'import { createRouter } from "vue-router";\n'
           b'const r = createRouter({ history, routes: [{ path: "/a", component: A }] });\n')
    assert _screens(exact.parse("src/router.ts", "typescript", vue)) == [("/a", "A")]
    bound = b'import { createRouter } from "vue-router";\nconst routes = [{ path: "/b", component: () => import("./B.vue") }];\n'
    assert _screens(exact.parse("src/router.js", "javascript", bound)) == [("/b", "")]


def test_a_screen_is_never_an_http_route(exact):
    for path, lang, src in (("src/App.tsx", "tsx", REACT_ROUTES), ("src/router.tsx", "tsx", REACT_OBJECTS),
                            ("pages/about.tsx", "tsx", b'import x from "next/link";\nexport default function A() {}\n')):
        f = exact.parse(path, lang, src)
        assert f.routes
        assert all(r.kind == "screen" and r.method == "" for r in f.routes)


def test_screens_need_their_import(exact):
    src = REACT_ROUTES.split(b"\n", 1)[1]
    assert _screens(exact.parse("src/App.tsx", "tsx", src)) == []
    assert _screens(exact.parse("src/router.tsx", "tsx", REACT_OBJECTS.split(b"\n", 1)[1])) == []
    assert _screens(exact.parse("src/a.ts", "typescript", b"const routes: Routes = [{ path: 'a', component: A }];\n")) == []


def test_a_screen_beside_express_routes_keeps_both(exact):
    f = exact.parse("pages/about.tsx", "tsx", b'import express from "express";\nimport L from "next/link";\n'
                    b'export default function A() {}\nconst app = express();\napp.get("/health", h);\n')
    assert [(r.kind, r.path) for r in f.routes] == [("http", "/health"), ("screen", "/about")]


def test_screen_hostile_input(exact):
    head = b'import { Routes, Route } from "react-router-dom";\n'
    deep = b'<Route path="a" element={<A/>}>' * 1000 + b"</Route>" * 1000
    t0 = time.monotonic()
    f = exact.parse("src/deep.tsx", "tsx", head + b"const x = <Routes>" + deep + b"</Routes>;\n")
    assert time.monotonic() - t0 < 3.0
    assert len(_screens(f)) == graph_screens.SCREEN_DEPTH
    assert any(n.startswith("routes_skipped: ") for n in f.notes)
    table = b'import { createBrowserRouter } from "react-router-dom";\n'
    nested = b"createBrowserRouter([" + b'{ path: "a", element: <A/>, children: [' * 1000 + b"]}" * 1000 + b"]);\n"
    t0 = time.monotonic()
    f = exact.parse("src/deeper.tsx", "tsx", table + nested)
    assert time.monotonic() - t0 < 3.0
    assert len(_screens(f)) == graph_screens.SCREEN_DEPTH
    assert any(n.startswith("routes_skipped: ") for n in f.notes)
    many = b"".join(b'<Route path="/x%d" element={<A/>}/>' % i for i in range(10_000))
    t0 = time.monotonic()
    f = exact.parse("src/many.tsx", "tsx", head + b"const x = <Routes>" + many + b"</Routes>;\n")
    assert time.monotonic() - t0 < 3.0
    assert len(_screens(f)) == graph_screens.SCREENS_PER_FILE
    assert any(n.startswith("screens_cut: ") for n in f.notes)
    odd = (b'const p = "a";\nconst x = <Routes><Route path={"/a" + p} element={<A/>}/><Route path={`/b/${p}`} element={<B/>}/>'
           b'<Route path={p} element={<C/>}/><Route path="/ok" element={<D/>}/></Routes>;\n')
    f = exact.parse("src/odd.tsx", "tsx", head + odd)
    assert _screens(f) == [("/ok", "D")]
    assert "routes_skipped: 3" in f.notes


# --- wires: NestJS providers, CQRS handlers and ORM entities ---


def _wires(f: gm.Facts) -> list[tuple[str, str, str]]:
    return [(w.how, w.src, w.dst) for w in f.wires]


NEST = b'''import { Module } from "@nestjs/common";
@Module({ providers: [OrderService, { provide: OrdersPort, useClass: OrderService }, { provide: "TOKEN", useClass: X }] })
export class OrdersModule {}
'''

CQRS = b'''import { CommandHandler, EventsHandler, ICommandHandler } from "@nestjs/cqrs";
@CommandHandler(PlaceOrder)
export class PlaceOrderHandler implements ICommandHandler<PlaceOrder> { async execute(c: PlaceOrder) {} }
@EventsHandler(Placed, Paid) class H { handle(e) {} }
'''


def test_nest_register_wires(exact):
    f = exact.parse("orders/orders.module.ts", "typescript", NEST)
    assert _wires(f) == [("register", "OrdersPort", "OrderService")]
    assert "wires_skipped: 1" in f.notes
    alias = NEST.replace(b"{ Module }", b"{ Module as M }").replace(b"@Module(", b"@M(")
    assert _wires(exact.parse("orders/orders.module.ts", "typescript", alias)) == [("register", "OrdersPort", "OrderService")]
    existing = b'import { Module } from "@nestjs/common";\n@Module({ providers: [{ provide: A, useExisting: B }, { provide: C, useValue: D }] })\nclass M {}\n'
    assert _wires(exact.parse("m.ts", "typescript", existing)) == [("register", "A", "B")]
    bare = b'import { Module } from "@nestjs/common";\n@Module({ providers: [OrderService], controllers: [{ provide: A, useClass: B }] })\nclass M {}\n'
    assert _wires(exact.parse("m.ts", "typescript", bare)) == []


def test_cqrs_handles_wires(exact):
    f = exact.parse("orders/place.handler.ts", "typescript", CQRS)
    assert _wires(f) == [("handles", "PlaceOrder", "PlaceOrderHandler.execute"), ("handles", "Placed", "H.handle"),
                         ("handles", "Paid", "H.handle")]
    assert [w.line for w in f.wires] == [3, 4, 4]
    only_base = b'import { IQueryHandler } from "@nestjs/cqrs";\nclass G implements IQueryHandler<Find> { run() {} }\n'
    assert _wires(exact.parse("g.ts", "typescript", only_base)) == [("handles", "Find", "G")]
    two = (b'import { IEventHandler, EventsHandler } from "@nestjs/cqrs";\n@EventsHandler(Placed)\n'
           b'class E implements IEventHandler<Placed> { handle(e) {} }\n')
    assert _wires(exact.parse("e.ts", "typescript", two)) == [("handles", "Placed", "E.handle")]


def test_entity_wires(exact):
    seq = b'import { Model } from "sequelize"; class Order extends Model {}\n'
    assert _wires(exact.parse("order.ts", "typescript", seq)) == [("entity", "Order", "Order")]
    typed = b'import { Model } from "sequelize-typescript";\nexport class Order extends Model<OrderAttrs> {}\n'
    assert _wires(exact.parse("order.ts", "typescript", typed)) == [("entity", "Order", "Order")]
    active = b'import { BaseEntity } from "typeorm";\n@Entity() export class Order extends BaseEntity {}\n'
    assert _wires(exact.parse("order.ts", "typescript", active)) == [("entity", "Order", "Order")]
    mongoose = b'import { model } from "mongoose"; export const OrderModel = model<OrderDoc>("Order", s);\n'
    assert _wires(exact.parse("order.ts", "typescript", mongoose)) == [("entity", "OrderModel", "OrderDoc")]
    untyped = b'import mongoose from "mongoose";\nconst Order = mongoose.model("Order", s);\n'
    assert _wires(exact.parse("order.ts", "typescript", untyped)) == [("entity", "Order", "Order")]
    plain_js = b'const mongoose = require("mongoose");\nconst Order = mongoose.model("Order", s);\nmodule.exports = Order;\n'
    assert _wires(exact.parse("order.js", "javascript", plain_js)) == [("entity", "Order", "Order")]
    local = b'import { Model } from "./base"; class Order extends Model {}\n'
    assert _wires(exact.parse("order.ts", "typescript", local)) == []
    assert _wires(exact.parse("order.ts", "typescript", b"class Order extends Model {}\n")) == []
    elsewhere = b'import { model } from "./mine"; const O = model<D>("O", s);\n'
    assert _wires(exact.parse("order.ts", "typescript", elsewhere)) == []


def test_wires_need_their_import(exact):
    bare = CQRS.split(b"\n", 1)[1]
    assert _wires(exact.parse("place.handler.ts", "typescript", bare)) == []
    other = CQRS.replace(b"@nestjs/cqrs", b"./my-cqrs")
    assert _wires(exact.parse("place.handler.ts", "typescript", other)) == []
    module = NEST.replace(b"@nestjs/common", b"./common")
    assert _wires(exact.parse("orders.module.ts", "typescript", module)) == []


def test_hostile_wiring_file_is_bounded(exact):
    head = b'import { Module } from "@nestjs/common";\n'
    many = b"".join(b"@Module({ providers: [{ provide: A%d, useClass: B%d }] }) class M%d {}\n" % (i, i, i) for i in range(10_000))
    t0 = time.monotonic()
    f = exact.parse("api/many.module.ts", "typescript", head + many)
    assert time.monotonic() - t0 < 10.0  # ~0.5 s on a laptop and linear in N, but over 3 s on a loaded `-n auto` CI runner
    assert len(f.wires) == gm.MAX_WIRES
    assert any(n.startswith("cut wires from ") for n in f.notes)
    one = b"@Module({ providers: [" + b"".join(b"{ provide: A%d, useClass: B%d }, " % (i, i) for i in range(10_000)) + b"] }) class M {}\n"
    t0 = time.monotonic()
    f = exact.parse("api/one.module.ts", "typescript", head + one)
    assert time.monotonic() - t0 < 3.0
    assert 0 < len(f.wires) <= graph_http_script.SCAN


# --- client state, Prisma query wires and TypeORM table names (K9e) ---

GRAPH_FIXTURES = Path(__file__).parent / "fixtures" / "graph"


def _fixture_facts(exact, rel: str) -> gm.Facts:
    lang = "javascript" if rel.endswith(".js") else "typescript"
    return exact.parse(rel.split("/", 1)[1], lang, (GRAPH_FIXTURES / rel).read_bytes())


def _ts(exact, path: str, text: str) -> gm.Facts:
    return exact.parse(path, "typescript", text.encode())


def test_each_state_library_gives_a_state_with_its_types(exact):
    assert _fixture_facts(exact, "k9e-front/src/cartSlice.ts").states == (gm.State("cartSlice", 5, ("CartState", "CartLine")),)
    assert _fixture_facts(exact, "k9e-front/src/useCart.ts").states == (gm.State("useCart", 4, ("CartState", "CartLine")),)
    user = _fixture_facts(exact, "k9e-front/src/stores/user.ts").states
    assert [(s.name, s.types) for s in user] == [("useUserStore", ("UserState",))]
    feature = _fixture_facts(exact, "k9e-front/src/orders.feature.ts").states
    assert [(s.name, s.types) for s in feature] == [("ordersFeature", ("OrdersState",))]


def test_plain_js_state_is_a_node_with_no_types(exact):
    assert _fixture_facts(exact, "k9e-front/src/legacy/store.js").states == (gm.State("useLegacy", 2, ()),)


def test_no_import_no_state(exact):
    assert _ts(exact, "a.ts", "const s = createSlice({ name: 'x', initialState: {} as S });").states == ()
    other = 'import { create } from "./mine";\nconst useX = create<S>()(() => ({}));'
    assert _ts(exact, "a.ts", other).states == ()
    wrong = 'import { create } from "pinia";\nconst useX = create<S>()(() => ({}));'  # a name of another library's module
    assert _ts(exact, "a.ts", wrong).states == ()


def test_builtin_types_are_dropped(exact):
    s = _ts(exact, "a.ts", "import { create } from 'zustand';\nconst useX = create<{ n: number; d: Date }>()(() => ({}));")
    assert s.states[0].types == ()


def test_state_types_forms(exact):
    head = "import { createSlice } from '@reduxjs/toolkit';\ninterface A { b: B; c: string[]; d: Map<string, C> }\n"
    cast = _ts(exact, "a.ts", head + "export const s = createSlice({ name: 'a', initialState: {} as A, reducers: {} });")
    assert cast.states[0].types == ("A", "B", "C")  # `as T`, then one level of fields; builtins dropped
    deep = _ts(exact, "a.ts", head + "interface B { e: E }\nexport const s = createSlice({ name: 'a', initialState: {} as A, reducers: {} });")
    assert deep.states[0].types == ("A", "B", "C")  # only one level: B's own field E is not read
    alias = _ts(exact, "a.ts", "import { create } from 'zustand';\ntype S = { items: Array<Item>; at: Date };\nconst useS = create<S>()(() => ({}));")
    assert alias.states[0].types == ("S", "Item")
    self_ref = _ts(exact, "a.ts", "import { createSlice } from '@reduxjs/toolkit';\nconst initialState = initialState2;\nconst initialState2 = initialState;\n"
                   "export const s = createSlice({ name: 'a', initialState, reducers: {} });")
    assert self_ref.states[0].types == ()  # a cycle of untyped constants ends


def test_state_types_are_deduplicated_and_cut(exact):
    names = [f"T{i}" for i in range(gm.STATE_TYPES_MAX + 5)]
    src = "import { create } from 'zustand';\nconst useX = create<" + " | ".join(names) + ">()(() => ({}));"
    f = _ts(exact, "a.ts", src)
    assert f.states[0].types == tuple(names[: gm.STATE_TYPES_MAX])
    twice = _ts(exact, "a.ts", "import { create } from 'zustand';\nconst useX = create<A | A | B>()(() => ({}));")
    assert twice.states[0].types == ("A", "B")


def test_prisma_call_is_a_query_wire_only_with_the_import(exact):
    f = _fixture_facts(exact, "k9e-prisma/src/orders.service.ts")
    assert [w for w in f.wires if w.how == "query"] == [gm.Wire("query", "OrdersService.list", "prisma:order", 4)]
    assert not [w for w in _ts(exact, "b.ts", "class S { m() { db.order.findMany(); } }").wires if w.dst.startswith("prisma:")]
    other = 'import { PrismaClient } from "./mine";\nclass S { m() { db.order.findMany(); } }'
    assert not [w for w in _ts(exact, "b.ts", other).wires if w.dst.startswith("prisma:")]


def test_prisma_ops_and_receivers(exact):
    head = 'import { PrismaClient } from "@prisma/client";\n'
    src = head + ("class S { async m() { await this.prisma.order.count(); this.prisma.order.update({}); this.prisma.line.groupBy({});\n"
                  "  this.prisma.order.findMany(); this.prisma.$transaction([]); this.prisma.order.notAnOp(); } }\n"
                  "export function top() { return prisma.user.create({}); }\n"
                  "prisma.user.delete({});\n")
    got = [(w.src, w.dst) for w in _ts(exact, "b.ts", src).wires if w.how == "query"]
    assert got == [("S.m", "prisma:order"), ("S.m", "prisma:line"), ("top", "prisma:user")]  # each (src, model) once; none at top level


def test_typeorm_entity_name_is_a_table_wire(exact):
    f = _fixture_facts(exact, "k9e-front/src/order.entity.ts")
    assert [w for w in f.wires if w.how == "table"] == [gm.Wire("table", "Order", "orders", 2)]
    head = 'import { Entity } from "typeorm";\n'
    plain = _ts(exact, "a.ts", head + '@Entity("orders")\nexport class Order {}\n')
    assert [(w.src, w.dst) for w in plain.wires] == [("Order", "orders")]
    unnamed = _ts(exact, "a.ts", head + "@Entity()\nclass Order {}\n")
    assert unnamed.wires == ()
    ns = _ts(exact, "a.ts", 'import * as orm from "typeorm";\n@orm.Entity("orders")\nclass Order {}\n')
    assert [(w.src, w.dst) for w in ns.wires] == [("Order", "orders")]
    mine = _ts(exact, "a.ts", 'import { Entity } from "./mine";\n@Entity("orders")\nclass Order {}\n')
    assert mine.wires == ()
    odd = _ts(exact, "a.ts", head + '@Entity("my-orders")\nclass A {}\n@Entity(name)\nclass B {}\n')
    assert odd.wires == () and "wires_skipped: 1" in odd.notes  # a name the model refuses is counted; a non-literal is not a name


def test_k9e_facts_pass_the_checks_the_worker_applies(exact):
    for rel in ("k9e-prisma/src/orders.service.ts", "k9e-front/src/cartSlice.ts", "k9e-front/src/order.entity.ts"):
        f = _fixture_facts(exact, rel)
        lines = len((GRAPH_FIXTURES / rel).read_text().splitlines())
        again = gm.check_facts(gm.to_json(f), f.lang, lines)
        assert again is not None and again.wires == f.wires and again.states == f.states


def test_hostile_state_file_is_bounded(exact):
    head = "import { create } from 'zustand';\n"
    many = "".join(f"export const useS{i} = create<T{i}>()(() => ({{}}));\n" for i in range(gm.STATES_MAX * 5))
    t0 = time.monotonic()
    f = _ts(exact, "many.ts", head + many)
    assert time.monotonic() - t0 < 10.0
    assert len(f.states) == gm.STATES_MAX
    assert any(n.startswith("cut states from ") for n in f.notes)
    types = "".join(f"interface I{i} {{ a: I{i + 1} }}\n" for i in range(5000))
    t0 = time.monotonic()
    f = _ts(exact, "types.ts", head + types + "export const useBig = create<" + " & ".join(f"I{i}" for i in range(5000)) + ">()(() => ({}));\n")
    assert time.monotonic() - t0 < 10.0
    assert len(f.states) == 1 and len(f.states[0].types) <= gm.STATE_TYPES_MAX  # a type expression this deep is read only so far
