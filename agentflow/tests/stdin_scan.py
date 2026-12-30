"""What a text-mode `subprocess` call in an engine module must not do. The rules read no file.

No module sends text to a child's stdin in text mode: Python writes stdin through a `TextIOWrapper`, which on Windows
turns `\\n` into `\\r\\n`; `run_fed` (`agentflow/stdin_bytes.py`) sends bytes. A `**` splat in a text-mode call counts
as feeding stdin, as it can carry `input`, unless the call also names `stdin=`, which `input` can't go with.

Every text-mode call names its `encoding`: without one Python decodes git's UTF-8 with the Windows code page.

They guard against a caller added by mistake: they follow import names, not values passed around at run time.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator, Mapping

CALLS = {"run", "Popen", "call", "check_call", "check_output"}
TEXT_MODE = ("text", "universal_newlines", "encoding", "errors")


def _off(node: ast.expr) -> bool:
    """A literal `False` or `None`."""
    return isinstance(node, ast.Constant) and (node.value is False or node.value is None)


def _names(tree: ast.AST) -> tuple[set[str], set[str]]:
    """The names `subprocess` is bound to in `tree`, and the names its calls are imported as."""
    modules, calls = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {a.asname or a.name for a in node.names if a.name == "subprocess"}
        elif isinstance(node, ast.ImportFrom) and node.module == "subprocess":
            calls |= {a.asname or a.name for a in node.names if a.name in CALLS}
    return modules, calls


def _pipes(node: ast.expr) -> bool:
    """The expression names `PIPE`, on its own or as one side of a condition."""
    return any((isinstance(n, ast.Attribute) and n.attr == "PIPE") or (isinstance(n, ast.Name) and n.id == "PIPE")
               for n in ast.walk(node))


def _feeds_text(call: ast.Call) -> bool:
    named = {kw.arg: kw.value for kw in call.keywords if kw.arg is not None}
    if not any(name in named and not _off(named[name]) for name in TEXT_MODE):
        return False
    if "input" in named and not _off(named["input"]):
        return True
    if "stdin" in named:
        return _pipes(named["stdin"])
    return any(kw.arg is None for kw in call.keywords)


def _no_encoding(call: ast.Call) -> bool:
    named = {kw.arg: kw.value for kw in call.keywords if kw.arg is not None}
    text = any(name in named and not _off(named[name]) for name in TEXT_MODE)
    return text and ("encoding" not in named or _off(named["encoding"]))


def _spawns(trees: Mapping[str, ast.AST]) -> Iterator[tuple[str, ast.Call]]:
    """Every `subprocess` call of `trees`, with its module's name."""
    for name, tree in trees.items():
        modules, calls = _names(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if (isinstance(func, ast.Name) and func.id in calls) or (
                    isinstance(func, ast.Attribute) and func.attr in CALLS
                    and isinstance(func.value, ast.Name) and func.value.id in modules):
                yield name, node


def stdin_hits(trees: Mapping[str, ast.AST]) -> list[str]:
    return [f"{name}:{node.lineno}: a text-mode subprocess call feeds stdin, which Windows rewrites "
            "(`\\n` becomes `\\r\\n`); use `agentflow.stdin_bytes.run_fed`, or send bytes"
            for name, node in _spawns(trees) if _feeds_text(node)]


def encoding_hits(trees: Mapping[str, ast.AST]) -> list[str]:
    return [f"{name}:{node.lineno}: a text-mode subprocess call names no encoding, so Windows decodes it with its code "
            "page; pass `encoding=\"utf-8\"` and an `errors` value"
            for name, node in _spawns(trees) if _no_encoding(node)]
