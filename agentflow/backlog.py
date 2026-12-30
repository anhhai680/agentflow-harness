"""The dashboard's Backlog: the cards a developer pulls into a run.

Two kinds of items share the column. Capability-map modules come from the map file (cached in
`runs/queue.json`); `backlog_cards` keeps the cards added on the page, in `runs/backlog.jsonl`, an append-only
`EventLog` that is replayed into `Backlog`. A card is deliberately not a run: it has no worktree, so it forks from a
current base branch when it starts, and the run state machine stays untouched. A person's edits of `backlog.yml` are
in `backlog_edits`.

Nothing starts by itself. `begin_start` re-checks the rules and records `item_starting`; `run_start` (on a worker
thread, one start at a time) calls `spawn_run` and records `item_started` or `item_failed`. A start that was
interrupted is never repeated: `settle_interrupted` turns it into a failure for a person to look at.

Names here are agentflow's own vocabulary (`issue`, `task`, `topic`, `new_module`, `after`). Lanes, phases, the map
file and the base branch all come from `config.yaml`; this module names none of them.

Open GitHub issues that carry `issues.sync_label` (every open issue, when it is `*`) are a third kind: `refresh` saves what `synced_issues.refreshed`
reads (`gh issue list`) into `backlog_state.json`, and `snapshot` shows them from there (it never calls `gh`). An issue that carries
`issues.in_progress_label` with no run on this machine is "taken": someone else picked it up, so it cannot start.
Nothing from an issue's text reaches an argv, a module id, a map row or a refusal: an issue-backed run in the
module lane works on the derived module `issue-<N>`, and the issue is named only by its number.

On an Azure Boards tracker the same cards are work items: `azure_boards.sync_tag` is the gate (`synced_issues.sync_on`),
`synced_issues` reads them through `tracker_azure.sync`, a card is labelled `AB#<N> · <title>`, and the in-progress tag is the
claim (`synced_issues.taken_card`: its owner, phase and age, from the cached progress comment).

Open Dependabot alerts are a fourth kind, when `vuln.sync` is on: `refresh` saves what `alert_cards` reads into
`backlog_state.json`. With `vuln.batch` (the default) they are one card, `alert:all`, whose Start runs the vuln lane with
`--all-alerts`. With it off, a group's card is `alert:<N>` (N: its lowest alert number) and Start runs the lane on its
lowest alert with a patched version. `alert_cards` says when such a card can start, and why it can't.

Item keys are typed so they cannot clash: `module:<id>`, `card:<id>`, `issue:<number>`, `alert:<N|all>` and `run:<id>`.
"""

from __future__ import annotations

import dataclasses
import json
import threading
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agentflow import (
    alert_cards, backlog_cards, backlog_edits, backlog_file, boards_sync, claim_cards, claim_sync, claims,
    claims_boards, finished, intake, module_queue, sources, synced_issues, vuln, work_source,
)
from agentflow.alert_cards import alerts_on as _alerts_on, reason_of as _reason, synced as _synced_alerts
from agentflow.backlog_cards import Backlog, Invalid, Item, Refused
from agentflow.backlog_file import BacklogItem
from agentflow.conditions import first_phase_with_work, make_ctx
from agentflow.gitops import commit_at, fetch_remote_branch, sync_branch
from agentflow.issue_cards import (  # `X as X`: moved there, and only tests still reach it through `backlog`
    ISSUE_REF_URL as ISSUE_REF_URL, ISSUE_URL as ISSUE_URL, LABEL_MAX as LABEL_MAX,
    REF_URL_MAX as REF_URL_MAX, REFS_MAX as REFS_MAX, REPO_MAX as REPO_MAX, REPO_NAME as REPO_NAME,
    UNKNOWN_BAD as UNKNOWN_BAD, UNKNOWN_CACHE, UNKNOWN_TRUNCATED as UNKNOWN_TRUNCATED,
    _clean_title, _one_line, host_for, host_name,
)
from agentflow.state import TERMINAL, Run, list_runs, runs_root
from agentflow.views import lane_first_phase, lane_phases

if TYPE_CHECKING:
    from agentflow.config import Config

STATE_NAME = "backlog_state.json"
INTERRUPTED = ("interrupted: the dashboard stopped while this card was starting. Check `git branch` and "
               "`agentflow status` for a run it may have created, then press Start if there is none")

_SPAWN_LOCK = threading.Lock()  # one start at a time: also closes the check-then-create race on a branch name
_STATE_LOCK = threading.Lock()  # backlog_state.json is read, changed and written by the refresh thread and by starts


# --------------------------------------------------------------------------- settings


def lane_labels(cfg: Config) -> dict[str, str]:
    """`lane: the words the page shows for it` from `dashboard.backlog.lane_labels`, for lanes that exist."""
    block = module_queue.backlog_settings(cfg).get("lane_labels")
    if not isinstance(block, dict):
        return {}
    return {str(lane): str(label) for lane, label in block.items() if lane in cfg.lanes}


# --------------------------------------------------------------------------- validation


def _label_of_run(run: Run) -> str:
    params = run.state.get("params") or {}
    if params.get("module"):
        return str(params["module"])
    if params.get("issue"):
        return synced_issues.ref(str(params["issue"]), {"boards": run.state.get("tracker") == synced_issues.BOARDS})
    if params.get("alert") or params.get("all_alerts"):
        return f"alert #{params['alert']}" if params.get("alert") else alert_cards.ALL_LABEL
    return _one_line(str(params.get("task") or params.get("topic") or run.id), 40)


# --------------------------------------------------------------------------- the picture


def _state_path(repo: Path) -> Path:
    return runs_root(repo) / STATE_NAME


def _load_state(repo: Path) -> dict:
    try:
        data = json.loads(_state_path(repo).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_state(repo: Path, **changes: Any) -> None:
    with _STATE_LOCK:
        data = _load_state(repo)
        data.update(changes)
        path = _state_path(repo)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)


# --------------------------------------------------------------------------- synced GitHub issues


