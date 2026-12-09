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
    ARG_PARTS_MAX,
    MAX_CALL_SITES,
    MAX_CALLS,
    MAX_CONSTS,
    MAX_ROUTES,
    MAX_WRAPPERS,
    MSG_NAME,
    ROUTE_METHODS,
    SIGNATURE_MAX,
    SITE_TEXT,
    Call,
    CallSite,
    Const,
    Import,
    Part,
    Route,
    Wrapper,
    ident,
    route_path_ok,
    route_template,
    rpc_path_ok,
    text,
)

TOKEN_MIN, TOKEN_MAX = 16, 40  # a literal segment this long that mixes letters and digits, or longer than the max, is a token
ROUTES_PER_CALL = 10  # the matches kept for one call
CROSS_LITERALS = 2  # equal literal positions a match across repositories needs (`equal_literals`)
SEGMENT_LOOKUPS = 8  # `httpseg:` keys a call wants (its last literal segments)
HTTP_CANDIDATES = 200  # candidate files a call is matched against
OPERANDS_MAX = 16  # operands of a concatenation a reader follows
PATHS_PER_DECL = 8  # paths one declaration gives routes for
ROUTES_PER_HANDLER = 16  # routes one handler gives
HTTP, CALL, HTTP_SEG = "http:", "call:", "httpseg:"
GRPC, MSG = "grpc:", "msg:"

_BRACES = re.compile(r"\{[^{}/]*\}")  # `{id}`, `{id:int}`, `{id?}`, `{*rest}`, `{id:[0-9]+}`
_ANGLES = re.compile(r"<[^<>/]*>")  # `<id>`, `<int:id>`
_COLON_SEGMENT = re.compile(r":[A-Za-z_][A-Za-z0-9_]*\??")  # a whole segment: `:id`
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://")
_DOT_LEAD = re.compile(r"(?:\.\.?/)*")  # leading `./` and `../` segments


def inline_handler(scope: str, line: int) -> str:
    """The name of the definition a walker makes for a lambda written inline as a route's handler, and the name a
    reader gives that route's `handler`: `<scope>.$handler_<line>`, or `$handler_<line>` at the top level; "" when the
    store would refuse it as a name."""
    name = f"{scope}.$handler_{line}" if scope else f"$handler_{line}"
    return name if ident(name) is not None else ""


def token_safe(template: str) -> str:
    """`template` with each segment that looks like a token written `:` (`token_shaped`). A segment that holds `:` is
    judged by its pieces, so `:T0123456789abcdefXYZ` (a hole, then a token) is `:` and `:.json` stays."""
    if template == "/":
        return template
    return "/" + "/".join(":" if token_shaped(seg) else seg for seg in template.split("/")[1:])


def token_shaped(seg: str) -> bool:
    """Whether a piece of `seg` between its `:`s looks like a token: 16 characters or more holding both a letter and a
    digit, or more than 40 characters."""
    return any(len(piece) > TOKEN_MAX or (len(piece) >= TOKEN_MIN and _mixed(piece)) for piece in seg.split(":"))


def _mixed(seg: str) -> bool:
    return any(c.isalpha() for c in seg) and any(c.isdigit() for c in seg)


def signature(method: str, written: str) -> str:
    """A route node's signature: `method` and the path as the framework wrote it (parameter names kept), with each
    segment the token rule would write `:` printed `{}`, cut to `SIGNATURE_MAX`. A token never reaches it."""
    segs = []
    for seg in written.split("/"):
        shape = ":" if _COLON_SEGMENT.fullmatch(seg) else _ANGLES.sub(":", _BRACES.sub(":", seg))
        segs.append("{}" if token_shaped(shape) else seg)
    return text(f"{method} {'/'.join(segs)}", SIGNATURE_MAX)


