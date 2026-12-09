"""The dashboard's graph routes (K6, docs/agentflow-agentflow-knowledge-graph-k6-proposal.md §7 and §8).

`diagram` answers `GET /api/graph`, `node` answers `GET /api/graph/node`, `card` answers `GET /api/graph/card`,
`choices` answers `GET /api/graph/choices`, `run_trace` answers `GET /api/runs/<id>/trace` and `info` gives the `graph`
flags of `GET /api/info`. Each takes one repository and its config and returns `(status, body)`; the server only sends
it. A parameter is checked before anything is read, a target is only ever a lookup in the index, and an answer carries no
key of another repository and no path of this machine (`graph_diagram.as_json` blanks a link or repo node's key).
"""
from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

from agentflow import (
    graph_card,
    graph_choices,
    graph_diagram,
    graph_http,
    graph_impact,
    graph_links,
    graph_refresh,
    graph_refresh_run,
    graph_report,
    graph_runs,
    graph_store,
    graph_walk,
    graph_workspace,
    pack,
)
from agentflow.config import Config
from agentflow.context_pack import SAFE_ID
from agentflow.graph_choices import Aggregate
from agentflow.graph_impact import indexed_on
from agentflow.graph_link import Row
from agentflow.graph_model import EDGE_KINDS, Node
from agentflow.graph_workspace import Member

OFF = "graph.enabled is off"
NO_LINKS_OFF = "cross-repository links are off (workspace.graph)"
NO_LINKS = "no links yet: run `agentflow graph build --all`"
LIVE_NOTE = "This run joins the index after it ends and the next `agentflow graph build`."
TARGET_MAX = graph_walk.TEXT_MAX
NAMES = ("view", "target", "max", "depth", "direction", "cluster", "expand", "why")
VIEWS = graph_walk.VIEWS + ("neighbours",)  # `neighbours` is a route view, not a walk
MAP_VIEWS = ("repos", "module", "neighbours", "domain")  # the views that default to `MAP_MAX_NODES` and take a `cluster`
OPTIONAL_TARGET = ("module", "domain")  # the views whose `target` may be left out (K9e §7)
WHY_VIEWS = ("flow", "domain")  # the views that take `why`
EXPAND_COUNT = f"expand may be sent at most {graph_walk.EXPAND_MAX} times"
UNKNOWN_NODE = "unknown node"
NO_NODE = "no such node in the index"
NOT_SET_UP = "not set up here"
NODE_NAMES = ("id",)
CHOICE_NAMES = ("list", "repo")
NO_REPO = "no such repository in the workspace"
NOT_SERVING = "repo must be the repository this route serves"
KEY_KINDS = ("route", "package", "table")  # the node kinds whose stored name is a key
RELATIONS_MAX = 20  # the far ends of one edge kind and side that a node's `relations` hold
CONFIDENCES = ("exact", "heuristic")
DEGREE_COUNT_MAX = 10_000  # a node's count of one edge kind (or one confidence) is cut here
FRESH_ROWS = 20  # the most index rows `freshness` lists
UNREADABLE = (graph_store.Unusable, sqlite3.Error, TypeError, ValueError, OverflowError)
AGGREGATE_S = 2.0  # the whole of one request's reads of the repositories' counts
STORE_READ_S = 0.25  # one store's share of it


def _one(query: dict[str, list[str]], name: str) -> str | None:
    """The one non-blank value sent for `name`, or None when it was sent twice or blank (or not at all)."""
    values = query.get(name) or []
    return values[0] if len(values) == 1 and values[0] != "" else None


def _whole(text: str, low: int, high: int) -> int | None:
    """`text` as a whole number in `low..high`: ASCII digits only, no sign, no exponent."""
    if not (text.isascii() and text.isdigit()):
        return None
    if len(text) > len(str(high)):  # too long to be in range; also keeps int() under its digit limit
        return None
    number = int(text)
    return number if low <= number <= high else None


