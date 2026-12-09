"""TypeScript and JavaScript's HTTP routes (NestJS, Express, Fastify and Koa) and calls (`fetch`, axios, ky, Angular
and supertest), from tree-sitter nodes.

`read` is called by `graph_syntax._Walk.facts` in the worker. It never evaluates, imports or resolves anything: a
path is read only from string literals, template literals and `+` concatenations of at most `OPERANDS_MAX` operands,
and every non-literal operand is a hole. The walk keeps an explicit stack, and every list it reads (a decorator's
paths, an argument list, an options object, the parts of a template, the decorators stacked on a handler) is bounded
before it is iterated, so a hostile file costs a count and not time or a crash. It uses the standard library,
`graph_model` and `graph_http` only.

A decorator makes a route only when its name is bound by an import from `@nestjs/common` (an alias included): the
class's `@Controller("...")` gives the prefix, and the method decorators `Get`, `Post`, `Put`, `Delete`, `Patch`,
`Head` and `Options` (and `All`, which is `ANY`) give the routes of the handler they stand above. A `fetch(...)` call
is read in every file, and `<expr>.get(...)` and the other verbs only when the file imports `axios`, `ky`,
`@angular/common/http` or `supertest`.

A client call's path may also be a reference to a constant, a local bound to one or a helper call (`graph_paths_script`,
issue 145): such a path is *pending*, and the call is a `CallSite` with its verb (`_client`). Any other call that passes a
path or a pending one on, and is no router's registration, is a `CallSite` named by its callee's last identifier (`_site`),
unless one of its arguments is a spread. `constants` records the file's path constants, and a call another call took as a
helper records no site of its own. A known client call whose path is no K3c literal and nothing pending is counted
`calls_unresolved`.

A router is a name the file imports its way to (`routers`): `const app = express()`, `Router()`, `new Router({...})` or
`Fastify()` from a module in `ROUTER_FACTORIES`, a parameter typed with a name in `ROUTER_TYPES`, and the first
parameter of a function given to `fastify-plugin` or to `<router>.register(...)`. A file that imports none of them reads
no router. `<router>.use("/p", <name>)`, `register(fn, { prefix })` and Koa's `new Router({ prefix })` give a
router its prefixes (at most `ROUTER_PREFIX_DEPTH` levels, so a cycle stops); `<router>.<verb>(path, ...handlers)`,
Express's `<router>.route(path).<verb>(...)` chains and Fastify's `<router>.route({ method, url, handler })` give its
routes, each with the `handler` (a name as written, or the inline function's definition `graph_http.inline_handler`).

In a file that imports `@grpc/grpc-js` or `@nestjs/microservices`, `@GrpcMethod("S", "M")` gives an `rpc` route and a call
on a NestJS `getService("S")` or `@grpc/grpc-js` `new <loaded>.pkg.S(...)` client gives a `grpc` call (`_grpc`).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from functools import partial
from itertools import islice
from typing import NamedTuple

from agentflow.graph_bind import (
    GRPC_CLIENT_NOISE,
    GRPC_DECORATORS,
    GRPC_GATES,
    GRPC_GETTERS,
    GRPC_LOADERS,
)
from agentflow.graph_http import (
    OPERANDS_MAX,
    PATHS_PER_DECL,
    ROUTES_PER_HANDLER,
    Found,
    call_template,
    clean_parts,
    code_template,
    imports_any,
    join,
    path_shape,
    signature,
    template_parts,
)
from agentflow.graph_model import (
    NAME_MAX,
    ROUTE_METHODS,
    SIGNATURE_MAX,
    SITE_ARGS_MAX,
    WRAPPER_NAME,
    Arg,
    Call,
    CallSite,
    Import,
    Part,
    Route,
    ident,
    rpc_path_ok,
    text,
)
from agentflow.graph_paths_script import (
    CALL_VERBS,
    CLASSES,
    FUNCTIONS,
    Consts,
    Ctx,
    Scope,
    argument,
    constants,
    first_arguments,
    invoked_name,
    wrappers,
)

GRPC_RECEIVERS = 256  # client names kept for one file; one more is one skip
GRPC_MEMBERS = 8192  # members of a class body read for a `@GrpcMethod`
GRPC_CHAIN = 16  # links of a `a.b.c` read
_WRAPPERS = frozenset(("await_expression", "as_expression", "non_null_expression", "parenthesized_expression",
                       "satisfies_expression"))
_WRAP_DEPTH = 8

NEST_MODULE = "@nestjs/common"
NEST_METHODS = {"Get": "GET", "Post": "POST", "Put": "PUT", "Delete": "DELETE", "Patch": "PATCH", "Head": "HEAD",
                "Options": "OPTIONS", "All": "ANY"}
NEST_NAMES = frozenset({*NEST_METHODS, "Controller"})
CALL_GATE = ("axios", "ky", "@angular/common/http", "supertest")
DECORATORS_PER_HANDLER = 2 * ROUTES_PER_HANDLER  # route decorators kept for one handler; one more is one skip
TEMPLATE_PARTS = 2 * OPERANDS_MAX + 1  # fragments and substitutions of a template literal that is read
SCAN = 64  # child positions read of an array, argument list or options object
_CLASSES = CLASSES  # graph_bind_script reads it from here
_COMMENTS = frozenset(("comment", "block_comment"))

# module -> the imported names that make a router (`default` is the default import, `Router` a named one)
ROUTER_FACTORIES = {"express": ("default", "Router"), "@koa/router": ("default",), "koa-router": ("default",),
                    "fastify": ("default", "fastify", "Fastify")}
# module -> the imported types that mark a parameter as a router
ROUTER_TYPES = {"express": ("Router", "Express", "Application"), "fastify": ("FastifyInstance",),
                "@koa/router": ("default",), "koa-router": ("default",)}
PLUGIN_WRAPPERS = ("fastify-plugin",)  # a default import whose function argument's first parameter is a router
KOA_MODULES = ("@koa/router", "koa-router")  # their `new Router({ prefix })` gives a prefix
ROUTER_VERBS = {"get": "GET", "post": "POST", "put": "PUT", "delete": "DELETE", "patch": "PATCH", "head": "HEAD",
                "options": "OPTIONS", "all": "ANY"}
ROUTER_PREFIX_DEPTH = 4  # levels of `use` and `register` a prefix composes
METHODS_PER_ROUTE = 8  # literals read of a Fastify route's `method` array
EDGES_MAX = 4 * SCAN  # `use` and `register` calls kept; one more is one skip
_FUNCTION_VALUES = frozenset(("arrow_function", "function_expression", "function", "generator_function"))
_FUNCTION_DECLARATIONS = frozenset(("function_declaration", "generator_function_declaration"))
_PARAMETERS = frozenset(("required_parameter", "optional_parameter"))


def read(walk, root, imports: Sequence[Import], receivers: Mapping[str, tuple[str, ...]] | None = None) -> Found:
    """The routes and calls of one TypeScript or JavaScript file, and the counts of what was dropped.

    `walk` is the file's `graph_syntax_base.Base` (its `text`, `line` and `doc_block`); `root` is the tree's root node.
    `receivers` is `routers`' answer for this file (computed here when it is not given). Never raises on a tree."""
    found = Found()
    if receivers is None:
        receivers = routers(walk, root, imports)
    for _ in range(getattr(receivers, "skipped", 0)):  # a receiver assigned twice, a prefix that is not a literal
        found.skip("routes")
    nest = {i.alias: i.name for i in imports if i.module == NEST_MODULE and i.alias and i.name in NEST_NAMES}
    calls_on = imports_any(imports, CALL_GATE)
    docs = {d.name: d.doc for d in getattr(walk, "defs", ())}
    paths = _Paths(walk, constants(walk, root, found), {i.alias: i.name for i in imports if i.alias and i.name not in ("default", "*")})
    sites: list[tuple[int, CallSite]] = []  # (the call's start byte, its site)
    # (node, the `export` statement's (decorators, default) around a class, the innermost function, the innermost class's name)
    stack: list[tuple[object, tuple | None, object, str]] = [(root, None, None, "")]
    while stack:
        node, export, fn, cls = stack.pop()
        kind = node.type
        if kind == "call_expression":
            if receivers:
                _route(walk, node, receivers, found)
            _call(walk, node, calls_on, receivers, found, partial(paths.at, fn, cls), sites)
        elif kind in CLASSES and nest:
            _class(walk, node, export, nest, docs, found)
        if kind in FUNCTIONS:
            fn = node
        elif kind in CLASSES:
            name = node.child_by_field_name("name")
            cls = walk.text(name) if name is not None else ""
        children = node.named_children
        if kind == "export_statement":
            decorators = tuple(c for c in children if c.type == "decorator")
            default = any(c.type == "default" for c in node.children)
            stack.extend((c, (decorators, default) if c.type in CLASSES else None, fn, cls) for c in reversed(children))
        else:
            stack.extend((c, None, fn, cls) for c in reversed(children))
    _grpc(walk, root, imports, found)
    wrappers(walk, paths.scopes, found)
    found.sites.extend(site for start, site in sites if start not in paths.helpers)
    return found


