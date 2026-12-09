"""The walks behind `agentflow graph diagram` (K6, docs/agentflow-agentflow-knowledge-graph-k6-proposal.md §1).

This module holds the data types a walk returns and a diagram is built from. A walk reads the graph through
`graph_store`'s existing reads only and returns a `Subgraph`; `graph_diagram` (pure) turns that into text and JSON.
"""
from __future__ import annotations

import dataclasses
import sqlite3
from collections import Counter
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field

from agentflow import graph_http, graph_impact, graph_link, graph_links, graph_store, graph_topology
from agentflow.doctor import printable
from agentflow.graph_resolve import HANDLER_WINDOW, INHERIT_DEPTH
from agentflow.graph_model import (ENDPOINT_MATCHES, GRPC_WANT, MSG_NAME, MSG_WANT, Node, endpoint_prefix_ok, is_coarse,
                                   rpc_path_ok)

VIEWS = ("repos", "module", "flow", "trace", "domain")
DEPTHS = {"module": (1, 3), "flow": (4, 8)}  # view -> (default, max); repos and trace take no depth
HARD_STOP = 10  # a walk stops at HARD_STOP * max_nodes nodes (§4)
TEXT_MAX = 512  # the longest target text a lookup takes (§5)
CANDIDATES_MAX = 20  # the most node ids an `Ambiguous` names
MISSING_CUT = 80  # the characters of a target a `Missing` message quotes
TAKES = {"module": ("file", "doc", "package"), "flow": ("route", "symbol", "file"), "trace": ("item", "doc"),
         "domain": ("symbol", "table", "state")}  # §5
FILE_KINDS = ("file", "doc")
DIRECTIONS = ("out", "in")
CALL_FACT_LANGS = ("csharp", "python", "typescript", "tsx", "javascript")  # K9a-node and K9c
TESTS_MAX = 20  # the most test pointers a walk lists
WHY_PER_NODE = 3  # the most `why` pointers a node carries
WHY_ORDER = (("specs", "specifies"), ("docs", "specifies"), ("decisions", "decision"), ("items", "item"), ("runs", "run"))
CONTRACT_LANGS = ("openapi", "proto")  # the languages of a contract document's file
WHY_TWINS_MAX = 20  # the routes of one name a route's contract is looked for among
SIBLINGS_MAX = 8  # the most sibling stores one flow walk opens (K9d)
SIBLING_ROUTES_MAX = 20  # the routes of one name a crossing looks for its landing among, in a sibling's store
NO_SIBLING_ROUTE = " (sibling index has no such route)"


@dataclass(frozen=True)
class Indexed:
    repo: str  # "" for this repository; a sibling's or a workspace member's graph_impact.label
    commit: str  # the first 8 characters of the indexed commit (checked; else "")
    indexed_on: str  # "YYYY-MM-DD" or "date unknown"


@dataclass(frozen=True)
class Why:
    kind: str  # "specifies" | "decision" | "item" | "run" | "contract"
    ref: str  # a `path:line`, a node id or a checked key


@dataclass(frozen=True)
class DNode:
    key: str  # unique in a Subgraph: the store's node id; "<member id>|<node id>" for a sibling's node; "repo:<member id>"; "link:<provider id>:<path>:<key>"
    kind: str  # a NODE_KINDS value, "repo" or "link" ("more" is added by graph_diagram only)
    label: str  # already cleaned (§3); graph_diagram cleans it again, which changes nothing
    layer: int = 0  # the walk's distance from a root (trace: its fixed layer), used by the cap and the layout
    group: str = ""  # module view: the module's subgraph label for a node inside it, else ""
    current: bool = False  # run-page trace only (§8): the run's own `run` node and the `pr` nodes it contains
    path: str = ""  # flow: the store node's path
    line: int = 0  # flow: the store node's line
    repo: str = ""  # flow: "" for this repository, a sibling's `graph_impact.label` for a node read from its store
    leaves: bool = False  # flow: a call that matches no route here
    branches: int = 0  # flow: the distinct `binds` targets when there are two or more, else 0
    cut: int = 0  # flow: the distinct step targets of this node that the depth or the cap left out
    why: tuple[Why, ...] = ()  # flow, `--why` only
    source: str = ""  # K9e, domain only: where an entity comes from (`orm`, `schema` or `state`), else ""
    uses: int = 0  # domain only: an entity's _Domain.count (distinct places that read or write it), else 0


@dataclass(frozen=True)
class DEdge:
    src: str  # DNode.key
    dst: str  # DNode.key
    kind: str  # an EDGE_KINDS value, or "link" in repos and flow
    label: str  # "" or engine text such as "imports", "package x3"
    heuristic: bool  # drawn dashed
    proposed: bool = False  # K9d's
    count: int = 1
    evidence: str = ""  # flow: "declared" on an edge that crosses into a sibling repository, else ""
    proposal: graph_topology.Proposal | None = None  # repos: the proposed `workspace.calls` line a `proposed` edge draws
    grains: tuple[tuple[str, int], ...] = ()  # repos only: (grain, distinct link units), sorted by grain


@dataclass(frozen=True)
class Subgraph:
    view: str  # a VIEWS value
    nodes: tuple[DNode, ...]  # every node the walk reached, in no particular order
    edges: tuple[DEdge, ...]  # both ends in `nodes`
    indexed: tuple[Indexed, ...]  # the indexes the walk read, sorted by repo label
    stopped: bool  # the walk hit its hard stop, so the cut count is a floor ("and N+ more")
    direction: str = "out"  # flow: a DIRECTIONS value
    tests: tuple[str, ...] = ()  # flow: `path:line` of the tests that reach the walk, sorted, at most TESTS_MAX
    tests_total: int = 0  # flow: how many there were
    fallback: tuple[str, ...] = ()  # flow: the languages whose files used the no-call-facts rules, sorted
    more: int = 0  # flow: distinct nodes found past `max_nodes`, up to the hard stop
    here: str = ""  # flow: this repository's `graph_impact.label`, set only when the walk crossed into a repository
    attrs: Mapping[str, Mapping[str, object]] = field(default_factory=dict)  # K9e: DNode.key -> a dir node's attrs (the collapsed module)
    dropped: tuple[tuple[str, int], ...] = ()  # K9e: (dir cluster label, nodes the cut dropped there), sorted by label
    note: str = ""  # repos: a fixed hint (`NO_SERVICE_LINKS`) when no declared-call row survives, else ""


NO_SERVICE_LINKS = "no service links: declare workspace.calls"
NO_CALLS_MATCHED = "no service links: the declared workspace.calls matched no calls in the index"


@dataclass(frozen=True)
class Target:
    node: Node | None  # the resolved node, or None for a module directory prefix
    prefix: str = ""  # module view only: "<dir>/" when the target is a directory


@dataclass(frozen=True)
class Missing:
    message: str  # "no such target in the index: <target>", or a kind refusal (§5)


@dataclass(frozen=True)
class Ambiguous:
    candidates: tuple[str, ...]  # up to 20 node ids, sorted


# --- resolving a target (§5) ---


def _missing(text: str) -> Missing:
    return Missing(f"no such target in the index: {printable(text)[:MISSING_CUT]}")


def _found(conn: sqlite3.Connection, view: str, text: str) -> list[Node] | Target | None:
    """The nodes the first step that finds something gives (§5), or the directory prefix, or None. Reads the index
    through `graph_store` only: the text is a key to look up, never a path to open."""
    if ":" in text:
        node = graph_store.node(conn, text)
        if node is not None:
            return [node]
    if text.startswith((graph_http.HTTP, graph_http.GRPC, graph_http.MSG)):
        hits = graph_store.search(conn, text, kind="route", limit=graph_store.SEARCH_MAX)
        routes = {h.node.id: h.node for h in hits if h.node.name == text and h.node.trust != "model"}
        if routes:
            return list(routes.values())
    path = text[:-1] if text.endswith("/") else text
    indexed = graph_store.files(conn)
    if path in indexed:
        nodes = [n for n in graph_store.nodes_at(conn, path) if n.kind in FILE_KINDS]
        if nodes:
            return nodes
    if view == "module" and path and any(key.startswith(path + "/") for key in indexed):
        return Target(None, path + "/")
    if view == "flow":
        hits = graph_store.search(conn, text, kind="symbol", limit=graph_store.SEARCH_MAX)
        symbols = {h.node.id: h.node for h in hits if h.node.name == text}
        return list(symbols.values()) or None
    if view == "trace":
        item = graph_store.node(conn, "item:" + text)
        return [item] if item is not None else None
    return None


def _ambiguous(ids: list[str]) -> Ambiguous:
    return Ambiguous(tuple(sorted(set(ids)))[:CANDIDATES_MAX])


def _refused(kind: str, view: str) -> Missing:
    return Missing(f"a {kind} node is not a target of the {view} view")


def resolve(conn: sqlite3.Connection, view: str, text: str) -> Target | Missing | Ambiguous:
    """What `text` names in the index, for `view` (§5): a node id, a route key, a path or directory, a symbol name or an
    item id, in that order, the first step that finds something winning. Never raises on odd text."""
    if view == "domain":
        return _resolve_domain(conn, text)
    if not text or len(text) > TEXT_MAX:
        return _missing(text)
    found = _found(conn, view, text)
    if found is None:
        return _missing(text)
    if isinstance(found, Target):
        return found
    if len(found) > 1:
        return _ambiguous([n.id for n in found])
    node = found[0]
    if node.kind not in TAKES[view]:
        return _refused(node.kind, view)
    if view == "trace" and node.kind == "doc":
        items = [far for edge, far in graph_store.neighbours(conn, node.id, 1)
                 if edge.src == node.id and edge.kind == "specifies" and far.kind == "item"]
        if not items:
            return _refused(node.kind, view)
        if len(items) > 1:
            return _ambiguous([n.id for n in items])
        return Target(items[0])
    return Target(node)


# --- the walks ---


DOMAIN_GROUPS = (("routes", ("http", "rpc")), ("screens", ("screen",)), ("messages", ("msg",)), ("code", ()))  # K9e §5
DOMAIN_DEPTH = 4  # the in-walk that finds a domain target's entry points
NO_ENTITY = "no such entity in the index"  # the one `Missing` text of a domain target, never the typed text
ENTITIES_MAX = 5000  # the most nodes, ends and rows one entity read takes; past it `Entities.stopped` is set
DOMAIN_CODE_MAX = 50  # the code nodes of a domain target whose entry points are looked for
DOMAIN_WALK_NODES = 100  # the node cap of each of those walks
ROUTE_KINDS_BY_PREFIX = (("http:", "http"), ("grpc:", "rpc"), ("screen:", "screen"), ("msg:", "msg"), ("gw:", "gateway"))


@dataclass(frozen=True)
class Entities:
    """The nodes a domain walk draws, read from the store (§5). `joined` maps a table's id to the id of the entity symbol
    that `maps` to it."""
    symbols: dict[str, Node]
    tables: dict[str, Node]
    states: dict[str, Node]
    joined: dict[str, str]
    stopped: bool = False  # a read was cut at `ENTITIES_MAX`


def _capped(nodes: list[Node]) -> tuple[dict[str, Node], bool]:
    return {n.id: n for n in nodes[:ENTITIES_MAX]}, len(nodes) > ENTITIES_MAX


def entities(conn: sqlite3.Connection) -> Entities:
    """The entities of the index: every `table` and `state` node, and every `symbol` that a `stores` edge ends at, that
    has a `has` edge in or out, or that a `maps` edge joins to a table. Reads nothing but the store."""
    tables, cut_tables = _capped(graph_store.nodes_of(conn, "table", cap=ENTITIES_MAX + 1))
    states, cut_states = _capped(graph_store.nodes_of(conn, "state", cap=ENTITIES_MAX + 1))
    stopped = cut_tables or cut_states
    ids: dict[str, None] = {}
    for kind, end in (("stores", "dst"), ("has", "src"), ("has", "dst")):
        found, total = graph_store.distinct_ends(conn, kind, end, ENTITIES_MAX)
        stopped = stopped or total > ENTITIES_MAX
        ids.update(dict.fromkeys(found))
    maps, total = graph_store.edges_of(conn, "maps", ENTITIES_MAX)
    stopped = stopped or total > ENTITIES_MAX
    best: dict[str, tuple[bool, str]] = {}
    for edge in maps:
        if edge.dst in tables:
            rank = (edge.confidence != "exact", edge.src)
            if edge.dst not in best or rank < best[edge.dst]:
                best[edge.dst] = rank
    ids.update(dict.fromkeys(src for _, src in best.values()))
    symbols: dict[str, Node] = {}
    for node_id in sorted(ids):
        found_node = graph_store.node(conn, node_id)
        if found_node is not None and found_node.kind == "symbol" and found_node.trust != "model":
            symbols[node_id] = found_node
    joined = {table: src for table, (_, src) in sorted(best.items()) if src in symbols}
    return Entities(symbols, tables, states, joined, stopped)


