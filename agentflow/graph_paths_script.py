"""The TypeScript and JavaScript reader's constants, path arguments and the scope a call is read in (issue 145, spec
sections 1 and 2).

`constants` finds the module-level `const X = <literal>`, the members of a module-level `const X = { ... }` object literal
(down to `MEMBER_DEPTH` levels) and a class's `static readonly X = <literal>` that hold a path or a URL; `argument` reads
one argument of a call as a `Path`: its parts (literal text, holes, references to constants, a helper call) and whether it
is *pending*, that is, holds a reference or a helper the worker cannot finish because the constant may sit in another
file. `Scope` is what a function binds: its parameters, and the `const` locals bound once.

It never evaluates, imports or resolves anything, keeps an explicit stack (no recursion over a tree), reads at most `SCAN`
positions of an argument list, an object or a parameter list, and counts the nodes it reads of a body. The worker process
imports this module, so it uses the standard library, `graph_http` and `graph_model` only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from agentflow.graph_http import (
    OPERANDS_MAX,
    Found,
    const_value,
)
from agentflow.graph_model import (
    ARG_PARTS_MAX,
    CHAIN_MAX,
    CONST_MEMBERS,
    CONST_NAME,
    ROUTE_METHODS,
    SITE_ARGS_MAX,
    WRAPPER_NAME,
    Const,
    Part,
    Wrapper,
)

SCAN = 64  # child positions read of an argument list or a parameter list
MEMBER_DEPTH = 3  # member levels of an object literal read below its constant: `X.a.b.c`
BODY_NODES = 20000  # nodes read of one function body for its locals; a larger body has none
TEMPLATE_PARTS = 2 * OPERANDS_MAX + 1  # fragments and substitutions of a template literal that is read
CALL_VERBS = frozenset({"get", "post", "put", "delete", "patch", "head", "options"})  # a client's methods
FUNCTIONS = frozenset(("function_declaration", "generator_function_declaration", "method_definition", "arrow_function",
                       "function_expression", "function", "generator_function"))
CLASSES = frozenset(("class_declaration", "abstract_class_declaration", "class"))
COMMENTS = frozenset(("comment", "block_comment"))
_UNWRAP = frozenset(("parenthesized_expression", "as_expression", "satisfies_expression", "non_null_expression",
                     "await_expression"))
_UNWRAP_DEPTH = 8
_LITERALS = frozenset(("string", "number", "true", "false", "null", "regex"))
_KEY = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
_HOLE = Part("hole", "")


# --- text readers shared with graph_http_script ---


def unwrap(node, await_too: bool = True):
    """`node` without the wrappers that do not change what it is (`as T`, `!`, parentheses, `satisfies`, `await`)."""
    for _ in range(_UNWRAP_DEPTH):
        if node is None or node.type not in _UNWRAP or (node.type == "await_expression" and not await_too):
            break
        node = node.named_child(0) if node.named_child_count else None
    return node


def string_parts(walk, node) -> list[str | None] | None:
    """A string or a template literal as literal text, with None for each substitution and escape; None for a template
    with too many parts."""
    if node.type == "string":
        raw = walk.text(node)
        return [raw[1:-1]] if len(raw) >= 2 else None
    if node.child_count > TEMPLATE_PARTS + 2:  # the two backticks and the parts
        return None
    out: list[str | None] = []
    for child in node.children:
        if child.is_named:
            out.append(walk.text(child) if child.type == "string_fragment" else None)
    return out


def is_plus(node) -> bool:
    if node.type != "binary_expression":
        return False
    op = node.child_by_field_name("operator")
    return op is not None and op.type == "+"


def plus_operands(expr) -> list | None:
    """The operands of a `+` expression in order (`expr` itself when it is none); None for more than `OPERANDS_MAX`. A tree
    of n operands has n - 1 `+` nodes, so the walk stops at the `OPERANDS_MAX`-th one: it never follows the whole left
    spine of a long chain."""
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


def first_arguments(node, limit: int) -> list:
    """The first `limit` named, non-comment children of an `arguments` node (a spread element is one). Only the first `SCAN`
    child positions are asked for."""
    out: list = []
    for i in range(min(node.child_count, SCAN)):
        child = node.child(i)
        if child is None or not child.is_named or child.type in COMMENTS:
            continue
        out.append(child)
        if len(out) == limit:
            break
    return out


def invoked_name(walk, func) -> str:
    """The last identifier of what a call invokes: `f`, `a.f`, `this.a.f`; "" for any other callee."""
    if func is None:
        return ""
    if func.type == "identifier":
        return walk.text(func)
    if func.type == "member_expression":
        prop = func.child_by_field_name("property")
        if prop is not None and prop.type == "property_identifier":
            return walk.text(prop)
    return ""


def _literal_text(walk, expr) -> str | None:
    """The text of a string, of a template literal with no substitution, or of a `+` of at most `OPERANDS_MAX` of these;
    None when any operand is neither."""
    operands = plus_operands(unwrap(expr, False))
    if operands is None:
        return None
    out: list[str] = []
    for operand in operands:
        operand = unwrap(operand, False)
        if operand is None or operand.type not in ("string", "template_string"):
            return None
        parts = string_parts(walk, operand)
        if parts is None or None in parts:
            return None
        out.extend(p for p in parts if p is not None)
    return "".join(out)


# --- constants ---


class Consts:
    """The top-level constants a file declares: what `names` answers for a bare name."""

    def __init__(self) -> None:
        self.names: set[str] = set()


def constants(walk, root, found: Found) -> Consts:
    """The constants of a file, appended to `found.consts` (a name defined twice and the caps are `Found.notes`'s):
    a top-level `const X = <literal>`, the literal members of a top-level `const X = { ... }` (`X.a`, `X.a.b`, `X.a.b.c`) and
    a class's `static readonly X = <literal>` (`Class.X`), each when the value is a path or a URL. At most `CONST_MEMBERS`
    object members are read; each member past that adds to `found.skipped["consts_cut"]`. Never raises on a tree."""
    consts = Consts()
    budget = [CONST_MEMBERS]
    for stmt in root.named_children:
        node = stmt
        if node.type == "export_statement":
            node = node.child_by_field_name("declaration")
            if node is None:
                continue
        if node.type == "lexical_declaration" and any(c.type == "const" for c in node.children[:2]):
            for declarator in node.named_children:
                if declarator.type == "variable_declarator":
                    _declarator(walk, declarator, found, consts, budget)
        elif node.type in CLASSES:
            _statics(walk, node, found)
    return consts


def _add(walk, node, name: str, literal: str, found: Found) -> None:
    kept = const_value(literal)
    if kept is not None and CONST_NAME.fullmatch(name):
        found.consts.append(Const(name, kept[1], kept[0], walk.line(node.start_point[0])))


def _declarator(walk, node, found: Found, consts: Consts, budget: list[int]) -> None:
    name_node = node.child_by_field_name("name")
    value = unwrap(node.child_by_field_name("value"), False)
    if name_node is None or name_node.type != "identifier" or value is None:
        return
    name = walk.text(name_node)
    if value.type == "object":
        _members(walk, value, name, found, budget)
        return
    literal = _literal_text(walk, value)
    if literal is None:
        return
    consts.names.add(name)
    _add(walk, node, name, literal, found)


def _members(walk, obj, name: str, found: Found, budget: list[int]) -> None:
    """The members of the object literal `obj` (the value of constant `name`) down to `MEMBER_DEPTH` levels, on an explicit
    stack: the members of one object in order, a nested object after the members above it."""
    stack = [(obj, name, 1)]
    while stack:
        node, prefix, level = stack.pop()
        nested: list[tuple[object, str, int]] = []
        pairs = [c for c in node.named_children if c.type == "pair"]
        if budget[0] < len(pairs):  # the pairs past the budget are counted and not read
            found.skipped["consts_cut"] = found.skipped.get("consts_cut", 0) + len(pairs) - budget[0]
            pairs = pairs[:max(budget[0], 0)]
        budget[0] -= len(pairs)
        for pair in pairs:
            key = pair.child_by_field_name("key")
            value = unwrap(pair.child_by_field_name("value"), False)
            if key is None or value is None:
                continue
            if key.type == "property_identifier":
                member = walk.text(key)
            elif key.type == "string":
                member = (_literal_text(walk, key) or "")
                if not _KEY.fullmatch(member):
                    continue
            else:  # a computed key, a number
                continue
            qualified = f"{prefix}.{member}"
            if value.type == "object":
                if level < MEMBER_DEPTH:
                    nested.append((value, qualified, level + 1))
                continue
            literal = _literal_text(walk, value)
            if literal is not None:
                _add(walk, pair, qualified, literal, found)
        stack.extend(reversed(nested))


def _statics(walk, cls, found: Found) -> None:
    name_node = cls.child_by_field_name("name")
    body = cls.child_by_field_name("body")
    if name_node is None or body is None:
        return
    class_name = walk.text(name_node)
    for member in body.named_children:
        if member.type != "public_field_definition":
            continue
        kinds = {c.type for c in member.children[:SCAN]}
        if "static" not in kinds or "readonly" not in kinds:
            continue
        field_name = member.child_by_field_name("name")
        value = member.child_by_field_name("value")
        if field_name is None or field_name.type != "property_identifier" or value is None:
            continue
        literal = _literal_text(walk, value)
        if literal is not None:
            _add(walk, member, f"{class_name}.{walk.text(field_name)}", literal, found)


# --- what a function binds ---


@dataclass(frozen=True)
class Param:
    index: int
    optional: bool  # `?` or a default value
    variadic: bool  # a rest parameter


@dataclass(frozen=True)
class Scope:
    """What a function's parameters and locals are. A `local` is a `const x = ...` of the body that is declared once; it maps
    to its initializer node. `hidden` holds the other names the function declares (a destructured parameter, a `let`, a
    name declared twice): they are holes, and no constant of the file."""

    params: dict[str, Param]
    locals: dict[str, object]
    hidden: frozenset[str] = frozenset()
    read: dict[str, Path | None] = field(default_factory=dict)  # a local's initializer, read once
    method: object = None  # the function's node
    forwards: list[tuple[int, str]] = field(default_factory=list)  # (parameter index, verb) of each client call that passes a parameter on
    total: int = 0  # the parameters, a destructured one too
    required: int = 0  # the parameters with no `?` and no default
    rest: bool = False  # one of them is a rest parameter

    @classmethod
    def of(cls, walk, fn) -> Scope:
        """The scope of `fn`, a `function_declaration`, `method_definition`, `arrow_function` or `function_expression`."""
        params, hidden, counts = _params(walk, fn)
        body = fn.child_by_field_name("body")
        found, spoiled = _locals(walk, body) if body is not None and body.type == "statement_block" else ({}, set())
        taken = set(params)
        return cls(params, {k: v for k, v in found.items() if k not in taken}, frozenset(hidden | (spoiled - taken)), method=fn,
                   total=counts[0], required=counts[1], rest=counts[2])


def _pattern_names(walk, node, out: set[str]) -> None:
    """The names a destructuring or rest pattern binds, at most `SCAN` nodes of it."""
    stack = [node]
    seen = 0
    while stack and seen < SCAN:
        n = stack.pop()
        seen += 1
        if n.type in ("identifier", "shorthand_property_identifier_pattern"):
            out.add(walk.text(n))
        elif n.type == "assignment_pattern":
            left = n.child_by_field_name("left")
            if left is not None:
                stack.append(left)
        elif n.type == "pair_pattern":
            value = n.child_by_field_name("value")
            if value is not None:
                stack.append(value)
        elif n.type in ("object_pattern", "array_pattern", "rest_pattern", "object_assignment_pattern"):
            stack.extend(n.named_children[:SCAN])


def _params(walk, fn) -> tuple[dict[str, Param], set[str], tuple[int, int, bool]]:
    """The identifier parameters of `fn`, the names its other parameters bind, and `(total, required, rest)`: the positions,
    those with no `?` and no default, and whether any is a rest parameter."""
    out: dict[str, Param] = {}
    hidden: set[str] = set()
    single = fn.child_by_field_name("parameter")  # `x => ...`
    if single is not None and single.type == "identifier":
        out[walk.text(single)] = Param(0, False, False)
        return out, hidden, (1, 1, False)
    plist = fn.child_by_field_name("parameters")
    if plist is None:
        return out, hidden, (0, 0, False)
    index = 0
    required = 0
    rest = False
    for i in range(min(plist.child_count, SCAN)):
        child = plist.child(i)
        if child is None or not child.is_named or child.type in COMMENTS:
            continue
        kind = child.type
        pattern, optional = child, False
        if kind in ("required_parameter", "optional_parameter"):
            pattern = child.child_by_field_name("pattern")
            optional = kind == "optional_parameter" or child.child_by_field_name("value") is not None
        elif kind == "assignment_pattern":
            pattern = child.child_by_field_name("left")
            optional = True
        if pattern is None:
            index += 1
            required += 0 if optional else 1
            continue
        if pattern.type == "this":  # TypeScript's `this: T` is no argument
            continue
        variadic = pattern.type == "rest_pattern"
        rest = rest or variadic
        if variadic:
            pattern = pattern.named_child(0) if pattern.named_child_count else None
        if pattern is not None and pattern.type == "identifier":
            out.setdefault(walk.text(pattern), Param(index, optional, variadic))
        elif pattern is not None:
            _pattern_names(walk, pattern, hidden)
        index += 1
        required += 0 if optional or variadic else 1
    return out, hidden, (index, required, rest)


def _locals(walk, body) -> tuple[dict[str, object], set[str]]:
    """The `const` locals of a body that are declared once, with their initializers, and the other names it declares. A
    nested function is its own scope and is not read; a body of more than `BODY_NODES` nodes has no locals."""
    initial: dict[str, object] = {}
    spoiled: set[str] = set()
    visited = 0
    stack = [body]
    while stack:
        node = stack.pop()
        visited += 1
        if visited > BODY_NODES:
            return {}, set()
        kind = node.type
        if kind in FUNCTIONS or kind in CLASSES:
            name = node.child_by_field_name("name")
            if name is not None and name.type == "identifier":
                spoiled.add(walk.text(name))
            continue
        if kind in ("lexical_declaration", "variable_declaration"):
            const = kind == "lexical_declaration" and any(c.type == "const" for c in node.children[:2])
            for declarator in node.named_children:
                if declarator.type == "variable_declarator":
                    _declare(walk, declarator, const, initial, spoiled)
        elif kind == "for_in_statement":
            left = node.child_by_field_name("left")
            if left is not None:
                _pattern_names(walk, left, spoiled)
        elif kind == "catch_clause":
            param = node.child_by_field_name("parameter")
            if param is not None:
                _pattern_names(walk, param, spoiled)
        stack.extend(node.named_children)
    return {k: v for k, v in initial.items() if k not in spoiled}, spoiled


def _declare(walk, declarator, const: bool, initial: dict[str, object], spoiled: set[str]) -> None:
    name_node = declarator.child_by_field_name("name")
    value = declarator.child_by_field_name("value")
    if name_node is None:
        return
    if name_node.type != "identifier":
        _pattern_names(walk, name_node, spoiled)
        return
    name = walk.text(name_node)
    if name in initial or name in spoiled or not const or value is None:
        spoiled.add(name)
    else:
        initial[name] = value


# --- path arguments ---


@dataclass(frozen=True)
class Ctx:
    consts: Consts
    scope: Scope | None  # None outside a function
    class_name: str  # the innermost enclosing class's name, "" outside one
    aliases: dict[str, str]  # a named import's local alias -> its imported name
    helpers: set[int]  # the start bytes of the helper calls read so far


@dataclass(frozen=True)
class Path:
    parts: tuple[Part, ...]
    pending: bool  # a `ref` or `helper` part remains
    forwards: int | None  # the index of the parameter this path is, after leading holes and references only


def argument(walk, expr, ctx: Ctx) -> Path | None:
    """`expr`, a call's path argument, as a `Path`; None when it is unreadable (more than `OPERANDS_MAX` operands or
    `ARG_PARTS_MAX` parts). A string, a template literal and a `+` keep their text; a name or member chain of at most
    `CHAIN_MAX` identifiers is a `ref` part when a constant of this file, an import or `this`'s class can stand for it (a
    parameter, a local, or any other operand is a hole); a call that is no known client, with at most `SITE_ARGS_MAX`
    literal or name arguments, is a `helper` part."""
    return _argument(walk, expr, ctx, True)


def _argument(walk, expr, ctx: Ctx, locals_on: bool) -> Path | None:
    expr = unwrap(expr)
    if expr is None:
        return None
    if expr.type == "call_expression":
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
    node = unwrap(node)
    if node is None:
        return [_HOLE], None
    if node.type == "string":
        raw = string_parts(walk, node)
        return None if raw is None else ([Part("text", p) for p in raw if p], None)
    if node.type == "template_string":
        return _template(walk, node, ctx)
    return _reference(walk, node, ctx, locals_on)


def _template(walk, node, ctx: Ctx) -> tuple[list[Part], int | None] | None:
    """A template literal as parts, and the parameter index when its last piece is a substitution of a bare parameter."""
    if node.child_count > TEMPLATE_PARTS + 2:
        return None
    out: list[Part] = []
    forwards: int | None = None
    for child in node.children:
        if not child.is_named:
            continue
        kind = child.type
        if kind == "string_fragment":
            raw = walk.text(child)
            if raw:
                out.append(Part("text", raw))
                forwards = None
        elif kind == "template_substitution":
            inner = child.named_child(0) if child.named_child_count else None
            got = _reference(walk, inner, ctx, False) if inner is not None else None
            out.extend(got[0] if got is not None else [_HOLE])
            forwards = got[1] if got is not None else None
        else:  # an escape sequence
            out.append(_HOLE)
            forwards = None
    return out, forwards


def _chain(walk, node) -> list[str] | None:
    """The identifiers of `A`, `A.B`, `this.X` ... of at most `CHAIN_MAX` (`this` is one); None for anything else (a call,
    an index, a computed member)."""
    ids: list[str] = []
    while node is not None:
        if node.type in ("identifier", "this"):
            ids.append(walk.text(node))
            break
        if node.type != "member_expression" or len(ids) >= CHAIN_MAX:
            return None
        prop = node.child_by_field_name("property")
        if prop is None or prop.type != "property_identifier":
            return None
        ids.append(walk.text(prop))
        node = node.child_by_field_name("object")
    else:
        return None
    ids.reverse()
    return ids if len(ids) <= CHAIN_MAX else None


def _name(ctx: Ctx, ids: list[str]) -> str | None:
    """The constant name a chain stands for: `this.X` is `<Class>.X`, the first identifier of a longer chain is un-aliased
    through the named imports, and a bare name needs an import or a top-level constant of this file."""
    first = ids[0]
    if first == "this":
        if not ctx.class_name or len(ids) == 1:
            return None
        ids = [ctx.class_name, *ids[1:]]
    elif len(ids) == 1:
        if first in ctx.aliases:
            ids = [ctx.aliases[first]]
        elif first not in ctx.consts.names:
            return None
    else:
        ids = [ctx.aliases.get(first, first), *ids[1:]]
    name = ".".join(ids)
    return name if CONST_NAME.fullmatch(name) else None


def _reference(walk, node, ctx: Ctx, locals_on: bool) -> tuple[list[Part], int | None] | None:
    node = unwrap(node)
    ids = _chain(walk, node) if node is not None else None
    if ids is None:
        return [_HOLE], None
    scope = ctx.scope
    first = ids[0]
    if scope is not None and first != "this":
        if len(ids) == 1 and first in scope.params:
            return [_HOLE], scope.params[first].index
        if first in scope.params or first in scope.hidden:
            return [_HOLE], None
        if first in scope.locals:
            if len(ids) > 1 or not locals_on:  # a member of a local, or a local of a local, is a hole
                return [_HOLE], None
            if first not in scope.read:  # once per local, not once per use
                scope.read[first] = _argument(walk, scope.locals[first], ctx, False)
            inner = scope.read[first]
            return None if inner is None else (list(inner.parts), inner.forwards)
    name = _name(ctx, ids)
    return ([_HOLE], None) if name is None else ([Part("ref", name)], None)


def _helper(walk, node, ctx: Ctx) -> Path:
    """A call as a path argument: a `helper` part naming the constants among its arguments, or a hole (no template) when it
    is no helper (a known client, more than `SITE_ARGS_MAX` arguments, an argument that is no literal and no name)."""
    func = node.child_by_field_name("function")
    args = node.child_by_field_name("arguments")
    name = invoked_name(walk, func)
    client = name == "fetch" if func is not None and func.type == "identifier" else name in CALL_VERBS
    if func is None or args is None or args.type != "arguments" or args.child_count > SCAN or client:
        return Path((_HOLE,), False, None)
    given = first_arguments(args, SITE_ARGS_MAX + 1)
    if len(given) > SITE_ARGS_MAX:
        return Path((_HOLE,), False, None)
    names: list[str] = []
    for expr in given:
        if expr.type in _LITERALS:
            continue
        ids = _chain(walk, unwrap(expr))
        if ids is None:
            return Path((_HOLE,), False, None)
        looked = _lookup(ctx, ids)
        if looked is not None:
            names.append(looked)
    ctx.helpers.add(node.start_byte)
    if not names:
        return Path((_HOLE,), False, None)
    return Path((Part("helper", ",".join(names)),), True, None)


def _wrapper_name(walk, fn) -> str:
    """The name `fn` is called by when it can be a wrapper: a `function_declaration`, a class's method (not the constructor)
    or a top-level `const f = (...) => ...` / `= function (...) {...}`; "" for any other function."""
    kind = fn.type
    if kind == "function_declaration":
        name = fn.child_by_field_name("name")
        ok = name is not None and name.type == "identifier"
    elif kind == "method_definition":
        name = fn.child_by_field_name("name")
        parent = fn.parent
        ok = name is not None and name.type == "property_identifier" and parent is not None and parent.type == "class_body" \
            and walk.text(name) != "constructor"
    elif kind in ("arrow_function", "function_expression"):
        declarator = fn.parent
        name = declarator.child_by_field_name("name") if declarator is not None and declarator.type == "variable_declarator" else None
        value = declarator.child_by_field_name("value") if name is not None else None
        decl = declarator.parent if value is not None and value.start_byte == fn.start_byte else None
        outer = decl.parent if decl is not None and decl.type == "lexical_declaration" else None
        ok = name is not None and name.type == "identifier" and outer is not None and outer.type in ("program", "export_statement") \
            and any(c.type == "const" for c in decl.children[:2])
    else:
        return ""
    return walk.text(name) if ok else ""


def wrappers(walk, scopes: dict[int, Scope], found: Found) -> None:
    """Append to `found.wrappers` a `Wrapper` for each function of `scopes` (their start byte -> `Scope`) that passes one of its
    parameters on as a known client call's path. The forwarding calls themselves record no call, site or count.

    Not a wrapper: a function with a rest parameter, one whose forwarding calls disagree on the parameter or the verb, one
    whose path parameter is optional or has a default, one with more than `SITE_ARGS_MAX` parameters, or one that is no
    `_wrapper_name` or whose name is no `WRAPPER_NAME`. `min_args` is the parameters with no `?` and no default, `max_args` all
    of them."""
    for scope in scopes.values():
        fn = scope.method
        if not scope.forwards or fn is None or scope.rest or not 0 < scope.total <= SITE_ARGS_MAX:
            continue
        name = _wrapper_name(walk, fn)
        chosen = set(scope.forwards)
        if len(chosen) != 1 or not WRAPPER_NAME.fullmatch(name):
            continue
        index, verb = next(iter(chosen))
        if verb not in ROUTE_METHODS or any(p.index == index and p.optional for p in scope.params.values()):
            continue
        found.wrappers.append(Wrapper(name, index, scope.required, scope.total, verb, walk.line(fn.start_point[0])))


def _lookup(ctx: Ctx, ids: list[str]) -> str | None:
    """The constant name a helper's name argument stands for; None for a parameter, a local or a name no constant has."""
    scope = ctx.scope
    if scope is not None and ids[0] != "this" and (ids[0] in scope.params or ids[0] in scope.locals or ids[0] in scope.hidden):
        return None
    return _name(ctx, ids)
