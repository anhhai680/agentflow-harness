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

Java and C# (`NAMESPACE_LANGS`) resolve by namespace and type, not by path. A file provides `ns:<lang>:<package>` and
`type:<lang>:<package>.<Type>` for each type it defines (nested ones too), and wants the `type:` key of each named import,
the `ns:` key of each namespace import and of its own namespace (C#: and of each one enclosing it), so a change in a
namespace re-resolves the files that import it or live in it. A reference head the file does not define is looked up,
the first rule that applies deciding: an explicit single-type, alias or named static import that binds the head (it
shadows the rest even when it names no file of this repository); then the file's own namespace (C#: and each enclosing
one), the nearest that declares the head deciding even when more than `MAX_SAME_NAME` files do (then no edge); then the
namespace imports (`*`, `using`, a static `*`), of which only those some other file declares are looked in. An explicit
import gives an `imports` edge to each file it names, used or not; a namespace import gives one only to the files a
reference reached through it; the own namespace gives `references` edges and no `imports` edge. Up to `MAX_SAME_NAME`
files that define one name (a C# `partial` type) each get the edge; more give none. A test file gets a `tests` edge to
every non-test file it imports or references.

The references of one Java, C# or Go file make at most `MAX_LOOKUPS` distinct provider lookups (each import's own
lookups come first and are not counted): past it the rest of that file's references are not resolved, and the edges
already made stay. There is no notes channel here, so the cut is silent.