def _domain_found(conn: sqlite3.Connection, text: str) -> list[Node]:
    """The nodes the first step that finds something gives for a domain target: a store node id, a `table:<name>` key,
    an exact name among symbols, tables and states. A path is never a domain target and `text` is never opened."""
    if ":" in text:
        node = graph_store.node(conn, text)
        if node is not None:
            return [node]
        keyed = graph_store.nodes_of(conn, "table", name=text, cap=CANDIDATES_MAX + 1)
        if keyed:
            return keyed
    found: dict[str, Node] = {}
    for kind in TAKES["domain"]:
        for hit in graph_store.search(conn, text, kind=kind, limit=graph_store.SEARCH_MAX):
            if hit.node.name == text and hit.node.trust != "model":
                found[hit.node.id] = hit.node
    return list(found.values())


def _resolve_domain(conn: sqlite3.Connection, text: str) -> Target | Missing | Ambiguous:
    """`resolve` for the domain view (§5): only an entity is a target, and a table joined to an entity is that entity. One
    left is the `Target`, several are `Ambiguous`, and none (also a path, a route or text too long) is
    `Missing(NO_ENTITY)`."""
    if not text or len(text) > TEXT_MAX:
        return Missing(NO_ENTITY)
    ents = entities(conn)
    kept: dict[str, Node] = {}
    for node in _domain_found(conn, text):
        if node.trust == "model":
            continue
        entity = None
        if node.kind == "symbol" and node.id in ents.symbols:
            entity = node
        elif node.kind == "table" and node.id in ents.tables:
            entity = ents.symbols.get(ents.joined.get(node.id, ""), node)
        elif node.kind == "state" and node.id in ents.states:
            entity = node
        if entity is not None:
            kept[entity.id] = entity
    if not kept:
        return Missing(NO_ENTITY)
    if len(kept) > 1:
        return _ambiguous(list(kept))
    return Target(next(iter(kept.values())))


def _indexed(conn: sqlite3.Connection, label: str) -> Indexed:
    """The line of one store `conn` reads: `label`, the commit's first 8 characters when it is a hex id, and the
    date the index was built (`graph_impact.indexed_on`)."""
    meta = graph_store.meta(conn)
    commit = meta.get("commit", "")
    return Indexed(label, commit[:8] if graph_links.COMMIT.fullmatch(commit) else "",
                   graph_impact.indexed_on(meta.get("built_at")))


def _label(node: Node) -> str:
    from agentflow.graph_diagram import clean  # graph_diagram imports this module's types

    return clean(f"{node.kind} {node.path}")


def _path(node: Node) -> str:
    """The store path a diagram node carries: a run's own `/runs/<id>` pseudo-path is not a repository path."""
    return "" if node.path.startswith(graph_store.RUN_SOURCE) else node.path


def _lifted(conn: sqlite3.Connection, node: Node) -> Node | None:
    """The file that holds `node` (a symbol or a route): its `contains` parent when that is a file, else None."""
    if node.kind in FILE_KINDS:
        return node
    for src in graph_store.incoming(conn, node.id, ["contains"]):
        parent = graph_store.node(conn, src)
        if parent is not None and parent.kind in FILE_KINDS:
            return parent
    return None


def _links_of(conn: sqlite3.Connection, here: Node) -> tuple[list[tuple[Node, DEdge]], list[tuple[Node, Node]]]:
    """One file's neighbours for the module view: each file it imports or that imports or tests it, with the edge
    between them, and the symbol references of the file lifted to files as `(source file, target file)` pairs."""
    near = graph_store.neighbours(conn, here.id, 1)
    linked: list[tuple[Node, DEdge]] = []
    for edge, far in near:
        if far.kind in FILE_KINDS and edge.kind == "imports" and edge.src == here.id:
            linked.append((far, DEdge(here.id, far.id, "imports", "imports", edge.confidence == "heuristic")))
    rows = {(e.src, e.kind): e.confidence == "heuristic" for e, _ in near if e.dst == here.id}
    for src in graph_store.incoming(conn, here.id, ["imports", "tests"]):
        far = graph_store.node(conn, src)
        if far is None or far.kind not in FILE_KINDS:
            continue
        kinds = [k for k in ("imports", "tests") if (src, k) in rows] or ["imports"]  # a row the cap cut: `imports`
        for kind in kinds:
            linked.append((far, DEdge(src, here.id, kind, kind, rows.get((src, kind), False))))
    refs: list[tuple[Node, Node]] = []
    for edge, symbol in near:
        if edge.kind != "contains" or edge.src != here.id or symbol.kind != "symbol":
            continue
        for ref, other in graph_store.neighbours(conn, symbol.id, 1):
            if ref.kind != "references":
                continue
            there = _lifted(conn, other)
            if there is None or there.id == here.id:
                continue
            refs.append((here, there) if ref.src == symbol.id else (there, here))
    return linked, refs


def _roots(conn: sqlite3.Connection, root: Target, limit: int) -> tuple[list[Node], str, bool]:
    """The module's files (sorted by path), the module's name, and whether `limit` cut the list."""
    if root.node is not None and root.node.kind in FILE_KINDS:
        return [root.node], root.node.path, False
    prefix = root.prefix if root.node is None else root.node.path.rpartition("/")[0]
    prefix = prefix if prefix.endswith("/") or not prefix else prefix + "/"
    nodes: list[Node] = []
    for path in sorted(key for key in graph_store.files(conn) if key.startswith(prefix)):
        found = [n for n in graph_store.nodes_at(conn, path) if n.kind in FILE_KINDS]
        if found:
            if len(nodes) >= limit:
                return nodes, prefix.rstrip("/") or ".", True
            nodes.append(found[0])
    return nodes, prefix.rstrip("/") or ".", False


def _module_files(conn: sqlite3.Connection, root: Target, depth: int, max_nodes: int) -> Subgraph:
    """The module view (§2): the module's files, then by layer the files they import and the files that import or
    test them, up to `depth`, with symbol references collapsed to file level. Stops at `HARD_STOP * max_nodes`."""
    limit = HARD_STOP * max_nodes
    files, name, stopped = _roots(conn, root, limit)
    group = _group(name)
    nodes: dict[str, DNode] = {n.id: DNode(n.id, n.kind, _label(n), 0, group, path=_path(n)) for n in files}
    frontier = list(files)
    edges: dict[tuple[str, str, str], DEdge] = {}
    refs: set[tuple[str, str]] = set()
    for layer in range(1, depth + 1):
        found: list[Node] = []
        for here in frontier:
            linked, lifted = _links_of(conn, here)
            for far, edge in linked:
                edges.setdefault((edge.src, edge.dst, edge.kind), edge)
                if far.id not in nodes and all(far.id != f.id for f in found):
                    found.append(far)
            refs.update((a.id, b.id) for a, b in lifted)
        frontier = []
        for far in sorted(found, key=lambda n: n.id):
            if len(nodes) >= limit:
                stopped = True
                break
            nodes[far.id] = DNode(far.id, far.kind, _label(far), layer, path=_path(far))
            frontier.append(far)
    for src, dst in sorted(refs):
        edges.setdefault((src, dst, "references"), DEdge(src, dst, "references", "references", True))
    kept = tuple(e for k, e in sorted(edges.items()) if e.src in nodes and e.dst in nodes and e.src != e.dst)
    return Subgraph("module", tuple(nodes.values()), kept, (_indexed(conn, ""),), stopped)


# --- the shared cut and the collapsed module (K9e §6) ---

EXPAND_MAX = 8  # the most `expand` directories one module walk takes
EXPAND_TEXT_MAX = 512  # the longest `expand` value
COLLAPSE_FILES_MAX = 5000  # the files a collapsed walk reads the links of; a repository with more says it stopped
DIR = "dir:"  # a `dir` node's key prefix: the node is drawn only, never stored
EXPAND_DIR_TEXT = "expand needs a directory target"
EXPAND_HELD_TEXT = "expand must name a directory the index holds"


def normal_expand(value: str) -> str | None:
    """An `expand` value as `<dir>/`, or None when it cannot be a repository-relative directory: blank, longer than
    `EXPAND_TEXT_MAX`, starting with `/`, or with an empty, `.` or `..` segment. Text only: nothing is opened."""
    if not isinstance(value, str) or not value or len(value) > EXPAND_TEXT_MAX or value.startswith("/"):
        return None
    text = value[:-1] if value.endswith("/") else value
    if any(part in ("", ".", "..") for part in text.split("/")):
        return None
    return text + "/"


def _held(paths: Collection[str], prefix: str) -> bool:
    return any(path.startswith(prefix) for path in paths)


def expand_held(conn: sqlite3.Connection, value: str) -> bool:
    """Whether `value` names a directory the index holds: a path in `graph_store.files` starts with it as `<dir>/`."""
    prefix = normal_expand(value)
    return prefix is not None and _held(graph_store.files(conn), prefix)


def cut(nodes: list[DNode], edges: list[DEdge], max_nodes: int, first: Collection[str] = (),
        weight: Mapping[str, int] | None = None
        ) -> tuple[list[DNode], list[DEdge], int, tuple[tuple[str, int], ...]]:
    """The cut both module and domain use: the nodes in `first`, then the highest degree (the sum of `count` over all of
    `edges`, before the cut, plus `weight` (domain: an entity's `uses`); ties to the key), at most `max_nodes` of them,
    in `nodes` order. Every edge between kept
    nodes stays. Returns `(kept, kept edges, nodes cut, (dir cluster label, nodes cut there) sorted by label)`; a cut
    node with a `path` is counted under graph_diagram's cluster label of it."""
    from agentflow.graph_diagram import clean, directory

    degree = {n.key: 0 for n in nodes}
    for e in edges:
        if e.src in degree:
            degree[e.src] += e.count
        if e.dst in degree:
            degree[e.dst] += e.count
    ahead = set(first)
    extra = weight or {}
    ranked = sorted(nodes, key=lambda n: (n.key not in ahead, -(degree[n.key] + extra.get(n.key, 0)), n.key))
    keep = {n.key for n in ranked[: max(max_nodes, 0)]}
    kept = [n for n in nodes if n.key in keep]
    gone = Counter(clean(directory(n.path)) for n in nodes if n.key not in keep and n.path)
    return (kept, [e for e in edges if e.src in keep and e.dst in keep], len(nodes) - len(kept),
            tuple(sorted(gone.items())))


def _expanded(conn: sqlite3.Connection, root: Target | None, expand: tuple[str, ...]) -> frozenset[str]:
    """The `<dir>/` values of `expand`, after the checks; ValueError (the fixed texts) when one fails."""
    if root is not None and root.node is not None:
        raise ValueError(EXPAND_DIR_TEXT)
    values = {normal_expand(value) for value in expand}
    if None in values or len(values) > EXPAND_MAX:
        raise ValueError(EXPAND_HELD_TEXT)
    held = graph_store.files(conn)
    if not all(_held(held, value) for value in values if value is not None):
        raise ValueError(EXPAND_HELD_TEXT)
    return frozenset(value for value in values if value is not None)


def _inside_key(path: str, prefix: str, expanded: frozenset[str]) -> str:
    """The key a file under `prefix` is drawn as: "" for itself, else the `dir:` key of the first directory on its
    way down that `expanded` leaves closed."""
    here = prefix
    for part in path[len(prefix):].split("/")[:-1]:
        here = here + part + "/"
        if here not in expanded:
            return DIR + here[:-1]
    return ""


