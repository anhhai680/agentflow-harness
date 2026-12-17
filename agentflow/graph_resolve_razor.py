"""Razor and view resolution (K9a-cs) for the knowledge graph: view files, `@using`s, tag helpers and page handlers.

Views and Razor (K9a-cs). A C# `View(...)` wire gives `renders`, `exact`, from its action to the file node of the first of
`view_files` (`view_paths` for the action's controller and area, the wire's name else the action's) that has a provider;
a C# file wants those `path:` keys. A `razor` file (`.cshtml`, `.razor`) provides its `path:` and `http:`/`httpseg:` keys (a
`screen:` key is never provided, so no call matches one), reads types in the scope of its own `@using`s and package plus the
`@using`s of every ancestor directory's `_ViewImports.cshtml` (`.cshtml`) or `_Imports.razor` (`.razor`), nearest last, and
wants those files' `path:` keys, its code-behind's (`<path>.cs`), its tag helpers' `controller_paths` and the `ns:csharp:` keys
of its own namespaces. Every edge it makes is `heuristic`: `references` for each `@model` and `@inject` type, `handled_by`
for a Razor Page's routes (the sibling's `<Model>.On<Verb>…` methods, `<Model>` the `@model` name's last segment, with a
`renders` edge from the model class to the page) and for a Blazor screen (its component), and `calls` for a tag helper
(the first `controller_paths` file with a provider that defines the action). A namespace only an ancestor's `@using` names is
the accepted gap's kind: a file first declared in it waits for the view's own change or `graph build --full`.
"""
from __future__ import annotations

import re
from dataclasses import replace

from agentflow.graph_model import Facts, Import, Wire, node_id
from agentflow.graph_pages_csharp import controller_paths, view_paths
from agentflow.graph_resolve_core import (_METHODS, Index, _basename, _directories, _FileEdges, _Lookups, _ns_key, _own_namespaces,
                                          _provider, _Spent, route_key)
from agentflow.graph_resolve_jvm import TypeScope, _Flow

RAZOR_IMPORTS = {".cshtml": "_ViewImports.cshtml", ".razor": "_Imports.razor"}  # the file a Razor file's ancestors share its `@using`s in
_PAGE_HANDLER = re.compile(r"On(?:Get|Post|Put|Delete|Patch)[A-Za-z0-9_]*")  # a Razor Page's handler method, as `<Model>.On<Verb>…`


def view_files(path: str, facts: Facts) -> list[tuple[Wire, list[str]]]:
    """`(wire, candidate paths)` of each `view` wire of a C# file: where the view its action returns may be, nearest first
    (`view_paths` for the controller of the action, the action's area and the wire's name, else the action's own)."""
    areas: dict[tuple[str, str], str] = {}
    for action in facts.actions:
        areas.setdefault((action.controller, action.action), action.area)
    out = []
    for wire in facts.wires:
        *owner, action = wire.src.split(".")
        if wire.how == "view" and owner and owner[-1].endswith("Controller") and owner[-1] != "Controller":
            area = areas.get((".".join(owner), action), "")
            out.append((wire, view_paths(path, owner[-1][: -len("Controller")], area, wire.dst or action)))
    return out


def _razor_area(path: str) -> str:
    """The area a Razor file lives in: the directory under the last `Areas` directory above it, else ""."""
    parts = path.split("/")[:-1]
    for i in range(len(parts) - 2, -1, -1):
        if parts[i] == "Areas":
            return parts[i + 1]
    return ""


def _tag_controller(name: str) -> str:
    """The controller (less its `Controller` suffix) of a tag helper's `<C>Controller.<Action>` call, or ""."""
    parts = name.split(".")
    if len(parts) == 2 and parts[0].endswith("Controller") and parts[0] != "Controller":
        return parts[0][: -len("Controller")]
    return ""


def _razor_imports(path: str) -> list[str]:
    """The paths of the shared imports files above a Razor file (`_ViewImports.cshtml` for a `.cshtml`, `_Imports.razor`
    for a `.razor`), in every ancestor directory, the root's first and the nearest last; the file itself is never one."""
    name = RAZOR_IMPORTS.get("." + _basename(path).rpartition(".")[2].lower())
    if name is None:
        return []
    directories = _directories(path)
    found = ["/".join([*directories[:k], name]) for k in range(len(directories) + 1)]
    return [p for p in found if p != path]


