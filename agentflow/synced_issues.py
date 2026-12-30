"""The Backlog's synced issues of GitHub, GitLab and Azure Boards: reading them, checking the cached ones, the check at
the moment of starting, and each host's wording.

`backlog` owns `backlog_state.json` and the cards themselves; nothing here writes, and this module never imports it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agentflow import boards_sync, claims_boards, integrations_run, module_queue, tracker
from agentflow.alert_cards import reason_of as _reason
from agentflow.forge import HostError
from agentflow.issue_cards import (
    GITHUB_HOST, ISSUES_MAX, UNKNOWN_GITLAB, UNKNOWN_OLD_GH, IssueHost, _cached_card, _fold, _here, _label_names,
    _parse_issues, _parse_refs, host_for, host_name, with_blockers,
)
from agentflow.state import list_runs

if TYPE_CHECKING:
    from agentflow.config import Config

ISSUE_MODULE = "issue-{number}"  # the module of an issue-backed run in the module lane: never from the issue's text
ISSUE_RESPONSIBILITY = "GitHub issue #{number}"  # its capability-map row's responsibility, fixed text too
ALL_ISSUES = "*"  # an `issues.sync_label` that syncs every open issue, whatever its labels
TAKEN =("carries the in-progress label, but no run on this machine is working on it: someone else may be. "
         "Remove the label on GitHub to free it")
TAKEN_GITLAB = TAKEN.replace("GitHub", "GitLab")
ISSUE_RESPONSIBILITY_GITLAB = "GitLab issue #{number}"  # ISSUE_RESPONSIBILITY's GitLab wording
TAKEN_BOARDS = ("carries the in-progress tag, but no run on this machine is working on it: someone else may be. "
                "Remove the tag on Azure Boards to free it")  # TAKEN's Boards wording (claims off)
ISSUE_RESPONSIBILITY_BOARDS = "Azure Boards work item AB#{number}"  # ISSUE_RESPONSIBILITY's Boards wording
BOARDS = "azure_boards"  # `cfg.hosts.tracker` of a repository whose work items come from Azure Boards
ISSUE_MODULE_BOARDS = "ab-{number}"  # ISSUE_MODULE's Boards form: the number alone, never the work item's text
BOARDS_SYNC_OFF = 'Azure Boards sync is off: set azure_boards.sync_tag in Settings ("*" for every work item).'


def boards(cfg: Any) -> bool:
    """Whether the repository's work items come from Azure Boards (`hosts.tracker`)."""
    return getattr(getattr(cfg, "hosts", None), "tracker", None) == BOARDS


def sync_on(cfg: Config) -> bool:
    """Whether the Backlog syncs issues: `issues.sync_label` on GitHub, `azure_boards.sync_tag` on Azure Boards. Pure
    over `cfg`: the Azure switch is `refreshed`'s check, not this one's."""
    return bool(cfg.azure_boards.sync_tag if boards(cfg) else cfg.issues.sync_label)


def issues_note(cfg: Config, state: dict) -> str:
    """The Backlog payload's `issues_note`: on a Boards repository with Azure DevOps on and no `azure_boards.sync_tag`,
    `BOARDS_SYNC_OFF` (computed from `cfg`, never stored); otherwise the last sync's stored note while the sync is on."""
    if boards(cfg) and not integrations_run.azure_off(cfg) and cfg.azure_boards.sync_tag == "":
        return BOARDS_SYNC_OFF
    return state.get("issues_note") or "" if sync_on(cfg) else ""


def ref(number: str, pic: dict) -> str:
    """How a text names synced issue `number`: `AB#N` on Azure Boards (`pic["boards"]`), else `issue #N`."""
    return f"AB#{number}" if pic.get("boards") else f"issue #{number}"


def module_of(number: str, pic: dict) -> str:
    """The module derived from synced issue `number`: `ab-<N>` on Azure Boards, else `issue-<N>`; never from its text."""
    return (ISSUE_MODULE_BOARDS if pic.get("boards") else ISSUE_MODULE).format(number=number)