class _Paths:
    """What a call's path argument is read in: the file's constants and import aliases, and each function's scope (built once,
    on its first call that needs it)."""

    def __init__(self, walk, consts: Consts, aliases: dict[str, str]) -> None:
        self.walk = walk
        self.consts = consts
        self.aliases = aliases
        self.scopes: dict[int, Scope] = {}  # a function's start byte -> what it binds
        self.helpers: set[int] = set()  # start bytes of the calls read as a helper part

    def at(self, fn, cls: str) -> Ctx:
        scope = None
        if fn is not None:
            scope = self.scopes.get(fn.start_byte)
            if scope is None:
                scope = self.scopes[fn.start_byte] = Scope.of(self.walk, fn)
        return Ctx(self.consts, scope, cls[:NAME_MAX], self.aliases, self.helpers)


# --- shared helpers ---


def _items(node, limit: int) -> tuple[list, bool]:
    """Up to `limit` named, non-comment children of `node`, and whether there were more (or more than `SCAN` children).

    Only the first `SCAN` child positions are asked for, so a node with thousands of children costs a constant."""
    out: list = []
    for i in range(min(node.child_count, SCAN)):
        child = node.child(i)
        if child is None or not child.is_named or child.type in _COMMENTS:
            continue
        if len(out) == limit:
            return out, True
        out.append(child)
    return out, node.child_count > SCAN


def _literal(walk, node) -> str | None:
    """The text of a string literal, or of a template literal with no substitution, as written; else None."""
    if node is None:
        return None
    if node.type == "string":
        raw = walk.text(node)
        return raw[1:-1] if len(raw) >= 2 else None
    if node.type == "template_string":
        parts = _template(walk, node)
        return "".join(parts) if parts is not None and None not in parts else None
    return None


def _template(walk, node) -> list[str | None] | None:
    """A template literal as literal text with None for each substitution; None when it has too many parts."""
    if node.child_count > TEMPLATE_PARTS + 2:  # the two backticks and the parts
        return None
    out: list[str | None] = []
    for child in node.children:
        if not child.is_named:
            continue
        out.append(walk.text(child) if child.type in ("string_fragment", "escape_sequence") else None)
    return out


# --- routes ---


def _imported(walk, deco, nest: dict[str, str]) -> str | None:
    """The `@nestjs/common` name a decorator `@Name(...)` calls (an alias resolves to its imported name), else None."""
    call = deco.named_child(0) if deco.named_child_count else None
    if call is None or call.type != "call_expression":
        return None
    func = call.child_by_field_name("function")
    if func is None or func.type != "identifier":
        return None
    return nest.get(walk.text(func))