def _encodable(text: str) -> bool:
    """Whether `text` is valid UTF-8 text: a lone surrogate (which no path of the index has) is not."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


@dataclass(frozen=True)
class Params:
    view: str
    target: str
    depth: int
    max_nodes: int
    direction: str
    cluster: str
    expand: tuple[str, ...] = ()  # `<dir>/` values: normalised, deduplicated, in the order sent
    why: bool = False


def _params(query: dict[str, list[str]]) -> Params | str:
    """The checked parameters of a diagram request, or the one-line reason it is refused (400). The checks run in the
    order of the K9v spec §2 and the K9e spec §7, and no browser value is echoed. Nothing here opens a store: `expand`
    is checked as text only (`graph_walk.normal_expand`), and a held directory is checked after the store opens."""
    for name in sorted(query):
        if name not in NAMES:
            return f"unknown parameter {name}"
    if "view" not in query or _one(query, "view") is None:
        return "send exactly one view"
    view = query["view"][0]
    if view not in VIEWS:
        return f"view must be one of {', '.join(VIEWS)}"
    if "depth" in query and view not in graph_walk.DEPTHS:
        return "unknown parameter depth"
    if "direction" in query and view != "flow":
        return "unknown parameter direction"
    if view == "repos" and "target" in query:
        return "the repos view takes no target"
    if "cluster" in query and view not in MAP_VIEWS:
        return f"the {view} view takes no cluster"
    if "expand" in query and view != "module":
        return f"the {view} view takes no expand"
    if "why" in query and view not in WHY_VIEWS:
        return f"the {view} view takes no why"
    target = ""
    if view != "repos" and not (view in OPTIONAL_TARGET and "target" not in query):
        found = _one(query, "target")
        if found is None:
            return "send exactly one target"
        if len(found) > TARGET_MAX:
            return f"target must be 1 to {TARGET_MAX} characters"
        target = found
    depth = 0
    if view in graph_walk.DEPTHS:
        default, high = graph_walk.DEPTHS[view]
        depth = default
        if "depth" in query:
            text = _one(query, "depth")
            depth = None if text is None else _whole(text, 1, high)
            if depth is None:
                return f"depth must be a whole number from 1 to {high}"
    max_nodes = graph_diagram.MAP_MAX_NODES if view in MAP_VIEWS else graph_diagram.MAX_NODES
    if "max" in query:
        text = _one(query, "max")
        limit = graph_diagram.MAX_NODES_LIMIT
        max_nodes = None if text is None else _whole(text, 1, limit)
        if max_nodes is None:
            return f"max must be a whole number from 1 to {limit}"
    direction = graph_walk.DIRECTIONS[0]
    if "direction" in query:
        direction = _one(query, "direction")
        if direction not in graph_walk.DIRECTIONS:  # the value is never echoed
            return f"direction must be one of {', '.join(graph_walk.DIRECTIONS)}"
    cluster = graph_diagram.CLUSTERS[0]
    if "cluster" in query:
        cluster = _one(query, "cluster")
        if cluster not in graph_diagram.CLUSTERS:
            return f"cluster must be one of {', '.join(graph_diagram.CLUSTERS)}"
    if "why" in query and _one(query, "why") != "1":
        return "why must be 1"
    expand: list[str] = []
    if "expand" in query:
        if len(query["expand"]) > graph_walk.EXPAND_MAX:
            return EXPAND_COUNT
        for value in query["expand"]:
            prefix = graph_walk.normal_expand(value)
            if prefix is None or not _encodable(prefix):
                return graph_walk.EXPAND_HELD_TEXT
            if prefix not in expand:
                expand.append(prefix)
    return Params(view, target, depth, max_nodes, direction, cluster, tuple(expand), "why" in query)


def _lookup(conn: sqlite3.Connection, text: str) -> Node | tuple[int, str]:
    """The store node a browser names by id, or `(status, message)`: 400 for a `repo:` or `link:` key (which are no
    store ids), a kind a click cannot draw and a node of `model` trust; 404 for an id the index does not hold. The text
    is only ever bound as an SQL parameter, never opened as a path, and never echoed."""
    if text.startswith(("repo:", "link:")):
        return 400, UNKNOWN_NODE
    try:
        found = graph_store.node(conn, text)
    except UnicodeEncodeError:  # a lone surrogate cannot be bound, so no node has it
        return 404, NO_NODE
    if found is None:
        return 404, NO_NODE
    if found.kind not in graph_diagram.CLICKABLE or found.trust == "model":
        return 400, UNKNOWN_NODE
    return found


def _link_attrs(links: graph_links.LinkSet | None, here: str, keys: Iterable[str]) -> dict[str, dict]:
    """The `attrs` of each link node of a flow walk named in `keys`: the checked values of its first row (by consumer
    path, line, key, provider path and grain) and the number of rows. A row is used only if its consumer is this
    repository, its provider is another member of `links`, and it passes `graph_impact.safe_row`; the provider is its
    cleaned label, never an id or a path of this machine."""
    if links is None:
        return {}
    wanted = set(keys)
    groups: dict[str, list[Row]] = {}
    for r in links.rows:
        if r.consumer == here and r.provider != here and r.provider in links.repos and graph_impact.safe_row(r, links.repos):
            key = f"link:{r.provider}:{r.provider_path}:{r.key}"
            if key in wanted:
                groups.setdefault(key, []).append(r)
    out: dict[str, dict] = {}
    for key, rows in groups.items():
        rows.sort(key=lambda r: (r.consumer_path, r.line, r.key, r.provider_path, r.grain))
        first = rows[0]
        out[key] = {"provider": graph_impact.label(links.repos[first.provider]), "provider_path": first.provider_path,
                    "package_path": first.package_path, "key": first.key, "grain": first.grain,
                    "consumer_path": first.consumer_path, "line": first.line, "confidence": first.confidence,
                    "rows": len(rows)}
    return out


def _links(repo: Path) -> tuple[graph_links.LinkSet | None, str]:
    """`(the gated links, why there are none)`: the links file only with the user's `workspace.graph` on, only the
    members that are linked now, and an HTTP row only for a pair a `workspace.calls` line declares now. The file is
    untrusted: one that cannot be read gives no links."""
    if not graph_workspace.enabled():
        return None, NO_LINKS_OFF
    try:
        links = graph_links.load(graph_links.links_path())
    except (graph_store.Unusable, sqlite3.Error, OSError, ValueError):
        return None, NO_LINKS
    if not links.repos:
        return None, NO_LINKS
    links = graph_links.restricted(links, graph_workspace.linked_ids())
    return graph_links.http_gated(links, graph_workspace.allowed_calls()), ""


def _bound(conn: sqlite3.Connection, deadline: float) -> None:
    """Interrupt a statement of `conn` once `STORE_READ_S` has passed since its first step, or the request's `deadline`
    has (a read that is interrupted raises `sqlite3.OperationalError`, which `graph_choices.aggregate` turns into
    `EMPTY`). The share is counted from the first step, so a store read late in the request still gets its own."""
    started: list[float] = []

    def stop() -> int:
        now = time.monotonic()
        if not started:
            started.append(now)
        return 1 if now > min(deadline, started[0] + STORE_READ_S) else 0

    conn.set_progress_handler(stop, 1000)


@contextmanager
def _open_stores(repo: Path, cfg: Config) -> Iterator[tuple[list[Member], dict[str, sqlite3.Connection]]]:
    """The repos list's members and their open stores: this repository first, from its own live store, then the linked
    siblings (`graph_workspace.open_linked`, which refuses and checks every store as hostile input). A member whose store
    is refused, unreadable or past the clock has no entry. The whole request is bounded by `AGGREGATE_S` and each store
    by `STORE_READ_S` (`_bound`), and every connection is closed when the block ends."""
    deadline = time.monotonic() + AGGREGATE_S
    checkout = pack.checkout_root(repo)
    own = graph_workspace.member_of(checkout)
    members, stores = [own], {}
    with ExitStack() as stack:
        try:
            conn = graph_store.open_read(graph_store.path_for(pack.state_dir(repo)), checkout=checkout)
        except UNREADABLE:
            conn = None
        if conn is not None:
            stack.callback(conn.close)
            _bound(conn, deadline)
            stores[own.id] = conn
        siblings = graph_workspace.open_linked(own.id, deadline)
        for _, conn in siblings:
            if conn is not None:
                stack.callback(conn.close)
        for member, conn in siblings:
            members.append(member)
            if conn is not None:
                _bound(conn, deadline)
                stores[member.id] = conn
        yield members, stores


def _aggregates(repo: Path, cfg: Config) -> tuple[list[Member], dict[str, Aggregate]]:
    """The members of the repos view and their `graph_choices.aggregate`, `EMPTY` for a member with no readable store.
    Nothing is read from a store but `aggregate`'s four queries."""
    with _open_stores(repo, cfg) as (members, stores):
        return members, {m.id: graph_choices.aggregate(stores[m.id]) if m.id in stores else graph_choices.EMPTY
                         for m in members}


