"""Python facts from `ast`: definitions, imports and references of one file, as `graph_model.Facts`.

`extract` parses the bytes as strict UTF-8 under the placeholder name `<blob>`. It never compiles,
executes or evaluates anything, and it never raises: a file that does not decode or parse gives `empty("python", <the
error's class name>)`. Nothing here recurses on the tree's depth (the walk keeps an explicit stack), so a hostile file costs
a note and not a crash.

A record that `graph_model.check_facts` would refuse (a name outside ASCII, a path too long, an odd shape) is dropped
and counted in one note per kind, and each list is cut to its cap with a note, so the facts are always accepted.

It also reads HTTP routes and calls (`graph_http_python`), and (K9c) how each name is used (`Ref.how`: `call`, `inherit`,
`decorate`, `type`), the receiver refs (`self.x.m`, `cls.m`, `super.m`, `param.m`) and the typed names (`Bind`s of a
parameter, a field, a local and a return type, the annotation read by `graph_bind_python`). The worker process imports
this module, so it uses the standard library and `graph_model` (and `graph_http`, `graph_bind`) only.
"""

from __future__ import annotations

import ast
import re
import warnings

from agentflow.graph_bind import merge_how
from agentflow.graph_bind_python import annotated_name, collection_of, dotted
from agentflow.graph_bind_python import read as read_wiring
from agentflow.graph_http_python import read as read_http
from agentflow.graph_model import (
    DOC_MAX,
    MAX_BINDS,
    MAX_DEFS,
    MAX_IMPORTS,
    MAX_REFS,
    MAX_WIRES,
    SIGNATURE_MAX,
    Bind,
    Def,
    Facts,
    Import,
    Ref,
    empty,
    ident,
    module,
    text,
)

_UPPER = re.compile(r"_*[A-Z][A-Z0-9_]*")
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_NAME_SET = "[A-Za-z0-9_$.]"


def extract(path: str, data: bytes) -> Facts:
    """The definitions, imports and references in the Python source `data`. Pure; never raises.

    `path` is the file's name for the readers that gate on it (a Django `urls.py`): it is never opened and does not
    reach the parser.
    """
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(data.decode("utf-8-sig"), filename="<blob>")  # strict UTF-8, whatever a coding line says
        return _facts(tree, data.count(b"\n") + 1, path)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        return empty("python", type(exc).__name__)
    except Exception as exc:  # the contract is "never raises": whatever a parser bug throws is one note
        return empty("python", type(exc).__name__)


class _Drops:
    """The records an extractor leaves out, counted per kind so each kind gets one note."""

    def __init__(self, lines: int) -> None:
        self.lines = lines
        self.counts = {"definitions": 0, "imports": 0, "references": 0, "binds": 0, "wiring records": 0}
        self.clamped = 0

    def line(self, value: int | None) -> int:
        """`value` as a line inside the file: the parser counts a lone CR as a line break, `check_facts` does not."""
        line = value if isinstance(value, int) else 1
        if line > self.lines:
            self.clamped += 1
            return self.lines
        return max(line, 1)

    def notes(self) -> list[str]:
        out = [f"dropped {n} {kind} with names outside {_NAME_SET}" for kind, n in self.counts.items() if n]
        if self.clamped:
            out.append(f"clamped {self.clamped} line numbers to the file's {self.lines} lines")
        return out


def _facts(tree: ast.Module, lines: int, path: str) -> Facts:
    drops = _Drops(lines)
    defs = _definitions(tree, drops)
    imports, aliases = _imports(tree, drops)
    known = aliases | {d.name.split(".", 1)[0] for d in defs}
    binds = _binds(tree, drops)
    wiring = read_wiring(tree, imports, binds, drops.line)
    drops.counts["wiring records"] += wiring.dropped
    binds = list(dict.fromkeys([*binds, *wiring.binds]))
    refs = _merge_refs(_references(tree, known, _receivers(binds), drops), wiring.refs)
    http = read_http(tree, imports, lines, path)
    notes = drops.notes()
    defs = _cut(defs, MAX_DEFS, "definitions", notes)
    imports = _cut(imports, MAX_IMPORTS, "imports", notes)
    refs = _cut(refs, MAX_REFS, "references", notes)
    binds = _cut(binds, MAX_BINDS, "binds", notes)
    wires = _cut(list(wiring.wires), MAX_WIRES, "wires", notes)
    notes.extend(http.notes())
    return Facts(
        lang="python",
        doc=text(_first_line(tree), DOC_MAX),
        defs=tuple(defs),
        imports=tuple(imports),
        refs=tuple(refs),
        notes=tuple(notes),
        routes=tuple(http.routes),
        calls=tuple(http.calls),
        binds=tuple(binds),
        wires=tuple(wires),
    )


