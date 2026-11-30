"""TypeScript and JavaScript's HTTP routes (NestJS) and calls (`fetch`, axios, ky, Angular and supertest), from
tree-sitter nodes.

`read` is called by `graph_syntax._Walk.facts` in the worker. It never evaluates, imports or resolves anything: a
path is read only from string literals, template literals and `+` concatenations of at most `OPERANDS_MAX` operands,
and every non-literal operand is a hole. The walk keeps an explicit stack, and every list it reads (a decorator's
paths, an argument list, an options object, the parts of a template, the decorators stacked on a handler) is bounded
before it is iterated, so a hostile file costs a count and not time or a crash. It uses the standard library,
`graph_model` and `graph_http` only.

A decorator makes a route only when its name is bound by an import from `@nestjs/common` (an alias included): the
class's `@Controller("...")` gives the prefix, and the method decorators `Get`, `Post`, `Put`, `Delete`, `Patch`,
`Head` and `Options` (and `All`, which is `ANY`) give the routes of the handler they stand above. A `fetch(...)` call
is read in every file, and `<expr>.get(...)` and the other verbs only when the file imports `axios`, `ky`,
`@angular/common/http` or `supertest`.
"""

from __future__ import annotations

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
from agentflow.graph_model import ROUTE_METHODS, SIGNATURE_MAX, Call, Import, Route, ident, text

NEST_MODULE = "@nestjs/common"
NEST_METHODS = {"Get": "GET", "Post": "POST", "Put": "PUT", "Delete": "DELETE", "Patch": "PATCH", "Head": "HEAD",
                "Options": "OPTIONS", "All": "ANY"}
NEST_NAMES = frozenset({*NEST_METHODS, "Controller"})
CALL_GATE = ("axios", "ky", "@angular/common/http", "supertest")
CALL_VERBS = frozenset({"get", "post", "put", "delete", "patch", "head", "options"})
DECORATORS_PER_HANDLER = 2 * ROUTES_PER_HANDLER  # route decorators kept for one handler; one more is one skip
TEMPLATE_PARTS = 2 * OPERANDS_MAX + 1  # fragments and substitutions of a template literal that is read
SCAN = 64  # child positions read of an array, argument list or options object
_CLASSES = frozenset(("class_declaration", "abstract_class_declaration", "class"))
_COMMENTS = frozenset(("comment", "block_comment"))


def read(walk, root, imports: Sequence[Import]) -> Found:
    """The routes and calls of one TypeScript or JavaScript file, and the counts of what was dropped.

    `walk` is the file's `graph_syntax_base.Base` (its `text`, `line` and `doc_block`); `root` is the tree's root node.
    Never raises on a tree."""
    found = Found()
    nest = {i.alias: i.name for i in imports if i.module == NEST_MODULE and i.alias and i.name in NEST_NAMES}
    calls_on = imports_any(imports, CALL_GATE)
    docs = {d.name: d.doc for d in getattr(walk, "defs", ())}
    stack: list[tuple[object, tuple | None]] = [(root, None)]
    while stack:
        node, export = stack.pop()
        kind = node.type
        if kind == "call_expression":
            _call(walk, node, calls_on, found)
        elif kind in _CLASSES and nest:
            _class(walk, node, export, nest, docs, found)
        children = node.named_children
        if kind == "export_statement":
            decorators = tuple(c for c in children if c.type == "decorator")
            default = any(c.type == "default" for c in node.children)
            stack.extend((c, (decorators, default) if c.type in _CLASSES else None) for c in reversed(children))
        else:
            stack.extend((c, None) for c in reversed(children))
    return found


# --- shared helpers ---


def _items(node, limit: int) -> tuple[list, bool]:
    """Up to `limit` named, non-comment children of `node`, and whether there were more (or more than `SCAN` children).

    Only the first `SCAN` child positions are asked for, so a node with thousands of children costs a constant."""
    out: list = []
    for i in range(min(node.child_count, SCAN)):
        child = node.child(i)
        if child is None or not child.is_named or child.type in _COMMENTS:
            continue
        if len(out) == limit:
            return out, True
        out.append(child)
    return out, node.child_count > SCAN


