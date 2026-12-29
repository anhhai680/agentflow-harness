"""The `overrides` of a pnpm-workspace.yaml, and the rules that compare them with another side's.

Pure: the caller passes the file's bytes and the overrides read from them. The bytes are untrusted, so nothing is built
from them: only the parser's events are walked, and only the text of the top-level `overrides` is kept.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass

import yaml

from agentflow import untrusted

MAX_BYTES = 1 << 20
_MAX_DEPTH = 20  # open collections, the document's own mapping included
_MAX_ENTRIES = 2000
_MAX_TEXT_CHARS = 256  # of one key or value of `overrides`
_MAX_QUOTE_CHARS = 64
_VALUE_STYLES = (None, "'", '"')  # plain and quoted
_NULLS = ("", "~", "null", "Null", "NULL")
# PyYAML (YAML 1.1) ends a line at these and pnpm's parser may not, so the two could read different overrides
_ODD_BREAKS = re.compile(r"[\x85\u2028\u2029]|\r(?!\n)")


class WorkspaceFileError(ValueError):
    """Why a pnpm-workspace.yaml cannot be read. Its text is safe to show and holds no raw file content."""


@dataclass
class _Open:
    """A collection the walk is inside."""

    keys: set[str] | None  # the keys seen so far; None for a sequence
    overrides: bool = False  # it is the top-level `overrides`
    key: str | None = None  # the key whose value comes next


def read_overrides(data: bytes) -> dict[str, str]:
    """The `overrides` of a pnpm-workspace.yaml, each value as it is written. Raises WorkspaceFileError, whose text is
    safe to show."""
    if len(data) > MAX_BYTES:
        raise WorkspaceFileError(f"is larger than {MAX_BYTES} bytes")
    try:
        text = data.decode("utf-8-sig")
        if _ODD_BREAKS.search(text):
            raise WorkspaceFileError("holds a line break that YAML parsers read differently")
        return _walk(untrusted.yaml_events(text, MAX_BYTES))  # inside the `try`: it checks nothing before an event
    except UnicodeDecodeError:  # first: it is a `ValueError` too
        raise WorkspaceFileError("is not UTF-8 text") from None
    except untrusted.Refused as refused:
        raise WorkspaceFileError(str(refused)) from None
    except yaml.YAMLError:  # its text quotes the file
        raise WorkspaceFileError("is not valid YAML") from None


def _walk(events: Iterable[yaml.Event]) -> dict[str, str]:
    found: dict[str, str] = {}
    stack: list[_Open] = []
    documents = 0
    for event in events:
        if isinstance(event, yaml.DocumentStartEvent):
            documents += 1
            if documents > 1:
                raise WorkspaceFileError("holds more than one document")
        elif isinstance(event, yaml.CollectionEndEvent):
            stack.pop()
        elif isinstance(event, yaml.AliasEvent):
            raise WorkspaceFileError("holds a YAML alias")
        elif isinstance(event, yaml.NodeEvent):
            _node(event, stack, found)
    return found


def _node(event: yaml.NodeEvent, stack: list[_Open], found: dict[str, str]) -> None:
    """Judges one scalar or the start of one collection, by where it stands."""
    if event.anchor is not None:
        raise WorkspaceFileError("holds a YAML anchor")
    if event.tag is not None:
        raise WorkspaceFileError("holds an explicit YAML tag")
    if not stack:
        if not isinstance(event, yaml.MappingStartEvent):
            raise WorkspaceFileError("is not a mapping at the top level")
        stack.append(_Open(set()))
        return
    parent = stack[-1]
    if parent.keys is not None and parent.key is None:
        _key(event, parent)
        return
    key, parent.key = parent.key, None
    if parent.overrides:
        found[key] = _value(event)
        return
    overrides = len(stack) == 1 and key == "overrides"
    if overrides and not isinstance(event, yaml.MappingStartEvent):
        raise WorkspaceFileError("has an `overrides` that is not a mapping")
    if isinstance(event, yaml.CollectionStartEvent):
        if len(stack) >= _MAX_DEPTH:
            raise WorkspaceFileError(f"is nested deeper than {_MAX_DEPTH}")
        stack.append(_Open(set() if isinstance(event, yaml.MappingStartEvent) else None, overrides))


def _key(event: yaml.NodeEvent, parent: _Open) -> None:
    if not isinstance(event, yaml.ScalarEvent):
        raise WorkspaceFileError("has a key that is not a scalar")
    if event.style is None and event.value == "<<":
        raise WorkspaceFileError("holds a YAML merge key")
    if event.value in parent.keys:
        raise WorkspaceFileError("holds a duplicate key")
    parent.keys.add(event.value)
    parent.key = event.value
    if not parent.overrides:
        return
    if len(event.value) > _MAX_TEXT_CHARS:
        raise WorkspaceFileError(f"has an override key longer than {_MAX_TEXT_CHARS} characters")
    if len(parent.keys) > _MAX_ENTRIES:
        raise WorkspaceFileError(f"has more than {_MAX_ENTRIES} overrides")


def _value(event: yaml.NodeEvent) -> str:
    if (not isinstance(event, yaml.ScalarEvent) or event.style not in _VALUE_STYLES
            or (event.style is None and event.value in _NULLS)):
        raise WorkspaceFileError("has an override whose value is not a plain or quoted string")
    if len(event.value) > _MAX_TEXT_CHARS:
        raise WorkspaceFileError(f"has an override value longer than {_MAX_TEXT_CHARS} characters")
    return event.value


# --------------------------------------------------------------------------- the rules


def _quote(value: object) -> str:
    # anything but a string is not shown: the repr of a deeply nested value can raise
    return repr(value)[:_MAX_QUOTE_CHARS] if isinstance(value, str) else "not a string"


def problems(overrides: Mapping[str, str], resolutions: Mapping[str, object]) -> list[str]:
    """Each override `resolutions` lacks or gives another value, in the workspace file's order."""
    found = []
    for key, value in overrides.items():
        if key not in resolutions:
            found.append(f"{_quote(key)} is missing from resolutions")
        elif resolutions[key] != value:
            found.append(f"{_quote(key)} is {_quote(resolutions[key])} in resolutions, not {_quote(value)}")
    return found


def unchanged(head: Mapping[str, str], base: Mapping[str, str]) -> dict[str, str]:
    """The overrides the merge base holds and the head keeps with the same value."""
    return {key: value for key, value in base.items() if head.get(key) == value}


def foreign_change(head: Mapping[str, str], base: Mapping[str, str], targets: Collection[str]) -> str:
    """The first override added, removed or changed that names no target alone, as a reason; "" when there is none."""
    from agentflow.transitive_pin import _sole  # it imports this module

    for key in {**head, **base}:
        if head.get(key) == base.get(key) or _sole(key) in targets:
            continue
        change = "added" if key not in base else "removed" if key not in head else "changed"
        return (f"pnpm-workspace.yaml: the override {_quote(key)} was {change}: "
                "its key names, or may name, another package")
    return ""