def sync_issues(cfg: Config, repo: Path) -> str:
    """Save what `synced_issues.refreshed` returns into `backlog_state.json`; returns the note the board shows ("" when
    all is well). It never raises when the host fails."""
    repo = Path(repo)
    changes = synced_issues.refreshed(cfg, repo, _load_state(repo))
    if changes:
        _save_state(repo, **changes)
    return changes.get("issues_note", "")


# --------------------------------------------------------------------------- synced Dependabot alerts


def sync_alerts(cfg: Config, repo: Path) -> str:
    """Save what `alert_cards.read` returns into `backlog_state.json`; returns the note the board shows ("" when all is
    well). With the sync off it clears the cached groups instead. It never raises when `gh` fails."""
    repo = Path(repo)
    if not _alerts_on(cfg):
        if _load_state(repo).get("alerts"):
            _save_state(repo, alerts=[], alerts_note="")
        return ""
    changes = alert_cards.refreshed(cfg, repo, _load_state(repo).get("alert_prs"))
    _save_state(repo, **changes)
    return changes["alerts_note"]


def _issue_item(number: str, pic: dict) -> BacklogItem | None:
    """The item of `backlog.yml` that names `issue: <number>` (the first in file order, whatever its status: a
    dropped or done item still absorbs its issue's card), or None."""
    return next((i for i in pic["file_items"].values() if i.issue is not None and str(i.issue) == number), None)


def _issue_blocker(number: str, pic: dict) -> str | None:
    """Why synced issue `number` is not a Backlog card of its own: an item of the file, a run, a card or a module
    here has it."""
    item = _issue_item(number, pic)
    if item is not None:
        if item.status == "dropped":
            return f"{synced_issues.ref(number, pic)} is the dropped item {item.id}"
        return f"{synced_issues.ref(number, pic)} is item {item.id}: start module:{item.id} instead"
    for run in pic["runs"]:
        if str((run.state.get("params") or {}).get("issue") or "") != number:
            continue
        if run.state["status"] not in TERMINAL:
            return f"{synced_issues.ref(number, pic)} already has a live run ({run.id})"
        if run.state["status"] == "done":
            return f"{synced_issues.ref(number, pic)} already has a run ({run.id}) whose pull request is open"
    for item in pic["book"].cards():
        if item.status in backlog_cards.LIVE and item.params.get("issue") == number:
            return f"{synced_issues.ref(number, pic)} is already card:{item.id}"
    module = synced_issues.module_of(number, pic)
    if any(n.id == module for n in pic["nodes"]):
        return f"{synced_issues.ref(number, pic)} is module {module}: start module:{module} instead"
    return None


def _issue_run_params(cfg: Config, lane: str, number: str, pic: dict) -> tuple[dict, dict | None]:
    """`(params, new_module)` for a run of `lane` from issue `number`. The module lane works on the derived module
    `issue-<N>` (a new map row in a capability map, a new item appended by the run's first commit in a `backlog`
    pack); nothing in either comes from the issue's text."""
    params: dict = {"issue": number}
    if lane != module_queue.module_lane(cfg):
        return params, None
    module = synced_issues.module_of(number, pic)
    params["module"] = module
    if any(n.id == module for n in pic["nodes"]):
        if {e["id"]: e for e in pic["entries"]}[module]["status"] != "backlog":
            raise Refused(f"module {module} already has a run or is done")
        return params, None
    if work_source.kind(cfg) in ("capability_map", "backlog"):
        return params, {"module": module, "responsibility": pic["responsibility"].format(number=number), "deps": []}
    return params, None


def _refuse_taken(number: str, pic: dict) -> None:
    """Refuse a synced issue that carries the in-progress marker with no live run here. On Azure Boards, with claims
    on, the refusal is A6's: the holder from the cached progress comment (or the unknown owner)."""
    entry = next((i for i in pic["issues"] if i["number"] == number), None)
    if entry is not None and entry.get("in_progress") and not any(
            str((r.state.get("params") or {}).get("issue") or "") == number for r in backlog_cards.live_runs(pic["runs"])):
        if not pic.get("boards"):
            raise Refused(f"issue #{number} {pic['taken']}")
        if pic.get("claims_on"):
            raise Refused(claims_boards.held_text(number, entry.get("claim") or boards_sync.UNKNOWN_CLAIM))
        raise Refused(f"AB#{number} {synced_issues.TAKEN_BOARDS}")


def _file_note(problems: list[backlog_file.Problem]) -> str:
    """The Board's note for a backlog file that cannot be read: its first file-level error (an item's own error
    keeps the item on the Board and is `validate`'s to report), or `""`."""
    for problem in problems:
        if problem.level == "error" and not problem.where.startswith("items["):
            return _one_line(f"backlog file {problem.where} {problem.message}", claim_cards.NOTE_MAX)
    return ""


NOT_STARTABLE = "runs in {lane}: only dashboard.backlog.module_lane items start from the Board"


def _startable(item: BacklogItem | None, lane: str | None) -> bool:
    """Whether a backlog item belongs to the module lane (an item with no `lane:` does)."""
    return item is None or not item.lane or item.lane == lane


