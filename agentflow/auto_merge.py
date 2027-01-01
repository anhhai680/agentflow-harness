"""The rules of the ship phase's opt-in auto-merge. Pure: reads no file, no clock, runs no process.

It reads these events of a run (as dicts): `triage_rendered` (`facts`, the last one decides a vuln run's major-bump door via `vuln_bump`), `conformance_checked`
(`passed`), `hitl_approved` (`kind`), `constraint_approved`, `commits_accepted`, `late_reviewed` (`outcome`), `pr_merged`, and `auto_merge_skipped` (`reason`, `detail`), `auto_merge_waiting` (`reason`), `merge_requested` and `merge_cancelled`.
`ci_lane` acts on what it decides; `forge_github` supplies the `MergeState` it judges. Two doors take their input from
`ci_lane`: the changed paths among `exclusions` (the CI paths floor, `verify.ci_paths`, `ci.auto_merge_exclude`) and the
lane's `reverts.Rate`, which must be `ELIGIBLE`; `skip_detail` words what an `auto_merge_skipped` event says of them.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, NamedTuple

from agentflow import ci_evidence, reverts, vuln_bump

if TYPE_CHECKING:
    from agentflow.config import Config
    from agentflow.forge import MergeState
    from agentflow.reverts import Rate

SKIP_REASONS = (
    "findings_filed",
    "conformance",
    "security_path",
    "vuln_code_change",
    "human_override",
    "base_moving",
    "blocked",
    "unstable",
    "unknown",
    "head_moved",
    "project_settings",
    "merge_train",
    "closed",
    "excluded_path",
    "revert_rate",
    "vuln_major_bump",
)
# Reasons a PR is held back for a while (policies failing or still running), not a skip: the run watches again.
WAIT_REASONS = ("failing", "pending")
HUMAN_OVERRIDE_STOPS = ("new_advisory", "dependency_review_failed", "conformance_failed")
MERGE_METHODS = ("merge", "squash", "rebase")
DEFAULT_METHOD = "squash"


class Action(NamedTuple):
    """What to do about a PR: `merge`, `sync` (reason `conflicts` or `base_moved`), `wait` (reason in `WAIT_REASONS`)
    or `skip`."""

    kind: str
    reason: str = ""
    detail: str = ""


def listed(cfg: Config, lane: str) -> bool:
    """True when `ci.auto_merge` names `lane`."""
    return lane in (cfg.ci.get("auto_merge") or [])


def method(cfg: Config) -> str:
    """The merge method `ci.merge_method` names, `squash` by default."""
    return cfg.ci.get("merge_method") or DEFAULT_METHOD


def transition(tracker: str, complete_on_merge: bool, work_item: str | None, epic: bool) -> bool:
    """True when the completion should also complete the linked work item: the tracker is Azure Boards, the pack lets a
    merge complete it, the run has a work item, and it is not an epic (a relation never completes one)."""
    return tracker == "azure_boards" and complete_on_merge is True and bool(work_item) and not epic


def exclusions(cfg: Config) -> list[str]:
    """The globs no auto-merge may touch, each once and in order: the CI paths floor for the forge (plus the pack's
    `verify.ci_paths`), then the pack's `ci.auto_merge_exclude`."""
    out = ci_evidence.effective_ci_paths(cfg.verify.ci_paths, cfg.hosts.forge)
    for glob in cfg.ci.get("auto_merge_exclude") or []:
        if glob not in out:
            out.append(glob)
    return out


def eligibility(
    cfg: Config,
    events: list[dict],
    lane: str,
    security: bool,
    vuln_paths: list[str],
    *,
    excluded: Sequence[str],
    rate: Rate | None,
) -> str | None:
    """None for a lane that isn't listed, "" for an eligible run, else the first failing reason. `excluded` is what
    the PR changes among `exclusions(cfg)`, `rate` the lane's revert rate (None when it could not be read)."""
    if not listed(cfg, lane):
        return None
    if lane == "vuln":  # no triage, or an unusable one, counts as a major bump: a person merges it
        bump = vuln_bump.from_events(events)
        if bump is None or bump.major:
            return "vuln_major_bump"
    if any(e.get("type") == "findings_queued" for e in events):  # a finding left for a person to look at
        return "findings_filed"
    conformance = [e for e in events if e.get("type") == "conformance_checked"]
    if not conformance or conformance[-1].get("passed") is not True:
        return "conformance"
    if security:
        return "security_path"
    if excluded:
        return "excluded_path"
    if lane == "vuln" and vuln_paths:
        return "vuln_code_change"
    for event in events:
        kind = event.get("type")
        if kind in ("constraint_approved", "commits_accepted"):
            return "human_override"
        if kind == "hitl_approved" and event.get("kind") in HUMAN_OVERRIDE_STOPS:
            return "human_override"
        if kind == "late_reviewed" and event.get("outcome") == "approved":  # a person let its findings through
            return "human_override"
    if rate is None or rate.verdict != reverts.ELIGIBLE:
        return "revert_rate"
    return ""


def skip_detail(reason: str, excluded: Sequence[str], rate: Rate | None) -> str:
    """The detail an `auto_merge_skipped` event carries for `reason` (empty for a reason with none to give here)."""
    if reason == "excluded_path":
        return ", ".join(excluded)
    if reason == "revert_rate":
        return reverts.detail(rate) if rate is not None else "revert rate unknown (git log unreadable)"
    return ""


def pre_merge(state: MergeState, base_contained: bool) -> Action:
    """The first row of the pre-merge table that holds. Head checks and round caps are not here."""
    if state.state in ("MERGED", "CLOSED"):
        return Action("skip", "closed", state.state)
    if state.mergeable == "CONFLICTING" or state.merge_state == "DIRTY":
        return Action("sync", "conflicts")
    if not base_contained:
        return Action("sync", "base_moved")
    if state.merge_state == "FAILING":
        return Action("wait", "failing")
    if state.merge_state == "PENDING":
        return Action("wait", "pending")
    if state.merge_state == "BLOCKED":
        return Action("skip", "blocked")
    if state.merge_state == "UNSTABLE":
        return Action("skip", "unstable")
    if state.merge_state in ("CLEAN", "HAS_HOOKS") and state.mergeable == "MERGEABLE":
        return Action("merge")
    return Action("skip", "unknown", f"{state.mergeable}/{state.merge_state}")


def merged_here(events: list[dict]) -> bool:
    """True when this run merged its PR, or found it already merged."""
    for event in events:
        kind = event.get("type")
        if kind == "pr_merged":
            return True
        if (
            kind == "auto_merge_skipped"
            and event.get("reason") == "closed"
            and event.get("detail") == "MERGED"
        ):
            return True
    return False
