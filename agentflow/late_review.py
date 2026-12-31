"""The rules of the late review: a review of what an agent changed in `ship`, after the branch review had run.

Pure: reads no file, no clock and no git, only a run's events (as dicts) and the config. `late_commits` says which
commits one step still owes a review. A pass is one review of them with its fix rounds, keyed
`<step key>/<review id>-<n>`: `open_pass`, `next_pass` and `rounds_used` read where it stands, and `leftover` says
what becomes of its open findings. For `uncovered`, an agent change in `ship` is a merge the agent
edited (`base_synced` with `agent_edited`, or without that field and with conflicts: it can't tell) or a fixer's commit
(`step_committed` by the final fix, a late fix or a CI fix session). A `late_reviewed` event covers the changes whose
sha its `commits` names, when its `outcome` is `clean` or `approved`. With `security`, it counts only when its
`security` is false (no late path matched the overlay) or its `overlay` is true (the session had the overlay).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from agentflow.autonomy import carries, queues
from agentflow.commit_checks import RUNNER_COMMITS
from agentflow.config import Config

Leftover = Literal["filed", "carried", "stop"]

PASSED = ("clean", "approved")
FIXER_KEY = re.compile(r"/(final_fix|late_fix-[0-9]+)\Z")


def commits_of(review: dict) -> set[str]:
    """The shas a `late_reviewed` event names; anything unreadable names nothing."""
    commits = review.get("commits")
    return {sha for sha in commits if isinstance(sha, str)} if isinstance(commits, list) else set()


def _edited_merge(event: dict) -> bool:
    """A `base_synced` an agent edited; a log from before `agent_edited` can't tell, so conflicts count."""
    edited = event.get("agent_edited")
    return edited if isinstance(edited, bool) else bool(event.get("conflicts"))


@dataclass(frozen=True)
class LateCommit:
    sha: str
    merge: bool
    conflicts: tuple[str, ...]
    seq: int


def _under(key: object, step_key: str) -> bool:
    return isinstance(key, str) and (key == step_key or key.startswith(step_key + "/"))


def _editing_session(event: dict, step_key: str) -> bool:
    """An agent session below `step_key` that could edit: not read-only, not a sizer's and not a review."""
    step = event.get("step")
    return (event.get("type") == "agent_started" and isinstance(step, str) and step.startswith(step_key + "/")
            and not any(event.get(flag) for flag in ("read_only", "sizer", "sizing"))
            and event.get("role") != "review")


def session_since_commit(events: list[dict], step_key: str) -> bool:
    """Whether an editing session below `step_key` started after the last commit the runner recorded."""
    session = False
    for event in events:
        if event.get("type") in RUNNER_COMMITS:
            session = False
        elif _editing_session(event, step_key):
            session = True
    return session


def late_commits(events: list[dict], step_key: str) -> list[LateCommit]:
    """The commits recorded under `step_key` that an agent session changed and no `late_reviewed` names, oldest first.

    A person's accepted commits count only when an editing session had no commit of its own after it: its edits may be
    in them.
    """
    reviewed = set().union(*(commits_of(e) for e in events
                             if e.get("type") == "late_reviewed" and _under(e.get("key"), step_key)))
    found: list[LateCommit] = []
    for index, event in enumerate(events):
        kind = event.get("type")
        if kind not in ("base_synced", "step_committed", "commits_accepted") or not _under(event.get("key"), step_key):
            continue
        shas: list = []
        conflicts: tuple[str, ...] = ()
        if kind == "step_committed":
            shas = [event.get("sha")]
        elif kind == "base_synced" and _edited_merge(event):
            shas = [event.get("sha")]
            listed = event.get("conflicts")
            conflicts = tuple(p for p in listed if isinstance(p, str)) if isinstance(listed, list) else ()
        elif kind == "commits_accepted" and session_since_commit(events[:index], step_key):
            listed = event.get("commits")
            shas = listed if isinstance(listed, list) else []
        found += [LateCommit(sha, kind == "base_synced", conflicts, event.get("seq", 0))
                  for sha in shas if isinstance(sha, str) and sha not in reviewed]
    return found


def _passes(events: list[dict], step_key: str, review_id: str) -> set[int]:
    """The numbers of the passes `events` name, by an event's `key` or `step`: none is ever used twice."""
    pattern = re.compile(rf"{re.escape(step_key)}/{re.escape(review_id)}-([0-9]{{1,9}})(?:/|\Z)")
    named = (event.get(field) for event in events for field in ("key", "step"))
    return {int(match[1]) for match in (pattern.match(name) for name in named if isinstance(name, str)) if match}


def open_pass(events: list[dict], step_key: str, review_id: str) -> str | None:
    """The key of the newest pass with no `late_reviewed` of its own yet, or None."""
    closed = {e.get("key") for e in events if e.get("type") == "late_reviewed"}
    keys = [f"{step_key}/{review_id}-{n}" for n in sorted(_passes(events, step_key, review_id), reverse=True)]
    return next((key for key in keys if key not in closed), None)


def next_pass(events: list[dict], step_key: str, review_id: str) -> str:
    """The key of a new pass: the smallest number from 1 that no event uses."""
    used = _passes(events, step_key, review_id)
    return f"{step_key}/{review_id}-{next(n for n in range(1, len(used) + 2) if n not in used)}"


def rounds_used(events: list[dict], pass_key: str) -> int:
    """The fix rounds of a pass: one less than the reviews it has had."""
    return max(0, sum(e.get("type") == "review_result" and e.get("key") == pass_key for e in events) - 1)


def leftover(cfg: Config, lane: str, *, security: bool, sync_prs: bool, blocking: list[dict]) -> Leftover:
    """What becomes of the findings a pass could not get fixed. A security change, `sync-prs` and a vulnerability run
    always stop: no pull request of theirs may go on with an open finding."""
    if security or sync_prs or lane == "vuln":
        return "stop"
    if carries(cfg, blocking):
        return "carried"
    return "filed" if queues(cfg, lane, security, blocking) else "stop"


def _agent_changes(events: list[dict]) -> list[dict]:
    ci_sessions = {e.get("session") for e in events if e.get("type") == "ci_handed"}

    def changed(event: dict) -> bool:
        if event.get("type") == "base_synced":
            return _edited_merge(event)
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


def audit_due(events: list[dict]) -> bool:
    """Whether an agent changed code since the run's last `conformance_checked`: a `late_reviewed`, or a change no
    review covers, came after it. False in a run that was never audited."""
    checked = [e["seq"] for e in events if e.get("type") == "conformance_checked"]
    if not checked:
        return False
    changes = [e for e in events if e.get("type") == "late_reviewed"] + uncovered(events, security=False)
    return any(e["seq"] > checked[-1] for e in changes)


def approvals(events: list[dict], *, after: int, security: bool) -> list[dict]:
    """The `approved` late reviews that cover an agent change after seq `after` which no `clean` one does: what a
    person's approval, not a review, lets through."""
    clean = _covered(events, ("clean",), security)
    needed = {e.get("sha") for e in _agent_changes(events) if e["seq"] > after and e.get("sha") not in clean}
    return [review for review in _reviews(events, ("approved",), security) if needed & commits_of(review)]