def ref_text(cfg: Config, number: str) -> str:
    """`ref` for a caller that has `cfg` and no picture."""
    return ref(number, {"boards": boards(cfg)})


def issue_module(cfg: Config, number: str) -> str:
    """`module_of` for a caller that has `cfg` and no picture."""
    return module_of(number, {"boards": boards(cfg)})


def leaves_text(cfg: Config, number: str) -> str:
    """Why a synced issue's card cannot be removed from the page: it leaves when the host stops listing it."""
    if boards(cfg):
        tag = cfg.azure_boards.sync_tag
        if tag == boards_sync.ALL_ITEMS:
            return f"AB#{number} leaves Backlog when it is closed on Azure Boards"
        return f"AB#{number} leaves Backlog when it is closed or loses the {tag!r} tag on Azure Boards"
    label = cfg.issues.sync_label
    if label == ALL_ISSUES:
        return f"issue #{number} leaves Backlog when it is closed on {host_name(cfg)}"
    return f"issue #{number} leaves Backlog when it is closed or loses the {label!r} label on {host_name(cfg)}"


def _synced_words(label: str) -> str:
    """How the board names the synced set: open issues `labelled 'x'`, or no words for `*` (every open issue)."""
    return "" if label == ALL_ISSUES else f" labelled {label!r}"


def _boards_reason(exc: BaseException) -> str:
    """Why a Boards sync failed, as the board may say it: an `AdoError`'s kind, a query-grammar text (the pack's own
    config, fixed words), else `refused`. Never a reply body."""
    kind = getattr(exc, "kind", None)
    if isinstance(exc, HostError) and isinstance(kind, str):
        return kind
    if isinstance(exc, ValueError) and str(exc).startswith("azure_boards."):
        return _reason(exc)
    return "refused"


def _sync_boards(cfg: Config, repo: Path, state: dict) -> dict:
    """`refreshed` for an Azure Boards tracker: what `tracker_azure.sync` read, the cache key as the label. With Azure
    DevOps off it returns nothing to save (the repository is parked, and the client is never loaded)."""
    if integrations_run.azure_off(cfg):
        return {}
    if not cfg.azure_boards.sync_tag:
        if state.get("issues_label"):
            return {"issues": [], "issues_label": "", "issues_note": ""}
        return {}
    from agentflow import tracker_azure  # here: a repository with Azure DevOps off never loads the client

    try:
        entries, key, note = tracker_azure.sync(cfg, repo)
    except (HostError, OSError, ValueError, TypeError, RecursionError) as exc:  # RecursionError: absurdly nested JSON
        return {"issues_note": f"Azure Boards not updated: {_boards_reason(exc)}"}
    if not entries:
        note = "; ".join(part for part in (boards_sync.empty_note(cfg.azure_boards), note) if part)
    return {"issues": entries, "issues_label": key, "issues_note": note,
            "issues_at": datetime.now(UTC).isoformat(timespec="seconds")}


def refreshed(cfg: Config, repo: Path, state: dict) -> dict:
    """Read the open issues that carry `issues.sync_label` (every open issue for `*`) and return the keys of
    `backlog_state.json` to save; `state` is that file as it is now. `issues_note` is the note the board shows (""
    when all is well), and {} means there is nothing to save. It never raises when the host fails: the note alone is
    returned, so the last list stays. On an Azure Boards tracker it reads the work items `azure_boards.sync_tag`
    selects instead (`_sync_boards`)."""
    if boards(cfg):
        return _sync_boards(cfg, repo, state)
    label = cfg.issues.sync_label
    if not label:
        if state.get("issues_label"):
            return {"issues": [], "issues_label": "", "issues_note": ""}
        return {}
    host = host_for(cfg, repo)
    try:
        source = tracker.for_repo(repo, cfg)
        reply, old_gh = source.open_issues(repo, None if label == ALL_ISSUES else label, ISSUES_MAX)
        issues = _parse_issues(cfg, reply, with_deps=not old_gh, host=host)
        if hasattr(source, "read_blockers"):  # GitLab: a card's blockers are a request of their own
            issues = with_blockers(source, issues, synced(cfg, state, host), host, datetime.now(UTC))
    except (HostError, OSError, ValueError, TypeError, RecursionError) as exc:  # RecursionError: absurdly nested JSON
        return {"issues_note": f"{host.name} issues not updated: {_reason(exc)}"}
    notes = [f"only the first {ISSUES_MAX} open issues{_synced_words(label)} are shown"] if len(reply) >= ISSUES_MAX else []
    if old_gh:
        notes.append(f"issue dependencies not read: {UNKNOWN_OLD_GH}")
    notes += [UNKNOWN_GITLAB] if any(issue["deps_note"] == UNKNOWN_GITLAB for issue in issues) else []
    note = "; ".join(notes)
    return {"issues": issues, "issues_label": label, "issues_note": note,
            "issues_at": datetime.now(UTC).isoformat(timespec="seconds")}


