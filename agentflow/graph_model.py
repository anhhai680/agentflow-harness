"""The knowledge graph's vocabulary: its kinds, the `Facts` an extractor returns, and the check that distrusts them.

An extractor (Python `ast`, Markdown, manifests, tree-sitter) reads one file's bytes and returns `Facts`. For
tree-sitter that happens in a child process that sends the facts back as JSON, so what arrives is untrusted:
`check_facts` accepts it only when it is a mapping of exactly the `Facts` fields, every list is within its cap,
every name is plain ASCII, every enumerated field is known and every line lies inside the file. K9's records
(`Bind`, `Wire`, `Convention`, `Action`, a ref's `how`, a route's `handler`) are checked the same way; a cached row
written before they existed may lack them (`LATE_FIELDS`), a fresh reply may not. Free text
(signatures, doc lines, section text) is cleaned of control characters and cut to its limit, never refused.
`Node` and `Edge` are what the resolver builds from the facts.

The worker process imports this module, so it is stdlib only and imports nothing from the engine.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

SCHEMA_VERSION = 2  # 2: the context layer's kinds (item, lesson, run, answer, pr; specifies, implements, touches)
NODE_KINDS = ("file", "symbol", "doc", "section", "decision", "question", "requirement", "package", "provides", "needs",
              "item", "lesson", "run", "answer", "pr", "route", "table", "state")
EDGE_KINDS = ("contains", "imports", "references", "tests", "depends_on", "mentions", "specifies", "implements", "touches",
              "handled_by", "calls", "inherits", "binds", "stores", "renders", "has", "maps")  # the six before the last two are K9's flow edges; K9e adds has, maps
SYNTAX_LANGS = ("typescript", "tsx", "javascript", "csharp", "java", "go")  # the languages tree-sitter parses exactly
COARSE_ONLY = ("kotlin", "rust", "ruby", "php", "swift", "scala", "c", "cpp")  # read only by the coarse extractor
LANGUAGES = ("python", "typescript", "tsx", "javascript", "markdown", "manifest", "csharp", "java", "go", "proto", "openapi", "razor", "schema", "envoy", *COARSE_ONLY)
COARSE_VERSION = "c1"  # the version a worker reports for a language it reads only coarsely
EXTRACTOR_VERSIONS = {  # bumped with any change to an extractor's output, so cached facts are extracted again
    "python": "6",  # 2: no default's or class keyword's value in a signature; 3: code routes and HTTP client calls;
    # 4: how a name is used, receiver calls, typed members, route handlers, a class's `metaclass=` name; 5: `__tablename__`;
    # 6: a field's collection annotation as a Bind
    "typescript": "7",  # 2: no parameter initialiser in a signature; 3: code routes and HTTP client calls;
    # 4: how a name is used, receiver calls, typed members, JSX; 5: message routes and calls, gRPC calls;
    # 6: tables, foreign keys, states; 7: constants, wrappers, call sites
    "tsx": "7",
    "javascript": "7",
    "markdown": "1",
    "manifest": "1",
    "csharp": "6",  # 2: code routes; 3: how a name is used, receiver calls, typed members, inline handlers;
    # 4: message routes and calls, gRPC calls; 5: tables, foreign keys; 6: constants, wrappers, call sites
    "java": "2",
    "go": "2",
    "proto": "1",
    "openapi": "1",
    "razor": "1",
    "schema": "1",
    "envoy": "1",
}  # COARSE_ONLY languages have none: their facts carry COARSE_VERSION

ROUTE_KINDS = ("http", "rpc", "screen", "msg")  # a screen is a page the user opens: no method, a key template for a path;
# a msg is a message a handler consumes: no method, a name for a path
CALL_KINDS = ("http", "grpc", "msg")  # what a call reaches: an HTTP route, a gRPC method or a message name
GRPC_WANT, MSG_WANT = "grpcsvc:", "msgcall:"  # the wants of a gRPC call and of a message call
REF_HOWS = ("", "call", "construct", "inherit", "type", "decorate", "render")  # why a name is referenced; "" is unsaid
BIND_HOWS = ("field", "param", "local", "return")  # where a name's type was declared
WIRE_HOWS = ("register", "handles", "entity", "view", "query", "table")  # how a language's wiring ties one name to another
# ("query": a call in `src` is typed over entity `dst`, K9c; or, with a `PRISMA_PREFIX` `dst`, over a Prisma model, K9e)
PRISMA_PREFIX = "prisma:"  # a `query` wire's `dst` of the form `prisma:<TABLE_NAME>`: a Prisma client call on that model
HTTP_METHODS = ("GET", "PUT", "POST", "DELETE", "PATCH", "HEAD", "OPTIONS", "TRACE")
ROUTE_METHODS = (*HTTP_METHODS, "ANY")  # a route read from code may answer any method; a document's never does
CALL_HOWS = ("client", "declared")  # a call made by an HTTP client, or one declared (a typed client's interface)
DEF_KINDS = ("function", "class", "method", "constant")
SECTION_KINDS = ("section", "decision", "question", "requirement")
DEP_GROUPS = ("runtime", "dev", "optional")
ECOSYSTEMS = ("", "pypi", "npm", "nuget", "maven", "go")

NAME_MAX, SIGNATURE_MAX, DOC_MAX, SECTION_TEXT_MAX = 200, 300, 200, 4000
MAX_DEFS, MAX_IMPORTS, MAX_REFS, MAX_SECTIONS, MAX_LINKS, MAX_DEPS, MAX_NOTES = 5000, 2000, 20000, 2000, 2000, 2000, 20
NOTE_MAX = SIGNATURE_MAX
MAX_CALLS = 5000
MAX_BINDS, MAX_WIRES, MAX_ACTIONS, CONVENTIONS_MAX, BIND_ARGS_MAX = 5000, 2000, 5000, 16, 4
MAX_TABLES, MAX_FKS, MAX_STATES, STATE_TYPES_MAX = 1000, 4000, 200, 20  # K9e
TABLES_MAX, FKS_MAX, STATES_MAX = MAX_TABLES, MAX_FKS, MAX_STATES
ENDPOINT_MATCHES = ("prefix", "path", "sep")  # how an Envoy route matches: a prefix, an exact path, or a prefix on a segment boundary
CLUSTER_NAME = re.compile(r"[A-Za-z0-9_-]{1,100}")  # an Envoy cluster's name: no dot, so never a host or an address
TABLE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")  # a table's, a model's or a foreign key end's name
LATE_FIELDS = ("routes", "calls", "binds", "wires", "conventions", "actions", "tables", "fks", "states",
               "endpoints", "consts", "wrappers", "sites")  # a cached row may lack these
MAX_CONSTS, CONST_MEMBERS, MAX_WRAPPERS, MAX_CALL_SITES = 2000, 2000, 256, 5000  # issue-145: path constants, wrappers, call sites
CHAIN_MAX = 4  # identifiers in a constant's name or a reference to it
SITE_ARGS_MAX = 8  # arguments of a call site, and names in a helper part
ARG_PARTS_MAX = 33  # parts of one argument: 2 * graph_http.OPERANDS_MAX + 1
PART_KINDS = ("text", "hole", "ref", "helper")  # a piece of a call's path argument
CONST_SHAPES = ("path", "url")  # what a constant's value was written as
CONST_NAME = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]{0,99}(?:\.[A-Za-z_$][A-Za-z0-9_$]{0,99}){0,%d}" % (CHAIN_MAX - 1))
WRAPPER_NAME = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]{0,99}")  # a wrapper's name: one identifier, no dot
SITE_TEXT = re.compile(r"[A-Za-z0-9._~@+/-]{1,200}")  # a literal part of a call site's path: no `?`, `#`, `:` or `{`
MAX_ROUTES, ROUTE_SEGMENTS_MAX, ROUTE_PATH_MAX, PROTO_CANDIDATES_MAX = 5000, 32, 200, 16
SECTION_LEVEL_MAX = 6  # a Markdown heading is 1 to 6; 0 is for text that comes before the first heading

_IDENT = re.compile(r"[A-Za-z_$][A-Za-z0-9_$.]{0,199}")
_MODULE = re.compile(r"[A-Za-z0-9_@./-]{1,200}")
_PACKAGE = re.compile(r"[A-Za-z0-9_@./:-]{1,200}")
_ROUTE_RAW = re.compile(r"(?:[A-Za-z0-9._@+/-]|\{[^{}/]+\})*")  # a written template: a parameter is `{name}`
_ROUTE_PARAM = re.compile(r"\{[^{}/]+\}")
_ROUTE_KEY = re.compile(r"[A-Za-z0-9._@+:/-]*")  # a key template: a parameter is `:`
MSG_NAME = re.compile(r"[A-Za-z0-9._/:#-]{1,200}")  # a message name: a topic, queue, event type or the like
_CONVENTION = re.compile(r"[A-Za-z0-9._@+/{}=?:*~-]{0,200}")  # a conventional route template as written, never a key
_BREAKS = "  "


@dataclass(frozen=True)
class Def:
    name: str
    kind: str  # function | class | method | constant
    line: int
    end: int
    signature: str
    doc: str
    exported: bool


@dataclass(frozen=True)
class Import:
    module: str
    name: str
    alias: str
    level: int
    line: int  # one record per bound name; `import a.b` binds alias "a"


@dataclass(frozen=True)
class Ref:
    name: str  # a dotted name as written
    line: int
    scope: str  # the enclosing Def.name, or ""
    how: str = ""  # one of REF_HOWS


@dataclass(frozen=True)
class Section:
    title: str
    level: int
    line: int
    end: int
    kind: str  # section | decision | question | requirement
    text: str


@dataclass(frozen=True)
class Link:
    target: str  # a relative link target, fragment removed
    line: int


@dataclass(frozen=True)
class Dep:
    name: str
    spec: str
    group: str  # runtime | dev | optional


@dataclass(frozen=True)
class Route:
    kind: str  # http | rpc | screen | msg
    method: str  # an HTTP method, an RPC's method name, or "" for a screen or a message
    path: str  # a key template (`/users/:`), `[<package>.]<Service>/<Method>`, or a message name
    name: str  # an operationId, or ""
    line: int
    signature: str
    doc: str
    handler: str = ""  # a dotted name, or "" (declared on the handler)


@dataclass(frozen=True)
class Call:
    method: str  # an HTTP method or ANY; a gRPC method's name; "" for a message
    path: str  # a key template (`/users/:`), `[<package>.]<Service>/<Method>`, or a message name
    line: int
    how: str  # client | declared
    kind: str = "http"  # one of CALL_KINDS


@dataclass(frozen=True)
class Bind:
    owner: str  # the enclosing type's name, or "" for a top-level statement
    name: str  # a field, parameter or variable, no dot
    type: str  # its declared type as a dotted name
    args: tuple[str, ...]  # the names of the arguments the initializer passed, at most BIND_ARGS_MAX
    how: str  # one of BIND_HOWS
    line: int


@dataclass(frozen=True)
class Wire:
    how: str  # one of WIRE_HOWS
    src: str
    dst: str  # "" only for a view
    line: int


@dataclass(frozen=True)
class Convention:
    template: str  # as written: "{controller=Home}/{action=Index}/{id?}"
    area: str  # "" or an area's name
    line: int


@dataclass(frozen=True)
class Action:
    controller: str
    action: str
    method: str  # a real HTTP verb, never ANY: one record per verb
    area: str
    line: int


@dataclass(frozen=True)
class Table:
    name: str  # the table's name, `TABLE_NAME`
    line: int
    model: str  # the model class that maps to it, or ""


@dataclass(frozen=True)
class ForeignKey:
    src: str  # the table that holds the key
    dst: str  # the table it points to
    line: int


@dataclass(frozen=True)
class State:
    name: str  # a client store's name
    line: int
    types: tuple[str, ...]  # the type names its state is made of, no duplicates, at most STATE_TYPES_MAX


@dataclass(frozen=True)
class Endpoint:
    """One route of an Envoy file: the gateway's public prefix, what it rewrites to, and the cluster it sends to."""

    match: str  # one of ENDPOINT_MATCHES
    prefix: str  # a key template (`/v1/b-x`): never `/` alone, never a trailing `/`
    rewrite: str  # "" (none) or a key template, `/` meaning the root
    cluster: str  # CLUSTER_NAME, never token-shaped
    line: int