def _repo_attrs(links: graph_links.LinkSet, members: Iterable[Member], aggs: dict[str, Aggregate]) -> dict[str, dict]:
    """The `attrs` of each `repo` node, keyed `repo:<member id>`: the member's id, whether it has a pack, its aggregate,
    its `graph_choices.role`, and for each grain of `graph_links.GRAINS` the number of distinct `graph_walk.link_unit`s
    of the rows (passing `graph_impact.safe_row`, between two repositories of `links`) where it is the consumer or the
    provider. A repository is `imported` when a `module` or `package` row names it as the provider."""
    units: dict[tuple[str, str], set] = {}
    imported: set[str] = set()
    for r in links.rows:
        if r.consumer != r.provider and r.provider in links.repos and graph_impact.safe_row(r, links.repos):
            unit = graph_walk.link_unit(r)
            for side in (r.consumer, r.provider):
                units.setdefault((side, r.grain), set()).add(unit)
            if r.grain in ("module", "package"):
                imported.add(r.provider)
    out: dict[str, dict] = {}
    for member in members:
        agg = aggs.get(member.id, graph_choices.EMPTY)
        out[f"repo:{member.id}"] = {
            "id": member.id, "has_pack": member.has_pack, "files": agg.files, "routes": agg.routes,
            "language": agg.language, "commit": agg.commit, "indexed_on": agg.indexed_on,
            "role": graph_choices.role(agg, member.id in imported),
            **{f"links_{grain}": len(units.get((member.id, grain), ())) for grain in graph_links.GRAINS},
        }
    return out


