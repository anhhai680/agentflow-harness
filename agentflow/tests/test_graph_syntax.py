"""graph_syntax: TypeScript, TSX and JavaScript facts from tree-sitter, in the locked worker and never in the engine."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import pytest

from agentflow import graph_model as gm
from agentflow import graph_parse, graph_syntax
from agentflow.graph_model import Arg, CallSite, Part
from agentflow.graph_parse import Parser

HOLE = Part("hole", "")


def ref(name: str) -> Part:
    return Part("ref", name)


@pytest.fixture(scope="module")
def exact():
    p = Parser(download=bool(os.environ.get("CI")))  # CI may download; a developer machine uses its cache
    if gm.is_coarse(p.languages.get("typescript", gm.COARSE_VERSION)):  # every worker offers it, coarse without grammars
        p.close()
        if os.environ.get("CI"):
            pytest.fail("the locked grammars did not start in CI")
        pytest.skip("the tree-sitter grammars are not in uv's cache: run `agentflow graph build` once with network access")
    yield p
    p.close()


TS = b'''import React, { useState as useS } from "react";
import * as api from "./api/client";
import type { User } from "../types";
export { helper } from "./helper.js";
const limit = 5;
/** Loads one user. */
export async function loadUser(id: string): Promise<User> { return api.get(id); }
export const format = (u: User): string => String(u);
export default class Store<T> implements Base { private items: T[] = []; add(item: T): void { useS(item); } }
export interface Base { add(item: unknown): void }
'''

TSX = b'''import { useState } from "react";
export function Counter({ start }: { start: number }) {
  const [n, setN] = useState(start);
  return <button onClick={() => setN(n + 1)}>{n}</button>;
}
'''

JS = b'''const x = require("./x");
function run() { return x.go(); }
module.exports = { run };
'''


def test_typescript(exact):
    f = exact.parse("web/store.ts", "typescript", TS)
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [
        ("limit", "constant", False), ("loadUser", "function", True), ("format", "function", True),
        ("Store", "class", True), ("Store.add", "method", True), ("Base", "class", True)]
    assert f.defs[1].doc == "Loads one user." and f.defs[1].signature == "export async function loadUser(id: string): Promise<User>"
    assert [(i.module, i.name, i.alias) for i in f.imports] == [
        ("react", "default", "React"), ("react", "useState", "useS"), ("./api/client", "*", "api"),
        ("../types", "User", "User"), ("./helper.js", "helper", "helper")]
    assert {(r.name, r.scope) for r in f.refs} >= {("api.get", "loadUser"), ("useS", "Store.add")}
    assert all(i.level == 0 for i in f.imports) and "syntax_error" not in f.notes


def test_tsx_component_parses_cleanly(exact):
    f = exact.parse("web/counter.tsx", "tsx", TSX)
    assert "syntax_error" not in f.notes
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [("Counter", "function", True)]
    assert ("useState", "Counter") in {(r.name, r.scope) for r in f.refs}


def test_javascript_require_and_module_exports(exact):
    f = exact.parse("lib/run.js", "javascript", JS)
    assert [(i.module, i.name, i.alias) for i in f.imports] == [("./x", "default", "x")]
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [("run", "function", True)]
    assert ("x.go", "run") in {(r.name, r.scope) for r in f.refs}


EXPORTS = b'''export default function () { return helper(); }
function helper() {}
export { helper };
export * from "./m";
export * as ns from "./n";
import x = require("y");
import "side";
class K { #p() {} private q() {} r() { x.s.t(); new K(); } }
export default K;
import { "a-b" as q } from "z";
import w from "a/../b";
'''


def test_export_forms_private_methods_and_dropped_records(exact):
    f = exact.parse("web/exports.ts", "typescript", EXPORTS)
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [
        ("default", "function", True), ("helper", "function", True), ("K", "class", True),
        ("K.q", "method", False), ("K.r", "method", True)]
    assert [(i.module, i.name, i.alias) for i in f.imports] == [
        ("./m", "*", ""), ("./n", "*", "ns"), ("y", "default", "x"), ("side", "", "")]
    assert {(r.name, r.scope) for r in f.refs} == {("helper", "default"), ("x.s.t", "K.r"), ("K", "K.r")}
    assert f.notes == ("dropped 1 definitions with names outside [A-Za-z0-9_$.]",
                       "dropped 2 imports with names outside [A-Za-z0-9_$.]")


CANARY = "zqxcanary7731"
DEFAULTS = f'''export function connect(url: string = "https://u:{CANARY}@h", port = 5432, {{ key = "{CANARY}" }} = {{}}, ...rest: string[]): void {{ }}
export const call = (fn = () => "{CANARY}", n?: number) => fn();
export class Conf {{ open(token: string = `{CANARY}`): void {{ }} }}
'''.encode()


@pytest.mark.parametrize("lang", ["typescript", "tsx"])
def test_no_parameter_initialiser_reaches_a_signature(exact, lang):
    """A default can hold a secret, as a constant's value can (R13): each `= initialiser` is written `= ...`."""
    defs = {d.name: d.signature for d in exact.parse("web/conf.ts", lang, DEFAULTS).defs}
    assert CANARY not in repr(defs)
    assert defs == {
        "connect": "export function connect(url: string = ..., port = ..., { key = ... } = ..., ...rest: string[]): void",
        "call": "export const call = (fn = ..., n?: number)",
        "Conf": "export class Conf",
        "Conf.open": "open(token: string = ...): void",
    }


