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

A minimal API route is `<recv>.MapGet(path, handler)` (and `MapPost`, `MapPut`, `MapDelete`, `MapPatch`) or `<recv>.
MapMethods(path, new[] {"GET", ...}, handler)` with a literal path; the gate is the method names. Its prefix comes from
`var g = <recv>.MapGroup("/p")` declared in the same method or the top-level statements (a group of a group joins, and
so does a chained `app.MapGroup("/p").MapGet(...)`); a receiver that is no known group has no prefix. A group variable
assigned twice, one over `GROUPS_PER_FILE` groups, or a path that is not a literal is counted (`routes_skipped`). The
route's `handler` is the method group as written, `inline_handler(scope, line)` for a lambda, or "" for anything else.

A call is `<expr>.<Name>(path, ...)` for the `HttpClient` method names, in every file, and `new HttpRequestMessage(
HttpMethod.<Verb>, path)`. A Refit interface (`using Refit;`) gives a `declared` call for each method with `[Get]`,
`[Post]`, `[Put]`, `[Delete]`, `[Patch]`, `[Head]` or `[Options]`, and never a route.

In a file with a `using` of a gRPC namespace (`graph_bind.GRPC_GATES`), a class whose base list has the generated `S.SBase`
gives an `rpc` route `S/M` for each `override` method, and `<client>.M(...)` / `<client>.MAsync(...)` on a name of type
`S.SClient` gives a `grpc` call `S/M` (`_grpc`). A C# namespace is not a proto package, so the path has none.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence

from agentflow.graph_bind import (
    GRPC_ASYNC_SUFFIX,
    GRPC_BASE_SUFFIX,
    GRPC_CLIENT_NOISE,
    GRPC_CLIENT_SUFFIX,
    GRPC_GATES,
)
from agentflow.graph_http import (
    PATHS_PER_DECL,
    ROUTES_PER_HANDLER,
    Found,
    call_template,
    clean_parts,
    code_template,
    imports_any,
    inline_handler,
    join,
    path_shape,
    signature,
    template_parts,
)
from agentflow.graph_model import (
    NAME_MAX,
    ROUTE_METHODS,
    SIGNATURE_MAX,
    SITE_ARGS_MAX,
    WRAPPER_NAME,
    Arg,
    Call,
    CallSite,
    Import,
    Part,
    Route,
    ident,
    rpc_path_ok,
    text,
)
from agentflow.graph_paths_csharp import (
    CLIENT_METHODS,
    SCAN,
    Consts,
    Ctx,
    Scope,
    argument,
    constants,
    enclosing_type,
    invoked_name,
    plus_operands,
    wrappers,
    COMMENTS as _COMMENTS,
    STRINGS as _STRINGS,
    TYPES as _TYPES,
    first_arguments as _first_arguments,
    is_plus as _is_plus,
    simple_name as _simple_name,
    string_parts as _string_parts,
)

REFIT_GATE = ("Refit",)
VERB_ATTRIBUTES = {"HttpGet": "GET", "HttpPost": "POST", "HttpPut": "PUT", "HttpDelete": "DELETE", "HttpPatch": "PATCH",
                   "HttpHead": "HEAD", "HttpOptions": "OPTIONS"}
REFIT_ATTRIBUTES = {"Get": "GET", "Post": "POST", "Put": "PUT", "Delete": "DELETE", "Patch": "PATCH", "Head": "HEAD",
                    "Options": "OPTIONS"}
MINIMAL_METHODS = {"MapGet": "GET", "MapPost": "POST", "MapPut": "PUT", "MapDelete": "DELETE", "MapPatch": "PATCH",
                   "MapMethods": ""}
