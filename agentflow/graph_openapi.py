"""Read an OpenAPI 3 or Swagger 2 document (YAML or JSON) into `Route` facts, in the parser worker.

The document is untrusted repository text, so this module only reads it: it never follows a `$ref`, a server URL or
anything else the document names, and it never expands a YAML alias (`graph_yaml` counts those and skips them). A
`.json` name goes to `json.loads` (a `ValueError` or `RecursionError` is `malformed`); any other name goes to
`graph_yaml.scan`, which reads only the keys asked for below.

What is read: the root's `openapi` (`3.x`) or `swagger` (`2.0`), OpenAPI's first four `servers[].url` or Swagger's
`basePath`, and under `paths` each template that starts with `/`, its eight lower-case method keys, and each
operation's `operationId` and `summary`. Of a server URL only its path survives, so no scheme, host, user, password,
query or fragment can reach the facts (a URL with an empty host, a bad port or an `@` in its path gives no path at
all). When the (up to four) servers give one shared prefix it is joined to each
template; otherwise no prefix is joined. A route's key path is the prefix and template in the key form of
`graph_model.route_template`; its signature keeps them as written.

Notes (`<name>: <n>` where counted): `not_openapi`, `malformed`, `routes_skipped` (a template or joined path the grammar
refuses), `routes_cut` (past `MAX_ROUTES`), `refs_skipped` (a path item that holds `$ref`) and `graph_yaml`'s `yaml_*`.
A value that spans lines in YAML (a block scalar or a folded scalar) is kept only as a `summary`'s first line.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from agentflow import graph_yaml
from agentflow.graph_model import DOC_MAX, MAX_ROUTES, SIGNATURE_MAX, Facts, Route, empty, ident, route_path_ok, route_template, text

LANG = "openapi"
SERVERS_MAX = 4  # server prefixes looked at
MAX_ITEMS = 8 * MAX_ROUTES  # items the YAML reader reports: a route is at most a method and two keys, and a path
LINE_MISSES_MAX = 16  # JSON templates a line search may fail to find before every later one is line 1
_METHODS = frozenset(("get", "put", "post", "delete", "patch", "head", "options", "trace"))
_ROOT_SCALARS = frozenset(("openapi", "swagger", "basePath"))


@dataclass
class _Op:
    template: str  # the path key as written
    method: str  # lower case
    name: str
    summary: str
    line: int  # 0 until a JSON template's line is looked up


@dataclass
class _Doc:
    kind: str  # "openapi" | "swagger" | "" when the root names neither
    urls: list[str] = field(default_factory=list)
    urls_ok: bool = True  # False when a server entry could not be read: no prefix is then joined
    ops: list[_Op] = field(default_factory=list)
    refs: int = 0
    notes: tuple[str, ...] = ()


def extract(path: str, data: bytes) -> Facts:
    """Read one OpenAPI or Swagger document into route facts."""
    try:
        src = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return empty(LANG, "malformed")
    is_json = path.lower().endswith(".json")
    doc = _json_doc(src) if is_json else _yaml_doc(src)
    if doc is None:
        return empty(LANG, "malformed")
    if not doc.kind:
        return empty(LANG, "not_openapi")
    finder = _Finder(src) if is_json else None
    routes, skipped, cut = _routes(doc, finder)
    counts = (("routes_skipped", skipped), ("routes_cut", cut), ("refs_skipped", doc.refs))
    notes = tuple(f"{name}: {n}" for name, n in counts if n) + doc.notes
    return Facts(lang=LANG, routes=tuple(routes), notes=notes)


def server_prefix(urls: Sequence[str]) -> str:
    """The key-form prefix (`/v1`) shared by the first 4 server URLs, or "" when they differ, give none or fail the grammar."""
    return _prefix(urls)[1]


# --- the prefix and the routes ---


def _path_part(url: object) -> str | None:
    """A server URL's path and nothing else, or None when it is not text, cannot be split or may hide credentials.

    A URL with an empty host (`https:///token@host/v1`), a bad port, or an `@` left in its path (`https://u:p/w@host/v1`)
    gives None, so credentials a URL writes where its path would be never reach a prefix.
    """
    if not isinstance(url, str):
        return None
    if "://" not in url and not url.startswith("//"):
        part = url  # a relative URL is its own path
    else:
        try:
            split = urlsplit(url)
            if not split.netloc or split.port == 0:  # `.port` raises ValueError on one that is not a number in range
                return None
        except ValueError:
            return None
        part = split.path
    return None if "@" in part else part


def _prefix(urls: Sequence[str]) -> tuple[str, str]:
    """The (written, key) forms of the one prefix the first 4 URLs share, else ("", "")."""
    written, keys = "", set()
    for i, url in enumerate(list(urls)[:SERVERS_MAX]):
        part = _path_part(url)
        if part is None:
            return "", ""
        if part in ("", "/"):
            here, key = "", ""
        else:
            key = route_template(part)
            if key is None:
                return "", ""
            here = part[:-1] if part.endswith("/") else part
        if i == 0:
            written = here
        keys.add(key)
    return (written, keys.pop()) if len(keys) == 1 else ("", "")


def _routes(doc: _Doc, finder: _Finder | None) -> tuple[list[Route], int, int]:
    """The routes of a document, the count of operations skipped, and the count cut past the cap."""
    written, prefix = _prefix(doc.urls) if doc.urls_ok else ("", "")
    routes: list[Route] = []
    skipped = cut = 0
    for op in doc.ops:
        template = route_template(op.template)
        if template is None:
            skipped += 1
            continue
        key = (prefix or "/") if template == "/" else prefix + template
        if not route_path_ok(key):
            skipped += 1
            continue
        if len(routes) >= MAX_ROUTES:
            cut += 1
            continue
        method = op.method.upper()
        line = op.line or (finder.line_of(op.template) if finder else 1)
        summary = op.summary.strip().splitlines()
        routes.append(
            Route(
                "http",
                method,
                key,
                ident(op.name) or "",
                line,
                text(f"{method} {written}{op.template}", SIGNATURE_MAX),
                text(summary[0] if summary else "", DOC_MAX),
            )
        )
    return routes, skipped, cut


# --- JSON ---


class _Finder:
    """Find the line of a JSON template key by a bounded text search, going forward through the document."""

    def __init__(self, src: str) -> None:
        self.src = src
        self.pos = max(src.find('"paths"'), 0)
        self.at, self.line, self.misses = 0, 1, 0  # the line number at offset `at`
        self.last: tuple[str, int] = ("", 0)

    def line_of(self, template: str) -> int:
        """The line of the next `"<template>"` after the last one found, or 1."""
        if template == self.last[0]:
            return self.last[1]
        found = -1
        if self.misses < LINE_MISSES_MAX:
            needle = f'"{template}"'
            found = self.src.find(needle, self.pos)
            if found < 0:
                self.misses += 1
        if found < 0:
            return 1
        self.line += self.src.count("\n", self.at, found)
        self.at, self.pos = found, found + len(template) + 2
        self.last = (template, self.line)
        return self.line


def _json_doc(src: str) -> _Doc | None:
    """The document of a JSON text, or None when it is malformed."""
    try:
        root = json.loads(src)
    except (ValueError, RecursionError):
        return None
    if not isinstance(root, dict):
        return None
    version, base = root.get("openapi"), root.get("swagger")
    if isinstance(version, str) and version.startswith("3."):
        doc = _Doc("openapi")
        servers = root.get("servers")
        entries = servers[:SERVERS_MAX] if isinstance(servers, list) else []
        doc.urls = [e["url"] for e in entries if isinstance(e, dict) and isinstance(e.get("url"), str)]
        doc.urls_ok = len(doc.urls) == len(entries)
    elif base == "2.0":
        doc = _Doc("swagger")
        if isinstance(root.get("basePath"), str):
            doc.urls = [root["basePath"]]
    else:
        return _Doc("")
    paths = root.get("paths")
    for template, item in paths.items() if isinstance(paths, dict) else ():
        if not template.startswith("/") or not isinstance(item, dict):
            continue
        if "$ref" in item:
            doc.refs += 1
        for method, op in item.items():
            if method in _METHODS:
                fields = op if isinstance(op, dict) else {}
                doc.ops.append(_Op(template, method, fields.get("operationId"), fields.get("summary"), 0))
    for op in doc.ops:  # a value that is not text reads as absent
        op.name = op.name if isinstance(op.name, str) else ""
        op.summary = op.summary if isinstance(op.summary, str) else ""
    return doc


# --- YAML ---


def _wanted(path: graph_yaml.Path) -> bool:
    """Whether the YAML reader should report (and go below) a path."""
    n, head = len(path), path[0]
    if n == 1:
        return head in _ROOT_SCALARS or head in ("servers", "paths")
    if head == "servers":
        return isinstance(path[1], int) and path[1] < SERVERS_MAX and (n == 2 or (n == 3 and path[2] == "url"))
    if head != "paths" or not isinstance(path[1], str) or not path[1].startswith("/"):
        return False
    if n == 2:
        return True
    if n == 3:
        return path[2] in _METHODS or path[2] == "$ref"
    return n == 4 and path[2] in _METHODS and path[3] in ("operationId", "summary")


def _yaml_doc(src: str) -> _Doc | None:
    """The document of a YAML text, or None when it is malformed."""
    scan = graph_yaml.scan(src, _wanted, MAX_ITEMS)
    if scan.malformed:
        return None
    root: dict[str, str] = {}
    servers: dict[int, str] = {}
    entries = 0
    ops: list[_Op] = []
    refs = 0
    for item in scan.items:
        p, n = item.path, len(item.path)
        whole = item.value is not None and not item.folded  # a value that spans lines is never an identifier or URL
        if n == 1 and p[0] in _ROOT_SCALARS:
            if whole and p[0] not in root:
                root[p[0]] = item.value  # type: ignore[assignment]
        elif p[0] == "servers" and n > 1:
            if n == 2:
                entries += 1
            elif whole and p[1] not in servers:
                servers[p[1]] = item.value  # type: ignore[index,assignment]
        elif n == 3 and p[2] == "$ref":
            refs += 1
        elif n == 3:
            ops.append(_Op(p[1], p[2], "", "", item.line))  # type: ignore[arg-type]
        elif n == 4 and ops and (ops[-1].template, ops[-1].method) == (p[1], p[2]):
            last = ops[-1]
            if p[3] == "operationId" and whole and not last.name:
                last.name = item.value  # type: ignore[assignment]
            elif p[3] == "summary" and item.value is not None and not last.summary:
                last.summary = item.value
    version = root.get("openapi", "")
    if version.startswith("3."):
        urls = [servers[i] for i in sorted(servers)]
        return _Doc("openapi", urls, len(urls) == entries, ops, refs, scan.notes)
    if root.get("swagger") == "2.0":
        return _Doc("swagger", [root["basePath"]] if "basePath" in root else [], True, ops, refs, scan.notes)
    return _Doc("")