def freshness() -> dict | None:
    """The last refresh pass for the Graph tab: None with no well-formed status file, else how many indexes are current,
    whether a pass is running, the names dropped, and a row for each index that is not current (at most `FRESH_ROWS`),
    each with only its label, a short commit, its date, how far behind it is and its state: never a note or a path."""
    status = graph_refresh_run.read_status()
    if status is None:
        return None
    rows = [{"label": r.label, "commit": r.commit[: graph_report.SHA_CHARS],
             "indexed_on": indexed_on(None if r.built_at is None else int(r.built_at)), "behind": r.behind,
             "state": r.state}
            for r in status.repos if r.state not in graph_refresh.CURRENT_STATES]
    return {"running": status.running, "current": status.current, "total": len(status.repos),
            "dropped": sum(r.dropped for r in status.repos), "repos": rows[:FRESH_ROWS]}


def info(repo: Path, cfg: Config | None) -> dict:
    """`/api/info`'s `graph` value: whether this repository's graph is on, whether the repos view has links to draw, and
    the last refresh pass (`freshness`)."""
    enabled = cfg is not None and cfg.graph.enabled
    try:
        links, _ = _links(repo)
    except (OSError, ValueError, sqlite3.Error):
        links = None
    return {"enabled": bool(enabled), "repos": links is not None, "freshness": freshness()}