@dataclass(frozen=True)
class Part:
    """One piece of a call's path argument."""

    kind: str  # one of PART_KINDS
    text: str  # literal text, "" for a hole, a `CONST_NAME` for a ref, `CONST_NAME`s joined by "," for a helper


@dataclass(frozen=True)
class Arg:
    index: int  # the argument's position in the invocation
    parts: tuple[Part, ...]  # 1 to ARG_PARTS_MAX


@dataclass(frozen=True)
class CallSite:
    """A call whose path is not yet a literal: a client call with a pending path, or a call to a wrapper."""

    name: str  # the wrapper's name; "" when `client` is set
    client: str  # "" for a wrapper call, else the verb of a known client call
    args: tuple[Arg, ...]  # a client call: exactly one; a wrapper call: every argument, indexed 0..n-1
    line: int


@dataclass(frozen=True)
class Const:
    name: str  # a `CONST_NAME`
    value: str  # a checked key template with at least one literal segment
    shape: str  # one of CONST_SHAPES
    line: int


@dataclass(frozen=True)
class Wrapper:
    """A method that passes one of its parameters on as a client call's path."""

    name: str  # a `WRAPPER_NAME`
    index: int  # which parameter is the path
    min_args: int
    max_args: int  # at most SITE_ARGS_MAX
    verb: str  # one of ROUTE_METHODS
    line: int


