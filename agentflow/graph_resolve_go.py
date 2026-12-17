"""Go resolution for the knowledge graph: import paths and bindings, directory keys and the reference lookups.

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
"""
from __future__ import annotations

import re
from collections.abc import Sequence

from agentflow.graph_model import Def, Facts, Import, Ref
from agentflow.graph_resolve_core import (MAX_SAME_NAME, Index, _directories, _hit, _Lookups, _lookup, _normalise, _package_key,
                                          _provider, _Spent)

MAX_GO_SEGMENTS = 32  # a Go import path with more segments names no directory and wants no key
_GO_PLAIN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_GO_VERSION = re.compile(r"v[0-9]+")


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