def diagram(repo: Path, cfg: Config | None, query: dict[str, list[str]]) -> tuple[int, dict]:
    """The answer to `GET /api/graph`: `(200, the diagram's JSON)`, `(200, {"candidates": [...]})` for a target that
    names several nodes, or `(status, {"error": message})`."""
    checked = _params(query)
    if isinstance(checked, str):
        return 400, {"error": checked}
    view, target, depth, max_nodes, direction, cluster = (checked.view, checked.target, checked.depth,
                                                          checked.max_nodes, checked.direction, checked.cluster)
    if cfg is None or not cfg.graph.enabled:
        return 409, {"error": OFF}
    attrs = None
    try:
        if view == "repos":
            links, why = _links(repo)
            if links is None:
                return 409, {"error": why}
            sub = graph_walk.repos(links, graph_workspace.allowed_calls())
            members, aggs = _aggregates(repo, cfg)  # only now: a 409 above opened no store
            return 200, graph_diagram.as_json(graph_diagram.build(sub, max_nodes, cluster=cluster),
                                              _repo_attrs(links, members, aggs))
        conn = graph_store.open_read(graph_store.path_for(pack.state_dir(repo)), checkout=pack.checkout_root(repo))
        try:
            if not graph_store.meta(conn).get("commit"):
                return 404, {"error": graph_report.NO_INDEX}
            if view == "neighbours":
                found = _lookup(conn, target)
                if isinstance(found, tuple):
                    return found[0], {"error": found[1]}
                sub = graph_walk.neighbours(conn, found, max_nodes)
            else:
                if view == "domain" and not _encodable(target):  # no entity has a lone surrogate in its name
                    return 404, {"error": graph_walk.NO_ENTITY}
                found = graph_walk.resolve(conn, view, target) if target or view not in OPTIONAL_TARGET else None
                if isinstance(found, graph_walk.Missing):
                    if view == "domain":  # the fixed text: the typed one is never echoed
                        return 404, {"error": graph_walk.NO_ENTITY}
                    return (404 if found.message.startswith("no such target") else 400), {"error": found.message}
                if isinstance(found, graph_walk.Ambiguous):
                    return 200, {"candidates": list(found.candidates)}
                if view == "module":
                    if checked.expand:
                        if found is not None and found.node is not None:
                            return 400, {"error": graph_walk.EXPAND_DIR_TEXT}
                        if not all(graph_walk.expand_held(conn, value) for value in checked.expand):
                            return 400, {"error": graph_walk.EXPAND_HELD_TEXT}
                    sub = graph_walk.module(conn, found, depth, max_nodes, expand=checked.expand)
                elif view == "domain":
                    sub = graph_walk.domain(conn, found, max_nodes, why=checked.why)
                elif view == "trace":
                    sub = graph_walk.trace(conn, found, max_nodes)
                else:
                    links, _ = _links(repo)  # off or unusable: the flow has no link nodes
                    here = graph_workspace.member_id(pack.checkout_root(repo))
                    with graph_workspace.siblings(here) as opener:  # K9d: it gives None itself inside a run
                        sub = graph_walk.flow(conn, found, depth, max_nodes, links, here, direction=direction,
                                              why=checked.why, siblings=opener)
                    attrs = _link_attrs(links, here, (n.key for n in sub.nodes if n.kind == "link"))
        finally:
            conn.close()
    except UNREADABLE:
        return 404, {"error": graph_report.NO_INDEX}  # a store that opens but cannot be read is no index
    if view in ("flow", "trace"):
        cluster = graph_diagram.CLUSTERS[0]  # these two always cluster by directory
    return 200, graph_diagram.as_json(graph_diagram.build(sub, max_nodes, target=target, cluster=cluster), attrs)


