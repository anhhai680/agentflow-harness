"""The walks behind `agentflow graph diagram` (K6, docs/agentflow-agentflow-knowledge-graph-k6-proposal.md §1).

This module holds the data types a walk returns and a diagram is built from. A walk reads the graph through
`graph_store`'s existing reads only and returns a `Subgraph`; `graph_diagram` (pure) turns that into text and JSON.
"""
from __future__ import annotations

from dataclasses import dataclass

from agentflow.graph_model import Node

VIEWS = ("repos", "module", "flow", "trace")
DEPTHS = {"module": (1, 3), "flow": (4, 8)}  # view -> (default, max); repos and trace take no depth
HARD_STOP = 10  # a walk stops at HARD_STOP * max_nodes nodes (§4)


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
