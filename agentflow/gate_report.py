"""The failed paths of a gate, read from its test report or, failing that, from its output tail.

Pure: it reads no file and no clock. Both inputs are untrusted (a report is a file the gate wrote, the tail is its
output), so a report that is too large or that declares a DOCTYPE or an ENTITY is never parsed, and every path found
is kept only when it is relative, free of `..`, tracked by git and matched by the gate's patterns."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Collection, Sequence
from pathlib import PurePosixPath

from agentflow.guards import path_matches

REPORT_MAX_BYTES = 16 * 1024 * 1024
MAX_FAILED_SHOWN = 20

_OUTPUT_PATH = re.compile(r"[\w./-]+\.\w+")
_FAILURE_TAGS = frozenset({"failure", "error"})


def failed_paths(report: bytes | None, tail: str, tracked: Collection[str], patterns: Sequence[str]) -> list[str]:
    """The tracked paths, matched by `patterns`, that a failed gate names: from its JUnit `report` when that holds
    any, else from its output `tail`. Ordered, each once, at most `gates.MAX_AFFECTED_PATHS`; never raises."""
    found = _from_report(report, tracked) if report and _readable(report) else []
    return _keep(found or _from_output(tail), tracked, patterns)


def _readable(report: bytes) -> bool:
    """False for a report over `REPORT_MAX_BYTES`, one with a NUL byte (UTF-16 and UTF-32 spell a DOCTYPE with NULs,
    which the search below would miss, and a JUnit report is ASCII-compatible text) or one that opens a DOCTYPE or an
    ENTITY, in any case."""
    if len(report) > REPORT_MAX_BYTES or b"\x00" in report:
        return False
    lowered = report.lower()
    return b"<!doctype" not in lowered and b"<!entity" not in lowered


def _from_report(report: bytes, tracked: Collection[str]) -> list[str]:
    """The `file` (or the longest tracked `classname` prefix) of each JUnit test case that has a failure or an error."""
    try:
        root = ET.fromstring(report)
    except (ET.ParseError, ValueError, RecursionError):
        return []
    out: list[str] = []
    for case in root.iter("testcase"):
        if not any(child.tag in _FAILURE_TAGS for child in case):
            continue
        file = case.get("file")
        if file:
            out.append(file)
            continue
        path = _from_classname(case.get("classname") or "", tracked)
        if path:
            out.append(path)
    return out


def _from_classname(classname: str, tracked: Collection[str]) -> str:
    """`a.b.c.Test` -> the longest `a/b/c.py` (or `a/b.py`, ...) that is tracked; empty when none is."""
    parts = classname.split(".")
    for count in range(len(parts), 0, -1):
        candidate = "/".join(parts[:count]) + ".py"
        if candidate in tracked:
            return candidate
    return ""


def _from_output(tail: str) -> list[str]:
    """Each `path.ext` token of `tail` (a `:line` or `::name` suffix is not part of it)."""
    return _OUTPUT_PATH.findall(tail)


def _keep(found: Sequence[str], tracked: Collection[str], patterns: Sequence[str]) -> list[str]:
    """`found`, made relative and normalized, in first-seen order and each once, without an absolute path, a path with
    a `..` part, one that is not tracked and one no pattern matches, cut to `gates.MAX_AFFECTED_PATHS`."""
    from agentflow.gates import MAX_AFFECTED_PATHS  # gates imports this module: a top-level import would be a cycle

    out: list[str] = []
    seen: set[str] = set()
    for raw in found:
        path = PurePosixPath(raw)
        if path.is_absolute() or ".." in path.parts:
            continue
        name = path.as_posix()
        if name in seen or name not in tracked or not any(path_matches(name, p) for p in patterns):
            continue
        seen.add(name)
        out.append(name)
        if len(out) == MAX_AFFECTED_PATHS:
            break
    return out
