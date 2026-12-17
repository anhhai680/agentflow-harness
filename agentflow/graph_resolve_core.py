"""The helpers that two or more of the `graph_resolve_*` modules share: the `Index` protocol, the provider choice,
the lookup budget, the edge builder and the key helpers."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Protocol

from agentflow.graph_bind import is_abstract_type, python_abstract
from agentflow.graph_model import Def, Edge, Facts, Node, Ref, Route, node_id
from agentflow.graph_select import language

MAX_SAME_NAME = 8  # the most files that define one name and still get an edge for it
MAX_LOOKUPS = 50_000  # distinct provider lookups one Java, C# or Go file's references may make
INHERIT_DEPTH = 4  # the levels of supertypes a member is looked up in
MAX_IMPL_FILES = 1000  # the files that name one abstract type in a base list that are read for its implementations
_METHODS = ("method", "function")


class Index(Protocol):
    """What `resolve` knows about the other files of the repository; `graph_build` backs it with the store."""

    def providers(self, key: str) -> Sequence[str]:
        """The paths that provide `key`, sorted."""
        ...

    def facts(self, path: str) -> Facts | None:
        """The stored facts of `path`, or None when it is listed and not parsed."""
        ...


def _normalise(parts: Sequence[str]) -> list[str] | None:
    """`parts` joined as a relative path with `.` and empty segments dropped and `..` applied, or None past the root."""
    out: list[str] = []
    for part in parts:
        if part in ("", "."):
            continue
        if part == "..":
            if not out:
                return None
            out.pop()
        else:
            out.append(part)
    return out


def _directories(path: str) -> list[str]:
    return path.split("/")[:-1]


def route_key(route: Route) -> str:
    """The key a route is found by: `http:<METHOD>:<template>`, `grpc:<path>` for an RPC, `screen:<path>` for a screen,
    `msg:<name>` for a message consumer."""
    if route.kind == "screen":
        return f"screen:{route.path}"
    if route.kind == "msg":
        return f"msg:{route.path}"
    return f"http:{route.method}:{route.path}" if route.kind == "http" else f"grpc:{route.path}"


def _ns_key(lang: str, namespace: str) -> str:
    return f"ns:{lang}:{namespace}"


def _short(name: str) -> str:
    """The last segment of a dotted name."""
    return name.rpartition(".")[2]


def _impl_key(lang: str, short: str) -> str:
    """The key of a type name written in a base list: a file provides it for each base it names, and a file that declares
    an abstract type of that short name wants it, to find the types that implement it."""
    return f"impl:{lang}:{short}"


def _abstract_types(facts: Facts) -> list[Def]:
    """The type definitions of a C#, TypeScript, TSX or Python file that cannot be built themselves (an interface, an abstract
    class; in Python a class with a gated `ABC` or `Protocol` base or `ABCMeta` metaclass: `python_abstract`)."""
    if facts.lang == "python":
        inherited: dict[str, list[str]] = {}
        for ref in facts.refs:
            if ref.how == "inherit":
                inherited.setdefault(ref.scope, []).append(ref.name)
        return [d for d in facts.defs if d.kind == "class" and python_abstract(d.signature, inherited.get(d.name, ()), facts.imports)]
    return [d for d in facts.defs if d.kind == "class" and is_abstract_type(facts.lang, d.signature)]


def _own_namespaces(lang: str, package: str) -> list[str]:
    """The namespaces a reference may live in implicitly, nearest first: the package (C#: and each enclosing one)."""
    if lang != "csharp" or not package:
        return [package]
    parts = package.split(".")
    return [".".join(parts[:k]) for k in range(len(parts), 0, -1)]


def _package_key(ecosystem: str, name: str) -> str:
    return f"pkg:{ecosystem}/{name}"


# --- choosing a provider ---

def _shared(a: Sequence[str], b: Sequence[str]) -> int:
    count = 0
    for left, right in zip(a, b):
        if left != right:
            break
        count += 1
    return count


def _choose(path: str, found: Sequence[str]) -> str | None:
    """The one provider nearest `path`, or None when two are equally near."""
    if len(found) == 1:
        return found[0]
    here = _directories(path)
    scored = sorted(((_shared(here, _directories(p)), p) for p in found), reverse=True)
    if scored[0][0] == scored[1][0]:
        return None
    return scored[0][1]


def _provider(path: str, keys: Sequence[str], index: Index) -> tuple[bool, str | None]:
    """`(matched, file)`: whether any key had a provider other than `path`, and the one chosen (None when ambiguous)."""
    for key in keys:
        found = sorted({p for p in index.providers(key) if p != path})
        if found:
            return True, _choose(path, found)
    return False, None


class _Spent(Exception):
    """Raised when one file's references have made `MAX_LOOKUPS` distinct provider lookups."""


class _Lookups:
    """`Index` for one Java, C# or Go file's resolution: `providers` memoised, and once `charged` is set (the references'
    turn) each distinct key asked counts, `_Spent` being raised past `MAX_LOOKUPS`."""

    def __init__(self, index: Index) -> None:
        self.index = index
        self.memo: dict[str, Sequence[str]] = {}
        self.read: dict[str, Facts | None] = {}
        self.spent = 0
        self.charged = False

    def providers(self, key: str) -> Sequence[str]:
        found = self.memo.get(key)
        if found is None:
            if self.charged:
                if self.spent >= MAX_LOOKUPS:
                    raise _Spent
                self.spent += 1
            found = self.memo[key] = self.index.providers(key)
        return found

    def spend(self) -> None:
        """Charge one unit of work that is not a new key (one barrel import visited), like a new key."""
        if self.charged:
            if self.spent >= MAX_LOOKUPS:
                raise _Spent
            self.spent += 1

    def facts(self, path: str) -> Facts | None:
        """The facts of `path`, read from the index once per file's resolution."""
        if path not in self.read:
            self.read[path] = self.index.facts(path)
        return self.read[path]

    def others(self, key: str, path: str) -> bool:
        """Whether a file other than `path` provides `key`."""
        return any(p != path for p in self.providers(key))


class _FileEdges:
    """The edges and nodes one file's resolution makes, and the rules every edge follows: one edge per `(src, dst, kind)`
    (the first confidence stays), none onto itself, every one `heuristic` when `coarse`, a `link` only for at most
    `MAX_SAME_NAME` targets. `nodes` is the caller's dict, kept as given; `me` is the file's own node id."""

    def __init__(self, repo_id: str, path: str, own: Mapping[str, Def], coarse: bool, me: str,
                 nodes: dict[str, Node]) -> None:
        self.repo_id = repo_id
        self.path = path
        self.own = own
        self.coarse = coarse
        self.me = me
        self.nodes = nodes
        self.edges: dict[tuple[str, str, str], Edge] = {}

    def add(self, src: str, dst: str, kind: str, confidence: str) -> None:
        if src != dst:
            self.edges.setdefault((src, dst, kind),
                                  Edge(src, dst, kind, "heuristic" if self.coarse else confidence, self.path))

    def target(self, file: str) -> str:
        return node_id(self.repo_id, _kind_of(file), file)

    def scope(self, ref: Ref) -> str:
        return node_id(self.repo_id, "symbol", self.path, ref.scope) if ref.scope in self.own else self.me

    def symbol(self, file: str, name: str) -> str:
        return node_id(self.repo_id, "symbol", file, name)

    def state(self, name: str) -> str:
        return node_id(self.repo_id, "state", self.path, name)

    def link(self, src: str, kind: str, hits: Sequence[tuple[str, str]], confidence: str = "exact") -> None:
        found = list(dict.fromkeys(hits))
        if 0 < len(found) <= MAX_SAME_NAME:
            for file, name in found:
                self.add(src, self.symbol(file, name), kind, confidence if len(found) == 1 else "heuristic")

    def result(self) -> tuple[list[Node], list[Edge]]:
        return (sorted(self.nodes.values(), key=lambda n: n.id),
                sorted(self.edges.values(), key=lambda e: (e.src, e.dst, e.kind)))


def _kind_of(path: str, lang: str | None = None) -> str:
    return "doc" if (lang or language(path)) == "markdown" else "file"


def _basename(path: str) -> str:
    return path.rpartition("/")[2]


def _defs_by_name(defs: Sequence[Def]) -> dict[str, Def]:
    out: dict[str, Def] = {}
    for d in sorted(defs, key=lambda d: d.line):
        out.setdefault(d.name, d)
    return out


# --- edges ---

def _lookup(index: Index, cache: dict[str, dict[str, Def]], file: str) -> dict[str, Def]:
    if file not in cache:
        found = index.facts(file)
        cache[file] = _defs_by_name(found.defs) if found is not None else {}
    return cache[file]


def _hit(defs: dict[str, Def], name: str, rest: Sequence[str], least: int) -> str | None:
    """The longest `name.rest[:j]` (`j` from `len(rest)` down to `least`) that `defs` has."""
    for j in range(len(rest), least - 1, -1):
        wanted_name = ".".join([name, *rest[:j]]) if name else ".".join(rest[:j])
        if wanted_name and wanted_name in defs:
            return wanted_name
    return None


def enclosing_type(scope: str, own: Mapping[str, Def]) -> str:
    """The type that owns the definition `scope`: `scope` itself for a type, the nearest type among its dotted prefixes
    for a method or a function, and "" for a scope the file does not define or that no type owns."""
    found = own.get(scope)
    if found is None:
        return ""
    if found.kind == "class":
        return scope
    parts = scope.split(".")
    for k in range(len(parts) - 1, 0, -1):
        outer = own.get(".".join(parts[:k]))
        if outer is not None and outer.kind == "class":
            return outer.name
    return ""


def _climb(supers: Callable[[str, str], Sequence[tuple[str, str]]], groups: Sequence[Sequence[tuple[str, str]]],
           find: Callable[[Sequence[tuple[str, str]]], list], roots: Sequence[tuple[str, str]] | None = None) -> list:
    """What `find` returns for the first of `groups` it finds something in, else for the first level of supertypes (`supers`
    of `roots`, by default of every type of `groups`) it finds something in, breadth-first, up to `INHERIT_DEPTH` levels,
    no type twice."""
    seen: set[tuple[str, str]] = set()
    for group in groups:
        found = find(group)
        if found:
            return found
        seen.update(group)
    frontier = list(dict.fromkeys(roots if roots is not None else (t for group in groups for t in group)))
    seen.update(frontier)
    for _ in range(INHERIT_DEPTH):
        level = []
        for file, name in frontier:
            for above in supers(file, name):
                if above not in seen:
                    seen.add(above)
                    level.append(above)
        if not level:
            break
        found = find(level)
        if found:
            return found
        frontier = level
    return []


def _innermost(own: Mapping[str, Def], line: int, kinds: tuple[str, ...] | None) -> Def | None:
    """The definition of `own` (of one of `kinds`, when given) that contains `line` and starts latest, ending earliest."""
    best: Def | None = None
    for d in own.values():
        if (kinds is None or d.kind in kinds) and d.line <= line <= d.end:
            if best is None or (d.line, -d.end) > (best.line, -best.end):
                best = d
    return best
