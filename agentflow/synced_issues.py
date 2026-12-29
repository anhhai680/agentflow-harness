"""The Backlog's synced issues of GitHub, GitLab and Azure Boards: checking the cached ones and each host's wording.

`backlog` owns `backlog_state.json` and the cards themselves; nothing here writes, and this module never imports it.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from agentflow import boards_sync, claims_boards, integrations_run
from agentflow.issue_cards import GITHUB_HOST, IssueHost, _cached_card, host_name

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