@dataclass(frozen=True)
class Facts:
    lang: str
    doc: str = ""
    defs: tuple[Def, ...] = ()
    imports: tuple[Import, ...] = ()
    refs: tuple[Ref, ...] = ()
    sections: tuple[Section, ...] = ()
    links: tuple[Link, ...] = ()
    deps: tuple[Dep, ...] = ()
    package: str = ""
    ecosystem: str = ""
    status: str = ""
    notes: tuple[str, ...] = field(default=())
    routes: tuple[Route, ...] = ()
    calls: tuple[Call, ...] = ()
    binds: tuple[Bind, ...] = ()
    wires: tuple[Wire, ...] = ()
    conventions: tuple[Convention, ...] = ()
    actions: tuple[Action, ...] = ()
    tables: tuple[Table, ...] = ()
    fks: tuple[ForeignKey, ...] = ()
    states: tuple[State, ...] = ()
    endpoints: tuple[Endpoint, ...] = ()
    consts: tuple[Const, ...] = ()
    wrappers: tuple[Wrapper, ...] = ()
    sites: tuple[CallSite, ...] = ()


@dataclass(frozen=True)
class Node:
    id: str
    kind: str
    name: str
    path: str
    line: int
    end: int
    trust: str
    signature: str
    text: str


@dataclass(frozen=True)
class Edge:
    src: str
    dst: str
    kind: str
    confidence: str
    origin: str  # the path whose facts made it


def node_id(repo_id: str, kind: str, path: str, name: str = "") -> str:
    """`<repo_id>:<kind>:<path>#<name>`; a file's or doc's id has an empty name."""
    return f"{repo_id}:{kind}:{path}#{name}"


# --- cleaning and the name checks ---


def text(value: object, limit: int) -> str:
    """`value` as a str with every C0/C1 control, DEL, line break and lone surrogate replaced by one space, cut to `limit`.

    Anything that is not a str becomes "".
    """
    if not isinstance(value, str):
        return ""
    out = "".join(" " if (ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F or 0xD800 <= ord(ch) <= 0xDFFF or ch in _BREAKS) else ch
                  for ch in value)
    return out[: max(limit, 0)]


def ident(text: object) -> str | None:
    """`text` when it is an ASCII identifier or dotted name (`[A-Za-z_$][A-Za-z0-9_$.]{0,199}`), else None."""
    if isinstance(text, str) and _IDENT.fullmatch(text):
        return text
    return None


def module(text: object) -> str | None:
    """`text` when it is `[A-Za-z0-9_@./-]{1,200}` with no `..` segment, else None."""
    if not isinstance(text, str) or not _MODULE.fullmatch(text):
        return None
    if ".." in text.split("/"):
        return None
    return text


def package_name(text: object) -> str | None:
    """`text` when it is `[A-Za-z0-9_@./:-]{1,200}` with no `..` segment, else None; a manifest's name may hold a colon."""
    if not isinstance(text, str) or not _PACKAGE.fullmatch(text):
        return None
    if ".." in text.split("/"):
        return None
    return text


def is_coarse(version: str) -> bool:
    """Whether an extractor version is `COARSE_VERSION`, so the facts under it are heuristic."""
    return version == COARSE_VERSION