def _dir_attrs(paths: list[str], dirs: set[str]) -> dict[str, dict[str, object]]:
    """`{"path", "files", "dirs"}` of each `dir:` key of `dirs`: the indexed files under it at any depth and its direct
    subdirectories, counted over `paths`."""
    files: Counter[str] = Counter()
    below: dict[str, set[str]] = {d: set() for d in dirs}
    for path in paths:
        parts = path.split("/")
        here = ""
        for i, part in enumerate(parts[:-1]):
            here += part + "/"
            if here in below:
                files[here] += 1
                if i + 2 < len(parts):  # the next part is a directory, not the file's name
                    below[here].add(here + parts[i + 1] + "/")
    return {DIR + d[:-1]: {"path": d, "files": files[d], "dirs": len(below[d])} for d in dirs}


def _collapsed(conn: sqlite3.Connection, root: Target | None, depth: int, max_nodes: int,
               expand: tuple[str, ...]) -> Subgraph:
    """The collapsed module (§6): the root's files as themselves and its subdirectories as `dir` nodes, a directory in
    `expand` replaced by its own children; the files outside the root that its files reach within `depth` hops are
    drawn as their top-level directory (or themselves, at the root). An edge is the sum of the file edges between the
    drawn nodes, per kind. The cut keeps the root's own children first."""
    from agentflow.graph_diagram import clean

    expanded = _expanded(conn, root, expand)
    prefix = "" if root is None else root.prefix
    limit = HARD_STOP * max_nodes
    paths = sorted(p for p, row in graph_store.files(conn).items() if row.state == "indexed")
    under = [p for p in paths if p.startswith(prefix)]
    stopped = len(under) > COLLAPSE_FILES_MAX
    nodes: dict[str, DNode] = {}
    file_key: dict[str, str] = {}

    def draw(file: Node, layer: int) -> str:
        """The key `file` is drawn as, its node made when it is the first one there."""
        if file.path.startswith(prefix):
            key = _inside_key(file.path, prefix, expanded)
        else:
            key = DIR + file.path.split("/")[0] if "/" in file.path else ""
        shown = key[len(DIR):] if key else file.path
        if key and key not in nodes:
            nodes[key] = DNode(key, "dir", clean(shown.rpartition("/")[2]), layer, path=shown)
        elif not key and file.id not in nodes:
            nodes[file.id] = DNode(file.id, file.kind, _label(file), layer, path=_path(file))
        file_key[file.id] = key or file.id
        return file_key[file.id]

    frontier: list[Node] = []
    for path in under[:COLLAPSE_FILES_MAX]:
        found = [n for n in graph_store.nodes_at(conn, path) if n.kind in FILE_KINDS]
        if found:
            draw(found[0], 0)
            frontier.append(found[0])
    seen = {n.id for n in frontier}
    file_edges: dict[tuple[str, str, str], bool] = {}
    refs: set[tuple[str, str]] = set()
    for layer in range(1, depth + 1):
        found_far: dict[str, Node] = {}
        for here in frontier:
            linked, lifted = _links_of(conn, here)
            for far, edge in linked:
                file_edges.setdefault((edge.src, edge.dst, edge.kind), edge.heuristic)
                if far.id not in seen:
                    found_far[far.id] = far
            refs.update((a.id, b.id) for a, b in lifted)
        frontier = []
        for far_id in sorted(found_far):
            if len(frontier) >= limit:
                stopped = True
                break
            seen.add(far_id)
            draw(found_far[far_id], layer)
            frontier.append(found_far[far_id])
    sums: dict[tuple[str, str, str], list] = {}
    for (src, dst, kind), heuristic in file_edges.items():
        _tally(sums, file_key, src, dst, kind, heuristic)
    for src, dst in refs:
        _tally(sums, file_key, src, dst, "references", True)
    edges = [DEdge(src, dst, kind, kind if n == 1 else f"{kind} x{n}", heuristic, count=n)
             for (src, dst, kind), (n, heuristic) in sorted(sums.items())
             if not (kind == "references" and (src, dst, "imports") in sums)]
    ordered = sorted(nodes.values(), key=lambda n: n.key)
    kept, kept_edges, more, dropped = cut(ordered, edges, max_nodes, [n.key for n in ordered if n.layer == 0])
    dirs = {n.path + "/" for n in kept if n.kind == "dir"}
    attrs = _dir_attrs(paths, dirs)
    return Subgraph("module", tuple(kept), tuple(kept_edges), (_indexed(conn, ""),), stopped, more=more,
                    attrs=attrs, dropped=dropped)


def _tally(sums: dict[tuple[str, str, str], list], file_key: Mapping[str, str], src: str, dst: str, kind: str,
           heuristic: bool) -> None:
    """Add one file edge to the drawn edge between the nodes its ends are drawn as (none when an end is not drawn or both
    are one node)."""
    a, b = file_key.get(src), file_key.get(dst)
    if a is None or b is None or a == b:
        return
    row = sums.setdefault((a, b, kind), [0, True])
    row[0] += 1
    row[1] = row[1] and heuristic


def module(conn: sqlite3.Connection, root: Target | None, depth: int, max_nodes: int, *,
           expand: tuple[str, ...] = ()) -> Subgraph:
    """The module view (§2, K9e §6). With a `root` and no `expand`, the files walk (`_module_files`); with no `root`
    (the whole repository) or with `expand`, the collapsed one. A node `root` with `expand`, or an `expand` that is more
    than `EXPAND_MAX` values or a directory the index does not hold, raises ValueError (the callers refuse first)."""
    if root is not None and not expand:
        return _module_files(conn, root, depth, max_nodes)
    return _collapsed(conn, root, depth, max_nodes, expand)


def _flow_label(node: Node) -> str:
    """A flow node's label: `route <METHOD> <path>` rebuilt from the checked key (never the stored name), `symbol
    <name>`, or the file's own label."""
    from agentflow.graph_diagram import clean

    if node.kind == "route" and node.name.startswith("gw:"):
        return gateway_label(None, node.name)
    if node.kind == "route":
        text = graph_http.key_text(node.name)
        return clean(f"route {text}" if text else "route")
    if node.kind == "symbol":
        return clean(f"symbol {node.name}")
    if node.kind == "call":  # `name` is the checked want key
        kind = _call_kind(node.name)
        if kind == "grpc":
            return clean(f"calls {node.name[len(GRPC_WANT):]}")
        if kind == "msg":
            text = graph_http.key_text(graph_http.MSG + node.name[len(MSG_WANT):])
            return clean(f"publishes {text}" if text else "publishes")
        text = graph_http.key_text(graph_http.HTTP + node.name[len(graph_http.CALL):])
        return clean(f"calls {text}" if text else "calls")
    return _label(node)


def gateway_label(ep: graph_store.StoredEndpoint | None, key: str) -> str:
    """A gateway endpoint's label (K9d-topology): `gateway <match> <prefix> to <cluster>` and ` rewrite <rewrite>` when
    the endpoint has one, rebuilt from checked values; with no stored endpoint (`ep` None), `gateway <match> <prefix>`
    from the key alone. A key that fails the Endpoint grammar gives just `gateway`. It says `to`, not an arrow: the
    one label cleaner (`graph_diagram.clean`, applied again by every output) turns `>` into `_`."""
    from agentflow.graph_diagram import clean

    match, _, prefix = key[len("gw:"):].partition(":")
    if not key.startswith("gw:") or match not in ENDPOINT_MATCHES or not endpoint_prefix_ok(prefix):
        return clean("gateway")
    text = f"gateway {match} {prefix}"
    if ep is not None:
        text += f" to {ep.cluster}" + (f" rewrite {ep.rewrite}" if ep.rewrite else "")
    return clean(text, 160)


def _row_ok(row: graph_link.Row, repos: Mapping[str, graph_links.RepoRow]) -> bool:
    """`graph_impact.safe_row`, for a gateway row too: it goes through no package file, so its `package_path` is empty."""
    if row.package_path == "" and row.grain == "http":
        row = dataclasses.replace(row, package_path=row.provider_path)
    return graph_impact.safe_row(row, repos)


def node_label(node: Node) -> str:
    """The label rule of the neighbours walk, `/api/graph/node` and the choices rows: `_flow_label` for a route or a
    symbol, else `_label`."""
    return _flow_label(node) if node.kind in ("route", "symbol") else _label(node)


def _call_kind(want: str) -> str:
    """The kind of a call's want key: `grpc` for `grpcsvc:`, `msg` for `msgcall:`, else `http`."""
    if want.startswith(GRPC_WANT):
        return "grpc"
    return "msg" if want.startswith(MSG_WANT) else "http"


def want_ok(want: str) -> bool:
    """Whether `want` is a call's want key that fits its grammar (the store checks it too): nothing else becomes a node."""
    if want.startswith(graph_http.CALL):
        return graph_http.split_key(want, graph_http.CALL) is not None
    if want.startswith(GRPC_WANT):
        return rpc_path_ok(want[len(GRPC_WANT):])
    return want.startswith(MSG_WANT) and MSG_NAME.fullmatch(want[len(MSG_WANT):]) is not None


def _rpc_parts(path: str) -> tuple[str, str, str]:
    """`(package, service, method)` of a checked `[<package>.]<Service>/<Method>`, the method with its first letter
    lower-cased (the generated Node client does that, the C# one does not)."""
    owner, _, method = path.partition("/")
    package, _, service = owner.rpartition(".")
    return package, service, method[:1].lower() + method[1:]


def _calls_out(conn: sqlite3.Connection, here: Node) -> list[tuple[DEdge, Node]]:
    """What `here` reaches in one flow step: a file's exact `imports` and a file's or symbol's `references` of
    symbols and routes, each with its edge. Both directions are read; only the outgoing ones are kept."""
    out: list[tuple[DEdge, Node]] = []
    for edge, far in graph_store.neighbours(conn, here.id, 1):
        if edge.src != here.id:
            continue
        step = (here.kind in FILE_KINDS and edge.kind == "imports" and far.kind in FILE_KINDS) or (
            here.kind in (*FILE_KINDS, "symbol") and edge.kind == "references" and far.kind in ("symbol", "route"))
        if step:
            out.append((DEdge(here.id, far.id, edge.kind, edge.kind, edge.confidence == "heuristic"), far))
    return out


def _link_nodes(walked: dict[str, Node], layers: dict[str, int], links: graph_links.LinkSet, here: str,
                limit: int, room: int, *, handled: frozenset[graph_link.Row] | set[graph_link.Row] = frozenset(),
                terminals: list[tuple[str, graph_link.Row, str]] | tuple[()] = (), total: int | None = None,
                ) -> tuple[dict[str, DNode], dict[tuple[str, str, str], DEdge], set[str], bool]:
    """The `link` nodes of a flow walk (§2): the rows of `links` whose consumer is this repository and whose
    consumer path is the file of a node the walk reached, each row passing `graph_impact.safe_row`, grouped by provider, provider
    path and key. A node and its label are rebuilt from the checked values; a sibling's store is never opened here.
    With an opener (K9d) the walk has already handled some rows at their call nodes: `handled` rows are skipped, and
    each of `terminals` (`(call key, row, label suffix)`) is a link node hung under its call node. `total` is the
    number of nodes the walk kept in all repositories (default `len(walked)`).
    Returns the nodes, the edges, the providers named, and whether `room` cut the nodes."""
    from agentflow.graph_diagram import clean

    files: dict[str, str] = {}  # a path -> the walked node there the link edge starts at: the lowest layer, then key
    for key, n in sorted(walked.items(), key=lambda kv: (layers[kv[0]], kv[0])):
        if n.kind != "call" and n.path:
            files.setdefault(n.path, key)
    rows = [r for r in links.rows if r.consumer == here and r.consumer_path in files and r.provider != here
            and r.provider in links.repos and r not in handled and _row_ok(r, links.repos)]
    entries = [(r, files[r.consumer_path], "") for r in rows] + [(row, src, suffix) for src, row, suffix in terminals]
    entries.sort(key=lambda e: (e[0].provider, e[0].provider_path, e[0].key, e[0].consumer_path, e[0].line))
    base = len(walked) if total is None else total
    nodes: dict[str, DNode] = {}
    grains: dict[tuple[str, str], list[tuple[str, bool]]] = {}
    providers: set[str] = set()
    cut = False
    for row, src, suffix in entries:
        key = f"link:{row.provider}:{row.provider_path}:{row.key}"
        layer = layers[src] + 1
        if key not in nodes:
            if len(nodes) >= room or base + len(nodes) >= limit:
                cut = True
                continue
            label = f"{graph_impact.label(links.repos[row.provider])}: {row.provider_path} {row.key}"
            nodes[key] = DNode(key, "link", clean(label, 80 - len(suffix)) + suffix, layer)
        elif layer < nodes[key].layer:
            nodes[key] = DNode(key, "link", nodes[key].label, layer)
        providers.add(row.provider)
        grains.setdefault((src, key), []).append((row.grain, row.confidence == "heuristic"))
    edges = {(src, key, "link"): DEdge(src, key, "link", ", ".join(sorted({g for g, _ in found})),
                                       all(h for _, h in found))
             for (src, key), found in sorted(grains.items())}
    return nodes, edges, providers, cut


