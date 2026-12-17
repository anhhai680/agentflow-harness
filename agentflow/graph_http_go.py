"""Go's HTTP client calls (`net/http` and `net/http/httptest`), from tree-sitter nodes. Go has no route reader here.

`read` is called by `graph_syntax_go.Walk.facts` in the worker. It never evaluates, imports or resolves anything: a path
is read only from string literals, `+` concatenations of at most `OPERANDS_MAX` operands, and `fmt.Sprintf` calls with a
literal format (a call's non-literal operands are holes). The walk keeps an explicit stack, and every list it reads (an
argument list, a concatenation, a format) is bounded before it is iterated, so a hostile file costs a count and not time
or a crash. It uses the standard library, `graph_model` and `graph_http` only.

A call is read only when its receiver is a name an import binds: the alias, or the last segment of the import path with a
trailing `/vN` dropped (`graph_resolve_go.go_binding`'s rule, restated here because the worker cannot import it). A dot or
blank import binds nothing, and a name that two imports bind is nobody's. `net/http` gives `http.Get(path)` and
`http.Head(path)` (their method), `http.Post(path, ...)` and `http.PostForm(path, ...)` (`POST`), `http.NewRequest(method,
path, ...)` and `http.NewRequestWithContext(ctx, method, path, ...)`; `net/http/httptest` gives `httptest.NewRequest(method,
path, ...)`. A method is an interpreted string literal, upper-cased (one that is no HTTP verb is a skip), or an
`http.MethodX` constant of the `net/http` binding (`MethodConnect` is a skip, a name this module does not know is `ANY`),
else `ANY`.

A path expression is a string literal (interpreted or raw), a `+` concatenation, or `<fmt>.Sprintf("<format>", ...)` with
`<fmt>` bound to `fmt`. In a format each of `%s`, `%d`, `%v` and `%q` is a hole, and any other `%` sequence (`%%`, `%x`,
`%5d`, a lone `%`) drops the call with a count. An interpreted string with an escape sequence is not read (a count): an
escape is neither literal text nor a hole. A literal of more than `LITERAL_MAX` bytes is not read either. A bare name, a
selector, an index, a parenthesised expression or a call that is not `Sprintf` is no path, and the call is silent; a path
with no literal text, or one that fails the template grammar, is counted in `calls_skipped`.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from agentflow.graph_http import OPERANDS_MAX, Found, call_template
from agentflow.graph_model import NAME_MAX, ROUTE_METHODS, Call, Import

HTTP, HTTPTEST, FMT = "net/http", "net/http/httptest", "fmt"
# (module, function): (the verb it fixes or None, argument index of the method or None, argument index of the path)
FORMS: dict[tuple[str, str], tuple[str | None, int | None, int]] = {
    (HTTP, "Get"): ("GET", None, 0), (HTTP, "Head"): ("HEAD", None, 0),
    (HTTP, "Post"): ("POST", None, 0), (HTTP, "PostForm"): ("POST", None, 0),
    (HTTP, "NewRequest"): (None, 0, 1), (HTTP, "NewRequestWithContext"): (None, 1, 2),
    (HTTPTEST, "NewRequest"): (None, 0, 1)}
METHOD_CONSTANTS = {"MethodGet": "GET", "MethodHead": "HEAD", "MethodPost": "POST", "MethodPut": "PUT",
                    "MethodPatch": "PATCH", "MethodDelete": "DELETE", "MethodOptions": "OPTIONS", "MethodTrace": "TRACE",
                    "MethodConnect": None}  # None: a verb the graph's methods do not hold
SCAN = 64  # child positions read of an argument list
LITERAL_MAX = 2048  # bytes of a string literal that is read
_STRINGS = frozenset(("interpreted_string_literal", "raw_string_literal"))
_CONTENT = frozenset(("interpreted_string_literal_content", "raw_string_literal_content"))
_QUOTES = frozenset(('"', "`"))
_VERBS = re.compile(r"%(.?)", re.DOTALL)
_PLAIN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_VERSION = re.compile(r"v[0-9]+")
_NOT_A_PATH = object()  # an expression a path is not read from


def read(walk, root, imports: Sequence[Import]) -> Found:
    """The calls of one Go file, and the counts of what was dropped.

    `walk` is the file's `graph_syntax_go.Walk` (its `text` and `line`); `root` is the tree's root node. Never raises on
    a tree."""
    found = Found()
    names = _bound(imports)
    if not any(module in (HTTP, HTTPTEST) for module in names.values()):
        return found
    stack = [root]
    while stack:
        node = stack.pop()
        kind = node.type
        if kind in _STRINGS or kind == "comment":
            continue
        if kind == "call_expression":
            _call(walk, node, names, found)
        stack.extend(reversed(node.named_children))
    return found


# --- receivers ---


def _binding(imp: Import) -> str:
    """The name an import binds as a qualifier: its alias, else its path's last plain segment (`/vN` dropped), or ""."""
    if imp.name == "*" or imp.alias == "_":
        return ""
    if imp.alias:
        return imp.alias
    parts = imp.module.split("/")
    if len(parts) > 1 and _VERSION.fullmatch(parts[-1]):
        parts.pop()
    return parts[-1] if _PLAIN.fullmatch(parts[-1]) else ""