def code_template(raw: str) -> str | None:
    """A framework's written path as a key template after the token rule, else None.

    Every parameter form (`{id}`, `{id:int}`, `{id?}`, `{*rest}`, `<int:id>`, a segment `:id`) is a parameter, a `/` is
    put in front when it is missing, and the result must fit K3b's grammar. A wildcard (`*`) or a regex that holds
    a `/` is not written, so it is refused."""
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
    fails `route_path_ok` or has no literal segment."""
    items = _drop_base(list(parts))
    if not items:
        return None
    items = _cut_query(items)
    text = "".join("{h}" if p is None else p for p in items)
    lead = _DOT_LEAD.match(text)  # one linear pass: a loop of slices is quadratic on a long run of `./`
    text = text[lead.end() :] if lead else text
    if not text.startswith("/"):
        text = "/" + text
    key = route_template(text)
    if key is None:
        return None
    key = token_safe(key)
    if not route_path_ok(key) or not literal_segments(key):
        return None
    return key


def path_shape(raw: str) -> str:
    """How a string constant reads as a path: `path` when it starts with `/` or `~/`, `url` when it holds `://`, else ``."""
    if raw.startswith(("/", "~/")):
        return "path"
    return "url" if "://" in raw else ""


def const_value(raw: str) -> tuple[str, str] | None:
    """A string constant's `(shape, key template)`, or None when it is no path (`path_shape` says ``) or the call-path
    rules (`call_template`) leave no template with a literal segment. A leading `~/` is the web root and is dropped."""
    shape = path_shape(raw)
    if not shape:
        return None
    template = call_template([raw[1:] if raw.startswith("~/") else raw])
    return None if template is None else (shape, template)


_PLACEHOLDER = re.compile(r"\{[^{}]*\}")  # a written `{0}` or `{id}` inside a stored text part


def clean_parts(parts: Sequence[Part]) -> tuple[Part, ...] | None:
    """`parts` (a call's path argument) under the call-path rules, or None when nothing usable is left.

    A first `text` part that starts with a scheme loses `scheme://authority`; a `://` in any other `text` part gives
    None. Everything from the first `?` or `#` of a `text` part goes, and every later part with it. A `{...}` in a
    `text` part, and each `/`-piece of one that is `token_shaped`, becomes a `hole`; adjacent holes merge and empty
    texts go. None when a text then fails `SITE_TEXT`, more than `ARG_PARTS_MAX` parts remain, or none do. `ref` and
    `helper` parts pass through."""
    out: list[Part] = []
    for i, part in enumerate(parts):
        if part.kind != "text":
            out.append(Part("hole", "") if part.kind == "hole" else part)
            continue
        value = part.text
        if i == 0 and _SCHEME.match(value):
            value = _authority_rest(value)
        if "://" in value:
            return None
        cut = min((value.find(c) for c in "?#" if c in value), default=-1)
        if cut >= 0:
            value = value[:cut]
        out.extend(_text_parts(value))
        if cut >= 0:
            break
    merged: list[Part] = []
    for part in out:
        if part.kind == "hole" and merged and merged[-1].kind == "hole":
            continue
        merged.append(part)
    if not merged or len(merged) > ARG_PARTS_MAX:
        return None
    if any(p.kind == "text" and not SITE_TEXT.fullmatch(p.text) for p in merged):
        return None
    return tuple(merged)


def _authority_rest(value: str) -> str:
    """`value` (which starts with `scheme://`) from the first `/`, `?` or `#` after the authority; "" when none follows."""
    start = value.index("://") + 3
    for j in range(start, len(value)):
        if value[j] in "/?#":
            return value[j:]
    return ""


def _text_parts(value: str) -> list[Part]:
    """A text part as text and hole parts: a `{...}` and each token-shaped `/`-piece is a hole; empty texts are not kept."""
    out: list[Part] = []
    for k, chunk in enumerate(_PLACEHOLDER.split(value)):
        if k:
            out.append(Part("hole", ""))
        buf: list[str] = []  # the literal pieces since the last hole, each with the `/` in front of it
        for m, piece in enumerate(chunk.split("/")):
            if token_shaped(piece):
                out.append(Part("text", "".join(buf) + ("/" if m else "")))
                out.append(Part("hole", ""))
                buf = []
            else:
                buf.append(("/" if m else "") + piece)
        out.append(Part("text", "".join(buf)))
    return [p for p in out if p.kind == "hole" or p.text]


def template_parts(template: str) -> tuple[Part, ...]:
    """A key template as parts: each `:` is a hole, the text between them is a text part (`/v1/:/x` is text `/v1/`,
    a hole, text `/x`)."""
    out: list[Part] = []
    for k, chunk in enumerate(template.split(":")):
        if k:
            out.append(Part("hole", ""))
        if chunk:
            out.append(Part("text", chunk))
    return tuple(out)


def unresolved(parts: Sequence[str | None]) -> bool:
    """Whether `parts` has a hole and no text but `/`: such a path has no literal segment to key on."""
    return any(p is None for p in parts) and all(p is None or not p.strip("/") for p in parts)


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


def _cut_query(items: list[str | None]) -> list[str | None]:
    """`items` up to the first `?` or `#` of literal text."""
    for i, part in enumerate(items):
        if part is None:
            continue
        hit = min((part.find(c) for c in "?#" if c in part), default=-1)
        if hit >= 0:
            return [*items[:i], part[:hit]]
    return items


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
    for prefix in (HTTP, CALL):
        if key.startswith(prefix):
            pair = split_key(key, prefix)
            return None if pair is None else f"{pair[0]} {pair[1].replace(':', '{}')}"
    if key.startswith(GRPC):
        path = key[len(GRPC) :]
        return path if rpc_path_ok(path) else None
    if key.startswith(MSG):
        return key if MSG_NAME.fullmatch(key[len(MSG) :]) else None
    return None


def message_name(raw: str) -> str | None:
    """A message name from what a repository wrote, else None.

    A URL (`scheme://...`) keeps its last non-empty path segment (a queue's name, never the host, user or password); an
    ARN (`arn:...`) keeps what follows its last `:` or `/`. The name must then fit `MSG_NAME`, and none of its `/`- or
    `:`-separated segments may be `token_shaped` (`type:<Name>` passes as written). A wildcard, a space or a name longer
    than 200 characters is None."""
    name = raw
    if _SCHEME.match(raw):
        path = raw.split("://", 1)[1].split("?")[0].split("#")[0].partition("/")[2]  # the authority is dropped
        name = next((seg for seg in reversed(path.split("/")) if seg), "")
    elif raw.startswith("arn:"):
        name = re.split(r"[:/]", raw)[-1]
    if not MSG_NAME.fullmatch(name) or any(token_shaped(part) for part in name.split("/")):
        return None
    return name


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


def equal_literals(call_path: str, route_path: str) -> int:
    """The positions `match` compares (from the end, until the shorter template runs out) whose segments are literal
    on both sides (neither holds `:`) and equal ignoring ASCII case. A row across repositories needs `CROSS_LITERALS`:
    a broad route such as `/:/charges` would otherwise tell its provider the segments of a consumer's calls to other
    services."""
    a, b = _segments(call_path), _segments(route_path)
    return sum(1 for i in range(1, min(len(a), len(b)) + 1)
               if ":" not in a[-i] and ":" not in b[-i] and a[-i].lower() == b[-i].lower())


@dataclass
class Found:
    """What a reader found in one file: its routes and calls, and the counts of what it skipped."""

    routes: list[Route] = field(default_factory=list)
    calls: list[Call] = field(default_factory=list)
    skipped: dict[str, int] = field(default_factory=dict)
    consts: list[Const] = field(default_factory=list)
    wrappers: list[Wrapper] = field(default_factory=list)
    sites: list[CallSite] = field(default_factory=list)

    def skip(self, kind: str) -> None:
        """Count one record the reader dropped; `kind` is `routes` or `calls`."""
        name = kind if kind.endswith("_skipped") else f"{kind}_skipped"
        self.skipped[name] = self.skipped.get(name, 0) + 1

    def skip_call(self, parts: Sequence[str | None], template: str | None) -> None:
        """Count a dropped call: `calls_unresolved` when no template came out and `parts` is only holes and `/` (a path
        built from names the reader cannot see), else `calls_skipped` (malformed, too long, or an unusable method)."""
        if template is None and unresolved(parts):
            self.skipped["calls_unresolved"] = self.skipped.get("calls_unresolved", 0) + 1
        else:
            self.skip("calls")

    def notes(self) -> list[str]:
        """The `<name>: <n>` notes of the counts. It cuts the routes at `MAX_ROUTES` and the calls at `MAX_CALLS`
        (`routes_cut`, `calls_cut`), and counts the calls with more than `SEGMENT_LOOKUPS` literal segments
        (`calls_long`), which the delta may miss a match for. Then it drops every constant whose name is defined more than
        once (all its definitions, so no value is guessed), cuts the constants, wrappers and call sites at `MAX_CONSTS`,
        `MAX_WRAPPERS` and `MAX_CALL_SITES`, and counts each cut (`consts_cut`, which also holds the object members the
        reader left unread, `wrappers_cut`, `call_sites_cut`); a note is written only when its count is not 0."""
        notes = [f"{name}: {n}" for name in ("routes_skipped", "calls_skipped", "calls_unresolved")
                 if (n := self.skipped.get(name, 0))]
        if len(self.routes) > MAX_ROUTES:
            notes.append(f"routes_cut: {len(self.routes) - MAX_ROUTES}")
            del self.routes[MAX_ROUTES:]
        if len(self.calls) > MAX_CALLS:
            notes.append(f"calls_cut: {len(self.calls) - MAX_CALLS}")
            del self.calls[MAX_CALLS:]
        long = sum(1 for c in self.calls if len(literal_segments(c.path)) > SEGMENT_LOOKUPS)
        if long:
            notes.append(f"calls_long: {long}")
        seen: dict[str, int] = {}
        for const in self.consts:
            seen[const.name] = seen.get(const.name, 0) + 1
        if any(n > 1 for n in seen.values()):
            self.consts[:] = [c for c in self.consts if seen[c.name] == 1]
        cut = self.skipped.get("consts_cut", 0) + max(0, len(self.consts) - MAX_CONSTS)
        del self.consts[MAX_CONSTS:]
        wrappers_cut = max(0, len(self.wrappers) - MAX_WRAPPERS)
        del self.wrappers[MAX_WRAPPERS:]
        sites_cut = max(0, len(self.sites) - MAX_CALL_SITES)
        del self.sites[MAX_CALL_SITES:]
        notes += [f"{name}: {n}" for name, n in (("consts_cut", cut), ("wrappers_cut", wrappers_cut), ("call_sites_cut", sites_cut)) if n]
        return notes


def imports_any(imports: Sequence[Import], names: Sequence[str]) -> bool:
    """Whether an import's module equals one of `names` or starts with `<name>.` or `<name>/`."""
    return any(i.module == n or i.module.startswith((n + ".", n + "/")) for i in imports for n in names)