def _literal(walk, node) -> str | None:
    """The text of a string literal, or of a template literal with no substitution, as written; else None."""
    if node is None:
        return None
    if node.type == "string":
        raw = walk.text(node)
        return raw[1:-1] if len(raw) >= 2 else None
    if node.type == "template_string":
        parts = _template(walk, node)
        return "".join(parts) if parts is not None and None not in parts else None
    return None


def _template(walk, node) -> list[str | None] | None:
    """A template literal as literal text with None for each substitution; None when it has too many parts."""
    if node.child_count > TEMPLATE_PARTS + 2:  # the two backticks and the parts
        return None
    out: list[str | None] = []
    for child in node.children:
        if not child.is_named:
            continue
        out.append(walk.text(child) if child.type in ("string_fragment", "escape_sequence") else None)
    return out


# --- routes ---


def _imported(walk, deco, nest: dict[str, str]) -> str | None:
    """The `@nestjs/common` name a decorator `@Name(...)` calls (an alias resolves to its imported name), else None."""
    call = deco.named_child(0) if deco.named_child_count else None
    if call is None or call.type != "call_expression":
        return None
    func = call.child_by_field_name("function")
    if func is None or func.type != "identifier":
        return None
    return nest.get(walk.text(func))


def _class(walk, node, export, nest: dict[str, str], docs: dict[str, str], found: Found) -> None:
    """The routes of the handlers of one class: `export` is `(decorators, default)` of the `export` statement around it."""
    name_node = node.child_by_field_name("name")
    cname = walk.text(name_node) if name_node is not None else ("default" if export and export[1] else "")
    prefix = ""
    decorators = [c for c in node.children if c.type == "decorator"] + (list(export[0]) if export else [])
    for deco in decorators:
        if _imported(walk, deco, nest) == "Controller":
            call = deco.named_child(0)
            args = call.child_by_field_name("arguments")
            first = _items(args, 1)[0] if args is not None and args.type == "arguments" else []
            prefix = (_literal(walk, first[0]) or "") if first else ""  # a name, array or object gives none
            break
    body = node.child_by_field_name("body")
    if body is None:
        return
    pending: list[tuple[object, str]] = []
    first_deco, before, over, last = None, None, False, None
    for member in body.named_children:
        # TypeScript's grammar puts a method's decorators before it in the body; JavaScript's puts them inside it
        own: list = []
        if member.type == "decorator":
            own = [member]
        elif member.type == "method_definition":
            own = [c for c in member.children if c.type == "decorator"]
        for deco in own:
            if first_deco is None:
                first_deco, before = deco, last
            verb = _imported(walk, deco, nest)
            if verb in NEST_METHODS:
                if len(pending) < DECORATORS_PER_HANDLER:
                    pending.append((deco, verb))
                else:
                    over = True
        if member.type == "decorator" or member.type in _COMMENTS:
            last = member
            continue
        if member.type == "method_definition" and (pending or over):
            _handler(walk, member, cname, pending, first_deco, before, over, docs, prefix, found)
        pending, first_deco, before, over = [], None, None, False
        last = member


def _handler(walk, method, cname: str, pending, first_deco, before, over: bool, docs: dict[str, str], prefix: str,
             found: Found) -> None:
    name_node = method.child_by_field_name("name")
    mname = walk.text(name_node) if name_node is not None and name_node.type == "property_identifier" else ""
    name = ident(f"{cname}.{mname}" if cname else mname) or ""
    line = walk.line(first_deco.start_point[0])
    doc = walk.doc_block(first_deco, prev=before) or docs.get(name, "")
    if over:
        found.skip("routes")
    seen: set[tuple[str, str]] = set()
    for deco, verb in pending:
        method_name = NEST_METHODS[verb]
        for written in _paths(walk, deco, found):
            template = code_template(join(prefix, written)) if written is not None else None
            if template is None:
                found.skip("routes")
                continue
            if (method_name, template) in seen:
                continue
            if len(seen) >= ROUTES_PER_HANDLER:
                found.skip("routes")
                continue
            seen.add((method_name, template))
            found.routes.append(Route("http", method_name, template, name, line,
                                      text(f"{method_name} {join(prefix, written)}", SIGNATURE_MAX), doc))


