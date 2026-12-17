"""Turn one file's stored facts into the knowledge graph's nodes and edges, and name the keys that tie files together.

Everything here is pure string logic: no file is opened, no clock is read, and no module name is ever treated as a
filesystem path. A file *provides* keys (`path:<path>`, `py:<dotted module>`, `pkg:<ecosystem>/<name>`) and *wants* the
keys its imports and links could resolve to. A later delta build re-resolves exactly the files whose wanted keys a
change touched, so `wanted` must list every key `resolve` can look up: both are built from the same plan. (A Java or C#
`type:<lang>:<ns>.<Name>` lookup is covered by the `ns:<lang>:<ns>` key it wants, which a file of that namespace
provides; a Java `*` import also wants its module's `type:` key, for a type's nested types.)

`resolve` asks an `Index` (a lookup over the facts of the other files) who provides a key. One provider is taken. Several
are narrowed to the one that shares the longest leading directory with the importing file, and a tie gives no edge. A
target that is absolute, empty, or climbs past the repository root wants nothing.

Contract files (K3b) are keyed too. An OpenAPI file provides `http:<METHOD>:<template>` for each route. A `.proto` file
provides `protofile:<s>` for every suffix `s` of its path, and, when it has a package, `proto:<package>` and
`grpc:<path>` for each RPC; it wants `protofile:<module>` for each import (resolved like any import, with the same
narrowing) and `proto:<package>` for each type name it uses, which only another repository's link can answer, so it makes
no `references` edge. Every route is a `route` node named by its key (`http:<METHOD>:<template>`, or `grpc:<path>`).

Ids and values the caller can rely on:

- A parsed code or manifest file is a `file` node and a Markdown file is a `doc` node. Both have `line` 1 and `end` 1, so
  that `file_node` (a listed file that was not parsed) gives the same node as a parsed one with no text.
- An edge's target is a `doc` node for a Markdown path and a `file` node for any other path, decided by the path alone, so
  an edge never depends on whether the target was parsed.
- Two definitions with one name give one `symbol` node (the one with the lowest line). Two sections with the same kind
  and title each keep their own node: the later one's id carries `:<line>` after the title.
- A `needs` node is named by the `pkg:<ecosystem>/<name>` key of the dependency, as a `provides` node is, and keeps the
  dependency's version spec as its signature.


A manifest's links (a `.csproj` `ProjectReference`, a Gradle `project(":a:b")`) are paths relative to its folder: each
one with a provider is a `depends_on` edge from the manifest's package node (or its file node when it has none), `exact`.
Every edge from a file whose name starts with `build.gradle` is `heuristic`, its dependencies' edges included.

The rules sit in seven modules beside this one, which `resolve` calls in turn and which a caller never imports:

- `graph_resolve_core`: the shared helpers (`Index`, `_FileEdges`, `_Lookups`, `_provider`, `route_key`) and the limits; it imports no sibling.
- `graph_resolve_jvm`: Java and C# (namespace and type keys, `TypeScope`, the inheritance, call and `binds` edges).
- `graph_resolve_go`: Go (`pkg:go` and `godir:` keys, the same-package reach).
- `graph_resolve_domain`: the entity, table and model rules (K9e).
- `graph_resolve_razor`: Razor views and pages, and the `renders` edges.
- `graph_resolve_routes`: HTTP, message and gRPC routes and calls, constants and wrappers, `handled_by` and `Resolved`.
- `graph_resolve_script`: TypeScript, JavaScript and Python (the import plans, `ScriptScope`, calls, handlers, wiring, the name fallback).


The accepted gap (the plan's Decision 3). A supertype, and a field or member it declares, is named in another file, so it
is resolved in that file's scope, whose imports are not this file's wanted keys. Such an edge is refreshed when this file
or the named file changes, and may stay stale when only a third file changes, until `graph build --full`. The same holds
for a TypeScript or JavaScript barrel's own imports, and for the imports of a supertype's file (the barrel gap).

It imports only `graph_model`, `graph_http`, `graph_select` and the seven modules above, and the parser worker does not import it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from functools import partial

from agentflow.graph_http import (CALL, HTTP, MSG, SEGMENT_LOOKUPS, seg_keys, split_key)
from agentflow.graph_model import (JS_LANGS, MSG_NAME, SIGNATURE_MAX, Def, Edge, Endpoint, Facts, Node, Ref, Route, call_want, gw_key, node_id,
                                   proto_candidates, rpc_path_ok, text)
from agentflow.graph_resolve_core import (INHERIT_DEPTH, _abstract_types, _basename, _defs_by_name,
                                          _directories, _FileEdges, _impl_key, _kind_of, _Lookups,
                                          _normalise, _ns_key, _package_key, _provider, _short, _Spent, Index, route_key)
from agentflow.graph_resolve_script import (ScriptScope, _bound_heads, _js_methods, _method_key, _plan, _py_binds_edges, _py_handled_by_edges,
                                            _py_inherits_calls_edges, _py_methods, _py_stores_edges, _python_keys, _reference_edges,
                                            _script_binds_edges, _script_handlers, _script_implementation_binds_edges, _script_import_edges,
                                            _script_inherits_renders_calls_edges, _script_stores_edges, _state_has_edges, fallback_name,
                                            npm_package)
from agentflow.graph_resolve_go import (_go_def_key, _go_reach, _go_test, _go_wanted, _godir_key)
from agentflow.graph_resolve_domain import (_domain_provided, _domain_wanted, _entity_has_edges, ENTITY_LANGS, _table_edges)
from agentflow.graph_resolve_jvm import (NAMESPACE_LANGS, TypeScope, _Flow, _namespace_binds_edges, _namespace_implementation_binds_edges, _namespace_inherits_calls_edges, _namespace_reach, _namespace_wanted, _type_key)
from agentflow.graph_resolve_razor import (_razor_edges, _razor_wanted, view_files, _view_renders_edges)
from agentflow.graph_resolve_routes import (CONV_KEY, HANDLER_WINDOW, Resolved, _call_references_edges, _code_rpc, _family, _grpcm, _handled_by_edges,
                                            _handlers, _http_calls, _http_routes, _keyed_call_edges, _msg_calls, _Routes, _rpc_shadows,
                                            _site_keys, _site_wants, convention_routes, resolved_calls)
from agentflow.graph_select import is_test

__all__ = ["HANDLER_WINDOW", "INHERIT_DEPTH", "Resolved", "derived_keys", "derived_wants", "file_node", "provided", "resolve",
           "resolved_calls", "wanted"]

# --- keys ---


def protofile_keys(path: str) -> frozenset[str]:
    """`protofile:` keys: every suffix of the path made of whole segments, as a proto import names a file."""
    parts = path.split("/")
    return frozenset("protofile:" + "/".join(parts[k:]) for k in range(len(parts)))


def _route_signature(route: Route) -> str:
    """A route node's signature: an HTTP operation's operationId in front of its own (`getUser: GET /users/{id}`), so
    `graph query` finds it by that name; an RPC's signature already starts with its method."""
    if route.kind == "http" and route.name:
        return text(f"{route.name}: {route.signature}", SIGNATURE_MAX)
    return route.signature




