"""Resolve a file’s HTTP, message and gRPC routes and calls into `references`, `calls` and `handled_by` edges.

Constants and wrappers (issue 145). A C# or TypeScript/JavaScript file provides `const:<family>:<name>` for each path or URL
constant and `wrap:<family>:<name>/<n>` for each arity `n` of each wrapper (`family` is `csharp` or `js`), and wants the
`const:` key of each reference or helper name of its call sites and the `wrap:` key of each wrapper call. `resolved_calls`
turns the sites into calls: a reference is the constant that 1 to `MAX_SAME_NAME` files define, each once and all alike (else a
hole), and a wrapper call takes the verb and argument its providers agree on. At most `CONST_LOOKUPS` distinct keys are
looked up for one file; `resolve` merges the calls into the file's own before the `references` edges.

HTTP (K3c). An HTTP route, from code or an OpenAPI file, provides its `http:<METHOD>:<template>` key and an `httpseg:<s>`
key for each literal segment `s` of its template, lower-cased; a call wants its `call:<METHOD>:<template>` key (which no
file provides) and the `httpseg:` keys of its last `SEGMENT_LOOKUPS` literal segments. Only a key that passes
`graph_http.split_key` is made or matched. In any language, each distinct call looks its `httpseg:` keys up; the files
that provide them, `path` left out, are ranked by how many of those keys each provides (most first), then by path, and
cut to `HTTP_CANDIDATES`. Their routes are scored with `graph_http.match` (only those whose last segment can equal the
call's: the same lower-cased, or either `:`), ranked by segments compared (most first), then provider path, then key,
and the first `ROUTES_PER_CALL` each get a `references` edge, `heuristic`, from the file node to the route node. One
file's calls spend at most `MAX_HTTP_WORK` units (a provider path read, a candidate file visited, a route of a candidate
read into its table, a route scored): past it the rest of its calls are not matched, and the edges already made stay.
As with `MAX_LOOKUPS`, the cut is silent, and so are the candidate files past `HTTP_CANDIDATES`. Coarse facts make no
call edge.

One of the code edges of `graph_resolve_jvm`, under its confidence rule:

- `handled_by`, route to symbol, for each `http` or `screen` route (an `rpc` route has none). A `Route.handler` that is an
  inline lambda's name is the file's own definition; a dotted name with an upper-case head is `Type.Method`, looked up
  through `TypeScope` and then the type's supertypes; a bare name is a method of the type enclosing the route's line, else
  the file's own top-level definition. With no handler, the innermost own method or function containing the route's line
  is the handler, and failing that the first one starting within `HANDLER_WINDOW` lines below it (`heuristic`).

MVC conventions (K9a-cs). A C# file with `Convention`s provides `conv:csharp`, and a file with `Action`s wants it. Each action
is expanded through each convention of the (at most `CONVENTION_FILES_MAX`, sorted; more give none) files that provide the
key and of its own file (`convention_routes`); every result is a `route` node in the controller's file, `contained`, with an
`exact` `handled_by` edge to the action's method, and `_route_table` tables it, so a call in this repository matches it as
it matches any route. The file provides the `http:` and `httpseg:` keys of those routes (`derived_keys`), which depend on
other files: `graph_build` stores them after the file is resolved, so `provided` does not name them.

Messages and gRPC (K9d). A `msg` route is keyed `msg:<name>` and provided under that key; a `msg` or `grpc` call wants
`msgcall:<name>` or `grpcsvc:<path>` (`call_want`, the keys a link uses) and the lookup key `msg:<name>` or
`grpcm:<Service>/<method>` (the method's first letter lower-cased, as the generated Node client writes it), which never leave the
store. A proto route provides `grpcm:`, a code `rpc` route (a server's override or decorated method) wants it and, when no proto
route of the same service and method answers it, provides `grpc:<Service>/<Method>` and `grpcm:` as derived keys (`derived_keys`);
when one does, the code route has no node and no keys, and each proto route gets the `handled_by` edge to the server's handler
(`exact` for one route and one exact handler, else `heuristic`). A `msg` route is `handled_by` its handler, or `heuristic`ally by the
innermost method around its line. A `msg` or `grpc` call makes a `heuristic` `calls` edge from the method around its line
(else a `references` edge from the file) to each route of the repository that `index.providers` names for its key, at most
`ROUTES_PER_CALL`; a gRPC call keeps the routes whose service and method match (first letter folded) and, when the call names
a package, whose package is the same. These lookups go through `index.providers` once a key and are charged, with the facts they
read, to `MAX_HTTP_WORK`. Coarse facts make none of it.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import chain

from agentflow.graph_http import (CALL, HTTP, MSG, HTTP_CANDIDATES, ROUTES_PER_CALL, SEGMENT_LOOKUPS, call_template, code_template,
                                  match, seg_keys, signature, split_key, template_parts)
from agentflow.graph_model import (JS_LANGS, MAX_CALLS, MSG_NAME, ROUTE_METHODS, Call, CallSite, Def, Facts, Part, Route, node_id,
                                   rpc_path_ok)
from agentflow.graph_pages_csharp import expand_convention
from agentflow.graph_resolve_core import MAX_SAME_NAME, Index, _FileEdges, _METHODS, _Spent, _innermost, enclosing_type, route_key
from agentflow.graph_resolve_jvm import _Flow

CONST_LOOKUPS = 2000  # distinct `const:` and `wrap:` keys one file's call sites may look up
MAX_HTTP_WORK = 1_000_000  # provider paths read, candidate files visited, routes tabled and scored for one file's calls
HANDLER_WINDOW = 3  # a route's handler may start this many lines below it (an attribute or decorator sits above the method)
CONVENTION_FILES_MAX = 8  # the files that provide `conv:csharp` whose conventions an action is expanded through; more give none
CONVENTION_WORK_MAX = 50_000  # the expansions (actions x conventions) one file's conventional routes may cost; more give none
CONV_KEY = "conv:csharp"  # a file with MVC conventions provides it, a file with conventional actions wants it

def _http_routes(facts: Facts) -> list[tuple[str, str, str]]:
    """`(key, method, template)` of each HTTP route of `facts` whose key passes `split_key`, in order."""
    out = []
    for route in facts.routes:
        if route.kind == "http":
            key = route_key(route)
            pair = split_key(key, HTTP)
            if pair is not None:
                out.append((key, *pair))
    return out


def convention_routes(path: str, facts: Facts, index: Index) -> list[tuple[Route, str]]:
    """`(route, the action's definition name)` of each conventional route the `Action`s of `facts` answer at, through
    each `Convention` of the files that provide `conv:csharp` (and of `path` itself): at most `CONVENTION_FILES_MAX`
    files, sorted, and none past it. A route is `http`, its path the written one's key template, deduplicated by method
    and path, in the order actions, conventions, variants. A file with no action never reads the index."""
    if not facts.actions:
        return []
    sources = {*index.providers(CONV_KEY)}
    if facts.conventions:
        sources.add(path)
    if len(sources) > CONVENTION_FILES_MAX:
        return []
    ordered = sorted(sources)
    cache = getattr(index, "conv_cache", None)  # the build's memo: a controller is expanded once, not once per caller
    cache_key = (path, tuple(ordered))
    if cache is not None:
        hit = cache.get(cache_key)
        if hit is not None and hit[0] is facts:
            return hit[1]
    pairs = []
    for source in ordered:
        other = facts if source == path else index.facts(source)
        pairs += other.conventions if other is not None else ()
    if len(pairs) * len(facts.actions) > CONVENTION_WORK_MAX:
        return []  # too many expansions for one file: none, like too many source files
    found: dict[tuple[str, str], tuple[Route, str]] = {}
    for convention in pairs:
        for action in facts.actions:
            for written in expand_convention(convention.template, action.area, action.controller, action.action,
                                             convention_area=convention.area):
                template = code_template(written)
                if template is not None and (action.method, template) not in found:
                    route = Route("http", action.method, template, "", action.line, signature(action.method, written), "")
                    found[(action.method, template)] = (route, f"{action.controller}.{action.action}")
    result = list(found.values())
    if cache is not None:
        if len(cache) >= 256:
            cache.clear()
        cache[cache_key] = (facts, result)
    return result

def _family(lang: str) -> str | None:
    """The language family whose constants and wrappers a file's call sites may use: C#, or TypeScript and JavaScript."""
    if lang == "csharp":
        return "csharp"
    return "js" if lang in JS_LANGS else None


