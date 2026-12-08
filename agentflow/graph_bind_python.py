"""K9c-py's Python annotation reader: the type an annotation means, for `graph_python`'s binds.

`annotated_type` reads one annotation expression and never evaluates, imports or resolves anything. It looks through
`Optional[T]`, `typing.Optional[T]`, `T | None`, `None | T` and `Annotated[T, ...]`, at most `UNWRAP_MAX` wrappers deep
(an annotation nested deeper gives no type, so a hostile file costs a loop of five steps and not a deep recursion), and
through a string annotation that is a plain dotted name. Any other shape (`list[T]`, `Union[A, B]`, a call) gives none.

`read` (below) is the wiring pass: the FastAPI providers a function's parameters name, the entity classes and the calls that
query them, each gated by `graph_bind`'s tables and the file's imports.

It uses the standard library, `graph_bind` and `graph_model` only: the worker process imports it with `graph_python`.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from agentflow.graph_bind import (
    ENTITY_BASES,
    ENTITY_COLUMNS,
    ENTITY_TABLES,
    PROVIDERS,
    QUERY_FUNCTIONS,
    SESSION_METHODS,
    SESSIONS,
    TABLENAME,
    gated,
    merge_how,
)
from agentflow.graph_model import TABLE_NAME, Bind, Import, Ref, Wire, ident

UNWRAP_MAX = 4  # `Optional`, `Annotated` and `| None` layers read through before giving up
_DOTTED = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")
_OPTIONAL = "Optional"
_ANNOTATED = "Annotated"
_TABLENAME = TABLENAME["python"]


def dotted(node: ast.AST | None) -> str | None:
    """`a.b.C` for a name or an attribute chain that ends in a plain name, else None. The text is not checked."""
    parts: list[str] = []
    cur = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if not isinstance(cur, ast.Name):
        return None
    parts.append(cur.id)
    parts.reverse()
    return ".".join(parts)


def _is_none(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def annotated_name(node: ast.expr | None) -> str | None:
    """The dotted name `annotated_type` reads out of `node`, before it is checked with `ident`: a name outside ASCII
    is returned as written, so the caller can count it as dropped. None for a shape that gives no name."""
    wrappers = 0
    while node is not None:
        if isinstance(node, ast.Constant):
            if isinstance(node.value, str) and _DOTTED.fullmatch(node.value):
                return node.value
            return None
        if isinstance(node, (ast.Name, ast.Attribute)):
            return dotted(node)
        wrappers += 1
        if wrappers > UNWRAP_MAX:
            return None
        if isinstance(node, ast.Subscript):
            head = dotted(node.value)
            last = head.rsplit(".", 1)[-1] if head else ""
            if last == _OPTIONAL:
                node = node.slice
            elif last == _ANNOTATED and isinstance(node.slice, ast.Tuple) and node.slice.elts:
                node = node.slice.elts[0]
            else:
                return None
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            if _is_none(node.right):
                node = node.left
            elif _is_none(node.left):
                node = node.right
            else:
                return None
        else:
            return None
    return None


_COLLECTIONS = frozenset({"list", "List", "set", "Set", "frozenset", "FrozenSet", "Sequence", "MutableSequence", "Collection",
                          "Iterable"})


def collection_of(node: ast.expr | None) -> tuple[str, str] | None:
    """`(collection, element)` of an annotation `list[T]` (or another name of `_COLLECTIONS`, or `typing.List[T]`) whose one
    element is a name `annotated_name` reads; None for any other shape. Both are returned as written, unchecked."""
    if not isinstance(node, ast.Subscript):
        return None
    head = dotted(node.value)
    last = head.rsplit(".", 1)[-1] if head else ""
    element = annotated_name(node.slice)
    return (last, element) if last in _COLLECTIONS and element is not None else None


def annotated_type(node: ast.expr | None) -> str | None:
    """The dotted name `T` that the annotation `node` means, or None (see the module docstring)."""
    return ident(annotated_name(node))


# --- wiring: FastAPI providers, entities and the calls that query them ---

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_SKIPPED = (*_FUNCTIONS, ast.ClassDef, ast.Lambda)  # a nested definition's names belong to no definition the index knows


@dataclass
class Wiring:
    """What `read` found: the refs, binds and wires to merge into the walker's, and how many records it dropped."""

    refs: list[Ref] = field(default_factory=list)
    binds: list[Bind] = field(default_factory=list)
    wires: list[Wire] = field(default_factory=list)
    dropped: int = 0  # records whose name `ident` refused (one count each, the caller writes the one note)