def _bound(imports: Sequence[Import]) -> dict[str, str]:
    """`{name: module}` for each name that exactly one import binds and whose module is one this reader knows."""
    owners: dict[str, set[str]] = {}
    for imp in imports:
        name = _binding(imp)
        if name:
            owners.setdefault(name, set()).add(imp.module)
    return {name: next(iter(modules)) for name, modules in owners.items()
            if len(modules) == 1 and next(iter(modules)) in (HTTP, HTTPTEST, FMT)}


def _selector(walk, fn, names: dict[str, str]):
    """`(module, member, member node)` of `<name>.<member>` whose name an import binds, else None."""
    if fn is None or fn.type != "selector_expression":
        return None
    operand, member = fn.child_by_field_name("operand"), fn.child_by_field_name("field")
    if operand is None or operand.type != "identifier" or member is None or member.type != "field_identifier":
        return None
    if operand.end_byte - operand.start_byte > NAME_MAX or member.end_byte - member.start_byte > NAME_MAX:
        return None
    module = names.get(walk.text(operand))
    return None if module is None else (module, walk.text(member), member)


# --- arguments ---


def _arguments(node, limit: int) -> tuple[list, bool]:
    """The first `limit` arguments of an argument list, and whether the list was cut short with fewer than that: only
    the first `SCAN` child positions are asked for, so a list of thousands costs a constant."""
    out: list = []
    if node is None:
        return out, False
    count = node.child_count
    for i in range(min(count, SCAN)):
        arg = node.child(i)
        if arg is None or not arg.is_named or arg.type == "comment":
            continue
        out.append(arg)
        if len(out) == limit:
            return out, False
    return out, count > SCAN


# --- strings and paths ---


def _string(walk, node) -> list[str] | None:
    """The text of a string literal as parts; None for one over `LITERAL_MAX` bytes or with an escape sequence. A plain
    literal has at most its two quotes and one content node, so more children than that is an escape."""
    if node.end_byte - node.start_byte > LITERAL_MAX or node.child_count > 3:
        return None
    out: list[str] = []
    for i in range(node.child_count):
        child = node.child(i)
        if child is None:
            continue
        if child.type in _CONTENT:
            out.append(walk.text(child))
        elif child.type not in _QUOTES:
            return None
    return out


def _is_plus(node) -> bool:
    if node.type != "binary_expression":
        return False
    op = node.child_by_field_name("operator")
    return op is not None and op.type == "+"


def _operand(walk, node) -> list[str | None] | None:
    if node.type in _STRINGS:
        return _string(walk, node)
    return [None]