def _const_key(family: str, name: str) -> str:
    return f"const:{family}:{name}"


def _wrap_key(family: str, name: str, arity: int) -> str:
    return f"wrap:{family}:{name}/{arity}"


def _site_keys(family: str, facts: Facts) -> set[str]:
    """The `const:` key of each constant and the `wrap:` key of each arity of each wrapper that `facts` defines."""
    keys = {_const_key(family, c.name) for c in facts.consts}
    for w in facts.wrappers:
        keys.update(_wrap_key(family, w.name, n) for n in range(w.min_args, w.max_args + 1))
    return keys


def _site_wants(family: str, facts: Facts) -> set[str]:
    """The `const:` key of each constant a call site names (a reference, or a name of a helper) and the `wrap:` key of each
    wrapper call."""
    keys: set[str] = set()
    for site in facts.sites:
        if not site.client:
            keys.add(_wrap_key(family, site.name, len(site.args)))
        for arg in site.args:
            for part in arg.parts:
                if part.kind == "ref":
                    keys.add(_const_key(family, part.text))
                elif part.kind == "helper":
                    keys.update(_const_key(family, name) for name in part.text.split(","))
    return keys


@dataclass(frozen=True)
class Resolved:
    """The calls a file's call sites resolve to, and the sites that did not."""

    calls: tuple[Call, ...]
    unresolved: int  # a site that names a client or a wrapper and gives no call (counted as `calls_unresolved`)
    no_client: int = 0  # a site of no wrapper whose argument is a path constant (counted as `calls_no_client`)


