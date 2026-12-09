"""Turn a walk's `Subgraph` into a diagram, its Mermaid text and its JSON (K6 §1, §3, §4, §6 and §7).

Pure: it reads no file and no clock. Every label that reaches the Mermaid text or the JSON goes through `clean`, so
no label can close a Mermaid label or start a directive, whatever a node's name held.
"""
from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from agentflow import graph_links
from agentflow.graph_model import NODE_KINDS
from agentflow.graph_topology import EVIDENCE_MAX, Proposal
from agentflow.graph_walk import DEdge, DNode, Indexed, Subgraph

MAX_NODES = 60
MAX_NODES_LIMIT = 300

KIND_ORDER = NODE_KINDS + ("repo", "link")  # the kept order's kind rank (§4)
CLICKABLE = ("file", "doc", "package", "symbol", "route", "item", "table", "state")  # a node whose store key reaches the browser (§7)
KEY_MAX = 512
MAP_MAX_NODES = 150  # graph_view's default for repos, module and neighbours
CLUSTERS = ("dir", "links")
CLUSTER_DEPTH = 2
PROPAGATION_ROUNDS = 10
CLUSTERS_MAX = 24
CYCLE_KINDS = ("imports", "calls")
SEED_BUCKETS = (17, 60, 150, 300)
SEED_SPREAD = 12
SEED_RING = 3
REPO_ATTRS = ("id", "files", "routes", "language", "has_pack", "commit", "indexed_on",
              "links_package", "links_module", "links_proto", "links_http", "links_grpc", "links_message", "role")
LINK_ATTRS = ("provider", "provider_path", "package_path", "key", "grain", "consumer_path", "line", "confidence",
              "rows")
DIR_ATTRS = ("path", "files", "dirs")
_ATTRS = {"repo": REPO_ATTRS, "link": LINK_ATTRS, "dir": DIR_ATTRS}
_INT_ATTRS = frozenset({"files", "dirs", "routes", "links_package", "links_module", "links_proto", "links_http",
                        "links_grpc", "links_message", "line", "rows"})
_BOOL_ATTRS = frozenset({"has_pack"})
_SYNTAX = re.compile(r"[^A-Za-z0-9 _.,:/()@+=*-]+")
_RUNS = re.compile(r"_+")


@dataclass(frozen=True)
class Diagram:
    view: str
    nodes: tuple[DNode, ...]  # the kept nodes, in the kept order of §4
    ids: Mapping[str, str]  # DNode.key -> "n0", "n1", ...
    groups: tuple[tuple[str, str], ...]  # (subgraph id "s0", its cleaned label), module view only
    edges: tuple[DEdge, ...]  # both ends kept, sorted as §6 says
    layout: Mapping[str, tuple[int, int]]  # DNode.key -> (layer, order in the layer)
    more: int  # nodes cut, 0 when none
    more_plus: bool  # Subgraph.stopped
    indexed: tuple[Indexed, ...]
    target: str = ""  # the target as typed, for the header only; "" for `repos` and the run page's trace
    direction: str = ""  # a flow's walk direction ("out" or "in"); "" for every other view
    degree: Mapping[str, int] = field(default_factory=dict)  # DNode.key -> sum of `count` over the kept edges touching it
    cluster: Mapping[str, str] = field(default_factory=dict)  # DNode.key -> "c0", ...; absent when in no listed cluster
    clusters: tuple[tuple[str, str, int], ...] = ()  # (id "c0", cleaned label, more)
    cycles: frozenset[tuple[str, str]] = frozenset()  # (src, dst) of each kept CYCLE_KINDS edge inside a cycle
    seed: Mapping[str, tuple[int, int]] = field(default_factory=dict)  # DNode.key -> (x, y), centred on (0, 0)
    tests: tuple[str, ...] = ()  # the walk's `path:line` tests, for the JSON only
    tests_total: int = 0
    attrs: Mapping[str, Mapping[str, object]] = field(default_factory=dict)  # DNode.key -> a dir node's attrs (K9e)
    note: str = ""  # the repos view's fixed hint; "" for every other view