GROUP_CHAIN = 16  # `MapGroup` links followed in one receiver
GROUPS_PER_FILE = 64  # group variables kept for one file; one more is one skip
CLASS_ATTRIBUTES = frozenset({"ApiController", "Route"})
HANDLER_ATTRIBUTES = frozenset({*VERB_ATTRIBUTES, "AcceptVerbs", "Route"})
ATTRIBUTES_PER_DECL = 2 * ROUTES_PER_HANDLER  # route attributes kept for one declaration; one more is one skip
_METHODS = frozenset(("method_declaration", "constructor_declaration", "local_function_statement"))  # a call's scope
_TOKEN = re.compile(r"\[([^\[\]]*)\]")
_ABSENT = object()  # an attribute with no template argument
GRPC_RECEIVERS = 256  # client variables, fields and parameters kept for one file; one more is one skip
GRPC_MEMBERS = 8192  # members of a type's body read for an `override`


def read(walk, root, imports: Sequence[Import], conventional: Callable[[object, object], bool] | None = None) -> Found:
    """The routes and calls of one C# file, and the counts of what was dropped.

    `walk` is the file's `graph_syntax_csharp.Walk` (its `text`, `line` and `doc`); `root` is the tree's root node.
    `conventional(walk, class_node)` says whether a class is routed by convention (`graph_pages_csharp.conventional`;
    it is passed in because that module imports this one): such a class's methods give a route only for a template of
    their own. Never raises on a tree.

    It also reads the file's constants (`graph_paths_csharp.constants`) and records a call site for a client call with a
    pending path and for an invocation that passes a path or a pending one on (`Found.sites`); an invocation another
    call took as a helper gives none."""
    found = Found()
    refit = imports_any(imports, REFIT_GATE)
    consts = constants(walk, root, found)
    helpers: set[int] = set()  # start bytes of the invocations read as a helper part
    sites: list[tuple[int, CallSite]] = []  # (the invocation's start byte, its site)
    scopes: dict[int, Scope] = {}  # a method's start byte -> what it binds, built on first use
    groups: dict[tuple[str, str], str | None] = {}  # (scope, variable) -> a group's prefix, None when it is not known
    handlers: dict[int, str] = {}  # start byte of an inline handler's lambda -> its scope
    stack: list[tuple[object, str, str, object]] = [(root, "", "", None)]
    while stack:
        node, outer, scope, method = stack.pop()
        kind = node.type
        inner = outer
        if kind == "lambda_expression":
            scope = handlers.pop(node.start_byte, scope)
        if kind == "class_declaration":
            _class(walk, node, outer, found, conventional)
        elif kind == "interface_declaration" and refit:
            _interface(walk, node, found)
        elif kind == "invocation_expression":
            _invocation(walk, node, found, _context(walk, consts, method, outer, scopes, helpers), sites)
            _minimal(walk, node, scope, groups, handlers, found)
        elif kind == "object_creation_expression":
            _creation(walk, node, found, _context(walk, consts, method, outer, scopes, helpers), sites)
        elif kind == "local_declaration_statement":
            _declare_groups(walk, node, scope, groups, found)
        elif kind == "assignment_expression":
            _reassign(walk, node, scope, groups)
        if kind in _TYPES:
            name = node.child_by_field_name("name")
            inner = (outer + (walk.text(name) if name is not None else "") + ".")[: NAME_MAX + 1]
            scope = inner[:-1]
        elif kind == "method_declaration":
            name = node.child_by_field_name("name")
            if name is not None and name.type == "identifier":
                scope = ident(outer + walk.text(name)) or scope
        if kind in _METHODS:
            method = node
        stack.extend((c, inner, scope, method) for c in reversed(node.named_children))
    if imports_any(imports, GRPC_GATES["csharp"]):
        _grpc(walk, root, found)
    found.sites.extend(site for start, site in sites if start not in helpers)
    wrappers(walk, scopes, found)
    return found


def _context(walk, consts: Consts, method, outer: str, scopes: dict[int, Scope], helpers: set[int]) -> Ctx:
    """What a call at this place is read in: the enclosing method's scope (built once), the innermost type's name."""
    scope = None
    if method is not None:
        scope = scopes.get(method.start_byte)
        if scope is None:
            scope = scopes[method.start_byte] = Scope.of(walk, method)
    return Ctx(consts, scope, enclosing_type(outer), helpers)