# --- the flow view (K9b §1) ---

_STEP_KINDS = ("symbol", "file", "route")  # what a step may reach
ROUTES_MAX = 20_000  # the route nodes a call is matched against


def _get(conn: sqlite3.Connection, node_id: str) -> Node | None:
    """The node `node_id`; None when there is none, or its row cannot be read (the store is untrusted)."""
    try:
        return graph_store.node(conn, node_id)
    except graph_store.Unusable:
        return None


def _symbols_at(conn: sqlite3.Connection, path: str, cache: dict[str, list[Node]] | None = None) -> list[Node]:
    """The symbols of the file `path`, by line then id."""
    if cache is not None and path in cache:
        return cache[path]
    try:
        found = [n for n in graph_store.nodes_at(conn, path) if n.kind == "symbol"]
    except graph_store.Unusable:
        found = []
    if cache is not None:
        cache[path] = found
    return found


def _is_type(symbols: list[Node], node: Node) -> bool:
    """Whether `node` declares members: a symbol of its file is named `<node.name>.<x>`."""
    prefix = node.name + "."
    return any(s.name.startswith(prefix) for s in symbols)


def _handlers(conn: sqlite3.Connection, route_node: Node,
              cache: dict[str, list[Node]] | None) -> tuple[tuple[tuple[Node, bool], ...], bool]:
    """The handlers of a route and whether they are the walk-time handler (an inference of this answer only)."""
    edges, _ = graph_store.edges_from(conn, route_node.id, ["handled_by"])
    found: dict[str, tuple[Node, bool]] = {}
    for edge in edges:
        target = _get(conn, edge.dst)
        if target is not None:
            found[target.id] = (target, edge.confidence == "heuristic")
    if found:
        return tuple(found[key] for key in sorted(found)), False
    symbols = _symbols_at(conn, route_node.path, cache)
    holding = [s for s in symbols if s.line <= route_node.line <= s.end and not _is_type(symbols, s)]
    if holding:
        return ((min(holding, key=lambda s: (s.end - s.line, s.id)), True),), True
    below = [s for s in symbols if route_node.line < s.line <= route_node.line + HANDLER_WINDOW]
    if below:
        return ((min(below, key=lambda s: (s.line, s.id)), True),), True
    return (), False


def handlers(conn: sqlite3.Connection, route: Node) -> tuple[tuple[Node, bool], ...]:
    """`(handler, heuristic)` for a route node: the targets of its `handled_by` edges, by node id, each with its stored
    confidence; else the walk-time handler (§3), as one heuristic entry: the innermost symbol of the route's file that is
    not a type and holds the route's line (smallest span, then id), else the first symbol that starts within
    `HANDLER_WINDOW` lines below it (by line, then id); else `()`. The store is never written."""
    return _handlers(conn, route, None)[0]


def owner(conn: sqlite3.Connection, symbol: Node) -> Node | None:
    """The type that declares `symbol`: the symbol of its file named by the part of its name before the last dot; None
    for a name with no dot or no such symbol."""
    head = symbol.name.rpartition(".")[0]
    if not head:
        return None
    return next((s for s in _symbols_at(conn, symbol.path) if s.name == head), None)


@dataclass(frozen=True)
class _Step:
    edge: DEdge
    far: Node
    leaf: bool = False  # the far end takes no step out
    walker: _Out | None = None  # a crossing: the walker (repository) of `far`; `edge` then already carries final keys