def _class(walk, node, export, nest: dict[str, str], docs: dict[str, str], found: Found) -> None:
    """The routes of the handlers of one class: `export` is `(decorators, default)` of the `export` statement around it."""
    name_node = node.child_by_field_name("name")
    cname = walk.text(name_node) if name_node is not None else ("default" if export and export[1] else "")
    prefix = ""
    decorators = [c for c in node.children if c.type == "decorator"] + (list(export[0]) if export else [])
    for deco in decorators:
        if _imported(walk, deco, nest) == "Controller":
            call = deco.named_child(0)
            args = call.child_by_field_name("arguments")
            first = _items(args, 1)[0] if args is not None and args.type == "arguments" else []
            prefix = (_literal(walk, first[0]) or "") if first else ""  # a name, array or object gives none
            break
    body = node.child_by_field_name("body")
    if body is None:
        return
    pending: list[tuple[object, str]] = []
    first_deco, before, over, last = None, None, False, None
    for member in body.named_children:
        # TypeScript's grammar puts a method's decorators before it in the body; JavaScript's puts them inside it
        own: list = []
        if member.type == "decorator":
            own = [member]
        elif member.type == "method_definition":
            own = [c for c in member.children if c.type == "decorator"]
        for deco in own:
            if first_deco is None:
                first_deco, before = deco, last
            verb = _imported(walk, deco, nest)
            if verb in NEST_METHODS:
                if len(pending) < DECORATORS_PER_HANDLER:
                    pending.append((deco, verb))
                else:
                    over = True
        if member.type == "decorator" or member.type in _COMMENTS:
            last = member
            continue
        if member.type == "method_definition" and (pending or over):
            _handler(walk, member, cname, pending, first_deco, before, over, docs, prefix, found)
        pending, first_deco, before, over = [], None, None, False
        last = member


def _handler(walk, method, cname: str, pending, first_deco, before, over: bool, docs: dict[str, str], prefix: str,
             found: Found) -> None:
    name_node = method.child_by_field_name("name")
    mname = walk.text(name_node) if name_node is not None and name_node.type == "property_identifier" else ""
    name = ident(f"{cname}.{mname}" if cname else mname) or ""
    line = walk.line(first_deco.start_point[0])
    doc = walk.doc_block(first_deco, prev=before) or docs.get(name, "")
    if over:
        found.skip("routes")
    seen: set[tuple[str, str]] = set()
    for deco, verb in pending:
        method_name = NEST_METHODS[verb]
        for written in _paths(walk, deco, found):
            template = code_template(join(prefix, written)) if written is not None else None
            if template is None:
                found.skip("routes")
                continue
            if (method_name, template) in seen:
                continue
            if len(seen) >= ROUTES_PER_HANDLER:
                found.skip("routes")
                continue
            seen.add((method_name, template))
            found.routes.append(Route("http", method_name, template, name, line,
                                      signature(method_name, join(prefix, written)), doc))


def _paths(walk, deco, found: Found) -> list[str | None]:
    """The paths a method decorator gives, in order, None for each that is not a literal: none for no argument (the
    prefix alone), one for a string, up to `PATHS_PER_DECL` for an array of strings. Anything past the cap is one skip."""
    args = deco.named_child(0).child_by_field_name("arguments")
    if args is None or args.type != "arguments":
        return [None]
    first, _ = _items(args, 1)
    if not first:
        return [""]
    arg = first[0]
    if arg.type != "array":
        return [_literal(walk, arg)]
    elements, more = _items(arg, PATHS_PER_DECL)
    if more:
        found.skip("routes")
    return [_literal(walk, e) for e in elements] or ([] if more else [None])


# --- routers (Express, Fastify and Koa) ---


class RouterMap(dict):
    """Receiver name -> its prefixes (`""` for none). `skipped` counts what was not read: a receiver assigned twice,
    a receiver whose prefix is not a literal and a cut of the prefixes of one receiver."""

    skipped = 0


class _Reg(NamedTuple):
    receiver: str
    methods: tuple[str, ...]  # empty when a Fastify route's `method` cannot be read
    path: object  # the node that holds the path, or None when none was written
    handler: object  # the node of the handler, or None
    row: int  # the 0-based source row the route is at


def routers(walk, root, imports: Sequence[Import]) -> RouterMap:
    """The receivers of a file (`app` of `const app = express()`, a parameter typed `Router`, a plugin's first
    parameter) and each one's prefixes. Empty when the file imports none of `ROUTER_FACTORIES`, `ROUTER_TYPES` or
    `PLUGIN_WRAPPERS`. One walk of the tree, every list it reads bounded by `SCAN` or `EDGES_MAX`."""
    receivers = _Receivers(walk, imports)
    if not receivers.gate:
        return RouterMap()
    receivers.scan(root)
    return receivers.result()


