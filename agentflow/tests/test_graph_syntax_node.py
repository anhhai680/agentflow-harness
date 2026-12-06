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
from agentflow import graph_parse, graph_syntax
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