def _picture(cfg: Config, repo: Path) -> dict:
    """Everything the board and the start rules need, read from files (no `gh`, no git)."""
    runs = list_runs(repo)
    file_items: list[BacklogItem] = []
    problems: list[backlog_file.Problem] = []
    digest = ""
    if work_source.kind(cfg) == "backlog":  # one read of the file, so the cards, dropped list, note and sha agree
        found, problems, digest = work_source.indexed_digest(cfg, repo)
        file_items = [item for _, item in found]
        nodes: list[sources.ModuleNode] = (
            [i for i in file_items if i.status != "dropped"] if module_queue.module_lane(cfg) else [])
    else:
        nodes = backlog_cards.map_nodes(cfg, repo)
    source = work_source.file(cfg, repo)
    mapped = cfg.work_source is not None and cfg.work_source.kind == "capability_map"
    if not nodes and mapped and module_queue.module_lane(cfg) and source is not None and not source.is_file():
        # no map file here: show what an earlier `agentflow queue` recorded, if anything (a pack with no work
        # source has no modules at all, so the board holds only the cards added on the page)
        nodes = [sources.ModuleNode(m["id"], list(m.get("deps") or [])) for m in module_queue.QueueState.load(repo).modules]
    mod_runs = module_queue.feature_runs(cfg, repo, runs)
    entries = module_queue.cached_entries(repo, nodes, mod_runs, hand_marks=work_source.hand_marks(cfg))
    book = Backlog.load(repo)
    state = _load_state(repo)
    merged = {k: v for k, v in (state.get("merged") or {}).items() if isinstance(k, str)}
    taken, responsibility = ((synced_issues.TAKEN_GITLAB, synced_issues.ISSUE_RESPONSIBILITY_GITLAB)
        if host_name(cfg) == "GitLab" else (synced_issues.TAKEN, synced_issues.ISSUE_RESPONSIBILITY_BOARDS
        if synced_issues.boards(cfg) else synced_issues.ISSUE_RESPONSIBILITY))
    pic = {"runs": runs, "nodes": nodes, "entries": entries, "book": book, "state": state, "taken": taken,
           "claims": claim_cards.cached_claims(cfg, state), "boards": synced_issues.boards(cfg), "claims_on": bool(cfg.backlog.claims),
           "issues": synced_issues.synced(cfg, state, host_for(cfg, repo)), "file_items": {i.id: i for i in file_items},
           "dropped": [{"id": i.id, "title": i.title} for i in file_items if i.status == "dropped"],
           "file_note": _file_note(problems), "backlog_sha256": digest, "responsibility": responsibility}
    pic.update(alert_cards.picture(cfg, runs, _synced_alerts(cfg, state), state.get("alert_prs")))
    issues = []
    for entry in pic["issues"]:
        record = book.issue_overlay(entry["number"])
        item = _issue_item(entry["number"], pic)
        issues.append({"number": entry["number"], "blocked_by": entry["blocked_by"],
                       "deps_complete": entry["deps_complete"], "on_board": _issue_blocker(entry["number"], pic) is None,
                       "starting": record is not None and record.status == "starting",
                       "module": item.id if item is not None else synced_issues.module_of(entry["number"], pic)})
    pic["view"] = module_queue.dependency_view(
        nodes, entries, book.cards(), merged=merged, runs={r.id: r for r in runs}, noun=work_source.noun(cfg),
        issues=issues)
    return pic


def _module_issue(module: str, pic: dict) -> str | None:
    """The synced issue that item `module` of `backlog.yml` names, else the synced issue whose derived module
    (`synced_issues.ISSUE_MODULE`, `ab-<N>` on Azure Boards) is `module`, or None."""
    item = pic["file_items"].get(module)
    if item is not None and item.issue is not None and any(i["number"] == str(item.issue) for i in pic["issues"]):
        return str(item.issue)
    return next((i["number"] for i in pic["issues"] if synced_issues.module_of(i["number"], pic) == module), None)


def _deps_unknown(key: str, params: dict, pic: dict) -> str | None:
    """Why the blockers of the synced issue behind `key` (`issue:N`, a form card whose `params.issue` is a synced
    N, or the module derived from a synced N) are not known: the entry's `deps_note`. None when they are known, or
    `key` is not tied to a synced issue."""
    kind, _, name = key.partition(":")
    if kind == "issue":
        number = name
    elif kind == "card":
        number = str(params.get("issue") or "")
    else:
        number = (_module_issue(name, pic) or "") if kind == "module" else ""
    entry = next((i for i in pic["issues"] if i["number"] == number), None)
    if entry is None or entry["deps_complete"]:
        return None
    return entry["deps_note"] or UNKNOWN_CACHE


def _label_of(key: str, pic: dict) -> str:
    kind, _, name = key.partition(":")
    if kind == "card":
        item = pic["book"].items.get(name)
        return item.label if item else name
    if kind == "run":
        run = next((r for r in pic["runs"] if r.id == name), None)
        return _label_of_run(run) if run else name
    if kind == "issue":
        return synced_issues.ref(name, pic)
    if kind == "alert":
        return alert_cards.ALL_LABEL if name == alert_cards.ALL else f"alert #{name}"
    return name


def _first_phase(cfg: Config, repo: Path, lane: str, module: str | None) -> str | None:
    """The column a card moves to when it starts: its lane's first phase, or for a map module, the first phase its
    run has work in. A finished spec has nothing left in `define`, so that module's run begins with `plan`."""
    if module is not None:
        found = first_phase_with_work(cfg, lane, make_ctx(cfg, repo, lane, {"module": module}))
        if found is not None:
            return found
    return lane_first_phase(cfg, lane)


def _committed(item: BacklogItem) -> str:
    """How `refresh` records an item of the file at the `fork_from` tip, to compare with the work tree's."""
    return json.dumps(dataclasses.asdict(item), sort_keys=True)


def _is_local(item: BacklogItem, committed: Any) -> bool:
    """Whether the work tree's `item` is missing from, or differs from, the file at the `fork_from` tip as the last
    `refresh` recorded it (`committed_items`). False before any refresh has recorded it: not known yet."""
    if not isinstance(committed, dict):
        return False
    return committed.get(item.id) != _committed(item)


def _item_fields(item: BacklogItem) -> dict:
    """The fields the page's Edit form shows and sends back (`backlog_edits.EDIT_KEYS`)."""
    return {"title": item.title, "lane": item.lane, "status": item.status, "depends_on": list(item.deps),
            "issue": item.issue, "spec": item.spec, "notes": item.notes}


def _issue_extra(item: BacklogItem, pic: dict) -> dict:
    """The extra card fields of an item that names a synced issue: its `url`. Empty for any other item."""
    entry = None if item.issue is None else next((i for i in pic["issues"] if i["number"] == str(item.issue)), None)
    return {} if entry is None else {"url": entry.get("url") or ""}


