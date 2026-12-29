"""Part of `config_validate`: the helpers the checks share. Imports only `config`, `layers`, `token_store` and the stdlib, so every check may import it."""
from __future__ import annotations

import functools
import posixpath
import shutil
import unicodedata
from typing import Any

from agentflow import layers, token_store
from agentflow.config import Config, GRAPH_PATTERN_MAX, Step, _join, for_lane


def _keychain_problem(use: str) -> str:
    """Why `keychain` cannot be a token source on this machine, ending with the sources to `use` instead, or ""."""
    tool = token_store.keychain_tool()
    if tool is None:
        where = "native Windows" if token_store.platform_name() == "win32" else "this platform"
        return f"keychain is not supported on {where}; use {use}"
    if shutil.which(tool) is None:
        return f"keychain needs `{tool}` on PATH, and it is missing; use {use}"
    return ""


def _graph_pattern_problem(pattern: str) -> str:
    """Why a `graph.exclude` pattern is refused, or "". A pattern is relative to the repository: it is never absolute and
    never names a parent directory, so it can only ever narrow the index of the checkout."""
    if not pattern.strip():
        return "must not be empty"
    if len(pattern) > GRAPH_PATTERN_MAX:
        return f"must be at most {GRAPH_PATTERN_MAX} characters"
    if "\n" in pattern or "\0" in pattern:
        return "must be one line"
    if pattern.startswith("/"):
        return "must be relative to the repository, not an absolute path"
    if ".." in pattern.split("/"):
        return "must not contain a `..` segment"
    return ""


def _label_problem(label: str) -> bool:
    """True when `label` cannot be a GitHub label agentflow passes to `gh` (\"\" is fine: it means off)."""
    return len(label) > 50 or "\n" in label or "," in label or label.startswith("-")


def _same_label(a: str, b: str) -> bool:
    """GitHub compares label names without case."""
    return unicodedata.normalize("NFC", a).casefold() == unicodedata.normalize("NFC", b).casefold()


def _bad_source_path(path: str) -> bool:
    """A `work_source.path` that is empty, absolute or has a `..` segment (the lexical check; symlinks are another)."""
    return not path or posixpath.isabs(path) or ".." in posixpath.normpath(path).split("/")


@functools.cache
def _engine_lanes() -> frozenset[str]:
    """The lanes the engine's defaults name (parsed once)."""
    return frozenset(layers.base_layers(None)[0].data["lanes"])


def _inherited_lane(cfg: Config, path: str, lane: str) -> bool:
    """True when the step at `path` is one of the engine's default steps and `lane` is one of the engine's lanes: a pack
    that leaves the lane out never runs it, and has not written the step, so there is nothing for it to fix."""
    parts = path.split(".")
    if len(parts) < 3 or parts[0] != "phases" or not parts[2].startswith("steps"):
        return False
    return layers.origin_of(cfg.layer_origins, f"phases.{parts[1]}.steps") == "engine" and lane in _engine_lanes()


def _lane_step_ids(steps: list[Step], lane: str) -> set[str]:
    """The ids of the steps a run of `lane` walks, nested steps (a group's, a `repeat`'s) included."""
    ids: set[str] = set()
    for step in for_lane(steps, lane):
        ids.add(step.id)
        ids |= _lane_step_ids(step.steps, lane)
    return ids


def _walk_steps(steps: list[Step]):
    """Every step of a phase, nested groups and `review` steps included."""
    for step in steps:
        yield step
        if step.review is not None:
            yield from _walk_steps([step.review])
        yield from _walk_steps(step.steps)


def _lane_finish_syncs(cfg: Config, lane: str) -> bool:
    """Whether a run of `lane` walks a `finish` step that has a `sync:` sub-step."""
    return any(step.type == "finish" and step.sync is not None
               for phase in cfg.phases.values()
               for step in _walk_steps(for_lane(phase.steps, lane)))


def _all_step_ids(steps: list[Step]) -> set[str]:
    ids: set[str] = set()
    for step in steps:
        ids.add(step.id)
        ids |= _all_step_ids(step.steps)
    return ids


def _condition_names(value: Any) -> set[str]:
    if isinstance(value, str):
        return {value}
    names: set[str] = set()
    if isinstance(value, dict):
        for key in ("all", "any"):
            for member in value.get(key) or []:
                names |= _condition_names(member)
        if "not" in value:
            names |= _condition_names(value["not"])
    return names


def _find_cycle(graph: dict[str, list[str]], start: str) -> list[str] | None:
    def visit(node: str, trail: list[str]) -> list[str] | None:
        if node in trail:
            return [*trail[trail.index(node) :], node]
        for nxt in graph.get(node, []):
            found = visit(nxt, [*trail, node])
            if found:
                return found
        return None

    return visit(start, [])


def _find_keys(node: Any, key: str, path: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(node, dict):
        for k, v in node.items():
            here = _join(path, str(k))
            if k == key:
                found.append(here)
            found += _find_keys(v, key, here)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            found += _find_keys(v, key, f"{path}[{i}]")
    return found
