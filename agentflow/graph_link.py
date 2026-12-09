"""The cross-repository linker: one repository's offer, another's ask, and the rows that join them.

Pure: the offer and the ask go in as values, rows come out. It reads no file, no store and no clock, and imports only
`graph_model` and `graph_http`. For a provider P and a consumer C (C is not P) the join is, in order:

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
5. HTTP rows (grain `http`), only when `link` is given `declared=True` (the user's `workspace.calls` declares C -> P):
   each `call:` want of C reaches the `http:` routes of P that `graph_http.match` accepts with at least `CROSS_LITERALS`
   equal literal positions (a provider's route key tells it the call's matched suffix, so one shared word is not
   enough), one row a route, at the call's line, with P's own route key and P's file as both paths. Rows are always
   `heuristic`. See `_HttpJoins`.
6. gRPC rows (grain `grpc`), only with `declared`: a `grpcsvc:<[pkg.]S/M>` want of C reaches each `grpc:` route of P
   with the same service and method (the method's first letter folded, the generated Node client lowercases it) and,
   when the want names a package, the same package; at most `ROUTES_PER_CALL` routes a want. The row carries P's route
   key and file; it is `exact` only when the want names a package, one route matched and neither side was read coarsely.
   See `_KeyedJoins`.
7. Message rows (grain `message`), only with `declared`: a `msgcall:<name>` want of C reaches each `msg:` route of P
   whose key is `msg:<name>`, one row for each of at most `ROUTES_PER_CALL` providing files. A `type:<Name>` name joins
   only when `<Name>` is in `shared_types` (the type names of a third member both ends take it from, which the caller
   works out from other pairs' rows). Rows are always `heuristic`.
8. Gateway rows, consumer to gateway (grain `http`), only with `declared`: each `call:` want of C reaches the `gw:`
   endpoints P offers (Envoy routes), the first endpoint of each of P's files that holds it (segment-aligned, a prefix of
   `CROSS_LITERALS` literal segments at least), at most `ROUTES_PER_CALL` files a call. The row carries the endpoint's
   `gw:` key and file, and the call's file and line.
9. Gateway rows, gateway to provider (grain `http`), only with `declared`: each endpoint C (the gateway) asks with, whose
   cluster `clusters` maps to P, reaches the `http:` routes of P that start with its rewritten prefix (`rewrite`, else
   `prefix`), at most `GATEWAY_ROUTES_PER_ENDPOINT` a endpoint. The row carries P's own route key and file, the
   endpoint's file and line, and the endpoint's `gw:` key as `via`. See `_GatewayJoins`; both steps spend `HTTP_WORK`.

A row is `heuristic` when the consumer's want or the provider's module was read coarsely, else `exact`. Rows are
sorted by consumer path, line, key and provider path, then cut to the cap; the pair's note counts what was cut. Only
the rows under the cap are built: a proto want's rows past it are counted, never made, and only the first `cap` HTTP
rows, and the first `cap` gRPC and message rows (in the same order) are made. Every key is checked again here (`graph_http.split_key` for `http:` and `call:`),
so `match` only ever sees a template of the grammar. Every value is data: nothing here is free text of a repository.
"""

from __future__ import annotations

import heapq
import re
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import groupby

from agentflow.graph_http import (
    CALL,
    CROSS_LITERALS,
    GRPC,
    HTTP,
    HTTP_CANDIDATES,
    MSG,
    ROUTES_PER_CALL,
    SEGMENT_LOOKUPS,
    equal_literals,
    literal_segments,
    match,
    split_key,
)
from agentflow.graph_model import (
    ENDPOINT_MATCHES,
    GRPC_WANT,
    MSG_WANT,
    Facts,
    Import,
    call_want,
    endpoint_prefix_ok,
    gw_key,
    proto_candidates,
    rpc_path_ok,
)