def snapshot(cfg: Config, repo: Path, now: datetime | None = None) -> dict:
    """The Backlog column for the board: `cards`, the finished modules (`done`, each with its `reason`, and
    `done_note`, the error from reading the hand marks or `""`), the New task form (`new_task`, `lane_phases`,
    `after_choices`) and the last base-branch sync note. In a `backlog` pack, `backlog_sha256` is the sha-256 of the
    file's bytes the cards were read from (`""` when it was not read), and each file card carries `item` (its
    `backlog_edits.EDIT_KEYS` fields) and `local` (`_is_local`). `remote_claims` are the other machines' claims the last `refresh`
    cached that decide their item's state (`claim_cards.shown_claims`), one read-only card each
    (`claim_cards.remote_card`); such an item has no card in `cards`. `claims_note` says why there are none to show,
    or that `origin` could not be read. It runs no git and no `gh`."""
    repo = Path(repo)
    now = now or datetime.now(UTC)
    pic = _picture(cfg, repo)
    view, book, lane = pic["view"], pic["book"], module_queue.module_lane(cfg)
    cards: list[dict] = []
    remote = claim_cards.shown_claims(pic, pic["claims"])

    def make(key: str, kind: str, ident: str, label: str, item_lane: str, item: Item | None,
             module: str | None = None, **extra: Any) -> dict:
        info = view.get(key, {"blocked_by": [], "parallel_with": [], "parallel": False})
        failure = item.failure if item is not None else None
        unknown = _deps_unknown(key, getattr(item, "params", None) or {}, pic)
        if item is not None and item.status == "starting":
            status = "starting"
        elif info["blocked_by"] or unknown:
            status = "blocked"
        else:
            status = "parallel" if info["parallel"] else "ready"
        if unknown and status != "starting":
            extra["note"] = f"Dependencies unknown: {unknown}"
        elif info.get("cycle") and kind == "issue":
            extra["note"] = info["cycle"]
        extra.setdefault("blocks", [])
        return {
            "key": key, "kind": kind, "id": ident, "label": label, "lane": item_lane, "status": status,
            "blocked_by": info["blocked_by"],
            "parallel_with": [{"key": k, "label": _label_of(k, pic)} for k in info["parallel_with"]],
            "parallel": info["parallel"], "failure": failure,
            "first_phase": _first_phase(cfg, repo, item_lane, ident if kind == "module" else module),
            "removable": item is not None and item.source == "form" and item.status == "backlog",
            "to_phase": item.to_phase if item else None, **extra,
        }

    by_entry = {e["id"]: e for e in pic["entries"]}
    committed = pic["state"].get("committed_items")
    live_issues = {str((r.state.get("params") or {}).get("issue") or "") for r in backlog_cards.live_runs(pic["runs"])}
    by_number = {i["number"]: i for i in pic["issues"]}
    taken = {i["number"] for i in pic["issues"] if i.get("in_progress") and i["number"] not in live_issues}
    for node in pic["nodes"]:
        entry = by_entry[node.id]
        if entry["status"] != "backlog" or node.id in remote:  # a claim elsewhere is its own card (D5)
            continue
        file_item = pic["file_items"].get(node.id)
        if file_item is None:
            cards.append(make(f"module:{node.id}", "module", node.id, node.id, lane or "", book.overlay(node.id),
                              deps=list(node.deps), note=entry.get("blocked")))
            continue
        startable = _startable(file_item, lane)
        title = file_item.title or node.id
        card = make(f"module:{node.id}", "module", node.id, title, file_item.lane or lane or "", book.overlay(node.id),
                    deps=list(node.deps), note=entry.get("blocked"), title=title, planning=file_item.status,
                    startable=startable, local=_is_local(file_item, committed), **_issue_extra(file_item, pic))
        card["item"] = _item_fields(file_item)  # not through `make`, whose `item` is the card's log record
        if not startable:
            card["note"] = NOT_STARTABLE.format(lane=file_item.lane)
        if "url" in card and str(file_item.issue) in taken and card["status"] != "starting":
            card["status"], card["note"] = "taken", synced_issues.taken_card(cfg, by_number.get(str(file_item.issue)), now)[0]
        cards.append(card)
    for item in book.cards():
        if item.status in ("started", "removed"):
            continue
        card = make(f"card:{item.id}", "card", item.id, item.label, item.lane, item,
                    deps=[*item.after, *item.deps], new=item.new_module is not None)
        if item.params.get("issue") in taken and card["status"] != "starting":
            card["status"], card["note"] = "taken", synced_issues.taken_card(cfg, by_number.get(item.params["issue"]), now)[0]
        cards.append(card)
    for entry in pic["issues"]:
        number = entry["number"]
        if _issue_blocker(number, pic) is not None:
            continue
        module = synced_issues.module_of(number, pic) if entry["lane"] == lane else None
        blockers = list(dict.fromkeys(module_queue.issue_key(r) for r in entry["blocked_by"]))
        blocks = [{"key": module_queue.issue_key(r),
                   "label": f"AB#{r['number']}" if pic["boards"]
                   else f"{r['repo']}#{r['number']}" if r["repo"] else f"#{r['number']}"} for r in entry["blocks"]]
        label = f"{'AB' if pic['boards'] else ''}#{number} · {entry.get('title') or ''}".rstrip(" ·")
        card = make(f"issue:{number}", "issue", number, label, entry["lane"], book.issue_overlay(number), module=module,
                    deps=blockers, issue=number, url=entry.get("url") or "", blocks=blocks,
                    **({"epic": entry.get("epic") is True} if pic["boards"] else {}))
        if number in taken and card["status"] != "starting":
            card["status"] = "taken"
            card["note"], fields = synced_issues.taken_card(cfg, entry, now)
            card.update(fields)
        if work_source.kind(cfg) == "backlog":
            # not while a start here is in flight, someone else works on it (the label, or a claim on `issue-<N>`):
            # that run appends `issue-<N>` itself; nor when an item already has that id
            card["addable"] = (entry["lane"] == lane and card["status"] not in ("starting", "taken")
                               and module not in remote and module not in pic["file_items"])
        cards.append(card)
    cards += alert_cards.cards(pic, make)
    done = [{"key": f"module:{n.id}", "id": n.id, "reason": by_entry[n.id].get("done_reason") or finished.MERGED}
            for n in pic["nodes"] if by_entry[n.id]["status"] == "done"]
    live_runs = [{"key": f"run:{r.id}", "label": _label_of_run(r), "kind": "run"} for r in backlog_cards.live_runs(pic["runs"])]
    choices = [{"key": c["key"], "label": c["label"], "kind": c["kind"]} for c in cards if c["kind"] == "card"]
    choices += live_runs
    choices += [{"key": f"module:{n.id}", "label": n.id, "kind": "module"} for n in pic["nodes"]
                if by_entry[n.id]["status"] != "done"]
    forms = backlog_cards.new_task(cfg)
    return {
        "cards": cards,
        "done": done,
        "done_note": (finished.read_marks(repo)[1] or "") if work_source.hand_marks(cfg) else "",
        "new_task": forms,
        "lane_phases": {ln: lane_phases(cfg, ln) for ln in forms},
        "lane_labels": lane_labels(cfg),
        "after_choices": choices,
        "modules": [n.id for n in pic["nodes"]],
        "skipped": work_source.skipped(cfg, repo),
        "dropped": pic["dropped"],
        "backlog_note": pic["file_note"],
        "backlog_sha256": pic["backlog_sha256"],
        "sync_note": pic["state"].get("sync_note") or "",
        "issues_note": synced_issues.issues_note(cfg, pic["state"]),
        "alerts_note": pic["state"].get("alerts_note") or "" if _alerts_on(cfg) else "",
        "remote_claims": [claim_cards.remote_card(cfg, i, c, pic, lane, now) for i, c in remote.items()],
        "claims_note": claim_cards.claims_note(cfg, pic["state"]),
    }