def _degrees(conn: sqlite3.Connection, node_id: str) -> tuple[dict[str, dict[str, int]], dict[str, int]]:
    """`({"in": {kind: count}, "out": {kind: count}}, {"exact": n, "heuristic": n})` of the edges at `node_id`: only the
    kinds of `EDGE_KINDS` and the two confidences are counted, each total at most `DEGREE_COUNT_MAX`, and a kind with
    no edge is left out. Two grouped reads, so a hub's thousands of edges are never fetched."""
    degree: dict[str, dict[str, int]] = {"in": {}, "out": {}}
    confidence = dict.fromkeys(CONFIDENCES, 0)
    for side, column in (("in", "dst"), ("out", "src")):
        rows = conn.execute(f"SELECT kind, confidence, COUNT(*) FROM edges WHERE {column} = ? GROUP BY kind, confidence",
                            (node_id,)).fetchall()
        for kind, how, count in sorted(rows, key=lambda row: (str(row[0]), str(row[1]))):
            if kind not in EDGE_KINDS or not isinstance(count, int):
                continue
            degree[side][kind] = min(degree[side].get(kind, 0) + count, DEGREE_COUNT_MAX)
            if how in confidence:
                confidence[how] = min(confidence[how] + count, DEGREE_COUNT_MAX)
    return degree, confidence


def _relations(conn: sqlite3.Connection, found: Node, ents: graph_walk.Entities | None) -> dict | None:
    """A node's relations (K9e §8): for a `table`, a `state` and an entity symbol (one of `ents`), its stored edges of each
    kind and side as at most `RELATIONS_MAX` far ends (kind, cleaned label, and the id only of a kind a click may draw);
    `None` for any other node. `model`-trust and `pr` far ends are dropped before the count, and `more` counts the kept
    far ends past the cap and the rows the read cap left unread."""
    if found.kind not in ("table", "state") and not (ents is not None and found.id in ents.symbols):
        return None
    sides: dict[str, dict] = {}
    for side, read in (("out", graph_store.edges_from), ("in", graph_store.edges_to)):
        kinds: dict[str, dict] = {}
        for kind in EDGE_KINDS:
            edges, total = read(conn, found.id, [kind], cap=graph_store.NEIGHBOURS_MAX)
            kept: list[tuple[str, str, Node]] = []
            for edge in edges:
                far = graph_store.node(conn, edge.dst if side == "out" else edge.src)
                if far is not None and far.trust != "model" and far.kind != "pr":
                    kept.append((graph_diagram.clean(graph_walk.node_label(far)), far.id, far))
            if kept:
                kept.sort(key=lambda item: item[:2])
                rows = [{"id": far.id if far.kind in graph_diagram.CLICKABLE else "", "kind": far.kind, "label": label}
                        for label, _, far in kept[:RELATIONS_MAX]]
                kinds[kind] = {"rows": rows, "more": len(kept) - len(rows) + total - len(edges)}
        sides[side] = kinds
    return sides


def _details(conn: sqlite3.Connection, found: Node) -> dict:
    """The details panel's model of one store node (K9v §3): only cleaned or checked values, never the node's `text`, an
    id, or a path of this machine."""
    path = found.path if not found.path.startswith("/") and graph_diagram.clean(found.path, graph_card.PATH_MAX) == found.path else ""
    line = found.line if type(found.line) is int and found.line > 0 else 0
    key = found.name if found.kind in KEY_KINDS and SAFE_ID.fullmatch(found.name) else ""
    split = graph_http.split_key(found.name, graph_http.HTTP) if found.kind == "route" else None
    degree, confidence = _degrees(conn, found.id)
    return {"id": found.id, "kind": found.kind, "label": graph_walk.node_label(found), "path": path, "line": line,
            "key": key, "signature": graph_diagram.clean(found.signature, 80) if found.kind == "symbol" else "",
            "repo": "", "indexed": asdict(graph_walk._indexed(conn, "")), "degree": degree,
            "confidence": confidence, "route": None if split is None else {"method": split[0], "template": split[1]},
            "relations": _relations(conn, found, graph_walk.entities(conn) if found.kind == "symbol" else None)}


