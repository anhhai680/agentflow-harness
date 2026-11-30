"""The cross-repository linker: one repository's offer, another's ask, and the rows that join them.

Pure: the offer and the ask go in as values, rows come out. It reads no file, no store and no clock, and imports only
`graph_model`. For a provider P and a consumer C (C is not P) the join is, in order:

1. Package rows: each need of C whose key P offers as a package (grain `package`, C's manifest, P's manifest).
2. Package rows for the files of C that want a `pkg:npm/` or `pkg:go/` key P offers (the package is the module), one
   row per want, at the import's line.
3. Module rows (`py:`, `ns:`, `type:` keys): a want of C that P's package offers, only when step 1 made a package row
   for that package (a module with no package dependency behind it never links), and only when exactly one of P's files
   offers the key. A key C provides itself is not in the ask, so it gives no row.
4. Proto rows (grain `proto`): a `protofile:` or `proto:` want of C that P provides, one row per providing file of P
   (at most `PROTO_FILES_PER_KEY` a key; the pair's note counts the rest), needing no package dependency. Its gate is
   the qualification, applied where the keys are read (`graph_store._proto_key`: 2 segments or more), not here. A
   `proto:` row is dropped when a `protofile:` row joins the same two files. Rows are `exact`.

A row is `heuristic` when the consumer's want or the provider's module was read coarsely, else `exact`. Rows are
sorted by consumer path, line, key and provider path, then cut to the cap; the pair's note counts what was cut.
Every value is data: nothing here is free text of a repository.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from agentflow.graph_model import Facts, Import, proto_candidates

ROWS_PER_PAIR = 5000
PROTO_PREFIXES = ("proto:", "protofile:")
PROTO_FILES_PER_KEY = 20  # most provider files one proto key joins; the pair's note counts the rest
MODULE_ECOSYSTEMS = {
    "py:": "pypi",
    "ns:java:": "maven",
    "type:java:": "maven",
    "ns:csharp:": "nuget",
    "type:csharp:": "nuget",
}
FILE_ECOSYSTEMS = ("npm", "go")  # the package is the module: a file's import of it is a package row
SAFE = re.compile(r"[A-Za-z0-9_@./:#+-]{1,300}")  # context_pack.SAFE_ID, copied so the store need not import it


@dataclass(frozen=True)
class Package:
    key: str  # pkg:<ecosystem>/<name>
    path: str  # the manifest that declares it


@dataclass(frozen=True)
class Module:
    key: str  # py:, ns: or type: key
    path: str  # the file that provides it
    package: str  # the key of the package the file belongs to
    coarse: bool


@dataclass(frozen=True)
class Want:
    key: str
    path: str
    line: int  # a manifest's need is line 1
    coarse: bool


@dataclass(frozen=True)
class Proto:
    key: str  # protofile:<suffix of the path> or proto:<package>
    path: str  # the file that provides it


@dataclass(frozen=True)
class Offer:
    repo: str
    packages: tuple[Package, ...]
    modules: tuple[Module, ...]
    protos: tuple[Proto, ...] = ()


@dataclass(frozen=True)
class Ask:
    repo: str
    needs: tuple[Want, ...]
    wants: tuple[Want, ...]


@dataclass(frozen=True)
class Row:
    provider: str
    provider_path: str
    package_path: str
    key: str
    grain: str  # package | module | proto
    consumer: str
    consumer_path: str
    line: int
    confidence: str  # exact | heuristic


def _ecosystem_of_package(key: str) -> str:
    head, _, _ = key.partition("/")
    return head[4:] if head.startswith("pkg:") else ""


def _module_ecosystem(key: str) -> str:
    for prefix, ecosystem in MODULE_ECOSYSTEMS.items():
        if key.startswith(prefix):
            return ecosystem
    return ""


def _confidence(*coarse: bool) -> str:
    return "heuristic" if any(coarse) else "exact"


def _folder(path: str) -> str:
    return path.rpartition("/")[0]


def _holds(folder: str, path: str) -> bool:
    return not folder or path.startswith(folder + "/")


def link(offer: Offer, ask: Ask, cap: int = ROWS_PER_PAIR) -> tuple[tuple[Row, ...], str]:
    """The rows that join the offer to the ask, sorted and cut to `cap`, and the pair's note; never links a repository to itself."""
    if offer.repo == ask.repo:
        return (), ""
    packages: dict[str, str] = {}  # the key to the manifest of lowest path, when several declare it
    for package in offer.packages:
        if package.key not in packages or package.path < packages[package.key]:
            packages[package.key] = package.path
    needed = {need.key for need in ask.needs}
    rows: set[Row] = set()

    def add(provider_path: str, package_path: str, want: Want, grain: str, *coarse: bool) -> None:
        rows.add(Row(offer.repo, provider_path, package_path, want.key, grain, ask.repo, want.path, want.line,
                     _confidence(want.coarse, *coarse)))

    for need in ask.needs:
        if need.key in packages:
            add(packages[need.key], packages[need.key], need, "package")
    for want in ask.wants:
        ecosystem = _ecosystem_of_package(want.key)
        if ecosystem in FILE_ECOSYSTEMS and want.key in packages:
            add(packages[want.key], packages[want.key], want, "package")
    offered: dict[str, dict[str, Module]] = {}  # each key's files, grouped once (the last module of a path wins)
    for module in offer.modules:
        offered.setdefault(module.key, {})[module.path] = module
    for want in ask.wants:
        ecosystem = _module_ecosystem(want.key)
        files = offered.get(want.key, {})
        if not ecosystem or len(files) != 1:
            continue
        module = next(iter(files.values()))
        if (module.package in packages and module.package in needed
                and _ecosystem_of_package(module.package) == ecosystem):
            add(module.path, packages[module.package], want, "module", module.coarse)
    grouped: dict[str, set[str]] = {}
    for proto in offer.protos:
        grouped.setdefault(proto.key, set()).add(proto.path)
    protos = {key: sorted(paths) for key, paths in grouped.items()}  # each proto key's files, by path, grouped once
    proto_rows: set[Row] = set()
    past: set[str] = set()  # the keys that have more provider files than the cap
    for want in ask.wants:
        if not want.key.startswith(PROTO_PREFIXES) or want.key not in protos:
            continue
        files = protos[want.key]
        if len(files) > PROTO_FILES_PER_KEY:
            past.add(want.key)
        for path in files[:PROTO_FILES_PER_KEY]:
            proto_rows.add(Row(offer.repo, path, path, want.key, "proto", ask.repo, want.path, want.line, "exact"))
    joined = {(r.consumer_path, r.provider_path) for r in proto_rows if r.key.startswith("protofile:")}
    rows.update(r for r in proto_rows if r.key.startswith("protofile:") or (r.consumer_path, r.provider_path) not in joined)
    ordered = sorted(rows, key=lambda r: (r.consumer_path, r.line, r.key, r.provider_path, r.grain))
    cut = max(len(ordered) - cap, 0)
    notes = [f"{cut} rows past the cap of {cap}"] if cut else []
    cut_files = sum(len(protos[key]) - PROTO_FILES_PER_KEY for key in past)
    if cut_files:
        notes.append(f"{cut_files} proto provider files past the cap of {PROTO_FILES_PER_KEY}")
    return tuple(ordered[:cap]), "; ".join(notes)