# --------------------------------------------------------------------------- marking a module done by hand

QUEUE_RUNNING = "the queue is running; the Backlog shows it on its next refresh"


def _known_module(cfg: Config, repo: Path, module: str) -> None:
    if module not in [n.id for n in backlog_cards.map_nodes(cfg, repo)]:
        raise Invalid(f"{module!r} is not a module of this {work_source.noun(cfg)}")


def _reassess(cfg: Config, repo: Path) -> list[str]:
    """Record the new state in `queue.json` under the queue lock; when `agentflow queue` holds it, the change
    stays and the Backlog shows it from the marks file until the next refresh."""
    try:
        with module_queue.queue_lock(repo):
            if backlog_cards.map_nodes(cfg, repo):
                module_queue.assess_modules(cfg, repo)
    except module_queue.QueueBusy:
        return [QUEUE_RUNNING]
    return []


def mark_done(cfg: Config, repo: Path, module: str, by: str) -> list[str]:
    """Mark `module` done by hand; the lines to print. `Invalid` when it is not a module, `Refused` when it has a
    live run, `ValueError` (with how to repair it) when the marks file is unreadable."""
    repo = Path(repo)
    _known_module(cfg, repo, module)
    error = finished.read_marks(repo)[1]
    if error:
        raise ValueError(error)
    run = module_queue.feature_runs(cfg, repo).get(module)
    if run is not None and run.state["status"] in module_queue._LIVE:
        raise Refused(f"{module} has a live run, {run.id} ({run.state['status']}); cancel it first or let it finish")
    finished.mark(repo, module, by)
    return [f"{module} marked done by hand", *_reassess(cfg, repo)]


def mark_not_done(cfg: Config, repo: Path, module: str, by: str) -> list[str]:
    """Take a hand mark off `module`, or, with none, veto the origin evidence or closed issue that says it is done (a
    merged module stays done). The lines to print; the errors are those of `mark_done`, less the live run."""
    repo = Path(repo)
    _known_module(cfg, repo, module)
    marks, error = finished.read_marks(repo)
    if error:
        raise ValueError(error)
    if (marks.get(module) or {}).get("state") == "done":
        finished.unmark(repo, module)  # a veto stays as it is: only the hand mark goes
        message = f"{module} hand mark removed"
    else:
        finished.veto(repo, module, by)
        message = f"{module} marked not done by hand: origin evidence and a closed issue are ignored"
    return [message, *_reassess(cfg, repo)]


# --------------------------------------------------------------------------- the backlog file from the command line


def backlog_view(cfg: Config, repo: Path, held: dict[str, claims.Claim] | None = None) -> list[dict]:
    """One dict per item of the backlog file, in file order, for `agentflow backlog list`: `id`, `title`, `lane`,
    `status` (the file's), `state`, `detail` and `claim`. `state` is the first that holds (D5): `dropped`, `done`
    (`detail` is the reason), the phase of the item's local run (`detail` is the run id), the phase of a claim on
    `origin` (`detail` names the claimant; `claim` holds its fields, else None), `blocked` (`detail` names the items
    it waits for), else the file's `ready` or `backlog`. A claim on an item the file lacks is one more row, with
    `status` "". The claims are `held`, or, when None, read from `origin` now (none when it can't be read)."""
    repo = Path(repo)
    if work_source.kind(cfg) != "backlog":
        return []
    if held is None:
        held = claims.survey(cfg, repo)[0] or {}
    now = datetime.now(UTC)
    pic = _picture(cfg, repo)
    remote = claim_cards.shown_claims(pic, held)
    by_entry = {e["id"]: e for e in pic["entries"]}
    runs = {r.id: r for r in pic["runs"]}
    out = []
    for item in pic["file_items"].values():
        entry = by_entry.get(item.id)
        state, detail, claim = item.status, "", None
        if item.status == "dropped":
            state = "dropped"
        elif entry is not None and entry["status"] == "done":
            state, detail = "done", entry.get("done_reason") or finished.MERGED
        elif item.status == "done":
            state, detail = "done", finished.FILE_SAYS
        elif item.id in remote:  # `shown_claims` left out a claim a run here still holds the item against
            claim = claim_cards.claim_fields(cfg, remote[item.id], now)
            state, detail = claim["phase"] or "claimed", claim_cards.claim_detail(claim)
        elif entry is not None and entry.get("run_id") in runs:
            state, detail = str(runs[entry["run_id"]].state.get("phase") or "running"), entry["run_id"]
        else:
            waiting = [b["key"].partition(":")[2] for b in pic["view"].get(f"module:{item.id}", {}).get("blocked_by", [])]
            if waiting:
                state, detail = "blocked", ", ".join(waiting)
        out.append({"id": item.id, "title": item.title, "lane": item.lane, "status": item.status,
                    "state": state, "detail": detail, "claim": claim})
    for item_id, found in remote.items():
        if item_id not in pic["file_items"]:
            claim = claim_cards.claim_fields(cfg, found, now)
            out.append({"id": item_id, "title": item_id, "lane": found.lane, "status": "", "claim": claim,
                        "state": claim["phase"] or "claimed", "detail": claim_cards.claim_detail(claim)})
    return out