GATEWAY_ROUTES_PER_ENDPOINT = 50  # most rows one gateway endpoint gives in step 9; the pair's note counts the rest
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
HTTP_WORK = 1_000_000  # step 5's units for one pair: routes and segments indexed, bucket entries, candidates, routes scored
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
class HttpRoute:
    key: str  # http:<METHOD>:<template>
    path: str  # the file that provides it (an OpenAPI document, or code)
    coarse: bool


@dataclass(frozen=True)
class KeyedRoute:
    key: str  # grpc:<package>.<Service>/<Method> or msg:<name>
    path: str  # the file that provides it
    coarse: bool


@dataclass(frozen=True)
class GatewayEndpoint:
    path: str  # the Envoy file
    line: int
    match: str  # one of graph_model.ENDPOINT_MATCHES
    prefix: str  # a key template, never `/` alone
    rewrite: str  # "" or a key template (`/` is the root)
    cluster: str


@dataclass(frozen=True)
class Offer:
    repo: str
    packages: tuple[Package, ...]
    modules: tuple[Module, ...]
    protos: tuple[Proto, ...] = ()
    http: tuple[HttpRoute, ...] = ()
    grpc: tuple[KeyedRoute, ...] = ()
    messages: tuple[KeyedRoute, ...] = ()
    endpoints: tuple[GatewayEndpoint, ...] = ()


@dataclass(frozen=True)
class Ask:
    repo: str
    needs: tuple[Want, ...]
    wants: tuple[Want, ...]
    endpoints: tuple[GatewayEndpoint, ...] = ()


@dataclass(frozen=True)
class Row:
    provider: str
    provider_path: str
    package_path: str
    key: str
    grain: str  # package | module | proto | http | grpc | message
    consumer: str
    consumer_path: str
    line: int
    confidence: str  # exact | heuristic
    via: str = ""  # step 9's row: the `gw:` key of the gateway endpoint it goes through; "" for every other row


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


def link(offer: Offer, ask: Ask, cap: int = ROWS_PER_PAIR, *, declared: bool = False,
         shared_types: frozenset[str] = frozenset(),
         clusters: Mapping[str, str] | None = None) -> tuple[tuple[Row, ...], str]:
    """The rows that join the offer to the ask, sorted and cut to `cap`, and the pair's note; never links a repository
    to itself. Steps 5 to 9 (HTTP, gRPC, message and gateway rows) run only with `declared`: the caller's gate, a resolved
    `workspace.calls` line. `shared_types` is the simple type names the two ends take from one third member (step 7).
    `clusters` maps a gateway cluster name to the one repository id it names, `""` when it names none or several (step 9)."""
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
    past = {want.key for want in ask.wants  # the keys that have more provider files than the cap
            if want.key.startswith(PROTO_PREFIXES) and want.key in protos and len(protos[want.key]) > PROTO_FILES_PER_KEY}
    joins = _ProtoJoins(offer.repo, ask, protos)
    calls = _HttpJoins(offer, ask) if declared else None
    keyed = _KeyedJoins(offer, ask, shared_types) if declared else None
    gateway = _GatewayJoins(offer, ask, clusters or {}) if declared else None
    total = (len(rows) + joins.count + (calls.count if calls is not None else 0) + (keyed.count if keyed is not None else 0)
             + (gateway.count if gateway is not None else 0))
    # Only the first `cap` rows are built: groups (a row, or one proto want's provider files) are walked by the
    # sort key's head, and every group that shares the head of the last one taken is taken too, so the exact sort
    # below picks the same rows a sort of all of them would.
    groups = sorted([((r.consumer_path, r.line, r.key), 1, r) for r in rows] + joins.groups, key=lambda g: g[0])
    taken: list[Row] = []
    count, last = 0, None
    for head, size, what in groups:
        if count >= cap and head != last:
            break
        taken.extend([what] if isinstance(what, Row) else joins.rows(*head))
        count, last = count + size, head
    if calls is not None:  # the first `cap` HTTP rows: the first `cap` of all rows are among these and the others
        taken.extend(calls.first(cap))
    if keyed is not None:
        taken.extend(keyed.first(cap))
    if gateway is not None:
        taken.extend(gateway.first(cap))
    ordered = sorted(taken, key=_order)
    cut = max(total - cap, 0)
    notes = [f"{cut} rows past the cap of {cap}"] if cut else []
    cut_files = sum(len(protos[key]) - PROTO_FILES_PER_KEY for key in past)
    if cut_files:
        notes.append(f"{cut_files} proto provider files past the cap of {PROTO_FILES_PER_KEY}")
    if calls is not None:
        notes.extend(calls.notes())
    if gateway is not None:
        notes.extend(gateway.notes())
    return tuple(ordered[:cap]), "; ".join(notes)


