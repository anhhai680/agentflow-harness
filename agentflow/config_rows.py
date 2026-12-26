"""The read-only rows of the Settings page: one for every key the form has no field for (spec settings-coverage
§2-§3, contract C1). A key no `Locked` entry matches gets a row too, in "Other settings", so none is left out.

A row never carries a value the user's own file sets: that file's text is never sent. Pure: it reads no file."""
from __future__ import annotations

import datetime
import math
from collections.abc import Collection, Sequence
from typing import Any

import yaml

from agentflow import config_keys, layers
from agentflow.config_keys import Locked

BLOCK_MAX = 8 * 1024  # bytes of YAML text in one `block`
_CUT = "# cut: the value is longer than 8 KB"
# The user file's blocks: whichever layer sets them, they are no row on the repository's page.
_PERSONAL = frozenset({"github", "azure_devops", "github_enterprise", "gitlab", "gitlab_enterprise", "power",
                       "workspace"})
OTHER = "Other settings"
_UNDECIDED = "No form field yet: nobody has decided how the Settings page treats this key."

Key = tuple[str, ...]


class _Dumper(yaml.SafeDumper):
    def ignore_aliases(self, data: Any) -> bool:  # an alias is written out: a block is read on its own
        return True


def _decide(key: Key, extra: Sequence[Locked]) -> Locked | None:
    """`config_keys.decision`, then the entries that hold for this repository only."""
    found = config_keys.decision(key)
    if found is not None:
        return found
    return next((entry for entry in extra if config_keys.matches(entry.key, key)), None)


def _named(text: str, entry: Locked, key: Key) -> str:
    """`text` with `<name>` replaced by the segment the first `*` of `entry` matched."""
    parts = entry.key.split(".")
    return text.replace("<name>", key[parts.index("*")]) if "*" in parts else text


def _lookup(data: Any, key: Key) -> tuple[bool, Any]:
    """The value at `key`, whose segments are the YAML's keys as text."""
    for part in key:
        if not isinstance(data, dict):
            return False, None
        name = part if part in data else next((k for k in data if str(k) == part), None)
        if name not in data:
            return False, None
        data = data[name]
    return True, data


def _layers_of(origins: dict, key: Key) -> list[str]:
    """The layers that set `key`, an entry of it, or a whole value that holds it."""
    found = []
    for leaf, origin in origins.items():
        leaf = tuple(str(part) for part in leaf)
        n = min(len(leaf), len(key))
        if leaf[:n] == key[:n]:
            found.append(origin)
    return found


def _cut(text: str) -> str:
    """`text`, or its start and a line that says it was cut, at most `BLOCK_MAX` bytes of UTF-8. The cut is at a line
    end unless the line is itself too long, and never inside a character."""
    data = text.encode("utf-8", "replace")
    if len(data) <= BLOCK_MAX:
        return text
    room = BLOCK_MAX - len(_CUT) - 2  # a line break before the last line and after it
    start = data.rfind(b"\n", 0, room) + 1
    end = data.find(b"\n", room)
    whole = (len(data) if end < 0 else end) - start <= room  # the line the limit falls in fits a block by itself
    head = data[:start if start and whole else room].decode("utf-8", "ignore")
    return f"{head.rstrip(chr(10))}\n{_CUT}\n"


def _scalar(value: Any) -> Any:
    """A scalar as JSON carries it: one it can't (a date, `.inf`) is sent as its YAML text."""
    if value is None or isinstance(value, (bool, int, str)) or isinstance(value, float) and math.isfinite(value):
        return value
    if isinstance(value, (datetime.date, float, bytes)):
        return yaml.safe_dump(value).removesuffix("\n...\n").strip()
    return str(value)


def _shown(value: Any) -> tuple[Any, str | None, int | None]:
    """`(value, block, entries)` of a set row."""
    if isinstance(value, dict) or isinstance(value, list) and any(isinstance(v, (dict, list)) for v in value):
        text = yaml.dump(value, Dumper=_Dumper, sort_keys=False, allow_unicode=True, default_flow_style=False)
        return None, _cut(text), len(value)
    if isinstance(value, list):
        return [_scalar(v) for v in value], None, None
    return _scalar(value), None, None


def _row(key: Key, entry: Locked | None, label: str, why: str, **given: Any) -> dict:
    return {"key": list(key), "label": label, "why": why, "state": "unset", "value": None, "block": None,
            "entries": None, "present": False, "source": "unset", "help": "",
            "change": entry.change if entry else "git", "decided": entry is not None, **given}


def _entry_row(key: Key, entry: Locked | None) -> tuple[str, str, str]:
    """`(section, label, why)` of the row of `key`."""
    if entry is None:
        return OTHER, ".".join(key), _UNDECIDED
    return _named(entry.section, entry, key), _named(entry.label, entry, key), entry.why