def clean(text: str, limit: int = 80) -> str:
    """The one label cleaner (§3): only `A-Z a-z 0-9 space _ . , : / ( ) @ + = * -` survive, a run of the rest is one
    `_`, and a longer text is cut to `limit` characters ending in `...`."""
    out = _RUNS.sub("_", _SYNTAX.sub("_", str(text)))
    if len(out) <= limit:
        return out
    return out[: max(limit - 3, 0)] + "..."


def _rank(kind: str) -> int:
    return KIND_ORDER.index(kind) if kind in KIND_ORDER else len(KIND_ORDER)


def _layout(kept: list[DNode], edges: list[DEdge]) -> dict[str, tuple[int, int]]:
    """Each node's (layer, order): the kept order, then one barycentre pass from layer to layer."""
    layers: dict[int, list[str]] = {}
    for n in kept:
        layers.setdefault(n.layer, []).append(n.key)
    near: dict[str, list[str]] = {n.key: [] for n in kept}
    for e in edges:
        near[e.src].append(e.dst)
        near[e.dst].append(e.src)
    layer_of = {n.key: n.layer for n in kept}
    place: dict[str, int] = {}
    above: int | None = None  # the nearest layer already placed
    for layer in sorted(layers):
        keys = layers[layer]
        if above is not None:
            mean: dict[str, float] = {}
            for i, key in enumerate(keys):
                up = [place[k] for k in near[key] if layer_of[k] == above]
                mean[key] = sum(up) / len(up) if up else float(i)
            keys = sorted(keys, key=lambda k: (mean[k], k))
        for i, key in enumerate(keys):
            place[key] = i
        above = layer
    return {n.key: (n.layer, place[n.key]) for n in kept}


def _flow_label(n: DNode) -> str:
    """A flow node's label with its K9b marks: ` (N bindings)` for two or more bound targets, ` (leaves)` for a call
    that matches no route here. The marks are fixed text and a whole number; the name is cut to leave them room."""
    marks = (f" ({n.branches} bindings)" if n.branches >= 2 else "") + (" (leaves)" if n.leaves else "")
    return clean(n.label, 80 - len(marks)) + marks


def directory(path: str) -> str:
    """A path's directory cut to its first `CLUSTER_DEPTH` segments; "." for a file at the root."""
    head = "/".join(path.rpartition("/")[0].split("/")[:CLUSTER_DEPTH])
    return head or "."


def _propagate(kept: list[DNode], edges: list[DEdge]) -> dict[str, int]:
    """Label propagation over the kept edges taken as undirected: each node starts with its kept index, and for
    `PROPAGATION_ROUNDS` rounds in kept order takes, in place, the label most of its neighbours hold (ties to the
    smallest). A node with no neighbour keeps its own."""
    index = {n.key: i for i, n in enumerate(kept)}
    near: dict[str, set[str]] = {n.key: set() for n in kept}
    for e in edges:
        if e.src != e.dst:
            near[e.src].add(e.dst)
            near[e.dst].add(e.src)
    label = dict(index)
    for _ in range(PROPAGATION_ROUNDS):
        for n in kept:
            votes: dict[int, int] = {}
            for other in near[n.key]:
                votes[label[other]] = votes.get(label[other], 0) + 1
            if votes:
                label[n.key] = min(votes, key=lambda lab: (-votes[lab], lab))
    return label


def _clusters(kept: list[DNode], edges: list[DEdge], degree: Mapping[str, int], mode: str):
    """The listed clusters (groups of 2 or more, by size then label, at most `CLUSTERS_MAX`) and each member's id."""
    groups: dict[object, list[DNode]] = {}
    if mode == "dir":
        for n in kept:
            if n.path:
                groups.setdefault(directory(n.path), []).append(n)
    else:
        label = _propagate(kept, edges)
        for n in kept:
            groups.setdefault(label[n.key], []).append(n)
    listed = sorted((g for g in groups.items() if len(g[1]) >= 2), key=lambda g: (-len(g[1]), g[0]))[:CLUSTERS_MAX]
    clusters, member = [], {}
    for i, (label, nodes) in enumerate(listed):
        name = label if mode == "dir" else max(nodes, key=lambda n: degree[n.key]).label  # max keeps the first of a tie
        clusters.append((f"c{i}", clean(str(name)), 0))
        for n in nodes:
            member[n.key] = f"c{i}"
    return tuple(clusters), member


