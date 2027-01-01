"""Which events of a run's log, or of a `pr_sync` record, prove that the runner pushed a sha (issue-353, C6). Pure.

A caller that must not count one of them leaves it out where it reads."""

from __future__ import annotations

from collections.abc import Mapping

_PROOF = ("pr_updated", "pr_opened", "ci_round", "base_synced", "auto_merge_synced", "pr_synced", "head_adopted",
          "sync_pushed")


def pushed_sha(event: Mapping) -> str | None:
    """The sha `event` proves was pushed; None when it proves none. A `base_synced` that carries `agent_edited`
    proves only a commit, so it counts only in a log written before that field."""
    kind = event.get("type")
    if kind not in _PROOF or (kind == "base_synced" and "agent_edited" in event):
        return None
    sha = event.get("sha")
    return sha if isinstance(sha, str) and sha else None