def _paths(walk, deco, found: Found) -> list[str | None]:
    """The paths a method decorator gives, in order, None for each that is not a literal: none for no argument (the
    prefix alone), one for a string, up to `PATHS_PER_DECL` for an array of strings. Anything past the cap is one skip."""
    args = deco.named_child(0).child_by_field_name("arguments")
    if args is None or args.type != "arguments":
        return [None]
    first, _ = _items(args, 1)
    if not first:
        return [""]
    arg = first[0]
    if arg.type != "array":
        return [_literal(walk, arg)]
    elements, more = _items(arg, PATHS_PER_DECL)
    if more:
        found.skip("routes")
    return [_literal(walk, e) for e in elements] or ([] if more else [None])


# --- calls ---


def _call(walk, node, calls_on: bool, found: Found) -> None:
    func = node.child_by_field_name("function")
    if func is None:
        return
    fetch = False
    method = ""
    if func.type == "identifier":
        if walk.text(func) != "fetch":
            return
        fetch = True
    elif func.type == "member_expression" and calls_on:
        prop = func.child_by_field_name("property")
        verb = walk.text(prop) if prop is not None and prop.type == "property_identifier" else ""
        if verb not in CALL_VERBS:
            return
        method = verb.upper()
    else:
        return
    args = node.child_by_field_name("arguments")
    if args is None or args.type != "arguments":  # a tagged template has its template there
        return
    items, _ = _items(args, 2)
    if not items or not _is_path_expression(items[0]):  # a plain name, member or call is not a path
        return
    parts = _parts(walk, items[0])
    if parts is None or all(p is None for p in parts):  # too many operands or parts, or no literal text: counted
        found.skip("calls")
        return
    if fetch:
        method = _fetch_method(walk, items[1] if len(items) > 1 else None)
    template = call_template(parts)
    if template is None or method not in ROUTE_METHODS:
        found.skip("calls")
        return
    found.calls.append(Call(method, template, walk.line(node.start_point[0]), "client"))


def _fetch_method(walk, init) -> str:
    """`GET` for no options or an object literal with no `method` key; that key's string upper-cased; else `ANY`
    (options that are not an object literal, a `method` that is not a literal string, a spread, or an object with
    more members than are read)."""
    if init is None:
        return "GET"
    if init.type != "object":
        return "ANY"
    method: str | None = None
    for i in range(min(init.child_count, SCAN)):
        child = init.child(i)
        if child is None:
            continue
        if child.type == "spread_element":
            method = "ANY"
        elif child.type == "shorthand_property_identifier" and walk.text(child) == "method":
            method = "ANY"
        elif child.type == "pair":
            key = child.child_by_field_name("key")
            name = None if key is None else (walk.text(key) if key.type == "property_identifier" else _literal(walk, key))
            if name == "method":
                value = _literal(walk, child.child_by_field_name("value"))
                method = value.upper() if value is not None else "ANY"
    if init.child_count > SCAN:
        return "ANY"
    return method or "GET"


def _is_plus(node) -> bool:
    if node.type != "binary_expression":
        return False
    op = node.child_by_field_name("operator")
    return op is not None and op.type == "+"


def _is_path_expression(node) -> bool:
    """Whether `node` is one of the shapes a path is read from: a string, a template literal or a `+` expression."""
    return node.type in ("string", "template_string") or _is_plus(node)


def _parts(walk, expr) -> list[str | None] | None:
    """`expr` as literal text with None for each hole; None for a concatenation of more than `OPERANDS_MAX` operands
    or a template of too many parts."""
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


def _operand(walk, node) -> list[str | None] | None:
    if node.type == "string":
        return [_literal(walk, node)]
    if node.type == "template_string":
        return _template(walk, node)
    return [None]
