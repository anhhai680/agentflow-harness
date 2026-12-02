"""The walks behind `agentflow graph diagram` (K6, docs/agentflow-agentflow-knowledge-graph-k6-proposal.md §1).

This module holds the data types a walk returns and a diagram is built from. A walk reads the graph through
`graph_store`'s existing reads only and returns a `Subgraph`; `graph_diagram` (pure) turns that into text and JSON.
"""
from __future__ import annotations

import dataclasses
import sqlite3
from dataclasses import dataclass

from agentflow import graph_http, graph_impact, graph_links, graph_store
from agentflow.doctor import printable
from agentflow.graph_model import Node

VIEWS = ("repos", "module", "flow", "trace")
DEPTHS = {"module": (1, 3), "flow": (4, 8)}  # view -> (default, max); repos and trace take no depth
HARD_STOP = 10  # a walk stops at HARD_STOP * max_nodes nodes (§4)
TEXT_MAX = 512  # the longest target text a lookup takes (§5)
CANDIDATES_MAX = 20  # the most node ids an `Ambiguous` names
MISSING_CUT = 80  # the characters of a target a `Missing` message quotes
TAKES = {"module": ("file", "doc", "package"), "flow": ("route", "symbol", "file"), "trace": ("item", "doc")}  # §5
FILE_KINDS = ("file", "doc")


@dataclass(frozen=True)
class Indexed:
    repo: str  # "" for this repository; a sibling's or a workspace member's graph_impact.label
    commit: str  # the first 8 characters of the indexed commit (checked; else "")
    indexed_on: str  # "YYYY-MM-DD" or "date unknown"


@dataclass(frozen=True)
class DNode:
    key: str  # unique in a Subgraph: the store's node id; "repo:<member id>"; "link:<provider id>:<path>:<key>"
    kind: str  # a NODE_KINDS value, "repo" or "link" ("more" is added by graph_diagram only)
    label: str  # already cleaned (§3); graph_diagram cleans it again, which changes nothing
    layer: int = 0  # the walk's distance from a root (trace: its fixed layer), used by the cap and the layout
    group: str = ""  # module view: the module's subgraph label for a node inside it, else ""
    current: bool = False  # run-page trace only (§8): the run's own `run` node and the `pr` nodes it contains


@dataclass(frozen=True)
class DEdge:
    src: str  # DNode.key
    dst: str  # DNode.key
    kind: str  # an EDGE_KINDS value, or "link" in repos and flow
    label: str  # "" or engine text such as "imports", "package x3"
    heuristic: bool  # drawn dashed


@dataclass(frozen=True)
class Subgraph:
    view: str  # a VIEWS value
    nodes: tuple[DNode, ...]  # every node the walk reached, in no particular order
    edges: tuple[DEdge, ...]  # both ends in `nodes`
    indexed: tuple[Indexed, ...]  # the indexes the walk read, sorted by repo label
    stopped: bool  # the walk hit its hard stop, so the cut count is a floor ("and N+ more")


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
    if text.startswith(("http:", "grpc:")):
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


def module(conn: sqlite3.Connection, root: Target, depth: int, max_nodes: int) -> Subgraph:
    """The module view (§2): the module's files, then by layer the files they import and the files that import or
    test them, up to `depth`, with symbol references collapsed to file level. Stops at `HARD_STOP * max_nodes`."""
    limit = HARD_STOP * max_nodes
    files, name, stopped = _roots(conn, root, limit)
    group = _group(name)
    nodes: dict[str, DNode] = {n.id: DNode(n.id, n.kind, _label(n), 0, group) for n in files}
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
            nodes[far.id] = DNode(far.id, far.kind, _label(far), layer)
            frontier.append(far)
    for src, dst in sorted(refs):
        edges.setdefault((src, dst, "references"), DEdge(src, dst, "references", "references", True))
    kept = tuple(e for k, e in sorted(edges.items()) if e.src in nodes and e.dst in nodes and e.src != e.dst)
    return Subgraph("module", tuple(nodes.values()), kept, (_indexed(conn, ""),), stopped)


