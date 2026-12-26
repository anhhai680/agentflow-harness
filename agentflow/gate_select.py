"""What a gate runs at a step's tier (`gates.py` runs it), and the order `needs` puts gates in.

At `tier="affected"` a gate with an `affected` command runs it on the paths the step changed that its globs take, is
skipped when there is none, and otherwise runs its whole `run`. One without it is skipped when it declares `inputs` and
no changed path matches them (see `tiered`)."""
from __future__ import annotations

import posixpath
import re
import shlex
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from agentflow.gate_config import Gate, unquoted_paths_word
from agentflow.guards import path_matches

# Above this many matched paths an `affected` command would risk the argument limit: the gate runs its whole `run`.
MAX_AFFECTED_PATHS = 200
# A rendered `affected` command longer than this (bytes) runs the whole `run` instead: one argv string has a limit
# (about 128 KiB on Linux), and `Popen` would raise E2BIG rather than fail the gate.
MAX_AFFECTED_COMMAND_BYTES = 64 * 1024
_AFFECTED_FIELD = re.compile(r"\{\{|\}\}|\{paths\}")
LOCKFILES = "lockfiles"  # the gate set of the frozen installs: a set name the engine knows


def order(names: Sequence[str], gates: Mapping[str, Gate]) -> list[str]:
    """`names` and every gate they need, each once: the needed gates before the one that needs them, else the asked
    order. A need that names no gate is left out, and a cycle ends at the gate already met (`validate` refuses both,
    but a run can meet a config nobody validated)."""
    seen: set[str] = set()
    out: list[str] = []

    def visit(name: str) -> None:
        if name in seen:
            return
        seen.add(name)
        gate = gates.get(name)
        for need in gate.needs if gate else ():
            if need in gates:
                visit(need)
        out.append(name)

    for name in names:
        visit(name)
    return out


def cycle(gates: Mapping[str, Gate]) -> list[str]:
    """The first cycle of `needs`, from a gate back to itself (`["a", "b", "a"]`), or `[]`."""
    done: set[str] = set()
    trail: list[str] = []

    def visit(name: str) -> list[str]:
        if name in trail:
            return [*trail[trail.index(name):], name]
        if name in done or name not in gates:
            return []
        trail.append(name)
        for need in gates[name].needs:
            found = visit(need)
            if found:
                return found
        trail.pop()
        done.add(name)
        return []

    for name in gates:
        found = visit(name)
        if found:
            return found
    return []


@dataclass(frozen=True)
class Choice:
    """What `tiered` picked for one gate."""

    gate: Gate  # with the command to run
    tier: str  # "full" or "affected"
    skip: str = ""  # why it doesn't run; "" when it does


def _affected_paths(gate: Gate, changed: Sequence[str], cwd: Path) -> list[str]:
    """The paths of `changed` that `gate.affected.paths` match and that exist inside the worktree `cwd`, made relative
    to `gate.cwd` when it has one (the ones outside it are dropped). In order, each once.

    A path is repository file names, so it is untrusted: an empty one, an absolute one, one with a `..` part or a
    control character (NUL, a newline, any other below 0x20, and DEL), and one that resolves outside the worktree
    (through a symlink) are never passed on."""
    if gate.affected is None:
        return []
    root = Path(cwd).resolve()
    prefix = posixpath.normpath(gate.cwd) if gate.cwd else "."
    out: list[str] = []
    for raw in dict.fromkeys(changed):
        if (not isinstance(raw, str) or not raw or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw)
                or posixpath.isabs(raw) or ".." in raw.split("/")):
            continue
        path = posixpath.normpath(raw)
        if not any(path_matches(path, pattern) for pattern in gate.affected.paths):
            continue
        try:
            target = root / path
            if not target.exists() or not target.resolve().is_relative_to(root):
                continue  # deleted, or a symlink out of the worktree
        except (OSError, ValueError):
            continue
        if prefix != ".":
            if not path.startswith(f"{prefix}/"):
                continue
            path = path[len(prefix) + 1:]
        out.append(path)
    return out


def _render_affected(template: str, paths: list[str]) -> str:
    """`template` with `{paths}` replaced by `paths`, each one shell-quoted (and `./`-prefixed when it starts with
    `-`, so no file name reads as an option), joined by spaces. `{{` and `}}` are literal braces; nothing else is a
    placeholder, and the replaced text is never read again."""
    args = " ".join(shlex.quote(f"./{p}" if p.startswith("-") else p) for p in paths)
    return _AFFECTED_FIELD.sub(lambda m: {"{{": "{", "}}": "}"}.get(m.group(0), args), template)


def affected_gate(gate: Gate, changed: Sequence[str], cwd: Path) -> Gate | None:
    """`gate` with its `affected` command, rendered with the paths of `changed` it takes (`_affected_paths`), as its
    `run`; None when the gate has no `affected`, its `{paths}` is not its own unquoted word, or no path is left."""
    if gate.affected is None or not unquoted_paths_word(gate.affected.run):
        return None
    paths = _affected_paths(gate, changed, cwd)
    if not paths:
        return None
    return replace(gate, run=_render_affected(gate.affected.run, paths))


def matching(gate: Gate, changed: Sequence[str]) -> bool:
    """Whether any path of `changed` matches `gate.inputs`, on the path as it is (as the reuse hash of `inputs` does):
    a deleted file counts, and no odd name is dropped, since it may only cause a run, never a skip."""
    return any(path_matches(path, pattern) for path in changed for pattern in gate.inputs)


def tiered(gate: Gate, tier: str, changed: Sequence[str], cwd: Path, *, setup: bool = False) -> Choice:
    """What runs for `gate` at `tier`, and the result's tier: the gate itself at the full tier (no `affected`, the full
    tier asked, a template whose `{paths}` is not its own unquoted word (`validate` refuses it too), more than
    `MAX_AFFECTED_PATHS` paths, or a rendered command over `MAX_AFFECTED_COMMAND_BYTES`), a skip when no changed path
    is the gate's, or its rendered `affected` command.

    At the affected tier a gate with `inputs` and no `affected` is skipped too when no changed path matches them,
    unless it is a `setup` gate."""
    if tier == "affected" and gate.affected is None and gate.inputs and not setup and not matching(gate, changed):
        return Choice(gate, "affected", "no changed file matches its inputs")
    if tier != "affected" or gate.affected is None or not unquoted_paths_word(gate.affected.run):
        return Choice(gate, "full")
    paths = _affected_paths(gate, changed, cwd)
    if len(paths) > MAX_AFFECTED_PATHS:
        return Choice(gate, "full")
    if not paths:
        return Choice(gate, "affected", "no affected paths")
    run = _render_affected(gate.affected.run, paths)
    if len(run.encode("utf-8", "surrogateescape")) > MAX_AFFECTED_COMMAND_BYTES:
        return Choice(gate, "full")
    return Choice(replace(gate, run=run), "affected")