class _Receivers:
    def __init__(self, walk, imports: Sequence[Import]) -> None:
        self.walk = walk
        self.direct: dict[str, str] = {}  # alias -> module, for a name that is a router factory
        self.spaces: dict[str, str] = {}  # alias -> module, for a default or namespace import (`express.Router()`)
        self.types: dict[str, str] = {}  # alias -> module, for a name that is a router type
        self.plugins: set[str] = set()
        for i in imports:
            if not i.alias:
                continue
            if i.module in ROUTER_FACTORIES and i.name in ROUTER_FACTORIES[i.module]:
                self.direct[i.alias] = i.module
            if i.module in ROUTER_FACTORIES and i.name in ("default", "*"):
                self.spaces[i.alias] = i.module
            if i.module in ROUTER_TYPES and i.name in ROUTER_TYPES[i.module]:
                self.types[i.alias] = i.module
            if i.module in PLUGIN_WRAPPERS and i.name == "default":
                self.plugins.add(i.alias)
        self.gate = bool(self.direct or self.spaces or self.types or self.plugins)
        self.defs: dict[str, set[object]] = {}  # receiver -> the places that define it
        self.own: dict[str, str] = {}  # receiver -> the prefix its own definition gives (Koa's)
        self.unknown: set[str] = set()  # receivers whose prefix is not a literal
        self.edges: list[tuple[str, str, str | None]] = []  # (parent, child, path); None path = not a literal
        self.by_name: list[tuple[str, str, str | None]] = []  # `register(<function name>, ...)`, resolved at the end
        self.first_param: dict[str, object] = {}  # a function's name -> the node of its first parameter's name
        self.skipped = 0

    # --- the walk ---

    def scan(self, root) -> None:
        stack = [root]
        while stack:
            node = stack.pop()
            kind = node.type
            if kind == "variable_declarator":
                self.declarator(node)
            elif kind == "assignment_expression":
                self.assignment(node)
            elif kind in _FUNCTION_DECLARATIONS:
                self.named_function(node.child_by_field_name("name"), node)
            elif kind in _PARAMETERS:
                self.parameter(node)
            elif kind == "call_expression":
                self.call(node)
            stack.extend(reversed(node.named_children))

    def define(self, name: str, site: object, prefix: str | None = "") -> None:
        if ident(name) is None:
            return
        self.defs.setdefault(name, set()).add(site)
        if prefix is None:
            self.unknown.add(name)
        else:
            self.own[name] = prefix

    def define_param(self, node) -> None:
        """A receiver made by the parameter whose name is the identifier `node`: its place is the identifier's, so the
        same parameter found as typed, as a plugin's and as a registered function's is one definition."""
        self.define(self.walk.text(node), ("at", node.start_byte))

    def named_function(self, name_node, fn) -> None:
        if name_node is not None and name_node.type == "identifier":
            first = _first_param(fn)
            if first is not None:
                self.first_param.setdefault(self.walk.text(name_node), first)

    def declarator(self, node) -> None:
        name, value = node.child_by_field_name("name"), node.child_by_field_name("value")
        if name is None or name.type != "identifier" or value is None:
            return
        if value.type in _FUNCTION_VALUES:
            self.named_function(name, value)
        else:
            self.factory_site(self.walk.text(name), value, node)

    def assignment(self, node) -> None:
        left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
        if left is not None and left.type == "identifier" and right is not None:
            self.factory_site(self.walk.text(left), right, node)

    def factory_site(self, name: str, value, site) -> None:
        module = self.factory(value)
        if module is None:
            return
        prefix: str | None = ""
        if module in KOA_MODULES:
            args = value.child_by_field_name("arguments")
            first = _items(args, 1)[0] if args is not None and args.type == "arguments" else []
            prefix = _prefix_option(self.walk, first[0]) if first else ""
        self.define(name, ("at", site.start_byte), prefix)

    def factory(self, node) -> str | None:
        """The module whose router factory `node` calls (`express()`, `Router()`, `express.Router()`, `new Router()`)."""
        if node.type == "call_expression":
            callee = node.child_by_field_name("function")
        elif node.type == "new_expression":
            callee = node.child_by_field_name("constructor")
        else:
            return None
        if callee is None:
            return None
        if callee.type == "identifier":
            return self.direct.get(self.walk.text(callee))
        if callee.type != "member_expression":
            return None
        obj, prop = callee.child_by_field_name("object"), callee.child_by_field_name("property")
        if obj is None or obj.type != "identifier" or prop is None:
            return None
        module = self.spaces.get(self.walk.text(obj))
        return module if module is not None and self.walk.text(prop) in ROUTER_FACTORIES[module][1:] else None

    def router_type(self, name: str) -> bool:
        if name in self.types:
            return True
        head, _, rest = name.partition(".")
        module = self.spaces.get(head)
        return module is not None and rest != "default" and rest in ROUTER_TYPES.get(module, ())

    def parameter(self, node) -> None:
        pattern, annotation = node.child_by_field_name("pattern"), node.child_by_field_name("type")
        if pattern is None or pattern.type != "identifier" or annotation is None:
            return
        got = self.walk.type_of(annotation)
        if got is not None and self.router_type(got[0]):
            self.define_param(pattern)

    def call(self, node) -> None:
        func, args = node.child_by_field_name("function"), node.child_by_field_name("arguments")
        if func is None or args is None or args.type != "arguments":
            return
        walk = self.walk
        if func.type == "identifier":
            if walk.text(func) in self.plugins:
                first = _items(args, 1)[0]
                if first and first[0].type in _FUNCTION_VALUES:
                    param = _first_param(first[0])
                    if param is not None:
                        self.define_param(param)
            return
        if func.type != "member_expression":
            return
        obj, prop = func.child_by_field_name("object"), func.child_by_field_name("property")
        if obj is None or obj.type != "identifier" or prop is None:
            return
        verb = walk.text(prop)
        if verb not in ("use", "register"):
            return
        items, _ = _items(args, 3)
        if len(self.edges) + len(self.by_name) >= EDGES_MAX:
            self.skipped += 1
            return
        parent = walk.text(obj)
        if verb == "use":
            if len(items) == 1 and items[0].type == "identifier":
                self.edges.append((parent, walk.text(items[0]), ""))
            elif len(items) == 2 and items[0].type in ("string", "template_string") and items[1].type == "identifier":
                self.edges.append((parent, walk.text(items[1]), _literal(walk, items[0])))
            return
        if not items:
            return
        path = _prefix_option(walk, items[1]) if len(items) > 1 else ""
        first = items[0]
        if first.type in _FUNCTION_VALUES:
            param = _first_param(first)
            if param is not None:
                self.define_param(param)
                self.edges.append((parent, walk.text(param), path))
        elif first.type == "identifier":
            self.by_name.append((parent, walk.text(first), path))

    # --- the answer ---

    def result(self) -> RouterMap:
        edges = list(self.edges)
        for parent, fname, path in self.by_name:
            param = self.first_param.get(fname)
            if param is not None:
                self.define_param(param)
                edges.append((parent, self.walk.text(param), path))
        incoming: dict[str, list[tuple[str, str]]] = {}
        for parent, child, path in edges:
            if parent in self.defs and child in self.defs:
                if path is None:
                    self.unknown.add(child)
                else:
                    incoming.setdefault(child, []).append((parent, path))
        lost = {name for name, sites in self.defs.items() if len(sites) > 1}
        out = RouterMap()
        out.skipped = self.skipped + sum(len(sites) - 1 for sites in self.defs.values())
        memo: dict[tuple[str, int], tuple[str, ...]] = {}

        def prefixes(name: str, depth: int) -> tuple[str, ...]:
            key = (name, depth)
            if key in memo:
                return memo[key]
            mine, ins = self.own.get(name, ""), incoming.get(name) if depth > 0 else None
            if not ins:
                memo[key] = (mine,)
                return memo[key]

            def composed():
                for parent, path in ins:
                    for above in ("",) if parent in lost or parent in self.unknown else prefixes(parent, depth - 1):
                        yield join(join(above, path), mine) if mine else join(above, path)

            got = list(dict.fromkeys(islice(composed(), ROUTES_PER_HANDLER + 1)))
            if len(got) > ROUTES_PER_HANDLER:
                out.skipped += 1
                del got[ROUTES_PER_HANDLER:]
            memo[key] = tuple(got)
            return memo[key]

        for name in self.defs:
            if name in self.unknown:
                out.skipped += 1
            else:
                out[name] = ("",) if name in lost else prefixes(name, ROUTER_PREFIX_DEPTH)
        return out