# --- strings and paths ---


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
    operands = plus_operands(expr)
    if operands is None:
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


def _class(walk, node, outer: str, found: Found, conventional: Callable[[object, object], bool] | None = None) -> None:
    """The routes of the handlers of one class, when it is a controller. A conventional class's methods give a route
    only for a template of their own: the others are its actions (`graph_pages_csharp`)."""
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
    by_convention = conventional is not None and conventional(walk, node)
    pending: list = []
    for member in body.named_children:
        if member.type in _COMMENTS:
            pending.append(member)
            continue
        if member.type == "method_declaration":
            _handler(walk, member, qualified, short, prefixes or [""], pending, found, by_convention)
        pending = []


def _handler(walk, method, qualified: str, short: str, prefixes: list[str | None], pending: list, found: Found,
             by_convention: bool = False) -> None:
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
    elif not by_convention:  # a verb attribute with no template, in a conventional class, is an action and no route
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
            found.routes.append(Route("http", verb, template, name, line, signature(verb, joined), doc))


# --- minimal APIs ---


def _method_name(walk, node) -> str:
    """The name of the method an invocation calls through a member access (`recv.Name(...)`), or ""."""
    func = node.child_by_field_name("function")
    if func is None or func.type != "member_access_expression":
        return ""
    return _simple_name(walk, func.child_by_field_name("name"))


def _prefix_of(walk, expr, scope: str, groups: dict[tuple[str, str], str | None]) -> str | None:
    """The prefix `expr` (a `MapGroup(...)` chain on a group variable or on anything) puts before a route's path: ""
    when it is no group; None when a group on the way is not known (assigned twice, a path that is not a literal, too
    many links, more groups than are kept). The chain is walked down with a loop, never by recursion."""
    literals: list[str | None] = []
    node = expr
    while node is not None and node.type == "invocation_expression" and _method_name(walk, node) == "MapGroup":
        if len(literals) >= GROUP_CHAIN:
            return None
        args = node.child_by_field_name("arguments")
        given = _first_arguments(args, 1) if args is not None else []
        literals.append(_literal(walk, given[0][1]) if given else None)
        node = node.child_by_field_name("function").child_by_field_name("expression")
    base: str | None = ""
    if node is not None and node.type == "identifier":
        key = (scope, walk.text(node))
        if key in groups:
            base = groups[key]
    if base is None or None in literals:
        return None
    for lit in reversed(literals):
        base = join(base, lit)
    return base


def _declare_groups(walk, node, scope: str, groups: dict[tuple[str, str], str | None], found: Found) -> None:
    """Record each `var g = <recv>.MapGroup("/p")` of a local declaration, under `(scope, g)`. A name declared again is
    not known; more than `GROUPS_PER_FILE` groups is a skip each."""
    for i in range(min(node.child_count, 4)):
        decl = node.child(i)
        if decl is None or decl.type != "variable_declaration":
            continue
        for j in range(min(decl.child_count, SCAN)):
            item = decl.child(j)
            if item is None or item.type != "variable_declarator":
                continue
            name = item.child_by_field_name("name")
            value = item.named_children[-1] if item.named_children else None
            if value is not None and value.type == "equals_value_clause" and value.named_children:
                value = value.named_children[-1]
            if name is None or value is None or value.type != "invocation_expression" \
                    or _method_name(walk, value) != "MapGroup":
                continue
            key = (scope, walk.text(name))
            if key in groups:
                groups[key] = None
            elif len(groups) >= GROUPS_PER_FILE:
                found.skip("routes")
            else:
                groups[key] = _prefix_of(walk, value, scope, groups)


def _reassign(walk, node, scope: str, groups: dict[tuple[str, str], str | None]) -> None:
    """`g = ...` of a known group variable makes it unknown."""
    left = node.child_by_field_name("left")
    if left is not None and left.type == "identifier":
        key = (scope, walk.text(left))
        if key in groups:
            groups[key] = None


