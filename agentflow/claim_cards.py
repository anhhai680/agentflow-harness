"""Other machines' claims as the Board and `backlog list` show them (D5): which cached claims decide their item's
state, the read-only card and the wording.

It compares claims with the runs here, which `claims.py` knows nothing of. `now` is an argument, and nothing here runs
git or reads a file. It never imports `backlog`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from agentflow import claims, module_queue, sources, work_source
from agentflow.issue_cards import TITLE_MAX, _one_line

if TYPE_CHECKING:
    from datetime import datetime

    from agentflow.config import Config
    from agentflow.state import Run

NOTE_MAX = 300


def cached_claims(cfg: Config, state: dict) -> dict[str, claims.Claim]:
    """The claims the last `refresh` read from `origin` (`state["claims"]`), each checked again (`claims.restore`):
    the state file is on disk, so an entry that is not a claim this pack can read is left out. `{}` outside a
    `backlog` pack or with `backlog.claims` off. Reads no git."""
    if work_source.kind(cfg) != "backlog" or not cfg.backlog.claims:
        return {}
    cached = state.get("claims")
    if not isinstance(cached, dict):
        return {}
    found: dict[str, claims.Claim] = {}
    for item_id, record in list(cached.items())[:claims.LIST_MAX]:
        held = claims.restore(cfg, item_id, record)
        if held is not None:
            found[item_id] = held
    return found


def claims_note(cfg: Config, state: dict) -> str:
    """The Board's claims note: the last `refresh`'s, as one capped line; `claims are off` at once when
    `backlog.claims` is false; `""` outside a `backlog` pack."""
    if work_source.kind(cfg) != "backlog":
        return ""
    if not cfg.backlog.claims:
        return claims.OFF.format(why="backlog.claims is false")
    note = state.get("claims_note")
    return claims.one_line(note, NOTE_MAX) if isinstance(note, str) else ""


def own_claim(item_id: str, held: claims.Claim, runs: list[Run]) -> bool:
    """`held` is the claim of a run here: a run of `item_id` whose id is the claim's."""
    return bool(held.run) and any(
        r.id == held.run and str((r.state.get("params") or {}).get("module")) == item_id for r in runs)


def _origin_done(state: dict) -> set[str]:
    """The items `done` in the file at `origin/<fork_from>` as the last `refresh` recorded them (`origin_done`), each
    a module id. The state file is on disk: anything else in it is ignored."""
    found = state.get("origin_done")
    if not isinstance(found, list):
        return set()
    return {i for i in found[:claims.LIST_MAX] if isinstance(i, str) and sources.MODULE_ID.fullmatch(i)}


def shown_claims(pic: dict, held: dict[str, claims.Claim]) -> dict[str, claims.Claim]:
    """The claims of `held` that decide their item's state (D5), for the Board and `backlog list` alike: not on a
    `dropped` item, not on a `done` one (the file here says so, the file at `origin/<fork_from>` does as the last
    `refresh` read it, or the done evidence does), not on an item whose run here still holds it
    (`module_queue.issue_run_holds`: the run's own phase wins), and not the claim of a run here. A failed, cancelled
    or archived run here gave the item up, so another machine's claim on it is shown. `pic` is the dict
    `backlog._picture` builds, and the function reads its `entries`, `runs`, `state` and `file_items`."""
    by_entry = {e["id"]: e for e in pic["entries"]}
    runs = {r.id: r for r in pic["runs"]}
    done_on_origin = _origin_done(pic["state"])
    shown: dict[str, claims.Claim] = {}
    for item_id, claim in held.items():
        file_item = pic["file_items"].get(item_id)
        entry = by_entry.get(item_id)
        if file_item is not None and file_item.status in ("dropped", "done"):
            continue
        if item_id in done_on_origin or (entry is not None and entry["status"] == "done"):
            continue
        local = runs.get(entry.get("run_id")) if entry is not None else None
        if local is not None and module_queue.issue_run_holds(local):
            continue
        if own_claim(item_id, claim, pic["runs"]):
            continue
        shown[item_id] = claim
    order = {item_id: i for i, item_id in enumerate(pic["file_items"])}
    return {i: shown[i] for i in sorted(shown, key=lambda i: (order.get(i, len(order)), i))}


def claim_fields(cfg: Config, held: claims.Claim, now: datetime) -> dict:
    """What a person sees of a claim: validated fields only, its age in seconds (None when unreadable) and
    whether it is stale (`backlog.claim_stale_h`)."""
    age = claims.age_s(held, now)
    return {"phase": held.phase, "status": held.status, "by": held.by, "run": held.run, "updated": held.updated,
            "age_s": None if age is None else round(age), "stale": claims.is_stale(held, cfg.backlog.claim_stale_h, now),
            "unreadable": claims.one_line(held.unreadable)}


def remote_card(cfg: Config, item_id: str, held: claims.Claim, pic: dict, lane: str | None, now: datetime) -> dict:
    """The Board's read-only card of another machine's claim: in the claim's phase column, or `Backlog` when the
    claim is unreadable."""
    file_item = pic["file_items"].get(item_id)
    title = (file_item.title if file_item is not None else "") or item_id
    item_lane = held.lane or (file_item.lane if file_item is not None else "") or lane or ""
    return {"key": f"claim:{item_id}", "id": item_id, "title": _one_line(title, TITLE_MAX), "lane": item_lane,
            "column": "Backlog" if held.unreadable else held.phase, **claim_fields(cfg, held, now)}


def claim_detail(fields: dict) -> str:
    """`backlog list`'s words for a claim on `origin`."""
    if fields["unreadable"]:
        return f"unreadable claim on origin: {fields['unreadable']}"
    stale = ", stale" if fields["stale"] else ""
    return f"claimed by {fields['by']} ({fields['status']}, run {fields['run']}{stale})"