def _order(row: Row) -> tuple[str, int, str, str, str, str]:
    return row.consumer_path, row.line, row.key, row.provider_path, row.grain, row.via


class _ProtoJoins:
    """Step 4 as counts: each distinct proto want `(consumer path, line, key)` with the number of rows it makes, built
    without the rows. A want's rows are its key's first `PROTO_FILES_PER_KEY` provider files, less (for a `proto:` key)
    the files a `protofile:` want of the same consumer path joins; `rows` builds one want's rows when it is taken."""

    def __init__(self, repo: str, ask: Ask, protos: Mapping[str, Sequence[str]]) -> None:
        self.repo, self.consumer, self.protos = repo, ask.repo, protos
        by_path: dict[str, dict[tuple[int, str], None]] = {}
        for want in ask.wants:
            if want.key.startswith(PROTO_PREFIXES) and want.key in protos:
                by_path.setdefault(want.path, {})[(want.line, want.key)] = None
        self.by_path = by_path
        self.last: tuple[str, set[str]] | None = None  # the consumer path `rows` read last, and its joined files
        self.groups: list[tuple[tuple[str, int, str], int, None]] = []
        self.count = 0
        for path, wants in by_path.items():
            joined = self._joined(path)
            for line, key in wants:
                size = len(self._files(key, joined))
                if size:
                    self.groups.append(((path, line, key), size, None))
                    self.count += size

    def _joined(self, path: str) -> set[str]:
        """The provider files a `protofile:` want of the consumer file `path` joins."""
        return {file for _, key in self.by_path[path] if key.startswith("protofile:")
                for file in self.protos[key][:PROTO_FILES_PER_KEY]}

    def _files(self, key: str, joined: set[str]) -> list[str]:
        files = self.protos[key][:PROTO_FILES_PER_KEY]
        return files if key.startswith("protofile:") else [file for file in files if file not in joined]

    def rows(self, path: str, line: int, key: str) -> list[Row]:
        if self.last is None or self.last[0] != path:  # taken groups come by consumer path: one set is kept
            self.last = (path, self._joined(path))
        return [Row(self.repo, file, file, key, "proto", self.consumer, path, line, "exact")
                for file in self._files(key, self.last[1])]


class _Spent(Exception):
    """Step 5 spent `HTTP_WORK` units on one pair."""


def _last(template: str) -> str:
    """The bucket of a template's last segment: `:` for a parameter, else the segment lower-cased. A route can match a
    call only when their last segments share a bucket, or either is `:` (`graph_http.match` compares them first)."""
    last = template.rpartition("/")[2]
    return last if last == ":" else last.lower()