def specifier(text: object) -> str | None:
    """`text` when it is a module specifier or relative path an extractor may keep, else None.

    Zero or more leading `./` or `../` segments, then `[A-Za-z0-9_@./-]` with no `.` or `..` segment after
    them, 1 to 200 characters, and never absolute. `"../types"`, `"./api/client"`, `"react"`, `"@acme/web"`
    and `".."` pass; `"a/../b"` and `"/etc/x"` do not. An extractor calls this to drop a record that would
    fail `check_facts`, with a counted note.
    """
    if not isinstance(text, str) or not _MODULE.fullmatch(text) or text.startswith("/"):
        return None
    parts = text.split("/")
    i = 0
    while i < len(parts) and parts[i] in (".", ".."):
        i += 1
    if any(part in (".", "..") for part in parts[i:]):
        return None
    return text


def route_template(raw: str) -> str | None:
    """A written URL template (`/users/{id}/`) in its key form (`/users/:`), or None when it cannot be written so.

    It starts with `/`, drops a trailing `/` except for `/` itself, writes each `{name}` as `:`, and holds nothing but
    `[A-Za-z0-9._@+-]` otherwise, in at most `ROUTE_SEGMENTS_MAX` segments and `ROUTE_PATH_MAX` characters.
    """
    if not isinstance(raw, str) or not raw.startswith("/") or not _ROUTE_RAW.fullmatch(raw):
        return None
    path = raw[:-1] if raw != "/" and raw.endswith("/") else raw
    key = _ROUTE_PARAM.sub(":", path)
    return key if route_path_ok(key) else None


def route_path_ok(path: object) -> bool:
    """Whether `path` is an already-written key template: it starts with `/`, has no empty segment or trailing `/`
    (`/` alone is fine), at most `ROUTE_SEGMENTS_MAX` segments and `ROUTE_PATH_MAX` characters, and holds only
    `[A-Za-z0-9._@+:-]` between its slashes."""
    if not isinstance(path, str) or not path.startswith("/") or len(path) > ROUTE_PATH_MAX or not _ROUTE_KEY.fullmatch(path):
        return False
    if path == "/":
        return True
    segments = path[1:].split("/")
    return len(segments) <= ROUTE_SEGMENTS_MAX and all(segments)


def gw_key(match: str, prefix: str) -> str:
    """The key of a gateway endpoint's route node: `gw:<match>:<prefix>`."""
    return f"gw:{match}:{prefix}"


def endpoint_prefix_ok(value: object, *, root: bool = False) -> bool:
    """Whether `value` is a key template for an Envoy prefix or rewrite: `route_path_ok`, no `{`, no trailing `/`, and
    not `/` alone (unless `root`); each segment is `:` or holds characters other than `:`."""
    if not route_path_ok(value) or "{" in value:
        return False
    if value == "/":
        return root
    return all(seg == ":" or ":" not in seg for seg in value[1:].split("/"))


ENVOY_NOTES = ("not_envoy", "malformed", "routes_regex", "rewrite_regex", "routes_no_cluster", "cluster_skipped", "prefix_skipped",
               "endpoints_shadowed", "endpoints_cut", "rds_skipped")  # the notes the Envoy reader may write


def _token_shaped(seg: str) -> bool:
    """`graph_http.token_shaped`'s rule (graph_http imports this module, so it is written out here too): a piece of `seg`
    between its `:`s of 16 characters or more holding a letter and a digit, or of more than 40 characters."""
    return any(len(p) > 40 or (len(p) >= 16 and any(c.isalpha() for c in p) and any(c.isdigit() for c in p)) for p in seg.split(":"))


def rpc_path_ok(path: object) -> bool:
    """Whether `path` is `[<package>.]<Service>/<Method>`: identifiers, the method without a dot, no empty dotted part."""
    if not isinstance(path, str) or path.count("/") != 1:
        return False
    owner, method = path.split("/")
    return ident(owner) is not None and all(owner.split(".")) and ident(method) is not None and "." not in method


def call_want(call: Call) -> str:
    """The key a call wants: `call:<METHOD>:<path>` for HTTP, `grpcsvc:<path>` for gRPC, `msgcall:<name>` for a message."""
    if call.kind == "grpc":
        return GRPC_WANT + call.path
    if call.kind == "msg":
        return MSG_WANT + call.path
    return f"call:{call.method}:{call.path}"


def proto_candidates(type_name: str, package: str, cap: int = PROTO_CANDIDATES_MAX) -> tuple[str, ...]:
    """The packages a proto type name may live in, as `proto:` keys, most specific first, at most `cap`.

    `greet.v1.HelloRequest` written in package `acme.app.v1` is looked for in each enclosing scope (`acme.app.v1`, then
    `acme.app`, then `acme`, then the root) in front of each prefix of the name that is not the type itself; only names
    of two segments or more are kept. A name with a leading dot is rooted: only the root scope applies. Anything that
    is not an identifier gives `()`. The walk stops at the `cap`-th name, so a 100-segment name costs `cap` names, not
    every scope times every prefix.
    """
    if not isinstance(type_name, str) or not isinstance(package, str):
        return ()
    absolute = type_name.startswith(".")
    bare = type_name[1:] if absolute else type_name
    if ident(bare) is None or not all(bare.split(".")) or (package != "" and (ident(package) is None or not all(package.split(".")))):
        return ()
    parts = bare.split(".")
    prefixes = [".".join(parts[:k]) for k in range(len(parts) - 1, 0, -1)]
    pkg = package.split(".") if package and not absolute else []
    scopes = [".".join(pkg[:k]) for k in range(len(pkg), 0, -1)] + [""]
    out: list[str] = []
    seen: set[str] = set()
    if cap <= 0:
        return ()
    for scope in scopes:
        for prefix in prefixes:
            name = f"{scope}.{prefix}" if scope else prefix
            if "." in name and name not in seen:
                seen.add(name)
                out.append(name)
                if len(out) >= cap:
                    return tuple(out)
    return tuple(out)