class _Out:
    """One walk out: nodes kept in breadth-first order up to `max_nodes`, the distinct nodes found past that counted up
    to the hard stop, and each node's step targets, from which `cut` is read when the walk is done.

    A walk reads one repository's store, and K9d's crossing may read others. The walker made first (`root`) holds the
    one budget: `kept`, `layers`, `dropped`, `edges`, `targets`, `leaves` and `stopped` are shared by every walker of
    the walk, each keyed by `prefix + node id` (`prefix` is "" for this repository and `<member>|` for a sibling), so
    depth, `max_nodes`, the hard stop, `cut` and `more` count nodes of every repository. Everything that reads a store
    (its caches, matches and `branches`) is per walker."""

    def __init__(self, conn: sqlite3.Connection, depth: int, max_nodes: int, all_edges: bool, *,
                 root: _Out | None = None, member: str = "", label: str = "") -> None:
        self.conn = conn
        self.depth = depth
        self.max_nodes = max_nodes
        self.all_edges = all_edges
        self.limit = HARD_STOP * max_nodes
        self.root: _Out = root if root is not None else self
        self.member = member  # the workspace member this walker reads ("" until `enable` names this repository's)
        self.prefix = f"{member}|" if root is not None else ""
        self.label = label  # a sibling's `graph_impact.label`; "" for this repository
        self.cache: dict[str, list[Node]] = {}
        if root is None:
            self._stopped = False
            self.kept: dict[str, Node] = {}
            self.layers: dict[str, int] = {}
            self.dropped: set[str] = set()
            self.edges: dict[tuple[str, str, str], DEdge] = {}
            self.targets: dict[str, list[str]] = {}
            self.leaves: set[str] = set()
            self.owner: dict[str, _Out] = {}  # a kept key -> the walker whose store it was read from
            self.fallback: set[str] = set()
            self.opener: Callable[[str], sqlite3.Connection | None] | None = None
            self.links: graph_links.LinkSet | None = None
            self.here = ""
            self.opened: dict[str, _Out | None] = {}  # a provider -> its walker, or None when the opener gave no store
            self.open_count = 0
            self.handled: set[graph_link.Row] = set()  # the rows the walk dealt with at a call node
            self.terminals: list[tuple[str, graph_link.Row, str]] = []  # `(call key, row, label suffix)` for `_link_nodes`
            self.entered: dict[str, set[str]] = {}  # a gateway node's kept key -> the templates of the calls that entered it
        else:
            self.kept, self.layers, self.dropped = root.kept, root.layers, root.dropped
            self.edges, self.targets, self.leaves = root.edges, root.targets, root.leaves
            self.owner, self.fallback = root.owner, root.fallback
        self.branches: dict[str, int] = {}
        self.rows: dict[str, graph_store.FileRow | None] = {}
        self.calls: dict[str, list[tuple[str, int]]] = {}
        self.matched: dict[str, list[Node]] = {}
        self.routes: list[tuple[Node, str, str]] | None = None
        self.rpcs: list[tuple[Node, str, str, str]] | None = None
        self.route_cache: dict[str, list[Node]] = {}  # the walk in's: a path -> the route nodes of its file
        self.endpoints: dict[str, dict[str, graph_store.StoredEndpoint]] = {}  # a path -> its endpoints by node id

    @property
    def stopped(self) -> bool:
        return self.root._stopped

    @stopped.setter
    def stopped(self, value: bool) -> None:
        self.root._stopped = value

    def enable(self, opener: Callable[[str], sqlite3.Connection | None], links: graph_links.LinkSet, here: str) -> None:
        """Let the walk cross into the repositories `links` declares, which `opener` opens (K9d, Decision 1)."""
        self.opener, self.links, self.here, self.member = opener, links, here, here

    def row(self, path: str) -> graph_store.FileRow | None:
        if path not in self.rows:
            try:
                self.rows[path] = graph_store.file_row(self.conn, path)
            except sqlite3.Error:
                self.rows[path] = None
        return self.rows[path]

    def is_fallback(self, path: str) -> bool:
        """Whether the file has no call facts: another language than `CALL_FACT_LANGS`, or read coarsely (§3)."""
        row = self.row(path)
        return row is not None and (row.lang not in CALL_FACT_LANGS or is_coarse(row.version))

    def note_fallback(self, path: str) -> None:
        row = self.row(path)
        if row is not None and self.is_fallback(path):
            self.fallback.add(row.lang)

    def add(self, node: Node, layer: int) -> bool:
        """Keep `node` at `layer` if the cap allows; whether it is newly kept."""
        key = self.prefix + node.id
        if key in self.kept or key in self.dropped:
            return False
        if len(self.kept) + len(self.dropped) >= self.limit:
            self.stopped = True
            return False
        if len(self.kept) < self.max_nodes:
            self.kept[key] = node
            self.layers[key] = layer
            self.owner[key] = self
            return True
        self.dropped.add(key)
        return False

    def link_edge(self, edge: DEdge) -> None:
        key = (edge.src, edge.dst, edge.kind)
        old = self.edges.get(key)
        if old is None or (old.heuristic and not edge.heuristic):
            self.edges[key] = edge

    def link(self, src: Node, dst: Node, kind: str, heuristic: bool, label: str = "") -> None:
        self.link_edge(DEdge(self.prefix + src.id, self.prefix + dst.id, kind, label, heuristic))

    def layer_zero(self, start: Node) -> list[Node]:
        """The layer-0 nodes (§1), with the edges between them recorded."""
        out = [start]
        if start.kind == "route":
            found, inferred = _handlers(self.conn, start, self.cache)
            if inferred:
                self.note_fallback(start.path)
            for handler, heuristic in found:
                out.append(handler)
                self.link(start, handler, "handled_by", heuristic)
        elif start.kind in FILE_KINDS:
            tops = [s for s in _symbols_at(self.conn, start.path, self.cache) if "." not in s.name]
            for top in tops[: self.limit]:
                out.append(top)
                self.link(start, top, "contains", False)
        self.targets[self.prefix + start.id] = [self.prefix + n.id for n in out[1:]]
        return out

    def _member(self, typ: Node, member: str) -> Node | None:
        """`typ.<member>` in `typ`'s file, else the first one found up `typ`'s `inherits` edges within `INHERIT_DEPTH`
        levels (a type is never visited twice)."""
        seen = {typ.id}
        level = [typ]
        for depth in range(INHERIT_DEPTH + 1):
            for here in level:
                found = [s for s in _symbols_at(self.conn, here.path, self.cache) if s.name == f"{here.name}.{member}"]
                if found:
                    return min(found, key=lambda s: (s.line, s.id))
            if depth == INHERIT_DEPTH:
                break
            nxt: list[Node] = []
            for here in level:
                edges, _ = graph_store.edges_from(self.conn, here.id, ["inherits"])
                for edge in edges:
                    up = _get(self.conn, edge.dst)
                    if up is not None and up.id not in seen:
                        seen.add(up.id)
                        nxt.append(up)
            level = nxt
        return None

    def _reach(self, node: Node, kind: str) -> list[tuple[Node, bool]]:
        edges, _ = graph_store.edges_from(self.conn, node.id, [kind])
        out = []
        for edge in edges:
            far = _get(self.conn, edge.dst)
            if far is not None and far.kind in _STEP_KINDS and far.trust != "model":
                out.append((far, edge.confidence == "heuristic"))
        return out

    def route_table(self) -> list[tuple[Node, str, str]]:
        """The code routes of this repository as `(node, method, template)`: not a contract document's."""
        if self.routes is None:
            self.routes = []
            try:
                found_routes = graph_store.nodes_of(self.conn, "route", cap=ROUTES_MAX)
            except sqlite3.Error:
                found_routes = []
            for found in found_routes:
                pair = graph_http.split_key(found.name, graph_http.HTTP)
                row = self.row(found.path) if pair is not None else None
                if pair is not None and (row is None or row.lang != "openapi"):
                    self.routes.append((found, *pair))
        return self.routes

    def rpc_table(self) -> list[tuple[Node, str, str, str]]:
        """The `grpc:` routes of this repository (a proto file's and the code's) as `(node, package, service, folded
        method)`, a key that fails its grammar left out."""
        if self.rpcs is None:
            self.rpcs = []
            try:
                found_routes = graph_store.nodes_of(self.conn, "route", cap=ROUTES_MAX)
            except sqlite3.Error:
                found_routes = []
            for found in found_routes:
                if found.name.startswith(graph_http.GRPC) and rpc_path_ok(found.name[len(graph_http.GRPC):]):
                    self.rpcs.append((found, *_rpc_parts(found.name[len(graph_http.GRPC):])))
        return self.rpcs

    def _grpc_matches(self, path: str) -> list[Node]:
        """The `grpc:` routes a `grpcsvc:<path>` call reaches: the same service and method (the first letter of a method
        compared as a lower case), and the same package when the call names one. The route of the call's own path
        first, then a package match, then the rest; each by id; at most `ROUTES_PER_CALL`."""
        package, service, method = _rpc_parts(path)
        scored = []
        for found, there, name, called in self.rpc_table():
            if name != service or called != method or (package and there != package):
                continue
            scored.append((0 if found.name == graph_http.GRPC + path else 1 if package else 2, found.id, found))
        return [r for _, _, r in sorted(scored, key=lambda t: t[:2])[: graph_http.ROUTES_PER_CALL]]

    def matches(self, call: Node) -> list[Node]:
        """The routes a call node reaches, at most `ROUTES_PER_CALL`. An HTTP call is K3c's rule (the most segments
        compared first); a gRPC call is `_grpc_matches`; a message call reaches the routes named `msg:<name>`."""
        if call.id not in self.matched:
            found: list[Node] = []
            kind = _call_kind(call.name)
            if kind == "grpc":
                found = self._grpc_matches(call.name[len(GRPC_WANT):])
            elif kind == "msg":
                try:
                    found = graph_store.nodes_of(self.conn, "route", name=graph_http.MSG + call.name[len(MSG_WANT):],
                                                 cap=graph_http.ROUTES_PER_CALL)
                except sqlite3.Error:
                    found = []
            else:
                pair = graph_http.split_key(call.name, graph_http.CALL)
                scored = []
                for route_node, method, template in self.route_table() if pair is not None else ():
                    compared = graph_http.match(pair[0], pair[1], method, template)
                    if compared:
                        scored.append((-compared, route_node.id, route_node))
                found = [r for _, _, r in sorted(scored, key=lambda t: t[:2])[: graph_http.ROUTES_PER_CALL]]
            self.matched[call.id] = found
        return self.matched[call.id]

    def call_nodes(self, node: Node, symbols: list[Node]) -> list[Node]:
        """The calls stored for `node`'s file (HTTP, gRPC and message) whose line `node` is the innermost symbol holding
        (§6). A call node's id is `<want key>@<path>:<line>`."""
        if node.path not in self.calls:
            try:
                self.calls[node.path] = graph_store.calls_of(self.conn, node.path)
            except sqlite3.Error:
                self.calls[node.path] = []
        out = []
        for key, line in self.calls[node.path]:
            if not want_ok(key) or not node.line <= line <= node.end:
                continue
            holding = [s for s in symbols if s.line <= line <= s.end]
            if not holding or min(holding, key=lambda s: (s.end - s.line, s.id)).id != node.id:
                continue
            out.append(Node(f"{key}@{node.path}:{line}", "call", key, node.path, line, line, "code", "", ""))
        return out

    def steps(self, node: Node) -> list[_Step]:
        """What `node` reaches in one step, each target once (§1)."""
        if node.kind == "call":
            kind = _call_kind(node.name)
            return [_Step(DEdge(node.id, r.id, kind, kind, True), r) for r in self.matches(node)]
        if node.kind == "route":  # reached by a step: the flow goes on through its handlers
            if self.layers.get(self.prefix + node.id) == 0:
                return []
            found, inferred = _handlers(self.conn, node, self.cache)
            if inferred:
                self.note_fallback(node.path)
            return [_Step(DEdge(node.id, h.id, "handled_by", "", heuristic), h) for h, heuristic in found]
        if node.kind != "symbol":
            return []
        symbols = _symbols_at(self.conn, node.path, self.cache)
        out: dict[str, _Step] = {}

        def put(far: Node, kind: str, heuristic: bool, leaf: bool = False) -> bool:
            if far.id == node.id or far.id in out:
                return False
            out[far.id] = _Step(DEdge(node.id, far.id, kind, kind, heuristic), far, leaf)
            return True

        if not _is_type(symbols, node):
            calls = self._reach(node, "calls")
            # a `calls` edge to a route is a message or gRPC call: it is shown through its call node (below), not twice
            for far, heuristic in sorted((c for c in calls if c[0].kind != "route"),
                                         key=lambda t: _is_type(_symbols_at(self.conn, t[0].path, self.cache), t[0])):
                put(far, "calls", heuristic)
            for far, heuristic in self._reach(node, "stores"):
                put(far, "stores", heuristic, leaf=True)
            for far, heuristic in self._reach(node, "renders"):
                put(far, "renders", heuristic, leaf=far.kind in FILE_KINDS)
        for call in self.call_nodes(node, symbols):
            put(call, _call_kind(call.name), True)
        fan: dict[str, tuple[Node, bool]] = {}

        def branch(far: Node, heuristic: bool) -> None:
            old = fan.get(far.id)
            if old is None or (old[1] and not heuristic):
                fan[far.id] = (far, heuristic)

        for far, heuristic in self._reach(node, "binds"):
            branch(far, heuristic)
        home = next((s for s in symbols if s.name == node.name.rpartition(".")[0] and "." in node.name), None)
        if home is not None:
            member = node.name.rpartition(".")[2]
            for typ, heuristic in self._reach(home, "binds"):
                branch(self._member(typ, member) or typ, heuristic)
        for far, heuristic in sorted(fan.values(), key=lambda t: (t[1], t[0].id)):
            put(far, "binds", heuristic)
        if len(fan) >= 2:
            self.branches[node.id] = len(fan)
        if self.is_fallback(node.path):  # no call facts here: a mention is a step, never a proven call (§3)
            for far, _ in self._reach(node, "references"):
                if far.kind in ("symbol", "route") and put(far, "references", True):
                    self.note_fallback(node.path)
        if self.all_edges:
            for far, heuristic in self._reach(node, "inherits"):
                put(far, "inherits", heuristic)
            for far, heuristic in self._reach(node, "references"):
                put(far, "references", heuristic)
        return list(out.values())

    def _edge(self, edge: DEdge) -> DEdge:
        """`edge`, made by one of this walker's steps with store ids, under the budget's keys."""
        if not self.prefix:
            return edge
        return dataclasses.replace(edge, src=self.prefix + edge.src, dst=self.prefix + edge.dst)

    def sibling(self, provider: str) -> _Out | None:
        """The walker for `provider`'s store: this walk's own when `provider` is this repository (Decision 6), else the
        store `opener` gives, asked for once per provider and only while fewer than `SIBLINGS_MAX` are open. None when
        there is no store (the opener gave none, refused or failed, or the cap is reached)."""
        root = self.root
        if provider == root.here:
            return root
        if provider in root.opened:
            return root.opened[provider]
        if root.open_count >= SIBLINGS_MAX or root.opener is None or root.links is None:
            return None
        try:
            conn = root.opener(provider)
        except (sqlite3.Error, OSError):
            conn = None
        walker = None
        if conn is not None:
            root.open_count += 1
            walker = _Out(conn, self.depth, self.max_nodes, self.all_edges, root=root, member=provider,
                          label=graph_impact.label(root.links.repos[provider]))
        root.opened[provider] = walker
        return walker

    def _landing(self, key: str, path: str = "") -> Node | None:
        """The route this store names `key`: the first non-model `route` node, by id, whose path is a safe one (and is
        `path`, when given: two Envoy files may hold one gateway key)."""
        try:
            found = graph_store.nodes_of(self.conn, "route", name=key, cap=SIBLING_ROUTES_MAX)
        except (sqlite3.Error, graph_store.Unusable):
            return None
        return next((n for n in found if n.trust != "model" and graph_link.safe_path(n.path) and path in ("", n.path)), None)

    def endpoint(self, node: Node) -> graph_store.StoredEndpoint | None:
        """The stored endpoint of a gateway route node, or None (cached per file; a store that cannot be read has none)."""
        if node.path not in self.endpoints:
            try:
                found = graph_store.endpoints_of(self.conn, node.path)
            except sqlite3.Error:
                found = ()
            self.endpoints[node.path] = {e.node: e for e in found}
        return self.endpoints[node.path].get(node.id)

    def crossings(self, call: Node, final: bool) -> list[_Step]:
        """The steps from a call node into the repositories `links` declares for it (K9d §1): each row of this
        repository whose consumer path, grain and line are the call's, passing `graph_impact.safe_row`. A row whose
        provider has the route lands on it (`final` is the last layer: the step is still counted for `cut`); one whose
        store is missing or has no such route becomes a terminal link under the call (not on the last layer, where it
        would be a node past the depth). Each row dealt with here is not shown again by `_link_nodes`."""
        root = self.root
        links = root.links
        if root.opener is None or links is None or call.kind != "call":
            return []
        kind = _call_kind(call.name)
        grain = "message" if kind == "msg" else kind
        rows = [r for r in links.rows if r.consumer == self.member and r.consumer_path == call.path and r.grain == grain
                and r.line == call.line and r.provider != self.member and r.provider in links.repos
                and _row_ok(r, links.repos)]
        rows.sort(key=lambda r: (r.provider, r.key, r.provider_path))
        ckey = self.prefix + call.id
        template = graph_http.split_key(call.name, graph_http.CALL) if kind == "http" else None
        out: list[_Step] = []
        for row in rows:
            there = self.sibling(row.provider)
            gateway = row.key.startswith("gw:")
            landing = there._landing(row.key, row.provider_path if gateway else "") if there is not None else None
            if landing is None:
                if not final:
                    root.handled.add(row)
                    root.terminals.append((ckey, row, "" if there is None else NO_SIBLING_ROUTE))
                continue
            root.handled.add(row)
            if gateway and template is not None:  # the call's template, for the rows the gateway goes on to
                root.entered.setdefault(there.prefix + landing.id, set()).add(template[1])
            edge = DEdge(ckey, there.prefix + landing.id, "link", row.grain, row.confidence == "heuristic",
                         evidence="declared")
            out.append(_Step(edge, landing, walker=there))
        return out

    def gateway_crossings(self, node: Node, final: bool) -> list[_Step]:
        """The steps from a gateway endpoint (a `gw:` route node) into the repositories `links` declares behind it (K9d-
        topology): each row of this repository whose consumer path and line are the endpoint's, whose `via` is its key,
        of grain `http`, with a linked provider, passing `_row_ok`. When the walk entered the node from a call, only
        the routes whose template is the call's after the gateway's rewrite (`same_template`); a walk that started at
        the endpoint follows every row. Landing and terminal links are as `crossings` does them."""
        root = self.root
        links = root.links
        if root.opener is None or links is None or node.kind != "route" or not node.name.startswith("gw:"):
            return []
        stored = self.endpoint(node)
        entered = root.entered.get(self.prefix + node.id)
        if entered is not None and stored is None:
            return []
        rows = [r for r in links.rows if r.consumer == self.member and r.consumer_path == node.path and r.via == node.name
                and r.grain == "http" and r.line == node.line and r.provider != self.member and r.provider in links.repos
                and _row_ok(r, links.repos)]
        if entered is not None and stored is not None:
            ep = graph_link.GatewayEndpoint(stored.path, stored.line, stored.match, stored.prefix, stored.rewrite, stored.cluster)
            after = [graph_link.gateway_rewrite(ep, t) for t in sorted(entered)]
            rows = [r for r in rows if (pair := graph_http.split_key(r.key, graph_http.HTTP)) is not None
                    and any(graph_link.same_template(a, pair[1]) for a in after)]
        rows.sort(key=lambda r: (r.provider, r.key, r.provider_path))
        ckey = self.prefix + node.id
        out: list[_Step] = []
        for row in rows:
            there = self.sibling(row.provider)
            landing = there._landing(row.key) if there is not None else None
            if landing is None:
                if not final:
                    root.handled.add(row)
                    root.terminals.append((ckey, row, "" if there is None else NO_SIBLING_ROUTE))
                continue
            root.handled.add(row)
            edge = DEdge(ckey, there.prefix + landing.id, "link", row.grain, True, evidence="declared")
            out.append(_Step(edge, landing, walker=there))
        return out

    def run(self, start: Node) -> None:
        frontier = [(self, n) for n in self.layer_zero(start) if self.add(n, 0)]
        for layer in range(self.depth + 1):
            fresh: list[tuple[_Out, Node]] = []
            for walker, node in frontier:
                if self.stopped:
                    return
                key = walker.prefix + node.id
                if key in self.leaves:
                    continue
                steps = walker.steps(node)
                if walker.prefix:  # a sibling's node is shown only by a path that is safe to print
                    steps = [s for s in steps if graph_link.safe_path(s.far.path)]
                steps += walker.crossings(node, layer >= self.depth)
                steps += walker.gateway_crossings(node, layer >= self.depth)
                self.targets.setdefault(key, []).extend((s.walker or walker).prefix + s.far.id for s in steps)
                if layer >= self.depth:
                    continue
                for step in steps:
                    there = step.walker or walker
                    if step.leaf:
                        self.leaves.add(there.prefix + step.far.id)
                    if there.add(step.far, layer + 1):
                        fresh.append((there, step.far))
                    self.link_edge(step.edge if step.walker is not None else walker._edge(step.edge))
            frontier = fresh

    def dnodes(self, why: dict[str, tuple[Why, ...]] | None = None) -> dict[str, DNode]:
        out = {}
        for key, node in self.kept.items():
            walker = self.owner[key]
            cut = len({t for t in self.targets.get(key, ()) if t not in self.kept})
            label = (gateway_label(walker.endpoint(node), node.name) if node.kind == "route" and node.name.startswith("gw:")
                     else _flow_label(node))
            out[key] = DNode(key, node.kind, label, self.layers[key], path=node.path, line=node.line,
                             repo=walker.label, leaves=node.kind == "call" and not walker.matches(node),
                             branches=walker.branches.get(node.id, 0), cut=cut, why=(why or {}).get(key, ()))
        return out