def test_no_parameter_initialiser_reaches_a_javascript_signature(exact):
    src = f'''function connect(url = "{CANARY}", {{ key = "{CANARY}" }} = {{}}, [a = 1] = []) {{ }}
const call = function (fn = () => "{CANARY}") {{ return fn(); }};
'''.encode()
    defs = {d.name: d.signature for d in exact.parse("web/conf.js", "javascript", src).defs}
    assert CANARY not in repr(defs)
    assert defs == {"connect": "function connect(url = ..., { key = ... } = ..., [a = ...] = ...)",
                    "call": "const call = function (fn = ...)"}


def test_a_broken_file_keeps_what_was_found(exact):
    f = exact.parse("web/broken.ts", "typescript", b'import { a } from "./a";\nexport const a = 1,\n')
    assert "syntax_error" in f.notes
    assert [(i.module, i.name) for i in f.imports] == [("./a", "a")]


def test_the_locked_worker_offers_the_pinned_grammars(exact):
    assert exact.mode in ("offline", "locked")
    assert exact.languages["typescript"] == "7+0.23.2"
    assert exact.languages["tsx"] == "7+0.23.2" and exact.languages["javascript"] == "7+0.25.0"
    assert {"python", "markdown", "manifest"} <= set(exact.languages)


def test_the_script_lock_is_used_inside_a_project_of_its_own(exact, tmp_path):
    # uv reads the script's header and `graph_worker.py.lock`, never a project file or `uv.lock` around the cwd
    project = tmp_path / "other"
    project.mkdir()
    (project / "pyproject.toml").write_text('[project]\nname = "other"\nversion = "0"\ndependencies = ["requests"]\n')
    out = subprocess.run(graph_parse.worker_argv(exact.mode), input=b"", capture_output=True, cwd=project,
                         env=graph_parse.worker_env(), timeout=120)
    assert json.loads(out.stdout.splitlines()[0])["languages"]["typescript"] == "7+0.23.2"
    assert sorted(p.name for p in project.iterdir()) == ["pyproject.toml"]


# --- hostile files: every node is read a constant number of times, and nothing raises ---

N = 10_000
LINEAR_S = 2.0  # a quadratic walk takes minutes at N; a linear one, a few hundredths of a second


def _timed(parser, lang: str, data: bytes) -> tuple[gm.Facts, float]:
    t0 = time.monotonic()
    facts = parser.parse("web/hostile.js", lang, data)
    return facts, time.monotonic() - t0


def test_a_long_member_chain_on_a_call_is_linear(exact):
    f, took = _timed(exact, "javascript", b'import g from "g";\ng()' + b".a" * N + b";\nimport api from \"api\";\napi" + b".b" * N + b";\n")
    assert took < LINEAR_S, took
    assert ("g", "") in {(r.name, r.scope) for r in f.refs}
    assert "dropped 1 references with names outside [A-Za-z0-9_$.]" in f.notes  # `api.b.b...` is past NAME_MAX


def test_a_long_member_chain_on_this_is_linear(exact):
    f, took = _timed(exact, "typescript", b'import api from "api";\nclass K { m() { this' + b".a" * N + b"; api.go(); } }\n")
    assert took < LINEAR_S, took
    assert {(r.name, r.scope) for r in f.refs} == {("api.go", "K.m")}


def test_require_in_deeply_nested_parentheses_is_linear(exact):
    data = b"(require('x'), " * N + b"0" + b")" * N + b";\nconst y = require('y');\n"
    f, took = _timed(exact, "javascript", data)
    assert took < LINEAR_S, took
    assert f.imports[0] == gm.Import("x", "", "", 0, 1) and "cut imports from 10001 to 2000" in f.notes
    assert [d.name for d in f.defs] == []  # `y` binds an import, not a constant


@pytest.mark.parametrize("data", [b"[" * (10 * N), b"x = " + b"[" * (5 * N) + b"]" * (5 * N) + b";\n",
                                  b"function f() {" * (2 * N) + b"}" * (2 * N), b"const f = " + b"() => " * (2 * N) + b"g();\n"])
def test_a_deeply_nested_file_is_facts_or_a_note(exact, data):
    f, took = _timed(exact, "javascript", data)
    assert took < LINEAR_S, took
    assert not any(note.startswith("parser_") for note in f.notes)
    assert set(f.notes) <= {"syntax_error"}


def test_each_list_is_cut_to_its_cap_with_a_note(exact):
    imports = b"".join(b'import a%d from "m";\n' % i for i in range(gm.MAX_IMPORTS + 1))
    consts = b"".join(b"const c%d = 1;\n" % i for i in range(gm.MAX_DEFS + 1))
    calls = b"function f() {" + b"".join(b"a0.p%d();" % i for i in range(gm.MAX_REFS + 1)) + b"}\n"
    f, took = _timed(exact, "javascript", imports + consts + calls)
    assert took < 5 * LINEAR_S, took
    assert (len(f.imports), len(f.defs), len(f.refs)) == (gm.MAX_IMPORTS, gm.MAX_DEFS, gm.MAX_REFS)
    assert f.notes == (f"cut definitions from {gm.MAX_DEFS + 2} to {gm.MAX_DEFS}",
                       f"cut imports from {gm.MAX_IMPORTS + 1} to {gm.MAX_IMPORTS}",
                       f"cut references from {gm.MAX_REFS + 1} to {gm.MAX_REFS}")