def _razor_wanted(path: str, facts: Facts) -> set[str]:
    """What a Razor file's resolution can ask: its ancestors' imports files, its code-behind, the controllers of its tag
    helpers, and the namespaces it reads types in (its own and each `@using`). A namespace only an ancestor's `@using`
    names is not here: a file first declared in it waits for the views' own change or `graph build --full`."""
    keys = {f"path:{p}" for p in _razor_imports(path)}
    keys.add(f"path:{path}.cs")
    area = _razor_area(path)
    for ref in facts.refs:
        controller = _tag_controller(ref.name) if ref.how == "call" else ""
        if controller:
            keys.update(f"path:{p}" for p in controller_paths(path, controller, area))
    keys.update(_ns_key("csharp", ns) for ns in _own_namespaces("csharp", facts.package))
    keys.update(_ns_key("csharp", imp.module) for imp in facts.imports if imp.module)
    return keys


def _view_renders_edges(b: _FileEdges, facts: Facts, flow: _Flow) -> None:
    """`renders`, `exact`, from an action to the first file its `View(...)` wire may mean that has a provider."""
    for wire, candidates in view_files(b.path, facts):
        if wire.src in b.own:
            matched, file = _provider(b.path, [f"path:{c}" for c in candidates], flow.lookups)
            if matched and file is not None:
                b.add(b.symbol(b.path, wire.src), b.target(file), "renders", "exact")


def _razor_edges(b: _FileEdges, facts: Facts, index: Index) -> None:
    """A Razor file's edges, all `heuristic`: its `@model` and `@inject` types are `references`; a Razor Page's routes
    are `handled_by` the `On<Verb>…` methods of its code-behind's model class, which `renders` the page; a Blazor
    screen is `handled_by` its component; a tag helper `calls` the action in the first controller file defining it."""
    path = b.path
    lookups = _Lookups(index)
    imports: list[Import] = []
    for shared in _razor_imports(path):  # the root's first, the nearest last
        found = lookups.facts(shared)
        if found is not None and found.lang == "razor":
            imports.extend(found.imports)
    scope = TypeScope(path, replace(facts, imports=(*imports, *facts.imports)), index, lookups, "csharp")
    sibling = f"{path}.cs"
    behind = lookups.facts(sibling)
    behind = behind if behind is not None and behind.lang == "csharp" else None
    injected = {bind.line for bind in facts.binds}  # `@inject` adds a type ref beside its bind; `@model` only the ref
    model = next((ref.name for ref in facts.refs if ref.how == "type" and ref.line not in injected), "").rpartition(".")[2]
    handlers = [d.name for d in sorted(behind.defs, key=lambda d: (d.line, d.name))
                if d.kind in _METHODS and d.name.startswith(model + ".") and _PAGE_HANDLER.fullmatch(d.name[len(model) + 1:])
                ] if behind is not None and model else []
    page = False
    for route in facts.routes:
        route_id = node_id(b.repo_id, "route", path, route_key(route))
        if route.kind == "http":
            page = True
            for name in handlers:
                b.add(route_id, b.symbol(sibling, name), "handled_by", "heuristic")
        elif route.kind == "screen":
            for d in facts.defs:
                if d.kind == "class":
                    b.add(route_id, b.symbol(path, d.name), "handled_by", "heuristic")
    if page and behind is not None and any(d.kind == "class" and d.name == model for d in behind.defs):
        b.add(b.symbol(sibling, model), b.me, "renders", "heuristic")
    lookups.charged = True
    area = _razor_area(path)
    try:
        for ref in facts.refs:
            if ref.how == "type":
                b.link(b.me, "references", scope.types(ref.name), "heuristic")
                continue
            controller = _tag_controller(ref.name) if ref.how == "call" else ""
            for candidate in controller_paths(path, controller, area) if controller else ():
                other = lookups.facts(candidate) if lookups.others(f"path:{candidate}", path) else None
                if other is not None and any(d.name == ref.name and d.kind in _METHODS for d in other.defs):
                    b.add(b.me, b.symbol(candidate, ref.name), "calls", "heuristic")
                    break
    except _Spent:
        pass  # the edges so far stay