FILE_ROUTES_MAX = 1000  # the route nodes of one file the walk in looks through for a walk-time handler


class _In(_Out):
    """One walk in (§2): the same edges backwards from the target. A step's edge keeps its real direction, so it runs
    from the far end (the caller) to the node it was found from. A route is a stop, and no call node is ever made."""

    def layer_zero(self, start: Node) -> list[Node]:
        if start.kind in FILE_KINDS:
            return super().layer_zero(start)
        out = [start]
        if start.kind == "symbol":
            symbols = _symbols_at(self.conn, start.path, self.cache)
            if _is_type(symbols, start):
                prefix = start.name + "."
                for member in [s for s in symbols if s.name.startswith(prefix)][: self.limit]:
                    out.append(member)
                    self.link(start, member, "contains", False)
        self.targets[start.id] = [n.id for n in out[1:]]
        return out

    def _sources(self, node: Node, kind: str, kinds: tuple[str, ...] = ("symbol", "file")) -> list[tuple[Node, bool]]:
        """The nodes with an edge of `kind` that ends at `node`, each with whether that edge is `heuristic`."""
        edges, _ = graph_store.edges_to(self.conn, node.id, [kind])
        out = []
        for edge in edges:
            far = _get(self.conn, edge.src)
            if far is not None and far.kind in kinds and far.trust != "model":
                out.append((far, edge.confidence == "heuristic"))
        return out

    def _routes_at(self, path: str) -> list[Node]:
        if path not in self.route_cache:
            try:
                found = [n for n in graph_store.nodes_at(self.conn, path) if n.kind == "route" and n.trust != "model"]
            except graph_store.Unusable:
                found = []
            self.route_cache[path] = found[:FILE_ROUTES_MAX]
        return self.route_cache[path]

    def steps(self, node: Node) -> list[_Step]:
        """What reaches `node` in one step, each source once (§2)."""
        out: dict[str, _Step] = {}

        def put(far: Node, kind: str, heuristic: bool) -> None:
            if far.id != node.id and far.id not in out:
                out[far.id] = _Step(DEdge(far.id, node.id, kind, kind, heuristic), far)

        if node.kind in FILE_KINDS:  # a view or a component file: whoever renders it
            for far, heuristic in self._sources(node, "renders"):
                put(far, "renders", heuristic)
            return list(out.values())
        if node.kind == "route" and node.name.startswith((graph_http.MSG, graph_http.GRPC)):
            for far, heuristic in self._sources(node, "calls", ("symbol",)):  # the methods that publish it or call it
                put(far, "calls", heuristic)
            return list(out.values())
        if node.kind != "symbol":  # an HTTP route is a stop
            return []
        symbols = _symbols_at(self.conn, node.path, self.cache)
        for kind in ("calls", "stores", "renders", "binds"):  # `binds` here is a mediator's request, or a type's binder
            for far, heuristic in self._sources(node, kind):
                put(far, kind, heuristic)
        head, _, member = node.name.rpartition(".")
        home = next((s for s in symbols if s.name == head), None) if head else None
        if home is not None:  # the interface hop, backwards: `T.m` (else `T`) for each `T` that binds `home`
            for binder, heuristic in self._sources(home, "binds", ("symbol",)):
                same = [s for s in _symbols_at(self.conn, binder.path, self.cache) if s.name == f"{binder.name}.{member}"]
                put(min(same, key=lambda s: (s.line, s.id)) if same else binder, "binds", heuristic)
        for far, heuristic in self._sources(node, "handled_by", ("route",)):
            put(far, "handled_by", heuristic)
        for found in self._routes_at(node.path):  # a route without an edge, whose walk-time handler this is
            handled, inferred = _handlers(self.conn, found, self.cache)
            for handler, heuristic in handled:
                if handler.id == node.id:
                    put(found, "handled_by", heuristic)
                    if inferred:
                        self.note_fallback(found.path)
        for far, _ in self._sources(node, "references", ("symbol",)):
            if self.is_fallback(far.path):  # a mention in a file with no call facts is a step, never a proven call
                put(far, "references", True)
                self.note_fallback(far.path)
        if self.all_edges:
            for far, heuristic in self._sources(node, "inherits"):
                put(far, "inherits", heuristic)
            for far, heuristic in self._sources(node, "references"):
                put(far, "references", heuristic)
        return list(out.values())


def _file_id(conn: sqlite3.Connection, path: str, cache: dict[str, str]) -> str:
    """The id of the `file` node of `path`, or "" when it has none."""
    if path not in cache:
        try:
            cache[path] = next((n.id for n in graph_store.nodes_at(conn, path) if n.kind == "file"), "")
        except graph_store.Unusable:
            cache[path] = ""
    return cache[path]


TESTS_SCAN_MAX = 5000  # the most distinct test pointers a walk reads before it stops counting


def _tests(conn: sqlite3.Connection, kept: dict[str, Node]) -> tuple[tuple[str, ...], int]:
    """The sources of `tests` edges that end at a kept node or at the file of one (§4), as `path:line`, distinct and
    sorted: the first `TESTS_MAX`, and how many there were (counted up to `TESTS_SCAN_MAX`)."""
    files: dict[str, str] = {}
    targets: dict[str, None] = {}
    for node in kept.values():
        if node.kind == "call":
            continue
        targets[node.id] = None
        if node.path:
            targets[_file_id(conn, node.path, files)] = None
    pointers: set[str] = set()
    for target in targets:
        if not target:
            continue
        if len(pointers) >= TESTS_SCAN_MAX:
            break
        try:
            edges, _ = graph_store.edges_to(conn, target, ["tests"])
        except sqlite3.Error:
            continue
        for edge in edges:
            far = _get(conn, edge.src)
            if far is not None and far.trust != "model":
                pointers.add(f"{far.path}:{far.line}")
    ordered = sorted(pointers)
    return tuple(ordered[:TESTS_MAX]), len(ordered)


def _why(conn: sqlite3.Connection, kept: dict[str, Node]) -> dict[str, tuple[Why, ...]]:
    """The `why` pointers of each kept node (§4, Decision 7): `graph_store.why` on the node and, for a symbol, its file,
    in the order specs, docs, decisions, items, runs, the first `WHY_PER_NODE` whose ref passes `SAFE_ID`. A route
    first gets a `contract`: another route of the same name in an OpenAPI or proto file. Nothing else of a node is
    carried."""
    files: dict[str, str] = {}
    out: dict[str, tuple[Why, ...]] = {}
    for key, node in kept.items():
        if node.kind == "call":
            continue
        found: list[Why] = []
        try:
            if node.kind == "route":
                for twin in graph_store.nodes_of(conn, "route", name=node.name, cap=WHY_TWINS_MAX):
                    row = graph_store.file_row(conn, twin.path) if twin.id != node.id else None
                    if row is not None and row.lang in CONTRACT_LANGS:
                        _take(found, "contract", f"{twin.path}:{twin.line}")
            file_id = _file_id(conn, node.path, files) if node.kind == "symbol" else ""
            groups = graph_store.why(conn, [node.id, file_id] if file_id else [node.id])
        except (sqlite3.Error, graph_store.Unusable):
            groups = {}
        for group, kind in WHY_ORDER:
            for row in groups.get(group, ([], 0))[0]:
                _take(found, kind, row.id if kind in ("item", "run") else f"{row.path}:{row.line}")
        if found:
            out[key] = tuple(found[:WHY_PER_NODE])
    return out


def _take(found: list[Why], kind: str, ref: str) -> None:
    """Add the pointer `kind` `ref` to `found` unless it is there or its ref does not pass `SAFE_ID`."""
    from agentflow.context_pack import SAFE_ID

    item = Why(kind, ref)
    if SAFE_ID.fullmatch(ref) is not None and item not in found:
        found.append(item)


def flow(conn: sqlite3.Connection, root: Target, depth: int, max_nodes: int, links: graph_links.LinkSet | None,
         here: str, *, direction: str = "out", all_edges: bool = False, why: bool = False,
         include_tests: bool = False, siblings: Callable[[str], sqlite3.Connection | None] | None = None) -> Subgraph:
    """The flow view (K9b §1): from a route its handlers, from a symbol the symbol, from a file its top-level symbols,
    then by layer what each node calls, stores, renders and binds (through the interface hop), up to `depth` and
    `max_nodes` nodes kept in breadth-first order; `more` counts what the cap dropped. With `links`, a `link` node for
    each place a file of the walk reaches into another repository of the workspace (`here` is this repository's member
    id). Stops at `HARD_STOP * max_nodes` nodes seen. `ValueError` for a `direction` not in `DIRECTIONS`; a store row
    that cannot be read is skipped. With `direction="in"` the same edges are walked backwards (§2). `tests` lists the
    tests that reach the walk (always for `in`, for `out` with `include_tests`); `why` fills each kept node's pointers.

    `siblings` (K9d, `out` only, with `links`) opens another repository's store by its member id, or gives None. A call
    node then goes on, for each row of `links` declared for it, into the provider's route and what that handles, under
    the same depth, cap and hard stop; at most `SIBLINGS_MAX` stores are opened. A sibling's node carries its own
    path and line and a label rebuilt from checked values, never `why` or tests. `here` of the result is this
    repository's label when a crossing was made."""
    if direction not in DIRECTIONS:
        raise ValueError(f"direction is one of {', '.join(DIRECTIONS)}")
    start = root.node
    if start is None:
        return Subgraph("flow", (), (), (_indexed(conn, ""),), False, direction)
    walk = (_In if direction == "in" else _Out)(conn, depth, max_nodes, all_edges)
    if siblings is not None and links is not None and direction == "out":
        walk.enable(siblings, links, here)
    walk.run(start)
    mine = {key: node for key, node in walk.kept.items() if walk.owner[key] is walk}  # not a sibling's
    nodes = walk.dnodes(_why(conn, mine) if why else None)
    tests, tests_total = _tests(conn, mine) if direction == "in" or include_tests else ((), 0)
    edges = dict(walk.edges)
    stopped = walk.stopped
    indexed = [_indexed(conn, "")]
    for provider, other in sorted(walk.opened.items()):
        if other is not None and links is not None:
            indexed.append(_indexed(other.conn, graph_impact.label(links.repos[provider])))
    if links is not None:
        extra, link_edges, providers, cut = _link_nodes(mine, walk.layers, links, here, walk.limit,
                                                        max(walk.limit - len(nodes), 0), handled=walk.handled,
                                                        terminals=walk.terminals, total=len(nodes))
        nodes.update(extra)
        edges.update(link_edges)
        stopped = stopped or cut
        for provider in sorted(providers):
            repo = links.repos[provider]
            if any(i.repo == graph_impact.label(repo) for i in indexed):
                continue
            commit = repo.commit if isinstance(repo.commit, str) else ""
            indexed.append(Indexed(graph_impact.label(repo), commit[:8] if graph_links.COMMIT.fullmatch(commit) else "",
                                   graph_impact.indexed_on(repo.built_at)))
    kept = tuple(e for k, e in sorted(edges.items()) if e.src in nodes and e.dst in nodes and e.src != e.dst)
    crossed = any(e.evidence == "declared" for e in kept)  # a crossing edge whose two ends both survived the cap
    return Subgraph("flow", tuple(nodes.values()), kept, tuple(sorted(indexed, key=lambda i: i.repo)), stopped, direction,
                    tests=tests, tests_total=tests_total, fallback=tuple(sorted(walk.fallback)), more=len(walk.dropped),
                    here=graph_impact.label(links.repos[here]) if crossed and links is not None and here in links.repos
                    else "")


