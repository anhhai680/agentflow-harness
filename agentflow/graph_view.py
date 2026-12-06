"""The dashboard's graph routes (K6, docs/agentflow-agentflow-knowledge-graph-k6-proposal.md §7 and §8).

`diagram` answers `GET /api/graph`, `run_trace` answers `GET /api/runs/<id>/trace` and `info` gives the `graph` flags of
`GET /api/info`. Each takes one repository and its config and returns `(status, body)`; the server only sends it. A
parameter is checked before anything is read, a target is only ever a lookup in the index, and an answer carries no
key of another repository and no path of this machine (`graph_diagram.as_json` blanks a link or repo node's key).
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from agentflow import (
    graph_diagram,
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
from agentflow.graph_impact import indexed_on

OFF = "graph.enabled is off"
NO_LINKS_OFF = "cross-repository links are off (workspace.graph)"
NO_LINKS = "no links yet: run `agentflow graph build --all`"
LIVE_NOTE = "This run joins the index after it ends and the next `agentflow graph build`."
TARGET_MAX = graph_walk.TEXT_MAX
NAMES = ("view", "target", "max", "depth", "direction")
FRESH_ROWS = 20  # the most index rows `freshness` lists
UNREADABLE = (graph_store.Unusable, sqlite3.Error, TypeError, ValueError, OverflowError)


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


def _params(query: dict[str, list[str]]) -> tuple[str, str, int, int, str] | str:
    """`(view, target, depth, max_nodes, direction)` of a diagram request, or the one-line reason it is refused (400)."""
    for name in sorted(query):
        if name not in NAMES:
            return f"unknown parameter {name}"
    if "view" not in query or _one(query, "view") is None:
        return "send exactly one view"
    view = query["view"][0]
    if view not in graph_walk.VIEWS:
        return f"view must be one of {', '.join(graph_walk.VIEWS)}"
    if "depth" in query and view not in graph_walk.DEPTHS:
        return "unknown parameter depth"
    if "direction" in query and view != "flow":
        return "unknown parameter direction"
    target = ""
    if view == "repos":
        if "target" in query:
            return "the repos view takes no target"
    else:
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
    max_nodes = graph_diagram.MAX_NODES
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
    return view, target, depth, max_nodes, direction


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
    view, target, depth, max_nodes, direction = checked
    if cfg is None or not cfg.graph.enabled:
        return 409, {"error": OFF}
    try:
        if view == "repos":
            links, why = _links(repo)
            if links is None:
                return 409, {"error": why}
            sub = graph_walk.repos(links)
            return 200, graph_diagram.as_json(graph_diagram.build(sub, max_nodes))
        conn = graph_store.open_read(graph_store.path_for(pack.state_dir(repo)), checkout=pack.checkout_root(repo))
        try:
            if not graph_store.meta(conn).get("commit"):
                return 404, {"error": graph_report.NO_INDEX}
            found = graph_walk.resolve(conn, view, target)
            if isinstance(found, graph_walk.Missing):
                return (404 if found.message.startswith("no such target") else 400), {"error": found.message}
            if isinstance(found, graph_walk.Ambiguous):
                return 200, {"candidates": list(found.candidates)}
            if view == "module":
                sub = graph_walk.module(conn, found, depth, max_nodes)
            elif view == "trace":
                sub = graph_walk.trace(conn, found, max_nodes)
            else:
                links, _ = _links(repo)  # off or unusable: the flow has no link nodes
                here = graph_workspace.member_id(pack.checkout_root(repo))
                with graph_workspace.siblings(here) as opener:  # K9d: it gives None itself inside a run
                    sub = graph_walk.flow(conn, found, depth, max_nodes, links, here, direction=direction,
                                          siblings=opener)
        finally:
            conn.close()
    except UNREADABLE:
        return 404, {"error": graph_report.NO_INDEX}  # a store that opens but cannot be read is no index
    return 200, graph_diagram.as_json(graph_diagram.build(sub, max_nodes, target=target))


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
            "nodes": [], "groups": [], "edges": [], "more": 0, "more_plus": False, "mermaid": ""}