# --- Facts to and from JSON ---


def empty(lang: str, *notes: str) -> Facts:
    """Facts with nothing in them but the language and (cleaned, capped) notes."""
    return Facts(lang=lang, notes=_clean_notes(notes))


def _clean_notes(notes: object) -> tuple[str, ...]:
    out: list[str] = []
    for note in notes if isinstance(notes, (list, tuple)) else ():
        cleaned = text(note, NOTE_MAX)
        if cleaned:
            out.append(cleaned)
        if len(out) >= MAX_NOTES:
            break
    return tuple(out)


def to_json(facts: Facts) -> dict:
    """`facts` as plain JSON data: every record a dict, every sequence a list."""
    return {
        "lang": facts.lang,
        "doc": facts.doc,
        "defs": [vars(d).copy() for d in facts.defs],
        "imports": [vars(i).copy() for i in facts.imports],
        "refs": [vars(r).copy() for r in facts.refs],
        "sections": [vars(s).copy() for s in facts.sections],
        "links": [vars(link).copy() for link in facts.links],
        "deps": [vars(d).copy() for d in facts.deps],
        "package": facts.package,
        "ecosystem": facts.ecosystem,
        "status": facts.status,
        "notes": list(facts.notes),
        "routes": [vars(r).copy() for r in facts.routes],
        "calls": [vars(c).copy() for c in facts.calls],
        "binds": [{**vars(b), "args": list(b.args)} for b in facts.binds],
        "wires": [vars(w).copy() for w in facts.wires],
        "conventions": [vars(c).copy() for c in facts.conventions],
        "actions": [vars(a).copy() for a in facts.actions],
        "tables": [vars(t).copy() for t in facts.tables],
        "fks": [vars(k).copy() for k in facts.fks],
        "states": [{**vars(st), "types": list(st.types)} for st in facts.states],
        "endpoints": [vars(e).copy() for e in facts.endpoints],
        "consts": [vars(c).copy() for c in facts.consts],
        "wrappers": [vars(w).copy() for w in facts.wrappers],
        "sites": [{**vars(s), "args": [{"index": a.index, "parts": [vars(p).copy() for p in a.parts]} for a in s.args]}
                  for s in facts.sites],
    }


_FACT_KEYS = frozenset(to_json(Facts(lang="")))
_DEF_KEYS = frozenset(("name", "kind", "line", "end", "signature", "doc", "exported"))
_IMPORT_KEYS = frozenset(("module", "name", "alias", "level", "line"))
_REF_KEYS = frozenset(("name", "line", "scope", "how"))
_SECTION_KEYS = frozenset(("title", "level", "line", "end", "kind", "text"))
_LINK_KEYS = frozenset(("target", "line"))
_DEP_KEYS = frozenset(("name", "spec", "group"))
_ROUTE_KEYS = frozenset(("kind", "method", "path", "name", "line", "signature", "doc", "handler"))
_CALL_KEYS_CACHED = frozenset(("method", "path", "line", "how"))  # a row cached before `kind`
_CALL_KEYS = _CALL_KEYS_CACHED | {"kind"}
_BIND_KEYS = frozenset(("owner", "name", "type", "args", "how", "line"))
_WIRE_KEYS = frozenset(("how", "src", "dst", "line"))
_CONVENTION_KEYS = frozenset(("template", "area", "line"))
_ACTION_KEYS = frozenset(("controller", "action", "method", "area", "line"))
_TABLE_KEYS = frozenset(("name", "line", "model"))
_FK_KEYS = frozenset(("src", "dst", "line"))
_STATE_KEYS = frozenset(("name", "line", "types"))
_ENDPOINT_KEYS = frozenset(("match", "prefix", "rewrite", "cluster", "line"))
_CONST_KEYS = frozenset(("name", "value", "shape", "line"))
_WRAPPER_KEYS = frozenset(("name", "index", "min_args", "max_args", "verb", "line"))
_SITE_KEYS = frozenset(("name", "client", "args", "line"))
_ARG_KEYS = frozenset(("index", "parts"))
_PART_KEYS = frozenset(("kind", "text"))
JS_LANGS = ("typescript", "tsx", "javascript")


def _int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _record(raw: object, keys: frozenset[str]) -> dict | None:
    if isinstance(raw, dict) and set(raw) == keys:
        return raw
    return None


def _rows(raw: object, cap: int) -> list | None:
    if isinstance(raw, (list, tuple)) and len(raw) <= cap:
        return list(raw)
    return None


def _span(line: object, end: object, lines: int) -> bool:
    return _int(line) and _int(end) and 1 <= line <= end <= lines


def _import_module_ok(lang: str, mod: object, level: int) -> bool:
    if lang == "python":
        return module(mod) is not None or (mod == "" and level > 0)
    if lang in JS_LANGS:
        return specifier(mod) is not None
    if lang == "proto":  # the extractor's rule: no "", "." or ".." segment
        return (specifier(mod) is not None and isinstance(mod, str) and mod.endswith(".proto")
                and not any(part in ("", ".", "..") for part in mod.split("/")))
    return module(mod) is not None


def _def(raw: object, lines: int) -> Def | None:
    r = _record(raw, _DEF_KEYS)
    if r is None or ident(r["name"]) is None or r["kind"] not in DEF_KINDS:
        return None
    if not _span(r["line"], r["end"], lines) or not isinstance(r["exported"], bool):
        return None
    return Def(r["name"], r["kind"], r["line"], r["end"], text(r["signature"], SIGNATURE_MAX), text(r["doc"], DOC_MAX), r["exported"])


