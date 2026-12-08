"""The rules of the worktree cleanup: when a finished run's git worktree may be removed.

Pure: this module reads no file, no clock and no `gh`. The caller gathers the `Facts` (the run's lock, the
recorded path, the git and `gh` answers) and `verdict` decides. A fact the caller did not reach is `None` and
keeps the tree: the cleanup fails closed. The check order, which `verdict` follows and stops at the first
check that keeps the tree:

1. the run's lock is held by the cleanup (a live runner keeps it);
2. the recorded path is the run's own path, is no symlink and is not the main checkout;
3. a path that no longer exists is already gone (`missing`, nothing to remove);
4. git lists the path as a worktree;
5. the PR is merged (`gh`), not open, not closed and not unknown;
6. the tree holds no uncommitted change (`git status`, ignored files left out);
7. the tree's head is the merged head or an ancestor of it, so no commit is lost;
8. remove it (`merged`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from agentflow.events import parse_iso

CHECK_EVERY_S = 600  # a kept tree is looked at again after this long

MERGED_REASON = "merged"
MISSING = "missing"
RUNNER_LIVE = "runner_live"
PATH_MISMATCH = "path_mismatch"
PR_OPEN = "pr_open"
PR_CLOSED = "pr_closed"
GH_FAILED = "gh_failed"
DIRTY = "dirty"
GIT_FAILED = "git_failed"
UNPUSHED = "unpushed"
HEAD_UNKNOWN = "head_unknown"
REMOVE_FAILED = "remove_failed"
ERROR = "error"

REMOVED_REASONS = (MERGED_REASON, MISSING)
REASONS = (
    MERGED_REASON,
    MISSING,
    RUNNER_LIVE,
    PATH_MISMATCH,
    PR_OPEN,
    PR_CLOSED,
    GH_FAILED,
    DIRTY,
    GIT_FAILED,
    UNPUSHED,
    HEAD_UNKNOWN,
    REMOVE_FAILED,
    ERROR,
)

_SHA = re.compile(r"[0-9a-f]{40}")


@dataclass(frozen=True)
class Facts:
    """What the caller found out about one run's worktree. `None` in an optional field: not reached."""

    lock_held: bool
    recorded: str
    expected: str
    main_checkout: bool
    symlink: bool
    exists: bool
    registered: bool | None = None
    pr_state: str | None = None  # "OPEN" | "MERGED" | "CLOSED"
    pr_head: str | None = None
    dirty: tuple[str, ...] | None = None  # None: git failed
    tree_head: str | None = None  # None: git failed
    ancestor: bool | None = None  # whether tree_head is an ancestor of pr_head


@dataclass(frozen=True)
class Verdict:
    action: Literal["remove", "keep"]
    reason: str


def _keep(reason: str) -> Verdict:
    return Verdict("keep", reason)


def due(events: list[dict], now: datetime) -> bool:
    """Whether the run's worktree is to be looked at: nothing kept it yet, or the last keep is old enough."""
    last = None
    for ev in events:
        if isinstance(ev, dict) and ev.get("type") == "worktree_kept":
            last = ev
    if last is None:
        return True
    when = parse_iso(last.get("ts"))
    if when is None:
        return True
    return (now - when).total_seconds() >= CHECK_EVERY_S


def known_merge(events: list[dict]) -> tuple[str, str] | None:
    """`("MERGED", head)` when the log already knows the PR merged: the last `pr_merged` event with a sha,
    else the last kept record that saw the PR merged. None when it does not."""
    merged = None
    seen = None
    for ev in events:
        if not isinstance(ev, dict):
            continue
        if ev.get("type") == "pr_merged":
            sha = ev.get("sha")
            if isinstance(sha, str) and _SHA.fullmatch(sha):
                merged = sha
        elif ev.get("type") == "worktree_kept" and ev.get("pr_state") == "MERGED":
            head = ev.get("head")
            if isinstance(head, str) and _SHA.fullmatch(head):
                seen = head
    head = merged or seen
    return ("MERGED", head) if head else None


def verdict(facts: Facts) -> Verdict:
    """Remove the worktree, or keep it and say why. Stops at the first check that keeps it; a fact not
    reached (`None`) keeps it."""
    if not facts.lock_held:
        return _keep(RUNNER_LIVE)
    if facts.recorded != facts.expected or facts.symlink or facts.main_checkout:
        return _keep(PATH_MISMATCH)
    if not facts.exists:
        return Verdict("remove", MISSING)
    if facts.registered is None:
        return _keep(GIT_FAILED)
    if facts.registered is False:
        return _keep(PATH_MISMATCH)
    if facts.pr_state is None:
        return _keep(GH_FAILED)
    if facts.pr_state == "OPEN":
        return _keep(PR_OPEN)
    if facts.pr_state == "CLOSED":
        return _keep(PR_CLOSED)
    if facts.pr_state != "MERGED":
        return _keep(GH_FAILED)
    if facts.dirty is None:
        return _keep(GIT_FAILED)
    if facts.dirty:
        return _keep(DIRTY)
    if facts.tree_head is None:
        return _keep(GIT_FAILED)
    if not facts.pr_head:
        return _keep(HEAD_UNKNOWN)
    if facts.tree_head != facts.pr_head and facts.ancestor is not True:
        return _keep(UNPUSHED if facts.ancestor is False else HEAD_UNKNOWN)
    return Verdict("remove", MERGED_REASON)
