"""Python's HTTP routes (FastAPI, Flask) and calls (requests, httpx, aiohttp and the test clients), from `ast`.

`read` is called by `graph_python._facts` in the worker. It never evaluates, imports or resolves anything: a path is
read only from string literals, literal f-strings and `+` concatenations of at most `OPERANDS_MAX` operands, and
every non-literal operand is a hole. The walk keeps an explicit stack, so a deeply nested hostile file costs a note
and not a crash. It uses the standard library, `graph_model` and `graph_http` only.

A file's routes are read only when it imports `fastapi` or `flask`, and its calls only when it imports one of the
client libraries or a test client. A prefix is the string literal of a module-level `APIRouter(prefix=...)` or
`Blueprint(..., url_prefix=...)`, applied to the decorators whose receiver is that name, and never followed into
another file.

A decorator route's `Route.handler` is the decorated function's dotted name when that is a top-level function or a method
of a top-level class (the same definitions `graph_python` makes), and "" for any other function (K9c).
"""

from __future__ import annotations

import ast
from collections.abc import Iterator, Sequence

from agentflow.graph_http import (
    OPERANDS_MAX,
    ROUTES_PER_HANDLER,
    Found,
    call_template,
    code_template,
    imports_any,
    join,
    signature,
)
from agentflow.graph_model import DOC_MAX, ROUTE_METHODS, Call, Import, Route, ident, text

ROUTE_GATE = ("fastapi", "flask")
CALL_GATE = ("requests", "httpx", "aiohttp", "fastapi.testclient", "starlette.testclient")
ROUTE_VERBS = frozenset({"get", "post", "put", "delete", "patch", "head", "options", "trace"})
MANY_VERBS = frozenset({"route", "api_route"})  # `methods=[...]`, default GET
CALL_VERBS = frozenset({"get", "post", "put", "delete", "patch", "head", "options"})
PREFIX_MAKERS = {"APIRouter": "prefix", "Blueprint": "url_prefix"}
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_METHODS_ARG = frozenset({"methods"})


def read(tree: ast.Module, imports: Sequence[Import], lines: int) -> Found:
    """The routes and calls of one Python file, and the counts of what was dropped. Pure; never raises on a tree."""
    found = Found()
    routes_on = imports_any(imports, ROUTE_GATE)
    calls_on = imports_any(imports, CALL_GATE)
    if not routes_on and not calls_on:
        return found
    prefixes = _prefixes(tree) if routes_on else {}
    handlers = _handlers(tree) if routes_on else {}
    for node in _walk(tree):
        if routes_on and isinstance(node, _FUNCTIONS) and node.decorator_list:
            _routes(node, prefixes, handlers.get(id(node), ""), lines, found)
        elif calls_on and isinstance(node, ast.Call):
            _call(node, lines, found)
    return found


def _walk(tree: ast.AST) -> Iterator[ast.AST]:
    """Every node, parents first and siblings in source order, with an explicit stack. A function's decorators are
    not walked: a route decorator is not a call, whatever the file imports."""
    stack: list[ast.AST] = [tree]
    while stack:
        node = stack.pop()
        yield node
        children = list(ast.iter_child_nodes(node))
        if isinstance(node, _FUNCTIONS):
            skip = {id(d) for d in node.decorator_list}
            children = [c for c in children if id(c) not in skip]
        stack.extend(reversed(children))


def _line(value: object, lines: int) -> int:
    line = value if isinstance(value, int) else 1
    return min(max(line, 1), max(lines, 1))