def _concat(walk, expr) -> list[str | None] | None:
    """A `+` chain as literal text with None for each hole; None for more than `OPERANDS_MAX` operands (counted as the
    `+` nodes are met, so a long chain is not walked) or an operand string that is not read."""
    operands: list = []
    stack = [expr]
    pluses = 0
    while stack:
        node = stack.pop()
        if _is_plus(node):
            pluses += 1  # a tree of k `+` nodes has k + 1 operands
            if pluses >= OPERANDS_MAX:
                return None
            for side in ("right", "left"):  # left is popped first
                child = node.child_by_field_name(side)
                if child is not None:
                    stack.append(child)
            continue
        operands.append(node)
    out: list[str | None] = []
    for operand in operands:
        part = _operand(walk, operand)
        if part is None:
            return None
        out.extend(part)
    return out


def _format(text: str) -> list[str | None] | None:
    """A `Sprintf` format as literal text with None for each `%s`, `%d`, `%v` and `%q`; None when any other `%` sequence
    is in it, or when it holds more than `OPERANDS_MAX` verbs."""
    if text.count("%") > OPERANDS_MAX:
        return None
    out: list[str | None] = []
    at = 0
    for hit in _VERBS.finditer(text):
        if hit.group(1) not in ("s", "d", "v", "q"):
            return None
        if hit.start() > at:
            out.append(text[at : hit.start()])
        out.append(None)
        at = hit.end()
    if at < len(text):
        out.append(text[at:])
    return out


def _sprintf(walk, node) -> list[str | None] | None:
    """The parts of a `Sprintf` call's literal format; None when the format is not a plain literal, or is missing."""
    args, _ = _arguments(node.child_by_field_name("arguments"), 1)
    if not args or args[0].type not in _STRINGS:
        return None
    parts = _string(walk, args[0])
    return None if parts is None else _format("".join(parts))


def _path(walk, node, names: dict[str, str]):
    """The parts of a path expression (a list with None for each hole), None when it is one that is not read, and
    `_NOT_A_PATH` for any other expression."""
    if node.type in _STRINGS:
        return _operand(walk, node)
    if _is_plus(node):
        return _concat(walk, node)
    if node.type == "call_expression":
        target = _selector(walk, node.child_by_field_name("function"), names)
        if target is not None and target[:2] == (FMT, "Sprintf"):
            return _sprintf(walk, node)
    return _NOT_A_PATH


# --- calls ---


def _method(walk, node, names: dict[str, str]) -> str | None:
    """The verb of a `NewRequest` method argument: a string literal upper-cased, an `http.MethodX` constant of the
    `net/http` binding, else `ANY`. None for a verb that is not one of the graph's (a skip)."""
    if node.type == "interpreted_string_literal":
        parts = _string(walk, node)
        if parts is None:
            return "ANY"
        word = "".join(parts).upper()
        return word if word in ROUTE_METHODS and word != "ANY" else None
    target = _selector(walk, node, names)
    if target is not None and target[0] == HTTP and target[1].startswith("Method"):
        return METHOD_CONSTANTS.get(target[1], "ANY")
    return "ANY"


def _call(walk, node, names: dict[str, str], found: Found) -> None:
    target = _selector(walk, node.child_by_field_name("function"), names)
    if target is None:
        return
    module, member, member_node = target
    form = FORMS.get((module, member))
    if form is None:
        return
    verb, method_at, path_at = form
    need = path_at + 1
    args, cut = _arguments(node.child_by_field_name("arguments"), need)
    if len(args) < need:
        if cut:  # an argument may be past the positions read
            found.skip("calls")
        return
    parts = _path(walk, args[path_at], names)
    if parts is _NOT_A_PATH:
        return
    method = verb if method_at is None else _method(walk, args[method_at], names)
    if parts is None or method is None or all(p is None for p in parts):
        found.skip("calls")
        return
    template = call_template(parts)
    if template is None:
        found.skip_call(parts, template)
        return
    found.calls.append(Call(method, template, walk.line(member_node.start_point[0]), "client"))