def _flow_label(node: Node) -> str:
    """A flow node's label: `route <METHOD> <path>` rebuilt from the checked key (never the stored name), `symbol
    <name>`, or the file's own label."""
    from agentflow.graph_diagram import clean

    if node.kind == "route":
        text = graph_http.key_text(node.name)
        return clean(f"route {text}" if text else "route")
    if node.kind == "symbol":
        return clean(f"symbol {node.name}")
    return _label(node)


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


def _flow_roots(conn: sqlite3.Connection, start: Node) -> tuple[list[Node], list[DEdge]]:
    """The layer-0 nodes of a flow walk and the `contains` edges between them: the start; its file when it is a
    symbol or a route; and, from a file or a route, the file's symbols that reference something."""
    home = _lifted(conn, start)
    roots: dict[str, Node] = {start.id: start}
    edges: list[DEdge] = []
    if home is not None and home.id != start.id:
        roots[home.id] = home
        edges.append(DEdge(home.id, start.id, "contains", "", False))
    if home is not None and start.kind != "symbol":
        for edge, symbol in graph_store.neighbours(conn, home.id, 1):
            if edge.kind != "contains" or edge.src != home.id or symbol.kind != "symbol" or symbol.id in roots:
                continue
            if any(e.kind == "references" for e, _ in _calls_out(conn, symbol)):
                roots[symbol.id] = symbol
                edges.append(DEdge(home.id, symbol.id, "contains", "", False))
    return list(roots.values()), edges


def _link_nodes(walked: dict[str, Node], layers: dict[str, int], links: graph_links.LinkSet, here: str,
                limit: int, room: int) -> tuple[dict[str, DNode], dict[tuple[str, str, str], DEdge], set[str], bool]:
    """The `link` nodes of a flow walk (§2): the rows of `links` whose consumer is this repository and whose
    consumer path is a file the walk reached, each row passing `graph_impact.safe_row`, grouped by provider, provider
    path and key. A node and its label are rebuilt from the checked values; a sibling's store is never opened.
    Returns the nodes, the edges, the providers named, and whether `room` cut the nodes."""
    from agentflow.graph_diagram import clean

    files = {n.path: key for key, n in walked.items() if n.kind in FILE_KINDS}
    rows = [r for r in links.rows if r.consumer == here and r.consumer_path in files and r.provider != here
            and r.provider in links.repos and graph_impact.safe_row(r, links.repos)]
    rows.sort(key=lambda r: (r.provider, r.provider_path, r.key, r.consumer_path, r.line))
    nodes: dict[str, DNode] = {}
    grains: dict[tuple[str, str], list[tuple[str, bool]]] = {}
    providers: set[str] = set()
    cut = False
    for row in rows:
        key = f"link:{row.provider}:{row.provider_path}:{row.key}"
        src = files[row.consumer_path]
        layer = layers[src] + 1
        if key not in nodes:
            if len(nodes) >= room or len(walked) + len(nodes) >= limit:
                cut = True
                continue
            label = f"{graph_impact.label(links.repos[row.provider])}: {row.provider_path} {row.key}"
            nodes[key] = DNode(key, "link", clean(label), layer)
        elif layer < nodes[key].layer:
            nodes[key] = DNode(key, "link", nodes[key].label, layer)
        providers.add(row.provider)
        grains.setdefault((src, key), []).append((row.grain, row.confidence == "heuristic"))
    edges = {(src, key, "link"): DEdge(src, key, "link", ", ".join(sorted({g for g, _ in found})),
                                       all(h for _, h in found))
             for (src, key), found in sorted(grains.items())}
    return nodes, edges, providers, cut