def derived_keys(path: str, facts: Facts, index: Index) -> frozenset[str]:
    """The `http:` key and the `httpseg:` keys of each of the file's `convention_routes`, and the `grpc:` and `grpcm:` keys of
    each code `rpc` route that no proto route answers (`_rpc_shadows`): provided by the file, but made from other files, so a
    build stores them after resolving the file (`graph_build`)."""
    keys: set[str] = set()
    for route_path, protos in _rpc_shadows(path, facts, index).items():
        if not protos:
            keys.update((f"grpc:{route_path}", _grpcm(route_path)))
    for route, _ in convention_routes(path, facts, index):
        key = route_key(route)
        pair = split_key(key, HTTP)
        if pair is not None:
            keys.add(key)
            keys.update(seg_keys(pair[1]))
    return frozenset(keys)




def derived_wants(path: str, facts: Facts, index: Index, resolved: Resolved | None = None) -> frozenset[str]:
    """The `call:` key and the `httpseg:` keys of each call the file's call sites resolve to: wanted by the file, but made
    from other files, so a build stores them after resolving the file (`graph_build`)."""
    if resolved is None:
        resolved = resolved_calls(path, facts, index)
    keys: set[str] = set()
    for call in resolved.calls:
        key = f"{CALL}{call.method}:{call.path}"
        pair = split_key(key, CALL)
        if pair is not None:
            keys.add(key)
            keys.update(seg_keys(pair[1], last=SEGMENT_LOOKUPS))
    return frozenset(keys)