def node(repo: Path, cfg: Config | None, query: dict[str, list[str]]) -> tuple[int, dict]:
    """The answer to `GET /api/graph/node?id=`: `(200, the node's details)` or `(status, {"error": message})`. The checks
    run in K9v §3's order and nothing a browser sent is echoed; only this repository's own store is opened, and only an
    id of a kind a click may draw (`_lookup`) is answered."""
    for name in sorted(query):
        if name not in NODE_NAMES:
            return 400, {"error": f"unknown parameter {name}"}
    text = _one(query, "id")
    if text is None:
        return 400, {"error": "send exactly one id"}
    if len(text) > TARGET_MAX:
        return 400, {"error": f"id must be 1 to {TARGET_MAX} characters"}
    if cfg is None or not cfg.graph.enabled:
        return 409, {"error": OFF}
    try:
        conn = graph_store.open_read(graph_store.path_for(pack.state_dir(repo)), checkout=pack.checkout_root(repo))
        try:
            if not graph_store.meta(conn).get("commit"):
                return 404, {"error": graph_report.NO_INDEX}
            found = _lookup(conn, text)
            if isinstance(found, tuple):
                return found[0], {"error": found[1]}
            return 200, _details(conn, found)
        finally:
            conn.close()
    except UNREADABLE:
        return 404, {"error": graph_report.NO_INDEX}


def card(repo: Path, cfg: Config | None, query: dict[str, list[str]]) -> tuple[int, dict]:
    """The answer to `GET /api/graph/card`: `(200, graph_report.card_json of this repository's card)` or
    `(status, {"error": message})`. It takes no parameter; a repository with no pack is 409 `not set up here`."""
    for name in sorted(query):
        return 400, {"error": f"unknown parameter {name}"}
    if cfg is None:
        return 409, {"error": NOT_SET_UP}
    if not cfg.graph.enabled:
        return 409, {"error": OFF}
    try:
        conn = graph_store.open_read(graph_store.path_for(pack.state_dir(repo)), checkout=pack.checkout_root(repo))
        try:
            if not graph_store.meta(conn).get("commit"):
                return 404, {"error": graph_report.NO_INDEX}
            return 200, graph_report.card_json(graph_card.card(conn, ""))
        finally:
            conn.close()
    except UNREADABLE:
        return 404, {"error": graph_report.NO_INDEX}


