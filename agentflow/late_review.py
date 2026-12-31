"""The rules of the late review: a review of what an agent changed in `ship`, after the branch review had run.

Pure: reads no file, no clock and no git, only a run's events (as dicts). An agent change in `ship` is a merge the agent
edited (`base_synced` with `agent_edited`, or without that field and with conflicts: it can't tell) or a fixer's commit
(`step_committed` by the final fix, a late fix or a CI fix session). A `late_reviewed` event covers the changes whose
sha its `commits` names, when its `outcome` is `clean` or `approved`. With `security`, it counts only when its
`security` is false (no late path matched the overlay) or its `overlay` is true (the session had the overlay).
"""

from __future__ import annotations

import re

PASSED = ("clean", "approved")
FIXER_KEY = re.compile(r"/(final_fix|late_fix-[0-9]+)\Z")


def commits_of(review: dict) -> set[str]:
    """The shas a `late_reviewed` event names; anything unreadable names nothing."""
    commits = review.get("commits")
    return {sha for sha in commits if isinstance(sha, str)} if isinstance(commits, list) else set()


def _agent_changes(events: list[dict]) -> list[dict]:
    ci_sessions = {e.get("session") for e in events if e.get("type") == "ci_handed"}

    def changed(event: dict) -> bool:
        if event.get("type") == "base_synced":
            edited = event.get("agent_edited")
            return edited if isinstance(edited, bool) else bool(event.get("conflicts"))
        if event.get("type") == "step_committed":
            key = str(event.get("key") or "")
            return key in ci_sessions or FIXER_KEY.search(key) is not None
        return False

    return sorted((e for e in events if changed(e)), key=lambda e: e["seq"])


def _reviews(events: list[dict], outcomes: tuple[str, ...], security: bool) -> list[dict]:
    """The `late_reviewed` events with one of `outcomes` that count for this reading."""
    return [e for e in events if e.get("type") == "late_reviewed" and e.get("outcome") in outcomes
            and (not security or e.get("security") is False
                 or (e.get("security") is True and e.get("overlay") is True))]


def _covered(events: list[dict], outcomes: tuple[str, ...], security: bool) -> set[str]:
    return set().union(*(commits_of(review) for review in _reviews(events, outcomes, security)))


def uncovered(events: list[dict], *, security: bool) -> list[dict]:
    """The event of each agent change in `ship` that no clean or approved late review covers, oldest first."""
    covered = _covered(events, PASSED, security)
    return [e for e in _agent_changes(events) if e.get("sha") not in covered]


def approvals(events: list[dict], *, after: int, security: bool) -> list[dict]:
    """The `approved` late reviews that cover an agent change after seq `after` which no `clean` one does: what a
    person's approval, not a review, lets through."""
    clean = _covered(events, ("clean",), security)
    needed = {e.get("sha") for e in _agent_changes(events) if e["seq"] > after and e.get("sha") not in clean}
    return [review for review in _reviews(events, ("approved",), security) if needed & commits_of(review)]