class _HttpJoins:
    """Step 5 as counts, built only when `link` is given `declared=True`.

    The offer's checked routes are indexed once a pair: each file's routes by the bucket of their last segment, and
    each literal segment (lower-cased) to the files that hold it, in path order. Each distinct checked `call:` key of
    the ask, in key order, looks up the buckets of its last `SEGMENT_LOOKUPS` literal segments; the files found are
    ranked by how many of those segments each holds (most first), then by path, and cut to `HTTP_CANDIDATES`. Their
    routes whose last segment can equal the call's are scored with `match`, and a route that shares fewer than
    `CROSS_LITERALS` equal literal positions with the call is refused (a want whose call had one refused is counted).
    The rest are ranked by segments compared (most first), then provider path, then key, and the first
    `ROUTES_PER_CALL` are kept (a want whose call matched more is counted). Every unit of that work (a route and its
    segments indexed, a bucket entry read, a candidate, a route scored) is charged to `HTTP_WORK` for the pair, the
    index included: past it, the wants whose call was not matched yet are counted and give no row. A want's rows are
    made only when `first` takes them."""

    def __init__(self, offer: Offer, ask: Ask) -> None:
        self.provider, self.consumer = offer.repo, ask.repo
        self.work = 0
        self.tables: dict[str, dict[str, list[tuple[str, str, str]]]] = {}  # file -> last bucket -> (key, method, template)
        self.files: dict[str, list[str]] = {}  # literal segment -> the files whose routes hold it, by path
        self.kept: dict[str, list[tuple[str, str]]] = {}  # call key -> its routes `(provider path, key)`, ranked
        wide: set[str] = set()  # the call keys that matched more than `ROUTES_PER_CALL` routes
        self.narrow: set[str] = set()  # the call keys that matched a route on fewer than `CROSS_LITERALS` literals
        calls = sorted({want.key for want in ask.wants if split_key(want.key, CALL) is not None})
        try:
            if calls:
                self._index(offer.http)
            for key in calls:
                method, template = split_key(key, CALL)  # type: ignore[misc]
                self.kept[key], more = self._match(method, template)
                if more:
                    wide.add(key)
        except _Spent:
            pass
        known = set(calls)
        wants = sorted({(want.path, want.line, want.key) for want in ask.wants if want.key in known})
        self.wide = sum(1 for _, _, key in wants if key in wide)
        self.one_literal = sum(1 for _, _, key in wants if key in self.narrow)
        self.spent = sum(1 for _, _, key in wants if key not in self.kept)
        self.blocks = [(head, [key for _, _, key in group])
                       for head, group in groupby((w for w in wants if self.kept.get(w[2])), key=lambda w: w[:2])]
        self.count = sum(len(self._pairs(keys)) for _, keys in self.blocks)

    def _spend(self, units: int) -> None:
        if self.work + units > HTTP_WORK:
            raise _Spent
        self.work += units

    def _index(self, routes: Iterable[HttpRoute]) -> None:
        checked: dict[tuple[str, str], tuple[str, str]] = {}  # (path, key) -> (method, template), once a pair
        for route in routes:
            pair = split_key(route.key, HTTP)
            if pair is not None and safe_path(route.path):
                checked[(route.path, route.key)] = pair
        for (path, key), (method, template) in sorted(checked.items()):
            segments = dict.fromkeys(literal_segments(template))
            self._spend(1 + len(segments))
            self.tables.setdefault(path, {}).setdefault(_last(template), []).append((key, method, template))
            for segment in segments:
                files = self.files.setdefault(segment, [])
                if not files or files[-1] != path:  # the routes come by path: a file is listed once a segment
                    files.append(path)

    def _match(self, method: str, template: str) -> tuple[list[tuple[str, str]], bool]:
        shared: Counter[str] = Counter()  # each provider file, and how many of the call's segments it holds
        for segment in dict.fromkeys(literal_segments(template)[-SEGMENT_LOOKUPS:]):
            files = self.files.get(segment, ())
            self._spend(len(files))
            shared.update(files)
        candidates = heapq.nsmallest(HTTP_CANDIDATES, shared, key=lambda path: (-shared[path], path))
        self._spend(len(candidates))
        last = _last(template)
        scored: list[tuple[int, str, str]] = []
        for path in candidates:
            table = self.tables[path]
            buckets = list(table.values()) if last == ":" else [table.get(last, []), table.get(":", [])]
            self._spend(sum(len(bucket) for bucket in buckets))
            for bucket in buckets:
                for key, route_method, route_template in bucket:
                    compared = match(method, template, route_method, route_template)
                    if not compared:
                        continue
                    if equal_literals(template, route_template) < CROSS_LITERALS:
                        self.narrow.add(f"{CALL}{method}:{template}")
                        continue
                    scored.append((-compared, path, key))
        scored.sort()
        return [(path, key) for _, path, key in scored[:ROUTES_PER_CALL]], len(scored) > ROUTES_PER_CALL

    def _pairs(self, keys: Sequence[str]) -> set[tuple[str, str]]:
        """The distinct `(route key, provider path)` of one `(consumer path, line)`'s calls: two calls on one line may
        reach one route, and that is one row."""
        return {(key, path) for call in keys for path, key in self.kept[call]}

    def first(self, cap: int) -> list[Row]:
        """The first `cap` HTTP rows in row order: the blocks come by `(consumer path, line)`, and a block's rows by
        key and provider path, so only the rows under the cap are made."""
        out: list[Row] = []
        for (path, line), keys in self.blocks:
            if len(out) >= cap:
                break
            for key, provider_path in sorted(self._pairs(keys))[:cap - len(out)]:
                out.append(Row(self.provider, provider_path, provider_path, key, "http", self.consumer, path, line,
                               "heuristic"))
        return out

    def notes(self) -> list[str]:
        notes = []
        if self.wide:
            notes.append(f"{self.wide} calls matched more than {ROUTES_PER_CALL} routes")
        if self.one_literal:
            notes.append(f"{self.one_literal} calls matched routes on one literal only, which were not linked")
        if self.spent:
            notes.append(f"{self.spent} calls past the work bound of {HTTP_WORK} were not matched")
        return notes