def provided(path: str, facts: Facts | None) -> frozenset[str]:
    """The keys other files may resolve to: its path, its module or package names, and its route keys (an HTTP route's
    `http:` key and an `httpseg:` key for each of its literal segments, from code or a contract file)."""
    keys = {f"path:{path}"}
    if facts is None:
        return frozenset(keys)
    if facts.lang == "python":
        keys |= _python_keys(path)
        keys.update(_impl_key("py", _short(r.name)) for r in facts.refs if r.how == "inherit")
        keys.update(_method_key(d.name.rpartition(".")[2], "py") for d in _py_methods(facts))
    if facts.lang == "manifest" and facts.package:
        keys.add(_package_key(facts.ecosystem, facts.package))
    for key, _, template in _http_routes(facts):
        keys.add(key)
        keys.update(seg_keys(template))
    keys.update(route_key(r) for r in facts.routes if r.kind == "msg" and MSG_NAME.fullmatch(r.path))
    family = _family(facts.lang)
    if family is not None:
        keys |= _site_keys(family, facts)
    if facts.lang == "proto":
        keys |= protofile_keys(path)
        keys.update(_grpcm(r.path) for r in facts.routes if r.kind == "rpc" and rpc_path_ok(r.path))  # a server asks for it
        if facts.package:  # a package-less file has routes but no key a link could use
            keys.add(f"proto:{facts.package}")
            keys.update(route_key(r) for r in facts.routes if r.kind == "rpc")
    if facts.lang in NAMESPACE_LANGS:
        keys.add(_ns_key(facts.lang, facts.package))
        keys.update(_type_key(facts.lang, facts.package, d.name) for d in facts.defs if d.kind == "class")
    if facts.lang in JS_LANGS:
        keys.update(_method_key(d.name.rpartition(".")[2]) for d in _js_methods(facts))
        keys.update(_impl_key("js", _short(r.name)) for r in facts.refs if r.how == "inherit")
    if facts.lang == "csharp":
        keys.update(_impl_key(facts.lang, _short(r.name)) for r in facts.refs if r.how == "inherit")
        if facts.conventions:
            keys.add(CONV_KEY)
    if facts.lang == "go" and not _go_test(path):
        directories = _directories(path)
        keys.update(_godir_key(directories[k:]) for k in range(len(directories) or 1))  # a root file: `godir:`
        here = "/".join(directories)
        keys.update(_go_def_key(here, d.name) for d in facts.defs if d.name and "." not in d.name)
    keys |= _domain_provided(facts)
    return frozenset(keys)


def _link_key(path: str, target: str) -> str | None:
    parts = _normalise([*_directories(path), *target.split("/")])
    return f"path:{'/'.join(parts)}" if parts else None


def wanted(path: str, facts: Facts) -> frozenset[str]:
    """Every key this file's imports and links could resolve to; empty for a file with neither."""
    keys: set[str] = set()
    for imp in facts.imports:
        plan = _plan(path, facts.lang, imp)
        if plan is not None:
            for cand in plan.cands:
                keys.update(cand.keys)
        elif facts.lang in JS_LANGS:
            package = npm_package(imp.module)
            if package is not None:
                keys.add(_package_key("npm", package))
    if facts.lang == "markdown":
        for link in facts.links:
            key = _link_key(path, link.target)
            if key is not None:
                keys.add(key)
    if facts.lang == "manifest":
        for link in facts.links:
            key = _link_key(path, link.target)
            if key is not None:
                keys.add(key)
    if facts.lang in NAMESPACE_LANGS:
        keys |= _namespace_wanted(facts)
    if facts.lang == "csharp":
        keys.update(_impl_key(facts.lang, _short(d.name)) for d in _abstract_types(facts))
        if facts.actions:
            keys.add(CONV_KEY)
        for _, candidates in view_files(path, facts):
            keys.update(f"path:{p}" for p in candidates)
    if facts.lang == "razor":
        keys |= _razor_wanted(path, facts)
    if facts.lang in JS_LANGS:
        keys.update(_impl_key("js", _short(d.name)) for d in _abstract_types(facts))
    if facts.lang == "python":
        keys.update(_impl_key("py", _short(d.name)) for d in _abstract_types(facts))
        bound = _bound_heads(facts)
        keys.update(_method_key(name, "py") for name in (fallback_name(ref, "python", bound) for ref in facts.refs) if name is not None)
    if facts.lang == "javascript":
        keys.update(_method_key(name) for name in (fallback_name(ref) for ref in facts.refs) if name is not None)
    if facts.lang == "go":
        keys |= _go_wanted(path, facts)
    if facts.lang == "proto":
        for name in dict.fromkeys(ref.name for ref in facts.refs):  # once a type name, however often it is written
            keys.update(f"proto:{c}" for c in proto_candidates(name, facts.package))
    for key, _, template in _http_calls(facts):
        keys.add(key)
        keys.update(seg_keys(template, last=SEGMENT_LOOKUPS))
    family = _family(facts.lang)
    if family is not None:
        keys |= _site_wants(family, facts)
    for call in _msg_calls(facts):
        keys.add(call_want(call))
        keys.add(f"{MSG}{call.path}" if call.kind == "msg" else _grpcm(call.path))
    keys.update(_grpcm(route.path) for route in _code_rpc(facts))
    keys |= _domain_wanted(facts)
    return frozenset(keys)


