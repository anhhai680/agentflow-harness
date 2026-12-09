"""The rules of the ship phase's opt-in auto-merge. Pure: reads no file, no clock, runs no process.

It reads these events of a run (as dicts): `conformance_checked` (`passed`), `hitl_approved`
(`kind`), `constraint_approved`, `pr_merged`, and `auto_merge_skipped` (`reason`, `detail`).
`ci_lane` acts on what it decides; `forge_github` supplies the `MergeState` it judges.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from agentflow.config import Config
    from agentflow.forge import MergeState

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
    "closed",
)
HUMAN_OVERRIDE_STOPS = ("new_advisory", "dependency_review_failed", "conformance_failed")
MERGE_METHODS = ("merge", "squash", "rebase")
DEFAULT_METHOD = "squash"

_SHA = re.compile(r"[0-9a-fA-F]{40}")


class Action(NamedTuple):
    """What to do about a PR: `merge`, `sync` (reason `conflicts` or `base_moved`) or `skip`."""

    kind: str
    reason: str = ""
    detail: str = ""


def listed(cfg: Config, lane: str) -> bool:
    """True when `ci.auto_merge` names `lane`."""
    return lane in (cfg.ci.get("auto_merge") or [])


def method(cfg: Config) -> str:
    """The merge method `ci.merge_method` names, `squash` by default."""
    return cfg.ci.get("merge_method") or DEFAULT_METHOD


def eligibility(
    cfg: Config, events: list[dict], lane: str, security: bool, vuln_paths: list[str]
) -> str | None:
    """None for a lane that isn't listed, "" for an eligible run, else the first failing reason."""
    if not listed(cfg, lane):
        return None
    if any(e.get("type") == "findings_queued" for e in events):  # a finding left for a person to look at
        return "findings_filed"
    conformance = [e for e in events if e.get("type") == "conformance_checked"]
    if not conformance or conformance[-1].get("passed") is not True:
        return "conformance"
    if security:
        return "security_path"
    if lane == "vuln" and vuln_paths:
        return "vuln_code_change"
    for event in events:
        kind = event.get("type")
        if kind == "constraint_approved":
            return "human_override"
        if kind == "hitl_approved" and event.get("kind") in HUMAN_OVERRIDE_STOPS:
            return "human_override"
    return ""


def pre_merge(state: MergeState, base_contained: bool) -> Action:
    """The first row of the pre-merge table that holds. Head checks and round caps are not here."""
    if state.state in ("MERGED", "CLOSED"):
        return Action("skip", "closed", state.state)
    if state.mergeable == "CONFLICTING" or state.merge_state == "DIRTY":
        return Action("sync", "conflicts")
    if not base_contained:
        return Action("sync", "base_moved")
    if state.merge_state == "BLOCKED":
        return Action("skip", "blocked")
    if state.merge_state == "UNSTABLE":
        return Action("skip", "unstable")
    if state.merge_state in ("CLEAN", "HAS_HOOKS") and state.mergeable == "MERGEABLE":
        return Action("merge")
    return Action("skip", "unknown", f"{state.mergeable}/{state.merge_state}")


def merge_args(method: str, url: str, sha: str, title: str, number: int, trailer: str) -> list[str]:
    """The argv of `gh pr merge`, pinned to `sha`. Never `--admin`, `--auto` or `--delete-branch`."""
    if method not in MERGE_METHODS:
        raise ValueError(f"unknown merge method: {method!r}")
    if not _SHA.fullmatch(sha):
        raise ValueError("the head to merge must be a 40-hex commit sha")
    args = ["pr", "merge", url, f"--{method}", "--match-head-commit", sha]
    if method != "rebase":
        args += [f"--subject={title} (#{number})", f"--body={trailer}"]
    return args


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
