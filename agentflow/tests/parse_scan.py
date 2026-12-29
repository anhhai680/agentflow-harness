"""Only `untrusted.py` parses YAML or a date. The rules read no file.

`trees` maps a path relative to `agentflow/` (`lanes.py`) to its parsed tree; names with a `/` are not scanned.

YAML is an allow list, so a parsing function nobody thought of is refused too. This guards against a caller added by
mistake: it follows import names, not values passed around at run time.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator, Mapping

from host_seam_scan import string_value

PARSER = "untrusted.py"
# What another module may name from `yaml`, beside the classes whose names end in one of the suffixes.
YAML_ALLOWED = {"YAMLError", "dump", "safe_dump", "SafeDumper", "nodes"}
YAML_CLASS_SUFFIXES = ("Node", "Event")
YAML_MODULES = {"yaml", "yaml.nodes"}
# One call of this function each: the shipped defaults, and text that `user_seed.py` has just rendered.
ONE_CALL = {"config.py": "safe_load", "user_seed.py": "safe_load"}
# The files that may pass a literal False for a limit of `parse_yaml`.
_BOTH_OFF = {"hitl.py", "backlog_file.py", "detect.py", "ci_tools.py"}
LIMITS_OFF = {"merge_limit": _BOTH_OFF, "value_limits": _BOTH_OFF | {"detect_gitlab.py"}}
# The function of `untrusted` to use instead; `parse_yaml` for a name that isn't listed.
INSTEAD = {"compose": "compose_yaml", "compose_all": "compose_yaml", "parse": "yaml_events", "scan": "yaml_events"}
DATES = "untrusted.iso_date or untrusted.iso_datetime"

Hit = tuple[int, str, str]  # line, what was found, what to use


def _instead(name: str = "") -> str:
    return f"untrusted.{INSTEAD.get(name, 'parse_yaml')}"


def _allowed(name: str) -> bool:
    return name in YAML_ALLOWED or name.endswith(YAML_CLASS_SUFFIXES)


def _is_yaml(module: str) -> bool:
    return module == "yaml" or module.startswith("yaml.")


def _yaml_names(tree: ast.AST) -> set[str]:
    """The names `yaml` is bound to anywhere in `tree`, function bodies included."""
    return {a.asname or "yaml" for node in ast.walk(tree) if isinstance(node, ast.Import) for a in node.names
            if a.name == "yaml" or (_is_yaml(a.name) and not a.asname)}


def _parse_yaml_names(tree: ast.AST) -> set[str]:
    """`parse_yaml` and the names it is imported as."""
    return {"parse_yaml"} | {a.asname for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                             for a in node.names if a.name == "parse_yaml" and a.asname}


def _import_hits(node: ast.AST) -> Iterator[Hit]:
    if isinstance(node, ast.Import):
        for alias in node.names:
            if _is_yaml(alias.name) and alias.name not in YAML_MODULES:
                yield node.lineno, f"import {alias.name}", _instead()
    elif isinstance(node, ast.ImportFrom):
        module = node.module or ""
        for alias in node.names:
            if node.level == 0 and _is_yaml(module):
                if module not in YAML_MODULES or not _allowed(alias.name):
                    yield node.lineno, f"from {module} import {alias.name}", _instead(alias.name)
            elif alias.name == "yaml":  # another module's `yaml`, bound under a name `_yaml_names` doesn't see
                yield node.lineno, "yaml imported through another module", _instead()


def _call_hits(path: str, node: ast.Call, parsers: set[str]) -> Iterator[Hit]:
    func = node.func
    name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""
    if name in ("import_module", "__import__") and node.args and _is_yaml(string_value(node.args[0]) or ""):
        yield node.lineno, f"{name} of yaml", _instead()
    # the function called, or the one `partial` and its like are handed to call
    reaches_parse_yaml = any((isinstance(n, ast.Attribute) and n.attr == "parse_yaml")
                             or (isinstance(n, ast.Name) and n.id in parsers) for n in (func, *node.args[:1]))
    for keyword in node.keywords:
        if keyword.arg is None and reaches_parse_yaml:
            yield node.lineno, "** passed to parse_yaml", _instead()
        elif keyword.arg in LIMITS_OFF:  # on any call, so a wrapper can't turn one off either
            value = keyword.value.value if isinstance(keyword.value, ast.Constant) else None
            if value is not True and not (value is False and path in LIMITS_OFF[keyword.arg]):
                yield node.lineno, f"{keyword.arg} turned off", _instead()


def _excepted(path: str, tree: ast.AST, names: set[str]) -> ast.AST | None:
    """The function node of the one call `path` may make: the first in the file. A reference that isn't called is not
    excepted, as it could be called any number of times."""
    calls = [node.func for node in ast.walk(tree) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Attribute) and node.func.attr == ONE_CALL.get(path)
             and isinstance(node.func.value, ast.Name) and node.func.value.id in names]
    return min(calls, key=lambda f: (f.lineno, f.col_offset), default=None)


def _file_hits(path: str, tree: ast.AST) -> Iterator[Hit]:
    names, parsers = _yaml_names(tree), _parse_yaml_names(tree)
    excepted = _excepted(path, tree, names)
    bases = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    for node in ast.walk(tree):
        yield from _import_hits(node)
        if isinstance(node, ast.Call):
            yield from _call_hits(path, node, parsers)
        elif isinstance(node, ast.Name) and node.id in names and id(node) not in bases:
            yield node.lineno, "yaml used as a plain value", _instead()
        elif isinstance(node, ast.Attribute):
            if node.attr == "fromisoformat":
                yield node.lineno, "fromisoformat", DATES
            elif node.attr == "yaml":
                yield node.lineno, "an attribute called yaml", _instead()
            elif (isinstance(node.value, ast.Name) and node.value.id in names and not _allowed(node.attr)
                  and node is not excepted):
                yield node.lineno, f"yaml.{node.attr}", _instead(node.attr)


def parse_hits(trees: Mapping[str, ast.AST]) -> list[str]:
    """One line for each use that is refused; empty when there is none."""
    return [f"agentflow/{path}:{line}: {what}: use {use}"
            for path, tree in trees.items() if "/" not in path and path != PARSER
            for line, what, use in sorted(_file_hits(path, tree))]