def _fold(method: str) -> str:
    """A method name with its first letter lower-cased: the generated Node client lowercases it, the C# one does not."""
    return method[:1].lower() + method[1:]


def _rpc_parts(path: str) -> tuple[str, str, str] | None:
    """`(package, service, method)` of a checked `[<package>.]<Service>/<Method>`: the package is the owner's part before
    its last `.` (empty when it has none). None when the path fails `rpc_path_ok`."""
    if not rpc_path_ok(path):
        return None
    owner, _, method = path.partition("/")
    package, _, service = owner.rpartition(".")
    return package, service, method


class _KeyedJoins:
    """Steps 6 and 7 as counts, built only when `link` is given `declared=True`.

    The offer's `grpc:` routes are indexed once by `(service, folded method)` and its `msg:` routes by key, each route
    as the checked key and a safe path. Each distinct `grpcsvc:` or `msgcall:` want key of the ask is matched once
    (`_hits`) and its routes sorted by key then path and cut to `ROUTES_PER_CALL`. A want site's rows are made only when
    `first` takes them. Two wants on one line that reach one route are one row, `exact` when either want's is."""

    def __init__(self, offer: Offer, ask: Ask, shared_types: frozenset[str]) -> None:
        self.provider, self.consumer, self.shared_types = offer.repo, ask.repo, shared_types
        self.rpcs: dict[tuple[str, str], dict[tuple[str, str], tuple[str, bool]]] = {}  # (service, method) -> (key, path) -> (package, coarse)
        for route in offer.grpc:
            parts = _rpc_parts(route.key[len(GRPC):]) if route.key.startswith(GRPC) else None
            if parts is not None and safe_path(route.path):
                package, service, method = parts
                held = self.rpcs.setdefault((service, _fold(method)), {})
                key = (route.key, route.path)
                held[key] = (package, route.coarse or (key in held and held[key][1]))
        self.messages: dict[str, dict[str, bool]] = {}  # key -> path -> coarse
        for route in offer.messages:
            if route.key.startswith(MSG) and safe_path(route.path):
                held_paths = self.messages.setdefault(route.key, {})
                held_paths[route.path] = route.coarse or held_paths.get(route.path, False)
        self.memo: dict[str, tuple[tuple[str, str, bool], ...]] = {}  # want key -> (route key, path, may be exact)
        sites = sorted({(want.path, want.line, want.key, want.coarse) for want in ask.wants
                        if want.key.startswith((GRPC_WANT, MSG_WANT)) and self._hits(want.key)})
        self.blocks = [(head, [(key, coarse) for _, _, key, coarse in group])
                       for head, group in groupby(sites, key=lambda site: site[:2])]
        self.count = sum(len(self._rows(wants)) for _, wants in self.blocks)

    def _hits(self, key: str) -> tuple[tuple[str, str, bool], ...]:
        if key not in self.memo:
            self.memo[key] = self._grpc(key[len(GRPC_WANT):]) if key.startswith(GRPC_WANT) else self._message(key[len(MSG_WANT):])
        return self.memo[key]

    def _grpc(self, path: str) -> tuple[tuple[str, str, bool], ...]:
        parts = _rpc_parts(path)
        if parts is None:
            return ()
        package, service, method = parts
        found = sorted((key, route_path, coarse) for (key, route_path), (route_package, coarse)
                       in self.rpcs.get((service, _fold(method)), {}).items() if not package or route_package == package)
        exact = bool(package) and len(found) == 1 and not found[0][2]
        return tuple((key, route_path, exact) for key, route_path, _ in found[:ROUTES_PER_CALL])

    def _message(self, name: str) -> tuple[tuple[str, str, bool], ...]:
        if name.startswith("type:") and name[len("type:"):] not in self.shared_types:
            return ()
        key = MSG + name
        return tuple((key, path, False) for path in sorted(self.messages.get(key, {}))[:ROUTES_PER_CALL])

    def _rows(self, wants: Sequence[tuple[str, bool]]) -> dict[tuple[str, str], bool]:
        """One `(consumer path, line)`'s routes `(route key, provider path)`, each with whether the row is `exact`."""
        found: dict[tuple[str, str], bool] = {}
        for want, coarse in wants:
            for key, path, may_be_exact in self._hits(want):
                found[(key, path)] = found.get((key, path), False) or (may_be_exact and not coarse)
        return found

    def first(self, cap: int) -> list[Row]:
        """The first `cap` gRPC and message rows in row order: the blocks come by `(consumer path, line)`, and a block's
        rows by key and provider path, so only the rows under the cap are made."""
        out: list[Row] = []
        for (path, line), wants in self.blocks:
            if len(out) >= cap:
                break
            for (key, provider_path), exact in sorted(self._rows(wants).items())[:cap - len(out)]:
                grain = "grpc" if key.startswith(GRPC) else "message"
                out.append(Row(self.provider, provider_path, provider_path, key, grain, self.consumer, path, line,
                               "exact" if exact else "heuristic"))
        return out