def _merge_refs(refs: list[Ref], extra: list[Ref]) -> list[Ref]:
    """`refs` with the wiring's refs merged in per `(name, scope)`: the earlier line and the stronger `how` win."""
    if not extra:
        return refs
    table = {(r.name, r.scope): r for r in refs}
    for r in extra:
        seen = table.get((r.name, r.scope))
        table[(r.name, r.scope)] = r if seen is None else Ref(r.name, min(r.line, seen.line), r.scope, merge_how(seen.how, r.how))
    return sorted(table.values(), key=lambda r: r.line)


def _cut(rows: list, cap: int, kind: str, notes: list[str]) -> list:
    if len(rows) <= cap:
        return rows
    notes.append(f"cut {kind} from {len(rows)} to {cap}")
    return rows[:cap]


def _first_line(node: ast.AST) -> str:
    try:
        doc = ast.get_docstring(node)
    except TypeError:
        return ""
    return doc.split("\n", 1)[0].strip() if doc else ""


def _unparse(node: ast.AST | None) -> str | None:
    """`ast.unparse(node)`, or None when it cannot be rebuilt (a tree too deep for it, say)."""
    if node is None:
        return None
    try:
        return ast.unparse(node)
    except Exception:  # RecursionError, MemoryError, ValueError: the signature is then cut short
        return None


# --- definitions ---


def _definitions(tree: ast.Module, drops: _Drops) -> list[Def]:
    out: list[Def] = []
    for stmt in tree.body:
        if isinstance(stmt, ast.ClassDef):
            _add(out, drops, _def(stmt, stmt.name, "class", drops))
            for member in stmt.body:
                if isinstance(member, _FUNCTIONS):
                    _add(out, drops, _def(member, f"{stmt.name}.{member.name}", "method", drops))
        elif isinstance(stmt, _FUNCTIONS):
            _add(out, drops, _def(stmt, stmt.name, "function", drops))
        else:
            for name in _constant_names(stmt):
                _add(out, drops, _constant(stmt, name, drops))
    return out


def _add(out: list[Def], drops: _Drops, made: Def | None) -> None:
    if made is None:
        drops.counts["definitions"] += 1
    else:
        out.append(made)


def _def(node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef, name: str, kind: str, drops: _Drops) -> Def | None:
    if ident(name) is None:
        return None
    line = drops.line(node.lineno)
    end = max(drops.line(getattr(node, "end_lineno", None) or node.lineno), line)
    return Def(
        name,
        kind,
        line,
        end,
        text(_signature(node), SIGNATURE_MAX),
        text(_first_line(node), DOC_MAX),
        not name.rsplit(".", 1)[-1].startswith("_"),
    )


def _elided() -> ast.Constant:
    return ast.Constant(value=...)


def _without_defaults(args: ast.arguments) -> ast.arguments:
    """`args` with every default and keyword-only default written `...`: a default can hold a secret, as a constant's
    value can, so none reaches the store. The tree itself is not changed."""
    return ast.arguments(
        posonlyargs=args.posonlyargs, args=args.args, vararg=args.vararg, kwonlyargs=args.kwonlyargs,
        kw_defaults=[None if d is None else _elided() for d in args.kw_defaults], kwarg=args.kwarg,
        defaults=[_elided() for _ in args.defaults],
    )


def _keyword(kw: ast.keyword) -> str:
    """A class keyword as its signature writes it: a value can hold a secret, so it is `...`, except a `metaclass`
    that is a dotted name (`graph_bind.python_abstract` reads `ABCMeta` there)."""
    if kw.arg is None:
        return f"**{_unparse(kw.value)}" if isinstance(kw.value, (ast.Name, ast.Attribute)) else "**..."
    name = dotted(kw.value) if kw.arg == "metaclass" else None
    return f"{kw.arg}={name}" if name is not None and ident(name) is not None else f"{kw.arg}=..."