# --------------------------------------------------------------------------- the backlog file from the page


def add_issue_item(cfg: Config, repo: Path, number: str, sha: str) -> str:
    """Append the item `issue-<number>` for a synced issue to the backlog file in the work tree (nothing is committed)
    and return the file's new sha-256. The item is built here from the cache, never from the page: its id is
    `synced_issues.ISSUE_MODULE`, its title the issue's cached title (cleaned, one line, at most `backlog_file.TITLE_MAX`), its lane
    the issue's, its status `backlog`. `Refused` when the pack is not `backlog`, the issue is not synced, its lane is
    not the module lane, an item (any status) already names it or has the id, the issue is taken (the in-progress
    label) or `issue-<number>` is claimed on `origin`; `Invalid` for a number that is not digits; `backlog_file.Stale` for a stale `sha`."""
    repo = Path(repo)
    sha = backlog_edits.sha_arg(sha)
    if (not isinstance(number, str) or not (number.isascii() and number.isdigit()) or len(number) > 9
            or int(number) < 1):
        raise Invalid("number must be the number of a synced issue")
    if work_source.kind(cfg) != "backlog":
        raise Refused(backlog_edits.NEEDS_BACKLOG.format(noun=work_source.noun(cfg)))
    path = backlog_edits.file_path(cfg, repo)
    number = str(int(number))
    item_id = synced_issues.issue_module(cfg, number)
    ref = synced_issues.ref_text(cfg, number)
    with backlog_edits.FILE_LOCK:
        pic = _picture(cfg, repo)
        entry = next((i for i in pic["issues"] if i["number"] == number), None)
        if entry is None:
            raise Refused(f"{ref} is not a synced issue")
        if entry["lane"] != module_queue.module_lane(cfg):
            raise Refused(f"{ref} is not in the module lane ({entry['lane']}): only a module-lane issue "
                          "becomes an item")
        named = _issue_item(number, pic)
        if named is not None:
            raise Refused(f"{ref} is already the item {named.id}")
        if item_id in pic["file_items"]:
            raise Refused(f"an item has the id {item_id} already: it names another issue")
        blocker = _issue_blocker(number, pic)
        if blocker is not None:
            raise Refused(blocker)
        backlog_cards.refuse_starting_issue(number, synced_issues.ref(number, pic), pic["book"])
        _refuse_taken(number, pic)
        claim = claim_cards.shown_claims(pic, pic["claims"]).get(item_id)
        if claim is not None:
            raise Refused(f"{item_id} is claimed by {claim.by or 'another machine'}: its run appends the item")
        title = _clean_title(entry.get("title"))[: backlog_file.TITLE_MAX].strip()
        responsibility = pic["responsibility"].format(number=number)
        item = BacklogItem(id=item_id, deps=[], title=title or responsibility,
                           lane=entry["lane"], status="backlog", spec="", issue=int(number), notes="")
        return backlog_file.append_item(path, item, expect_sha=sha)


# --------------------------------------------------------------------------- starting


@dataclass
class StartJob:
    item_id: str
    key: str
    lane: str
    params: dict
    to_phase: str | None
    new_module: dict | None
    label: str = ""


def _spec_task(new_module: dict) -> str:
    """The `--task` text of a new module's run in a `specs` pack: its responsibility, then its dependencies."""
    deps = ", ".join(new_module.get("deps") or []) or "none"
    return f"{new_module['responsibility']}\n\nDepends on: {deps}"


def parse_key(key: Any) -> tuple[str, str]:
    kind, _, name = str(key).partition(":")
    if kind not in ("module", "card", "issue", "alert") or not name:
        raise Invalid("name a card (card:<id>), a module (module:<id>), an issue (issue:<number>) "
                      "or an alert group (alert:<number>, or alert:all)")
    if kind == "issue" or (kind == "alert" and name != alert_cards.ALL):
        try:
            name = str(int(intake.issue_number(name) if kind == "issue" else vuln.alert_number(name)))
        except ValueError as exc:
            raise Invalid(str(exc)) from exc
    return kind, name


