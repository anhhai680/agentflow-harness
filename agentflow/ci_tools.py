"""Which tool versions CI states, read from workflow files. Pure: it is given the workflows' text and a `read` that
returns a base-branch file's text or None, and it runs nothing. The text is untrusted: a value that is not a plain
version states nothing."""

from __future__ import annotations

import json
import posixpath
import re
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import yaml

from agentflow import untrusted
from agentflow.detect import MAX_BYTES, MAX_JOBS, MAX_STEPS, UNPARSABLE

_PLAIN = re.compile(r"v?([0-9]{1,9}(?:\.[0-9]{1,9}){0,2})(?:\.x)?")
_ACTIONS = {  # action: (tool, its version input, its version-file input)
    "actions/setup-node": ("node", "node-version", "node-version-file"),
    "actions/setup-python": ("python", "python-version", "python-version-file"),
    "actions/setup-go": ("go", "go-version", "go-version-file"),
    "astral-sh/setup-uv": ("uv", "version", "version-file"),
    "pnpm/action-setup": ("pnpm", "version", None),
}
_TOOL_VERSIONS = {"node": ("nodejs", "node"), "python": ("python",), "go": ("golang", "go"), "uv": ("uv",)}


@dataclass(frozen=True)
class Stated:
    tool: str  # "node", "python", "go", "uv" or "pnpm"
    version: str  # numeric parts only: "22", "3.12"
    file: str


def plain(value: object) -> str | None:
    """The numeric parts of a plain version (one to three, with an optional `v` and trailing `.x`), else None. A float
    is refused: YAML reads `3.10` as `3.1`."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    if isinstance(value, int) and not 0 <= value < 10 ** 9:
        return None
    found = _PLAIN.fullmatch(str(value).strip())
    return found.group(1) if found else None


def _all_plain(value: object) -> list[str]:
    """The versions of an input with one version a line; none when any line is not plain."""
    parts = [ln for ln in value.splitlines() if ln.strip()] if isinstance(value, str) else [value]
    versions = [v for v in map(plain, parts) if v is not None]
    return versions if len(versions) == len(parts) else []


def _mapping(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _json(text: str | None) -> dict:
    try:
        return _mapping(json.loads(text)) if text is not None else {}
    except UNPARSABLE:
        return {}


def manager_pin(text: str | None, manager: str) -> str | None:
    """The version that `packageManager` of this `package.json` text pins for `manager` (as written, without its
    hash), else None."""
    value = _json(text).get("packageManager")
    if not isinstance(value, str) or not value.startswith(f"{manager}@"):
        return None
    return value[len(manager) + 1:].split("+")[0]


def _from_file(tool: str, path: str, read: Callable[[str], str | None]) -> list[str]:
    """The versions the version file at `path` states for `tool`; a path that leaves the repository is not read."""
    if path.startswith(("/", "~")) or "\\" in path or "\0" in path or ".." in path.split("/"):
        return []
    name = posixpath.normpath(path)
    text = read(name)
    if text is None:
        return []
    base = posixpath.basename(name)
    if base == "package.json":
        data = _json(text)
        value = _mapping(data.get("volta")).get("node") or _mapping(data.get("engines")).get("node")
        return _all_plain(value) if tool == "node" else []
    if base in ("go.mod", "go.work"):
        found = (re.search(r"^toolchain[ \t]+go(\S+)", text, re.MULTILINE)
                 or re.search(r"^go[ \t]+(\S+)", text, re.MULTILINE))
        return _all_plain(found.group(1)) if found else []
    if base.endswith(".toml"):  # its `required-version` is uv's own: it states no other tool's version
        if tool != "uv":
            return []
        try:
            data = tomllib.loads(text)
        except UNPARSABLE:
            return []
        value = data.get("required-version") or _mapping(_mapping(data.get("tool")).get("uv")).get("required-version")
        return _all_plain(value)
    lines = [words for words in (ln.split("#", 1)[0].split() for ln in text.splitlines()) if words]
    if base == ".tool-versions":
        lines = [words[1:2] for words in lines if words[0] in _TOOL_VERSIONS.get(tool, ())]
    return _all_plain("\n".join(" ".join(words) for words in lines))


def _steps(text: str) -> list[dict]:
    """The steps of one workflow; none when it can't be parsed or passes `detect`'s job and step limits."""
    try:
        workflow = untrusted.parse_yaml(text, MAX_BYTES, merge_limit=False, value_limits=False)
    except (untrusted.Refused, yaml.YAMLError):
        return []
    jobs = _mapping(_mapping(workflow).get("jobs"))
    lists = [job["steps"] for job in jobs.values() if isinstance(job, dict) and isinstance(job.get("steps"), list)]
    if len(jobs) > MAX_JOBS or sum(map(len, lists)) > MAX_STEPS:
        return []
    return [step for steps in lists for step in steps if isinstance(step, dict)]


def _step_versions(step: dict, read: Callable[[str], str | None]) -> tuple[str, list[str]]:
    uses = step.get("uses")
    action = _ACTIONS.get(uses.split("@")[0].lower()) if isinstance(uses, str) else None
    if action is None:
        return "", []
    tool, key, file_key = action
    options = _mapping(step.get("with"))
    if key in options:
        return tool, _all_plain(options[key])
    if file_key and isinstance(options.get(file_key), str):
        return tool, _from_file(tool, options[file_key], read)
    if tool == "pnpm":
        return tool, _all_plain(manager_pin(read("package.json"), "pnpm"))
    return tool, []


def stated(workflows: Mapping[str, str], read: Callable[[str], str | None]) -> list[Stated]:
    """The tool versions the setup actions of `workflows` (path: text) state, in order and without repeats."""
    found: dict[Stated, None] = {}
    for file, text in workflows.items():
        for step in _steps(text):
            tool, versions = _step_versions(step, read)
            found.update(dict.fromkeys(Stated(tool, version, file) for version in versions))
    return list(found)


def differs(local: str, versions: Sequence[Stated]) -> Stated | None:
    """The first stated version when `local` matches none of them, comparing only the parts CI states; else None."""
    have = local.split(".")
    for entry in versions:
        parts = entry.version.split(".")
        if have[:len(parts)] == parts:
            return None
    return versions[0] if versions else None