def _row_keys(merged: dict, fields: Collection[Key], extra: Sequence[Locked]) -> dict[Key, Locked | None]:
    """Every row the merged config needs, in its order: the part of each leaf's path an entry matches, or the leaf."""
    patterns = [entry.key.split(".") for entry in (*config_keys.LOCKED, *extra)]

    def holds_more(key: Key) -> bool:
        """An empty map above a field or an entry says nothing of its own."""
        return any(f[:len(key)] == key and len(f) > len(key) for f in fields) or any(
            len(p) > len(key) and all(a in ("*", b) for a, b in zip(p, key, strict=False)) for p in patterns)

    found: dict[Key, Locked | None] = {}
    for leaf in layers.leaf_keys(merged):
        key = tuple(str(part) for part in leaf)
        if key[0] in _PERSONAL or any(key[:n] in fields for n in range(1, len(key) + 1)):
            continue
        entry = _decide(key, extra)
        if entry is not None:
            found[key[:entry.key.count(".") + 1]] = entry
        elif not (_lookup(merged, key)[1] == {} and holds_more(key)):
            found[key] = None
    return found


def mapping(value: Any) -> dict:
    """`value`, or an empty mapping when it is none: a pack that does not load may hold anything at a block."""
    return value if isinstance(value, dict) else {}


def missing_block(project: dict, key: Key) -> str | None:
    """The workflow block a field at `key` would leave incomplete: a pack that writes its own phases gets none of
    the engine's `layers.WORKFLOW_KEYS` blocks, so one key alone would be all there is of it."""
    if len(key) > 1 and key[0] in layers.WORKFLOW_KEYS and layers.owns_workflow(project) and project.get(key[0]) is None:
        return key[0]
    return None


def field_keys(sections: list[dict]) -> set[Key]:
    """The keys the sections have a field for."""
    return {tuple(field["key"]) for section in sections for field in section["fields"]}


def repo_rows(project: dict, merged: dict, origins: dict, comments: dict[Key, str], fields: Collection[Key], *,
              extra: Sequence[Locked] = (), unset: bool = True) -> dict[str, list[dict]]:
    """The repository page's rows, by section title, in the order of `LOCKED`, the undecided ones last. `project` is
    the pack file, `merged` and `origins` the layered config, `comments` each key's line comment (never the user
    file's) and `fields` the keys the page has a field for. `extra` holds decisions for this repository only.
    `unset=False` leaves out what no layer sets (a pack that did not load)."""
    decisions = (*config_keys.LOCKED, *extra)
    keys = _row_keys(merged, fields, extra)
    if unset:
        for entry in decisions:
            key = tuple(entry.key.split("."))
            covered = any(key[:n] in fields for n in range(1, len(key) + 1))
            if "*" not in key and key[0] not in _PERSONAL and not covered and key not in keys:
                keys[key] = entry
    order = {entry: i for i, entry in enumerate(decisions)}
    out: dict[str, list[dict]] = {}
    for key, entry in sorted(keys.items(), key=lambda item: order.get(item[1], len(order))):
        section, label, why = _entry_row(key, entry)
        row = _row(key, entry, label, why)
        present, value = _lookup(merged, key)
        if present and (value is not None or _lookup(project, key)[0]):
            row["present"] = _lookup(project, key)[0]
            row["help"] = comments.get(key, "")
            setters = _layers_of(origins, key)
            if "user" in setters:
                row.update(state="hidden", source="user", change="user")  # `present` stays what the pack says
            else:
                value, block, entries = _shown(value)
                source = max(setters, key=lambda o: {"engine": 0, "project": 2}.get(o, 1), default="engine")
                row.update(state="set", source=source, value=value, block=block, entries=entries)
        out.setdefault(section, []).append(row)
    return out


def user_rows(data: dict, fields: Collection[Key]) -> dict[str, list[dict]]:
    """Your settings' rows, by section title: one for every personal key with no field. It says whether the file
    sets the key, never what to."""
    out: dict[str, list[dict]] = {}
    for pattern in layers.USER_KEYS:
        parts = tuple(pattern.split("."))
        for key in _matching(data, parts) if "*" in parts else [parts]:  # `*`: one row per key the file sets
            if any(key[:n] in fields for n in range(1, len(key) + 1)):
                continue
            entry = _decide(key, ())
            section, label, why = _entry_row(key, entry)
            if entry is not None and entry.user_section:
                section = entry.user_section
            row = _row(key, entry, label, why, change="user")
            if _lookup(data, key)[0]:
                row.update(state="hidden", source="user", present=True)
            out.setdefault(section, []).append(row)
    return out


def _matching(data: Any, parts: Key) -> list[Key]:
    """Every key `data` sets that has the shape `parts`."""
    if not parts:
        return [()]
    if not isinstance(data, dict):
        return []
    names = data if parts[0] == "*" else [name for name in data if name == parts[0]]
    return [(str(name), *key) for name in names for key in _matching(data[name], parts[1:])]