def _import(raw: object, lang: str, lines: int) -> Import | None:
    r = _record(raw, _IMPORT_KEYS)
    if r is None or not _int(r["level"]) or r["level"] < 0:
        return None
    if not _import_module_ok(lang, r["module"], r["level"]):
        return None
    if r["name"] not in ("", "*") and ident(r["name"]) is None:
        return None
    if r["alias"] != "" and ident(r["alias"]) is None:
        return None
    if not _span(r["line"], r["line"], lines):
        return None
    return Import(r["module"], r["name"], r["alias"], r["level"], r["line"])


def _ref(raw: object, lang: str, lines: int) -> Ref | None:
    r = _record(raw, _REF_KEYS)
    if r is None or (r["scope"] != "" and ident(r["scope"]) is None) or r["how"] not in REF_HOWS:
        return None
    name = r["name"]
    if lang == "proto" and isinstance(name, str) and name.startswith("."):  # proto writes a rooted type name with a dot
        name = name[1:]
    if ident(name) is None:
        return None
    if not _span(r["line"], r["line"], lines):
        return None
    return Ref(r["name"], r["line"], r["scope"], r["how"])


def _route(raw: object, lang: str, lines: int) -> Route | None:
    r = _record(raw, _ROUTE_KEYS)
    if r is None or r["kind"] not in ROUTE_KINDS or not _span(r["line"], r["line"], lines):
        return None
    if r["name"] != "" and ident(r["name"]) is None:
        return None
    if r["handler"] != "" and ident(r["handler"]) is None:
        return None
    if r["kind"] == "http":
        if r["method"] not in (HTTP_METHODS if lang == "openapi" else ROUTE_METHODS) or not route_path_ok(r["path"]):
            return None
    elif r["kind"] == "screen":
        if r["method"] != "" or not route_path_ok(r["path"]):
            return None
    elif r["kind"] == "msg":
        if r["method"] != "" or not isinstance(r["path"], str) or not MSG_NAME.fullmatch(r["path"]):
            return None
    elif ident(r["method"]) is None or "." in r["method"] or not rpc_path_ok(r["path"]):
        return None
    return Route(r["kind"], r["method"], r["path"], r["name"], r["line"], text(r["signature"], SIGNATURE_MAX), text(r["doc"], DOC_MAX),
                 r["handler"])


def _simple(value: object, *, empty: bool = False) -> bool:
    """Whether `value` is an identifier without a dot (or "" when `empty`)."""
    if value == "":
        return empty
    return ident(value) is not None and "." not in value


def _bind(raw: object, lines: int) -> Bind | None:
    r = _record(raw, _BIND_KEYS)
    if r is None or (r["owner"] != "" and ident(r["owner"]) is None):  # a nested type's name is dotted
        return None
    if not _simple(r["name"]) or ident(r["type"]) is None or r["how"] not in BIND_HOWS or not _span(r["line"], r["line"], lines):
        return None
    args = r["args"]
    if not isinstance(args, (list, tuple)) or len(args) > BIND_ARGS_MAX or any(ident(a) is None for a in args):
        return None
    return Bind(r["owner"], r["name"], r["type"], tuple(args), r["how"], r["line"])


def _wire(raw: object, lines: int) -> Wire | None:
    r = _record(raw, _WIRE_KEYS)
    if r is None or r["how"] not in WIRE_HOWS or ident(r["src"]) is None or not _span(r["line"], r["line"], lines):
        return None
    if r["dst"] == "":
        if r["how"] != "view":
            return None
    elif r["how"] == "query" and isinstance(r["dst"], str) and r["dst"].startswith(PRISMA_PREFIX):
        if not _table_name(r["dst"][len(PRISMA_PREFIX):]):
            return None
    elif ident(r["dst"]) is None:
        return None
    return Wire(r["how"], r["src"], r["dst"], r["line"])


def _convention(raw: object, lines: int) -> Convention | None:
    r = _record(raw, _CONVENTION_KEYS)
    if r is None or not isinstance(r["template"], str) or not _CONVENTION.fullmatch(r["template"]):
        return None
    if ".." in r["template"].split("/") or not _simple(r["area"], empty=True) or not _span(r["line"], r["line"], lines):
        return None
    return Convention(r["template"], r["area"], r["line"])


def _action(raw: object, lines: int) -> Action | None:
    r = _record(raw, _ACTION_KEYS)
    if r is None or not _simple(r["controller"]) or not _simple(r["action"]) or r["method"] not in HTTP_METHODS:
        return None
    if not _simple(r["area"], empty=True) or not _span(r["line"], r["line"], lines):
        return None
    return Action(r["controller"], r["action"], r["method"], r["area"], r["line"])


def _table_name(value: object) -> bool:
    return isinstance(value, str) and TABLE_NAME.fullmatch(value) is not None


def _table(raw: object, lines: int) -> Table | None:
    r = _record(raw, _TABLE_KEYS)
    if r is None or not _table_name(r["name"]) or not _span(r["line"], r["line"], lines):
        return None
    if r["model"] != "" and not _table_name(r["model"]):
        return None
    return Table(r["name"], r["line"], r["model"])


def _fk(raw: object, lines: int) -> ForeignKey | None:
    r = _record(raw, _FK_KEYS)
    if r is None or not _table_name(r["src"]) or not _table_name(r["dst"]) or not _span(r["line"], r["line"], lines):
        return None
    return ForeignKey(r["src"], r["dst"], r["line"])


def _state(raw: object, lines: int) -> State | None:
    r = _record(raw, _STATE_KEYS)
    if r is None or ident(r["name"]) is None or not _span(r["line"], r["line"], lines):
        return None
    types = r["types"]
    if not isinstance(types, (list, tuple)) or len(types) > STATE_TYPES_MAX or any(ident(t) is None for t in types):
        return None
    if len(set(types)) != len(types):
        return None
    return State(r["name"], r["line"], tuple(types))