class _Trace:
    """The nodes and edges of one trace walk, with the hard stop. Layers are fixed by the caller, a node keeps the first
    layer it is added at, and every label is built here from the checked parts of a node id or name."""

    def __init__(self, conn: sqlite3.Connection, limit: int, run_id: str) -> None:
        self.conn = conn
        self.limit = limit
        self.current = {"run:" + run_id} if run_id else set()
        self.nodes: dict[str, DNode] = {}
        self.edges: dict[tuple[str, str, str], DEdge] = {}
        self.stopped = False

    def label(self, node: Node) -> str:
        from agentflow.graph_diagram import clean

        if node.kind == "item":
            return clean(f"item {node.id.removeprefix('item:')}")
        if node.kind == "run":
            return clean(f"run {node.id.removeprefix('run:')}")
        if node.kind == "pr":
            return clean(f"PR #{node.id.removeprefix('pr:')}")
        if node.kind in ("file", "doc"):
            return clean(f"{node.kind} {node.path}")
        return clean(f"{node.kind} {node.name}")

    def add(self, node: Node, layer: int, *, force: bool = False) -> bool:
        """Add `node` at `layer` unless it is there already (True then) or the hard stop is reached (False)."""
        if node.id in self.nodes:
            return True
        if len(self.nodes) >= self.limit and not force:
            self.stopped = True
            return False
        self.nodes[node.id] = DNode(node.id, node.kind, self.label(node), layer, path=_path(node))
        return True

    def link(self, src: str, dst: str, kind: str, label: str = "") -> None:
        self.edges.setdefault((src, dst, kind), DEdge(src, dst, kind, label, False))

    def sources(self, node: Node, edge_kind: str, kinds: tuple[str, ...]) -> list[Node]:
        """The nodes of one of `kinds` that have an `edge_kind` edge to `node`, sorted by id; an end with no node is skipped."""
        found = [graph_store.node(self.conn, src) for src in graph_store.incoming(self.conn, node.id, [edge_kind])]
        return [n for n in found if n is not None and n.kind in kinds]

    def targets(self, node: Node, edge_kind: str, kinds: tuple[str, ...]) -> list[Node]:
        """The nodes of one of `kinds` that `node` has an `edge_kind` edge to, sorted by id."""
        found = {far.id: far for edge, far in graph_store.neighbours(self.conn, node.id, 1)
                 if edge.src == node.id and edge.kind == edge_kind and far.kind in kinds}
        return [found[key] for key in sorted(found)]

    def layer(self, parents: list[Node], edge_kind: str, kinds: tuple[str, ...], layer: int, *, out: bool) -> list[Node]:
        """One layer of the walk: from each of `parents`, the nodes at the far end of `edge_kind`, outgoing when `out`,
        else incoming. Adds each node (cut by the hard stop) and its edge, and returns the nodes the layer holds."""
        reached: dict[str, Node] = {}
        for parent in parents:
            for far in (self.targets(parent, edge_kind, kinds) if out else self.sources(parent, edge_kind, kinds)):
                if not self.add(far, layer):
                    return list(reached.values())
                reached[far.id] = far
                src, dst = (parent, far) if out else (far, parent)
                self.link(src.id, dst.id, edge_kind)
        return list(reached.values())


def _run_nodes(walk: _Trace, runs: list[Node], first: int) -> None:
    """The layers of a run's own part: its `pr` nodes (`first`) and the files it touched (`first` + 1)."""
    walk.layer(runs, "contains", ("pr",), first, out=True)
    walk.layer(runs, "touches", FILE_KINDS, first + 1, out=True)


def trace(conn: sqlite3.Connection, root: Target, max_nodes: int, *, run_id: str = "", runs: bool = True) -> Subgraph:
    """The trace view (§2, §8): the root item (layer 1), the items it depends on (0), the spec docs (2) and their
    sections and requirements (3), the plan docs (4), then with `runs` the runs that implement the item or one of those
    docs (5), their pull requests (6) and the files they touched (7). Every edge is exact. A `run` root (the run
    page's route only) is layer 1, with the docs it implements at 0, its PRs at 2 and its files at 3. A node of
    `run_id`'s run, and the PRs it contains, are marked `current`. Stops at `HARD_STOP * max_nodes` nodes."""
    walk = _Trace(conn, HARD_STOP * max_nodes, run_id)
    start = root.node
    if start is None or start.kind not in ("item", "run"):
        return Subgraph("trace", (), (), (_indexed(conn, ""),), False)
    if start.kind == "run":
        walk.add(start, 1, force=True)
        walk.layer([start], "implements", ("doc",), 0, out=True)
        _run_nodes(walk, [start], 2)
    else:
        walk.add(start, 1, force=True)
        walk.layer([start], "depends_on", ("item",), 0, out=True)
        specs = walk.layer([start], "specifies", ("doc",), 2, out=False)
        walk.layer(specs, "contains", ("section", "requirement"), 3, out=True)
        plans = walk.layer([start], "implements", ("doc",), 4, out=False)
        if runs:
            found = walk.layer([start, *specs, *plans], "implements", ("run",), 5, out=False)
            _run_nodes(walk, found, 6)
    marked = walk.current & walk.nodes.keys()
    marked |= {e.dst for e in walk.edges.values() if e.src in marked and e.kind == "contains"}  # its PRs
    nodes = tuple(dataclasses.replace(n, current=True) if n.key in marked else n for n in walk.nodes.values())
    kept = tuple(e for _, e in sorted(walk.edges.items()))
    return Subgraph("trace", nodes, kept, (_indexed(conn, ""),), walk.stopped)


def neighbours(conn: sqlite3.Connection, root: Node, max_nodes: int) -> Subgraph:
    """The neighbours view (K9v): `root` (layer 0, `current`) and its direct neighbours one hop each way over every
    edge kind (layer 1). A neighbour of `model` trust, an `answer` and a `pr` are left out, as the context pack leaves
    them out. One edge for each `(src, dst, kind, heuristic)`, its `count` the store rows it stands for. Stops adding
    nodes at `HARD_STOP * max_nodes`."""
    limit = HARD_STOP * max_nodes
    nodes: dict[str, DNode] = {root.id: DNode(root.id, root.kind, node_label(root), 0, current=True, path=_path(root),
                                              line=root.line)}
    rows: list[tuple[str, str, str, bool]] = []
    stopped = False
    for edge, far in graph_store.neighbours(conn, root.id, 1):
        if far.trust == "model" or far.kind in ("answer", "pr") or far.id == root.id:
            continue
        if far.id not in nodes:
            if len(nodes) >= limit:
                stopped = True
                continue
            nodes[far.id] = DNode(far.id, far.kind, node_label(far), 1, path=_path(far), line=far.line)
        rows.append((edge.src, edge.dst, edge.kind, edge.confidence == "heuristic"))
    counts: dict[tuple[str, str, str, bool], int] = {}
    for key in rows:
        counts[key] = counts.get(key, 0) + 1
    edges = tuple(DEdge(src, dst, kind, kind, heuristic, count=n)
                  for (src, dst, kind, heuristic), n in counts.items() if src in nodes and dst in nodes)
    return Subgraph("neighbours", tuple(nodes.values()), edges, (_indexed(conn, ""),), stopped)


STORES_MAX = 50_000  # the `stores` and `has` rows a domain walk reads


def _source(node: Node) -> str:
    return "orm" if node.kind == "symbol" else "schema" if node.kind == "table" else "state"


def _route_kind(name: str) -> str:
    return next((kind for prefix, kind in ROUTE_KINDS_BY_PREFIX if name.startswith(prefix)), "")


def _entry_label(node: Node) -> str:
    """An entry point's label, rebuilt from its checked key (a screen's key is a path, cleaned)."""
    from agentflow.graph_diagram import clean

    if node.name.startswith("screen:"):
        return clean(f"screen {node.name[len('screen:'):]}")
    return _flow_label(node)


class _Domain:
    """One domain walk: the entities and what they stand for, read once (§5)."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        from agentflow.graph_diagram import clean

        self.conn = conn
        self.ents = entities(conn)
        self.stopped = self.ents.stopped
        self.rep: dict[str, Node] = {}  # drawn key -> its node: the entity symbol, else the table or state
        self.key: dict[str, str] = {}  # store node id -> drawn key
        self.members: dict[str, list[str]] = {}  # drawn key -> the store ids whose `stores` edges are its code
        self.label: dict[str, str] = {}
        tables_of: dict[str, list[str]] = {}
        for table_id, symbol_id in self.ents.joined.items():
            tables_of.setdefault(symbol_id, []).append(table_id)
        for symbol_id, symbol in self.ents.symbols.items():
            names = sorted(self.ents.tables[t].name.removeprefix("table:") for t in tables_of.get(symbol_id, ()))
            self.rep[symbol_id] = symbol
            self.key[symbol_id] = symbol_id
            self.members[symbol_id] = [symbol_id, *sorted(tables_of.get(symbol_id, ()))]
            self.label[symbol_id] = clean(f"{symbol.name} ({', '.join(names)})" if names else symbol.name)
        for table_id, table in self.ents.tables.items():
            if table_id not in self.ents.joined or self.ents.joined[table_id] not in self.ents.symbols:
                self.rep[table_id] = table
                self.key[table_id] = table_id
                self.members[table_id] = [table_id]
                self.label[table_id] = clean(table.name.removeprefix("table:"))
            else:
                self.key[table_id] = self.ents.joined[table_id]
        for state_id, state in self.ents.states.items():
            self.rep[state_id] = state
            self.key[state_id] = state_id
            self.members[state_id] = []
            self.label[state_id] = clean(state.name)
        self.stores: dict[str, dict[str, bool]] = {}  # store id -> {source id: heuristic}
        rows, total = graph_store.edges_of(conn, "stores", STORES_MAX)
        self.stopped = self.stopped or total > STORES_MAX
        for edge in rows:
            self.stores.setdefault(edge.dst, {})[edge.src] = edge.confidence == "heuristic"
        self.has: dict[tuple[str, str], bool] = {}  # (drawn key, drawn key) -> heuristic
        rows, total = graph_store.edges_of(conn, "has", STORES_MAX)
        self.stopped = self.stopped or total > STORES_MAX
        for edge in rows:
            a, b = self.key.get(edge.src), self.key.get(edge.dst)
            if a is not None and b is not None and a != b:
                pair = (a, b)
                self.has[pair] = self.has.get(pair, True) and edge.confidence == "heuristic"
        self.files: dict[str, str] = {}

    def twin(self, state: Node) -> Node | None:
        """The symbol beside a client store's `state` node: the same name in the same file."""
        try:
            return next((n for n in graph_store.nodes_at(self.conn, state.path)
                         if n.kind == "symbol" and n.name == state.name and n.trust != "model"), None)
        except graph_store.Unusable:
            return None

    def code(self, key: str) -> list[tuple[str, str, bool]]:
        """`(source id, edge kind, heuristic)` of the code of the entity `key`: the sources of `stores` edges that end at
        it or its joined table, or, for a `state`, the callers and renderers of its twin. One row per source and kind
        (`exact` wins), sorted by source."""
        found: dict[tuple[str, str], bool] = {}
        for member in self.members.get(key, ()):
            for src, heuristic in self.stores.get(member, {}).items():
                found[(src, "stores")] = found.get((src, "stores"), True) and heuristic
        node = self.rep.get(key)
        if node is not None and node.kind == "state":
            twin = self.twin(node)
            if twin is not None:
                edges, _ = graph_store.edges_to(self.conn, twin.id, ["calls", "renders"], ENTITIES_MAX)
                for edge in edges:
                    if edge.src != twin.id:
                        found[(edge.src, edge.kind)] = edge.confidence == "heuristic"
        return [(src, kind, heuristic) for (src, kind), heuristic in sorted(found.items())]

    def count(self, key: str) -> int:
        return len({src for src, _, _ in self.code(key)})

    def file_id(self, path: str) -> str:
        return _file_id(self.conn, path, self.files)