def _texts(parts: Sequence[Part]) -> list[str | None]:
    return [None if p.kind == "hole" else p.text for p in parts]


class _Sites:
    """One file's call sites resolved against the other files' constants and wrappers. Every lookup is memoised, and each
    distinct key costs one of `CONST_LOOKUPS`."""

    def __init__(self, path: str, facts: Facts, index: Index, family: str) -> None:
        self.path = path
        self.facts = facts
        self.index = index
        self.family = family
        self.own = _site_keys(family, facts)  # the file's own keys: the index may not hold them yet
        self.keys: dict[str, list[str]] = {}
        self.files: dict[str, Facts | None] = {path: facts}
        self.consts: dict[str, tuple[str, str] | None] = {}

    def providers(self, key: str) -> list[str]:
        found = self.keys.get(key)
        if found is None:
            if len(self.keys) >= CONST_LOOKUPS:
                raise _Spent
            files = set(self.index.providers(key))
            if key in self.own:
                files.add(self.path)
            found = self.keys[key] = sorted(files)
        return found

    def facts_of(self, file: str) -> Facts | None:
        if file not in self.files:
            self.files[file] = self.index.facts(file)
        return self.files[file]

    def const(self, name: str) -> tuple[str, str] | None:
        """`(value, shape)` of the constant `name` when 1 to `MAX_SAME_NAME` files define it, each once, all alike."""
        if name in self.consts:
            return self.consts[name]
        found = self.providers(_const_key(self.family, name))
        values: set[tuple[str, str]] = set()
        if 0 < len(found) <= MAX_SAME_NAME:
            for file in found:
                other = self.facts_of(file)
                mine = [c for c in other.consts if c.name == name] if other is not None else []
                if len(mine) != 1:
                    values.clear()
                    break
                values.add((mine[0].value, mine[0].shape))
        self.consts[name] = next(iter(values)) if len(values) == 1 else None
        return self.consts[name]

    def argument(self, parts: Sequence[Part]) -> tuple[list[str | None], bool] | None:
        """The argument's parts as literal text (None for a hole), and whether a reference or helper stood for a `path`
        constant; None when a helper does not name exactly one `path` constant."""
        out: list[str | None] = []
        path_const = False
        for part in parts:
            if part.kind == "text":
                out.append(part.text)
            elif part.kind == "ref":
                got = self.const(part.text)
                if got is None:
                    out.append(None)
                else:
                    path_const = path_const or got[1] == "path"
                    out.extend(_texts(template_parts(got[0])))
            elif part.kind == "helper":
                paths = [got for got in (self.const(name) for name in part.text.split(",")) if got is not None and got[1] == "path"]
                if len(paths) != 1:
                    return None
                path_const = True
                out.append(None)
                out.extend(_texts(template_parts(paths[0][0])))
            else:
                out.append(None)
        return out, path_const

    def call(self, site: CallSite) -> Call | str | None:
        """The call of `site`; `"unresolved"` or `"no_client"` for a site that counts; None for one that is nothing."""
        if site.client:
            verb, arg = site.client, (site.args[0] if site.args else None)
        else:
            arity = len(site.args)
            found = self.providers(_wrap_key(self.family, site.name, arity))
            if not found:
                for each in site.args:  # a library's method: no call, but one that held a path constant is counted
                    got = self.argument(each.parts)
                    if got is not None and got[1] and call_template(got[0]) is not None:
                        return "no_client"
                return None
            picks: set[tuple[int, str]] = set()
            if len(found) <= MAX_SAME_NAME:
                for file in found:
                    other = self.facts_of(file)
                    picks.update((w.index, w.verb) for w in (other.wrappers if other is not None else ())
                                 if w.name == site.name and w.min_args <= arity <= w.max_args)
            if len(picks) != 1:
                return "unresolved"
            position, verb = next(iter(picks))
            arg = next((a for a in site.args if a.index == position), None)
        if arg is None or verb not in ROUTE_METHODS or (verb == "ANY" and self.family == "csharp"):
            return "unresolved"
        got = self.argument(arg.parts)
        template = call_template(got[0]) if got is not None else None
        return "unresolved" if template is None else Call(verb, template, site.line, "client")


