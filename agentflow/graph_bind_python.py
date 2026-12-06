"""K9c-py's Python annotation reader: the type an annotation means, for `graph_python`'s binds.

`annotated_type` reads one annotation expression and never evaluates, imports or resolves anything. It looks through
`Optional[T]`, `typing.Optional[T]`, `T | None`, `None | T` and `Annotated[T, ...]`, at most `UNWRAP_MAX` wrappers deep
(an annotation nested deeper gives no type, so a hostile file costs a loop of five steps and not a deep recursion), and
through a string annotation that is a plain dotted name. Any other shape (`list[T]`, `Union[A, B]`, a call) gives none.

It uses the standard library and `graph_model` only: the worker process imports it with `graph_python`.
"""

from __future__ import annotations

import ast
import re

from agentflow.graph_model import ident

UNWRAP_MAX = 4  # `Optional`, `Annotated` and `| None` layers read through before giving up
_DOTTED = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")
_OPTIONAL = "Optional"
_ANNOTATED = "Annotated"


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


def annotated_type(node: ast.expr | None) -> str | None:
    """The dotted name `T` that the annotation `node` means, or None (see the module docstring)."""
    return ident(annotated_name(node))