def _parts(template: str) -> list[str]:
    """The segments of a key template: `/` has none."""
    return [] if template == "/" else template[1:].split("/")


def segments_hold(prefix: str, template: str, *, whole: bool) -> bool:
    """Whether `template` starts with the segments of `prefix` (segment-aligned), or, with `whole`, equals them. A `:`
    in the prefix holds any segment; a literal of the prefix holds only an equal literal of the template (a `:` of the
    template does not hold it, and the comparison is case-sensitive)."""
    wanted, found = _parts(prefix), _parts(template)
    if len(found) != len(wanted) if whole else len(found) < len(wanted):
        return False
    return all(a == ":" or a == b for a, b in zip(wanted, found, strict=False))


def gateway_holds(ep: GatewayEndpoint, template: str) -> bool:
    """Whether the gateway endpoint takes a call whose template is `template`: `path` needs it equal, the others a prefix."""
    return segments_hold(ep.prefix, template, whole=ep.match == "path")


def gateway_rewrite(ep: GatewayEndpoint, template: str) -> str:
    """The template a held `template` has after the gateway: for `prefix` and `sep` with a rewrite, the rewrite's
    segments followed by the template's past the prefix (a `/` rewrite gives `/`, or `/<rest>`); else `template`."""
    if ep.match == "path" or not ep.rewrite:
        return template
    segments = _parts(ep.rewrite) + _parts(template)[len(_parts(ep.prefix)):]
    return "/" + "/".join(segments)


def same_template(a: str, b: str) -> bool:
    """Whether two key templates have the same number of segments and each pair is equal or has a `:`."""
    left, right = _parts(a), _parts(b)
    return len(left) == len(right) and all(x == y or ":" in (x, y) for x, y in zip(left, right, strict=True))