def flow(conn: sqlite3.Connection, root: Target, depth: int, max_nodes: int, links: graph_links.LinkSet | None,
         here: str) -> Subgraph:
    """The flow view (§2): the start and its file at layer 0, then by layer what each node imports or references,
    up to `depth`; with `links`, a `link` node for each place a file of the walk reaches into another repository of
    the workspace (`here` is this repository's member id). Stops at `HARD_STOP * max_nodes` nodes."""
    limit = HARD_STOP * max_nodes
    stopped = False
    start = root.node
    if start is None:
        return Subgraph("flow", (), (), (_indexed(conn, ""),), False)
    roots, contains = _flow_roots(conn, start)
    walked: dict[str, Node] = {n.id: n for n in roots[:limit]}
    stopped = len(roots) > limit
    layers = {key: 0 for key in walked}
    edges: dict[tuple[str, str, str], DEdge] = {(e.src, e.dst, e.kind): e for e in contains}
    frontier = [n for n in roots if n.id in walked]
    for layer in range(1, depth + 1):
        found: dict[str, Node] = {}
        for node in frontier:
            for edge, far in _calls_out(conn, node):
                edges.setdefault((edge.src, edge.dst, edge.kind), edge)
                if far.id not in walked:
                    found.setdefault(far.id, far)
        frontier = []
        for far in sorted(found.values(), key=lambda n: n.id):
            if len(walked) >= limit:
                stopped = True
                break
            walked[far.id] = far
            layers[far.id] = layer
            frontier.append(far)
    nodes = {key: DNode(key, n.kind, _flow_label(n), layers[key]) for key, n in walked.items()}
    indexed = [_indexed(conn, "")]
    if links is not None:
        extra, link_edges, providers, cut = _link_nodes(walked, layers, links, here, limit, max(limit - len(nodes), 0))
        nodes.update(extra)
        edges.update(link_edges)
        stopped = stopped or cut
        for provider in sorted(providers):
            repo = links.repos[provider]
            commit = repo.commit if isinstance(repo.commit, str) else ""
            indexed.append(Indexed(graph_impact.label(repo), commit[:8] if graph_links.COMMIT.fullmatch(commit) else "",
                                   graph_impact.indexed_on(repo.built_at)))
    kept = tuple(e for k, e in sorted(edges.items()) if e.src in nodes and e.dst in nodes and e.src != e.dst)
    return Subgraph("flow", tuple(nodes.values()), kept, tuple(sorted(indexed, key=lambda i: i.repo)), stopped)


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
        self.nodes[node.id] = DNode(node.id, node.kind, self.label(node), layer)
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


def repos(links: graph_links.LinkSet) -> Subgraph:
    """The repos view (§2): a `repo` node for each repository of `links` (already gated by the caller: linked members
    only, undeclared HTTP rows dropped), and one edge for each `(consumer, provider, grain, confidence)` group of the
    rows that pass `graph_impact.safe_row`, labelled `<grain> x<count>` and dashed when heuristic. Of a row, only its
    two repositories, grain and confidence reach the view."""
    from agentflow.graph_diagram import clean

    nodes = {f"repo:{rid}": DNode(f"repo:{rid}", "repo", clean(f"repo {graph_impact.label(repo)}"), 0)
             for rid, repo in links.repos.items()}
    groups: dict[tuple[str, str, str, str], int] = {}
    for row in links.rows:
        if (row.provider in links.repos and graph_impact.safe_row(row, links.repos)
                and row.consumer != row.provider):
            key = (row.consumer, row.provider, row.grain, row.confidence)
            groups[key] = groups.get(key, 0) + 1
    edges = tuple(DEdge(f"repo:{consumer}", f"repo:{provider}", "link", f"{grain} x{count}", confidence == "heuristic")
                  for (consumer, provider, grain, confidence), count in sorted(groups.items()))
    indexed = []
    for repo in links.repos.values():
        commit = repo.commit if isinstance(repo.commit, str) else ""
        indexed.append(Indexed(graph_impact.label(repo), commit[:8] if graph_links.COMMIT.fullmatch(commit) else "",
                               graph_impact.indexed_on(repo.built_at)))
    return Subgraph("repos", tuple(nodes.values()), edges, tuple(sorted(indexed, key=lambda i: i.repo)), False)


def _group(name: str) -> str:
    from agentflow.graph_diagram import clean

    return clean(f"module {name}")