def _verbs(walk, expr, found: Found) -> list[str]:
    """The verbs of the array `MapMethods` is given (at most `PATHS_PER_DECL`); one that is not a literal HTTP verb, or an
    array that gives none, is a skip."""
    items = None
    if expr is not None and expr.type == "collection_expression":
        items = expr
    elif expr is not None:
        for i in range(min(expr.child_count, SCAN)):
            child = expr.child(i)
            if child is not None and child.type == "initializer_expression":
                items = child
                break
    verbs: list[str] = []
    over = items is None
    for i in range(min(items.child_count, SCAN) if items is not None else 0):
        child = items.child(i)
        if child is None or not child.is_named or child.type in _COMMENTS:
            continue
        word = _literal(walk, child)
        word = word.upper() if word is not None else None
        if word is None or word not in ROUTE_METHODS or word == "ANY":
            over = True
        elif word not in verbs:
            if len(verbs) >= PATHS_PER_DECL:
                over = True
            else:
                verbs.append(word)
    if items is not None and items.child_count > SCAN:
        over = True
    if over:
        found.skip("routes")
    return verbs


def _handler_name(walk, expr, scope: str, handlers: dict[int, str]) -> str:
    """What `handler` is for a minimal API route: the method group as written, the inline lambda's definition, or ""."""
    if expr is None:
        return ""
    if expr.type == "lambda_expression":
        named = inline_handler(scope, walk.line(expr.start_point[0]))
        if named:
            handlers[expr.start_byte] = named
        return named
    if expr.type in ("identifier", "member_access_expression"):
        return ident(walk.text(expr)) or ""
    return ""


def _minimal(walk, node, scope: str, groups: dict[tuple[str, str], str | None], handlers: dict[int, str],
             found: Found) -> None:
    """`<recv>.MapGet(path, handler)` and the other verbs, and `<recv>.MapMethods(path, verbs, handler)`."""
    method = _method_name(walk, node)
    if method not in MINIMAL_METHODS:
        return
    args = node.child_by_field_name("arguments")
    given = _first_arguments(args, 3) if args is not None else []
    if not given or given[0][0] is not None and walk.text(given[0][0]) != "pattern":
        return
    verbs = [MINIMAL_METHODS[method]] if method != "MapMethods" else None
    handler_at = 1
    if verbs is None:
        if len(given) < 2:
            return
        verbs = _verbs(walk, given[1][1], found)
        handler_at = 2
    written = _literal(walk, given[0][1])
    if written is None:
        found.skip("routes")
        return
    receiver = node.child_by_field_name("function").child_by_field_name("expression")
    prefix = _prefix_of(walk, receiver, scope, groups)
    if prefix is None:
        found.skip("routes")
        prefix = ""
    joined = join(prefix, written)
    template = code_template(joined)
    if template is None:
        found.skip("routes")
        return
    handler = _handler_name(walk, given[handler_at][1], scope, handlers) if len(given) > handler_at else ""
    line = walk.line(node.start_point[0])
    for verb in verbs:
        found.routes.append(Route("http", verb, template, "", line, signature(verb, joined), "", handler))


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


def _invocation(walk, node, found: Found, ctx: Ctx, sites: list[tuple[int, CallSite]]) -> None:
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
        _wrapper_site(walk, node, func, ctx, sites)
        return
    args = node.child_by_field_name("arguments")
    given = _first_arguments(args, 1) if args is not None else []
    if not given:
        return
    label, expr = given[0]
    if label is not None and walk.text(label) not in ("requestUri", "uri"):  # `GetAsync(cancellationToken: ct, ...)`
        return
    _add_call(walk, node, expr, method, found, ctx, sites, 0, label is not None)


def _creation(walk, node, found: Found, ctx: Ctx, sites: list[tuple[int, CallSite]]) -> None:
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
    _add_call(walk, node, given[1][1], word, found, ctx, sites, 1, given[1][0] is not None)