def synced(cfg: Config, state: dict, host: IssueHost = GITHUB_HOST) -> list[dict]:
    """The cached issues, while they were read for the current `issues.sync_label` (on Azure Boards, for the current
    filter: `boards_sync.cache_key`) and their lane still exists. Every field is checked again as untrusted input."""
    on_boards = boards(cfg)
    if on_boards:
        label = boards_sync.cache_key(cfg.azure_boards) if cfg.azure_boards.sync_tag else ""
    else:
        label = cfg.issues.sync_label
    if not label or state.get("issues_label") != label or not isinstance(state.get("issues"), list):
        return []
    out = []
    for entry in state["issues"]:
        if not (isinstance(entry, dict) and isinstance(entry.get("number"), str) and entry.get("lane") in cfg.lanes):
            continue
        url = entry.get("url")
        if on_boards:
            match = boards_sync.WEB_URL.fullmatch(url) if isinstance(url, str) and len(url) <= boards_sync.URL_MAX else None
        else:
            match = host.own.fullmatch(url) if isinstance(url, str) else None
        checked = _cached_card(entry, match, host)
        if on_boards:
            claim = entry.get("claim")
            checked["epic"] = entry.get("epic") is True
            checked["claim"] = None if claim is None else boards_sync.cached_claim(claim)
        out.append(checked)
    return out


def _waiting_on(repo: Path, refs: list[dict], state: dict) -> list[dict]:
    """The `refs` (a blocker's `{"number", "state", "repo"}`) that are not done: still open, or closed with a run here
    whose pull request is not merged."""
    runs = {r.id: r for r in list_runs(repo)}
    merged = {k: v for k, v in (state.get("merged") or {}).items() if isinstance(k, str)}
    return [ref for ref in refs if not module_queue.issue_ref_done(ref, runs, merged)]


def _taken_now_boards(cfg: Config, repo: Path, number: str, state: dict) -> str | None:
    """`taken_now` on Azure Boards (D14): the work item itself, read at the moment of starting. Closed; tagged with
    the in-progress tag while claims are off (with claims on, A6's `take` refuses a tagged item with the holder's name
    and handles a race); its Predecessors unreadable; or a Predecessor not done. None when it is free or Azure Boards
    can't say (a failed read: the cached decision stands)."""
    if not cfg.azure_boards.sync_tag or integrations_run.azure_off(cfg):
        return None
    from agentflow import tracker_azure  # here: a repository with Azure DevOps off never loads the client

    ref = f"AB#{number}"
    try:
        status = tracker_azure.for_config(repo, cfg).status(number)
    except (HostError, OSError, ValueError, RecursionError):
        return None  # the run's own start asks again and stops on a real failure
    if status.closed:
        return f"{ref} is closed on Azure Boards"
    tag = boards_sync.fold(cfg.azure_boards.in_progress_tag)
    if not cfg.backlog.claims and tag and any(boards_sync.fold(found) == tag for found in status.tags):
        return f"{ref} {TAKEN_BOARDS}"
    if status.deps_note:
        return f"{ref}: its dependencies could not be read: {status.deps_note}"
    waiting = _waiting_on(repo, list(status.blocked_by), state)
    if waiting:  # numbers and a state word only: never a title
        return f"{ref} is blocked: runs after " + ", ".join(f"AB#{blocker['number']} (open)" for blocker in waiting)
    return None