def test_bytes_that_are_not_utf8_are_a_note_and_a_bom_is_allowed(exact):
    assert exact.parse("web/a.ts", "typescript", b"export const a = '\xff';\n").notes == ("UnicodeDecodeError",)
    f = exact.parse("web/b.ts", "typescript", b"\xef\xbb\xbfexport function f() {}\n")
    assert [(d.name, d.line, d.signature, d.exported) for d in f.defs] == [("f", 1, "export function f()", True)]
    assert f.notes == ()


# --- the engine never loads tree-sitter ---


def test_without_tree_sitter_nothing_is_available():
    # the test process has no tree_sitter, like the stdlib worker
    assert "tree_sitter" not in sys.modules
    assert graph_syntax.available() == {}
    assert graph_syntax.extract("a.ts", b"export const a = 1\n", "typescript").notes == ("no_grammar",)


def test_importing_graph_syntax_does_not_import_tree_sitter():
    code = "import sys, agentflow.graph_syntax; print(any(m.startswith('tree_sitter') for m in sys.modules))"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                         cwd=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    assert out.stdout.strip() == "False", out.stderr


def test_pins_match_the_worker_header():
    head = graph_parse.WORKER.read_text(encoding="utf-8")
    pins = ", ".join(f'"{name}=={version}"' for name, version in graph_syntax.PINS.items())
    assert f"# dependencies = [{pins}]\n" in head
    assert graph_parse.WORKER.with_name("graph_worker.py.lock").is_file()


def test_a_grammar_without_a_walker_is_not_offered():
    # every pinned grammar has its walker now; the rule itself (no walker, no grammar offered) is tested on _load
    assert {"tree-sitter-c-sharp", "tree-sitter-go", "tree-sitter-java"} <= set(graph_syntax.PINS)
    assert {"csharp", "java", "go"} <= set(graph_syntax._GRAMMARS)
    assert set(graph_syntax._WALKERS) == {"typescript", "tsx", "javascript", "java", "csharp", "go"}
    assert set(graph_syntax._WALKERS) == set(graph_syntax._GRAMMARS)


def test_the_locked_worker_offers_all_five_tree_sitter_languages_exactly(exact):
    assert exact.languages["java"] == "2+0.23.5" and exact.languages["csharp"] == "6+0.24.0"
    assert exact.languages["go"] == "2+0.25.0"
    assert not any(gm.is_coarse(exact.languages[lang]) for lang in ("typescript", "tsx", "javascript", "java", "csharp", "go"))


# --- K3c: NestJS routes and TypeScript and JavaScript client calls ---
# `exact.parse` runs the locked worker and `check_facts` on its reply; the brief's `syntax_lang` is this file's `exact`.

NEST = b'''
import { Controller, Get, All as Any } from "@nestjs/common";
@Controller("users")
export class UsersController {
  /** Lists the orders. */
  @Get(":id/orders")
  orders() {}
  @Get()
  list() {}
  @Any(["a/b", "c/d"])
  any() {}
}
'''


def _http(exact, lang: str, src: str | bytes, name: str = "u.ts") -> gm.Facts:
    f = exact.parse(name, lang, src.encode() if isinstance(src, str) else src)
    assert f.lang == lang and "syntax_error" not in f.notes and not any(n.startswith("parser_") for n in f.notes), f.notes
    return f


def test_nest_routes(exact):
    f = _http(exact, "typescript", NEST)
    assert [(r.kind, r.method, r.path, r.name, r.line) for r in f.routes] == [
        ("http", "GET", "/users/:/orders", "UsersController.orders", 6), ("http", "GET", "/users", "UsersController.list", 8),
        ("http", "ANY", "/users/a/b", "UsersController.any", 10), ("http", "ANY", "/users/c/d", "UsersController.any", 10)]
    assert f.routes[0].signature == "GET /users/:id/orders" and f.routes[0].doc == "Lists the orders."
    assert f.notes == ()


def test_a_token_in_a_nest_path_never_reaches_the_signature(exact):  # final audit L2
    src = ('import { Controller, Get } from "@nestjs/common";\n@Controller("hooks")\nexport class H {\n'
           '  @Get("plain/ghp0123456789abcdefABCDEF0123")\n  plain() {}\n}\n')
    (r,) = _http(exact, "typescript", src).routes
    assert (r.path, r.signature) == ("/hooks/plain/:", "GET /hooks/plain/{}")
    assert "ghp0123456789" not in json.dumps(gm.to_json(_http(exact, "typescript", src)))


def test_a_get_not_from_nest_is_no_route(exact):
    src = 'import { Get } from "./mine";\nclass A { @Get("x/y") h() {} }\n'
    f = _http(exact, "typescript", src)
    assert f.routes == () and f.notes == ()
    assert _http(exact, "typescript", 'class A { @Get("x/y") h() {} }\n').routes == ()  # no import at all


def test_controller_forms_and_export_default_and_javascript(exact):
    src = '''import { Controller, Post, Delete } from "@nestjs/common";
@Controller()
class A { @Post("a/b") x() {} }
@Controller({ path: "no/prefix" })
class B { @Delete(":id/x") y() {} }
@Controller("v1")
export default class { @Post("c/d") z() {} }
'''
    f = _http(exact, "typescript", src)
    assert [(r.method, r.path, r.name) for r in f.routes] == [
        ("POST", "/a/b", "A.x"), ("DELETE", "/:/x", "B.y"), ("POST", "/v1/c/d", "default.z")]
    js = 'import { Controller, Get } from "@nestjs/common";\n@Controller("js")\nclass J { @Get("p/q") h() {} }\n'
    assert [(r.path, r.name) for r in _http(exact, "javascript", js, "j.js").routes] == [("/js/p/q", "J.h")]