Go resolves by directory. A `go.mod` provides `pkg:go/<module>`; a non-test Go file provides `godir:<s>` for every suffix
`s` of its directory (a root file `godir:`) and `def:go:<dir>:<name>` for each top-level definition; a `_test.go` file
provides only its path, so no lookup lands on one. An import names a directory only inside a module of this repository
(`go_target`). An import binds its alias, or the last segment of its path with a trailing `/vN` dropped when that is a
plain name (`go_binding`, the walker's rule); a dot import binds unqualified names and a blank one nothing. A reference
head the file does not define is looked up in the own directory first, which decides even when it holds more than
`MAX_SAME_NAME` files defining the name (then no edge); then in the package an import binding the head names, or for an
unqualified head in each dot import's package; a head that more than `MAX_SAME_NAME` imports bind gives no edge. A
package import gives `imports` edges only to the files a reference reached. An import path of more than
`MAX_GO_SEGMENTS` segments names nothing and wants nothing. A Go file wants `pkg:go/<p>` for each segment prefix `p` of each import path, `godir:<s>` for each non-empty
segment suffix and `godir:`, and its own `godir:<dir>`; the root package of a nested module whose path does not end with
its directory's name is the accepted gap (a file added to it waits for `graph build --full`).

A manifest's links (a `.csproj` `ProjectReference`, a Gradle `project(":a:b")`) are paths relative to its folder: each
one with a provider is a `depends_on` edge from the manifest's package node (or its file node when it has none), `exact`.
Every edge from a file whose name starts with `build.gradle` is `heuristic`, its dependencies' edges included.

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

It imports only `graph_model`, `graph_http` and `graph_select`, and the parser worker does not import it.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import chain
from typing import Protocol

from agentflow.graph_http import CALL, HTTP, HTTP_CANDIDATES, ROUTES_PER_CALL, SEGMENT_LOOKUPS, match, seg_keys, split_key
from agentflow.graph_model import (JS_LANGS, SIGNATURE_MAX, Def, Edge, Facts, Import, Node, Ref, Route, module, node_id,
                                   proto_candidates, text)
from agentflow.graph_select import is_test, language

_JS_SUFFIXES = ("", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", "/index.ts", "/index.tsx", "/index.js")
NAMESPACE_LANGS = ("java", "csharp")  # resolved by namespace and type keys
MAX_SAME_NAME = 8  # the most files that define one name and still get an edge for it
MAX_LOOKUPS = 50_000  # distinct provider lookups one Java, C# or Go file's references may make
MAX_GO_SEGMENTS = 32  # a Go import path with more segments names no directory and wants no key
MAX_HTTP_WORK = 1_000_000  # provider paths read, candidate files visited, routes tabled and scored for one file's calls
_GO_PLAIN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_GO_VERSION = re.compile(r"v[0-9]+")


class Index(Protocol):
    """What `resolve` knows about the other files of the repository; `graph_build` backs it with the store."""

    def providers(self, key: str) -> Sequence[str]:
        """The paths that provide `key`, sorted."""
        ...

    def facts(self, path: str) -> Facts | None:
        """The stored facts of `path`, or None when it is listed and not parsed."""
        ...


@dataclass(frozen=True)
class _Cand:
    """One file an import may mean: the keys that name it, what is looked up in it and what a ref's head consumes."""

    keys: tuple[str, ...]  # in priority order; the first key with a provider decides
    name: str  # "" = the module itself; else a name looked up in the file
    consumed: tuple[str, ...]  # the leading parts of a ref that this binding takes; () binds nothing


@dataclass(frozen=True)
class _Plan:
    cands: tuple[_Cand, ...]  # most specific first
    first_only: bool  # only the first candidate with a provider counts (a from-import's submodule or its package)


# --- keys ---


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


def _plain(part: str) -> bool:
    return part.isascii() and part.isidentifier()


def _python_keys(path: str) -> set[str]:
    """`py:` keys: every dotted suffix of the file's module path that names importable segments only."""
    *directories, name = path.split("/")
    if not name.endswith(".py"):
        return set()
    stem = name[:-3]
    parts = directories if stem == "__init__" else [*directories, stem]
    keys: set[str] = set()
    for start in range(len(parts) - 1, -1, -1):
        if not _plain(parts[start]):
            break
        keys.add("py:" + ".".join(parts[start:]))
    return keys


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


def route_key(route: Route) -> str:
    """The key a route is found by: `http:<METHOD>:<template>`, `grpc:<path>` for an RPC, `screen:<path>` for a screen."""
    if route.kind == "screen":
        return f"screen:{route.path}"
    return f"http:{route.method}:{route.path}" if route.kind == "http" else f"grpc:{route.path}"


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


def _http_calls(facts: Facts) -> list[tuple[str, str, str]]:
    """`(key, method, template)` of each distinct call of `facts` whose `call:` key passes `split_key`, sorted."""
    out = set()
    for call in facts.calls:
        key = f"{CALL}{call.method}:{call.path}"
        pair = split_key(key, CALL)
        if pair is not None:
            out.add((key, *pair))
    return sorted(out)


def provided(path: str, facts: Facts | None) -> frozenset[str]:
    """The keys other files may resolve to: its path, its module or package names, and its route keys (an HTTP route's
    `http:` key and an `httpseg:` key for each of its literal segments, from code or a contract file)."""
    keys = {f"path:{path}"}
    if facts is None:
        return frozenset(keys)
    if facts.lang == "python":
        keys |= _python_keys(path)
    if facts.lang == "manifest" and facts.package:
        keys.add(_package_key(facts.ecosystem, facts.package))
    for key, _, template in _http_routes(facts):
        keys.add(key)
        keys.update(seg_keys(template))
    if facts.lang == "proto":
        keys |= protofile_keys(path)
        if facts.package:  # a package-less file has routes but no key a link could use
            keys.add(f"proto:{facts.package}")
            keys.update(route_key(r) for r in facts.routes if r.kind == "rpc")
    if facts.lang in NAMESPACE_LANGS:
        keys.add(_ns_key(facts.lang, facts.package))
        keys.update(_type_key(facts.lang, facts.package, d.name) for d in facts.defs if d.kind == "class")
    if facts.lang == "go" and not _go_test(path):
        directories = _directories(path)
        keys.update(_godir_key(directories[k:]) for k in range(len(directories) or 1))  # a root file: `godir:`
        here = "/".join(directories)
        keys.update(_go_def_key(here, d.name) for d in facts.defs if d.name and "." not in d.name)
    return frozenset(keys)


# --- Go ---


def _go_test(path: str) -> bool:
    return path.endswith("_test.go")


def _godir_key(parts: Sequence[str]) -> str:
    return "godir:" + "/".join(parts)


def _go_def_key(directory: str, name: str) -> str:
    return f"def:go:{directory}:{name}"


def _go_segments(module: str) -> list[str] | None:
    """The segments of a Go import path, or None when it has an empty, `.` or `..` segment or more than
    `MAX_GO_SEGMENTS` segments (it names no directory)."""
    parts = module.split("/")
    if len(parts) > MAX_GO_SEGMENTS or any(part in ("", ".", "..") for part in parts):
        return None
    return parts


def go_binding(imp: Import) -> str:
    """The name a Go import binds as a qualifier: its alias, else its path's last plain segment (`/vN` dropped), or ""."""
    if imp.name == "*" or imp.alias == "_":
        return ""
    if imp.alias:
        return imp.alias
    parts = imp.module.split("/")
    if len(parts) > 1 and _GO_VERSION.fullmatch(parts[-1]):
        parts.pop()
    return parts[-1] if _GO_PLAIN.fullmatch(parts[-1]) else ""


def go_target(path: str, imp: Import, index: Index) -> str | None:
    """The directory a Go import names: below the `go.mod` whose module is the longest prefix of the import path.

    `""` is the repository root. None when no prefix is a module of this repository (the standard library, another
    module), when two `go.mod` files are equally near, or when the rest would climb past the root.
    """
    parts = _go_segments(imp.module)
    if parts is None:
        return None
    for k in range(len(parts), 0, -1):
        matched, gomod = _provider(path, (_package_key("go", "/".join(parts[:k])),), index)
        if not matched:
            continue
        if gomod is None:
            return None
        target = _normalise([*_directories(gomod), *parts[k:]])
        return None if target is None else "/".join(target)
    return None


def _go_wanted(path: str, facts: Facts) -> set[str]:
    keys = {_godir_key(_directories(path)), "godir:"}
    for imp in facts.imports:
        parts = _go_segments(imp.module)
        if parts is None or imp.alias == "_":
            continue
        keys.update(_package_key("go", "/".join(parts[:k])) for k in range(1, len(parts) + 1))
        keys.update(_godir_key(parts[k:]) for k in range(len(parts)))
    return keys


def _ns_key(lang: str, namespace: str) -> str:
    return f"ns:{lang}:{namespace}"


def _type_key(lang: str, namespace: str, name: str) -> str:
    return f"type:{lang}:{namespace}.{name}" if namespace else f"type:{lang}:{name}"


def _own_namespaces(lang: str, package: str) -> list[str]:
    """The namespaces a reference may live in implicitly, nearest first: the package (C#: and each enclosing one)."""
    if lang != "csharp" or not package:
        return [package]
    parts = package.split(".")
    return [".".join(parts[:k]) for k in range(len(parts), 0, -1)]


def _namespace_wanted(facts: Facts) -> set[str]:
    lang = facts.lang
    keys = {_ns_key(lang, ns) for ns in _own_namespaces(lang, facts.package)}
    for imp in facts.imports:
        if not imp.module:
            continue
        if imp.level:
            keys.add(f"type:{lang}:{imp.module}")
        elif imp.name in ("", "*"):
            keys.add(_ns_key(lang, imp.module))
            if lang == "java":  # `import a.b.Outer.*;` takes Outer's nested types, which Outer's file provides
                keys.add(f"type:{lang}:{imp.module}")
        else:
            keys.add(_type_key(lang, imp.module, imp.name))
    return keys


def _package_key(ecosystem: str, name: str) -> str:
    return f"pkg:{ecosystem}/{name}"


def _path_keys(parts: Sequence[str]) -> tuple[str, ...]:
    """The keys of the Python module or package at the directory path `parts`: its `__init__.py`, then its `.py`."""
    joined = "/".join(parts)
    if not parts:
        return ("path:__init__.py",)
    return (f"path:{joined}/__init__.py", f"path:{joined}.py")


def _binding(alias: str) -> tuple[str, ...]:
    return (alias,) if alias else ()


def _python_plan(path: str, imp: Import) -> _Plan | None:
    named = imp.name not in ("", "*")
    if imp.level == 0:
        if named:
            return _Plan(
                (
                    _Cand((f"py:{imp.module}.{imp.name}",), "", _binding(imp.alias)),
                    _Cand((f"py:{imp.module}",), imp.name, _binding(imp.alias)),
                ),
                True,
            )
        parts = imp.module.split(".")
        if imp.alias and imp.name == "" and len(parts) > 1 and imp.alias == parts[0]:  # `import a.b.c` binds `a`
            ladder = tuple(_Cand((f"py:{'.'.join(parts[:k])}",), "", tuple(parts[:k])) for k in range(len(parts), 0, -1))
            return _Plan(ladder, False)
        return _Plan((_Cand((f"py:{imp.module}",), "", _binding(imp.alias)),), True)
    directories = _directories(path)
    up = imp.level - 1
    if up > len(directories):
        return None
    base = directories[: len(directories) - up]
    parts = imp.module.split(".") if imp.module else []
    if not all(_plain(part) for part in parts):
        return None
    module_keys = _path_keys([*base, *parts]) if parts else ("path:" + "/".join([*base, "__init__.py"]),)
    if named and _plain(imp.name):
        return _Plan(
            (
                _Cand(_path_keys([*base, *parts, imp.name]), "", _binding(imp.alias)),
                _Cand(module_keys, imp.name, _binding(imp.alias)),
            ),
            True,
        )
    return _Plan((_Cand(module_keys, imp.name if named else "", _binding(imp.alias)),), True)


def _script_plan(path: str, imp: Import) -> _Plan | None:
    segments = imp.module.split("/")
    if segments[0] not in (".", ".."):
        return None  # a bare specifier is a package, not a file of this repository
    target = _normalise([*_directories(path), *segments])
    if target is None:
        return None
    joined = "/".join(target)
    forms = [joined + suffix for suffix in _JS_SUFFIXES] if joined else [suffix.lstrip("/") for suffix in _JS_SUFFIXES[7:]]
    if joined.endswith(".js") and len(joined) > 3:
        forms += [joined[:-3] + ".ts", joined[:-3] + ".tsx"]
    keys = tuple(dict.fromkeys(f"path:{form}" for form in forms))
    if not imp.alias or imp.name == "default":
        return _Plan((_Cand(keys, "", ()),), True)
    name = "" if imp.name in ("", "*") else imp.name
    return _Plan((_Cand(keys, name, (imp.alias,)),), True)


def npm_package(specifier: str) -> str | None:
    """The npm package a bare JavaScript specifier names (`@scope/name` or the first segment), else None; never raises."""
    segments = specifier.split("/")
    head = segments[0]
    if head in ("", ".", "..") or specifier.startswith("node:"):
        return None
    if head.startswith("@"):
        if len(head) < 2 or len(segments) < 2 or segments[1] in ("", ".", ".."):
            return None
        head = f"{head}/{segments[1]}"
    return module(head)


def _plan(path: str, lang: str, imp: Import) -> _Plan | None:
    if lang == "python":
        return _python_plan(path, imp)
    if lang in JS_LANGS:
        return _script_plan(path, imp)
    if lang == "proto":
        return _Plan((_Cand((f"protofile:{imp.module}",), "", ()),), True)
    return None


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
    if facts.lang == "go":
        keys |= _go_wanted(path, facts)
    if facts.lang == "proto":
        for name in dict.fromkeys(ref.name for ref in facts.refs):  # once a type name, however often it is written
            keys.update(f"proto:{c}" for c in proto_candidates(name, facts.package))
    for key, _, template in _http_calls(facts):
        keys.add(key)
        keys.update(seg_keys(template, last=SEGMENT_LOOKUPS))
    return frozenset(keys)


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

    def facts(self, path: str) -> Facts | None:
        return self.index.facts(path)

    def others(self, key: str, path: str) -> bool:
        """Whether a file other than `path` provides `key`."""
        return any(p != path for p in self.providers(key))


# --- nodes ---


def _kind_of(path: str, lang: str | None = None) -> str:
    return "doc" if (lang or language(path)) == "markdown" else "file"


def _basename(path: str) -> str:
    return path.rpartition("/")[2]


def file_node(repo_id: str, path: str, lang: str | None) -> Node:
    """The node of a path that is listed and not parsed: a `doc` for Markdown, else a `file`; line 1, end 1, no text."""
    kind = _kind_of(path, lang)
    return Node(node_id(repo_id, kind, path), kind, _basename(path), path, 1, 1, "human" if kind == "doc" else "code", "", "")


def _defs_by_name(defs: Sequence[Def]) -> dict[str, Def]:
    out: dict[str, Def] = {}
    for d in sorted(defs, key=lambda d: d.line):
        out.setdefault(d.name, d)
    return out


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
    return nodes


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


def _reference_target(
    ref_name: str, path: str, own: dict[str, Def], bound: dict[str, list[tuple[_Cand, str]]], index: Index, cache: dict[str, dict[str, Def]]
) -> tuple[str, str] | None:
    parts = ref_name.split(".")
    options = bound.get(parts[0])
    if options is None:
        for k in range(len(parts), 0, -1):
            name = ".".join(parts[:k])
            if name in own:
                return path, name
        return None
    for cand, file in options:
        if parts[: len(cand.consumed)] != list(cand.consumed):
            continue
        rest = parts[len(cand.consumed) :]
        found = _hit(_lookup(index, cache, file), cand.name, rest, 0 if cand.name else 1)
        if found is not None:
            return file, found
    return None


def _declaring(lang: str, namespace: str, name: str, path: str, index: Index) -> list[str]:
    """The files other than `path` that provide `type:<lang>:<namespace>.<name>`, sorted, however many."""
    return sorted({p for p in index.providers(_type_key(lang, namespace, name)) if p != path})


def namespace_targets(lang: str, namespace: str, name: str, path: str, index: Index) -> list[str]:
    """The files other than `path` that provide `type:<lang>:<namespace>.<name>`, sorted; [] past `MAX_SAME_NAME`."""
    found = _declaring(lang, namespace, name, path, index)
    return found if len(found) <= MAX_SAME_NAME else []


class _Types:
    """The definitions of the files a type key names, looked up by the type's full dotted name."""

    def __init__(self, index: Index) -> None:
        self.index = index
        self.cache: dict[str, tuple[str, dict[str, Def]]] = {}

    def member(self, file: str, full: str, rest: Sequence[str], least: int) -> str | None:
        """The longest `<type>.rest[:j]` (`j >= least`) `file` defines, `<type>` being `full` less the file's package."""
        if file not in self.cache:
            found = self.index.facts(file)
            self.cache[file] = (found.package, _defs_by_name(found.defs)) if found is not None else ("", {})
        package, defs = self.cache[file]
        if package and not full.startswith(package + "."):
            return None
        return _hit(defs, full[len(package) + 1 :] if package else full, rest, least)


def _join(namespace: str, name: str) -> str:
    return f"{namespace}.{name}" if namespace else name


@dataclass(frozen=True)
class _Named:
    """A type one import names: its full dotted name, the files that declare it, and the member a static import binds."""

    full: str
    files: tuple[str, ...]
    member: tuple[str, ...]  # (m,) for a named static import, () for a type


def _namespace_reach(
    path: str, facts: Facts, own: dict[str, Def], index: Index
) -> tuple[list[str], list[tuple[Ref, str, str]]]:
    """For a Java or C# file: the files its explicit imports name, and each reference's `(ref, file, name)` reached.

    A reference reached through a namespace import also puts its file in the first list, so it gets an `imports` edge;
    one reached through the own namespace does not.

    Only the namespaces some other file declares are looked in (one lookup each, before the references), so an import
    of a namespace the repository does not declare costs nothing per reference. The first own (C#: or enclosing)
    namespace that declares the head decides, even past `MAX_SAME_NAME` (then no edge). The references stop, keeping
    what they reached, once they have made `MAX_LOOKUPS` distinct lookups.
    """
    lang = facts.lang
    index = _Lookups(index)
    types = _Types(index)
    imported: list[str] = []
    bound: dict[str, list[_Named]] = {}
    stars: list[str] = []  # the namespace imports some other file declares, each once
    seen: set[str] = set()
    statics: list[_Named] = []
    for imp in facts.imports:
        if not imp.module:
            continue
        if imp.level == 0 and imp.name in ("", "*"):
            if imp.module not in seen and (index.others(_ns_key(lang, imp.module), path)
                                           or lang == "java" and index.others(f"type:{lang}:{imp.module}", path)):
                stars.append(imp.module)  # a Java `*` may also take the nested types of a type
            seen.add(imp.module)
            continue
        if imp.level == 0:
            named = _Named(_join(imp.module, imp.name), tuple(namespace_targets(lang, imp.module, imp.name, path, index)), ())
        else:
            namespace, _, name = imp.module.rpartition(".")
            member = () if imp.name in ("", "*") else (imp.name,)
            named = _Named(imp.module, tuple(namespace_targets(lang, namespace, name, path, index)), member)
        imported.extend(named.files)
        if imp.level and not named.member:
            if named.files:
                statics.append(named)
        elif imp.alias:
            bound.setdefault(imp.alias, []).append(named)

    def through(named: Sequence[_Named], rest: Sequence[str]) -> list[tuple[str, str]]:
        hits = ((file, types.member(file, n.full, [*n.member, *rest], len(n.member))) for n in named for file in n.files)
        return [(file, name) for file, name in hits if name is not None]

    mine = [ns for ns in _own_namespaces(lang, facts.package) if index.others(_ns_key(lang, ns), path)]
    reached: list[tuple[Ref, str, str]] = []
    index.charged = True
    try:
        for ref in facts.refs:
            parts = ref.name.split(".")
            local = next((".".join(parts[:k]) for k in range(len(parts), 0, -1) if ".".join(parts[:k]) in own), None)
            if local is not None:
                reached.append((ref, path, local))
                continue
            head, rest = parts[0], parts[1:]
            if head in bound:
                reached.extend((ref, file, name) for file, name in through(bound[head], rest))
                continue
            declared: list[str] = []
            for namespace in mine:
                declared = _declaring(lang, namespace, head, path, index)
                if declared:  # the nearest own namespace that declares the head decides, even past the cap
                    if len(declared) <= MAX_SAME_NAME:
                        reached.extend((ref, file, name) for file, name in through([_Named(_join(namespace, head), tuple(declared), ())], rest))
                    break
            if declared:
                continue
            named = []
            for module in stars:
                found = _declaring(lang, module, head, path, index)
                if len(found) > MAX_SAME_NAME:
                    break
                named.append(_Named(_join(module, head), tuple(found), ()))
            else:
                hits = through(named, rest) + through([_Named(n.full, n.files, (head,)) for n in statics], rest)
                if len({file for file, _ in hits}) > MAX_SAME_NAME:
                    continue
                for file, name in hits:
                    imported.append(file)
                    reached.append((ref, file, name))
    except _Spent:
        pass  # the references so far keep their edges; the rest of this file's are not resolved
    return imported, reached


def _go_reach(path: str, facts: Facts, own: dict[str, Def], index: Index) -> tuple[list[str], list[tuple[Ref, str, str]]]:
    """For a Go file: the files its imports name (only those a reference reached), and each `(ref, file, name)` reached.

    A reference reached through an import puts its file in the first list; one reached in the own directory does not.
    A head that more than `MAX_SAME_NAME` imports bind gives no edge and is not looked up. The references stop, keeping
    what they reached, once they have made `MAX_LOOKUPS` distinct lookups.
    """
    index = _Lookups(index)
    here = "/".join(_directories(path))
    cache: dict[str, dict[str, Def]] = {}
    bound: dict[str, list[str | None]] = {}
    dots: list[str] = []
    for imp in facts.imports:
        if imp.alias == "_":
            continue
        target = go_target(path, imp, index)
        if imp.name == "*":
            if target is not None:
                dots.append(target)
            continue
        name = go_binding(imp)
        if name:
            bound.setdefault(name, []).append(target)

    def defining(directory: str, name: str) -> list[str]:
        return sorted({p for p in index.providers(_go_def_key(directory, name)) if p != path and not _go_test(p)})

    def through(files: Sequence[str], rest: Sequence[str]) -> list[tuple[str, str]]:
        hits = ((file, _hit(_lookup(index, cache, file), "", rest, 1)) for file in files)
        return [(file, name) for file, name in hits if name is not None]

    imported: list[str] = []
    reached: list[tuple[Ref, str, str]] = []
    index.charged = True
    try:
        for ref in facts.refs:
            parts = ref.name.split(".")
            local = next((".".join(parts[:k]) for k in range(len(parts), 0, -1) if ".".join(parts[:k]) in own), None)
            if local is not None:
                reached.append((ref, path, local))
                continue
            head = parts[0]
            mine = defining(here, head)
            if mine:  # the own directory decides, even past the cap
                if len(mine) <= MAX_SAME_NAME:
                    reached.extend((ref, file, name) for file, name in through(mine, parts))
                continue
            if head in bound:
                if len(parts) < 2 or len(bound[head]) > MAX_SAME_NAME:
                    continue
                targets = sorted({target for target in bound[head] if target is not None})
                files = sorted({f for target in targets for f in defining(target, parts[1])})
                rest = parts[1:]
            else:
                files = sorted({f for target in dots for f in defining(target, head)})
                rest = parts
            if len(files) > MAX_SAME_NAME:
                continue
            for file, name in through(files, rest):
                imported.append(file)
                reached.append((ref, file, name))
    except _Spent:
        pass  # the references so far keep their edges; the rest of this file's are not resolved
    return imported, reached


def _last(template: str) -> str:
    """The bucket of a template's last segment: `:` for a parameter, else the segment lower-cased."""
    last = template.rpartition("/")[2]
    return last if last == ":" else last.lower()


def _route_table(facts: Facts | None) -> dict[str, list[tuple[str, str, str]]]:
    """A file's checked HTTP routes `(key, method, template)` by the bucket of their last segment (`_last`)."""
    table: dict[str, list[tuple[str, str, str]]] = {}
    for route in _http_routes(facts) if facts is not None else ():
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
                    spend(len(other.routes) if other is not None else 0)  # each route read into the table, once a file
                    tables[file] = _route_table(other)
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


def resolve(repo_id: str, path: str, facts: Facts, index: Index, *,
            coarse: bool = False) -> tuple[list[Node], list[Edge]]:
    """The nodes and edges `facts` (the facts of `path`) make, looking other files up in `index`; both sorted.

    Every edge has `origin == path`. A node id appears once and an edge is kept once per `(src, dst, kind)`. With
    `coarse` (the facts came from the coarse extractor, by line pattern) every edge is `heuristic`.
    """
    own = _defs_by_name(facts.defs)
    nodes = {n.id: n for n in reversed(_own_nodes(repo_id, path, facts, own))}
    me = node_id(repo_id, _kind_of(path, facts.lang), path)
    edges: dict[tuple[str, str, str], Edge] = {}

    def add(src: str, dst: str, kind: str, confidence: str) -> None:
        if src != dst:
            edges.setdefault((src, dst, kind), Edge(src, dst, kind, "heuristic" if coarse else confidence, path))

    def target(file: str) -> str:
        return node_id(repo_id, _kind_of(file), file)

    for d in own.values():
        add(me, node_id(repo_id, "symbol", path, d.name), "contains", "exact")
    for section, name in zip(facts.sections, _section_names(facts)):
        add(me, node_id(repo_id, section.kind, path, name), "contains", "exact")
    for route in facts.routes:
        add(me, node_id(repo_id, "route", path, route_key(route)), "contains", "exact")
    gradle = _basename(path).startswith("build.gradle")  # Gradle is code matched by line: every edge from it is a guess
    if facts.lang == "manifest":
        owner = node_id(repo_id, "package", path, facts.package) if facts.package else me
        for dep in facts.deps:
            add(owner, node_id(repo_id, "needs", path, _package_key(facts.ecosystem, dep.name)), "depends_on",
                "heuristic" if gradle else "exact")
    for link in facts.links if facts.lang == "markdown" else ():
        key = _link_key(path, link.target)
        matched, file = _provider(path, (key,), index) if key else (False, None)
        if matched and file is not None:
            add(me, target(file), "mentions", "exact")
    if facts.lang == "manifest" and facts.links:
        owner = node_id(repo_id, "package", path, facts.package) if facts.package else me
        confidence = "heuristic" if gradle else "exact"
        for link in facts.links:
            key = _link_key(path, link.target)
            matched, file = _provider(path, (key,), index) if key else (False, None)
            if matched and file is not None:
                add(owner, target(file), "depends_on", confidence)
    for file, key in _call_targets(path, facts, index) if facts.calls and not coarse else ():  # every language, Go too
        add(me, node_id(repo_id, "route", file, key), "references", "heuristic")

    def scope(ref: Ref) -> str:
        return node_id(repo_id, "symbol", path, ref.scope) if ref.scope in own else me

    if facts.lang in (*NAMESPACE_LANGS, "go"):
        reach = _go_reach if facts.lang == "go" else _namespace_reach
        imported, reached = reach(path, facts, own, index)
        for file in imported:
            add(me, target(file), "imports", "exact")
        for ref, file, name in reached:
            add(scope(ref), node_id(repo_id, "symbol", file, name), "references", "heuristic")
        if is_test(path):
            for file in dict.fromkeys([*imported, *(file for _, file, _ in reached)]):
                if file != path and not is_test(file):
                    add(me, target(file), "tests", "heuristic")
        return sorted(nodes.values(), key=lambda n: n.id), sorted(edges.values(), key=lambda e: (e.src, e.dst, e.kind))

    cache: dict[str, dict[str, Def]] = {}
    bound: dict[str, list[tuple[_Cand, str]]] = {}
    imported: list[str] = []
    for imp in facts.imports:
        plan = _plan(path, facts.lang, imp)
        if plan is None:
            continue
        chosen: list[tuple[_Cand, str]] = []
        for cand in plan.cands:
            matched, file = _provider(path, cand.keys, index)
            if matched and file is None:
                break  # an ambiguous provider is no edge, and no weaker reading either
            if file is not None:
                chosen.append((cand, file))
                if plan.first_only:
                    break
        if not chosen:
            continue
        imported.append(chosen[0][1])
        add(me, target(chosen[0][1]), "imports", "exact")
        for cand, file in chosen:
            if cand.consumed:
                bound.setdefault(cand.consumed[0], []).append((cand, file))
    if is_test(path):
        for file in imported:
            if not is_test(file):
                add(me, target(file), "tests", "heuristic")

    for ref in facts.refs if facts.lang != "proto" else ():  # a proto type is answered by a link, never by a file here
        found = _reference_target(ref.name, path, own, bound, index, cache)
        if found is None:
            continue
        file, name = found
        add(scope(ref), node_id(repo_id, "symbol", file, name), "references", "heuristic")

    return sorted(nodes.values(), key=lambda n: n.id), sorted(edges.values(), key=lambda e: (e.src, e.dst, e.kind))