def _first_param(fn):
    """The identifier node of a function's first parameter's name, or None when it is not a plain name."""
    params = fn.child_by_field_name("parameters")
    param = fn.child_by_field_name("parameter")  # an arrow function's lone, unparenthesised parameter
    if param is None and params is not None:
        first, _ = _items(params, 1)
        param = first[0] if first else None
    if param is not None and param.type in _PARAMETERS:
        param = param.child_by_field_name("pattern")
    return param if param is not None and param.type == "identifier" else None


def _option(walk, obj, key: str):
    """The value node of `key` in the object literal `obj` (a shorthand `key` is its own node), else None."""
    if obj is None or obj.type != "object":
        return None
    for i in range(min(obj.child_count, SCAN)):
        child = obj.child(i)
        if child is None:
            continue
        if child.type == "pair":
            name_node = child.child_by_field_name("key")
            name = None if name_node is None else (
                walk.text(name_node) if name_node.type == "property_identifier" else _literal(walk, name_node))
            if name == key:
                return child.child_by_field_name("value")
        elif child.type == "shorthand_property_identifier" and walk.text(child) == key:
            return child
    return None


def _prefix_option(walk, options) -> str | None:
    """The `prefix` an options object gives: "" when it has none (or `options` is not an object), the literal when it is
    one, else None."""
    value = _option(walk, options, "prefix")
    return "" if value is None else _literal(walk, value)


def _last_handler(walk, rest: list, more: bool):
    """The handler node of a route call's arguments after the path: the last, or a trailing options object's `handler`.
    None when there are none, or more arguments than are read."""
    if more or not rest:
        return None
    last = rest[-1]
    return _option(walk, last, "handler") if last.type == "object" else last


def _route_base(walk, call, receivers: Mapping[str, tuple[str, ...]]) -> tuple[str, object] | None:
    """For the object of a verb call in a chain, the receiver and the path node of the `<receiver>.route(<path>)` the
    chain starts at; None for any other chain. At most `SCAN` links are read."""
    for _ in range(SCAN):
        if call is None or call.type != "call_expression":
            return None
        func = call.child_by_field_name("function")
        if func is None or func.type != "member_expression":
            return None
        prop, obj = func.child_by_field_name("property"), func.child_by_field_name("object")
        name = walk.text(prop) if prop is not None and prop.type == "property_identifier" else ""
        if name == "route":
            args = call.child_by_field_name("arguments")
            first = _items(args, 1)[0] if args is not None and args.type == "arguments" else []
            if obj is not None and obj.type == "identifier" and walk.text(obj) in receivers \
                    and first and first[0].type != "object":
                return walk.text(obj), first[0]
            return None
        if name not in ROUTER_VERBS:
            return None
        call = obj
    return None


def _fastify_methods(walk, options) -> tuple[str, ...]:
    """A Fastify route's `method`: a literal, or an array of at most `METHODS_PER_ROUTE` literals; else none."""
    value = _option(walk, options, "method")
    if value is None:
        return ()
    if value.type != "array":
        nodes = [value]
    else:
        nodes, more = _items(value, METHODS_PER_ROUTE)
        if more or not nodes:
            return ()
    out = [(_literal(walk, n) or "").upper() for n in nodes]
    return tuple(dict.fromkeys(out)) if all(m in ROUTE_METHODS for m in out) else ()


def _registration(walk, call, receivers: Mapping[str, tuple[str, ...]]) -> _Reg | None:
    """The route a call registers on a receiver, or None: `<router>.<verb>(path, ...handlers)` (two arguments at least),
    `<router>.route(path).<verb>(...handlers)` and Fastify's `<router>.route({ method, url, handler })`."""
    func = call.child_by_field_name("function")
    if func is None or func.type != "member_expression":
        return None
    prop, obj = func.child_by_field_name("property"), func.child_by_field_name("object")
    args = call.child_by_field_name("arguments")
    if prop is None or prop.type != "property_identifier" or obj is None or args is None or args.type != "arguments":
        return None
    verb = walk.text(prop)
    if verb not in ROUTER_VERBS and verb != "route":
        return None
    items, more = _items(args, SCAN)
    if obj.type == "identifier":
        name = walk.text(obj)
        if name not in receivers:
            return None
        if verb == "route":
            if not items or items[0].type != "object":
                return None
            return _Reg(name, _fastify_methods(walk, items[0]), _option(walk, items[0], "url"),
                        _option(walk, items[0], "handler"), call.start_point[0])
        if len(items) < 2:
            return None
        return _Reg(name, (ROUTER_VERBS[verb],), items[0], _last_handler(walk, items[1:], more), call.start_point[0])
    if obj.type == "call_expression" and verb in ROUTER_VERBS and items:
        base = _route_base(walk, obj, receivers)
        if base is not None:
            return _Reg(base[0], (ROUTER_VERBS[verb],), base[1], _last_handler(walk, items, more), prop.start_point[0])
    return None