def test_stacked_method_decorators_each_give_routes_at_the_first_decorator_line(exact):
    src = 'import { Get, Post } from "@nestjs/common";\nclass A {\n  @Get("a/b")\n  @Post("a/b")\n  h() {}\n}\n'
    f = _http(exact, "typescript", src)
    assert [(r.method, r.path, r.line) for r in f.routes] == [("GET", "/a/b", 3), ("POST", "/a/b", 3)]


def test_unreadable_nest_paths_are_counted(exact):
    src = '''import { Get } from "@nestjs/common";
const P = "x/y";
class A {
  @Get(P) a() {}
  @Get(`${P}/z`) b() {}
  @Get(["a/b", P]) c() {}
  @Get([]) d() {}
}
'''
    f = _http(exact, "typescript", src)
    assert [(r.path, r.name) for r in f.routes] == [("/a/b", "A.c")]
    assert f.notes == ("routes_skipped: 4",)


def test_the_paths_a_decorator_reads_are_at_most_eight(exact):
    def routes(n: int):
        paths = ", ".join(f'"a/p{i}"' for i in range(n))
        return _http(exact, "typescript", f'import {{ Get }} from "@nestjs/common";\nclass A {{ @Get([{paths}]) h() {{}} }}\n')
    f = routes(8)
    assert len(f.routes) == 8 and f.notes == ()
    f = routes(9)
    assert [r.path for r in f.routes] == [f"/a/p{i}" for i in range(8)] and f.notes == ("routes_skipped: 1",)


def test_a_huge_path_array_is_cut_fast_and_counts_one_skip(exact):
    paths = ", ".join('"a/b"' for _ in range(20000))
    t0 = time.monotonic()
    f = _http(exact, "typescript", f'import {{ Get }} from "@nestjs/common";\nclass A {{ @Get([{paths}]) h() {{}} }}\n')
    assert time.monotonic() - t0 < LINEAR_S
    assert len(f.routes) == 1 and f.notes == ("routes_skipped: 1",)  # one distinct template; the cut is one skip


def test_a_handler_gives_at_most_sixteen_routes(exact):
    decos = "".join(f'@Get("a/p{n}") ' for n in range(20))
    f = _http(exact, "typescript", f'import {{ Get }} from "@nestjs/common";\nclass A {{ {decos}h() {{}} }}\n')
    assert len(f.routes) == 16 and f.notes == ("routes_skipped: 4",)


def test_thousands_of_stacked_decorators_are_bounded(exact):
    decos = "".join(f'@Get("a/p{n}") ' for n in range(5000))
    t0 = time.monotonic()
    f = _http(exact, "typescript", f'import {{ Get }} from "@nestjs/common";\nclass A {{ {decos}h() {{}} }}\n')
    assert time.monotonic() - t0 < LINEAR_S
    assert len(f.routes) == 16 and any(n.startswith("routes_skipped: ") for n in f.notes)


@pytest.mark.parametrize("src, want", [
    ("fetch(`${API}/users/${id}`)", ("GET", "/users/:")),
    ('fetch("/a/b", { method: "post" })', ("POST", "/a/b")),
    ('fetch("/a/b", { method: "PUT", body })', ("PUT", "/a/b")),
    ('fetch("/a/b", { headers: {} })', ("GET", "/a/b")),
    ('fetch("/a/b", { method: m })', ("ANY", "/a/b")),
    ('fetch("/a/b", { method })', ("ANY", "/a/b")),
    ('fetch("/a/b", { ...opts })', ("ANY", "/a/b")),
    ('fetch("/a/b", opts)', ("ANY", "/a/b")),
    ('fetch("https://h:8080/a/b?k=v#f")', ("GET", "/a/b")),
])
def test_fetch_calls(exact, src, want):
    f = _http(exact, "javascript", src, "w.js")
    assert [(c.method, c.path, c.how) for c in f.calls] == [(*want, "client")] and f.notes == ()


def test_fetch_lines_and_other_path_shapes(exact):
    src = 'const a = 1;\nfetch("/a/b");\nawait fetch("/u/" + id + "/x");\nfetch(url);\nfetch(obj.url);\nfetch(build());\nfetch(...args);\nfoo`a/b`;\n'
    f = _http(exact, "javascript", src, "w.js")
    assert [(c.method, c.path, c.line) for c in f.calls] == [("GET", "/a/b", 2), ("GET", "/u/:/x", 3)]
    assert f.notes == ("calls_unresolved: 3",)  # a bare name, a call with no constant and a spread are counted
    assert f.sites == (CallSite("", "GET", (Arg(0, (ref("obj.url"),)),), 5),)  # a member chain is a reference, pending


def test_a_path_with_no_literal_text_is_counted(exact):
    f = _http(exact, "javascript", 'fetch(`${x}`);\nfetch(a + b);\nfetch(`${a}${b}`);\nfetch(url);\n', "w.js")
    assert f.calls == () and f.notes == ("calls_skipped: 3", "calls_unresolved: 1")


