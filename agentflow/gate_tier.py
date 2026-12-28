"""The tier a step's gates run at, and the verify step's scope when CI is the evidence: the pure rules.

This module is pure: it reads no file, git, clock or `gh`. The caller reads and passes plain values.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence

from agentflow import ci_evidence


def fix_paths(extra: Mapping[str, str]) -> list[str]:
    """The paths a `ci` step's fix session names for its gates (`ci_fix_paths`, one per line), blank lines dropped."""
    return [p for p in extra.get("ci_fix_paths", "").split("\n") if p]


def choose(fix: list[str], ci_tier: dict | None, step_tier: str, start_head: str,
           touched: Sequence[str] | None = ()) -> dict | None:
    """`run_gates_reusing`'s `tier` and `changed` for a step, or None: the affected tier over `touched`, the paths the
    step changed since `start_head`, which the caller reads. With `fix` paths the list is both, since the session may
    edit a file the failed checks never named. `touched` None means it could not be read: the full tier."""
    full = {"tier": "full", "changed": ()}
    if fix:
        return full if touched is None else {"tier": "affected", "changed": list(dict.fromkeys([*fix, *touched]))}
    if ci_tier is not None:
        return ci_tier
    if step_tier != "affected" or not start_head or touched is None:
        return full
    return None


def ci_scope(changed: Sequence[str], edges: Sequence[tuple[str, str]],
             patterns: Sequence[str]) -> tuple[list[str], list[str]]:
    """The paths the verify step's affected tier covers when CI is the evidence, and the changed paths left untested.
    `edges` are `(test file, changed path)` pairs; `patterns` are the verify gates' `affected.paths`."""
    mapped = {dst for _, dst in edges}
    left = ci_evidence.untested([p for p in changed if p not in mapped], patterns) if patterns else []
    return [*changed, *dict.fromkeys(src for src, _ in edges)], left
