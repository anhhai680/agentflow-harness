"""Python's HTTP routes (FastAPI, Flask) and calls (requests, httpx, aiohttp and the test clients), from `ast`.

`read` is called by `graph_python._facts` in the worker. It never evaluates, imports or resolves anything: a path is
read only from string literals, literal f-strings and `+` concatenations of at most `OPERANDS_MAX` operands, and
every non-literal operand is a hole. The walk keeps an explicit stack, so a deeply nested hostile file costs a note
and not a crash. It uses the standard library, `graph_model` and `graph_http` only.

A file's routes are read only when it imports `fastapi` or `flask`, and its calls only when it imports one of the
client libraries or a test client. A prefix is the string literal of a module-level `APIRouter(prefix=...)` or
`Blueprint(..., url_prefix=...)`, applied to the decorators whose receiver is that name, and never followed into
another file.

A Django `urls.py` (a file whose last path segment is `urls.py`, importing `path` or `re_path` from `django.urls` or
`django.conf.urls`) gives one `ANY` route for each `path(...)` and `re_path(...)` entry of its `urlpatterns` list. An
`include(<list>)` of a list written in the same file, by name or inline, is followed to depth `INCLUDE_DEPTH` and each
list is read once; an `include` of anything else (another file, a string) gives nothing and no prefix. A `path` string
is a template with converters, and a `re_path` pattern is read one segment at a time (a literal, or a whole-segment
named group) and never compiled: any other pattern is one skipped route.

A decorator route's `Route.handler` is the decorated function's dotted name when that is a top-level function or a method
of a top-level class (the same definitions `graph_python` makes), and "" for any other function (K9c).
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator, Sequence

from agentflow.graph_bind import AS_VIEW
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
from agentflow.graph_model import DOC_MAX, MAX_ROUTES, ROUTE_METHODS, Call, Import, Route, ident, text

ROUTE_GATE = ("fastapi", "flask")
DJANGO_GATE = ("django.urls", "django.conf.urls")
INCLUDE_DEPTH = 4  # lists of `urlpatterns` nested through `include` that are followed
CALL_GATE = ("requests", "httpx", "aiohttp", "fastapi.testclient", "starlette.testclient")
ROUTE_VERBS = frozenset({"get", "post", "put", "delete", "patch", "head", "options", "trace"})
MANY_VERBS = frozenset({"route", "api_route"})  # `methods=[...]`, default GET
CALL_VERBS = frozenset({"get", "post", "put", "delete", "patch", "head", "options"})
PREFIX_MAKERS = {"APIRouter": "prefix", "Blueprint": "url_prefix"}
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_METHODS_ARG = frozenset({"methods"})
_DJANGO_MAKERS = frozenset({"path", "re_path"})
_RE_LITERAL = re.compile(r"[A-Za-z0-9_~-]+")  # a `re_path` segment written as plain text
_RE_GROUP = re.compile(r"\(\?P<([A-Za-z_][A-Za-z0-9_]*)>[^()/]*\)")  # ... or one whole-segment named group


def read(tree: ast.Module, imports: Sequence[Import], lines: int, path: str = "") -> Found:
    """The routes and calls of one Python file, and the counts of what was dropped. Pure; never raises on a tree.

    `path` is the file's repository path, used only for its last segment (the Django reader's gate); it is never opened."""
    found = Found()
    routes_on = imports_any(imports, ROUTE_GATE)
    calls_on = imports_any(imports, CALL_GATE)
    if path.rsplit("/", 1)[-1] == "urls.py":
        _django(tree, imports, lines, found)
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


# --- Django urls.py ---


def _django(tree: ast.Module, imports: Sequence[Import], lines: int, found: Found) -> None:
    """The routes of a Django `urls.py`: each entry of the module-level `urlpatterns`, following `include` of a list
    written in this file. The stack holds `(list, prefix, depth)`; a list is read once, so an include cycle or a
    hostile fan-out costs one skip and not time, and the reading stops once more than `MAX_ROUTES` routes exist."""
    makers = {i.alias: i.name for i in imports
              if i.level == 0 and i.module in DJANGO_GATE and i.name in _DJANGO_MAKERS and i.alias}
    if not makers:
        return
    named, roots = _url_lists(tree)
    seen: set[int] = set()
    stack: list[tuple[ast.List | ast.Tuple, str, int]] = [(root, "", 0) for root in reversed(roots)]
    while stack and len(found.routes) <= MAX_ROUTES:
        current, prefix, depth = stack.pop()
        if id(current) in seen:
            found.skip("routes")
            continue
        seen.add(id(current))
        for entry in current.elts:
            if len(found.routes) > MAX_ROUTES:
                break
            if not isinstance(entry, ast.Call) or not isinstance(entry.func, ast.Name) or entry.func.id not in makers:
                continue
            written = _django_written(entry, makers[entry.func.id])
            view = entry.args[1] if len(entry.args) > 1 else _keyword(entry, ("view",))
            if written is None:
                found.skip("routes")
            elif _callee_is(view, "include"):
                inner = _included(view, named)
                if inner is None:
                    continue  # another file's patterns, a string or a call: no route, no prefix, no skip
                if depth + 1 > INCLUDE_DEPTH:
                    found.skip("routes")
                else:
                    stack.append((inner, join(prefix, written), depth + 1))
            else:
                _django_route(entry, join(prefix, written), view, lines, found)


def _url_lists(tree: ast.Module) -> tuple[dict[str, ast.List | ast.Tuple], list[ast.List | ast.Tuple]]:
    """The module-level names assigned to a list literal, and the lists assigned to `urlpatterns` (`=` or `+=`)."""
    named: dict[str, ast.List | ast.Tuple] = {}
    roots: list[ast.List | ast.Tuple] = []
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target, value = stmt.targets[0], stmt.value
        elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
            target, value = stmt.target, stmt.value
        elif isinstance(stmt, ast.AugAssign) and isinstance(stmt.op, ast.Add):
            target, value = stmt.target, stmt.value
        else:
            continue
        if not isinstance(target, ast.Name) or not isinstance(value, (ast.List, ast.Tuple)):
            continue
        if target.id == "urlpatterns":
            roots.append(value)
        else:
            named[target.id] = value
    return named, roots


def _callee_is(node: ast.expr | None, name: str) -> bool:
    return isinstance(node, ast.Call) and _callee(node) == name


def _included(view: ast.expr | None, named: dict[str, ast.List | ast.Tuple]) -> ast.List | ast.Tuple | None:
    """The list an `include(...)` names: an inline list, or a same-file name bound to one; else None."""
    if not isinstance(view, ast.Call) or len(view.args) != 1:
        return None
    arg = view.args[0]
    if isinstance(arg, (ast.List, ast.Tuple)):
        return arg
    return named.get(arg.id) if isinstance(arg, ast.Name) else None


def _django_written(call: ast.Call, maker: str) -> str | None:
    """The entry's route as the framework wrote it (a `path` string, or a `re_path` pattern in `{name}` form)."""
    first = _str(call.args[0]) if call.args else _str(_keyword(call, ("route",)))
    if first is None:
        return None
    return first if maker == "path" else _re_written(first)