def test_axios_and_supertest_need_their_import(exact):
    gated = 'import axios from "axios";\naxios.put("/users/" + id);\n'
    assert [(c.method, c.path) for c in _http(exact, "typescript", gated).calls] == [("PUT", "/users/:")]
    assert _http(exact, "typescript", 'cache.get("/users/1/x");\n').calls == ()
    st = 'import request from "supertest";\nrequest(app).get("/v1/greetings/ann");\n'
    assert [(c.method, c.path) for c in _http(exact, "javascript", st, "t.js").calls] == [("GET", "/v1/greetings/ann")]


@pytest.mark.parametrize("mod", ["axios", "ky", "@angular/common/http", "supertest"])
def test_every_client_import_opens_the_gate(exact, mod):
    f = _http(exact, "typescript", f'import x from "{mod}";\nx.delete("/a/b/1");\nx?.post<T>("/a/c", {{}});\n')
    assert [(c.method, c.path) for c in f.calls] == [("DELETE", "/a/b/1"), ("POST", "/a/c")]


def test_a_required_client_opens_the_gate(exact):
    f = _http(exact, "javascript", 'const axios = require("axios");\naxios.get("/a/b");\n', "c.js")
    assert [(c.method, c.path) for c in f.calls] == [("GET", "/a/b")]


def test_a_client_call_keeps_no_secret(exact):
    src = ('import axios from "axios";\naxios.get("https://bot:s3cret@h:8080/v1/x?key=abc");\n'
           'fetch("https://h/services/T0123/B0456/XyZ8aBc9dEf0gHi1jKl2");\n')
    f = _http(exact, "typescript", src)
    assert [c.path for c in f.calls] == ["/v1/x", "/services/T0123/B0456/:"]
    assert "s3cret" not in json.dumps(gm.to_json(f))


def test_the_concatenation_boundary_is_sixteen_operands(exact):
    def facts(n: int):
        chain = " + ".join(['"/a/b"'] + ['"b"'] * (n - 1))
        return _http(exact, "javascript", f"fetch({chain});\n", "w.js")
    f = facts(16)
    assert [c.path for c in f.calls] == ["/a/b" + "b" * 15] and f.notes == ()
    over = facts(17)
    assert over.calls == () and over.notes == ("calls_skipped: 1",)


def test_a_long_concatenation_chain_is_skipped_not_walked_deep(exact):
    chain = " + ".join(['"/a"'] * 5000)
    t0 = time.monotonic()
    f = _http(exact, "javascript", f"fetch({chain});\n", "w.js")
    assert time.monotonic() - t0 < LINEAR_S
    assert f.calls == () and f.notes == ("calls_skipped: 1",)


def test_a_template_with_many_parts_is_skipped(exact):
    f = _http(exact, "javascript", "fetch(`/a" + "${x}/b" * 40 + "`);\n", "w.js")
    assert f.calls == () and f.notes == ("calls_skipped: 1",)


def test_only_a_plus_chain_is_a_path_and_a_non_literal_method_value_is_any(exact):
    f = _http(exact, "javascript", 'fetch("/a/b" - x);\nfetch("/c/d", { method: `P${x}` });\nfetch("/e/f", { "method": "delete" });\n', "w.js")
    assert [(c.method, c.path) for c in f.calls] == [("ANY", "/c/d"), ("DELETE", "/e/f")]
    assert f.notes == ("calls_unresolved: 1",)  # `"/a/b" - x` is no path expression: counted, no call


def test_an_unknown_literal_method_is_counted(exact):
    f = _http(exact, "javascript", 'fetch("/a/b", { method: "FROB" });\n', "w.js")
    assert f.calls == () and f.notes == ("calls_skipped: 1",)


def test_a_huge_options_object_is_scanned_boundedly(exact):
    pairs = ", ".join(f"k{n}: 1" for n in range(20000))
    t0 = time.monotonic()
    f = _http(exact, "javascript", f'fetch("/a/b", {{ {pairs} }});\n', "w.js")
    assert time.monotonic() - t0 < LINEAR_S
    assert [(c.method, c.path) for c in f.calls] == [("ANY", "/a/b")]  # the method could be past what is read


def test_hostile_nesting_around_calls_is_linear_and_still_found(exact):
    deep = "fetch(" + "(" * 3000 + '"/a/b"' + ")" * 3000 + ");\nfetch('/c/d');\n"
    t0 = time.monotonic()
    f = _http(exact, "javascript", deep, "w.js")
    assert time.monotonic() - t0 < LINEAR_S
    assert [c.path for c in f.calls] == ["/c/d"]
    assert f.notes == ("calls_unresolved: 1",)  # 3000 parentheses are past what is unwrapped: no path, counted
    nest = "fetch(" * 3000 + '"/a/b"' + ")" * 3000 + ";\n"
    f = _http(exact, "javascript", nest, "w.js")
    assert f.calls == () or all(c.path == "/a/b" for c in f.calls)


def test_a_file_of_many_calls_is_cut_at_the_cap(exact):
    src = "".join(f'fetch("/a/p{n}");\n' for n in range(gm.MAX_CALLS + 1))
    t0 = time.monotonic()
    f = _http(exact, "javascript", src, "w.js")
    assert time.monotonic() - t0 < 5 * LINEAR_S
    assert len(f.calls) == gm.MAX_CALLS and f.notes == ("calls_cut: 1",)