def resolved_calls(path: str, facts: Facts, index: Index) -> Resolved:
    """The calls `facts`' call sites make once the constants and wrappers of the other files (and this one) are known: a
    client call's path with its references filled in, and a call of a wrapper as the wrapper's own client call. A reference
    no file defines once, alike, is a hole. Pure over `facts` and `index`; at most `CONST_LOOKUPS` distinct keys are looked
    up (the sites that need more count as unresolved) and the calls are cut at `MAX_CALLS` with the file's own."""
    family = _family(facts.lang)
    if family is None or not facts.sites:
        return Resolved((), 0, 0)
    sites = _Sites(path, facts, index, family)
    calls: list[Call] = []
    unresolved = no_client = 0
    for site in facts.sites:
        try:
            got = sites.call(site)
        except _Spent:
            got = "unresolved"
        if isinstance(got, Call):
            calls.append(got)
        elif got == "unresolved":
            unresolved += 1
        elif got == "no_client":
            no_client += 1
    return Resolved(tuple(calls[:max(MAX_CALLS - len(facts.calls), 0)]), unresolved, no_client)

def _http_calls(facts: Facts) -> list[tuple[str, str, str]]:
    """`(key, method, template)` of each distinct call of `facts` whose `call:` key passes `split_key`, sorted."""
    out = set()
    for call in facts.calls:
        if call.kind != "http":
            continue
        key = f"{CALL}{call.method}:{call.path}"
        pair = split_key(key, CALL)
        if pair is not None:
            out.add((key, *pair))
    return sorted(out)


