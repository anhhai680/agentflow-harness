"""Read an Envoy route table (YAML or JSON) into `Endpoint` facts, in the parser worker.

The file is untrusted repository text, so this module only reads it: it never follows anything the file names, never
expands a YAML alias (`graph_yaml` counts those and skips them), and writes down names only. A `.json` name goes to
`json.loads` (a `ValueError`, `RecursionError` or `MemoryError` is `malformed`); any other name goes to
`graph_yaml.scan`, which reads only the keys asked for below.

What is read, and nothing else:

    static_resources.listeners[].filter_chains[].filters[].(typed_config|config).route_config.virtual_hosts[].routes[]
        .match.(prefix | path | path_separated_prefix | safe_regex)   (a regex is counted, never read)
        .route.(cluster | prefix_rewrite | weighted_clusters | cluster_header | regex_rewrite)   (the last three only counted)
        .redirect | .direct_response                                   (counted)

It never reads `domains`, `clusters` and their addresses, `address`, `socket_address`, ports, TLS, headers or any other
filter, and a note carries a count, never a value from the file. A walk of a JSON tree goes down this fixed path of 13
steps (below `graph_yaml.MAX_DEPTH`) one level at a time, and never recurses into what it does not read.

Each route gives at most one `Endpoint`. Its `match` is `prefix`, `path` or `sep`, its `prefix` and `rewrite` are in the
key form of `graph_model.route_template` (`graph_model.endpoint_prefix_ok`): no `{` or `:` in Envoy's value, a trailing
`/` dropped, a segment that looks like a token written `:` (`graph_http.token_safe`), `prefix_rewrite: /` kept as the
root. A `cluster` is kept only when it fits `graph_model.CLUSTER_NAME` (no dot, so no host or address) and is not
token-shaped. Its `line` is the line of the route's `match` key (a JSON route's line is looked up by a bounded text
search, and is 1 when the search cannot tell which `"match"` is which).

Notes (`<name>: <n>` where counted, in `graph_model.ENVOY_NOTES` order, then `graph_yaml`'s `yaml_*`): `not_envoy` (no
`static_resources`) and `malformed` (bare names, as `graph_openapi` writes them), `routes_regex`, `rewrite_regex`,
`routes_no_cluster` (a route with no `route.cluster`: weighted clusters, a cluster header, a redirect, a direct
response), `cluster_skipped`, `prefix_skipped` (a match with no path key, or a value the grammar refuses), `endpoints_shadowed`
(a later route with the same `match` and `prefix`: Envoy takes the first), `endpoints_cut` (past `MAX_ENDPOINTS`) and
`rds_skipped` (a dynamic route config). A route drops for the first reason found, in that order.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from agentflow import graph_http, graph_yaml
from agentflow.graph_model import CLUSTER_NAME, ENVOY_NOTES, MAX_ROUTES, Endpoint, Facts, empty, endpoint_prefix_ok

LANG = "envoy"
MAX_ENDPOINTS = MAX_ROUTES
MAX_ITEMS = 12 * MAX_ROUTES  # items the YAML reader reports: a route is usually five (its entry, `match`, a path key, `route`, `cluster`)
_SPINE = (
    "static_resources", "listeners", int, "filter_chains", int, "filters", int, ("typed_config", "config"), ("route_config", "rds"),
    "virtual_hosts", int, "routes", int,
)  # the keys down to one route, and where a sequence entry stands (an `int`)
_ROUTE_KEYS = ("match", "route", "redirect", "direct_response")
_LEAVES = {
    "match": ("prefix", "path", "path_separated_prefix", "safe_regex"),
    "route": ("cluster", "weighted_clusters", "cluster_header", "prefix_rewrite", "regex_rewrite"),
}
_MATCHES = {"match.prefix": "prefix", "match.path": "path", "match.path_separated_prefix": "sep", "match.safe_regex": "regex"}
_BARE = ("not_envoy", "malformed")  # notes written as a bare name, by themselves
_MATCH_KEY = re.compile(r'"match"\s*:')


@dataclass
class _Route:
    """The keys one route had on the read path, in file order: `match.prefix` and the like, to a scalar or None."""

    keys: dict[str, str | None] = field(default_factory=dict)
    line: int = 1


def extract(path: str, data: bytes) -> Facts:
    """Read one Envoy file into endpoint facts."""
    try:
        src = data.decode("utf-8-sig")
        is_json = path.lower().endswith(".json")
        read = _json_routes(src) if is_json else _yaml_routes(src)
    except (UnicodeDecodeError, ValueError, RecursionError, MemoryError):
        return empty(LANG, "malformed")
    if read is None:
        return empty(LANG, "malformed")
    if read.routes is None:
        return empty(LANG, "not_envoy")
    counts = dict.fromkeys(ENVOY_NOTES, 0)
    counts["rds_skipped"] = read.rds
    endpoints: list[Endpoint] = []
    seen: set[tuple[str, str]] = set()
    for route in read.routes:
        found = _judge(route)
        if isinstance(found, str):
            counts[found] += 1
        elif (found.match, found.prefix) in seen:
            counts["endpoints_shadowed"] += 1
        elif len(endpoints) >= MAX_ENDPOINTS:
            counts["endpoints_cut"] += 1
        else:
            seen.add((found.match, found.prefix))
            endpoints.append(found)
    notes = tuple(f"{name}: {counts[name]}" for name in ENVOY_NOTES if counts[name] and name not in _BARE) + read.notes
    return Facts(lang=LANG, endpoints=tuple(endpoints), notes=notes)


# --- one route to one endpoint ---


def _value(value: str | None, *, root: bool) -> str | None:
    """A prefix or rewrite as a key template, or None when the grammar refuses it."""
    if not isinstance(value, str) or "{" in value or ":" in value:
        return None
    template = "/" if value.strip("/") == "" and value else value.rstrip("/")
    if not template.startswith("/"):
        return None
    template = graph_http.token_safe(template)
    return template if endpoint_prefix_ok(template, root=root) else None


def _judge(route: _Route) -> Endpoint | str:
    """The endpoint of a route, or the name of the note that says why it gives none."""
    keys = route.keys
    matched = next((k for k in keys if k in _MATCHES), "")
    kind = _MATCHES.get(matched, "")
    if kind == "regex":
        return "routes_regex"
    if "route.regex_rewrite" in keys:
        return "rewrite_regex"
    if "route.cluster" not in keys:
        return "routes_no_cluster"
    cluster = keys["route.cluster"]
    if not isinstance(cluster, str) or not CLUSTER_NAME.fullmatch(cluster) or graph_http.token_shaped(cluster):
        return "cluster_skipped"
    prefix = _value(keys[matched], root=False) if kind else None
    if prefix is None:
        return "prefix_skipped"
    rewrite = ""
    if "route.prefix_rewrite" in keys:
        given = keys["route.prefix_rewrite"]
        if given != "":  # an empty rewrite is none
            rewrite = _value(given, root=True) or ""
            if not rewrite:
                return "prefix_skipped"
    return Endpoint(kind, prefix, rewrite, cluster, route.line)


@dataclass
class _Read:
    routes: list[_Route] | None  # None: the file has no `static_resources`
    rds: int = 0
    notes: tuple[str, ...] = ()


# --- YAML ---


def _wanted(path: graph_yaml.Path) -> bool:
    """Whether the YAML reader should report (and go below) a path."""
    n = len(path)
    if n > 15:
        return False
    for step, got in zip(_SPINE, path):
        if step is int:
            ok = isinstance(got, int)
        elif isinstance(step, tuple):
            ok = got in step
        else:
            ok = got == step
        if not ok:
            return False
    if n >= 10 and path[8] != "route_config":  # a dynamic route config (`rds`) is counted at its key, never read
        return False
    if n == 14:
        return path[13] in _ROUTE_KEYS
    if n == 15:
        return path[14] in _LEAVES.get(path[13], ())
    return True


def _yaml_routes(src: str) -> _Read | None:
    scan = graph_yaml.scan(src, _wanted, MAX_ITEMS)
    if scan.malformed:
        return None
    envoy, rds = False, 0
    routes: list[_Route] = []
    for item in scan.items:
        p, n = item.path, len(item.path)
        if n == 1:
            envoy = True
        elif n == 9 and p[8] == "rds":
            rds += 1
        elif n == 13:
            routes.append(_Route())
        elif n >= 14 and routes:
            route = routes[-1]
            if n == 14:
                name = p[13]
                if name == "match":
                    route.line = item.line
            else:
                name = f"{p[13]}.{p[14]}"
            route.keys.setdefault(str(name), None if item.value is None or item.folded else item.value)
    return _Read(routes if envoy else None, rds, scan.notes)


# --- JSON ---


def _each(nodes: list, key: str) -> list:
    """The entries of the list each mapping holds under `key`."""
    out: list = []
    for node in nodes:
        if isinstance(node, dict) and isinstance(node.get(key), list):
            out.extend(node[key])
    return out


def _scalar(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _json_routes(src: str) -> _Read | None:
    root = json.loads(src)
    if not isinstance(root, dict):
        return None
    if "static_resources" not in root:
        return _Read(None)
    filters = _each(_each(_each([root.get("static_resources")], "listeners"), "filter_chains"), "filters")
    rds = 0
    hosts: list = []
    for f in filters:
        if not isinstance(f, dict):
            continue
        cfg = f.get("typed_config") if isinstance(f.get("typed_config"), dict) else f.get("config")
        if not isinstance(cfg, dict):
            continue
        rds += "rds" in cfg
        hosts.append(cfg.get("route_config"))
    routes: list[_Route] = []
    matches = 0
    for entry in _each(_each(hosts, "virtual_hosts"), "routes")[:MAX_ITEMS]:
        route = _Route()
        if isinstance(entry, dict):
            for key in _ROUTE_KEYS:
                if key in entry:
                    route.keys.setdefault(key, None)
                body = entry.get(key)
                if isinstance(body, dict) and key in _LEAVES:
                    for leaf, value in body.items():
                        if leaf in _LEAVES[key]:
                            route.keys.setdefault(f"{key}.{leaf}", _scalar(value))
            matches += "match" in entry
        routes.append(route)
    _lines(src, routes, matches)
    return _Read(routes, rds)


def _lines(src: str, routes: list[_Route], matches: int) -> None:
    """Give each route the line of its `"match"` key when the text holds exactly as many as the tree did."""
    found = [m.start() for _, m in zip(range(matches + 1), _MATCH_KEY.finditer(src))]
    if len(found) != matches:
        return  # the search cannot tell which is which: every line stays 1
    line, at, i = 1, 0, 0
    for route in routes:
        if "match" not in route.keys:
            continue
        line += src.count("\n", at, found[i])
        at = found[i]
        route.line = line
        i += 1