def _run_passes(passes: Iterable[Callable[[], None]]) -> None:
    """Run each pass; one that spends the lookup budget stops itself, and the next still runs."""
    for p in passes:
        try:
            p()
        except _Spent:
            pass  # the edges so far stay; the rest of this file's code edges are not resolved


# --- nodes ---


def file_node(repo_id: str, path: str, lang: str | None) -> Node:
    """The node of a path that is listed and not parsed: a `doc` for Markdown, else a `file`; line 1, end 1, no text."""
    kind = _kind_of(path, lang)
    return Node(node_id(repo_id, kind, path), kind, _basename(path), path, 1, 1, "human" if kind == "doc" else "code", "", "")


def _section_names(facts: Facts) -> list[str]:
    seen: set[tuple[str, str]] = set()
    names: list[str] = []
    for section in facts.sections:
        key = (section.kind, section.title)
        names.append(section.title if key not in seen else f"{section.title}:{section.line}")
        seen.add(key)
    return names


def _own_nodes(repo_id: str, path: str, facts: Facts, defs: dict[str, Def]) -> list[Node]:
    kind = _kind_of(path, facts.lang)
    trust = "human" if kind == "doc" else "code"
    status = f"Status: {facts.status}" if kind == "doc" and facts.status else ""  # a document's `Status:` line
    nodes = [Node(node_id(repo_id, kind, path), kind, _basename(path), path, 1, 1, trust, status, facts.doc)]
    for d in defs.values():
        nodes.append(Node(node_id(repo_id, "symbol", path, d.name), "symbol", d.name, path, d.line, d.end, "code", d.signature, d.doc))
    for section, name in zip(facts.sections, _section_names(facts)):
        nodes.append(Node(node_id(repo_id, section.kind, path, name), section.kind, section.title, path, section.line, section.end, "human", "", section.text))
    if facts.lang == "manifest":
        if facts.package:
            nodes.append(Node(node_id(repo_id, "package", path, facts.package), "package", facts.package, path, 1, 1, "code", "", ""))
            key = _package_key(facts.ecosystem, facts.package)
            nodes.append(Node(node_id(repo_id, "provides", path, key), "provides", key, path, 1, 1, "code", "", ""))
        for dep in facts.deps:
            key = _package_key(facts.ecosystem, dep.name)
            nodes.append(Node(node_id(repo_id, "needs", path, key), "needs", key, path, 1, 1, "code", dep.spec, ""))
    for route in facts.routes:
        key = route_key(route)
        nodes.append(Node(node_id(repo_id, "route", path, key), "route", key, path, route.line, route.line, "code",
                          _route_signature(route), route.doc))
    for endpoint in facts.endpoints:  # an Envoy file's routes: a gateway's public prefix, names only
        key = gw_key(endpoint.match, endpoint.prefix)
        nodes.append(Node(node_id(repo_id, "route", path, key), "route", key, path, endpoint.line, endpoint.line, "code",
                          endpoint_signature(endpoint), ""))
    return nodes


def endpoint_signature(endpoint: Endpoint) -> str:
    """`prefix /v1/b-x -> bff-service /v1/bff-x`: how the gateway matches, where it sends and what it rewrites to."""
    return f"{endpoint.match} {endpoint.prefix} -> {endpoint.cluster}" + (f" {endpoint.rewrite}" if endpoint.rewrite else "")