def handler_argument(walk, call, routers: Mapping[str, tuple[str, ...]]):
    """The function node (an arrow function or function expression) a route call registers inline as its handler, else
    None. `graph_syntax` makes a definition of it."""
    reg = _registration(walk, call, routers) if routers else None
    return reg.handler if reg is not None and reg.handler is not None and reg.handler.type in _FUNCTION_VALUES else None


def _handler_name(walk, node) -> str:
    """A route's `handler`: an identifier or plain member chain as written, the definition's name for an inline
    function (`walk.inline_names`, which `graph_syntax` fills), else ""."""
    if node is None:
        return ""
    if node.type in _FUNCTION_VALUES:
        return getattr(walk, "inline_names", {}).get((node.start_byte, node.end_byte), "")
    if node.type in ("identifier", "shorthand_property_identifier"):
        return ident(walk.text(node)) or ""
    if node.type == "member_expression":
        parts, _ = walk.chain(node)
        return ident(".".join(parts)) or "" if parts else ""
    return ""


def _route(walk, call, receivers: Mapping[str, tuple[str, ...]], found: Found) -> None:
    reg = _registration(walk, call, receivers)
    if reg is None:
        return
    written = _literal(walk, reg.path) if reg.path is not None else None
    if written is None or not reg.methods:  # a path or method that is not a literal is counted
        found.skip("routes")
        return
    name = _handler_name(walk, reg.handler)
    line = walk.line(reg.row)
    seen: set[tuple[str, str]] = set()
    for prefix in receivers[reg.receiver]:
        full = join(prefix, written)
        template = code_template(full)
        for method in reg.methods:
            if template is None:
                found.skip("routes")
            elif (method, template) not in seen:
                if len(seen) >= ROUTES_PER_HANDLER:
                    found.skip("routes")
                    continue
                seen.add((method, template))
                found.routes.append(Route("http", method, template, name, line, signature(method, full), "", name))


# --- calls ---


def _call(walk, node, calls_on: bool, receivers: Mapping[str, tuple[str, ...]], found: Found,
          context: Callable[[], Ctx], sites: list[tuple[int, CallSite]]) -> None:
    """A call as a client call (`fetch` anywhere, `<x>.get` and the other verbs in a file that passes the client gate), or
    else as a call site. A router's registration, a callee that is neither a name nor a member and a tagged template give
    nothing. `context` makes the `Ctx` the call's arguments are read in, only when one is."""
    func = node.child_by_field_name("function")
    args = node.child_by_field_name("arguments")
    if func is None or args is None or args.type != "arguments":  # a tagged template has its template there
        return
    method = ""
    fetch = False
    client = False
    if func.type == "identifier":
        fetch = client = walk.text(func) == "fetch"
    elif func.type == "member_expression":
        obj = func.child_by_field_name("object")
        if obj is not None and obj.type == "identifier" and walk.text(obj) in receivers:  # a route, not a call
            return
        verb = invoked_name(walk, func)
        if calls_on and verb in CALL_VERBS:
            client = True
            method = verb.upper()
    else:
        return
    if client:
        _client(walk, node, args, fetch, method, found, context(), sites)
    else:
        _site(walk, node, invoked_name(walk, func), args, context, sites)


def _client(walk, node, args, fetch: bool, method: str, found: Found, ctx: Ctx, sites: list[tuple[int, CallSite]]) -> None:
    """A known client call. A path that is the enclosing function's parameter (after leading holes and references only) is a
    forwarding call: it records nothing but the function's candidacy as a wrapper (`graph_paths_script.wrappers`). A path that
    is pending (a reference, a local or a helper call) is a call site with the call's verb. A K3c path expression with nothing
    pending is a call as K3c read it. Any other expression is a call only when it is a local bound to a literal; otherwise it
    is counted `calls_unresolved`."""
    items, _ = _items(args, 2)
    if not items:
        return
    first = items[0]
    if fetch:
        method = _fetch_method(walk, items[1] if len(items) > 1 else None)
    path = argument(walk, first, ctx)
    if path is not None and path.forwards is not None and ctx.scope is not None and method in ROUTE_METHODS \
            and first.type != "spread_element":
        ctx.scope.forwards.append((path.forwards, method))  # the function passes its parameter on: a wrapper, no call
        return
    if path is not None and path.pending and first.type != "spread_element":
        parts = clean_parts(path.parts) if method in ROUTE_METHODS else None
        if parts is None:
            found.skip("calls")
        else:
            sites.append((node.start_byte, CallSite("", method, (Arg(0, parts),), walk.line(node.start_point[0]))))
        return
    if _is_path_expression(first):
        parts = _parts(walk, first)
        if parts is None or all(p is None for p in parts):  # too many operands or parts, or no literal text: counted
            found.skip("calls")
            return
        _finish(walk, node, parts, method, found)
    elif path is None:
        found.skip("calls")
    elif not path.pending and any(p.kind == "text" for p in path.parts):  # a local bound once to a literal
        _finish(walk, node, [p.text if p.kind == "text" else None for p in path.parts], method, found)
    else:
        found.skipped["calls_unresolved"] = found.skipped.get("calls_unresolved", 0) + 1


def _finish(walk, node, parts: list[str | None], method: str, found: Found) -> None:
    template = call_template(parts)
    if template is None or method not in ROUTE_METHODS:
        found.skip_call(parts, template)
        return
    found.calls.append(Call(method, template, walk.line(node.start_point[0]), "client"))


def _site(walk, node, name: str, args, context: Callable[[], Ctx], sites: list[tuple[int, CallSite]]) -> None:
    """A call that is no known client, as a call site when it passes a path on: at most `SITE_ARGS_MAX` arguments and no
    spread, one of them pending or a literal with a path or URL shape. Each argument is kept as its parts (an argument that
    is neither is a hole); nothing else of the call is kept."""
    if not WRAPPER_NAME.fullmatch(name):
        return
    given = first_arguments(args, SITE_ARGS_MAX + 1)
    if not given or len(given) > SITE_ARGS_MAX or any(g.type == "spread_element" for g in given):
        return
    ctx = context()
    out: list[Arg] = []
    kept = False
    for i, expr in enumerate(given):
        stored = _stored(walk, expr, ctx)
        kept = kept or stored is not None
        out.append(Arg(i, stored if stored is not None else (Part("hole", ""),)))
    if kept:
        sites.append((node.start_byte, CallSite(name, "", tuple(out), walk.line(node.start_point[0]))))