def begin_start(cfg: Config, repo: Path, key: str, confirm: bool = False) -> StartJob:
    """Check that `key` may start now and record `item_starting`. `Refused` (409) says why not.

    A backlog item whose status is `backlog` (an idea) starts only with `confirm`; the caller asks for a second click."""
    repo = Path(repo)
    kind, name = parse_key(key)
    reason = module_queue.usage_hold(cfg)
    if reason is not None:
        raise Refused(f"the usage window holds new runs: {reason}")
    log = backlog_cards.card_log(repo)
    with log.locked():
        pic = _picture(cfg, repo)
        book: Backlog = pic["book"]
        lane = module_queue.module_lane(cfg)
        if kind == "module":
            node = next((n for n in pic["nodes"] if n.id == name), None)
            if node is None:
                raise Refused(f"module {name} is not in the {work_source.noun(cfg)}"
                              + ("" if lane else " (dashboard.backlog.module_lane is not set)"))
            if {e["id"]: e for e in pic["entries"]}[name]["status"] != "backlog":
                raise Refused(f"module {name} already has a run or is done")
            item = book.overlay(name)
            params, new_module, to_phase, item_lane = {"module": name}, None, None, lane or ""
            file_item = pic["file_items"].get(name)
            if not _startable(file_item, lane):
                raise Refused(NOT_STARTABLE.format(lane=file_item.lane))
            number = _module_issue(name, pic)
            if file_item is not None and file_item.issue is not None:
                number = str(file_item.issue)
            if number is not None:
                unknown = _deps_unknown(f"module:{name}", {}, pic)
                if unknown:
                    raise Refused(f"{synced_issues.ref(number, pic)}: its dependencies could not be read: {unknown}")
                _refuse_taken(number, pic)
                params["issue"] = number  # so the run marks the issue and its PR closes it
        elif kind == "issue":
            entry = next((i for i in pic["issues"] if i["number"] == name), None)
            if entry is None:
                label = cfg.azure_boards.sync_tag if pic["boards"] else cfg.issues.sync_label
                word = "tag" if pic["boards"] else "label"
                everything = boards_sync.ALL_ITEMS if pic["boards"] else synced_issues.ALL_ISSUES
                raise Refused(("issue sync is off" if not label else
                               f"{synced_issues.ref(name, pic)} is not open as of the last refresh" if label == everything
                               else f"{synced_issues.ref(name, pic)} is not open with the {label!r} {word} as of the last refresh"))
            blocker = _issue_blocker(name, pic)
            if blocker is not None:
                raise Refused(blocker)
            unknown = _deps_unknown(key, {}, pic)
            if unknown:
                raise Refused(f"{synced_issues.ref(name, pic)}: its dependencies could not be read: {unknown}")
            _refuse_taken(name, pic)
            item_lane = entry["lane"]
            item = book.issue_overlay(name)
            params, new_module = _issue_run_params(cfg, item_lane, name, pic)
            to_phase = None
        elif kind == "alert":
            params, refusal = alert_cards.start_params(cfg, pic, name)
            if refusal:
                raise Refused(refusal)
            item_lane, item, new_module, to_phase = "vuln", book.alert_overlay(name), None, None
        else:
            item = book.items.get(name)
            if item is None or item.source != "form" or item.status == "removed":
                raise Refused("no such card")
            params, new_module, to_phase, item_lane = dict(item.params), item.new_module, item.to_phase, item.lane
        if item is not None and item.status == "starting":
            raise Refused(f"{key} is already starting")
        if item is not None and item.status == "started" and kind == "card":
            raise Refused(f"{key} has already started")
        if kind == "card" and new_module is not None and work_source.kind(cfg) in ("specs", "backlog"):
            if any(n.id == params.get("module") for n in pic["nodes"]):
                raise Refused(f"a spec for {params['module']} now exists; start module:{params['module']} instead")
            # a specs pack has no file to add the module to; a backlog pack's run appends it in its first commit
            params["task"] = _spec_task(new_module)
            if work_source.kind(cfg) == "specs":
                new_module = None
        if kind == "card" and params.get("issue"):
            unknown = _deps_unknown(key, params, pic)
            if unknown:
                raise Refused(f"{synced_issues.ref(str(params['issue']), pic)}: its dependencies could not be read: {unknown}")
            _refuse_taken(str(params["issue"]), pic)
            backlog_cards.refuse_starting_issue(str(params["issue"]), synced_issues.ref(str(params["issue"]), pic), book)
            if item_lane == lane and "module" not in params:  # an issue-only card in the module lane
                extra, new_module = _issue_run_params(cfg, item_lane, str(params["issue"]), pic)
                params.update(extra)
        module = params.get("module")
        held = pic["claims"].get(module) if isinstance(module, str) else None
        if held is not None and not claim_cards.own_claim(module, held, pic["runs"]):  # fast path: the start's claim decides
            raise Refused(claims.one_line(claims.describe(held), claim_cards.NOTE_MAX))
        info = pic["view"].get(key)
        if info and info["blocked_by"]:
            raise Refused(f"{_label_of(key, pic)} is blocked: runs after "
                          + ", ".join(b["text"] for b in info["blocked_by"]))
        file_item = pic["file_items"].get(name) if kind == "module" else None
        if file_item is not None and file_item.status == "backlog" and not confirm:
            raise Refused(f"module {name} is an idea (status backlog) and must be confirmed to start")
        clash = _live_clash(params, item_lane, pic["runs"])
        if clash:
            raise Refused(clash)
        if item is None or (kind in ("module", "issue", "alert") and item.status == "started"):  # a card always has its item
            ident = uuid.uuid4().hex[:8]
            if kind == "issue":
                log.append("item_added", by=backlog_cards.BY, id=ident, lane=item_lane, kind="issue", source="issue",
                           params={"issue": name}, new_module=None, after=[], to_phase=None, label=synced_issues.ref(name, pic))
            elif kind == "alert":
                log.append("item_added", by=backlog_cards.BY, id=ident, lane=item_lane, kind="alert", source="alert",
                           params={"alert": name}, new_module=None, after=[], to_phase=None, label=_label_of(key, pic))
            else:
                log.append("item_added", by=backlog_cards.BY, id=ident, lane=item_lane, kind="module", source="map",
                           params={"module": name}, new_module=None, after=[], to_phase=None, label=name)
        else:
            ident = item.id
        log.append("item_starting", by=backlog_cards.BY, id=ident)
    return StartJob(ident, key, item_lane, params, to_phase, new_module, _label_of(key, pic))


def _live_clash(params: dict, lane: str, runs: list[Run]) -> str | None:
    for run in backlog_cards.live_runs(runs):
        have = run.state.get("params") or {}
        for name in ("module", "issue", "alert", "all_alerts"):
            if name in params and str(have.get(name)) == str(params[name]) and (name != "module" or run.state.get("pipeline") == lane):
                return f"{alert_cards.param_label(name, params[name])} already has a live run ({run.id})"
    return None


