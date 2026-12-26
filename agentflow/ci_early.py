"""The pure rules of the early CI fix (issue-306, part 6): which failed checks a fix session can start on while others
still run, and what the round in progress has handed over. `ci_early_lane` acts on them.

A round is one push: its sessions each get the failed checks no earlier one had (`ci_handed`), and it ends with a
`ci_round`, with a human's approval of the step, or with any other push of the branch."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from agentflow.forge import Check

MAX_SESSIONS = 3  # fix sessions in one round
GOOD = ("pass", "skipping")
PENDING = ("pending",)
# The events whose `sha` is one the runner pushed to the pull request, or adopted as pushed
PUSHED = ("pr_updated", "pr_opened", "ci_round", "base_synced", "auto_merge_synced", "pr_synced", "head_adopted")


def failed_checks(checks: list[Check]) -> list[Check]:
    return [c for c in checks if c.bucket not in (*GOOD, *PENDING)]


def failed_names(checks: list[Check]) -> list[str]:
    """The sorted names of the failed checks."""
    return sorted({c.name for c in failed_checks(checks)})


def ready_early(checks: Sequence[Check], fixes: int, fix_rounds: int, handed: Collection[str]) -> list[Check]:
    """The failed checks a fix session can start on while others still run; empty means keep waiting."""
    if fixes >= fix_rounds:
        return []
    return [c for c in checks if c.bucket == "fail" and c.name not in handed]


@dataclass(frozen=True)
class Round:
    handed: tuple[str, ...]  # the check names its sessions had, in order, each once
    sessions: int
    head: str  # HEAD before its first session
    early: bool  # it started while other checks still ran


def open_round(events: Sequence[Mapping], key: str) -> Round | None:
    """The round of step `key` that has not been pushed, rerun or approved yet; None when there is none."""
    start = 0
    for index, event in enumerate(events):
        kind, own = event.get("type"), event.get("key") == key
        pushed = kind in PUSHED and kind != "ci_round" and event.get("sha")
        if pushed or (own and kind in ("ci_round", "hitl_approved")):
            start = index + 1
    mine = [e for e in events[start:] if e.get("type") == "ci_handed" and e.get("key") == key]
    if not mine:
        return None
    names = dict.fromkeys(str(name) for e in mine for name in e.get("names") or ())
    return Round(tuple(names), len({e.get("session") for e in mine}), str(mine[0].get("head") or ""),
                 bool(mine[0].get("early")))