class _GatewayJoins:
    """Steps 8 and 9 as counts, built only when `link` is given `declared=True`; the two steps share one `HTTP_WORK`
    budget (an endpoint and each route compared cost one unit), and past it a step stops and gives no further row.

    Step 8 (the offer's endpoints, the ask's calls): the endpoints of each file by line; each distinct checked `call:` key
    of the ask, in key order, takes the first endpoint of each file, in path order, that `gateway_holds` it, at most
    `ROUTES_PER_CALL` files; an endpoint whose prefix has fewer than `CROSS_LITERALS` literal segments is left out and
    counted (`short`) once, when the ask has a call. A call's rows are made only when `first` takes them.
    Step 9 (the ask's endpoints, the offer's routes): an endpoint whose cluster maps to the provider gives a row to each of
    the first `GATEWAY_ROUTES_PER_ENDPOINT` checked routes (by path, key) that start with its rewrite (else its prefix);
    the rest are counted (`cut`); a cluster that maps to no repository is counted (`unresolved`), one that maps to
    another repository is not."""

    def __init__(self, offer: Offer, ask: Ask, clusters: Mapping[str, str]) -> None:
        self.provider, self.consumer = offer.repo, ask.repo
        self.work = 0
        self.short = self.cut = self.unresolved = 0
        self.holders: dict[str, list[tuple[str, str]]] = {}  # call key -> (the gw: key, the Envoy file), in file order
        self.blocks: list[tuple[tuple[str, int], list[str]]] = []
        self.rows9: list[Row] = []
        self._consumer_side(offer, ask)
        try:
            self._provider_side(offer, ask, clusters)
        except _Spent:
            pass
        self.count = sum(len(self._pairs(keys)) for _, keys in self.blocks) + len(self.rows9)

    def _spend(self, units: int) -> None:
        if self.work + units > HTTP_WORK:
            raise _Spent
        self.work += units

    @staticmethod
    def _valid(ep: GatewayEndpoint, *, rewrite: bool) -> bool:
        return (safe_path(ep.path) and ep.match in ENDPOINT_MATCHES and endpoint_prefix_ok(ep.prefix)
                and (not rewrite or ep.rewrite == "" or endpoint_prefix_ok(ep.rewrite, root=True)))

    def _consumer_side(self, offer: Offer, ask: Ask) -> None:
        calls = sorted({want.key for want in ask.wants if split_key(want.key, CALL) is not None})
        if not calls:
            return
        files: dict[str, list[GatewayEndpoint]] = {}
        for ep in sorted({e for e in offer.endpoints if self._valid(e, rewrite=False)},
                         key=lambda e: (e.path, e.line, e.match, e.prefix)):
            if len(literal_segments(ep.prefix)) < CROSS_LITERALS:
                self.short += 1
            else:
                files.setdefault(ep.path, []).append(ep)
        try:
            for key, template in ((key, pair[1]) for key in calls if (pair := split_key(key, CALL)) is not None):
                found: list[tuple[str, str]] = []
                for path in sorted(files):
                    if len(found) >= ROUTES_PER_CALL:
                        break
                    for ep in files[path]:
                        self._spend(1)
                        if gateway_holds(ep, template):
                            found.append((gw_key(ep.match, ep.prefix), path))
                            break
                self.holders[key] = found
        except _Spent:  # the call being matched gave no row; the calls matched before it keep theirs
            pass
        wants = sorted({(want.path, want.line, want.key) for want in ask.wants if self.holders.get(want.key)})
        self.blocks = [(head, [key for _, _, key in group]) for head, group in groupby(wants, key=lambda w: w[:2])]

    def _provider_side(self, offer: Offer, ask: Ask, clusters: Mapping[str, str]) -> None:
        routes: list[tuple[str, str, str]] | None = None  # (path, key, template), checked, once a pair
        for ep in sorted({e for e in ask.endpoints if self._valid(e, rewrite=True)},
                         key=lambda e: (e.path, e.line, e.match, e.prefix)):
            target = clusters.get(ep.cluster, "")
            if not target:
                self.unresolved += 1
                continue
            if target != offer.repo:
                continue
            if routes is None:
                checked = {(r.path, r.key): split_key(r.key, HTTP) for r in offer.http if safe_path(r.path)}
                routes = [(path, key, pair[1]) for (path, key), pair in sorted(checked.items()) if pair is not None]
            self._spend(1)
            head = ep.rewrite or ep.prefix
            hits: list[tuple[str, str]] = []
            for path, key, template in routes:
                self._spend(1)
                if segments_hold(head, template, whole=False):
                    hits.append((path, key))
            via = gw_key(ep.match, ep.prefix)
            self.rows9.extend(Row(self.provider, path, "", key, "http", self.consumer, ep.path, ep.line, "heuristic", via)
                              for path, key in hits[:GATEWAY_ROUTES_PER_ENDPOINT])
            self.cut += max(len(hits) - GATEWAY_ROUTES_PER_ENDPOINT, 0)

    def _pairs(self, keys: Sequence[str]) -> set[tuple[str, str]]:
        """The distinct `(gw: key, Envoy file)` of one `(consumer path, line)`'s calls: two calls on one line may reach
        one endpoint, and that is one row."""
        return {pair for key in keys for pair in self.holders[key]}

    def first(self, cap: int) -> list[Row]:
        """The first `cap` rows of both steps in row order: step 8's blocks come by `(consumer path, line)`, and a
        block's rows by key and provider path, so only the rows under the cap are made."""
        out: list[Row] = []
        for (path, line), keys in self.blocks:
            if len(out) >= cap:
                break
            for key, file in sorted(self._pairs(keys))[:cap - len(out)]:
                out.append(Row(self.provider, file, "", key, "http", self.consumer, path, line, "heuristic"))
        return sorted([*out, *self.rows9], key=_order)[:cap]

    def notes(self) -> list[str]:
        return [f"{name} {count}" for name, count in (("short_prefix", self.short), ("gateway_rows_cut", self.cut),
                                                       ("cluster_unresolved", self.unresolved)) if count]


