"""Pure rules for the sync's merged-tree gates: which paths a merge check runs on, and whose failure it is.

A merge brings in everything the target changed since the branch was cut. Those paths were checked on the target
already, so the `affected` tier of the sync checks only the paths both sides changed since the merge base, plus the
paths that conflicted. When a gate still fails, the sync runs the failed files on the target alone (a baseline,
`sync_lane`), and `split` says which gates fail there too: the target is red, not the merge. This module reads no file,
clock or git, so the rules are unit-testable.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping


def both_sides(branch_changed: Iterable[str], target_changed: Iterable[str], conflicted: Iterable[str] = ()) -> list[str]:
    """The paths changed on the branch and on the target since the merge base, then the conflicted ones, in order and
    each once."""
    target = set(target_changed)
    out: list[str] = []
    for path in [*(p for p in branch_changed if p in target), *conflicted]:
        if path not in out:
            out.append(path)
    return out


def split(failed_on_merge: Mapping[str, list[str]], failed_on_target: Mapping[str, list[str]],
          failed: Iterable[str]) -> tuple[list[str], list[str]]:
    """`(target_red, branch_red)`: the gate names in `failed`, in order, sorted by whose failure they are. A gate is
    `target_red` only when it failed on named files and every one of them failed on the target too; a gate with no
    named file, or with a file that passed on the target, is the branch's."""
    target_red: list[str] = []
    branch_red: list[str] = []
    for name in failed:
        files = failed_on_merge.get(name) or []
        on_target = set(failed_on_target.get(name) or [])
        (target_red if files and all(f in on_target for f in files) else branch_red).append(name)
    return target_red, branch_red