def _add_call(walk, node, expr, method: str, found: Found, ctx: Ctx, sites: list[tuple[int, CallSite]], index: int,
              named: bool) -> None:
    """A known client call whose path argument is `expr`, `index`-th. A path that is the enclosing method's parameter (after
    leading holes and references only) is a forwarding call: it records nothing but the method's candidacy as a wrapper
    (`graph_paths_csharp.wrappers`). A K3c path expression with nothing pending is a
    call as K3c read it. One that is pending (a reference, a local or a helper call) is a call site, unless the argument
    is named (no position for a wrapper to match): then it is read as K3c reads it. Any other expression is a call
    only when it is a local bound to a literal; otherwise it is counted `calls_unresolved`."""
    path = argument(walk, expr, ctx)
    if path is not None and path.forwards is not None and not named and ctx.scope is not None \
            and method in ROUTE_METHODS and method != "ANY":
        ctx.scope.forwards.append((path.forwards, method))  # the method passes its parameter on: a wrapper, no call
        return
    if path is not None and path.pending and not named:
        parts = clean_parts(path.parts) if method in ROUTE_METHODS and method != "ANY" else None
        if parts is None:
            found.skip("calls")
        else:
            sites.append((node.start_byte, CallSite("", method, (Arg(index, parts),), walk.line(node.start_point[0]))))
        return
    if _is_path_expression(expr):
        parts = _parts(walk, expr)
        if parts is None or all(p is None for p in parts):  # too many operands or parts, or no literal text: counted
            found.skip("calls")
            return
        _finish(walk, node, parts, method, found)
    elif path is None:
        found.skip("calls")
    elif not path.pending and any(p.kind == "text" for p in path.parts):  # a local bound once to a literal
        _finish(walk, node, [p.text if p.kind == "text" else None for p in path.parts], method, found)
    else:
        found.skipped["calls_unresolved"] = found.skipped.get("calls_unresolved", 0) + 1


def _finish(walk, node, parts: list[str | None], method: str, found: Found) -> None:
    template = call_template(parts)
    if template is None or method not in ROUTE_METHODS or method == "ANY":
        found.skip_call(parts, template)
        return
    found.calls.append(Call(method, template, walk.line(node.start_point[0]), "client"))


def _wrapper_site(walk, node, func, ctx: Ctx, sites: list[tuple[int, CallSite]]) -> None:
    """An invocation that is no known client call, as a call site when it passes a path on: at most `SITE_ARGS_MAX`
    positional arguments, one of them pending or a literal with a path or URL shape. Each argument is kept as its parts
    (an argument that is neither is a hole); nothing else of the call is kept."""
    name = invoked_name(walk, func)
    args = node.child_by_field_name("arguments")
    if not WRAPPER_NAME.fullmatch(name) or args is None or args.child_count > SCAN:
        return
    given = _first_arguments(args, SITE_ARGS_MAX + 1)
    if not given or len(given) > SITE_ARGS_MAX or any(label is not None for label, _ in given):
        return
    out: list[Arg] = []
    kept = False
    for i, (_, expr) in enumerate(given):
        stored = _stored(walk, expr, ctx)
        kept = kept or stored is not None
        out.append(Arg(i, stored if stored is not None else (Part("hole", ""),)))
    if kept:
        sites.append((node.start_byte, CallSite(name, "", tuple(out), walk.line(node.start_point[0]))))


def _stored(walk, expr, ctx: Ctx) -> tuple[Part, ...] | None:
    """A site's argument as parts: its cleaned parts when pending, the template's parts when it is finished and its text
    is `path`- or `url`-shaped; None otherwise."""
    path = argument(walk, expr, ctx)
    if path is None:
        return None
    if path.pending:
        return clean_parts(path.parts)
    raw = _parts(walk, expr) if _is_path_expression(expr) else [p.text if p.kind == "text" else None for p in path.parts]
    if raw is None or not path_shape("".join(p for p in raw if p is not None)):
        return None
    template = call_template(raw)
    return None if template is None else template_parts(template)