def _with_dropped(clusters: tuple[tuple[str, str, int], ...], dropped: tuple[tuple[str, int], ...]):
    """`clusters` with each listed one's `more` set to the nodes the walk's cut dropped under its label, then the
    labels that have no listed cluster (every node of them cut), most dropped first then by label, up to
    `CLUSTERS_MAX` clusters in all."""
    count: dict[str, int] = {}
    for label, n in dropped:
        count[clean(label)] = count.get(clean(label), 0) + n
    listed = tuple((cid, label, count.get(label, 0)) for cid, label, _more in clusters)
    named = {label for _cid, label, _more in clusters}
    extra = sorted(((label, n) for label, n in count.items() if label not in named), key=lambda p: (-p[1], p[0]))
    room = max(CLUSTERS_MAX - len(listed), 0)
    return listed + tuple((f"c{len(listed) + i}", label, n) for i, (label, n) in enumerate(extra[:room]))


def _cycles(kept: list[DNode], edges: list[DEdge]) -> frozenset[tuple[str, str]]:
    """The kept `CYCLE_KINDS` edges whose ends share a strongly connected component of 2 or more nodes (iterative
    Tarjan: a hostile graph cannot reach the recursion limit)."""
    pairs = [e for e in edges if e.kind in CYCLE_KINDS]
    out: dict[str, list[str]] = {n.key: [] for n in kept}
    for e in pairs:
        out[e.src].append(e.dst)
    number: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    component: dict[str, int] = {}
    size: dict[int, int] = {}
    for root in out:
        if root in number:
            continue
        number[root] = low[root] = len(number)
        stack.append(root)
        on_stack.add(root)
        work = [(root, iter(out[root]))]
        while work:
            key, it = work[-1]
            advanced = False
            for nxt in it:
                if nxt not in number:
                    number[nxt] = low[nxt] = len(number)
                    stack.append(nxt)
                    on_stack.add(nxt)
                    work.append((nxt, iter(out[nxt])))
                    advanced = True
                    break
                if nxt in on_stack:
                    low[key] = min(low[key], number[nxt])
            if advanced:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[key])
            if low[key] == number[key]:
                cid = len(size)
                size[cid] = 0
                while True:
                    top = stack.pop()
                    on_stack.discard(top)
                    component[top] = cid
                    size[cid] += 1
                    if top == key:
                        break
    return frozenset((e.src, e.dst) for e in pairs if component[e.src] == component[e.dst] and size[component[e.src]] >= 2)


def _seeds(kept: list[DNode], clusters: tuple[tuple[str, str, int], ...], member: Mapping[str, str]):
    """Each node's start position: a pure function of its key, its cluster's place on the ring and the node count."""
    bucket = next((b for b in SEED_BUCKETS if b >= len(kept)), SEED_BUCKETS[-1])
    spread = SEED_SPREAD * math.sqrt(bucket)
    count = len(clusters)
    centre = {}
    for i, (cid, _label, _more) in enumerate(clusters):
        turn = 2 * math.pi * i / count
        centre[cid] = (SEED_RING * spread * math.cos(turn), SEED_RING * spread * math.sin(turn))
    seed = {}
    for n in kept:
        cx, cy = centre.get(member.get(n.key, ""), (0.0, 0.0))
        h = hashlib.sha256(n.key.encode("utf-8", "surrogatepass")).digest()
        angle = 2 * math.pi * int.from_bytes(h[0:4], "big") / 2**32
        radius = spread * math.sqrt(int.from_bytes(h[4:8], "big") / 2**32)
        seed[n.key] = (round(cx + radius * math.cos(angle)), round(cy + radius * math.sin(angle)))
    return seed


