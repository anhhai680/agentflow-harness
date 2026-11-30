"""C#'s HTTP routes (ASP.NET Core controllers), calls (`HttpClient`, `HttpRequestMessage`) and Refit interfaces, from
tree-sitter nodes.

`read` is called by `graph_syntax_csharp.Walk.facts` in the worker. It never evaluates, imports or resolves anything: a
path is read only from string literals (regular, verbatim, raw), interpolated strings (each interpolation is a hole)
and `+` concatenations of at most `OPERANDS_MAX` operands, whose non-literal operands are holes. The walk keeps an
explicit stack, and every list it reads (a declaration's attributes, an attribute's arguments, an argument list, the
parts of an interpolated string) is bounded before it is iterated, so a hostile file costs a count and not time or a
crash. It uses the standard library, `graph_model` and `graph_http` only.

A route comes from a controller: a class with `[ApiController]`, or one whose name ends `Controller` (the gate is the
class, because `Microsoft.AspNetCore.Mvc` often comes from a global `using`). The class's `[Route("...")]` attributes
(at most `PATHS_PER_DECL`) are its prefixes. A handler is a method of the class: `[HttpGet("...")]` and the other verb
attributes, and `[AcceptVerbs("GET", "HEAD", Route = "...")]`, give routes; a `[Route("...")]` on a method with no verb
attribute is `ANY`, and one beside a verb attribute with no template of its own gives that verb its template. A
template that starts with `/` or `~/` ignores the prefixes. `[controller]` is the class name without `Controller` and
`[action]` is the method name; any other `[token]` drops the route. A path that is not a literal drops the route; so
does every other way a route can not be written. Each of these is counted (`routes_skipped`).

A call is `<expr>.<Name>(path, ...)` for the `HttpClient` method names, in every file, and `new HttpRequestMessage(
HttpMethod.<Verb>, path)`. A Refit interface (`using Refit;`) gives a `declared` call for each method with `[Get]`,
`[Post]`, `[Put]`, `[Delete]`, `[Patch]`, `[Head]` or `[Options]`, and never a route.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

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

REFIT_GATE = ("Refit",)
VERB_ATTRIBUTES = {"HttpGet": "GET", "HttpPost": "POST", "HttpPut": "PUT", "HttpDelete": "DELETE", "HttpPatch": "PATCH",
                   "HttpHead": "HEAD", "HttpOptions": "OPTIONS"}
REFIT_ATTRIBUTES = {"Get": "GET", "Post": "POST", "Put": "PUT", "Delete": "DELETE", "Patch": "PATCH", "Head": "HEAD",
                    "Options": "OPTIONS"}
CLIENT_METHODS = {
    "GetAsync": "GET", "GetStringAsync": "GET", "GetStreamAsync": "GET", "GetByteArrayAsync": "GET",
    "GetFromJsonAsync": "GET", "PostAsync": "POST", "PostAsJsonAsync": "POST", "PutAsync": "PUT",
    "PutAsJsonAsync": "PUT", "PatchAsync": "PATCH", "PatchAsJsonAsync": "PATCH", "DeleteAsync": "DELETE",
    "DeleteFromJsonAsync": "DELETE"}
CLASS_ATTRIBUTES = frozenset({"ApiController", "Route"})
HANDLER_ATTRIBUTES = frozenset({*VERB_ATTRIBUTES, "AcceptVerbs", "Route"})
ATTRIBUTES_PER_DECL = 2 * ROUTES_PER_HANDLER  # route attributes kept for one declaration; one more is one skip
TEMPLATE_PARTS = 2 * OPERANDS_MAX + 1  # fragments and holes of a string that is read
SCAN = 64  # child positions read of an attribute list, an argument list or a node's own attribute lists
_TYPES = frozenset(("class_declaration", "struct_declaration", "interface_declaration", "record_declaration",
                    "record_struct_declaration"))
_COMMENTS = frozenset(("comment",))
_STRINGS = frozenset(("string_literal", "verbatim_string_literal", "raw_string_literal", "interpolated_string_expression"))
_TOKEN = re.compile(r"\[([^\[\]]*)\]")
_ABSENT = object()  # an attribute with no template argument


def read(walk, root, imports: Sequence[Import]) -> Found:
    """The routes and calls of one C# file, and the counts of what was dropped.

    `walk` is the file's `graph_syntax_csharp.Walk` (its `text`, `line` and `doc`); `root` is the tree's root node.
    Never raises on a tree."""
    found = Found()
    refit = imports_any(imports, REFIT_GATE)
    stack: list[tuple[object, str]] = [(root, "")]
    while stack:
        node, outer = stack.pop()
        kind = node.type
        inner = outer
        if kind == "class_declaration":
            _class(walk, node, outer, found)
        elif kind == "interface_declaration" and refit:
            _interface(walk, node, found)
        elif kind == "invocation_expression":
            _invocation(walk, node, found)
        elif kind == "object_creation_expression":
            _creation(walk, node, found)
        if kind in _TYPES:
            name = node.child_by_field_name("name")
            inner = (outer + (walk.text(name) if name is not None else "") + ".")[: NAME_MAX + 1]
        stack.extend((c, inner) for c in reversed(node.named_children))
    return found


# --- strings and paths ---


def _string_parts(walk, node) -> list[str | None] | None:
    """A string as literal text with None for each hole (an interpolation, an escape, an escaped brace); None for a
    string with too many parts, or one written in a form that is not read (a `u8` suffix)."""
    kind = node.type
    if kind in ("string_literal", "interpolated_string_expression"):
        if node.child_count > TEMPLATE_PARTS + 4:
            return None
        out: list[str | None] = []
        for i in range(node.child_count):
            child = node.child(i)
            if child is None:
                continue
            part = child.type
            if part == "string_literal_content":
                out.append(walk.text(child))
            elif part == "string_content":
                raw = walk.text(child)
                out.append(None if "{{" in raw or "}}" in raw else raw)
            elif part in ("escape_sequence", "interpolation"):
                out.append(None)
        return out
    raw = walk.text(node)
    if kind == "verbatim_string_literal":
        if len(raw) < 3 or not raw.startswith('@"') or not raw.endswith('"'):
            return None
        return [raw[2:-1].replace('""', '"')]
    quotes = len(raw) - len(raw.lstrip('"'))  # a raw string: its own run of quotes opens and closes it
    if quotes < 3 or len(raw) < 2 * quotes or not raw.endswith('"' * quotes):
        return None
    return [raw[quotes:-quotes]]


def _is_plus(node) -> bool:
    if node.type != "binary_expression":
        return False
    op = node.child_by_field_name("operator")
    return op is not None and op.type == "+"


def _is_path_expression(node) -> bool:
    """Whether `node` is one of the shapes a path is read from: a string, an interpolated string or a `+` expression."""
    return node.type in _STRINGS or _is_plus(node)


def _operand(walk, node) -> list[str | None] | None:
    if node.type in _STRINGS:
        return _string_parts(walk, node)
    return [None]


def _parts(walk, expr) -> list[str | None] | None:
    """`expr` as literal text with None for each hole; None for a concatenation of more than `OPERANDS_MAX` operands or
    a string of too many parts."""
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
    """The text of a string or of a `+` of at most `OPERANDS_MAX` strings, as written; None for anything else (an
    interpolated string, a name, a call: a route's path is a literal)."""
    if node is None:
        return None
    parts = _parts(walk, node)
    return None if parts is None or None in parts else "".join(parts)


# --- attributes ---


def _simple_name(walk, node) -> str:
    """The identifier of an `identifier`, a `generic_name` (its head) or a `qualified_name` (its last name)."""
    if node is not None and node.type == "qualified_name":
        node = node.child_by_field_name("name")
    if node is not None and node.type == "generic_name":
        node = next((node.child(i) for i in range(min(node.child_count, 2)) if node.child(i).type == "identifier"), None)
    if node is None or node.type != "identifier":
        return ""
    return walk.text(node)


def _attribute_name(walk, attr) -> str:
    """An attribute's last identifier with an `Attribute` suffix removed."""
    name = _simple_name(walk, attr.child_by_field_name("name"))
    return name[: -len("Attribute")] if name.endswith("Attribute") and len(name) > len("Attribute") else name


def _attributes(walk, node, wanted, limit: int) -> tuple[list[tuple[str, object]], object | None, bool]:
    """`(name, attribute)` of the first `limit` attributes of `node` whose name is in `wanted`, the node's first
    attribute list (or None), and whether anything was left unread: more kept than `limit`, a list with more than
    `SCAN` positions, or more than `SCAN` attribute lists. Only the first `SCAN` child positions of `node` are asked
    for, so a declaration with thousands of attributes costs a constant."""
    kept: list[tuple[str, object]] = []
    first = None
    over = False
    count = node.child_count
    for i in range(min(count, SCAN)):
        lst = node.child(i)
        if lst is None or lst.type in _COMMENTS:
            continue
        if lst.type != "attribute_list":  # the attribute lists come first: the first other child ends them
            return kept, first, over
        if first is None:
            first = lst
        for j in range(min(lst.child_count, SCAN)):
            attr = lst.child(j)
            if attr is None:
                continue
            if attr.type == "attribute_target_specifier" and not walk.text(attr).startswith("method"):
                break  # `[return: ...]`, `[param: ...]` and the like mark no handler
            if attr.type != "attribute":
                continue
            name = _attribute_name(walk, attr)
            if name in wanted:
                if len(kept) >= limit:
                    over = True
                else:
                    kept.append((name, attr))
        if lst.child_count > SCAN:
            over = True
    return kept, first, over or count > SCAN


def _arguments(walk, attr) -> tuple[list[tuple[str | None, object]], bool]:
    """`(name, expression)` of an attribute's first `SCAN` arguments (`name` is None for a positional one), and whether
    there were more."""
    lst = None
    for i in range(min(attr.child_count, 4)):
        child = attr.child(i)
        if child is not None and child.type == "attribute_argument_list":
            lst = child
            break
    if lst is None:
        return [], False
    out: list[tuple[str | None, object]] = []
    for i in range(min(lst.child_count, SCAN)):
        arg = lst.child(i)
        if arg is None or arg.type != "attribute_argument":
            continue
        name_node = arg.child_by_field_name("name")
        expr = None
        for j in range(min(arg.child_count, 4)):
            child = arg.child(j)
            if child is not None and child.is_named and child.type not in _COMMENTS and child != name_node:
                expr = child
                break
        out.append((walk.text(name_node) if name_node is not None else None, expr))
    return out, lst.child_count > SCAN


def _template(walk, attr):
    """An attribute's template: its first positional argument, or the one named `template`. `_ABSENT` for none, None
    when it is not a literal."""
    args, more = _arguments(walk, attr)
    for name, expr in args:
        if name is None or name == "template":
            return _literal(walk, expr)
    return None if more else _ABSENT


def _accept_verbs(walk, attr, found: Found) -> tuple[list[str], object]:
    """The verbs of an `[AcceptVerbs("GET", ...)]` (at most `PATHS_PER_DECL`; one that is not an HTTP verb is a skip) and
    its `Route = "..."` template (`_ABSENT`, None or text)."""
    args, more = _arguments(walk, attr)
    verbs: list[str] = []
    template = _ABSENT
    over = more
    for name, expr in args:
        if name is None:
            word = _literal(walk, expr)
            word = word.upper() if word is not None else None
            if word is None or word not in ROUTE_METHODS or word == "ANY":
                found.skip("routes")
            elif word not in verbs:
                if len(verbs) >= PATHS_PER_DECL:
                    over = True
                else:
                    verbs.append(word)
        elif name in ("Route", "template"):
            template = _literal(walk, expr)
    if over:
        found.skip("routes")
    return verbs, template


# --- routes ---


def _tokens(raw: str, controller: str, action: str) -> str | None:
    """`raw` with `[controller]` and `[action]` replaced; None when another token, a lone bracket or an empty name is in it."""
    if "[" not in raw and "]" not in raw:
        return raw
    values = {"controller": controller, "action": action}
    bad = False

    def replace(match) -> str:
        nonlocal bad
        value = values.get(match.group(1), "")
        bad = bad or not value
        return value

    out = _TOKEN.sub(replace, raw)
    return None if bad or "[" in out or "]" in out else out


def _class(walk, node, outer: str, found: Found) -> None:
    """The routes of the handlers of one class, when it is a controller."""
    name_node = node.child_by_field_name("name")
    cname = walk.text(name_node) if name_node is not None else ""
    attrs, _, over = _attributes(walk, node, CLASS_ATTRIBUTES, ATTRIBUTES_PER_DECL)
    routes = [attr for name, attr in attrs if name == "Route"]
    if len(routes) > PATHS_PER_DECL:
        over = True
        del routes[PATHS_PER_DECL:]
    controller = cname.endswith("Controller") or any(name == "ApiController" for name, _ in attrs)
    if over:
        found.skip("routes")
    if not controller:
        return
    prefixes: list[str | None] = []
    for attr in routes:
        template = _template(walk, attr)
        if template is not _ABSENT:
            prefixes.append(template)  # a template that is not a literal is None
    short = cname[: -len("Controller")] if cname.endswith("Controller") else cname
    body = node.child_by_field_name("body")
    if body is None:
        return
    qualified = outer + cname
    pending: list = []
    for member in body.named_children:
        if member.type in _COMMENTS:
            pending.append(member)
            continue
        if member.type == "method_declaration":
            _handler(walk, member, qualified, short, prefixes or [""], pending, found)
        pending = []


def _handler(walk, method, qualified: str, short: str, prefixes: list[str | None], pending: list, found: Found) -> None:
    name_node = method.child_by_field_name("name")
    mname = walk.text(name_node) if name_node is not None and name_node.type == "identifier" else ""
    attrs, first, over = _attributes(walk, method, HANDLER_ATTRIBUTES, ATTRIBUTES_PER_DECL)
    if over:
        found.skip("routes")
    if not attrs:
        return
    templated: list[tuple[list[str], str | None]] = []  # a verb attribute with a template of its own
    plain: dict[str, None] = {}  # verbs given with no template
    templates: list[str | None] = []  # the method's own `[Route]` templates
    too_many = False
    for name, attr in attrs:
        if name == "Route":
            template = _template(walk, attr)
            if template is _ABSENT:
                continue
            if len(templates) >= PATHS_PER_DECL:
                too_many = True
                continue
            templates.append(template)
            continue
        if name == "AcceptVerbs":
            verbs, template = _accept_verbs(walk, attr, found)
        else:
            verbs, template = [VERB_ATTRIBUTES[name]], _template(walk, attr)
        if template is _ABSENT:
            plain.update(dict.fromkeys(verbs))
        elif verbs:
            templated.append((verbs, template))
    if too_many:
        found.skip("routes")
    jobs: list[tuple[str, str | None]] = [(verb, template) for verbs, template in templated for verb in verbs]
    if templates:
        jobs += [(verb, template) for verb in (plain or ("ANY",)) for template in templates]
    else:
        jobs += [(verb, "") for verb in plain]
    if not jobs:
        return
    resolved = [_tokens(p, short, mname) if p is not None else None for p in prefixes]
    line = walk.line(first.start_point[0])
    doc = walk.doc(method, pending)
    name = (ident(f"{qualified}.{mname}") or "") if mname else ""
    seen: set[tuple[str, str]] = set()
    for verb, written in jobs:
        body = _tokens(written, short, mname) if written is not None else None
        if body is None:
            found.skip("routes")
            continue
        paths = [join("", body.removeprefix("~"))] if body.startswith(("/", "~/")) else \
            [join(p, body) if p is not None else None for p in resolved]
        for joined in paths:
            template = code_template(joined) if joined is not None else None
            if template is None:
                found.skip("routes")
                continue
            if (verb, template) in seen:
                continue
            if len(seen) >= ROUTES_PER_HANDLER:
                found.skip("routes")  # one skip for the handler, however many routes were left
                return
            seen.add((verb, template))
            found.routes.append(Route("http", verb, template, name, line, text(f"{verb} {joined}", SIGNATURE_MAX), doc))


# --- Refit ---


def _interface(walk, node, found: Found) -> None:
    """A `declared` call for each Refit-attributed method of an interface."""
    body = node.child_by_field_name("body")
    if body is None:
        return
    for member in body.named_children:
        if member.type != "method_declaration":
            continue
        attrs, first, over = _attributes(walk, member, REFIT_ATTRIBUTES, ROUTES_PER_HANDLER)
        if over:
            found.skip("calls")
        seen: set[tuple[str, str]] = set()
        for name, attr in attrs:
            written = _template(walk, attr)
            if written is _ABSENT:  # `[Get]` with no path is no call
                continue
            template = call_template([written]) if written is not None else None
            if template is None:
                found.skip("calls")
                continue
            if (name, template) not in seen:
                seen.add((name, template))
                found.calls.append(Call(REFIT_ATTRIBUTES[name], template, walk.line(first.start_point[0]), "declared"))


# --- calls ---


def _first_arguments(node, limit: int) -> list[tuple[object, object]]:
    """`(argument, expression)` of the first `limit` arguments of an argument list: the expression is what follows a
    `name:`. Only the first `SCAN` child positions are asked for."""
    out: list[tuple[object, object]] = []
    for i in range(min(node.child_count, SCAN)):
        arg = node.child(i)
        if arg is None or arg.type != "argument":
            continue
        name_node = arg.child_by_field_name("name")
        expr = None
        for j in range(min(arg.child_count, 4)):
            child = arg.child(j)
            if child is not None and child.is_named and child.type not in _COMMENTS and child != name_node:
                expr = child
                break
        if expr is not None:
            out.append((name_node, expr))
        if len(out) == limit:
            break
    return out


def _invocation(walk, node, found: Found) -> None:
    func = node.child_by_field_name("function")
    if func is None:
        return
    name_node = None
    if func.type == "member_access_expression":
        name_node = func.child_by_field_name("name")
    elif func.type == "conditional_access_expression":  # `c?.GetAsync(...)`
        for i in range(min(func.child_count, 4)):
            child = func.child(i)
            if child is not None and child.type == "member_binding_expression":
                name_node = child.child_by_field_name("name")
                break
    method = CLIENT_METHODS.get(_simple_name(walk, name_node)) if name_node is not None else None
    if method is None:
        return
    args = node.child_by_field_name("arguments")
    given = _first_arguments(args, 1) if args is not None else []
    if not given:
        return
    label, expr = given[0]
    if label is not None and walk.text(label) not in ("requestUri", "uri"):  # `GetAsync(cancellationToken: ct, ...)`
        return
    _add_call(walk, node, expr, method, found)


def _creation(walk, node, found: Found) -> None:
    """`new HttpRequestMessage(HttpMethod.<Verb>, path)`."""
    if _simple_name(walk, node.child_by_field_name("type")) != "HttpRequestMessage":
        return
    args = node.child_by_field_name("arguments")
    given = _first_arguments(args, 2) if args is not None else []
    if len(given) < 2:
        return
    verb = given[0][1]
    if verb.type != "member_access_expression":
        return
    owner = verb.child_by_field_name("expression")  # `HttpMethod` or a qualified `System.Net.Http.HttpMethod`
    if owner is None:
        return
    if owner.type == "member_access_expression":
        owner_name = _simple_name(walk, owner.child_by_field_name("name"))
    else:
        owner_name = walk.text(owner) if owner.type == "identifier" else ""
    if owner_name != "HttpMethod":
        return
    word = _simple_name(walk, verb.child_by_field_name("name")).upper()
    _add_call(walk, node, given[1][1], word, found)


def _add_call(walk, node, expr, method: str, found: Found) -> None:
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
    found.calls.append(Call(method, template, walk.line(node.start_point[0]), "client"))