def _stored(walk, expr, ctx: Ctx) -> tuple[Part, ...] | None:
    """A site's argument as parts: its cleaned parts when pending, the template's parts when it is finished and its text is
    `path`- or `url`-shaped; None otherwise."""
    path = argument(walk, expr, ctx)
    if path is None:
        return None
    if path.pending:
        return clean_parts(path.parts)
    raw = _parts(walk, expr) if _is_path_expression(expr) else [p.text if p.kind == "text" else None for p in path.parts]
    if raw is None or not path_shape("".join(p for p in raw if p is not None)):
        return None
    template = call_template(raw)
    return None if template is None else template_parts(template)


def _fetch_method(walk, init) -> str:
    """`GET` for no options or an object literal with no `method` key; that key's string upper-cased; else `ANY`
    (options that are not an object literal, a `method` that is not a literal string, a spread, or an object with
    more members than are read)."""
    if init is None:
        return "GET"
    if init.type != "object":
        return "ANY"
    method: str | None = None
    for i in range(min(init.child_count, SCAN)):
        child = init.child(i)
        if child is None:
            continue
        if child.type == "spread_element":
            method = "ANY"
        elif child.type == "shorthand_property_identifier" and walk.text(child) == "method":
            method = "ANY"
        elif child.type == "pair":
            key = child.child_by_field_name("key")
            name = None if key is None else (walk.text(key) if key.type == "property_identifier" else _literal(walk, key))
            if name == "method":
                value = _literal(walk, child.child_by_field_name("value"))
                method = value.upper() if value is not None else "ANY"
    if init.child_count > SCAN:
        return "ANY"
    return method or "GET"


def _is_plus(node) -> bool:
    if node.type != "binary_expression":
        return False
    op = node.child_by_field_name("operator")
    return op is not None and op.type == "+"


def _is_path_expression(node) -> bool:
    """Whether `node` is one of the shapes a path is read from: a string, a template literal or a `+` expression."""
    return node.type in ("string", "template_string") or _is_plus(node)


def _parts(walk, expr) -> list[str | None] | None:
    """`expr` as literal text with None for each hole; None for a concatenation of more than `OPERANDS_MAX` operands
    or a template of too many parts."""
    if not _is_plus(expr):
        return _operand(walk, expr)
    operands: list = []
    stack = [expr]
    while stack:
        node = stack.pop()
        if _is_plus(node):
            for side in ("right", "left"):  # left is popped first
                child = node.child_by_field_name(side)
                if child is not None:
                    stack.append(child)
            continue
        operands.append(node)
        if len(operands) > OPERANDS_MAX:
            return None
    out: list[str | None] = []
    for operand in operands:
        part = _operand(walk, operand)
        if part is None:
            return None
        out.extend(part)
    return out


def _operand(walk, node) -> list[str | None] | None:
    if node.type == "string":
        return [_literal(walk, node)]
    if node.type == "template_string":
        return _template(walk, node)
    return [None]


# --- gRPC ---


def _core(node):
    """`node` with the wrappers that do not change what it is (`await`, `as T`, `!`, parentheses) removed."""
    for _ in range(_WRAP_DEPTH):
        if node is None or node.type not in _WRAPPERS:
            break
        node = node.named_child(0) if node.named_child_count else None
    return node


def _kept_name(walk, node) -> str:
    """The name of a variable, a field or `this.field`; "" for any other shape (a destructuring, another object's field)."""
    if node is not None and node.type == "member_expression":
        obj, prop = node.child_by_field_name("object"), node.child_by_field_name("property")
        node = prop if obj is not None and obj.type == "this" else None
    return walk.text(node) if node is not None and node.type in ("identifier", "property_identifier") else ""


def _chain(walk, node) -> list[str]:
    """The names of `a.b.c` (at most `GRPC_CHAIN` of them); [] for any other shape."""
    names: list[str] = []
    while node is not None and node.type == "member_expression" and len(names) < GRPC_CHAIN:
        prop = node.child_by_field_name("property")
        if prop is None or prop.type != "property_identifier":
            return []
        names.append(walk.text(prop))
        node = node.child_by_field_name("object")
    if node is None or node.type != "identifier":
        return []
    names.append(walk.text(node))
    names.reverse()
    return names