def test_the_http_reader_imports_only_the_standard_library_and_the_graph_vocabulary():
    import agentflow.graph_http_script as hs

    with open(hs.__file__, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    assert not any("yaml" in line or "tree_sitter" in line for line in lines)
    assert [line for line in lines if line.startswith(("from agentflow", "import agentflow"))] == [
        "from agentflow.graph_bind import (", "from agentflow.graph_http import (", "from agentflow.graph_model import (",
        "from agentflow.graph_paths_script import ("]
    with open(graph_syntax.__file__, encoding="utf-8") as fh:
        assert "from agentflow.graph_http_script import read as read_http" in fh.read().splitlines()


def test_the_path_reader_imports_only_the_standard_library_and_the_graph_vocabulary():
    import agentflow.graph_paths_script as ps

    with open(ps.__file__, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    assert not any("yaml" in line or "tree_sitter" in line for line in lines)
    assert [line for line in lines if line.startswith(("from agentflow", "import agentflow"))] == [
        "from agentflow.graph_http import (", "from agentflow.graph_model import ("]


def test_javascript_decorators_inside_a_method_and_a_doc_above_them(exact):
    js = ('import { Controller, Get, Post } from "@nestjs/common";\n@Controller("js")\nclass J {\n  /** Reads one. */\n  @Get("p/q")\n  @Post("p/q")\n  h() {}\n'
          '  @Get("not/this") x = 1;\n  g() {}\n}\n')
    f = _http(exact, "javascript", js, "j.js")
    assert [(r.method, r.path, r.name, r.line, r.doc) for r in f.routes] == [
        ("GET", "/js/p/q", "J.h", 5, "Reads one."), ("POST", "/js/p/q", "J.h", 5, "Reads one.")]


# --- constants, path arguments and call sites (issue 145) ---

URL_API = '''export const ConfigUrlApi = {
  Urls: { ListByIds: "/v1/x/listbyids", Item: `/v1/x/item`, Deep: { A: { B: "/v1/too/deep" } } },
  Mime: "application/json",
} as const;
export const ROOT = "/v1/root";
export class Paths { static readonly Health = "/v1/x/health"; }
'''


def test_ts_constants(exact):
    f = _http(exact, "typescript", URL_API, "url-api.ts")
    assert {(c.name, c.value, c.shape) for c in f.consts} == {
        ("ConfigUrlApi.Urls.ListByIds", "/v1/x/listbyids", "path"), ("ConfigUrlApi.Urls.Item", "/v1/x/item", "path"),
        ("ROOT", "/v1/root", "path"), ("Paths.Health", "/v1/x/health", "path")}
    assert f.notes == ()


def test_only_a_static_readonly_literal_or_a_module_const_is_a_constant(exact):
    src = ('const A = "/v1/a" + "/b";\nlet B = "/v1/b";\nconst C = fn("/v1/c");\nconst D = "/v1/" + x;\n'
           'class K { static X = "/v1/x"; static readonly Y = "/v1/y"; readonly Z = "/v1/z"; static readonly W = f("/v1/w"); }\n'
           'const E = { ...rest, ["k"]: "/v1/k", "q-r": "/v1/q", s: "/v1/s", t() { return "/v1/t"; }, "ok_1": "/v1/o" };\n'
           'function inner() { const F = "/v1/f"; return F; }\n')
    f = _http(exact, "typescript", src, "k.ts")
    assert {(c.name, c.value) for c in f.consts} == {("A", "/v1/a/b"), ("K.Y", "/v1/y"), ("E.s", "/v1/s"), ("E.ok_1", "/v1/o")}


def test_a_constant_with_a_shape_that_is_no_path_is_never_stored(exact):
    f = _http(exact, "typescript", 'export const MIME = "application/json";\nexport const O = { a: "key", b: "/v1/b" };\n', "m.ts")
    assert [(c.name, c.value) for c in f.consts] == [("O.b", "/v1/b")]


def test_a_url_constant_keeps_its_path_and_a_duplicate_name_is_no_constant(exact):
    src = 'export class A { static readonly U = "https://h.example/v1/u"; }\nexport class A { static readonly U = "/v1/other"; }\nexport const V = "/v1/v";\n'
    f = _http(exact, "typescript", src, "d.ts")
    assert [(c.name, c.value, c.shape) for c in f.consts] == [("V", "/v1/v", "path")]


PRODUCT = '''import { ConfigUrlApi as Api, ROOT } from "../config/url-api";
export class ProductService extends BaseService {
  static readonly Own = "/v1/x/own";
  list() { return this.get(Api.Urls.ListByIds); }
  add(body: unknown) { const u = Api.Urls.Item; return this.post(u, body); }
  item(id: string) { return this.get(`${ROOT}/items/${id}`); }
  own() { return fetch(this.Own); }
}
'''


def test_ts_sites(exact):
    f = _http(exact, "typescript", PRODUCT, "product.service.ts")
    assert set(f.sites) == {
        CallSite("get", "", (Arg(0, (ref("ConfigUrlApi.Urls.ListByIds"),)),), 4),
        CallSite("post", "", (Arg(0, (ref("ConfigUrlApi.Urls.Item"),)), Arg(1, (HOLE,))), 5),
        CallSite("get", "", (Arg(0, (ref("ROOT"), Part("text", "/items/"), HOLE)),), 6),
        CallSite("", "GET", (Arg(0, (ref("ProductService.Own"),)),), 7)}
    assert f.calls == () and len(f.sites) == 4


def test_a_known_client_call_with_a_pending_path_is_a_site_with_its_verb(exact):
    src = ('import axios from "axios";\nimport { U } from "./u";\n'
           'export const a = () => axios.delete(U.Base + "/x");\n'
           'export const b = (id: string) => fetch(U.Base, { method: "post", body: id });\n')
    f = _http(exact, "typescript", src, "c.ts")
    assert f.sites == (CallSite("", "DELETE", (Arg(0, (ref("U.Base"), Part("text", "/x"))),), 3),
                       CallSite("", "POST", (Arg(0, (ref("U.Base"),)),), 4))
    assert f.calls == ()


def test_a_known_client_call_with_a_literal_path_stays_the_k3c_call(exact):
    src = 'import axios from "axios";\nconst u = "/v1/local";\nfunction f(id: string) { const p = "/v1/p"; axios.get("/v1/a/" + id); axios.get(p); fetch(`/v1/b/${id}`); }\n'
    f = _http(exact, "typescript", src, "k.ts")
    assert [(c.method, c.path, c.line) for c in f.calls] == [("GET", "/v1/a/:", 3), ("GET", "/v1/p", 3), ("GET", "/v1/b/:", 3)]
    assert f.sites == () and f.notes == ()


def test_a_known_client_call_whose_path_is_no_reference_is_counted_unresolved(exact):
    src = ('import axios from "axios";\nfunction f(url: string, urls: string[], ...rest: string[]) {\n'
           '  axios.get(url); axios.get(urls[0]); axios.get(...rest); fetch(make(1, 2, 3, 4, 5, 6, 7, 8, 9));\n}\n')
    f = _http(exact, "typescript", src, "u.ts")
    # `axios.get(url)` passes the parameter on: a forwarding call, which records nothing (and `f` has a rest parameter, so no wrapper)
    assert f.calls == () and f.sites == () and f.wrappers == () and f.notes == ("calls_unresolved: 3",)


def test_a_spread_argument_records_no_site(exact):
    src = 'import { U } from "./u";\nfunction f(args: string[]) { go(U.Base, ...args); go(...args, U.Base); go(U.Base); }\n'
    f = _http(exact, "typescript", src, "s.ts")
    assert f.sites == (CallSite("go", "", (Arg(0, (ref("U.Base"),)),), 2),)


def test_a_call_with_more_than_eight_arguments_or_no_path_records_no_site(exact):
    src = ('import { U } from "./u";\nfunction f() { go(U.A, 1, 2, 3, 4, 5, 6, 7, 8); go(1, 2); go("x", "y"); go(); go("/v1/lit", 2); }\n')
    f = _http(exact, "typescript", src, "n.ts")
    assert f.sites == (CallSite("go", "", (Arg(0, (Part("text", "/v1/lit"),)), Arg(1, (HOLE,))), 2),)


def test_a_tagged_template_and_a_chain_call_record_no_site(exact):
    src = 'import { U } from "./u";\nsql`${U.Base}`;\n(get)(U.Base);\nnew Thing(U.Base);\nfoo()(U.Base);\n'
    f = _http(exact, "typescript", src, "t.ts")
    assert f.sites == ()


def test_a_helper_invocation_records_no_site_of_its_own_ts(exact):
    src = 'import { U } from "./u";\nfunction a(x: string) { return fetch(link(U.Base, U.List, x)); }\n'
    f = _http(exact, "typescript", src, "a.ts")
    assert [s.name for s in f.sites] == [""] and f.sites[0].args[0].parts == (Part("helper", "U.Base,U.List"),)


def test_a_router_registration_is_never_a_site(exact):
    src = 'import express from "express";\nconst app = express();\napp.get("/v1/x/list", (req, res) => res.send());\n'
    f = _http(exact, "javascript", src, "app.js")
    assert f.sites == () and len(f.routes) == 1


def test_a_closure_sees_its_own_parameters_and_locals_only(exact):
    src = ('import { U } from "./u";\nexport function outer(base: string) {\n  const own = U.Own;\n'
           '  return [1].map((own2) => go(base, own, own2));\n}\n')
    f = _http(exact, "typescript", src, "c.ts")
    assert f.sites == ()  # `base` and `own` are the outer function's: holes in the arrow, so nothing is pending or path-shaped


def test_a_local_bound_twice_or_to_another_local_is_a_hole(exact):
    src = ('import { U } from "./u";\nfunction f() {\n  const a = U.A; const b = a; const c = U.C;\n'
           '  { const c = U.D; }\n  go(a, b, c);\n}\n')
    f = _http(exact, "typescript", src, "l.ts")
    assert f.sites == (CallSite("go", "", (Arg(0, (ref("U.A"),)), Arg(1, (HOLE,)), Arg(2, (HOLE,))), 5),)


def test_an_optional_and_a_rest_and_a_destructured_parameter_are_holes(exact):
    src = ('import { U } from "./u";\nfunction f(a?: string, b = U.B, ...r: string[]) { go(a, b, r); }\n'
           'const g = ({ x }, y) => go(x, y, U.G);\nconst h = z => go(z, U.H);\n')
    f = _http(exact, "typescript", src, "p.ts")
    assert f.sites == (CallSite("go", "", (Arg(0, (HOLE,)), Arg(1, (HOLE,)), Arg(2, (ref("U.G"),))), 3),
                       CallSite("go", "", (Arg(0, (HOLE,)), Arg(1, (ref("U.H"),))), 4))  # line 2: nothing pending, no site


def test_a_50_deep_object_literal_is_one_pass(exact):
    src = "export const O = " + "{ a: " * 50 + '"/v1/x"' + " }" * 50 + ";\n"
    f, took = _timed(exact, "typescript", src.encode())
    assert took < LINEAR_S and f.consts == ()


def test_ten_thousand_ts_constants_are_cut(exact):
    src = "".join(f'export const C{i} = "/v1/c{i}";\n' for i in range(N)).encode()
    f, took = _timed(exact, "typescript", src)
    assert took < 5 * LINEAR_S and len(f.consts) == gm.MAX_CONSTS and f"consts_cut: {N - gm.MAX_CONSTS}" in f.notes


def test_a_wide_object_literal_is_read_up_to_the_member_cap(exact):
    src = "export const O = {" + ",".join(f'm{i}: "/v1/m{i}"' for i in range(gm.CONST_MEMBERS + 5)) + "};\n"
    f, took = _timed(exact, "typescript", src.encode())
    assert took < 5 * LINEAR_S and len(f.consts) == gm.CONST_MEMBERS
    assert "consts_cut: 5" in f.notes


def test_ten_thousand_calls_with_references_are_cut_at_the_site_cap(exact):
    src = 'import { U } from "./u";\n' + "".join(f"go(U.P{i});\n" for i in range(N))
    f, took = _timed(exact, "typescript", src.encode())
    assert took < 5 * LINEAR_S and len(f.sites) == gm.MAX_CALL_SITES and f"call_sites_cut: {N - gm.MAX_CALL_SITES}" in f.notes


def test_a_deeply_nested_function_chain_is_read_in_linear_time(exact):
    src = 'import { U } from "./u";\n' + "(() => { const a = U.A; " * 300 + "go(a);" + " })();" * 300 + "\n"
    f, took = _timed(exact, "typescript", src.encode())
    assert took < LINEAR_S


def test_javascript_reads_the_same_constants_and_sites(exact):
    src = ('import { U } from "./u";\nexport const K = { a: "/v1/a" };\n'
           'export function f(id) { const p = U.P; return fetch(p + "/" + id); }\n')
    f = _http(exact, "javascript", src, "j.js")
    assert [(c.name, c.value) for c in f.consts] == [("K.a", "/v1/a")]
    assert f.sites == (CallSite("", "GET", (Arg(0, (ref("U.P"), Part("text", "/"), HOLE)),), 3),)


BASE = '''import { HttpClient } from "@angular/common/http";
export class BaseService {
  constructor(private http: HttpClient) {}
  baseUrl = "";
  get(url: string) { return this.http.get(this.baseUrl + url); }
  post(url: string, body?: unknown) { return this.http.post(url, body); }
  suffix(url: string) { return this.http.get(url + "/x"); }
  rest(...urls: string[]) { return this.http.get(urls[0]); }
}
export function load(path: string) { return fetch(path, { method: "DELETE" }); }
export const remove = (path: string, opts = {}) => fetch(path, { method: "PATCH" });
export const any = (path: string, init: RequestInit) => fetch(path, init);
'''


def test_ts_wrappers(exact):
    f = _http(exact, "typescript", BASE, "base.service.ts")
    assert {(w.name, w.index, w.min_args, w.max_args, w.verb) for w in f.wrappers} == {
        ("get", 0, 1, 1, "GET"), ("post", 0, 1, 2, "POST"), ("load", 0, 1, 1, "DELETE"),
        ("remove", 0, 1, 2, "PATCH"), ("any", 0, 2, 2, "ANY")}
    assert [(c.method, c.path) for c in f.calls] == [("GET", "/x")] and f.sites == ()


def test_a_planted_get_with_every_arity_stays_bounded(exact):
    src = "".join(f"export class G{n} {{ get(a: string{''.join(f', b{i}?: number' for i in range(n))}) {{ return fetch(a); }} }}\n"
                  for n in range(9))
    f, took = _timed(exact, "typescript", src.encode())
    assert took < LINEAR_S and {(w.name, w.min_args, w.max_args) for w in f.wrappers} == {("get", 1, 1 + n) for n in range(8)}


def test_a_rest_parameter_a_default_path_and_a_nested_function_are_no_wrapper(exact):
    src = ('export function a(...p: string[]) { return fetch(p); }\n'
           'export function b(p = "/x") { return fetch(p); }\n'
           'export function c(p: string) { const d = (q: string) => fetch(q); return fetch(p); }\n'
           'export function e(p: string, q: string) { fetch(p); return fetch(q); }\n'
           'function f({ p }: { p: string }, q: string) { return fetch(q); }\n'
           'class K { constructor(p: string) { fetch(p); } }\n')
    f = _http(exact, "typescript", src)
    assert {(w.name, w.index, w.min_args, w.max_args) for w in f.wrappers} == {("c", 0, 1, 1), ("f", 1, 2, 2)}


def test_a_javascript_wrapper_and_a_function_expression_wrapper(exact):
    src = ('const fx = function (path, opts) { return fetch(path, opts); };\n'
           'export default class S { post(u) { return axios.post(u); } }\n')
    f = _http(exact, "javascript", 'import axios from "axios";\n' + src, "j.js")
    assert {(w.name, w.verb) for w in f.wrappers} == {("fx", "ANY"), ("post", "POST")}
