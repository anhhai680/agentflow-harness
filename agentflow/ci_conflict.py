"""Whether the `ci` step syncs a pull request's conflict or leaves it, and the words a left one is reported in.

This module reads no file, clock or `gh`: the caller gathers the facts, so the rules are unit-testable.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from agentflow.hitl import clean_fact

Reason = Literal["no_sync", "head_moved", "human_only", "no_markers", "unknown_files", "limit", "unfetched"]
FILES_MAX = 20

_WORDS: dict[str, str] = {
    "no_sync": "this pipeline's finish step has no sync",
    "head_moved": "its head is not the runner's own commit",
    "human_only": "a conflicted file is reserved for a person",
    "no_markers": "a conflicted file has no conflict markers",
    "unknown_files": "the conflicted files can't be listed",
    "limit": "the syncs of `ci.sync_rounds` are used up",
    "unfetched": "the target could not be fetched",
}


@dataclass(frozen=True)
class Conflict:
    """A conflict that git or the host sees, with what decides about it."""

    files: tuple[str, ...] | None  # None: nobody can name them
    reserved: bool  # one of them is a person's
    unmarked: bool  # one of them has no conflict markers
    resuming: bool  # a merge a stop left is in the work tree


@dataclass(frozen=True)
class Left:
    """A conflict the runner leaves."""

    reason: Reason
    files: tuple[str, ...] = ()  # only what git itself names


@dataclass(frozen=True)
class Answer:
    """What one poll learned. `none`: no conflict. `unfetched`: no verdict. `other_head`: the host shows an open PR at
    another commit; `left` is set when it also reports a conflict."""

    state: Literal["none", "sync", "leave", "unfetched", "other_head"]
    left: Left | None = None  # always set with "leave"


def leave_reason(conflict: Conflict, *, has_sync: bool, can_push: bool, used: int, limit: int) -> Reason | None:
    """Why the runner leaves the conflict; None to sync it now. The first case that holds decides."""
    if not has_sync:
        return "no_sync"
    if not can_push:
        return "head_moved"
    if not conflict.resuming:  # a person may have just resolved the files of a merge a stop left
        if conflict.reserved:
            return "human_only"
        if conflict.unmarked:
            return "no_markers"
        if conflict.files is None:
            return "unknown_files"
    if used >= limit:
        return "limit"
    return None


def words(reason: object) -> str:
    """`reason` in words. An event log can hold anything, so a value this engine doesn't know has words too."""
    return _WORDS.get(reason if isinstance(reason, str) else "", "no reason was recorded")


def event_fields(left: Left | None) -> dict[str, object]:
    """What `pr_marked_ready` records about a left conflict; nothing without one. A file name is text from the
    repository: the first `FILES_MAX` are kept, each as one clean line."""
    if left is None:
        return {}
    # `clean_fact` keeps a lone surrogate (a name that isn't UTF-8), and the event log is written as UTF-8
    names = (clean_fact(name.encode("utf-8", "replace").decode("utf-8")) for name in left.files[:FILES_MAX])
    return {"conflicts": True, "conflict_reason": left.reason, "conflict_files": [name for name in names if name]}


def flagged(events: list[dict]) -> str | None:
    """The reason of the last `pr_marked_ready` when it has `conflicts` and no later `ci_synced` or `auto_merge_synced`
    ended the conflict. The push of a commit a stop left (`ci_synced`, reason `unpushed`) merges nothing in a pipeline
    with no `sync:`, so it doesn't end a `no_sync` conflict."""
    resent = False
    for event in reversed(events):
        if event["type"] == "ci_synced" and event.get("reason") == "unpushed":
            resent = True
        elif event["type"] in ("ci_synced", "auto_merge_synced"):
            return None
        elif event["type"] == "pr_marked_ready":
            reason = str(event.get("conflict_reason") or "")
            return reason if event.get("conflicts") and not (resent and reason != "no_sync") else None
    return None


def ready_summary(url: str, target: str, reason: str | None) -> str:
    """The step's summary for a ready PR; `reason` is what `flagged` returns."""
    if reason is None:
        return f"ready for review: {url}"
    return f"ready for review, but it conflicts with origin/{target} ({words(reason)}): {url}"