def call_lines(facts: Facts) -> dict[str, int]:
    """Each want key of `facts`' calls (`call_want`: `call:`, `grpcsvc:` or `msgcall:`), with the lowest line of a call
    that has it (a line of 1 or more)."""
    lines: dict[str, int] = {}
    for call in facts.calls:
        key = call_want(call)
        if call.line >= 1 and (key not in lines or call.line < lines[key]):
            lines[key] = call.line
    return lines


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


def proto_lines(facts: Facts) -> dict[str, int]:
    """Each package a type reference of `facts` may live in, with the lowest line of such a reference: the `proto:`
    answers of `import_line` for every key at once, asking `proto_candidates` once a type name."""
    first: dict[str, int] = {}
    for ref in facts.refs:
        if ref.line >= 1 and (ref.name not in first or ref.line < first[ref.name]):
            first[ref.name] = ref.line
    lines: dict[str, int] = {}
    for name, line in first.items():
        for package in proto_candidates(name, facts.package):
            if package not in lines or line < lines[package]:
                lines[package] = line
    return lines


def import_line(facts: Facts, key: str, protos: Mapping[str, int] | None = None) -> int:
    """The lowest line of an import that names the key (for `proto:`, of a type reference that may live in the package), else 1.

    `protos` is `proto_lines(facts)` when the caller holds it already (a store reading many keys of one file)."""
    if key.startswith("proto:"):
        found = (proto_lines(facts) if protos is None else protos).get(key[len("proto:"):])
        return 1 if found is None else found
    lines = [imp.line for imp in facts.imports if imp.line >= 1 and _names(imp, key)]
    return min(lines) if lines else 1


def matching(rows: Sequence[Row], paths: Collection[str]) -> list[Row]:
    """The rows a changed path touches: a module, proto, http, grpc or message row's own file, or a package row whose
    manifest's folder holds it."""
    found = []
    for row in rows:
        if row.grain in ("module", "proto", "http", "grpc", "message"):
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
