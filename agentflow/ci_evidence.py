"""What a pull request's CI can stand in for when `verify.evidence` is `ci`: the pure rules.

This module is pure: it reads no file, no clock and no network, and imports no other agentflow module, so
`config.py` can take its constants.
"""
from __future__ import annotations

from collections.abc import Sequence

# The paths whose change always makes the verify step run its full local suite, whatever `verify.ci_paths` says: a run
# that edits the workflows cannot trust the CI those workflows describe.
CI_PATHS_FLOOR = (".github/workflows/**",)


def effective_ci_paths(pack_paths: Sequence[str] | None) -> list[str]:
    """The floor first, then the pack's own `verify.ci_paths`, each pattern once and in order. A pack can add
    paths but never drop the floor, and `None` or an empty list leaves the floor alone."""
    out: list[str] = []
    for path in (*CI_PATHS_FLOOR, *(pack_paths or ())):
        if path not in out:
            out.append(path)
    return out