def read(tree: ast.Module, imports: Sequence[Import], binds: Sequence[Bind], line: Callable[[int | None], int]) -> Wiring:
    """The wiring of the Python module `tree`, from the walker's `imports` and `binds` (see the section's docstrings).

    Every gate is the library's own name bound by an import (`graph_bind.gated`); a project's own `Depends`, `select`
    or `Model` gives nothing, and neither does a library with no row. One pass over the top-level functions and the
    methods of the top-level classes, with an explicit stack; a name `ident` refuses is counted and its record left out."""
    reader = _Reader(imports, binds, line)
    for stmt in tree.body:
        if isinstance(stmt, _FUNCTIONS):
            reader.function(stmt, stmt.name, "")
        elif isinstance(stmt, ast.ClassDef):
            reader.entity(stmt)
            for member in stmt.body:
                if isinstance(member, _FUNCTIONS):
                    reader.function(member, f"{stmt.name}.{member.name}", stmt.name)
    return reader.finish()


class _Reader:
    def __init__(self, imports: Sequence[Import], binds: Sequence[Bind], line: Callable[[int | None], int]) -> None:
        self.imports = imports
        self.line = line
        self.dropped = 0
        self.refs: dict[tuple[str, str], Ref] = {}
        self.binds: dict[tuple[str, str, str, str], Bind] = {}
        self.wires: dict[tuple[str, str, str], Wire] = {}
        self.typed: dict[tuple[str, str], set[tuple[str, str]]] = {}  # (owner, name) -> {(type, how)}
        self.returns: dict[str, str] = {}  # a function's name -> its declared return type
        for b in binds:
            self.typed.setdefault((b.owner, b.name), set()).add((b.type, b.how))
            if b.how == "return" and "." not in b.owner:
                self.returns[b.owner] = b.type
        self.sqlalchemy = any(i.level == 0 and (i.module == "sqlalchemy" or i.module.startswith("sqlalchemy.")) for i in imports)

    def finish(self) -> Wiring:
        return Wiring(sorted(self.refs.values(), key=lambda r: r.line), list(self.binds.values()), list(self.wires.values()),
                      self.dropped)

    def gated(self, name: str | None) -> bool:
        return name is not None and gated("python", name, self.imports)

    # -- the records, each checked once --

    def ref(self, name: str, line: int | None, scope: str, how: str) -> None:
        at = self.line(line)
        seen = self.refs.get((name, scope))
        if seen is None:
            self.refs[(name, scope)] = Ref(name, at, scope, how)
        else:
            self.refs[(name, scope)] = Ref(name, min(at, seen.line), scope, merge_how(seen.how, how))

    def bind(self, owner: str, name: str, written: str, line: int | None) -> None:
        if ident(name) is None:
            self.dropped += 1
            return
        self.binds.setdefault((owner, name, written, "param"), Bind(owner, name, written, (), "param", self.line(line)))

    def wire(self, how: str, src: str, dst: str, line: int | None) -> None:
        if ident(src) is None or ident(dst) is None:
            self.dropped += 1
            return
        self.wires.setdefault((how, src, dst), Wire(how, src, dst, self.line(line)))

    # -- a definition --

    def function(self, fn: ast.FunctionDef | ast.AsyncFunctionDef, owner: str, cls: str) -> None:
        if ident(owner) is None:  # the walker already counted the definition itself
            return
        args = fn.args
        positional = [*args.posonlyargs, *args.args]
        defaults: list[ast.expr | None] = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
        for arg, default in [*zip(positional, defaults), *zip(args.kwonlyargs, args.kw_defaults)]:
            self.parameter(arg, default, owner)
        self.queries(fn, owner, cls, positional[0].arg if cls and positional else None)

    def provider(self, node: ast.AST | None) -> ast.Call | None:
        """`node` when it is a call of a gated `Depends` or `Security`."""
        if not isinstance(node, ast.Call):
            return None
        name = dotted(node.func)
        return node if name is not None and name.rsplit(".", 1)[-1] in PROVIDERS["python"] and self.gated(name) else None

    def annotation_provider(self, annotation: ast.expr | None) -> ast.Call | None:
        """The gated `Depends(...)` in the metadata of an `Annotated[T, ...]` annotation."""
        if not (isinstance(annotation, ast.Subscript) and isinstance(annotation.slice, ast.Tuple)):
            return None
        head = dotted(annotation.value)
        if head is None or head.rsplit(".", 1)[-1] != _ANNOTATED:
            return None
        return next((c for c in map(self.provider, annotation.slice.elts[1:]) if c is not None), None)

    def parameter(self, arg: ast.arg, default: ast.expr | None, owner: str) -> None:
        call = self.annotation_provider(arg.annotation) or self.provider(default)
        if call is None:
            return
        given = call.args[0] if call.args else next((k.value for k in call.keywords if k.arg == "dependency"), None)
        typ = annotated_type(arg.annotation)
        written = typ if given is None else dotted(given)  # `Depends()` depends on the annotation's own class
        if written is None:
            return
        if ident(written) is None:
            self.dropped += 1
            return
        self.ref(written, call.lineno, owner, "call")
        if given is None:
            return
        if arg.annotation is None:
            self.bind(owner, arg.arg, written, arg.lineno)
        elif typ is not None and typ != written and self.returns.get(written) != typ:
            self.wire("register", typ, written, call.lineno)

    # -- an entity class --

    def entity(self, node: ast.ClassDef) -> None:
        models = ENTITY_BASES["python"]
        if ident(node.name) is None:  # the walker already counted the definition itself
            return
        if any(n is not None and n.rsplit(".", 1)[-1] in models and self.gated(n) for n in map(dotted, node.bases)) \
                or (self.sqlalchemy and self.declarative(node)):
            self.wire("entity", node.name, node.name, node.lineno)
            self.table(node)

    def table(self, node: ast.ClassDef) -> None:
        """`__tablename__ = "orders"` in the body of an entity class: its table, only from a string literal that is a name."""
        for member in node.body:
            if isinstance(member, ast.Assign) and any(isinstance(t, ast.Name) and t.id == _TABLENAME for t in member.targets):
                value = member.value
            elif isinstance(member, ast.AnnAssign) and isinstance(member.target, ast.Name) and member.target.id == _TABLENAME:
                value = member.value
            else:
                continue
            if not (isinstance(value, ast.Constant) and isinstance(value.value, str)):
                return
            if TABLE_NAME.fullmatch(value.value) is None:
                self.dropped += 1
                return
            self.wire("table", node.name, value.value, member.lineno)
            return

    def declarative(self, node: ast.ClassDef) -> bool:
        """Whether the class body sets a table name or annotates a member `Mapped[...]` (gated from `sqlalchemy.orm`)."""
        for member in node.body:
            if isinstance(member, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id in ENTITY_TABLES["python"] for t in member.targets):
                return True
            if isinstance(member, ast.AnnAssign):
                if isinstance(member.target, ast.Name) and member.value is not None and member.target.id in ENTITY_TABLES["python"]:
                    return True
                head = dotted(member.annotation.value) if isinstance(member.annotation, ast.Subscript) else None
                if head is not None and head.rsplit(".", 1)[-1] in ENTITY_COLUMNS["python"] and self.gated(head):
                    return True
        return False

    # -- the calls that query an entity --

    def queries(self, fn: ast.FunctionDef | ast.AsyncFunctionDef, owner: str, cls: str, me: str | None) -> None:
        stack: list[ast.AST] = list(reversed(fn.body))
        while stack:
            node = stack.pop()
            if isinstance(node, _SKIPPED):
                continue
            if isinstance(node, ast.Call):
                self.query(node, owner, cls, me)
            stack.extend(reversed(list(ast.iter_child_nodes(node))))

    def query(self, call: ast.Call, owner: str, cls: str, me: str | None) -> None:
        name = dotted(call.func)
        if name is not None and name.rsplit(".", 1)[-1] in QUERY_FUNCTIONS["python"] and self.gated(name):
            target = dotted(call.args[0]) if call.args else None
            if target is not None:
                self.wire("query", owner, target, call.lineno)
            return
        if not (isinstance(call.func, ast.Attribute) and call.args):
            return
        kind = SESSION_METHODS["python"].get(call.func.attr)
        if kind is None or not any(self.is_session(t) for t in self.types_of(call.func.value, owner, cls, me)):
            return
        arg = call.args[0]
        if kind == "type":
            target = dotted(arg)
        elif isinstance(arg, ast.Call):
            target = dotted(arg.func)
        else:
            types = set(self.types_of(arg, owner, cls, me))
            target = next(iter(types)) if len(types) == 1 else None
        if target is not None:
            self.wire("query", owner, target, call.lineno)

    def types_of(self, node: ast.AST, owner: str, cls: str, me: str | None) -> list[str]:
        """The types the definition's binds give `node`: a parameter or local `x`, or a field `<self>.x` of its class."""
        if isinstance(node, ast.Name):
            return [t for t, how in self.typed.get((owner, node.id), ()) if how in ("param", "local")]
        if cls and me is not None and isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == me:
            return [t for t, how in self.typed.get((cls, node.attr), ()) if how == "field"]
        return []

    def is_session(self, written: str) -> bool:
        return written.rsplit(".", 1)[-1] in SESSIONS["python"] and self.gated(written)