def _code_node(conn: sqlite3.Connection, src: str) -> Node | None:
    found = graph_store.node(conn, src)
    if found is None or found.trust == "model" or found.kind not in ("symbol", "file"):
        return None
    return found


def _entry_points(walk: _Domain, code: list[Node], nodes: dict[str, DNode], edges: dict[tuple[str, str, str], DEdge]
                  ) -> None:
    """The entry points the walk in reaches from each code node (§5): a `reaches` edge from each route of a
    `DOMAIN_GROUPS` kind to the code it reaches, dashed when no path of exact hops leads there. The routes are the
    store's nodes, labelled from their checked keys."""
    order = {kind: at for at, (_, kinds) in enumerate(DOMAIN_GROUPS) for kind in kinds}
    if len(code) > DOMAIN_CODE_MAX:
        walk.stopped = True
    for node in code[:DOMAIN_CODE_MAX]:
        sub = flow(walk.conn, Target(node), DOMAIN_DEPTH, DOMAIN_WALK_NODES, None, "", direction="in")
        walk.stopped = walk.stopped or sub.stopped
        exact = {node.id}
        grew = True
        while grew:  # the nodes a path of exact hops leads from: an edge runs from the caller to the node it was found from
            grew = False
            for e in sub.edges:
                if e.dst in exact and e.src not in exact and not e.heuristic:
                    exact.add(e.src)
                    grew = True
        for dn in sorted(sub.nodes, key=lambda n: n.key):
            found = graph_store.node(walk.conn, dn.key) if dn.kind == "route" else None
            kind = _route_kind(found.name) if found is not None else ""
            if found is None or found.trust == "model" or kind not in order:
                continue
            nodes.setdefault(found.id, DNode(found.id, "route", _entry_label(found), 2, path=_path(found), line=found.line))
            edges[(found.id, node.id, "reaches")] = DEdge(found.id, node.id, "reaches", "", found.id not in exact)


def _docs(walk: _Domain, kept: list[DNode], room: int) -> tuple[list[DNode], list[DEdge], int]:
    """For each kept entity at most `WHY_PER_NODE` docs or sections that explain it or its file (`graph_store.why`, in
    the order of `WHY_ORDER`), each drawn once, with a `specifies` edge to the entity. At most `room` docs are drawn; the
    rest are counted. No doc text is read."""
    drawn: dict[str, DNode] = {}
    edges: list[DEdge] = []
    left = 0
    for entity in kept:
        if entity.key not in walk.rep:
            continue
        ids = list(walk.members.get(entity.key, [entity.key]))
        paths = {walk.rep[m].path for m in ids if m in walk.rep} | {walk.rep[entity.key].path}
        ids += [fid for fid in (walk.file_id(p) for p in sorted(paths)) if fid]
        try:
            groups = graph_store.why(walk.conn, list(dict.fromkeys(ids)))
        except (sqlite3.Error, graph_store.Unusable):
            continue
        found: dict[str, Node] = {}
        for group, _ in WHY_ORDER:
            if group not in ("specs", "docs"):
                continue
            for row in groups.get(group, ([], 0))[0]:
                if row.kind in ("doc", "section") and row.trust != "model":
                    found.setdefault(row.id, row)
        for row in list(found.values())[:WHY_PER_NODE]:
            if row.id not in drawn:
                if len(drawn) >= room:
                    left += 1
                    continue
                drawn[row.id] = DNode(row.id, row.kind, _label(row), 2, path=_path(row), line=row.line)
            edges.append(DEdge(row.id, entity.key, "specifies", "", False))
    return list(drawn.values()), edges, left


def domain(conn: sqlite3.Connection, root: Target | None, max_nodes: int, *, why: bool = False) -> Subgraph:
    """The domain view (K9e §5): the entities (every table, client store and entity class) and the `has` edges between
    them, each entity carrying `uses`, the distinct places that read or write it. With a `root`, only that entity and the entities one
    `has` away, with the root's own code, and the entry points (routes, screens, messages) the walk in reaches from that
    code, each joined to it by a `reaches` edge. `source` says where an entity comes from. With `why`, the docs that
    specify each drawn entity are nodes too. The cut keeps the root, its `has` neighbours and its code first."""
    walk = _Domain(conn)
    target = walk.key.get(root.node.id, "") if root is not None and root.node is not None else ""
    if root is not None and not target:
        return Subgraph("domain", (), (), (_indexed(conn, ""),), walk.stopped)
    if root is None:
        keys = sorted(walk.rep)
    else:
        near = {b if a == target else a for a, b in walk.has if target in (a, b)}
        keys = [target, *sorted(near)]
    nodes: dict[str, DNode] = {}
    for key in keys:
        node = walk.rep[key]
        nodes[key] = DNode(key, node.kind, walk.label[key], 0 if key == target or root is None else 1, path=_path(node),
                           line=node.line, source=_source(node), uses=walk.count(key))
    edges: dict[tuple[str, str, str], DEdge] = {}
    for (a, b), heuristic in sorted(walk.has.items()):
        if a in nodes and b in nodes:
            edges[(a, b, "has")] = DEdge(a, b, "has", "", heuristic)
    first: list[str] = []
    if root is not None:
        first = list(nodes)
    code_nodes: list[Node] = []
    for key in keys:
        if key == target:
            for src, kind, heuristic in walk.code(key):
                found = _code_node(conn, src)
                if found is None:
                    continue
                if found.id not in nodes:
                    nodes[found.id] = DNode(found.id, found.kind, clean_label(found), 1, path=_path(found), line=found.line)
                    code_nodes.append(found)
                    first.append(found.id)
                edges[(found.id, key, kind)] = DEdge(found.id, key, kind, "", heuristic)
    if root is not None:
        _entry_points(walk, code_nodes, nodes, edges)
    kept, kept_edges, more, dropped = cut(list(nodes.values()), list(edges.values()), max_nodes, first,
                                          weight={key: nodes[key].uses for key in keys})
    if why:
        entity_nodes = [n for n in kept if n.key in walk.rep]
        docs, doc_edges, left = _docs(walk, entity_nodes, max(max_nodes - len(kept), 0))
        kept.extend(docs)
        kept_edges.extend(doc_edges)
        more += left
    return Subgraph("domain", tuple(kept), tuple(kept_edges), (_indexed(conn, ""),), walk.stopped, more=more, dropped=dropped)


def clean_label(node: Node) -> str:
    """A code node's label: a symbol's name, a file's own label."""
    from agentflow.graph_diagram import clean

    return clean(node.name) if node.kind == "symbol" else _label(node)


_ROUTE_GRAINS = frozenset({"http", "grpc", "message"})
_FILE_GRAINS = frozenset({"module"})


def link_unit(row: graph_link.Row) -> tuple[str, str, str]:
    """The one thing a link row counts as, so a count means something: a provider's route (`http`, `grpc`,
    `message`: its key, not its call sites), a consumer's file (`module`) or a provider's key (`package`, `proto`).
    Reads only the row's grain, repositories, consumer path and key, and never raises."""
    grain = getattr(row, "grain", "")
    if grain in _ROUTE_GRAINS:
        return ("route", row.provider, row.key)
    if grain in _FILE_GRAINS:
        return ("file", row.consumer, row.consumer_path)
    return ("key", row.provider, row.key)


def repos(links: graph_links.LinkSet,
          declared: set[tuple[str, str]] | frozenset[tuple[str, str]] = frozenset()) -> Subgraph:
    """The repos view (§2): a `repo` node for each repository of `links` (already gated by the caller: linked members
    only, undeclared HTTP rows dropped), and one edge for each `(consumer, provider)` pair of the rows that pass
    `graph_impact.safe_row`. The edge's `grains` are each grain's count of distinct `link_unit`s (so 1023 module
    rows from 400 files are `module x400`), its label is `"module x400, package x1"`, its `count` their sum, and it
    is dashed only when every row is heuristic. `note` is empty when a surviving row has a gated grain; else `NO_CALLS_MATCHED` when a pair that was
    joined with a `workspace.calls` line and is still in `declared` (`graph_workspace.allowed_calls`, `(consumer,
    provider)` ids) matched no call; else `NO_SERVICE_LINKS`. Of a row, only its two repositories, grain and
    confidence reach the view."""
    from agentflow.graph_diagram import clean

    nodes = {f"repo:{rid}": DNode(f"repo:{rid}", "repo", clean(f"repo {graph_impact.label(repo)}"), 0)
             for rid, repo in links.repos.items()}
    groups: dict[tuple[str, str], list] = {}
    gated = False
    for row in links.rows:
        if (row.provider in links.repos and graph_impact.safe_row(row, links.repos)
                and row.consumer != row.provider):
            entry = groups.setdefault((row.consumer, row.provider), [{}, True])
            entry[0].setdefault(row.grain, set()).add(link_unit(row))
            entry[1] = entry[1] and row.confidence == "heuristic"
            gated = gated or row.grain in graph_links.GATED_GRAINS
    edges = []
    for (consumer, provider), (per_grain, heuristic) in sorted(groups.items()):
        grains = tuple(sorted((g, len(units)) for g, units in per_grain.items()))
        edges.append(DEdge(f"repo:{consumer}", f"repo:{provider}", "link",
                           clean(", ".join(f"{g} x{n}" for g, n in grains)), heuristic,
                           count=sum(n for _, n in grains), grains=grains))
    edges = tuple(edges) + _proposed_edges(links, declared)
    indexed = []
    for repo in links.repos.values():
        commit = repo.commit if isinstance(repo.commit, str) else ""
        indexed.append(Indexed(graph_impact.label(repo), commit[:8] if graph_links.COMMIT.fullmatch(commit) else "",
                               graph_impact.indexed_on(repo.built_at)))
    if gated:
        note = ""
    elif any(pair.calls and (consumer, provider) in declared for (provider, consumer), pair in links.pairs.items()):
        note = NO_CALLS_MATCHED
    else:
        note = NO_SERVICE_LINKS
    return Subgraph("repos", tuple(nodes.values()), edges, tuple(sorted(indexed, key=lambda i: i.repo)), False,
                    note=note)


def _proposed_edges(links: graph_links.LinkSet,
                    declared: set[tuple[str, str]] | frozenset[tuple[str, str]]) -> tuple[DEdge, ...]:
    """A dashed `proposed` edge for each proposal of `links` whose consumer and provider labels each name exactly one
    repository of `links` (a label two members share names none), that are two repositories, and whose
    `(consumer id, provider id)` is not in `declared`: a `workspace.calls` line already says it. It sits beside any
    declared edge of the same pair, and carries the `Proposal` itself, whose strings `graph_diagram.as_json` cleans."""
    by_label: dict[str, list[str]] = {}
    for rid, repo in links.repos.items():
        by_label.setdefault(graph_impact.label(repo), []).append(rid)
    found = []
    for proposal in links.topology.proposals:
        ends = by_label.get(proposal.consumer, []), by_label.get(proposal.provider, [])
        if len(ends[0]) != 1 or len(ends[1]) != 1 or ends[0] == ends[1] or (ends[0][0], ends[1][0]) in declared:
            continue
        found.append(DEdge(f"repo:{ends[0][0]}", f"repo:{ends[1][0]}", "link", "proposed", False, proposed=True,
                           proposal=proposal))
    return tuple(sorted(found, key=lambda e: (e.src, e.dst)))


def _group(name: str) -> str:
    from agentflow.graph_diagram import clean

    return clean(f"module {name}")