def taken_now(cfg: Config, repo: Path, number: str, state: dict) -> str | None:
    """Why issue `number` can't start, asked of its host at the moment of starting (the board's list can be a minute
    old): it was closed, someone put the in-progress label on it, or an issue it runs after is not done. None when
    it is free or the host can't say (a failed call: the cached decision stands). An old `gh` with no `blockedBy` is
    asked once more for the state and labels alone, and the cached decision on the blockers stands. On Azure Boards
    it asks the work item itself (`_taken_now_boards`). `state` is `backlog_state.json` as `backlog` read it."""
    if boards(cfg):
        return _taken_now_boards(cfg, repo, number, state)
    if not cfg.issues.sync_label:
        return None
    try:
        reply, old_gh = tracker.for_repo(repo, cfg).issue_status_facts(repo, number)
    except (HostError, OSError, ValueError, RecursionError):
        return None  # the run's own intake asks the host again and stops on a real failure
    if not isinstance(reply, dict):
        return None
    if str(reply.get("state") or "OPEN").upper() == "CLOSED":
        return f"issue #{number} was closed on {host_name(cfg)}"
    marker = cfg.issues.in_progress_label
    if marker and _fold(marker) in _label_names(reply.get("labels")):
        return f"issue #{number} {TAKEN_GITLAB if host_name(cfg) == 'GitLab' else TAKEN}"
    if old_gh:
        return None
    host = host_for(cfg, repo)
    issues = synced(cfg, state, host)
    # this repository is the one in the issue's own cached url, else in any synced issue's: all are of this one
    urls = [i["url"] for i in issues if i["number"] == number] + [i["url"] for i in issues]
    here = next((found for found in (_here(url, host) for url in urls) if found), None)
    refs, note = _parse_refs(reply.get("blockedBy"), here, host)
    if note:
        return f"issue #{number}: its dependencies could not be read: {note}"
    waiting = _waiting_on(repo, refs, state)
    if waiting:  # a number, a repository name and a state word only: never a title
        names = ", ".join(f"{ref['repo']}#{ref['number']} (open)" if ref["repo"] else f"issue #{ref['number']} (open)"
                          for ref in waiting)
        return f"issue #{number} is blocked: runs after {names}"
    return None


def taken_card(cfg: Config, entry: dict | None, now: datetime) -> tuple[str, dict]:
    """`(note, extra keys)` of a synced issue's card that someone else holds: `TAKEN`, `TAKEN_GITLAB`. Azure Boards with
    claims off: `TAKEN_BOARDS` (the tag is a plain marker). With claims on, the tag is a claim: the cached progress
    comment's owner, run, phase and update time, its age and whether it is stale (never, with no readable time),
    or the unknown owner when the entry has no claim. `age_s` and `stale` are computed here, never cached."""
    if not boards(cfg):
        return TAKEN_GITLAB if host_name(cfg) == "GitLab" else TAKEN, {}
    if not cfg.backlog.claims:
        return TAKEN_BOARDS, {}
    claim = (entry or {}).get("claim") or boards_sync.UNKNOWN_CLAIM
    by, run, phase, updated = claim["by"], claim["run"], claim["phase"], claim["updated"]
    age = claims_boards.age_s(updated, now)
    stale = claims_boards.is_stale(updated, cfg.backlog.claim_stale_h, now)
    if by == claims_boards.UNKNOWN and run == "":
        note = "taken by unknown owner (no agentflow progress comment)"
    else:
        note = f"taken by {by}: run {run}, phase {phase}, updated {updated}" + (", stale" if stale else "")
    return note, {"by": by, "run": run, "phase": phase, "updated": updated,
                  "age_s": None if age is None else round(age), "stale": stale}