def _contains_edges(b: _FileEdges, facts: Facts, conventional: Sequence[tuple[Route, str]]) -> None:
    """`contains` from the file to its definitions, sections and routes (a conventional route gets its node here too)."""
    for d in b.own.values():
        b.add(b.me, b.symbol(b.path, d.name), "contains", "exact")
    for section, name in zip(facts.sections, _section_names(facts)):
        b.add(b.me, node_id(b.repo_id, section.kind, b.path, name), "contains", "exact")
    for route in facts.routes:
        b.add(b.me, node_id(b.repo_id, "route", b.path, route_key(route)), "contains", "exact")
    for route, _ in conventional:
        key = route_key(route)
        route_id = node_id(b.repo_id, "route", b.path, key)
        b.nodes.setdefault(route_id, Node(route_id, "route", key, b.path, route.line, route.line, "code", route.signature, ""))
        b.add(b.me, route_id, "contains", "exact")


def _manifest_depends_on_edges(b: _FileEdges, facts: Facts) -> None:
    """`depends_on` from a manifest's package to each dependency it declares."""
    gradle = _basename(b.path).startswith("build.gradle")  # Gradle is code matched by line: every edge from it is a guess
    if facts.lang == "manifest":
        owner = node_id(b.repo_id, "package", b.path, facts.package) if facts.package else b.me
        for dep in facts.deps:
            b.add(owner, node_id(b.repo_id, "needs", b.path, _package_key(facts.ecosystem, dep.name)), "depends_on",
                  "heuristic" if gradle else "exact")


def _mentions_edges(b: _FileEdges, facts: Facts, index: Index) -> None:
    """`mentions` from a markdown file to each file its links name."""
    for link in facts.links if facts.lang == "markdown" else ():
        key = _link_key(b.path, link.target)
        matched, file = _provider(b.path, (key,), index) if key else (False, None)
        if matched and file is not None:
            b.add(b.me, b.target(file), "mentions", "exact")


def _manifest_link_depends_on_edges(b: _FileEdges, facts: Facts, index: Index) -> None:
    """`depends_on` from a manifest's package to each file its links name."""
    gradle = _basename(b.path).startswith("build.gradle")
    if facts.lang == "manifest" and facts.links:
        owner = node_id(b.repo_id, "package", b.path, facts.package) if facts.package else b.me
        confidence = "heuristic" if gradle else "exact"
        for link in facts.links:
            key = _link_key(b.path, link.target)
            matched, file = _provider(b.path, (key,), index) if key else (False, None)
            if matched and file is not None:
                b.add(owner, b.target(file), "depends_on", confidence)




def _state_contains_edges(b: _FileEdges, facts: Facts) -> None:
    """A client store is a node of its own beside its `symbol`: `contains` from the file to each."""
    for state in facts.states:
        b.nodes.setdefault(b.state(state.name), Node(b.state(state.name), "state", state.name, b.path, state.line, state.line, "code", "", ""))
        b.add(b.me, b.state(state.name), "contains", "exact")




def _reach_edges(b: _FileEdges, imported: Sequence[str], reached: Sequence[tuple[Ref, str, str]]) -> None:
    """`imports` to each file imported, `references` from each reached name's scope, and (in a test file) `tests`."""
    for file in imported:
        b.add(b.me, b.target(file), "imports", "exact")
    for ref, file, name in reached:
        b.add(b.scope(ref), b.symbol(file, name), "references", "heuristic")
    if is_test(b.path):
        for file in dict.fromkeys([*imported, *(file for _, file, _ in reached)]):
            if file != b.path and not is_test(file):
                b.add(b.me, b.target(file), "tests", "heuristic")


