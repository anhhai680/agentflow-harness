"""The C# reader's constants, path arguments and the scope a call is read in (issue 145, spec sections 1 and 2).

`constants` finds the `const string` and `static readonly string` fields of a file that hold a path or a URL; `argument`
reads one argument of a call as a `Path`: its parts (literal text, holes, references to constants, a helper call) and
whether it is *pending*, that is, holds a reference or a helper the worker cannot finish because the constant may sit in
another file. `Scope` is what a method's body binds: its parameters, and the locals bound once and never assigned.

It never evaluates, imports or resolves anything, keeps an explicit stack (no recursion over a tree), reads at most
`SCAN` positions of an argument list, and counts the nodes it reads of a body. It also holds the text readers
`graph_http_csharp` shares (strings, `+` operands, argument lists), because that module imports this one. The worker
process imports this module, so it uses the standard library, `graph_http` and `graph_model` only.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from agentflow.graph_http import (
    OPERANDS_MAX,
    Found,
    const_value,
)
from agentflow.graph_model import (
    ARG_PARTS_MAX,
    CHAIN_MAX,
    CONST_NAME,
    NAME_MAX,
    SITE_ARGS_MAX,
    WRAPPER_NAME,
    Const,
    Part,
    Wrapper,
)

SCAN = 64  # child positions read of an attribute list, an argument list or a node's own attribute lists
TEMPLATE_PARTS = 2 * OPERANDS_MAX + 1  # fragments and holes of a string that is read
BODY_NODES = 20000  # nodes read of one method body for its locals; a larger body has none
CLIENT_METHODS = {
    "GetAsync": "GET", "GetStringAsync": "GET", "GetStreamAsync": "GET", "GetByteArrayAsync": "GET",
    "GetFromJsonAsync": "GET", "PostAsync": "POST", "PostAsJsonAsync": "POST", "PutAsync": "PUT",
    "PutAsJsonAsync": "PUT", "PatchAsync": "PATCH", "PatchAsJsonAsync": "PATCH", "DeleteAsync": "DELETE",
    "DeleteFromJsonAsync": "DELETE"}
TYPES = frozenset(("class_declaration", "struct_declaration", "interface_declaration", "record_declaration",
                   "record_struct_declaration"))
COMMENTS = frozenset(("comment",))
STRINGS = frozenset(("string_literal", "verbatim_string_literal", "raw_string_literal", "interpolated_string_expression"))
_NAMESPACES = frozenset(("namespace_declaration", "file_scoped_namespace_declaration", "declaration_list"))
_METHODS = frozenset(("method_declaration", "constructor_declaration", "local_function_statement"))
_BINDERS = frozenset(("single_variable_designation", "declaration_expression", "catch_declaration"))
_INTERPOLATION_NOISE = frozenset(("interpolation_brace", "interpolation_format_clause", "interpolation_alignment_clause"))
_HOLE = Part("hole", "")


# --- text readers shared with graph_http_csharp ---


def string_parts(walk, node) -> list[str | None] | None:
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


def is_plus(node) -> bool:
    if node.type != "binary_expression":
        return False
    op = node.child_by_field_name("operator")
    return op is not None and op.type == "+"


def plus_operands(expr) -> list | None:
    """The operands of a `+` expression in order (`expr` itself when it is none); None for more than `OPERANDS_MAX`.
    A tree of n operands has n - 1 `+` nodes, so the walk stops at the `OPERANDS_MAX`-th one: it never follows the whole
    left spine of a long chain."""
    if not is_plus(expr):
        return [expr]
    operands: list = []
    stack = [expr]
    pluses = 0
    while stack:
        node = stack.pop()
        if is_plus(node):
            pluses += 1
            if pluses >= OPERANDS_MAX:
                return None
            for side in ("right", "left"):  # left is popped first
                child = node.child_by_field_name(side)
                if child is not None:
                    stack.append(child)
            continue
        operands.append(node)
    return operands


def simple_name(walk, node) -> str:
    """The identifier of an `identifier`, a `generic_name` (its head) or a `qualified_name` (its last name)."""
    if node is not None and node.type == "qualified_name":
        node = node.child_by_field_name("name")
    if node is not None and node.type == "generic_name":
        node = next((node.child(i) for i in range(min(node.child_count, 2)) if node.child(i).type == "identifier"), None)
    if node is None or node.type != "identifier":
        return ""
    return walk.text(node)


def first_arguments(node, limit: int) -> list[tuple[object, object]]:
    """`(name, expression)` of the first `limit` arguments of an argument list: `name` is the node of a `name:` label,
    or None, and the expression is what follows it. Only the first `SCAN` child positions are asked for."""
    out: list[tuple[object, object]] = []
    for i in range(min(node.child_count, SCAN)):
        arg = node.child(i)
        if arg is None or arg.type != "argument":
            continue
        name_node = arg.child_by_field_name("name")
        expr = None
        for j in range(min(arg.child_count, 4)):
            child = arg.child(j)
            if child is not None and child.is_named and child.type not in COMMENTS and child != name_node:
                expr = child
                break
        if expr is not None:
            out.append((name_node, expr))
        if len(out) == limit:
            break
    return out


def _literal_text(walk, expr) -> str | None:
    """The text of a string or of a `+` of at most `OPERANDS_MAX` strings; None when any operand is no string or has a hole."""
    operands = plus_operands(expr)
    if operands is None:
        return None
    out: list[str] = []
    for operand in operands:
        if operand.type not in STRINGS:
            return None
        parts = string_parts(walk, operand)
        if parts is None or None in parts:
            return None
        out.extend(p for p in parts if p is not None)
    return "".join(out)


# --- constants ---


class Consts:
    """The constant fields a file declares, by type: what `qualify` answers for a bare name."""

    def __init__(self) -> None:
        self._declared: set[tuple[str, str]] = set()

    def add(self, type_name: str, name: str) -> None:
        self._declared.add((type_name, name))

    def qualify(self, type_name: str, name: str) -> str | None:
        """`<type_name>.<name>` when this file declares a constant field `name` in `type_name` (kept or not), else None."""
        return f"{type_name}.{name}" if (type_name, name) in self._declared else None


def constants(walk, root, found: Found) -> Consts:
    """The constants of a file, appended to `found.consts` (a name defined twice and the caps are `Found.notes`'s):
    a `const` field, or a `static readonly` one, of type `string` whose initializer is a literal and a path or a URL.
    One pass over the namespaces and type bodies; method bodies are not read. Never raises on a tree."""
    consts = Consts()
    stack: list[tuple[object, str | None]] = [(root, None)]
    while stack:
        node, type_name = stack.pop()
        for child in node.named_children:
            kind = child.type
            if kind in TYPES:
                name = child.child_by_field_name("name")
                body = child.child_by_field_name("body")
                if name is not None and body is not None:
                    stack.append((body, walk.text(name)))
            elif kind in _NAMESPACES:
                stack.append((child, type_name))
            elif kind == "field_declaration" and type_name:
                _field(walk, child, type_name, found, consts)
    return consts


def _field(walk, node, type_name: str, found: Found, consts: Consts) -> None:
    modifiers = {walk.text(c) for c in node.children[:SCAN] if c.type == "modifier"}
    if "const" not in modifiers and not {"static", "readonly"} <= modifiers:
        return
    decl = next((c for c in node.children[:SCAN] if c.type == "variable_declaration"), None)
    kind = decl.child_by_field_name("type") if decl is not None else None
    if decl is None or kind is None or walk.text(kind) not in ("string", "String"):
        return
    for declarator in decl.children:
        if declarator.type != "variable_declarator":
            continue
        name = declarator.child_by_field_name("name")
        value = declarator.named_children[-1] if len(declarator.named_children) > 1 else None
        if value is not None and value.type == "equals_value_clause" and value.named_children:
            value = value.named_children[-1]
        if name is None or value is None:
            continue
        literal = _literal_text(walk, value)
        if literal is None:
            continue
        consts.add(type_name, walk.text(name))
        qualified = f"{type_name}.{walk.text(name)}"
        kept = const_value(literal)
        if kept is not None and CONST_NAME.fullmatch(qualified):
            found.consts.append(Const(qualified, kept[1], kept[0], walk.line(declarator.start_point[0])))


# --- what a method binds ---


@dataclass(frozen=True)
class Param:
    index: int
    optional: bool  # it has a default value
    variadic: bool  # `params`
    receiver: bool  # an extension method's `this`


@dataclass(frozen=True)
class Scope:
    """What a method's parameters and locals are. A `local` is declared once as `var x = ...;` or `string x = ...;` and is
    never the left side of an assignment, `++`/`--`, or an `out`/`ref` argument; it maps to its initializer node."""

    params: dict[str, Param]
    locals: dict[str, object]
    read: dict[str, Path | None] = field(default_factory=dict)  # a local's initializer, read once
    method: object = None  # the method's node
    forwards: list[tuple[int, str]] = field(default_factory=list)  # (parameter index, verb) of each client call that passes a parameter on

    @classmethod
    def of(cls, walk, method) -> Scope:
        params = _params(walk, method.child_by_field_name("parameters"))
        body = method.child_by_field_name("body")
        found = _locals(walk, body) if body is not None else {}
        return cls(params, {k: v for k, v in found.items() if k not in params}, method=method)


def _params(walk, plist) -> dict[str, Param]:
    out: dict[str, Param] = {}
    if plist is None:
        return out
    index = 0
    after_params = False
    for i in range(min(plist.child_count, SCAN)):
        child = plist.child(i)
        if child is None:
            continue
        kind = child.type
        if kind == "params":  # the grammar leaves a `params` parameter's pieces in the list itself
            after_params = True
        elif kind == "identifier" and after_params and plist.field_name_for_child(i) == "name":
            out.setdefault(walk.text(child), Param(index, False, True, False))
            index += 1
            after_params = False
        elif kind == "parameter_array":
            name = child.child_by_field_name("name")
            if name is not None:
                out.setdefault(walk.text(name), Param(index, False, True, False))
            index += 1
        elif kind == "parameter":
            name = child.child_by_field_name("name")
            if name is not None:
                heads = [c for c in child.children[:SCAN] if c.type == "modifier"]
                receiver = index == 0 and any(walk.text(c) == "this" for c in heads)
                optional = any(c.type == "=" for c in child.children[:SCAN])
                out.setdefault(walk.text(name), Param(index, optional, False, receiver))
            index += 1
    return out


def _locals(walk, body) -> dict[str, object]:
    """The locals of a body that are declared once and never changed, with their initializers. A nested local function is
    its own scope and is not read; a body of more than `BODY_NODES` nodes has no locals."""
    initial: dict[str, object] = {}
    spoiled: set[str] = set()
    visited = 0
    stack = [body]
    while stack:
        node = stack.pop()
        visited += 1
        if visited > BODY_NODES:
            return {}
        kind = node.type
        if kind == "local_function_statement":
            continue
        if kind == "variable_declaration":
            _declare(walk, node, initial, spoiled)
        elif kind == "assignment_expression":
            _spoil(walk, node.child_by_field_name("left"), spoiled)
        elif kind in ("postfix_unary_expression", "prefix_unary_expression"):
            if any(c.type in ("++", "--") for c in node.children[:4]):
                for c in node.named_children[:2]:
                    _spoil(walk, c, spoiled)
        elif kind == "argument":
            if any(c.type in ("ref", "out") for c in node.children[:4]):
                for c in node.named_children[:2]:
                    _spoil(walk, c, spoiled)
        elif kind == "foreach_statement":
            _spoil(walk, node.child_by_field_name("left"), spoiled)
        elif kind in ("parameter", "declaration_pattern", "recursive_pattern"):
            _spoil(walk, node.child_by_field_name("name"), spoiled)
        elif kind == "lambda_expression":
            _spoil(walk, node.child_by_field_name("parameters"), spoiled)
        elif kind in _BINDERS:
            for c in node.named_children[:4]:
                _spoil(walk, c, spoiled)
        stack.extend(node.named_children)
    return {k: v for k, v in initial.items() if k not in spoiled}


def _spoil(walk, node, spoiled: set[str]) -> None:
    if node is not None and node.type in ("identifier", "implicit_parameter"):  # a lambda's `u =>` is an implicit parameter
        spoiled.add(walk.text(node))


def _declare(walk, node, initial: dict[str, object], spoiled: set[str]) -> None:
    kind = node.child_by_field_name("type")
    simple = kind is not None and (kind.type == "implicit_type" or walk.text(kind) == "string")
    for declarator in node.named_children:
        if declarator.type != "variable_declarator":
            continue
        name_node = declarator.child_by_field_name("name")
        if name_node is None:
            continue
        name = walk.text(name_node)
        value = declarator.named_children[-1] if len(declarator.named_children) > 1 else None
        if value is not None and value.type == "equals_value_clause" and value.named_children:
            value = value.named_children[-1]
        if name in initial or name in spoiled or not simple or value is None:
            spoiled.add(name)
        else:
            initial[name] = value


# --- path arguments ---


@dataclass(frozen=True)
class Ctx:
    consts: Consts
    scope: Scope | None  # None outside a method
    type_name: str  # the innermost enclosing type's name, "" outside one
    helpers: set[int]  # the start bytes of the helper invocations read so far


@dataclass(frozen=True)
class Path:
    parts: tuple[Part, ...]
    pending: bool  # a `ref` or `helper` part remains
    forwards: int | None  # the index of the parameter this path is, after leading holes and references only


def argument(walk, expr, ctx: Ctx) -> Path | None:
    """`expr`, a call's path argument, as a `Path`; None when it is unreadable (more than `OPERANDS_MAX` operands or
    `ARG_PARTS_MAX` parts). A string, an interpolation and a `+` keep their text; a name or member chain of at most
    `CHAIN_MAX` identifiers is a `ref` part (a parameter, a local, or any other operand is a hole); a call that is no
    known client, with at most `SITE_ARGS_MAX` literal or name arguments, is a `helper` part."""
    return _argument(walk, expr, ctx, True)


def _argument(walk, expr, ctx: Ctx, locals_on: bool) -> Path | None:
    if expr is None:
        return None
    if expr.type == "invocation_expression":
        return _helper(walk, expr, ctx)
    operands = plus_operands(expr)
    if operands is None:
        return None
    parts: list[Part] = []
    forwards: int | None = None
    for operand in operands:
        got = _operand(walk, operand, ctx, locals_on)
        if got is None:
            return None
        piece, forwards = got
        parts.extend(piece)
        if len(parts) > ARG_PARTS_MAX:
            return None
    if forwards is not None and any(p.kind not in ("hole", "ref") for p in parts[:-1]):
        forwards = None
    return Path(tuple(parts), any(p.kind in ("ref", "helper") for p in parts), forwards)


def _operand(walk, node, ctx: Ctx, locals_on: bool) -> tuple[list[Part], int | None] | None:
    """One operand as parts, and the parameter index when it is a bare parameter. None when unreadable."""
    kind = node.type
    if kind == "interpolated_string_expression":
        return _interpolated(walk, node, ctx)
    if kind in STRINGS:
        raw = string_parts(walk, node)
        return None if raw is None else ([_HOLE if p is None else Part("text", p) for p in raw if p is None or p], None)
    return _reference(walk, node, ctx, locals_on)


def _interpolated(walk, node, ctx: Ctx) -> tuple[list[Part], int | None] | None:
    """An interpolated string as parts, and the parameter index when its last piece is an interpolation of a bare parameter."""
    if node.child_count > TEMPLATE_PARTS + 4:
        return None
    out: list[Part] = []
    forwards: int | None = None
    for i in range(node.child_count):
        child = node.child(i)
        if child is None:
            continue
        kind = child.type
        if kind == "string_content":
            raw = walk.text(child)
            if "{{" in raw or "}}" in raw:
                out.append(_HOLE)
                forwards = None
            elif raw:
                out.append(Part("text", raw))
                forwards = None
        elif kind == "escape_sequence":
            out.append(_HOLE)
            forwards = None
        elif kind == "interpolation":
            inner = next((c for c in child.children[:6] if c.is_named and c.type not in _INTERPOLATION_NOISE), None)
            got = _reference(walk, inner, ctx, False) if inner is not None else None
            out.extend(got[0] if got is not None else [_HOLE])
            forwards = got[1] if got is not None else None
    return out, forwards


def _chain(walk, node) -> list[str] | None:
    """The identifiers of `A`, `A.B` ... of at most `CHAIN_MAX`; None for anything else (`this.X`, a call, an index)."""
    ids: list[str] = []
    while node is not None:
        if node.type == "identifier":
            ids.append(walk.text(node))
            break
        if node.type != "member_access_expression" or len(ids) >= CHAIN_MAX:
            return None
        name = node.child_by_field_name("name")
        if name is None or name.type != "identifier":
            return None
        ids.append(walk.text(name))
        node = node.child_by_field_name("expression")
    else:
        return None
    ids.reverse()
    return ids if len(ids) <= CHAIN_MAX else None


def _reference(walk, node, ctx: Ctx, locals_on: bool) -> tuple[list[Part], int | None] | None:
    ids = _chain(walk, node)
    if ids is None:
        return [_HOLE], None
    scope = ctx.scope
    first = ids[0]
    if len(ids) == 1:
        if scope is not None and first in scope.params:
            return [_HOLE], scope.params[first].index
        if scope is not None and first in scope.locals:
            if not locals_on:
                return [_HOLE], None  # a local of a local is a hole
            if first not in scope.read:  # once per local, not once per use
                scope.read[first] = _argument(walk, scope.locals[first], ctx, False)
            inner = scope.read[first]
            return None if inner is None else (list(inner.parts), inner.forwards)
        name = ctx.consts.qualify(ctx.type_name, first)
    else:
        if scope is not None and (first in scope.params or first in scope.locals):
            return [_HOLE], None
        name = ".".join(ids[-2:])
    if name is None or not CONST_NAME.fullmatch(name):
        return [_HOLE], None
    return [Part("ref", name)], None


def _helper(walk, node, ctx: Ctx) -> Path:
    """A call as a path argument: a `helper` part naming the constants among its arguments, or a hole (no template) when it
    is no helper (a known client, more than `SITE_ARGS_MAX` arguments, an argument that is no literal and no name)."""
    func = node.child_by_field_name("function")
    args = node.child_by_field_name("arguments")
    if func is None or args is None or args.child_count > SCAN or invoked_name(walk, func) in CLIENT_METHODS:
        return Path((_HOLE,), False, None)
    given = first_arguments(args, SITE_ARGS_MAX + 1)
    if len(given) > SITE_ARGS_MAX:
        return Path((_HOLE,), False, None)
    names: list[str] = []
    for _, expr in given:
        if expr.type.endswith("_literal"):
            continue
        ids = _chain(walk, expr)
        if ids is None:
            return Path((_HOLE,), False, None)
        name = _lookup(ctx, ids)
        if name is not None:
            names.append(name)
    ctx.helpers.add(node.start_byte)
    if not names:
        return Path((_HOLE,), False, None)
    return Path((Part("helper", ",".join(names)),), True, None)


def _lookup(ctx: Ctx, ids: list[str]) -> str | None:
    """The constant name a helper's name argument stands for; None for a parameter, a local or a name no constant has."""
    scope = ctx.scope
    if scope is not None and (ids[0] in scope.params or ids[0] in scope.locals):
        return None
    name = ctx.consts.qualify(ctx.type_name, ids[0]) if len(ids) == 1 else ".".join(ids[-2:])
    return name if name is not None and CONST_NAME.fullmatch(name) else None


