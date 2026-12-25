"""The merge-state words of one GitLab merge request reply (issue-280, C3 and Design §3). Pure: no I/O, and nothing here
raises, whatever the reply holds."""

from __future__ import annotations

from collections.abc import Mapping

_UNKNOWN = ("UNKNOWN", "UNKNOWN")
_DIRTY = ("CONFLICTING", "DIRTY")
_BLOCKED = ("MERGEABLE", "BLOCKED")
_BY_STATUS: dict[str, tuple[str, str]] = {
    "conflict": _DIRTY,
    "mergeable": ("MERGEABLE", "CLEAN"),
    "need_rebase": ("MERGEABLE", "BEHIND"),
    "draft_status": ("MERGEABLE", "DRAFT"),
    "ci_still_running": ("MERGEABLE", "PENDING"),
    **dict.fromkeys(
        ("not_approved", "discussions_not_resolved", "requested_changes", "merge_request_blocked",
         "status_checks_must_pass", "commits_status", "jira_association_missing", "merge_time",
         "security_policy_pipeline_check", "security_policy_violations", "locked_paths", "locked_lfs_files",
         "title_regex"),
        _BLOCKED,
    ),
}
_PIPELINE_PENDING = ("created", "waiting_for_resource", "preparing", "pending", "running", "scheduled")


def merge_state(mr: Mapping[str, object]) -> tuple[str, str]:
    """The `mergeable` and `merge_state` words of `forge.MergeState` for one reply. It reads `has_conflicts`,
    `detailed_merge_status` and `head_pipeline.status`; a missing or wrong value counts as unknown."""
    if mr.get("has_conflicts") is True:
        return _DIRTY
    status = mr.get("detailed_merge_status")
    if not isinstance(status, str):
        return _UNKNOWN
    if status != "ci_must_pass":
        return _BY_STATUS.get(status, _UNKNOWN)
    pipeline = mr.get("head_pipeline")
    word = pipeline.get("status") if isinstance(pipeline, Mapping) else None
    if word == "failed":
        return ("MERGEABLE", "FAILING")
    return ("MERGEABLE", "PENDING") if word in _PIPELINE_PENDING else _BLOCKED