def build(sub: Subgraph, max_nodes: int = MAX_NODES, *, target: str = "", cluster: str = "dir") -> Diagram:
    """The cap (§4), the ids, the cleaned labels and the layout of a walk, with K9v's degree, clusters, cycles and
    seeds."""
    if cluster not in CLUSTERS:
        raise ValueError("cluster must be one of " + ", ".join(CLUSTERS))
    cleaned = [replace(n, label=_flow_label(n), group=clean(n.group)) for n in sub.nodes]
    ranked = sorted(cleaned, key=lambda n: (n.layer, _rank(n.kind), n.key))
    root_layer = 1 if sub.view == "trace" else 0  # a trace's layer 0 is the item's dependencies; the item is layer 1
    roots = sum(1 for n in ranked if n.layer <= root_layer)
    kept = ranked[: max(max_nodes, roots)]
    ids = {n.key: f"n{i}" for i, n in enumerate(kept)}
    labels = sorted({n.group for n in kept if n.group})
    groups = tuple((f"s{i}", label) for i, label in enumerate(labels))
    edges = sorted(
        (replace(e, label=clean(e.label)) for e in sub.edges if e.src in ids and e.dst in ids),
        key=lambda e: (int(ids[e.src][1:]), int(ids[e.dst][1:]), e.label, e.heuristic, e.kind),
    )
    degree = {n.key: 0 for n in kept}
    for e in edges:
        degree[e.src] += e.count
        degree[e.dst] += e.count
    clusters, member = _clusters(kept, edges, degree, cluster)
    seed = _seeds(kept, clusters, member)  # from the listed clusters only: a label with nothing drawn moves nothing
    if cluster == "dir" and sub.dropped:
        clusters = _with_dropped(clusters, sub.dropped)
    return Diagram(sub.view, tuple(kept), ids, groups, tuple(edges), _layout(kept, edges),
                   len(ranked) - len(kept) + sub.more, sub.stopped, tuple(sub.indexed), target,
                   sub.direction if sub.view == "flow" else "", degree, member, clusters, _cycles(kept, edges),
                   seed, tuple(sub.tests), sub.tests_total, dict(sub.attrs), clean(sub.note))


def _indexed_line(indexed: tuple[Indexed, ...]) -> str:
    rows = sorted(indexed, key=lambda i: i.repo)
    parts = [f"{clean(i.commit) or 'unknown'} {clean(i.indexed_on)}" for i in rows]
    if len(rows) > 1:
        parts = [f"{clean(i.repo) or 'this'} {p}" for i, p in zip(rows, parts)]
    return "%% indexed: " + ", ".join(parts)


def mermaid(d: Diagram) -> str:
    """The Mermaid text (§6): two comment lines, the graph, no click, style or directive line."""
    head = "%% agentflow graph diagram " + clean(d.view)
    if d.target:
        head += " " + clean(d.target)
    lines = [head, _indexed_line(d.indexed)]
    if d.note:
        lines.append("%% " + clean(d.note))
    lines.append("flowchart TD" if d.view == "trace" else "flowchart LR")
    group_id = {label: gid for gid, label in d.groups}

    def line(n: DNode) -> str:
        mark = f" (used in {n.uses} place{'' if n.uses == 1 else 's'})" if n.uses > 0 else ""
        return f'{d.ids[n.key]}["{clean(n.label, 80 - len(mark)) + mark}"]'

    done: set[str] = set()
    for n in d.nodes:
        gid = group_id.get(clean(n.group)) if n.group else None
        if gid is None:
            lines.append("  " + line(n))
        elif gid not in done:
            done.add(gid)
            label = clean(n.group)
            lines.append(f'  subgraph {gid}["{label}"]')
            lines.extend("    " + line(m) for m in d.nodes if m.group and group_id.get(clean(m.group)) == gid)
            lines.append("  end")
    if d.more > 0:
        lines.append(f'  more["and {d.more}{"+" if d.more_plus else ""} more"]')
    for e in d.edges:
        if e.src not in d.ids or e.dst not in d.ids:
            continue
        label = clean(e.label)
        tag = f'|"{label}"|' if label else ""
        lines.append(f"  {d.ids[e.src]} {'-.->' if e.heuristic or e.proposed else '-->'}{tag} {d.ids[e.dst]}")
    return "\n".join(lines) + "\n"


def _attrs(n: DNode, given: Mapping[str, Mapping[str, object]]) -> dict:
    """A repo, link or dir node's flat attrs: exactly the fixed keys, each value kept only if it has the key's type. A
    dir's `path` may be as long as a card's path."""
    keys = _ATTRS.get(n.kind)
    if keys is None:
        return {}
    have = given.get(n.key) or {}
    out: dict = {}
    for key in keys:
        value = have.get(key)
        if key in _INT_ATTRS:
            out[key] = value if type(value) is int else 0
        elif key in _BOOL_ATTRS:
            out[key] = value if type(value) is bool else False
        else:
            out[key] = clean(value, _path_max() if n.kind == "dir" and key == "path" else 80) if isinstance(value, str) else ""
    return out