def _str(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _callee(node: ast.Call) -> str | None:
    """The last name of what is called: `APIRouter` for `APIRouter(...)` and for `fastapi.APIRouter(...)`."""
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _keyword(node: ast.Call, names: Sequence[str] | frozenset[str]) -> ast.expr | None:
    for kw in node.keywords:
        if kw.arg in names:
            return kw.value
    return None


# --- routes ---


def _prefixes(tree: ast.Module) -> dict[str, str]:
    """`name -> prefix` for each module-level `name = APIRouter(prefix="...")` or `name = Blueprint(..., url_prefix="...")`.
    A prefix that is not a string literal is no prefix: a route is then written without it, and a call that writes it
    still matches by the suffix rule."""
    out: dict[str, str] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target, value = stmt.targets[0], stmt.value
        elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
            target, value = stmt.target, stmt.value
        else:
            continue
        if not isinstance(target, ast.Name) or not isinstance(value, ast.Call):
            continue
        callee = _callee(value)
        if callee not in PREFIX_MAKERS:
            continue
        literal = _str(_keyword(value, (PREFIX_MAKERS[callee],)))
        out[target.id] = literal if literal is not None else ""
    return out


def _handlers(tree: ast.Module) -> dict[int, str]:
    """`id(function) -> its dotted name` for each top-level function (`create_order`) and each method of a top-level class
    (`OrderView.get`), the definitions a route decorator's function can be. Any other function has no entry: its name is
    no definition of the file, so its route has no handler to name."""
    out: dict[int, str] = {}
    for stmt in tree.body:
        if isinstance(stmt, _FUNCTIONS):
            out[id(stmt)] = stmt.name
        elif isinstance(stmt, ast.ClassDef):
            out.update({id(m): f"{stmt.name}.{m.name}" for m in stmt.body if isinstance(m, _FUNCTIONS)})
    return {key: name for key, name in out.items() if ident(name) is not None}


def _routes(fn: ast.FunctionDef | ast.AsyncFunctionDef, prefixes: dict[str, str], handler: str, lines: int,
            found: Found) -> None:
    made = 0
    line = _line(fn.decorator_list[0].lineno, lines)
    name = ident(fn.name) or ""
    doc = _doc(fn)
    for deco in fn.decorator_list:
        if not isinstance(deco, ast.Call) or not isinstance(deco.func, ast.Attribute):
            continue
        verb = deco.func.attr
        if verb not in ROUTE_VERBS and verb not in MANY_VERBS:
            continue
        receiver = deco.func.value
        prefix = prefixes.get(receiver.id, "") if isinstance(receiver, ast.Name) else ""
        written = _route_path(deco)
        methods = _methods(deco, verb)
        if written is None or methods is None:
            found.skip("routes")
            continue
        joined = join(prefix, written)
        template = code_template(joined)
        for method in methods:
            if template is None or method not in ROUTE_METHODS or made >= ROUTES_PER_HANDLER:
                found.skip("routes")
                continue
            made += 1
            found.routes.append(Route("http", method, template, name, line, signature(method, joined), doc, handler))


def _route_path(deco: ast.Call) -> str | None:
    """The decorator's path when it is a string literal: the first positional argument, else `path=` or `rule=`."""
    if deco.args:
        return _str(deco.args[0])
    return _str(_keyword(deco, ("path", "rule")))


def _methods(deco: ast.Call, verb: str) -> list[str] | None:
    """The upper-cased methods a decorator gives a route for: its verb's, or `methods=[...]` (default `GET`) of `route`
    and `api_route`. None when `methods` is not a literal list of strings."""
    if verb in ROUTE_VERBS:
        return [verb.upper()]
    given = _keyword(deco, _METHODS_ARG)
    if given is None:
        return ["GET"]
    if not isinstance(given, (ast.List, ast.Tuple, ast.Set)) or not 0 < len(given.elts) <= ROUTES_PER_HANDLER + 1:
        return None  # not a literal list, an empty one, or one longer than a handler may give routes for: one skip
    out: dict[str, None] = {}
    for item in given.elts:
        method = _str(item)
        if method is None:
            return None
        out[method.upper()] = None
    return list(out)


def _doc(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    try:
        doc = ast.get_docstring(fn)
    except TypeError:
        return ""
    return text(doc.split("\n", 1)[0].strip(), DOC_MAX) if doc else ""


# --- calls ---


def _call(node: ast.Call, lines: int, found: Found) -> None:
    func = node.func
    if not isinstance(func, ast.Attribute):
        return
    verb = func.attr
    if verb in CALL_VERBS:
        method, rest = verb.upper(), node.args
    elif verb == "request" and node.args and (given := _str(node.args[0])) is not None:
        method, rest = given.upper(), node.args[1:]
    else:
        return
    target = rest[0] if rest else _keyword(node, ("url",))
    if target is None:
        return
    if not _is_path_expression(target):  # a plain variable, an attribute or a call's result is not a call
        return
    parts = _parts(target)
    if parts is None or all(p is None for p in parts):  # too many operands, or no literal text at all: counted
        found.skip("calls")
        return
    template = call_template(parts)
    if template is None or method not in ROUTE_METHODS:
        found.skip("calls")
        return
    found.calls.append(Call(method, template, _line(node.lineno, lines), "client"))


def _is_path_expression(node: ast.AST) -> bool:
    """Whether `node` is one of the shapes a path is read from: a string literal, an f-string or a `+` expression."""
    if isinstance(node, ast.BinOp):
        return isinstance(node.op, ast.Add)
    return isinstance(node, ast.JoinedStr) or _str(node) is not None


def _parts(expr: ast.AST) -> list[str | None] | None:
    """`expr` as literal text with None for each hole, for a string literal, an f-string or a `+` concatenation; one
    hole for any other expression (a name, a call), and None for a concatenation of more than `OPERANDS_MAX` operands."""
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add):
        operands: list[ast.AST] = []
        stack: list[ast.AST] = [expr]
        while stack:
            node = stack.pop()
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
                stack.append(node.right)
                stack.append(node.left)
                continue
            operands.append(node)
            if len(operands) > OPERANDS_MAX:
                return None
        out: list[str | None] = []
        for operand in operands:
            out.extend(_operand(operand))
        return out
    return _operand(expr)


def _operand(node: ast.AST) -> list[str | None]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.JoinedStr):
        return [v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else None for v in node.values]
    return [None]