def _rpc_parts(path: str) -> tuple[str, str, str]:
    """`(package, service, method)` of a checked `[<package>.]<Service>/<Method>`."""
    owner, _, method = path.partition("/")
    package, _, service = owner.rpartition(".")
    return package, service, method


def _fold(method: str) -> str:
    """The method name with its first letter lower-cased, as the generated Node client writes it."""
    return method[:1].lower() + method[1:]


def _grpcm(path: str) -> str:
    """The lookup key of a gRPC method: `grpcm:<Service>/<method>`, with no package."""
    _, service, method = _rpc_parts(path)
    return f"grpcm:{service}/{_fold(method)}"


def _msg_calls(facts: Facts) -> list[Call]:
    """The message and gRPC calls of `facts` whose name still passes its grammar, in order."""
    return [c for c in facts.calls if (c.kind == "msg" and MSG_NAME.fullmatch(c.path)) or (c.kind == "grpc" and rpc_path_ok(c.path))]


def _code_rpc(facts: Facts) -> list[Route]:
    """The `rpc` routes a code file declares (a server's override or decorated method), never a proto file's."""
    return [r for r in facts.routes if r.kind == "rpc" and facts.lang != "proto" and rpc_path_ok(r.path)]


class _Routes:
    """The routes of other files that one file's messages, gRPC calls and servers look up, for one resolution. Every lookup
    is memoised, goes through `index.providers` once a key, and is charged with the facts it reads to `MAX_HTTP_WORK`
    (`_Spent` past it)."""

    def __init__(self, path: str, index: Index) -> None:
        self.path, self.index = path, index
        self.work = 0
        self.providers_of: dict[str, Sequence[str]] = {}
        self.facts_of: dict[str, Facts | None] = {}
        self.rpcs: dict[tuple[str, bool], list[tuple[str, str]]] = {}

    def spend(self, units: int) -> None:
        if self.work + units > MAX_HTTP_WORK:
            raise _Spent
        self.work += units

    def providers(self, key: str) -> Sequence[str]:
        found = self.providers_of.get(key)
        if found is None:
            found = self.providers_of[key] = self.index.providers(key)
            self.spend(len(found) + 1)
        return found

    def facts(self, file: str) -> Facts | None:
        if file not in self.facts_of:
            self.facts_of[file] = other = self.index.facts(file)
            self.spend(len(other.routes) + 1 if other is not None else 1)
        return self.facts_of[file]

    def messages(self, name: str) -> list[tuple[str, str]]:
        """`(file, key)` of the consumers of `name` in the repository, this file included: at most `ROUTES_PER_CALL`, by path."""
        key = f"{MSG}{name}"
        return [(file, key) for file in sorted(self.providers(key))[:ROUTES_PER_CALL]]

    def rpc(self, path: str, *, proto_only: bool) -> list[tuple[str, str]]:
        """`(file, route key)` of each `rpc` route of another file with the service and the method of `path` (the first letter
        folded), and its package when `path` names one: at most `ROUTES_PER_CALL`. A proto route answers before a code
        route does; `proto_only` keeps proto routes alone."""
        memo = (path, proto_only)
        if memo not in self.rpcs:
            package, service, method = _rpc_parts(path)
            found: list[tuple[str, str, bool]] = []
            for file in sorted(self.providers(_grpcm(path))):
                other = self.facts(file) if file != self.path else None
                for route in other.routes if other is not None else ():
                    if route.kind != "rpc" or not rpc_path_ok(route.path):
                        continue
                    there, name, called = _rpc_parts(route.path)
                    if name == service and _fold(called) == _fold(method) and (not package or there == package):
                        found.append((file, route_key(route), other.lang == "proto"))
            protos = [(file, key) for file, key, proto in found if proto]
            kept = protos if protos or proto_only else [(file, key) for file, key, _ in found]
            self.rpcs[memo] = list(dict.fromkeys(kept))[:ROUTES_PER_CALL]
        return self.rpcs[memo]