def resolve(repo_id: str, path: str, facts: Facts, index: Index, *,
            coarse: bool = False, notes: list[str] | None = None,
            resolved: Resolved | None = None) -> tuple[list[Node], list[Edge]]:
    """The nodes and edges `facts` (the facts of `path`) make, looking other files up in `index`; both sorted.

    Every edge has `origin == path`. A node id appears once and an edge is kept once per `(src, dst, kind)`. With
    `coarse` (the facts came from the coarse extractor, by line pattern) every edge is `heuristic`. A note the
    resolution has for the file (the foreign keys that matched no table) is appended to `notes` when it is given. The calls
    the file's call sites resolve to (`resolved`, computed when it is not given) are matched to routes like its own calls.
    """
    own = _defs_by_name(facts.defs)
    routes = _Routes(path, index)
    declared = list(facts.routes)  # a code `rpc` route that a proto route answers has no node, but still names its handler
    shadows = _rpc_shadows(path, facts, index, routes) if not coarse else {}
    code_rpc = set() if coarse else set(_code_rpc(facts))
    if any(shadows.get(r.path) or r.path not in shadows for r in code_rpc):
        # a code route a proto route answers, or that the lookup budget did not reach, has no node and no keys
        facts = replace(facts, routes=tuple(r for r in facts.routes if r not in code_rpc or (r.path in shadows and not shadows[r.path])))
    nodes = {n.id: n for n in reversed(_own_nodes(repo_id, path, facts, own))}
    me = node_id(repo_id, _kind_of(path, facts.lang), path)
    eb = _FileEdges(repo_id, path, own, coarse, me, nodes)

    conventional = convention_routes(path, facts, index)
    _contains_edges(eb, facts, conventional)
    _manifest_depends_on_edges(eb, facts)
    _mentions_edges(eb, facts, index)
    _manifest_link_depends_on_edges(eb, facts, index)
    _call_references_edges(eb, facts, index, resolved)

    if not coarse:
        _keyed_call_edges(eb, facts, routes)
        _table_edges(eb, facts, index, notes)
        _state_contains_edges(eb, facts)

    if facts.lang in NAMESPACE_LANGS:
        flow = _Flow(TypeScope(path, facts, index, _Lookups(index)))
        imported, reached = _namespace_reach(flow.scope, flow.skip)
        passes = [partial(_namespace_inherits_calls_edges, eb, facts, flow, reached),
                  partial(_handled_by_edges, eb, facts, partial(_handlers, path=path, own=own, flow=flow),
                          conventional, declared, shadows),
                  partial(_namespace_binds_edges, eb, facts, flow),
                  partial(_namespace_implementation_binds_edges, eb, facts, flow),
                  partial(_view_renders_edges, eb, facts, flow)]
        if facts.lang in ENTITY_LANGS:
            passes.append(partial(_entity_has_edges, eb, facts, flow.scope.types, flow.lookups))
        _run_passes(passes)
    elif facts.lang == "razor":
        _razor_edges(eb, facts, index)
        return eb.result()
    elif facts.lang not in (*JS_LANGS, "python"):
        _handled_by_edges(eb, facts, partial(_handlers, path=path, own=own, flow=None), conventional, declared, shadows)
    if facts.lang in (*NAMESPACE_LANGS, "go"):
        if facts.lang == "go":
            imported, reached = _go_reach(path, facts, own, index)
        _reach_edges(eb, imported, reached)
        return eb.result()

    lookups = _Lookups(index)
    names = ScriptScope(path, facts, index, lookups)
    _script_import_edges(eb, names)
    if facts.lang == "python":
        lookups.charged = True  # what is looked up from here on, in another file's scope, is charged
        _run_passes([partial(_py_handled_by_edges, eb, facts, names),
                     partial(_py_inherits_calls_edges, eb, facts, names, lookups),
                     partial(_py_binds_edges, eb, facts, names),
                     partial(_script_implementation_binds_edges, eb, facts, lookups, "py"),
                     partial(_py_stores_edges, eb, facts, names),
                     partial(_entity_has_edges, eb, facts, names.types, lookups)])
    if facts.lang in JS_LANGS:
        lookups.charged = True  # what is looked up from here on, in another file's scope, is charged
        _run_passes([partial(_handled_by_edges, eb, facts, partial(_script_handlers, path=path, own=own, names=names),
                             conventional, declared, shadows),
                     partial(_script_inherits_renders_calls_edges, eb, facts, names, lookups),
                     partial(_script_stores_edges, eb, facts, names),
                     partial(_script_binds_edges, eb, facts, names),
                     partial(_script_implementation_binds_edges, eb, facts, lookups),
                     partial(_state_has_edges, eb, facts, names),
                     partial(_entity_has_edges, eb, facts, names.types, lookups)])
    _reference_edges(eb, facts, names, lookups)
    return eb.result()
