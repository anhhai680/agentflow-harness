"""The pure rules of K3c's HTTP routes and calls: the token rule, the templates, the prefix join and the match.

It reads no file and no clock, and it imports only the stdlib and `graph_model`. The worker's readers use the
path rules and the token rule to write a route or a call as a key template (`/users/:`), and the engine uses the match
rule to join a call to a route, both inside a repository and across the workspace (`graph_link`).

Keys: `http:<METHOD>:<template>` (a route), `call:<METHOD>:<template>` (a want) and `httpseg:<segment>`, which only
the delta reads (a route provides one for each literal segment, a call wants one for each of its last
`SEGMENT_LOOKUPS`). A template is K3b's grammar (`graph_model.route_path_ok`): a literal segment holds no `:`.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from agentflow.graph_model import (
    MAX_CALLS,
    MAX_ROUTES,
    ROUTE_METHODS,
    Call,
    Import,
    Route,
    route_path_ok,
    route_template,
    rpc_path_ok,
)

TOKEN_MIN, TOKEN_MAX = 16, 40  # a literal segment this long that mixes letters and digits, or longer than the max, is a token
ROUTES_PER_CALL = 10  # the matches kept for one call
SEGMENT_LOOKUPS = 8  # `httpseg:` keys a call wants (its last literal segments)
HTTP_CANDIDATES = 200  # candidate files a call is matched against
OPERANDS_MAX = 16  # operands of a concatenation a reader follows
PATHS_PER_DECL = 8  # paths one declaration gives routes for
ROUTES_PER_HANDLER = 16  # routes one handler gives
HTTP, CALL, HTTP_SEG = "http:", "call:", "httpseg:"
GRPC = "grpc:"

_BRACES = re.compile(r"\{[^{}/]*\}")  # `{id}`, `{id:int}`, `{id?}`, `{*rest}`, `{id:[0-9]+}`
_ANGLES = re.compile(r"<[^<>/]*>")  # `<id>`, `<int:id>`
_COLON_SEGMENT = re.compile(r":[A-Za-z_][A-Za-z0-9_]*\??")  # a whole segment: `:id`
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://")


def token_safe(template: str) -> str:
    """`template` with each literal segment that looks like a token written `:`: 16 characters or more holding both a
    letter and a digit, or more than 40 characters. A segment that holds `:` is left as it is."""
    if template == "/":
        return template
    out = []
    for seg in template.split("/")[1:]:
        if ":" not in seg and (len(seg) > TOKEN_MAX or (len(seg) >= TOKEN_MIN and _mixed(seg))):
            seg = ":"
        out.append(seg)
    return "/" + "/".join(out)


def _mixed(seg: str) -> bool:
    return any(c.isalpha() for c in seg) and any(c.isdigit() for c in seg)


def code_template(raw: str) -> str | None:
    """A framework's written path as a key template after the token rule, else None.

    Every parameter form (`{id}`, `{id:int}`, `{id?}`, `{*rest}`, `<int:id>`, a segment `:id`) is a parameter, a `/` is
    put in front when it is missing, and the result must fit K3b's grammar. A wildcard (`*`) or a regex that holds
    a `/` is not written, so it is refused."""
    if not isinstance(raw, str):
        return None
    text = _ANGLES.sub("{p}", _BRACES.sub("{p}", raw))
    text = "/".join("{p}" if _COLON_SEGMENT.fullmatch(seg) else seg for seg in text.split("/"))
    if not text.startswith("/"):
        text = "/" + text
    key = route_template(text)
    if key is None:
        return None
    key = token_safe(key)
    return key if route_path_ok(key) else None


def join(prefix: str, path: str) -> str:
    """`prefix` and `path` with one `/` between them: `/` when both are empty, and never a trailing `/`."""
    parts = [p for p in (prefix.strip("/"), path.strip("/")) if p]
    return "/" + "/".join(parts)


def call_template(parts: Sequence[str | None]) -> str | None:
    """A call's path expression as a key template: `parts` is its literal text, with None for each hole.

    The scheme and authority (holes in it too), a leading hole with the text up to its first `/`, and everything from
    the first `?` or `#` are dropped, leading `./` and `../` segments go, a leading `/` is added, each hole is `:`
    (also inside a segment), a literal `{name}` is a parameter, and the token rule applies. None when the result
    fails `route_path_ok`, has no literal segment, or is a lone segment left by a query (`/q?` and a hole)."""
    items = _drop_base(list(parts))
    if not items:
        return None
    items, cut = _cut_query(items)
    text = "".join("{h}" if p is None else p for p in items)
    while text.startswith(("./", "../")):
        text = text[text.index("/") + 1 :]
    if not text.startswith("/"):
        text = "/" + text
    key = route_template(text)
    if key is None:
        return None
    key = token_safe(key)
    if not route_path_ok(key) or not literal_segments(key):
        return None
    if cut and key.count("/") < 2:
        return None
    return key


def _drop_base(items: list[str | None]) -> list[str | None]:
    """`items` without a leading `scheme://authority`, or, when it starts with a hole, without that hole and the text up
    to the first `/` of literal text. An expression with no path left gives an empty list."""
    lead = 0
    while lead < len(items) and items[lead] is None:
        lead += 1
    if lead == len(items):
        return []
    first = items[lead]
    assert first is not None
    if (lead == 0 and _SCHEME.match(first)) or (lead > 0 and first.startswith("://")):
        offset = first.index("://") + 3
        return _after_authority(items, lead, offset)
    if lead == 0:
        return items
    for i in range(lead, len(items)):
        part = items[i]
        if part is not None and "/" in part:
            return [part[part.index("/") :], *items[i + 1 :]]
    return []


def _after_authority(items: list[str | None], index: int, offset: int) -> list[str | None]:
    """What follows the authority that starts at `items[index][offset:]`: from its first `/`, `?` or `#`."""
    for i in range(index, len(items)):
        part = items[i]
        if part is None:
            continue
        start = offset if i == index else 0
        for j in range(start, len(part)):
            if part[j] in "/?#":
                return [part[j:], *items[i + 1 :]]
    return []


def _cut_query(items: list[str | None]) -> tuple[list[str | None], bool]:
    """`items` up to the first `?` or `#` of literal text, and whether one cut it."""
    for i, part in enumerate(items):
        if part is None:
            continue
        hit = min((part.find(c) for c in "?#" if c in part), default=-1)
        if hit >= 0:
            return [*items[:i], part[:hit]], True
    return items, False


def literal_segments(template: str) -> list[str]:
    """The literal segments of a key template, lower-cased and in order. A segment that holds `:` is not literal."""
    if not template.startswith("/"):
        return []
    return [seg.lower() for seg in template[1:].split("/") if seg and ":" not in seg]


def seg_keys(template: str, last: int | None = None) -> list[str]:
    """`httpseg:` keys for each literal segment of `template`, or for the last `last` of them, without a repeat."""
    segs = literal_segments(template)
    if last is not None:
        segs = segs[-last:] if last > 0 else []
    return list(dict.fromkeys(HTTP_SEG + seg for seg in segs))


def split_key(key: object, prefix: str) -> tuple[str, str] | None:
    """`(method, template)` of an `http:` or `call:` key (`prefix` says which), else None: the method must be one of
    `ROUTE_METHODS` and the template must fit K3b's grammar."""
    if not isinstance(key, str) or not key.startswith(prefix):
        return None
    method, sep, template = key[len(prefix) :].partition(":")
    if not sep or method not in ROUTE_METHODS or not route_path_ok(template):
        return None
    return method, template