def _endpoint(raw: object, lines: int) -> Endpoint | None:
    r = _record(raw, _ENDPOINT_KEYS)
    if r is None or r["match"] not in ENDPOINT_MATCHES or not endpoint_prefix_ok(r["prefix"]):
        return None
    if r["rewrite"] != "" and not endpoint_prefix_ok(r["rewrite"], root=True):
        return None
    cluster = r["cluster"]
    if not isinstance(cluster, str) or not CLUSTER_NAME.fullmatch(cluster) or _token_shaped(cluster):
        return None
    if not _span(r["line"], r["line"], lines):
        return None
    return Endpoint(r["match"], r["prefix"], r["rewrite"], cluster, r["line"])


def _const(raw: object, lines: int) -> Const | None:
    r = _record(raw, _CONST_KEYS)
    if r is None or not isinstance(r["name"], str) or not CONST_NAME.fullmatch(r["name"]) or r["shape"] not in CONST_SHAPES:
        return None
    value = r["value"]
    if not route_path_ok(value) or not _span(r["line"], r["line"], lines):
        return None
    segments = value[1:].split("/") if value != "/" else []
    if all(seg == ":" for seg in segments) or any(_token_shaped(seg) for seg in segments):
        return None  # no literal segment to match on, or one that looks like a secret
    return Const(r["name"], value, r["shape"], r["line"])


def _wrapper(raw: object, lines: int) -> Wrapper | None:
    r = _record(raw, _WRAPPER_KEYS)
    if r is None or not isinstance(r["name"], str) or not WRAPPER_NAME.fullmatch(r["name"]) or r["verb"] not in ROUTE_METHODS:
        return None
    if not (_int(r["index"]) and _int(r["min_args"]) and _int(r["max_args"])):
        return None
    if not (0 <= r["min_args"] <= r["max_args"] <= SITE_ARGS_MAX and 0 <= r["index"] < r["max_args"]):
        return None
    if not _span(r["line"], r["line"], lines):
        return None
    return Wrapper(r["name"], r["index"], r["min_args"], r["max_args"], r["verb"], r["line"])


def _part(raw: object) -> Part | None:
    r = _record(raw, _PART_KEYS)
    if r is None or r["kind"] not in PART_KINDS or not isinstance(r["text"], str):
        return None
    kind, value = r["kind"], r["text"]
    if kind == "hole":
        ok = value == ""
    elif kind == "text":
        ok = SITE_TEXT.fullmatch(value) is not None and not any(_token_shaped(piece) for piece in value.split("/"))
    elif kind == "ref":
        ok = CONST_NAME.fullmatch(value) is not None
    else:
        names = value.split(",")
        ok = 1 <= len(names) <= SITE_ARGS_MAX and all(CONST_NAME.fullmatch(n) for n in names)
    return Part(kind, value) if ok else None


def _arg(raw: object) -> Arg | None:
    r = _record(raw, _ARG_KEYS)
    if r is None or not _int(r["index"]) or not 0 <= r["index"] < SITE_ARGS_MAX:
        return None
    rows = _rows(r["parts"], ARG_PARTS_MAX)
    if not rows:
        return None
    parts = _each(rows, _part)
    return None if parts is None else Arg(r["index"], parts)


def _site(raw: object, lines: int) -> CallSite | None:
    r = _record(raw, _SITE_KEYS)
    if r is None or not isinstance(r["name"], str) or not isinstance(r["client"], str) or not _span(r["line"], r["line"], lines):
        return None
    if r["client"] not in ("", *ROUTE_METHODS):
        return None
    rows = _rows(r["args"], SITE_ARGS_MAX)
    if not rows:
        return None
    args = _each(rows, _arg)
    if args is None:
        return None
    if r["client"] != "":
        if r["name"] != "" or len(args) != 1:
            return None
    elif not WRAPPER_NAME.fullmatch(r["name"]) or [a.index for a in args] != list(range(len(args))):
        return None
    return CallSite(r["name"], r["client"], args, r["line"])


def _call(raw: object, lines: int) -> Call | None:
    r = _record(raw, _CALL_KEYS) or _record(raw, _CALL_KEYS_CACHED)  # a cached row has no kind: it is an HTTP call
    if r is None:
        return None
    kind = r.get("kind", "http")
    if not isinstance(kind, str) or kind not in CALL_KINDS or r["how"] not in CALL_HOWS or not _span(r["line"], r["line"], lines):
        return None
    path = r["path"]
    if kind == "http":
        if r["method"] not in ROUTE_METHODS or not route_path_ok(path):
            return None
    elif kind == "grpc":
        if r["how"] != "client" or not rpc_path_ok(path) or r["method"] != path.split("/")[1]:
            return None
    elif r["how"] != "client" or r["method"] != "" or not isinstance(path, str) or not MSG_NAME.fullmatch(path):
        return None
    return Call(r["method"], path, r["line"], r["how"], kind)


def _section(raw: object, lines: int) -> Section | None:
    r = _record(raw, _SECTION_KEYS)
    if r is None or r["kind"] not in SECTION_KINDS or not _span(r["line"], r["end"], lines):
        return None
    if not _int(r["level"]) or not 0 <= r["level"] <= SECTION_LEVEL_MAX:
        return None
    return Section(text(r["title"], NAME_MAX), r["level"], r["line"], r["end"], r["kind"], text(r["text"], SECTION_TEXT_MAX))


def _link(raw: object, lines: int) -> Link | None:
    r = _record(raw, _LINK_KEYS)
    if r is None or specifier(r["target"]) is None or not _span(r["line"], r["line"], lines):
        return None
    return Link(r["target"], r["line"])


def _dep(raw: object) -> Dep | None:
    r = _record(raw, _DEP_KEYS)
    if r is None or package_name(r["name"]) is None or r["group"] not in DEP_GROUPS:
        return None
    return Dep(r["name"], text(r["spec"], NAME_MAX), r["group"])


