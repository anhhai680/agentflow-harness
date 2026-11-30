"""Java's HTTP routes (Spring MVC and WebFlux), calls (RestTemplate, RestClient, WebClient, MockMvc) and declarative
clients (Feign and `@HttpExchange` interfaces), from tree-sitter nodes.

`read` is called by `graph_syntax_java.Walk.facts` in the worker. It never evaluates, imports or resolves anything: a
path is read only from string literals and `+` concatenations of at most `OPERANDS_MAX` operands (a call's non-literal
operands are holes; a route's path has none). The walk keeps an explicit stack, and every list it reads (a declaration's
annotations, an annotation's arguments, a `{...}` array, an argument list) is bounded before it is iterated, so a
hostile file costs a count and not time or a crash. It uses the standard library, `graph_model` and `graph_http` only.

Each framework's gate is an import of its package (`Import.module` is the package, so `a.b.*` and `a.b.C` both match):
`org.springframework.web.bind.annotation` for routes and Spring mappings, `org.springframework.cloud.openfeign` for
`@FeignClient`, `org.springframework.web.service.annotation` for the exchange annotations, and
`org.springframework.web.client`, `org.springframework.web.reactive.function.client` or
`org.springframework.test.web.servlet.request` for calls.

A route is a method of a class or interface that is not a declarative client, with `@GetMapping` and the other verb
annotations, or `@RequestMapping` (`method = RequestMethod.X`, or a `{...}` of them; none is `ANY`). A type-level
`@RequestMapping` is the prefix. A type with `@FeignClient`, or a type-level `@HttpExchange`, is a declarative client:
its mappings are calls with `how="declared"` and never routes (a Feign type reads the Spring mappings, with its `path`
and type-level `@RequestMapping` as the prefix; an exchange type reads `@GetExchange` and the other exchange
annotations, and `@HttpExchange(method = "...", url = "...")`, with a type-level `@HttpExchange("...")` as the prefix).
`url` and `name` of `@FeignClient` are never read.

A call is `restTemplate.getForObject(path, ...)` and its siblings, `exchange(path, HttpMethod.X, ...)`,
`<expr>.get().uri(path)` and `<expr>.method(HttpMethod.X).uri(path)` (RestClient, WebClient), and MockMvc's `get(path)` and
the other verbs. Everything counted as dropped is a `routes_skipped` or `calls_skipped` note.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from agentflow.graph_http import (
    OPERANDS_MAX,
    PATHS_PER_DECL,
    ROUTES_PER_HANDLER,
    Found,
    call_template,
    code_template,
    imports_any,
    join,
)
from agentflow.graph_model import NAME_MAX, ROUTE_METHODS, SIGNATURE_MAX, Call, Import, Route, ident, text

WEB_GATE = ("org.springframework.web.bind.annotation",)
FEIGN_GATE = ("org.springframework.cloud.openfeign",)
EXCHANGE_GATE = ("org.springframework.web.service.annotation",)
CALL_GATE = ("org.springframework.web.client", "org.springframework.web.reactive.function.client",
             "org.springframework.test.web.servlet.request")
MAPPING_VERBS = {"GetMapping": "GET", "PostMapping": "POST", "PutMapping": "PUT", "DeleteMapping": "DELETE",
                 "PatchMapping": "PATCH"}
EXCHANGE_VERBS = {"GetExchange": "GET", "PostExchange": "POST", "PutExchange": "PUT", "DeleteExchange": "DELETE",
                  "PatchExchange": "PATCH"}
MAPPING_NAMES = frozenset({*MAPPING_VERBS, "RequestMapping"})
EXCHANGE_NAMES = frozenset({*EXCHANGE_VERBS, "HttpExchange"})
TYPE_NAMES = frozenset({"RequestMapping", "FeignClient", "HttpExchange"})
TEMPLATE_METHODS = {
    "getForObject": "GET", "getForEntity": "GET", "postForObject": "POST", "postForEntity": "POST",
    "postForLocation": "POST", "put": "PUT", "delete": "DELETE", "patchForObject": "PATCH", "headForHeaders": "HEAD",
    "optionsForAllow": "OPTIONS"}
MOCK_VERBS = {"get": "GET", "post": "POST", "patch": "PATCH", "head": "HEAD", "options": "OPTIONS"}
FLUENT_VERBS = {"get": "GET", "post": "POST", "put": "PUT", "delete": "DELETE", "patch": "PATCH", "head": "HEAD",
                "options": "OPTIONS"}
ATTRIBUTES_PER_DECL = 2 * ROUTES_PER_HANDLER  # annotations kept for one declaration; one more is one skip
TEMPLATE_PARTS = 2 * OPERANDS_MAX + 1  # fragments and holes of a string that is read
SCAN = 64  # child positions read of a modifier list, an argument list or an array
_TYPES = frozenset(("class_declaration", "interface_declaration", "enum_declaration", "record_declaration",
                    "annotation_type_declaration"))
_ANNOTATIONS = frozenset(("marker_annotation", "annotation"))
_COMMENTS = frozenset(("line_comment", "block_comment"))
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://")
_ABSENT = object()  # an annotation with no path argument


@dataclass(frozen=True)
class _Gates:
    web: bool
    feign: bool
    exchange: bool
    calls: bool


def read(walk, root, imports: Sequence[Import]) -> Found:
    """The routes and calls of one Java file, and the counts of what was dropped.

    `walk` is the file's `graph_syntax_java.Walk` (its `text`, `line` and `doc_block`); `root` is the tree's root node.
    Never raises on a tree."""
    found = Found()
    gates = _Gates(imports_any(imports, WEB_GATE), imports_any(imports, FEIGN_GATE), imports_any(imports, EXCHANGE_GATE),
                   imports_any(imports, CALL_GATE))
    if not (gates.web or gates.exchange or gates.calls):
        return found
    stack: list[tuple[object, str]] = [(root, "")]
    while stack:
        node, outer = stack.pop()
        kind = node.type
        inner = outer
        if kind in ("class_declaration", "interface_declaration") and (gates.web or gates.exchange):
            _type(walk, node, outer, gates, found)
        elif kind == "method_invocation" and gates.calls:
            _invocation(walk, node, found)
        if kind in _TYPES:
            name = node.child_by_field_name("name")
            inner = (outer + (walk.text(name) if name is not None else "") + ".")[: NAME_MAX + 1]
        stack.extend((c, inner) for c in reversed(node.named_children))
    return found


# --- strings and paths ---


def _string_parts(walk, node) -> list[str | None] | None:
    """A string as literal text with None for each hole (an escape); None for a string with too many parts, or a text
    block, which is not read."""
    if node.child_count > TEMPLATE_PARTS + 4:
        return None
    out: list[str | None] = []
    for i in range(node.child_count):
        child = node.child(i)
        if child is None:
            continue
        part = child.type
        if part == "string_fragment":
            out.append(walk.text(child))
        elif part == "escape_sequence":
            out.append(None)
        elif part != '"':
            return None
    return out


def _is_plus(node) -> bool:
    if node.type != "binary_expression":
        return False
    op = node.child_by_field_name("operator")
    return op is not None and op.type == "+"


def _is_path_expression(node) -> bool:
    """Whether `node` is one of the shapes a path is read from: a string or a `+` expression."""
    return node.type == "string_literal" or _is_plus(node)


def _operand(walk, node) -> list[str | None] | None:
    if node.type == "string_literal":
        return _string_parts(walk, node)
    return [None]


def _parts(walk, expr) -> list[str | None] | None:
    """`expr` as literal text with None for each hole; None for a concatenation of more than `OPERANDS_MAX` operands, a
    string of too many parts or a text block."""
    if not _is_plus(expr):
        return _operand(walk, expr)
    operands: list = []
    stack = [expr]
    while stack:
        node = stack.pop()
        if _is_plus(node):
            for side in ("right", "left"):  # left is popped first
                child = node.child_by_field_name(side)
                if child is not None:
                    stack.append(child)
            continue
        operands.append(node)
        if len(operands) > OPERANDS_MAX:
            return None
    out: list[str | None] = []
    for operand in operands:
        part = _operand(walk, operand)
        if part is None:
            return None
        out.extend(part)
    return out


def _literal(walk, node) -> str | None:
    """The text of a string or of a `+` of at most `OPERANDS_MAX` strings, as written; None for anything else (a name, a
    field reference, a call: a route's path is a literal)."""
    if node is None or not _is_path_expression(node):
        return None
    parts = _parts(walk, node)
    return None if parts is None or None in parts else "".join(parts)


def _declared_path(prefix: str, path: str) -> str:
    """A declared client's prefix and path as one written path. An absolute URL keeps its scheme and authority, which
    `call_template` then drops, so no host is stored."""
    if _SCHEME.match(path):
        return path
    if _SCHEME.match(prefix):
        rest = path.strip("/")
        return prefix.rstrip("/") + "/" + rest if rest else prefix
    return join(prefix, path)


# --- annotations ---


def _annotation_name(walk, annotation) -> str:
    """An annotation's last identifier (`org.a.GetMapping` is `GetMapping`)."""
    name = annotation.child_by_field_name("name")
    if name is not None and name.type == "scoped_identifier":
        name = name.child_by_field_name("name")
    if name is None or name.type != "identifier":
        return ""
    return walk.text(name)


def _annotations(walk, node, wanted, limit: int) -> tuple[list[tuple[str, object]], object | None, bool]:
    """`(name, annotation)` of the first `limit` annotations of `node` whose name is in `wanted`, the node's first
    annotation of any name (or None), and whether anything was left unread: more kept than `limit`, or a modifier list
    with more than `SCAN` positions. Only the first `SCAN` child positions of the modifiers are asked for, so a
    declaration with thousands of annotations costs a constant."""
    mods = None
    for i in range(min(node.child_count, 2)):  # the modifiers come first
        child = node.child(i)
        if child is not None and child.type == "modifiers":
            mods = child
            break
    if mods is None:
        return [], None, False
    kept: list[tuple[str, object]] = []
    first = None
    over = False
    count = mods.child_count
    for i in range(min(count, SCAN)):
        annotation = mods.child(i)
        if annotation is None or annotation.type not in _ANNOTATIONS:
            continue
        if first is None:
            first = annotation
        name = _annotation_name(walk, annotation)
        if name in wanted:
            if len(kept) >= limit:
                over = True
            else:
                kept.append((name, annotation))
    return kept, first, over or count > SCAN


def _arguments(walk, annotation) -> tuple[list[tuple[str | None, object]], bool]:
    """`(key, value)` of an annotation's first `SCAN` arguments (`key` is None for the positional one), and whether
    there were more positions than that."""
    lst = annotation.child_by_field_name("arguments")
    if lst is None:
        return [], False
    out: list[tuple[str | None, object]] = []
    for i in range(min(lst.child_count, SCAN)):
        arg = lst.child(i)
        if arg is None or not arg.is_named or arg.type in _COMMENTS:
            continue
        if arg.type == "element_value_pair":
            key, value = arg.child_by_field_name("key"), arg.child_by_field_name("value")
            if key is not None and value is not None:
                out.append((walk.text(key), value))
        else:
            out.append((None, arg))
    return out, lst.child_count > SCAN


def _elements(node, limit: int) -> tuple[list, bool]:
    """The first `limit` elements of a `{...}` array (a value that is not one is its own single element), and whether
    there were more, or more positions than `SCAN`."""
    if node.type != "element_value_array_initializer":
        return [node], False
    out: list = []
    over = node.child_count > SCAN
    for i in range(min(node.child_count, SCAN)):
        child = node.child(i)
        if child is None or not child.is_named or child.type in _COMMENTS:
            continue
        if len(out) >= limit:
            return out, True
        out.append(child)
    return out, over


def _paths(walk, annotation, keys: tuple[str, ...], positional: bool = True) -> tuple[list, bool]:
    """The paths of an annotation, at most `PATHS_PER_DECL`, and whether anything was left unread. A path is text, None
    when it is not a literal, or `_ABSENT` when the annotation gives none (an empty `{}` is none too). A key that may be
    past the arguments read gives no path and `over`."""
    args, more = _arguments(walk, annotation)
    for key, value in args:
        if (key is None and positional) or key in keys:
            elements, over = _elements(value, PATHS_PER_DECL)
            if not elements and not over:
                return [_ABSENT], False
            return [_literal(walk, e) for e in elements], over
    return ([], True) if more else ([_ABSENT], False)


def _last_name(walk, node) -> str:
    """The last name of an identifier or a field chain (`a.b.C` is `C`), else ""."""
    if node is None:
        return ""
    if node.type == "field_access":
        node = node.child_by_field_name("field")
    return walk.text(node) if node is not None and node.type == "identifier" else ""


def _enum(walk, node, owner: str) -> str | None:
    """`X` of `<owner>.X` (the owner may be qualified), else None."""
    if node is None or node.type != "field_access":
        return None
    if _last_name(walk, node.child_by_field_name("object")) != owner:
        return None
    return _last_name(walk, node)


def _verb_literal(walk, node) -> str | None:
    """A method written as a string literal, upper-cased; None when it is not one."""
    word = _literal(walk, node)
    return word.upper() if word is not None else None


def _request_methods(walk, annotation, found: Found, kind: str) -> list[str]:
    """The verbs of a `@RequestMapping`: `method = RequestMethod.X` or a `{...}` of them (at most `PATHS_PER_DECL`
    elements), `ANY` for none. An element that is not `RequestMethod.X` is a skip."""
    args, more = _arguments(walk, annotation)
    for key, value in args:
        if key == "method":
            elements, over = _elements(value, PATHS_PER_DECL)
            if not elements and not over:
                return ["ANY"]
            verbs: list[str] = []
            for element in elements:
                verb = _enum(walk, element, "RequestMethod")
                if verb is None or verb not in ROUTE_METHODS or verb == "ANY":
                    found.skip(kind)
                elif verb not in verbs:
                    verbs.append(verb)
            if over:
                found.skip(kind)
            return verbs
    if more:  # `method` may be past the arguments read
        found.skip(kind)
        return []
    return ["ANY"]


def _exchange_methods(walk, name: str, annotation, found: Found) -> list[str]:
    """The verb of an exchange annotation: `GetExchange` and its siblings name it; `@HttpExchange(method = "...")` is
    upper-cased, `ANY` when it is absent or not a literal, and a skip when it is a literal that is no HTTP verb."""
    if name in EXCHANGE_VERBS:
        return [EXCHANGE_VERBS[name]]
    args, more = _arguments(walk, annotation)
    for key, value in args:
        if key == "method":
            word = _verb_literal(walk, value)
            if word is None:
                return ["ANY"]
            if word not in ROUTE_METHODS or word == "ANY":
                found.skip("calls")
                return []
            return [word]
    if more:
        found.skip("calls")
        return []
    return ["ANY"]


# --- routes and declared calls ---


def _type(walk, node, outer: str, gates: _Gates, found: Found) -> None:
    """The routes, or the declared calls, of the handlers of one class or interface."""
    name_node = node.child_by_field_name("name")
    cname = walk.text(name_node) if name_node is not None else ""
    attrs, _, over = _annotations(walk, node, TYPE_NAMES, ATTRIBUTES_PER_DECL)
    by: dict[str, object] = {}
    for name, annotation in attrs:
        by.setdefault(name, annotation)
    feign = gates.feign and "FeignClient" in by
    exchange_type = gates.exchange and "HttpExchange" in by
    kind = "calls" if feign or exchange_type else "routes"
    if over:
        found.skip(kind)
    body = node.child_by_field_name("body")
    if body is None:
        return
    if feign:
        mapping = "calls" if gates.web else ""
    elif exchange_type:
        mapping = ""  # a declarative client's mappings are never routes
    else:
        mapping = "routes" if gates.web else ""
    wanted = (MAPPING_NAMES if mapping else frozenset()) | (EXCHANGE_NAMES if gates.exchange else frozenset())
    if not wanted:
        return
    map_prefixes: list = []
    if mapping:
        request = by.get("RequestMapping")
        paths, more = _paths(walk, request, ("value", "path")) if request is not None else ([_ABSENT], False)
        if feign:
            lead, lead_more = _paths(walk, by["FeignClient"], ("path",), positional=False)
            more = more or lead_more
            map_prefixes = [_concat(a, b) for a in lead for b in paths]
        else:
            map_prefixes = list(paths)
        if more:
            found.skip(kind)
    exchange_prefixes: list = [_ABSENT]
    if exchange_type:
        exchange_prefixes, more = _paths(walk, by["HttpExchange"], ("value", "url"))
        if more:
            found.skip("calls")
    qualified = outer + cname
    prev = None
    for member in body.named_children:
        if member.type == "method_declaration":
            _handler(walk, member, prev, qualified, wanted, mapping, map_prefixes, exchange_prefixes, found)
        prev = member


def _concat(a, b):
    """Two prefix parts joined, `_ABSENT` when both are absent, None when either is not a literal."""
    if a is None or b is None:
        return None
    if a is _ABSENT:
        return b
    if b is _ABSENT:
        return a
    return join(a, b)


def _handler(walk, method, prev, qualified: str, wanted, mapping: str, map_prefixes: list, exchange_prefixes: list,
             found: Found) -> None:
    attrs, first, over = _annotations(walk, method, wanted, ATTRIBUTES_PER_DECL)
    if over:
        found.skip(mapping or "calls")
    if not attrs:
        return
    line = walk.line(first.start_point[0])
    mapped = [(name, annotation) for name, annotation in attrs if name in MAPPING_NAMES]
    exchanged = [(name, annotation) for name, annotation in attrs if name in EXCHANGE_NAMES]
    if mapped and mapping == "routes":
        name_node = method.child_by_field_name("name")
        mname = walk.text(name_node) if name_node is not None and name_node.type == "identifier" else ""
        handler = (ident(f"{qualified}.{mname}") or "") if mname else ""
        doc = walk.doc_block(method, prev)
        _emit(walk, mapped, map_prefixes, "routes", found, line, handler, doc)
    elif mapped and mapping == "calls":
        _emit(walk, mapped, map_prefixes, "calls", found, line, "", "")
    if exchanged:
        _emit(walk, exchanged, exchange_prefixes, "calls", found, line, "", "")


def _jobs(walk, attrs: list, prefixes: list, kind: str, found: Found):
    """`(verb, prefix, path)` of each annotation's verbs and paths and each prefix, reading each annotation as the
    consumer asks for it. A path or prefix that is not a literal is a skip; `_ABSENT` is returned as is."""
    for name, annotation in attrs:
        if name == "RequestMapping":
            verbs = _request_methods(walk, annotation, found, kind)
            keys = ("value", "path")
        elif name in MAPPING_VERBS:
            verbs, keys = [MAPPING_VERBS[name]], ("value", "path")
        else:
            verbs, keys = _exchange_methods(walk, name, annotation, found), ("value", "url")
        if not verbs:
            continue
        paths, over = _paths(walk, annotation, keys)
        if over:
            found.skip(kind)
        for path in paths:
            if path is None:
                found.skip(kind)
                continue
            for verb in verbs:
                for prefix in prefixes:
                    if prefix is None:
                        found.skip(kind)
                        continue
                    yield verb, prefix, path


def _emit(walk, attrs: list, prefixes: list, kind: str, found: Found, line: int, handler: str, doc: str) -> None:
    seen: set[tuple[str, str]] = set()
    for verb, prefix, path in _jobs(walk, attrs, prefixes, kind, found):
        if kind == "calls":
            if path is _ABSENT and prefix is _ABSENT:  # no path at all is no call
                continue
            written = _declared_path("" if prefix is _ABSENT else prefix, "" if path is _ABSENT else path)
            template = call_template([written])
        else:
            written = join("" if prefix is _ABSENT else prefix, "" if path is _ABSENT else path)
            template = code_template(written)
        if template is None:
            found.skip(kind)
            continue
        if (verb, template) in seen:
            continue
        if len(seen) >= ROUTES_PER_HANDLER:
            found.skip(kind)  # one skip for the handler, however many were left
            return
        seen.add((verb, template))
        if kind == "calls":
            found.calls.append(Call(verb, template, line, "declared"))
        else:
            found.routes.append(Route("http", verb, template, handler, line, text(f"{verb} {written}", SIGNATURE_MAX), doc))


# --- calls ---


def _first_arguments(node, limit: int) -> list:
    """The first `limit` arguments of an argument list. Only the first `SCAN` child positions are asked for."""
    out: list = []
    if node is None:
        return out
    for i in range(min(node.child_count, SCAN)):
        arg = node.child(i)
        if arg is None or not arg.is_named or arg.type in _COMMENTS:
            continue
        out.append(arg)
        if len(out) == limit:
            break
    return out


def _invocation(walk, node, found: Found) -> None:
    name_node = node.child_by_field_name("name")
    if name_node is None or name_node.type != "identifier":
        return
    name = walk.text(name_node)
    obj = node.child_by_field_name("object")
    args = node.child_by_field_name("arguments")
    if name == "uri":
        method = _fluent_method(walk, obj)
        given = _first_arguments(args, 1) if method is not None else []
        if given:
            _add_call(walk, name_node, given[0], method, found)
    elif name == "exchange":
        given = _first_arguments(args, 2)
        if len(given) == 2:
            verb = _enum(walk, given[1], "HttpMethod")
            if verb is not None:
                _add_call(walk, name_node, given[0], verb, found)
    elif name in TEMPLATE_METHODS:
        given = _first_arguments(args, 1)
        if given:
            _add_call(walk, name_node, given[0], TEMPLATE_METHODS[name], found)
    elif name in MOCK_VERBS and (obj is None or _last_name(walk, obj) == "MockMvcRequestBuilders"):
        given = _first_arguments(args, 1)
        if given:
            _add_call(walk, name_node, given[0], MOCK_VERBS[name], found)


def _fluent_method(walk, obj) -> str | None:
    """The verb of what comes before `.uri(...)`: `<expr>.get()` and the other verbs with no argument, or
    `<expr>.method(HttpMethod.X)`. None for anything else."""
    if obj is None or obj.type != "method_invocation":
        return None
    name_node = obj.child_by_field_name("name")
    if name_node is None or name_node.type != "identifier":
        return None
    name = walk.text(name_node)
    given = _first_arguments(obj.child_by_field_name("arguments"), 1)
    if name in FLUENT_VERBS:
        return FLUENT_VERBS[name] if not given else None
    if name == "method" and given:
        return _enum(walk, given[0], "HttpMethod")
    return None


def _add_call(walk, name_node, expr, method: str, found: Found) -> None:
    if not _is_path_expression(expr):  # a plain name, member or call is not a path
        return
    parts = _parts(walk, expr)
    if parts is None or all(p is None for p in parts):  # too many operands or parts, or no literal text: counted
        found.skip("calls")
        return
    template = call_template(parts)
    if template is None or method not in ROUTE_METHODS or method == "ANY":
        found.skip("calls")
        return
    found.calls.append(Call(method, template, walk.line(name_node.start_point[0]), "client"))
