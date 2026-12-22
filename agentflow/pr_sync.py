"""The rules of the pr_sync pass, which keeps a finished run's ready pull request mergeable. Pure: reads no file, no
clock, runs no process and no `gh`.

It reads each run's `(state, events)` (events as dicts, the run's own log) and the events of the pass's own
records, one list per record in creation order. A run's events it uses are `pr_opened` (`url`, `sha`),
`pr_marked_ready`, `pr_merged`, `pr_updated`, `ci_round`, `base_synced` and `auto_merge_synced` (`sha`). A
record's are `pr_synced` (`sha`), `ci_round` (`sha`), `pr_sync_finished` (`outcome`), `hitl_approved` and
`run_cancelled` (`reason`). `pr_sync_run` acts on what it decides; `forge_github` supplies the `MergeState` it judges.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from agentflow.config import ASK_PIPELINE, RETRO_PIPELINE

if TYPE_CHECKING:
    from agentflow.config import Config
    from agentflow.forge import MergeState

SKIP_REASONS = ("closed", "draft", "branch", "head_moved", "declined", "unknown", "mergeable", "waiting", "vuln")

_ENGINE = (RETRO_PIPELINE, ASK_PIPELINE)  # the engine's own pipelines are never a lane a pass keeps mergeable
_RUN_PUSHES = ("pr_updated", "pr_opened", "ci_round", "base_synced", "auto_merge_synced",
              "head_adopted")  # a run's events that carry a pushed sha
_RECORD_PUSHES = ("pr_synced", "ci_round")  # a record's


@dataclass(frozen=True)
class Candidate:
    """A finished run whose ready pull request the pass may keep mergeable."""

    run_id: str
    lane: str
    branch: str
    url: str
    opened_at: str


@dataclass(frozen=True)
class Verdict:
    """What to do about one pull request: `action` is `sync` (its reason is always `conflicts`) or `skip`."""

    action: str
    reason: str
    detail: str = ""


def _last(events: list[dict], type: str) -> dict | None:
    found = [e for e in events if e.get("type") == type]
    return found[-1] if found else None


def candidates(cfg: Config, runs: list[tuple[dict, list[dict]]]) -> list[Candidate]:
    """The runs to look at, oldest pull request first: done, not archived, of a lane `ci.keep_mergeable` lists (an
    engine pipeline never is one), with a `pr_marked_ready` and no `pr_merged`, and a last `pr_opened` that holds a
    url. The url and `opened_at` are that event's. With `keep_mergeable` missing or empty, nothing."""
    listed = cfg.ci.get("keep_mergeable") or []
    found = []
    for state, events in runs:
        lane = state.get("pipeline")
        if state.get("archived") or state.get("status") != "done" or lane not in listed or lane in _ENGINE:
            continue
        types = {e.get("type") for e in events}
        if "pr_marked_ready" not in types or "pr_merged" in types:
            continue
        opened = _last(events, "pr_opened")
        if not opened or not opened.get("url"):
            continue
        found.append(Candidate(str(state.get("run_id") or ""), str(lane), str(state.get("branch") or ""),
                               str(opened["url"]), str(opened.get("ts") or "")))
    return sorted(found, key=lambda c: c.opened_at)


def last_pushed(run_events: list[dict], record_events: list[list[dict]]) -> str:
    """The sha the runner pushed to the pull request last: of the run's `pr_updated`, `pr_opened`, `ci_round`,
    `base_synced` and `auto_merge_synced` events and the records' `pr_synced` and `ci_round` events that carry one,
    the latest by `ts` (the later one in log order on a tie); "" when none does. GitHub's head must equal it, or
    someone else pushed and the pass leaves the branch alone."""
    pushes = [e for e in run_events if e.get("type") in _RUN_PUSHES]
    for events in record_events:
        pushes += [e for e in events if e.get("type") in _RECORD_PUSHES]
    pushes = [e for e in pushes if e.get("sha")]
    if not pushes:
        return ""
    newest = max(enumerate(pushes), key=lambda p: (str(p[1].get("ts") or ""), p[0]))
    return str(newest[1]["sha"])


def verdict(state: MergeState, branch: str, pushed: str, declined: bool = False) -> Verdict:
    """What to do about one pull request, the first row that holds: it is merged or closed (`closed`); it is a
    draft (`draft`); GitHub's head branch is not the run's (`branch`); its head is not what the runner pushed last
    (`head_moved`: a person pushed, or a push never landed); a person rejected the last sync (`declined`);
    GitHub calls it `CONFLICTING` or `DIRTY` (a sync, reason `conflicts`); GitHub has not decided yet (`unknown`);
    anything else has nothing to sync (`mergeable`). A failed `gh` read never gets here: the caller records
    `Verdict("skip", "unknown", <error>)`."""
    if state.state in ("MERGED", "CLOSED"):
        return Verdict("skip", "closed", state.state)
    if state.draft:
        return Verdict("skip", "draft")
    if state.branch != branch:
        return Verdict("skip", "branch", state.branch)
    if state.head != pushed:
        return Verdict("skip", "head_moved")
    if declined:
        return Verdict("skip", "declined")
    if state.mergeable == "CONFLICTING" or state.merge_state == "DIRTY":
        return Verdict("sync", "conflicts")
    if state.mergeable == "UNKNOWN":
        return Verdict("skip", "unknown")
    return Verdict("skip", "mergeable", state.merge_state)


def declined(record_events: list[list[dict]]) -> bool:
    """True when a person rejected the last record: it is cancelled with reason `rejected`. Only the last record
    counts (the list is in creation order), so a newer record lifts an older rejection."""
    return bool(record_events) and any(
        e.get("type") == "run_cancelled" and e.get("reason") == "rejected" for e in record_events[-1])


def failed_in_a_row(records_events: list[list[dict]]) -> int:
    """How many syncs went by with none finishing `ok`: the `pr_synced` events, across the records in order, since
    the latest `pr_sync_finished` with `outcome` `ok` or `hitl_approved`, whichever comes last. Only a record's own
    `pr_synced` counts: a run's `auto_merge_synced` or `base_synced` never does."""
    count = 0
    for events in records_events:
        for e in events:
            kind = e.get("type")
            if kind == "hitl_approved" or (kind == "pr_sync_finished" and e.get("outcome") == "ok"):
                count = 0
            elif kind == "pr_synced":
                count += 1
    return count