def invoked_name(walk, func) -> str:
    """The last identifier of what an invocation calls: `F`, `a.F`, `a.F<T>` and `a?.F`."""
    if func.type == "member_access_expression":
        return simple_name(walk, func.child_by_field_name("name"))
    if func.type == "conditional_access_expression":
        for i in range(min(func.child_count, 4)):
            child = func.child(i)
            if child is not None and child.type == "member_binding_expression":
                return simple_name(walk, child.child_by_field_name("name"))
        return ""
    return simple_name(walk, func)


def wrappers(walk, scopes, found: Found) -> None:
    """Append to `found.wrappers` a `Wrapper` for each method of `scopes` (their start byte -> `Scope`) that passes one of its
    parameters on as a known client call's path. The forwarding calls themselves record no call, site or count.

    Not a wrapper: a constructor, a method with a `params` or a `this` parameter, one whose forwarding calls disagree on the
    parameter or the verb, one whose path parameter has a default, one with more than `SITE_ARGS_MAX` parameters, or one
    whose name is no `WRAPPER_NAME`. `min_args` is the parameters with no default, `max_args` all of them."""
    for scope in scopes.values():
        method = scope.method
        if not scope.forwards or method is None or method.type not in ("method_declaration", "local_function_statement"):
            continue
        name_node = method.child_by_field_name("name")
        name = walk.text(name_node) if name_node is not None and name_node.type == "identifier" else ""
        params = list(scope.params.values())
        total = 1 + max((p.index for p in params), default=-1)
        chosen = set(scope.forwards)
        if len(chosen) != 1 or not WRAPPER_NAME.fullmatch(name) or total > SITE_ARGS_MAX:
            continue
        index, verb = next(iter(chosen))
        if any(p.variadic or p.receiver for p in params) or any(p.index == index and p.optional for p in params):
            continue
        found.wrappers.append(Wrapper(name, index, sum(1 for p in params if not p.optional), total, verb,
                                      walk.line(method.start_point[0])))


def enclosing_type(outer: str) -> str:
    """The innermost type name of the walk's dotted `outer` (`A.B.` is `B`)."""
    return outer.rstrip(".").rsplit(".", 1)[-1][:NAME_MAX]