def _rpc_shadows(path: str, facts: Facts, index: Index, routes: _Routes | None = None) -> dict[str, list[tuple[str, str]]]:
    """For each distinct code `rpc` route path of `facts`, the proto routes `(file, key)` that answer it (the same service and
    method, first letter folded, any package): when there are some the code route has no node and no keys. A route the
    budget did not reach is left out, and has neither."""
    found: dict[str, list[tuple[str, str]]] = {}
    mine = _code_rpc(facts)
    if mine:
        routes = routes or _Routes(path, index)
        try:
            for route in mine:
                if route.path not in found:
                    found[route.path] = routes.rpc(route.path, proto_only=True)
        except _Spent:
            pass
    return found

def _handlers(route: Route, path: str, own: Mapping[str, Def], flow: _Flow | None) -> tuple[list[tuple[str, str]], str]:
    """`(targets, confidence)` of the method or function an HTTP or screen route is handled by; `flow` is None where the
    file's language has no type scope (a dotted handler is then left unresolved). The confidence is that of one target:
    several are `heuristic` whatever it says."""
    given = route.handler
    if given:
        if given.rpartition(".")[2].startswith("$handler_"):
            return ([(path, given)] if given in own else []), "exact"
        if "." in given:
            return (flow.qualified(given) if flow is not None and given[:1].isupper() else []), "exact"
        inner = _innermost(own, route.line, None)
        outer = enclosing_type(inner.name, own) if inner is not None else ""
        for name in (f"{outer}.{given}" if outer else "", given):
            found = own.get(name) if name else None
            if found is not None and found.kind in _METHODS:
                return [(path, name)], "exact"
        return [], "exact"
    inner = _innermost(own, route.line, _METHODS)
    if inner is not None:
        return [(path, inner.name)], "exact"
    below = [d for d in own.values() if d.kind in _METHODS and route.line < d.line <= route.line + HANDLER_WINDOW]
    return ([(path, min(below, key=lambda d: (d.line, d.name)).name)] if below else []), "heuristic"

def _last(template: str) -> str:
    """The bucket of a template's last segment: `:` for a parameter, else the segment lower-cased."""
    last = template.rpartition("/")[2]
    return last if last == ":" else last.lower()


def _route_table(path: str, facts: Facts | None, index: Index) -> dict[str, list[tuple[str, str, str]]]:
    """A file's checked HTTP routes `(key, method, template)`, its conventional ones too, by the bucket of their last
    segment (`_last`)."""
    table: dict[str, list[tuple[str, str, str]]] = {}
    if facts is None:
        return table
    found = _http_routes(facts)
    for route, _ in convention_routes(path, facts, index):
        key = route_key(route)
        pair = split_key(key, HTTP)
        if pair is not None and (key, *pair) not in found:
            found.append((key, *pair))
    for route in found:
        table.setdefault(_last(route[2]), []).append(route)
    return table


def _call_targets(path: str, facts: Facts, index: Index) -> list[tuple[str, str]]:
    """`(file, route key)` of each route of another file that a call of `facts` reaches, at most `ROUTES_PER_CALL` a
    distinct call, ranked by segments compared, then file, then key. Bounded by `MAX_HTTP_WORK` (module docstring)."""
    work = 0

    def spend(units: int) -> None:
        nonlocal work
        if work + units > MAX_HTTP_WORK:
            raise _Spent
        work += units

    memo: dict[str, Sequence[str]] = {}
    tables: dict[str, dict[str, list[tuple[str, str, str]]]] = {}
    found: list[tuple[str, str]] = []
    try:
        for _, method, template in _http_calls(facts):
            shared: Counter[str] = Counter()  # each other file, and how many of the call's segment keys it provides
            for key in seg_keys(template, last=SEGMENT_LOOKUPS):
                providers = memo.get(key)
                if providers is None:
                    providers = memo[key] = index.providers(key)
                spend(len(providers))
                shared.update(p for p in providers if p != path)
            files = sorted(shared, key=lambda p: (-shared[p], p))[:HTTP_CANDIDATES]
            spend(len(files))
            last = _last(template)
            scored: list[tuple[int, str, str]] = []
            for file in files:
                if file not in tables:
                    other = index.facts(file)
                    spend(len(other.routes) + len(other.actions) if other is not None else 0)  # each route (or action) read, once a file
                    tables[file] = _route_table(file, other, index)
                table = tables[file]
                routes = list(chain.from_iterable(table.values())) if last == ":" else [*table.get(last, ()), *table.get(":", ())]
                spend(len(routes))
                for key, route_method, route_template in routes:
                    compared = match(method, template, route_method, route_template)
                    if compared:
                        scored.append((-compared, file, key))
            found.extend((file, key) for _, file, key in sorted(scored)[:ROUTES_PER_CALL])
    except _Spent:
        pass  # the calls so far keep their edges; the rest of this file's are not matched
    return found