# --- gRPC ---


def _pair(walk, node) -> tuple[str, str]:
    """`(qualifier, name)` of a written `A.B` type (the qualifier is its last link, a nullable `?` removed), else `("", "")`."""
    while node is not None and node.type == "nullable_type":
        node = node.child_by_field_name("type") or next(iter(node.named_children), None)
    if node is None or node.type != "qualified_name":
        return "", ""
    name, qualifier = node.child_by_field_name("name"), node.child_by_field_name("qualifier")
    if qualifier is not None and qualifier.type == "qualified_name":
        qualifier = qualifier.child_by_field_name("name")
    if name is None or name.type != "identifier" or qualifier is None or qualifier.type != "identifier":
        return "", ""
    return walk.text(qualifier), walk.text(name)


def _service(walk, node, suffix: str) -> str:
    """`S` of a written `S.S<suffix>` (the generator's name of a service's client or server base), else ""."""
    qualifier, name = _pair(walk, node)
    return qualifier if qualifier and name == qualifier + suffix else ""


def _receiver_name(walk, node) -> str:
    """The name of a variable, a field or `this.field`; "" for any other expression."""
    if node is not None and node.type == "member_access_expression":
        owner = node.child_by_field_name("expression")
        if owner is None or walk.text(owner) != "this":
            return ""
        node = node.child_by_field_name("name")
    return walk.text(node) if node is not None and node.type == "identifier" else ""


def _initializer(node):
    """The expression a declarator, or its `= ...` clause, initializes with, or None."""
    for i in range(min(node.child_count, SCAN)):
        child = node.child(i)
        if child is None or not child.is_named or child.type in ("identifier", "comment"):
            continue
        if child.type == "equals_value_clause":
            return _initializer(child)
        return child
    return None


def _remember(walk, name: str, service: str, receivers: dict[str, str], found: Found) -> None:
    if not name:
        return
    if name not in receivers and len(receivers) >= GRPC_RECEIVERS:
        found.skip("calls")
        return
    receivers[name] = service


def _typed_receivers(walk, node, receivers: dict[str, str], found: Found) -> None:
    """The variables, fields, parameters and properties of type `S.SClient`, and the names `new S.SClient(...)` is kept in."""
    kind = node.type
    if kind == "variable_declaration":
        declared = _service(walk, node.child_by_field_name("type"), GRPC_CLIENT_SUFFIX)
        for i in range(min(node.child_count, SCAN)):
            declarator = node.child(i)
            if declarator is None or declarator.type != "variable_declarator":
                continue
            service = declared
            built = _initializer(declarator)
            if not service and built is not None and built.type == "object_creation_expression":  # `var c = new S.SClient(...)`
                service = _service(walk, built.child_by_field_name("type"), GRPC_CLIENT_SUFFIX)
            name_node = next((c for c in declarator.children[:SCAN] if c.type == "identifier"), None)
            if service and name_node is not None:
                _remember(walk, walk.text(name_node), service, receivers, found)
    elif kind in ("parameter", "property_declaration"):
        service = _service(walk, node.child_by_field_name("type"), GRPC_CLIENT_SUFFIX)
        name_node = node.child_by_field_name("name")
        if service and name_node is not None and name_node.type == "identifier":
            _remember(walk, walk.text(name_node), service, receivers, found)
    elif kind == "assignment_expression":
        right = node.child_by_field_name("right")
        if right is not None and right.type == "object_creation_expression":
            service = _service(walk, right.child_by_field_name("type"), GRPC_CLIENT_SUFFIX)
            if service:
                _remember(walk, _receiver_name(walk, node.child_by_field_name("left")), service, receivers, found)


