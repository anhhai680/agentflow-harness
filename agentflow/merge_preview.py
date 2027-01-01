"""What git says about a merge, asked without one: no work tree, index or ref is touched.

`preview` merges two commits in the object store (`git merge-tree --write-tree`, git 2.38 or later), `contained` asks
whether a commit already holds the target branch, and `both_changed` lists the files both sides changed. The commit ids
come from a host and the file names from the repository: an argument that is not a full commit id never reaches git. No
function raises when git fails or runs out of time, and no failure reads as "no conflict" or "contained".
"""

from __future__ import annotations

import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from agentflow.gitops import _MARKER, fetch_remote_branch, remote_branch_sha
from agentflow.guards import HARDENED
from agentflow.sync_baseline import both_sides

_COMMIT_ID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


@dataclass(frozen=True)
class Preview:
    state: Literal["clean", "conflict", "unknown"]
    files: tuple[str, ...] = ()  # the conflicted files git names, not cleaned
    unmarked: tuple[str, ...] = ()  # those of `files` with no conflict marker in the merged tree


def preview(worktree: Path, ours: str, theirs: str, *, timeout: float = 60) -> Preview:
    """What merging commit `theirs` into commit `ours` would give. `unknown` when git cannot say. `timeout` covers the
    merge and every read of a conflicted file together."""
    if not _commit_ids(ours, theirs):
        return Preview("unknown")
    deadline = time.monotonic() + timeout
    proc = _run(worktree, deadline, "merge-tree", "--write-tree", "--name-only", "-z", "--no-messages", ours, theirs)
    if proc is None or proc.returncode not in (0, 1):
        return Preview("unknown")
    if proc.returncode == 0:
        return Preview("clean")
    tree, *files = _names(proc.stdout) or [""]
    if not _commit_ids(tree):  # a commit git does not know also exits 1, and prints no tree id
        return Preview("unknown")
    unmarked = tuple(path for path in files if not _marked(worktree, deadline, tree, path))
    return Preview("conflict", tuple(files), unmarked)


def contained(worktree: Path, target: str, sha: str) -> tuple[str, bool | None]:
    """`origin/<target>` after a fetch, and whether `sha` holds it. ("", None) after a failed fetch or with no such
    branch."""
    if not target or target.startswith("-") or not fetch_remote_branch(worktree, target):
        return "", None
    tip = remote_branch_sha(worktree, target)
    if not tip:
        return "", None
    if not _commit_ids(tip, sha):
        return tip, None
    # not `gitops.is_ancestor`: it runs unhardened, so a planted `refs/replace` object could answer "contained"
    proc = _run(worktree, time.monotonic() + 60, "merge-base", "--is-ancestor", tip, sha)
    return tip, None if proc is None else {0: True, 1: False}.get(proc.returncode)


def both_changed(worktree: Path, ours: str, theirs: str, *, timeout: float = 60) -> list[str] | None:
    """The files both sides changed since their merge base; None when git can't list them."""
    if not _commit_ids(ours, theirs):
        return None
    deadline = time.monotonic() + timeout
    proc = _run(worktree, deadline, "merge-base", ours, theirs)
    if proc is None or proc.returncode != 0:
        return None
    base = proc.stdout.decode("ascii", "replace").strip()
    if not _commit_ids(base):
        return None
    changed = []
    for side in (ours, theirs):
        proc = _run(worktree, deadline, "diff", "--name-only", "--no-renames", "-z", base, side)
        if proc is None or proc.returncode != 0:
            return None
        changed.append(_names(proc.stdout))
    return both_sides(*changed)


def _commit_ids(*values: str) -> bool:
    return all(_COMMIT_ID.fullmatch(value) for value in values)


def _run(worktree: Path, deadline: float, *args: str) -> subprocess.CompletedProcess[bytes] | None:
    """One hardened git call within what is left until `deadline`; None when none is left or git could not run."""
    left = deadline - time.monotonic()
    if left <= 0:
        return None
    try:
        return subprocess.run(["git", *HARDENED, *args], cwd=worktree, capture_output=True, stdin=subprocess.DEVNULL,
                              timeout=left, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _names(output: bytes) -> list[str]:
    """The NUL-separated fields of `output`; a byte that isn't UTF-8 is kept as a surrogate."""
    return [field.decode("utf-8", "surrogateescape") for field in output.split(b"\0") if field]


def _marked(worktree: Path, deadline: float, tree: str, path: str) -> bool:
    """Whether `path` holds a conflict marker line in the merged `tree`. A file that can't be read counts as unmarked,
    and so does a name that isn't UTF-8, which the sync can't read either."""
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        return False
    proc = _run(worktree, deadline, "cat-file", "blob", f"{tree}:{path}")
    if proc is None or proc.returncode != 0:
        return False
    return _MARKER.search(proc.stdout.decode("utf-8", "ignore")) is not None