def _signature(node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    if isinstance(node, ast.ClassDef):
        keywords = [_keyword(kw) for kw in node.keywords]
        parts = [_unparse(base) or "..." for base in node.bases] + keywords
        return f"class {node.name}({', '.join(parts)})" if parts else f"class {node.name}"
    head = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    args = _unparse(_without_defaults(node.args))
    returns = _unparse(node.returns)
    sig = f"{head} {node.name}({'...' if args is None else args})"
    return f"{sig} -> {returns}" if returns is not None else sig


def _constant_names(stmt: ast.stmt) -> list[str]:
    """The `UPPER_CASE` names a module-level assignment binds with a plain name target."""
    if isinstance(stmt, ast.Assign):
        targets = stmt.targets
    elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
        targets = [stmt.target]
    else:
        return []
    return [t.id for t in targets if isinstance(t, ast.Name) and _UPPER.fullmatch(t.id)]


def _constant(stmt: ast.stmt, name: str, drops: _Drops) -> Def | None:
    if ident(name) is None:
        return None
    line = drops.line(stmt.lineno)
    end = max(drops.line(getattr(stmt, "end_lineno", None) or stmt.lineno), line)
    return Def(name, "constant", line, end, "", "", not name.startswith("_"))


# --- imports ---


def _imports(tree: ast.Module, drops: _Drops) -> tuple[list[Import], set[str]]:
    out: list[Import] = []
    aliases: set[str] = set()
    for node in _preorder(tree):
        if isinstance(node, ast.Import):
            rows = [(a.name, "", a.asname or a.name.split(".", 1)[0], 0) for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            level = node.level or 0
            rows = [(node.module or "", "*" if a.name == "*" else a.name, "" if a.name == "*" else a.asname or a.name, level) for a in node.names]
        else:
            continue
        for mod, name, alias, level in rows:
            if not _import_ok(mod, name, alias, level):
                drops.counts["imports"] += 1
                continue
            out.append(Import(mod, name, alias, level, drops.line(node.lineno)))
            if alias:
                aliases.add(alias)
    return out, aliases


def _import_ok(mod: str, name: str, alias: str, level: int) -> bool:
    if module(mod) is None and not (mod == "" and level > 0):
        return False
    if name not in ("", "*") and ident(name) is None:
        return False
    return alias == "" or ident(alias) is not None


def _preorder(tree: ast.AST):
    """Every node of `tree`, parents first and siblings in source order, with an explicit stack."""
    stack = [tree]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(list(ast.iter_child_nodes(node))))


# --- references ---


_RECEIVER_HEADS = frozenset({"self", "cls", "super"})  # `super().m` is written `super.m`
_Item = tuple[ast.AST, str, bool, str]  # a node, its scope, whether it is a top-level class, and how its name is used


def _references(tree: ast.Module, known: set[str], receivers: dict[str, set[str]], drops: _Drops) -> list[Ref]:
    """One `Ref` per `(name, scope)` for the outermost dotted chain in load context that starts at a known name, or at a
    receiver (`self`, `cls`, `super()`, or a name `receivers` binds in the scope). `how` is the strongest use of it."""
    first: dict[tuple[str, str], tuple[int, str]] = {}
    stack: list[_Item] = []
    for stmt in reversed(tree.body):
        inner, in_class = _scope_of(stmt)
        stack.extend(reversed(_enter(stmt, inner, in_class, "")))
    while stack:
        node, scope, in_class, how = stack.pop()
        chain = _chain(node)
        if chain is not None:
            _note_ref(first, chain, node, scope, how, known, receivers, drops)
            continue
        if isinstance(node, ast.Attribute):  # a store, or a chain on a call: only what it hangs from can be a reference
            parts = _super_chain(node)
            if parts is not None:
                _note_ref(first, parts, node, scope, how, known, receivers, drops)
            else:
                stack.append((_chain_base(node), scope, False, ""))
            continue
        stack.extend(reversed(_expand(node, scope, in_class, how)))
    rows = [Ref(name, line, scope, how) for (name, scope), (line, how) in first.items()]
    rows.sort(key=lambda r: r.line)
    return rows


def _scope_of(stmt: ast.stmt) -> tuple[str, bool]:
    """The scope a module-level statement's code belongs to, and whether its children need class handling."""
    if isinstance(stmt, ast.ClassDef):
        return (stmt.name if ident(stmt.name) else ""), True
    if isinstance(stmt, _FUNCTIONS):
        return (stmt.name if ident(stmt.name) else ""), False
    return "", False


def _enter(node: ast.AST, scope: str, in_class: bool, outer: str, how: str = "") -> list[_Item]:
    """`node` as stack items: a definition's decorators (`decorate`, in the scope that holds the definition) come first."""
    items: list[_Item] = [(d, outer, False, "decorate") for d in getattr(node, "decorator_list", ())]
    items.append((node, scope, in_class, how))
    return items


def _expand(node: ast.AST, scope: str, in_class: bool, how: str) -> list[_Item]:
    """The children of `node` in source order, each with the `how` of the names it holds. A definition's decorators are
    left out (`_enter` made them); a top-level class's method is scoped to `Class.method`."""
    out: list[_Item] = []
    if isinstance(node, ast.ClassDef):
        out.extend((base, scope, False, "inherit") for base in node.bases)
        out.extend((kw.value, scope, False, "") for kw in node.keywords)
        for child in node.body:
            inner = scope
            if in_class and isinstance(child, _FUNCTIONS):
                qualified = f"{scope}.{child.name}" if scope else ""
                inner = qualified if ident(qualified) else ""
            out.extend(_enter(child, inner, False, scope))
        return out
    skip = {id(d) for d in getattr(node, "decorator_list", ())}
    down = how if how == "type" else ""  # inside an annotation every name is a type
    for child in ast.iter_child_nodes(node):
        if id(child) in skip:
            continue
        if isinstance(node, ast.Call):
            child_how = ("decorate" if how == "decorate" else "call") if child is node.func else ""
        elif isinstance(node, ast.Subscript) and how == "inherit":
            child_how = "inherit" if child is node.value else ""
        elif isinstance(node, _FUNCTIONS):
            child_how = "type" if child is node.returns else ""
        elif isinstance(node, (ast.arg, ast.AnnAssign)):
            child_how = "type" if child is node.annotation else ""
        else:
            child_how = down
        out.extend(_enter(child, scope, False, scope, child_how))
    return out


def _chain_base(node: ast.Attribute) -> ast.AST:
    base: ast.AST = node
    while isinstance(base, ast.Attribute):
        base = base.value
    return base


def _chain(node: ast.AST) -> list[str] | None:
    """The parts of `a.b.c` when `node` is a load-context dotted name that ends in a plain name, else None."""
    parts: list[str] = []
    cur = node
    if isinstance(node, ast.Attribute):
        if not isinstance(node.ctx, ast.Load):
            return None
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
    if not isinstance(cur, ast.Name) or not isinstance(cur.ctx, ast.Load):
        return None
    parts.append(cur.id)
    parts.reverse()
    return parts


def _super_chain(node: ast.Attribute) -> list[str] | None:
    """`["super", "a", "b"]` for the load-context `super().a.b`, else None."""
    if not isinstance(node.ctx, ast.Load):
        return None
    parts: list[str] = []
    cur: ast.AST = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if not (isinstance(cur, ast.Call) and isinstance(cur.func, ast.Name) and cur.func.id == "super"):
        return None
    parts.append("super")
    parts.reverse()
    return parts


def _is_receiver(head: str, scope: str, receivers: dict[str, set[str]]) -> bool:
    """Whether `head.x` is a receiver ref in `scope`: `self`, `cls`, `super`, or a parameter or local the scope (or the
    class holding the method) binds."""
    if head in _RECEIVER_HEADS or head in receivers.get(scope, ()):
        return True
    outer = scope.rpartition(".")[0]
    return outer != "" and head in receivers.get(outer, ())


def _note_ref(first: dict[tuple[str, str], tuple[int, str]], parts: list[str], node: ast.AST, scope: str, how: str,
              known: set[str], receivers: dict[str, set[str]], drops: _Drops) -> None:
    if parts[0] not in known and not (len(parts) > 1 and _is_receiver(parts[0], scope, receivers)):
        return
    name = ".".join(parts)
    if ident(name) is None:
        drops.counts["references"] += 1
        return
    key = (name, scope)
    line = drops.line(getattr(node, "lineno", 1))
    if key in first:
        seen_line, seen_how = first[key]
        first[key] = (min(line, seen_line), merge_how(seen_how, how))
    else:
        first[key] = (line, how)


# --- binds ---


def _receivers(binds: list[Bind]) -> dict[str, set[str]]:
    """`scope -> the parameter and local names` the binds give, for the receiver refs."""
    out: dict[str, set[str]] = {}
    for b in binds:
        if b.how in ("param", "local"):
            out.setdefault(b.owner, set()).add(b.name)
    return out


class _Binds:
    """The binds of one file, each kept once; a name or type that `ident` refuses is dropped and counted."""

    def __init__(self, drops: _Drops) -> None:
        self.drops = drops
        self.rows: dict[tuple[str, str, str, str], Bind] = {}

    def put(self, owner: str, name: str, written: str | None, how: str, line: int, args: tuple[str, ...] = ()) -> None:
        """Add `Bind(owner, name, <written>, args, how, line)` when `written` is a type name (None gives nothing)."""
        if written is None:
            return
        if ((owner != "" and ident(owner) is None) or ident(name) is None or "." in name or ident(written) is None
                or any(ident(a) is None for a in args)):
            self.drops.counts["binds"] += 1
            return
        self.rows.setdefault((owner, name, written, how), Bind(owner, name, written, args, how, self.drops.line(line)))


def _binds(tree: ast.Module, drops: _Drops) -> list[Bind]:
    """The binds of the top-level functions and of the top-level classes (their annotated names and their methods)."""
    binds = _Binds(drops)
    for stmt in tree.body:
        if isinstance(stmt, _FUNCTIONS):
            _function_binds(stmt, stmt.name, "", binds)
        elif isinstance(stmt, ast.ClassDef):
            for member in stmt.body:
                if isinstance(member, ast.AnnAssign) and isinstance(member.target, ast.Name):
                    held = collection_of(member.annotation)  # `list[T]`: the collection, with `T` as its one argument
                    if held is not None:
                        binds.put(stmt.name, member.target.id, held[0], "field", member.lineno, (held[1],))
                    else:
                        binds.put(stmt.name, member.target.id, annotated_name(member.annotation), "field", member.lineno)
                elif isinstance(member, _FUNCTIONS):
                    _function_binds(member, f"{stmt.name}.{member.name}", stmt.name, binds)
    return list(binds.rows.values())


def _function_binds(fn: ast.FunctionDef | ast.AsyncFunctionDef, owner: str, cls: str, binds: _Binds) -> None:
    """`fn`'s parameter, return, local and (when it is a method of `cls`) field binds. A nested function or class is not
    entered: its names belong to no definition the index knows."""
    params = [*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs]
    typed: dict[str, str | None] = {}
    for arg in params:
        written = annotated_name(arg.annotation)
        typed[arg.arg] = written
        binds.put(owner, arg.arg, written, "param", arg.lineno)
    binds.put(owner, "return", annotated_name(fn.returns), "return", fn.lineno)
    me = params[0].arg if cls and params else None  # `self`, whatever it is called
    in_init = fn.name == "__init__"
    stack: list[ast.AST] = list(reversed(fn.body))
    while stack:
        node = stack.pop()
        if isinstance(node, (*_FUNCTIONS, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(node, ast.AnnAssign):
            _annotated_assign(node, owner, cls, me, binds)
        elif isinstance(node, ast.Assign):
            _assign(node, owner, cls, me, in_init, typed, binds)
        stack.extend(reversed(list(ast.iter_child_nodes(node))))


def _is_member(target: ast.AST, me: str | None) -> bool:
    """Whether `target` is `<self>.x`."""
    return me is not None and isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == me


def _annotated_assign(node: ast.AnnAssign, owner: str, cls: str, me: str | None, binds: _Binds) -> None:
    written = annotated_name(node.annotation)
    if isinstance(node.target, ast.Name):
        binds.put(owner, node.target.id, written, "local", node.lineno)
    elif cls and isinstance(node.target, ast.Attribute) and _is_member(node.target, me):
        binds.put(cls, node.target.attr, written, "field", node.lineno)


def _assign(node: ast.Assign, owner: str, cls: str, me: str | None, in_init: bool, typed: dict[str, str | None],
            binds: _Binds) -> None:
    value = node.value
    built = dotted(value.func) if isinstance(value, ast.Call) else None
    for target in node.targets:
        if isinstance(target, ast.Name):
            binds.put(owner, target.id, built, "local", node.lineno)
        elif cls and isinstance(target, ast.Attribute) and _is_member(target, me):
            if built is not None:
                binds.put(cls, target.attr, built, "field", node.lineno)
            elif in_init and isinstance(value, ast.Name):
                binds.put(cls, target.attr, typed.get(value.id), "field", node.lineno)