def _grpc(walk, root, found: Found) -> None:
    """The gRPC facts of a file that imports a gRPC namespace: a server's overrides, then the client calls.

    A server is a class whose base list (the first `SCAN` positions) has `S.SBase`: each `override` method is a route `S/M`.
    A base that names the class itself gives none, and is counted. A client is a variable, field, parameter or property of
    type `S.SClient`, or the name a `new S.SClient(...)` is kept in; `<it>.M(...)` and `<it>.MAsync(...)` are the call `S/M`.
    A receiver is matched by its name in the whole file. A name or a path `ident` or `rpc_path_ok` refuses is counted."""
    receivers: dict[str, str] = {}
    stack: list[tuple[object, str]] = [(root, "")]
    while stack:
        node, outer = stack.pop()
        if node.type in _TYPES:
            name_node = node.child_by_field_name("name")
            outer = (outer + (walk.text(name_node) if name_node is not None else "") + ".")[: NAME_MAX + 1]
            if node.type == "class_declaration":
                _grpc_server(walk, node, outer[:-1], found)
        else:
            _typed_receivers(walk, node, receivers, found)
        stack.extend((c, outer) for c in reversed(node.named_children))
    if not receivers:
        return
    stack = [(root, "")]
    while stack:
        node = stack.pop()[0]
        if node.type == "invocation_expression":
            _grpc_call(walk, node, receivers, found)
        stack.extend((c, "") for c in reversed(node.named_children))


def _grpc_server(walk, node, qualified: str, found: Found) -> None:
    cname = walk.text(node.child_by_field_name("name")) if node.child_by_field_name("name") is not None else ""
    services: list[str] = []
    for i in range(min(node.child_count, SCAN)):
        lst = node.child(i)
        if lst is None or lst.type != "base_list":
            continue
        for j in range(min(lst.child_count, SCAN)):
            base = lst.child(j)
            if base is not None and base.type == "primary_constructor_base_type":
                base = base.child_by_field_name("type")
            if base is None or not base.is_named:
                continue
            qualifier, name = _pair(walk, base)
            if not name.endswith(GRPC_BASE_SUFFIX):
                continue
            if cname in (qualifier, name):  # `class Orders : Orders.OrdersBase`: which `Orders` is meant is no fact
                found.skip("routes")
            elif name == qualifier + GRPC_BASE_SUFFIX and qualifier not in services:
                services.append(qualifier)
        break
    body = node.child_by_field_name("body")
    if not services or body is None:
        return
    seen: set[str] = set()
    for i in range(min(body.named_child_count, GRPC_MEMBERS)):
        member = body.named_child(i)
        if member is None or member.type != "method_declaration":
            continue
        if not any(c.type == "modifier" and walk.text(c) == "override" for c in member.children[:SCAN]):
            continue
        name_node = member.child_by_field_name("name")
        method = walk.text(name_node) if name_node is not None and name_node.type == "identifier" else ""
        if not method or method in seen:
            continue
        seen.add(method)
        handler = ident(f"{qualified}.{method}") or ""
        for service in services:
            path = f"{service}/{method}"
            if not handler or not rpc_path_ok(path):
                found.skip("routes")
                continue
            found.routes.append(Route("rpc", method, path, "", walk.line(member.start_point[0]),
                                      text(f"rpc {path}", SIGNATURE_MAX), "", handler))


def _grpc_call(walk, node, receivers: dict[str, str], found: Found) -> None:
    func = node.child_by_field_name("function")
    if func is None or func.type != "member_access_expression":
        return
    service = receivers.get(_receiver_name(walk, func.child_by_field_name("expression")))
    if service is None:
        return
    method = _simple_name(walk, func.child_by_field_name("name"))
    if method.endswith(GRPC_ASYNC_SUFFIX) and len(method) > len(GRPC_ASYNC_SUFFIX):
        method = method[: -len(GRPC_ASYNC_SUFFIX)]
    if not method or method in GRPC_CLIENT_NOISE["csharp"]:
        return
    path = f"{service}/{method}"
    if not rpc_path_ok(path):
        found.skip("calls")
        return
    found.calls.append(Call(method, path, walk.line(node.start_point[0]), "client", "grpc"))
