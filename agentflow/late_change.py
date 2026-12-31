"""The paths of one commit's late change, read through git (the late review).

For a merge the question is what differs from git's own merge (`git show --remerge-diff`, git 2.35 or later). A git
that refuses the option falls back to the combined diff plus the conflicted paths. A commit that cannot be read gives
`paths=None`, never an empty list: the caller reviews what it cannot read.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

from agentflow.gitops import GIT_READ_TIMEOUT_S, GitError
from agentflow.guards import HARDENED

SHA = re.compile(r"[0-9a-f]{40,64}")
MESSAGE_MAX = 300
# Names only, NUL-separated. No rename detection, and no setting of the repository's may drop a path or add text.
LISTING = ("--no-ext-diff", "--no-textconv", "--no-renames", "--ignore-submodules=none", "--no-show-signature",
           "--name-only", "-z", "--format=")


@dataclass(frozen=True)
class Change:
    paths: tuple[str, ...] | None  # None: the commit could not be read
    fallback: str  # why `--remerge-diff` could not be used, or ""


def _git(worktree: Path, *args: str) -> str:
    """Git's output, decoded without newline translation so a path stays as git wrote it; `GitError` if git fails."""
    try:
        done = subprocess.run(["git", *HARDENED, *args], cwd=worktree, capture_output=True, check=True,
                              timeout=GIT_READ_TIMEOUT_S)
    except subprocess.CalledProcessError as exc:
        raise GitError(f"git {args[0]} failed: {exc.stderr.decode('utf-8', 'replace').strip()}") from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitError(f"git {args[0]} failed: {exc}") from exc
    return done.stdout.decode("utf-8", "replace")  # the result must be writable to the event log


def _listed(worktree: Path, sha: str, *options: str) -> list[str]:
    return [p for p in _git(worktree, "show", *options, *LISTING, sha, "--").split("\0") if p]


def read(worktree: Path, sha: str, *, merge: bool, conflicts: Collection[str] = (),
         skip: Collection[str] = ()) -> Change:
    """The paths of `sha`'s late change, without those in `skip`. Never raises for a git failure."""
    if not SHA.fullmatch(sha):
        return Change(None, "")  # git never sees it: a sha from the log could look like an option
    fallback = ""
    try:
        if merge:
            try:
                paths = _listed(worktree, sha, "--remerge-diff")
            except GitError as exc:
                fallback = " ".join(str(exc).split())[:MESSAGE_MAX]
                paths = list(dict.fromkeys([*_listed(worktree, sha, "-c"), *conflicts]))
        else:
            paths = _listed(worktree, sha)
    except GitError:
        return Change(None, fallback)
    return Change(tuple(p for p in paths if p not in skip), fallback)