def _call_references_edges(b: _FileEdges, facts: Facts, index: Index, resolved: Resolved | None) -> None:
    """`references` from the file to each route its calls (and the calls its call sites resolve to) reach."""
    with_sites = facts
    if facts.sites and not b.coarse:
        if resolved is None:
            resolved = resolved_calls(b.path, facts, index)
        with_sites = replace(facts, calls=(*facts.calls, *resolved.calls))
    for file, key in _call_targets(b.path, with_sites, index) if with_sites.calls and not b.coarse else ():  # every language, Go too
        b.add(b.me, node_id(b.repo_id, "route", file, key), "references", "heuristic")


def _keyed_call_edges(b: _FileEdges, facts: Facts, routes: _Routes) -> None:
    """A `heuristic` `calls` edge from the method around each message or gRPC call (else a `references` edge from the
    file) to each route it reaches in the repository."""
    try:
        for call in _msg_calls(facts):
            inner = _innermost(b.own, call.line, _METHODS)
            found = routes.messages(call.path) if call.kind == "msg" else routes.rpc(call.path, proto_only=False)
            for file, key in found:
                dst = node_id(b.repo_id, "route", file, key)
                if inner is not None:
                    b.add(b.symbol(b.path, inner.name), dst, "calls", "heuristic")
                else:
                    b.add(b.me, dst, "references", "heuristic")
    except _Spent:
        pass  # the calls so far keep their edges

def _handled_by_edges(b: _FileEdges, facts: Facts, pick: Callable[[Route], tuple[list[tuple[str, str]], str]],
                      conventional: Sequence[tuple[Route, str]], declared: Sequence[Route],
                      shadows: Mapping[str, list[tuple[str, str]]]) -> None:
    """`handled_by` from each route to the methods `pick` names for it, from a conventional route to its action's own
    method, and from a server's override to the route (or each proto route) that it answers."""
    for route in facts.routes:
        if route.kind in ("http", "screen") or (route.kind == "msg" and not b.coarse):
            hits, confidence = pick(route)
            if route.kind == "msg" and not route.handler:  # a lambda: the method around it, which is a guess
                confidence = "heuristic"
            b.link(node_id(b.repo_id, "route", b.path, route_key(route)), "handled_by", hits, confidence)
    for route, name in conventional:  # the action's own method, whatever the file's other routes say
        b.link(node_id(b.repo_id, "route", b.path, route_key(route)), "handled_by", [(b.path, name)] if name in b.own else [])
    for route in declared:  # a server's override: the route, or each proto route that answers it, is handled by it
        protos = shadows.get(route.path) if route.kind == "rpc" and route.handler else None
        if protos is None:
            continue
        hits, confidence = pick(route)
        if not protos:
            b.link(node_id(b.repo_id, "route", b.path, route_key(route)), "handled_by", hits, confidence)
        for file, key in protos:
            b.link(node_id(b.repo_id, "route", file, key), "handled_by", hits,
                   "exact" if len(protos) == 1 and confidence == "exact" else "heuristic")