def _grpc(walk, root, imports: Sequence[Import], found: Found) -> None:
    """The gRPC facts of a file that imports `@grpc/grpc-js` or `@nestjs/microservices`.

    A server is a method with `@GrpcMethod("S", "M")` (the decorator bound by an import from the library): the route `S/M`
    handled by `<Class>.<method>`, at the decorator's line. A client is a name `getService("S")` is kept in (NestJS), or
    one that `new <p>.<pkg>.S(...)` is kept in, where `<p>` is a name `loadPackageDefinition(...)` is kept in (`@grpc/grpc-js`,
    called by its name or through the module's namespace); `<it>.m(...)` is the call `[pkg.]S/m`. The package is the
    chain's own, never a guess, and no argument of the constructor is read. A receiver is matched by its name in the
    whole file. A name or a path `ident` or `rpc_path_ok` refuses is counted."""
    lang = walk.lang
    if not imports_any(imports, GRPC_GATES.get(lang, ())):
        return
    deco_module = GRPC_DECORATORS.get(lang, {})
    decorators = {i.alias for i in imports if i.alias and deco_module.get(i.name) == i.module}
    getter_module = GRPC_GETTERS.get(lang, {})
    getters = {n for n, module in getter_module.items() if any(i.module == module for i in imports)}
    loader_module = GRPC_LOADERS.get(lang, {})
    loader_names = {i.alias for i in imports if i.alias and loader_module.get(i.name) == i.module}
    loader_spaces = {i.alias for i in imports if i.alias and i.name in ("default", "*") and i.module in loader_module.values()}
    kept: list[tuple[str, object]] = []  # (the name a call or `new` is kept in, its expression), in document order
    stack: list[tuple[object, str]] = [(root, "")]
    while stack:
        node, outer = stack.pop()
        kind = node.type
        if kind in _CLASSES:
            name_node = node.child_by_field_name("name")
            outer = walk.text(name_node) if name_node is not None else ""
            if decorators:
                _grpc_server(walk, node, outer, decorators, found)
        elif kind == "variable_declarator":
            kept.append((_kept_name(walk, node.child_by_field_name("name")), _core(node.child_by_field_name("value"))))
        elif kind == "assignment_expression":
            kept.append((_kept_name(walk, node.child_by_field_name("left")), _core(node.child_by_field_name("right"))))
        stack.extend((child, outer) for child in reversed(node.named_children))
    loaders = {name for name, value in kept if name and _is_loader(walk, value, loader_names, loader_spaces)}
    receivers: dict[str, str] = {}
    for name, value in kept:
        if not name or value is None or value.type not in ("call_expression", "new_expression"):
            continue
        path = _service_path(walk, value, getters, loaders, found)
        if path is None:
            continue
        if name not in receivers and len(receivers) >= GRPC_RECEIVERS:
            found.skip("calls")
            break
        receivers[name] = path
    if not receivers:
        return
    stack = [(root, "")]
    while stack:
        node = stack.pop()[0]
        if node.type == "call_expression":
            _grpc_call(walk, node, receivers, found)
        stack.extend((child, "") for child in reversed(node.named_children))


def _is_loader(walk, value, names: set[str], spaces: set[str]) -> bool:
    """Whether `value` is a call of `loadPackageDefinition` (bound by name, or through the module's namespace)."""
    if value is None or value.type != "call_expression" or not (names or spaces):
        return False
    func = value.child_by_field_name("function")
    if func is None:
        return False
    if func.type == "identifier":
        return walk.text(func) in names
    chain = _chain(walk, func)
    return len(chain) == 2 and chain[0] in spaces and chain[1] in GRPC_LOADERS[walk.lang]


def _service_path(walk, value, getters: set[str], loaders: set[str], found: Found) -> str | None:
    """`[pkg.]S` of the service a call of `getService("S")` or a `new <loaded>.pkg.S(...)` makes a client of, else None."""
    if value.type == "call_expression":
        func = value.child_by_field_name("function")
        prop = func.child_by_field_name("property") if func is not None and func.type == "member_expression" else None
        if prop is None or walk.text(prop) not in getters:
            return None
        args = value.child_by_field_name("arguments")
        items = _items(args, 1)[0] if args is not None and args.type == "arguments" else []
        written = _literal(walk, items[0]) if items else None
        if written is None:
            return None
        if ident(written) is None or not rpc_path_ok(f"{written}/m"):
            found.skip("calls")
            return None
        return written
    chain = _chain(walk, value.child_by_field_name("constructor"))
    if len(chain) < 2 or chain[0] not in loaders:
        return None
    path = ".".join(chain[1:])
    if not rpc_path_ok(f"{path}/m"):
        found.skip("calls")
        return None
    return path


def _grpc_server(walk, node, cname: str, aliases: set[str], found: Found) -> None:
    """A route for each `@GrpcMethod("S", "M")` on a method of the class `node`."""
    body = node.child_by_field_name("body")
    if body is None:
        return
    pending: list = []
    for member in body.named_children[:GRPC_MEMBERS]:
        # TypeScript's grammar puts a method's decorators before it in the body; JavaScript's puts them inside it
        if member.type == "decorator":
            pending.append(member)
            continue
        if member.type in _COMMENTS:
            continue
        if member.type == "method_definition":
            own = [c for c in member.children[:SCAN] if c.type == "decorator"]
            _grpc_method(walk, member, (pending + own)[:SCAN], cname, aliases, found)
        pending = []


def _grpc_method(walk, member, decorators: list, cname: str, aliases: set[str], found: Found) -> None:
    name_node = member.child_by_field_name("name")
    mname = walk.text(name_node) if name_node is not None and name_node.type == "property_identifier" else ""
    handler = ident(f"{cname}.{mname}" if cname else mname) or ""
    seen: set[str] = set()
    for deco in decorators:
        call = deco.named_child(0) if deco.named_child_count else None
        func = call.child_by_field_name("function") if call is not None and call.type == "call_expression" else None
        if func is None or func.type != "identifier" or walk.text(func) not in aliases:
            continue
        args = call.child_by_field_name("arguments")
        items = _items(args, 2)[0] if args is not None and args.type == "arguments" else []
        if len(items) < 2:  # one argument names the service only: its method is the decorated one's own, read from no rule here
            continue
        service, method = _literal(walk, items[0]), _literal(walk, items[1])
        if service is None or method is None:
            continue
        path = f"{service}/{method}"
        if not handler or ident(service) is None or ident(method) is None or "." in method or not rpc_path_ok(path):
            found.skip("routes")
            continue
        if path in seen:
            continue
        seen.add(path)
        found.routes.append(Route("rpc", method, path, "", walk.line(deco.start_point[0]), text(f"rpc {path}", SIGNATURE_MAX),
                                  "", handler))


def _grpc_call(walk, node, receivers: dict[str, str], found: Found) -> None:
    func = node.child_by_field_name("function")
    if func is None or func.type != "member_expression":
        return
    prop = func.child_by_field_name("property")
    service = receivers.get(_kept_name(walk, func.child_by_field_name("object")))
    if service is None or prop is None or prop.type != "property_identifier":
        return
    method = walk.text(prop)
    if method in GRPC_CLIENT_NOISE[walk.lang]:
        return
    path = f"{service}/{method}"
    if not rpc_path_ok(path):
        found.skip("calls")
        return
    found.calls.append(Call(method, path, walk.line(node.start_point[0]), "client", "grpc"))