def _each(rows: list, make) -> tuple | None:
    out = []
    for row in rows:
        item = make(row)
        if item is None:
            return None
        out.append(item)
    return tuple(out)


def _filled(rows: object, key: str) -> object:
    """`rows` with `key` set to "" on each record that lacks it: a cached row from before the field existed."""
    if not isinstance(rows, (list, tuple)):
        return rows
    return [{**row, key: ""} if isinstance(row, dict) and key not in row else row for row in rows]


def check_facts(raw: object, lang: str, lines: int, *, cached: bool = False) -> Facts | None:
    """The `Facts` in `raw` (JSON from an extractor), or None when anything in it is not as it must be.

    `raw` must be a mapping of exactly the `Facts` fields for `lang`, every list within its cap (`notes` are
    cut to `MAX_NOTES` instead, since a chatty extractor is not forging anything), every name an ASCII
    identifier or module path, every `kind`, `group` and `ecosystem` known, every `Import.module` and
    `Link.target` valid for the language, and every line an int inside `1..lines`, with `line <= end`.
    Free text is cleaned with `text()` and cut to its limit, never refused. One bad record refuses the lot:
    an extractor that wants to survive an odd record drops it first, with a note. A reply must carry every field of
    `LATE_FIELDS` (`routes`, `calls`, `binds`, `wires`, `conventions`, `actions`, `tables`, `fks`, `states`, `endpoints`, `consts`, `wrappers`, `sites`), a `how` on each ref and a `handler` on
    each route; only a `cached` row, written before they existed, may lack any of them and then has none (an absent
    table is empty, an absent `how` or `handler` is "").
    """
    if cached and isinstance(raw, dict) and set(raw) <= _FACT_KEYS and _FACT_KEYS - set(raw) <= set(LATE_FIELDS):
        raw = {**{key: [] for key in _FACT_KEYS - set(raw)}, **raw}
        raw["refs"] = _filled(raw["refs"], "how")
        raw["routes"] = _filled(raw["routes"], "handler")
    if lang not in LANGUAGES or not _int(lines) or not isinstance(raw, dict) or set(raw) != _FACT_KEYS:
        return None
    if raw["lang"] != lang or raw["ecosystem"] not in ECOSYSTEMS:
        return None
    if raw["package"] != "" and (package_name if lang == "manifest" else module)(raw["package"]) is None:
        return None
    caps = (("defs", MAX_DEFS), ("imports", MAX_IMPORTS), ("refs", MAX_REFS), ("sections", MAX_SECTIONS), ("links", MAX_LINKS), ("deps", MAX_DEPS),
            ("routes", MAX_ROUTES), ("calls", MAX_CALLS), ("binds", MAX_BINDS), ("wires", MAX_WIRES), ("conventions", CONVENTIONS_MAX),
            ("actions", MAX_ACTIONS), ("tables", TABLES_MAX), ("fks", FKS_MAX), ("states", STATES_MAX), ("endpoints", MAX_ROUTES),
            ("consts", MAX_CONSTS), ("wrappers", MAX_WRAPPERS), ("sites", MAX_CALL_SITES))
    rows = {name: _rows(raw[name], cap) for name, cap in caps}
    if any(v is None for v in rows.values()) or not isinstance(raw["notes"], (list, tuple)):
        return None
    defs = _each(rows["defs"], lambda r: _def(r, lines))
    imports = _each(rows["imports"], lambda r: _import(r, lang, lines))
    refs = _each(rows["refs"], lambda r: _ref(r, lang, lines))
    sections = _each(rows["sections"], lambda r: _section(r, lines))
    links = _each(rows["links"], lambda r: _link(r, lines))
    deps = _each(rows["deps"], _dep)
    routes = _each(rows["routes"], lambda r: _route(r, lang, lines))
    calls = _each(rows["calls"], lambda r: _call(r, lines))
    binds = _each(rows["binds"], lambda r: _bind(r, lines))
    wires = _each(rows["wires"], lambda r: _wire(r, lines))
    conventions = _each(rows["conventions"], lambda r: _convention(r, lines))
    actions = _each(rows["actions"], lambda r: _action(r, lines))
    tables = _each(rows["tables"], lambda r: _table(r, lines))
    fks = _each(rows["fks"], lambda r: _fk(r, lines))
    states = _each(rows["states"], lambda r: _state(r, lines))
    endpoints = _each(rows["endpoints"], lambda r: _endpoint(r, lines))
    consts = _each(rows["consts"], lambda r: _const(r, lines))
    wrappers = _each(rows["wrappers"], lambda r: _wrapper(r, lines))
    sites = _each(rows["sites"], lambda r: _site(r, lines))
    if any(v is None for v in (defs, imports, refs, sections, links, deps, routes, calls, binds, wires, conventions, actions,
                               tables, fks, states, endpoints, consts, wrappers, sites)):
        return None
    if (consts or wrappers or sites) and lang != "csharp" and lang not in JS_LANGS:
        return None  # only the languages whose extractors read constants and wrappers may carry them
    return Facts(
        lang=lang,
        doc=text(raw["doc"], DOC_MAX),
        defs=defs,
        imports=imports,
        refs=refs,
        sections=sections,
        links=links,
        deps=deps,
        package=raw["package"],
        ecosystem=raw["ecosystem"],
        status=text(raw["status"], DOC_MAX),
        notes=_clean_notes(raw["notes"]),
        routes=routes,
        calls=calls,
        binds=binds,
        wires=wires,
        conventions=conventions,
        actions=actions,
        tables=tables,
        fks=fks,
        states=states,
        endpoints=endpoints,
        consts=consts,
        wrappers=wrappers,
        sites=sites,
    )