def package_of(path: str, packages: Sequence[Package], ecosystem: str) -> Package | None:
    """The nearest package of `ecosystem` whose manifest's folder holds `path`; None when none does or two differ."""
    return nearest_package(path, package_index(packages), ecosystem)


PackageIndex = Mapping[tuple[str, str], Sequence[Package]]


def package_index(packages: Sequence[Package]) -> dict[tuple[str, str], list[Package]]:
    """The packages by `(ecosystem, the folder of their manifest)`, for `nearest_package`."""
    index: dict[tuple[str, str], list[Package]] = {}
    for package in packages:
        index.setdefault((_ecosystem_of_package(package.key), _folder(package.path)), []).append(package)
    return index


def nearest_package(path: str, index: PackageIndex, ecosystem: str) -> Package | None:
    """`package_of` over `package_index(packages)`: the folders that hold `path` are its ancestors, so it walks them
    from the deepest and stops at the first that has a manifest of `ecosystem` (cost: the path's depth). Two keys
    there give None; one key in several manifests there gives the lowest path."""
    folder = path
    while True:
        folder = _folder(folder)
        found = index.get((ecosystem, folder))
        if found:
            if len({package.key for package in found}) > 1:
                return None
            return min(found, key=lambda package: package.path)
        if not folder:
            return None


def _names(imp: Import, key: str) -> bool:
    """Whether one import is one the key was made from (the resolver's wanted keys, read backwards)."""
    module, name = imp.module, imp.name
    if key.startswith("py:"):
        dotted = key[3:]
        if imp.level:
            return False
        if module == dotted or (name not in ("", "*") and f"{module}.{name}" == dotted):
            return True
        return name == "" and module.startswith(dotted + ".")  # `import a.b.c` also wants `a.b` and `a`
    if key.startswith("pkg:"):
        package = key.partition("/")[2]
        return bool(package) and (module == package or module.startswith(package + "/"))
    if key.startswith("protofile:"):
        return module == key[len("protofile:"):]
    if key.startswith(("ns:", "type:")):
        kind, _, rest = key.partition(":")
        _, _, dotted = rest.partition(":")
        if kind == "ns":
            return not imp.level and name in ("", "*") and module == dotted
        if imp.level:
            return module == dotted
        joined = f"{module}.{name}" if module else name
        return (name not in ("", "*") and joined == dotted) or (name == "*" and module == dotted)
    return False


def import_line(facts: Facts, key: str) -> int:
    """The lowest line of an import that names the key (for `proto:`, of a type reference that may live in the package), else 1."""
    if key.startswith("proto:"):
        package = key[len("proto:"):]
        refs = [ref.line for ref in facts.refs if ref.line >= 1 and package in proto_candidates(ref.name, facts.package)]
        return min(refs) if refs else 1
    lines = [imp.line for imp in facts.imports if imp.line >= 1 and _names(imp, key)]
    return min(lines) if lines else 1


def matching(rows: Sequence[Row], paths: Collection[str]) -> list[Row]:
    """The rows a changed path touches: a module or proto row's own file, or a package row whose manifest's folder holds it."""
    found = []
    for row in rows:
        if row.grain in ("module", "proto"):
            hit = row.provider_path in paths
        else:
            folder = _folder(row.package_path)
            hit = row.package_path in paths or any(_holds(folder, path) for path in paths)
        if hit:
            found.append(row)
    return found


def safe_path(value: object) -> bool:
    """A repository-relative path of the safe character set: no empty, `.` or `..` segment and no leading `/`."""
    if not isinstance(value, str) or not SAFE.fullmatch(value):
        return False
    return all(part not in ("", ".", "..") for part in value.split("/"))