def run_start(
    cfg: Config, repo: Path, job: StartJob, *, spawn: Any = None, config: Path | None = None,
) -> str | None:
    """Start the run for `job` (slow: it may call `gh` and `git`), recording `item_started` or `item_failed`.

    Returns the run id, or None when the start failed (the card stays in Backlog with the reason)."""
    repo = Path(repo)
    spawn = spawn or module_queue.spawn_run
    log = backlog_cards.card_log(repo)
    with _SPAWN_LOCK:
        taken = synced_issues.taken_now(cfg, repo, str(job.params["issue"]), _load_state(repo)) if job.params.get("issue") else None
        if taken is not None:
            log.append("item_failed", by=backlog_cards.BY, id=job.item_id, reason=taken)
            return None
        if module_queue.backlog_settings(cfg).get("sync_base", False):
            _save_state(repo, sync_note=sync_branch(repo, cfg.project.fork_from))
        try:
            run_id = spawn(repo, job.lane, job.params, to_phase=job.to_phase, new_module=job.new_module, config=config)
        except (module_queue.StartFailed, OSError, ValueError) as exc:
            log.append("item_failed", by=backlog_cards.BY, id=job.item_id, reason=_reason(exc))
            return None
        except BaseException as exc:
            log.append("item_failed", by=backlog_cards.BY, id=job.item_id, reason=f"{type(exc).__name__}: {_reason(exc)}")
            raise
        log.append("item_started", by=backlog_cards.BY, id=job.item_id, run_id=run_id)
    return run_id


def settle_interrupted(repo: Path) -> list[str]:
    """Turn every start left half-done (a crash or a stop between `item_starting` and its outcome) into a failure."""
    repo = Path(repo)
    log = backlog_cards.card_log(repo)
    settled: list[str] = []
    with log.locked():
        for item in Backlog.load(repo).items.values():
            if item.status == "starting":
                log.append("item_failed", by=backlog_cards.BY, id=item.id, reason=INTERRUPTED)
                settled.append(item.id)
    return settled


# --------------------------------------------------------------------------- keeping it current


def refresh(cfg: Config, repo: Path) -> dict:
    """Bring the base branch up to date, re-assess the map modules and re-check what cards run after. In a `backlog`
    pack it records the items of the file at the `fork_from` tip (`committed_items`), for the cards' `local` badge,
    and, after releasing this clone's merged claims, caches every claim on `origin` (`claims`, `claims_note`; when
    `origin` can't be read, the note says so and the claims read last time stay) and the items `done` in the file at
    `origin/<fork_from>` (`origin_done`), whose claims the Board hides.

    It only refreshes what the cards show and never starts anything. It skips the assessment when
    `agentflow queue` holds the queue lock."""
    repo = Path(repo)
    issues_note = sync_issues(cfg, repo)  # never raises, and touches no git
    alerts_note = sync_alerts(cfg, repo)  # the same
    note = sync_branch(repo, cfg.project.fork_from) if module_queue.backlog_settings(cfg).get("sync_base", False) else ""
    # origin/<fork_from> is where a merged plan lands; fetching it never touches a local branch or the work tree
    fetch_remote_branch(repo, cfg.project.fork_from)
    claim_sync.release_merged(cfg, repo)  # this clone's own merged runs only; it pushes nothing for any other
    # then every claim on origin, for the Board to show (it reads and fetches; it never pushes)
    held, claims_note = claims.survey(cfg, repo, claim_cards.cached_claims(cfg, _load_state(repo)))
    skipped = False
    try:
        with module_queue.queue_lock(repo):
            if backlog_cards.map_nodes(cfg, repo):
                module_queue.assess_modules(cfg, repo, remote=(held, claims_note))
            merged = _recheck_after(cfg, repo)
    except module_queue.QueueBusy:
        skipped, merged = True, None
    changes: dict[str, Any] = {"sync_note": note, "at": datetime.now(UTC).isoformat(timespec="seconds"),
                               "claims_note": claims_note}
    if held is not None:  # origin could not be read: the claims read last time stay
        changes["claims"] = {item_id: dataclasses.asdict(found) for item_id, found in held.items()}
    if merged is not None:
        changes["merged"] = merged
    if work_source.kind(cfg) == "backlog":  # what the Board's `local` badge compares with: the commit a run forks from
        tip = commit_at(repo, cfg.project.fork_from)
        changes["committed_items"] = {i.id: _committed(i) for i in work_source.items_at(cfg, repo, tip)} if tip else {}
        # the items done on origin, which hide a claim left on them (D5) before this checkout pulls the merge
        remote_tip = commit_at(repo, f"refs/remotes/origin/{cfg.project.fork_from}")
        changes["origin_done"] = sorted(
            i.id for i in (work_source.items_at(cfg, repo, remote_tip) if remote_tip else []) if i.status == "done")
    _save_state(repo, **changes)
    return {"note": note, "skipped": skipped, "issues_note": issues_note, "alerts_note": alerts_note}


def _blocker_runs(entry: dict, runs: dict[str, Run]) -> set[str]:
    """The runs here of the local issues in `entry`'s `blocked_by` that still hold their issue
    (`module_queue.issue_run_holds`): whether each is merged decides whether the issue it blocks may start."""
    found: set[str] = set()
    for ref in entry["blocked_by"]:
        run = module_queue.issue_run(ref["number"], runs) if ref["repo"] is None else None
        if run is not None and module_queue.issue_run_holds(run):
            found.add(run.id)
    return found


def _recheck_after(cfg: Config, repo: Path) -> dict[str, bool | None]:
    """Whether the pull request of every run that some card or run-ref waits on is merged (once true, always)."""
    book = Backlog.load(repo)
    runs = {r.id: r for r in list_runs(repo)}
    wanted: set[str] = set()
    for item in book.live():
        for ref in item.after:
            kind, _, name = ref.partition(":")
            target = book.items.get(name) if kind == "card" else None
            if kind == "run":
                wanted.add(name)
            elif target is not None and target.run_id:
                wanted.add(target.run_id)
    state = _load_state(repo)
    for entry in synced_issues.synced(cfg, state, host_for(cfg, repo)):  # also a form card's issue's blockers: it is here
        wanted |= _blocker_runs(entry, runs)
    previous = state.get("merged") or {}
    result: dict[str, bool | None] = {k: v for k, v in previous.items() if v is True}
    for run_id in wanted:
        if result.get(run_id) is True:
            continue
        run = runs.get(run_id)
        branch = run.state.get("branch") if run else None
        result[run_id] = module_queue.branch_is_merged(cfg, repo, str(branch))[0] if branch else None
    return result