def _re_written(pattern: str) -> str | None:
    """A `re_path` pattern as a written template, else None. One leading `^` and one trailing `$` go, and each `/`
    segment must be plain text (`[A-Za-z0-9_~-]+`) or one whole named group; the pattern is never compiled."""
    body = pattern[1:] if pattern.startswith("^") else pattern
    body = body[:-1] if body.endswith("$") else body
    if body == "":
        return ""
    segs = body.split("/")
    if len(segs) > 1 and segs[-1] == "":
        segs.pop()  # one trailing `/`
    out: list[str] = []
    for seg in segs:
        group = _RE_GROUP.fullmatch(seg)
        if group:
            out.append("{" + group.group(1) + "}")
        elif _RE_LITERAL.fullmatch(seg):
            out.append(seg)
        else:
            return None
    return "/".join(out)


def _django_route(call: ast.Call, joined: str, view: ast.expr | None, lines: int, found: Found) -> None:
    template = code_template(joined)
    if template is None:
        found.skip("routes")
        return
    label = _str(_keyword(call, ("name",))) or ""  # a name the store refuses (`order-detail`) is "", not a dropped route
    line = _line(call.lineno, lines)
    found.routes.append(Route("http", "ANY", template, ident(label) or "", line, signature("ANY", joined), "",
                              _view_handler(view)))


def _view_handler(view: ast.expr | None) -> str:
    """The view's dotted name as written: `views.order` for a name or attribute chain, and `<X>.as_view` for
    `X.as_view(...)`. Any other shape (a call, a lambda) names no handler."""
    node = view
    suffix = ""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == AS_VIEW:
        node, suffix = node.func.value, "." + AS_VIEW
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return ""
    parts.append(node.id)
    return ident(".".join(reversed(parts)) + suffix) or ""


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
        found.skip_call(parts, template)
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