def _path_max() -> int:
    from agentflow.graph_card import PATH_MAX  # graph_card imports this module

    return PATH_MAX


def _grains(e: DEdge) -> dict[str, int]:
    """A repos edge's per-grain counts, exact (the label is cut at 80 characters, these are not): only a known grain
    name with a positive int count (a bool is not one) survives; `{}` for every other view's edge."""
    return {g: n for g, n in sorted(e.grains) if g in graph_links.GRAINS and type(n) is int and n >= 1}


def _proposal_json(proposal: Proposal) -> dict:
    """A proposed edge's `proposal` key (K9d-topology §7): the `workspace.calls` line it proposes, at most
    `EVIDENCE_MAX` evidence lines and the command that confirms it. Every string is data of a repository and goes
    through `clean`; the arrow and the command's words are fixed text, joined after the cleaning."""
    n = clean(proposal.n)
    return {
        "n": n,
        "line": f"{clean(proposal.consumer)} -> {clean(proposal.provider)}",
        "evidence": [{"kind": clean(e.kind), "ref": clean(e.ref), "repo": clean(e.repo), "path": clean(e.path, _path_max()),
                      "line": e.line if type(e.line) is int else 0}
                     for e in proposal.evidence[:EVIDENCE_MAX]],
        "evidence_more": proposal.more if type(proposal.more) is int and proposal.more > 0 else 0,
        "command": f"agentflow graph links confirm {n}",
    }


def _edge_json(e: DEdge, d: Diagram) -> dict:
    edge = {"src": d.ids[e.src], "dst": d.ids[e.dst], "label": clean(e.label),
            "dashed": e.heuristic or e.proposed, "kind": e.kind, "count": e.count, "grains": _grains(e),
            "cycle": e.kind in CYCLE_KINDS and (e.src, e.dst) in d.cycles, "proposed": e.proposed}
    if e.proposed and e.proposal is not None:
        edge["proposal"] = _proposal_json(e.proposal)
    return edge


def as_json(d: Diagram, attrs: Mapping[str, Mapping[str, object]] | None = None) -> dict:
    """The diagram's JSON shape (§7): edges name nodes by id, and only a clickable node carries its store key. A sibling
    repository's node (`repo` not empty) carries no key whatever its kind: its id means nothing in this index.
    `attrs` is keyed by `DNode.key` and read only for `repo`, `link` and `dir` nodes, before the diagram's own."""
    given = attrs or {}
    group_id = {label: gid for gid, label in d.groups}
    nodes = []
    for n in d.nodes:
        layer, order = d.layout.get(n.key, (n.layer, 0))
        nodes.append({
            "id": d.ids[n.key],
            "key": n.key if n.kind in CLICKABLE and len(n.key) <= KEY_MAX and not n.repo else "",
            "repo": n.repo,
            "kind": n.kind,
            "label": clean(n.label),
            "layer": layer,
            "order": order,
            "group": group_id.get(clean(n.group), "") if n.group else "",
            "current": n.current,
            "leaves": n.leaves,
            "branches": n.branches,
            "cut": n.cut,
            "degree": d.degree.get(n.key, 0),
            "cluster": d.cluster.get(n.key, ""),
            "seed": list(d.seed.get(n.key, (0, 0))),
            "attrs": _attrs(n, given if given.get(n.key) else d.attrs),
            "source": n.source,
            "uses": n.uses,
            "why": [{"kind": w.kind, "ref": w.ref} for w in n.why],
        })
    return {
        "view": d.view,
        "direction": d.direction,
        "indexed": [{"repo": i.repo, "commit": i.commit, "indexed_on": i.indexed_on} for i in d.indexed],
        "nodes": nodes,
        "groups": [{"id": gid, "label": label} for gid, label in d.groups],
        "edges": [_edge_json(e, d) for e in d.edges if e.src in d.ids and e.dst in d.ids],
        "more": d.more,
        "more_plus": d.more_plus,
        "mermaid": mermaid(d),
        "clusters": [{"id": cid, "label": label, "more": more} for cid, label, more in d.clusters],
        "tests": list(d.tests),
        "tests_total": d.tests_total,
        "note": clean(d.note),
    }