def key_text(key: str) -> str | None:
    """A key as text rebuilt from its checked parts: `GET /users/{}` for `http:GET:/users/:`, the RPC path for a
    `grpc:` key, None when the key fails its grammar. Nothing a repository wrote crosses but the checked values."""
    if not isinstance(key, str):
        return None
    for prefix in (HTTP, CALL):
        if key.startswith(prefix):
            pair = split_key(key, prefix)
            return None if pair is None else f"{pair[0]} {pair[1].replace(':', '{}')}"
    if key.startswith(GRPC):
        path = key[len(GRPC) :]
        return path if rpc_path_ok(path) else None
    return None


def _segments(path: str) -> list[str]:
    return [] if path == "/" else path[1:].split("/")


def match(call_method: str, call_path: str, route_method: str, route_path: str) -> int:
    """The number of segments compared when a call may reach a route, else 0.

    The methods are equal, or either is `ANY`. The templates are compared from the end until the shorter runs out;
    two segments are equal ignoring ASCII case, or when either is exactly `:`. The shorter template has at least 2
    segments, and at least one compared position is a literal on both sides and equal."""
    if call_method != route_method and "ANY" not in (call_method, route_method):
        return 0
    a, b = _segments(call_path), _segments(route_path)
    n = min(len(a), len(b))
    if n < 2:
        return 0
    literal = False
    for i in range(1, n + 1):
        x, y = a[-i], b[-i]
        if x == ":" or y == ":":
            continue
        if x.lower() != y.lower():
            return 0
        if ":" not in x:
            literal = True
    return n if literal else 0


@dataclass
class Found:
    """What a reader found in one file: its routes and calls, and the counts of what it skipped."""

    routes: list[Route] = field(default_factory=list)
    calls: list[Call] = field(default_factory=list)
    skipped: dict[str, int] = field(default_factory=dict)

    def skip(self, kind: str) -> None:
        """Count one record the reader dropped; `kind` is `routes` or `calls`."""
        name = kind if kind.endswith("_skipped") else f"{kind}_skipped"
        self.skipped[name] = self.skipped.get(name, 0) + 1

    def notes(self) -> list[str]:
        """The `<name>: <n>` notes of the counts. It cuts the routes at `MAX_ROUTES` and the calls at `MAX_CALLS`
        (`routes_cut`, `calls_cut`), and counts the calls with more than `SEGMENT_LOOKUPS` literal segments
        (`calls_long`), which the delta may miss a match for."""
        notes = [f"{name}: {n}" for name in ("routes_skipped", "calls_skipped") if (n := self.skipped.get(name, 0))]
        if len(self.routes) > MAX_ROUTES:
            notes.append(f"routes_cut: {len(self.routes) - MAX_ROUTES}")
            del self.routes[MAX_ROUTES:]
        if len(self.calls) > MAX_CALLS:
            notes.append(f"calls_cut: {len(self.calls) - MAX_CALLS}")
            del self.calls[MAX_CALLS:]
        long = sum(1 for c in self.calls if len(literal_segments(c.path)) > SEGMENT_LOOKUPS)
        if long:
            notes.append(f"calls_long: {long}")
        return notes


def imports_any(imports: Sequence[Import], names: Sequence[str]) -> bool:
    """Whether an import's module equals one of `names` or starts with `<name>.` or `<name>/`."""
    return any(i.module == n or i.module.startswith((n + ".", n + "/")) for i in imports for n in names)
