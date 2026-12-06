"""Turn a walk's `Subgraph` into a diagram, its Mermaid text and its JSON (K6 §1, §3, §4, §6 and §7).

Pure: it reads no file and no clock. Every label that reaches the Mermaid text or the JSON goes through `clean`, so
no label can close a Mermaid label or start a directive, whatever a node's name held.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace

from agentflow.graph_model import NODE_KINDS
from agentflow.graph_walk import DEdge, DNode, Indexed, Subgraph

MAX_NODES = 60
MAX_NODES_LIMIT = 300

KIND_ORDER = NODE_KINDS + ("repo", "link")  # the kept order's kind rank (§4)
CLICKABLE = ("file", "doc", "package", "symbol", "route", "item")  # a node whose store key reaches the browser (§7)
KEY_MAX = 512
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


def build(sub: Subgraph, max_nodes: int = MAX_NODES, *, target: str = "") -> Diagram:
    """The cap (§4), the ids, the cleaned labels and the layout of a walk."""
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
    return Diagram(sub.view, tuple(kept), ids, groups, tuple(edges), _layout(kept, edges),
                   len(ranked) - len(kept) + sub.more, sub.stopped, tuple(sub.indexed), target,
                   sub.direction if sub.view == "flow" else "")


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
    lines = [head, _indexed_line(d.indexed), "flowchart TD" if d.view == "trace" else "flowchart LR"]
    group_id = {label: gid for gid, label in d.groups}

    def line(n: DNode) -> str:
        return f'{d.ids[n.key]}["{clean(n.label)}"]'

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
        lines.append(f"  {d.ids[e.src]} {'-.->' if e.heuristic else '-->'}{tag} {d.ids[e.dst]}")
    return "\n".join(lines) + "\n"


def as_json(d: Diagram) -> dict:
    """The diagram's JSON shape (§7): edges name nodes by id, and only a clickable node carries its store key. A sibling
    repository's node (`repo` not empty) carries no key whatever its kind: its id means nothing in this index."""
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
        })
    return {
        "view": d.view,
        "direction": d.direction,
        "indexed": [{"repo": i.repo, "commit": i.commit, "indexed_on": i.indexed_on} for i in d.indexed],
        "nodes": nodes,
        "groups": [{"id": gid, "label": label} for gid, label in d.groups],
        "edges": [{"src": d.ids[e.src], "dst": d.ids[e.dst], "label": clean(e.label), "dashed": e.heuristic}
                  for e in d.edges if e.src in d.ids and e.dst in d.ids],
        "more": d.more,
        "more_plus": d.more_plus,
        "mermaid": mermaid(d),
    }