def choices(repo: Path, cfg: Config | None, query: dict[str, list[str]]) -> tuple[int, dict]:
    """The answer to `GET /api/graph/choices?list=NAME[&repo=ID]`: `(200, the list)` or `(status, {"error": message})`.
    The checks run in K9v §5's order and nothing a browser sent is echoed. `repos` reads this repository's store and each
    linked sibling's (`_open_stores`, for the counts only); `dirs`, `entries` and `targets` read only this repository's
    own live store, so a `repo` that names a sibling is refused before any store is opened. This repository is always a
    row of `repos`, whatever its `graph.share` says."""
    for name in sorted(query):
        if name not in CHOICE_NAMES:
            return 400, {"error": f"unknown parameter {name}"}
    listed = _one(query, "list")
    if listed is None:
        return 400, {"error": "send exactly one list"}
    if listed not in graph_choices.LISTS:
        return 400, {"error": f"list must be one of {', '.join(graph_choices.LISTS)}"}
    wanted = ""
    if listed == "repos":
        if "repo" in query:
            return 400, {"error": "the repos list takes no repo"}
    else:
        found = _one(query, "repo")
        if found is None and (listed != "entities" or "repo" in query):  # `entities` alone may leave `repo` out
            return 400, {"error": "send exactly one repo"}
        wanted = found or ""
    if cfg is None:
        return 409, {"error": NOT_SET_UP}
    if not cfg.graph.enabled:
        return 409, {"error": OFF}
    checkout = pack.checkout_root(repo)
    if listed == "repos":
        with _open_stores(repo, cfg) as (members, stores):
            return 200, graph_choices.choices(listed, stores, None, members)
    own = graph_workspace.member_id(checkout)
    if listed == "entities" and "repo" not in query:
        wanted = own
    if wanted not in {own} | graph_workspace.linked_ids():  # only the ids of the repos list, computed with no store open
        return 404, {"error": NO_REPO}
    if wanted != own:
        return 400, {"error": NOT_SERVING}
    try:
        conn = graph_store.open_read(graph_store.path_for(pack.state_dir(repo)), checkout=checkout)
        try:
            if not graph_store.meta(conn).get("commit"):
                return 404, {"error": graph_report.NO_INDEX}
            return 200, graph_choices.choices(listed, {own: conn}, None, [graph_workspace.member_of(checkout)],
                                              serving=own)
        finally:
            conn.close()
    except UNREADABLE:
        return 404, {"error": graph_report.NO_INDEX}


def run_trace(run, repo: Path, cfg: Config | None) -> tuple[int, dict]:
    """The answer to `GET /api/runs/<id>/trace`: the trace of the run's backlog item with the run's own nodes marked
    `current`, plus a `note` (empty unless the run is not in the index yet, or its item is not). The item is the run's
    `params.module`, used only when it is a plain id; a run that is in the index but has no item roots its own trace."""
    if cfg is None or not cfg.graph.enabled:
        return 409, {"error": OFF}
    try:
        conn = graph_store.open_read(graph_store.path_for(pack.state_dir(repo)), checkout=pack.checkout_root(repo))
        try:
            meta = graph_store.meta(conn)
            if not meta.get("commit"):
                return 404, {"error": graph_report.NO_INDEX}
            params = run.state.get("params")
            module = params.get("module") if isinstance(params, dict) else None
            item = None
            if isinstance(module, str) and graph_runs._PLAIN.fullmatch(module):
                item = graph_store.node(conn, "item:" + module)
            indexed_run = graph_store.node(conn, "run:" + run.id)
            note = ""
            if item is not None:
                sub = graph_walk.trace(conn, graph_walk.Target(item), graph_diagram.MAX_NODES, run_id=run.id,
                                       runs=indexed_run is not None)
                note = "" if indexed_run is not None else LIVE_NOTE
            elif indexed_run is not None:
                sub = graph_walk.trace(conn, graph_walk.Target(indexed_run), graph_diagram.MAX_NODES, run_id=run.id)
            else:
                body = _empty_trace(graph_walk._indexed(conn, ""))
                body["note"] = f"This run's item is not in the index (built {indexed_on(meta.get('built_at'))})."
                return 200, body
        finally:
            conn.close()
    except UNREADABLE:
        return 404, {"error": graph_report.NO_INDEX}
    return 200, {**graph_diagram.as_json(graph_diagram.build(sub, graph_diagram.MAX_NODES)), "note": note}


def _empty_trace(indexed: graph_walk.Indexed) -> dict:
    return {"view": "trace", "indexed": [{"repo": indexed.repo, "commit": indexed.commit,
                                          "indexed_on": indexed.indexed_on}],
            "nodes": [], "groups": [], "edges": [], "more": 0, "more_plus": False, "mermaid": "",
            "clusters": [], "tests": [], "tests_total": 0}
