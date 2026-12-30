"""The Backlog's card log and the rules for the cards added on the page.

This module owns `runs/backlog.jsonl`, an append-only `EventLog` that is replayed into `Backlog`, the rules for adding
and removing a form card, and the two errors the dashboard answers with 400 (`Invalid`) and 409 (`Refused`). It never
imports `backlog`, which records the starts in the same log.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agentflow import finished, intake, module_queue, sources, synced_issues, work_source
from agentflow.config import check_lane
from agentflow.events import EventLog, nfc
from agentflow.issue_cards import _one_line
from agentflow.state import TERMINAL, Run, list_runs, runs_root

if TYPE_CHECKING:
    from agentflow.config import Config

TEXT_MAX = 16 * 1024
BY = "dashboard"
LOG_NAME = "backlog.jsonl"
INPUT_FIELDS = ("issue", "task", "topic", "new_module")
FIELDS = (*INPUT_FIELDS, "after")
LIVE = ("backlog", "starting")
NEW_MODULE_IN_FILE = "in a backlog pack a new module is an item of backlog.yml: POST /api/backlog/file"


class Invalid(ValueError):
    """A request that is wrong in itself (a bad field): the dashboard answers 400."""


class Refused(Exception):
    """A request the Backlog's rules refuse right now (blocked, duplicate): the dashboard answers 409."""


# --------------------------------------------------------------------------- the card log


@dataclass
class Item:
    """A card, replayed from `backlog.jsonl`.

    `source` is `form` for a card added on the page, `map` for the record a capability-map module gets when
    someone first presses Start on it (so a failed start has somewhere to keep its reason), and `issue` for the
    same record of a synced GitHub issue, and `alert` for that of a Dependabot alert group.
    """

    id: str
    lane: str
    kind: str  # "task", "module", "issue" or "alert"
    params: dict
    new_module: dict | None
    after: list[str]
    to_phase: str | None
    label: str
    source: str = "form"
    status: str = "backlog"  # backlog | starting | started | removed
    run_id: str | None = None
    failure: str | None = None

    @property
    def key(self) -> str:
        if self.source == "map":
            return f"module:{self.params['module']}"
        if self.source == "issue":
            return f"issue:{self.params['issue']}"
        if self.source == "alert":
            return f"alert:{self.params['alert']}"
        return f"card:{self.id}"

    @property
    def deps(self) -> list[str]:
        """The `module:` keys a new module's own dependencies add to `after`."""
        return [f"module:{d}" for d in (self.new_module or {}).get("deps", [])]


class Backlog:
    """Every item in `backlog.jsonl`, in the order they were added."""

    def __init__(self, items: dict[str, Item]) -> None:
        self.items = items

    @classmethod
    def load(cls, repo: Path) -> Backlog:
        items: dict[str, Item] = {}
        for ev in EventLog(runs_root(repo) / LOG_NAME).read():
            kind, ident = ev.get("type"), ev.get("id")
            if kind == "item_added" and isinstance(ident, str):
                items[ident] = Item(
                    id=ident, lane=str(ev.get("lane")), kind=str(ev.get("kind") or "task"),
                    params=dict(ev.get("params") or {}), new_module=ev.get("new_module"),
                    after=list(ev.get("after") or []), to_phase=ev.get("to_phase"),
                    label=str(ev.get("label") or ident), source=str(ev.get("source") or "form"),
                )
            elif ident in items:
                item = items[ident]
                if kind == "item_starting":
                    item.status, item.failure = "starting", None
                elif kind == "item_started":
                    item.status, item.run_id, item.failure = "started", ev.get("run_id"), None
                elif kind == "item_failed":
                    item.status, item.failure = "backlog", str(ev.get("reason") or "the start failed")
                elif kind == "item_removed":
                    item.status = "removed"
        return cls(items)

    def live(self) -> list[Item]:
        return [i for i in self.items.values() if i.status in LIVE]

    def cards(self) -> list[Item]:
        """The cards added on the page that are still on the board (not removed)."""
        return [i for i in self.items.values() if i.source == "form" and i.status != "removed"]

    def overlay(self, module: str) -> Item | None:
        """The newest record of a start attempt for map module `module`."""
        found = [i for i in self.items.values() if i.source == "map" and i.params.get("module") == module]
        return found[-1] if found else None

    def issue_overlay(self, number: str) -> Item | None:
        """The newest record of a start attempt for synced issue `number`."""
        found = [i for i in self.items.values() if i.source == "issue" and i.params.get("issue") == number]
        return found[-1] if found else None

    def alert_overlay(self, number: str) -> Item | None:
        """The newest record of a start attempt for the alert group whose lowest alert is `number`."""
        found = [i for i in self.items.values() if i.source == "alert" and i.params.get("alert") == number]
        return found[-1] if found else None


def card_log(repo: Path) -> EventLog:
    return EventLog(runs_root(repo) / LOG_NAME)


# --------------------------------------------------------------------------- settings


def new_task(cfg: Config) -> dict[str, list[str]]:
    """`lane: its form fields` from `dashboard.backlog.new_task`, for lanes that exist."""
    block = module_queue.backlog_settings(cfg).get("new_task")
    if not isinstance(block, dict):
        return {}
    return {str(lane): [str(f) for f in fields] for lane, fields in block.items()
            if lane in cfg.lanes and isinstance(fields, list)}


def map_nodes(cfg: Config, repo: Path) -> list[sources.ModuleNode]:
    if module_queue.module_lane(cfg) is None:
        return []
    return work_source.items(cfg, repo)


# --------------------------------------------------------------------------- validation


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise Invalid(f"{name} must be text")
    text = nfc(value).strip()
    if not text:
        raise Invalid(f"{name} must not be empty")
    if "\0" in text:
        raise Invalid(f"{name} must not contain NUL bytes")
    if len(text) > TEXT_MAX:
        raise Invalid(f"{name} must be at most {TEXT_MAX} characters")
    return text


def live_runs(runs: list[Run]) -> list[Run]:
    return [r for r in runs if r.state["status"] not in TERMINAL]


def _check_after(cfg: Config, repo: Path, after: Any, nodes: list[sources.ModuleNode], book: Backlog) -> list[str]:
    if after in (None, ""):
        return []
    if not isinstance(after, (list, tuple)) or not all(isinstance(a, str) for a in after):
        raise Invalid("after must be a list of item keys")
    modules = {n.id for n in nodes}
    cards = {i.id for i in book.items.values() if i.source == "form" and i.status != "removed"}
    out: list[str] = []
    for ref in after:
        kind, _, name = ref.partition(":")
        known = ((kind == "module" and name in modules) or (kind == "card" and name in cards)
                 or (kind == "run" and name != "" and (runs_root(repo) / name / "events.jsonl").is_file()
                     and "/" not in name))
        if not known:
            raise Invalid(f"runs after {ref!r}: no such item")
        if ref not in out:
            out.append(ref)
    return out


def unremovable(cfg: Config) -> str:
    """Why a module listed by the work source cannot be removed from the Backlog."""
    noun = work_source.noun(cfg)
    if noun == "capability map":
        return "a capability-map module lives in the map; it cannot be removed here"
    return f"a module from the {noun} lives there; it cannot be removed here"


def _reopen_hint(module: str, reason: str) -> str | None:
    """How to add work to a module that is done for `reason`; None when only a new module id will do (merged)."""
    done_on = finished.plan_complete("")
    if reason.startswith(done_on):
        return (f"add unticked `- [ ]` steps for the new work to its plan on {reason[len(done_on):]}, "
                "and it comes back to Backlog")
    if reason in (finished.SPEC_SAYS, finished.BY_HAND):
        return f"run `agentflow backlog undone {module}`"
    if reason == finished.ISSUE_CLOSED:
        return f"reopen its issue, then run `agentflow backlog undone {module}`"
    if reason == finished.FILE_SAYS:
        return f"set its status in the backlog file: `agentflow backlog set {module} status=ready`"
    return None


def _new_module_fields(value: Any, nodes: list[sources.ModuleNode], book: Backlog,
                       noun: str = "capability map", done: dict[str, str] | None = None) -> dict:
    if not isinstance(value, dict):
        raise Invalid("new_module must have a module id, a responsibility and dependencies")
    module = str(value.get("module") or "")
    if not module_queue._MODULE_ID.fullmatch(module):
        raise Invalid(f"module id {module!r} must be a lowercase slug (letters, digits, - and _)")
    responsibility = " ".join(_text(value.get("responsibility"), "responsibility").split())
    deps = value.get("deps") or []
    if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
        raise Invalid("deps must be a list of module ids")
    in_map = {n.id for n in nodes}
    if module in in_map and module in (done or {}):  # a done module has no Start button to point at
        reason = (done or {})[module]
        hint = _reopen_hint(module, reason)
        message = f"{module} is already done ({reason}). Give the new work its own module id"
        raise Invalid(message + (f", or reopen {module}: {hint}" if hint else ""))
    if module in in_map:
        if noun == "capability map":
            raise Invalid(f"{module} is already in the {noun}")
        raise Invalid(f"{module} is already a module in the {noun}: start module:{module} instead")
    outside = [d for d in deps if d not in in_map]
    if outside:
        raise Invalid(f"{', '.join(outside)} is not in the {noun}: a new module can only depend on modules "
                      "already there (add the second one after the first merges)")
    if any(i.new_module and i.params.get("module") == module for i in book.items.values()
           if i.status in (*LIVE, "started") and i.source == "form"):
        raise Refused(f"a card for module {module} already exists")
    return {"module": module, "responsibility": responsibility, "deps": list(dict.fromkeys(deps))}


def add(cfg: Config, repo: Path, lane: str, fields: dict, after: Any = (), to_phase: str | None = None) -> Item:
    """Add a card to Backlog without starting it. `Invalid` for a bad field, `Refused` for a duplicate."""
    repo = Path(repo)
    allowed = new_task(cfg).get(lane)
    try:
        check_lane(cfg, lane)
    except ValueError as exc:
        raise Invalid(str(exc)) from exc
    if allowed is None:
        raise Invalid(f"lane {lane!r} cannot be added from the dashboard")
    if not isinstance(fields, dict):
        raise Invalid("fields must be an object")
    stray = [k for k in fields if k not in allowed or k not in INPUT_FIELDS]
    if stray:
        raise Invalid(f"lane {lane} takes {', '.join(f for f in allowed if f != 'after')}, not {', '.join(stray)}")
    filled = [k for k in INPUT_FIELDS if k in allowed and fields.get(k) not in (None, "")]
    if not filled:
        raise Invalid(f"fill in {' or '.join(f for f in allowed if f in INPUT_FIELDS)}")
    if "new_module" in filled and work_source.kind(cfg) == "backlog":
        raise Invalid(NEW_MODULE_IN_FILE)
    if to_phase is not None:
        from agentflow.pipeline import RunOptions, _check_range

        try:
            _check_range(cfg, lane, RunOptions(to_phase=to_phase))
        except ValueError as exc:
            raise Invalid(str(exc)) from exc
    nodes = map_nodes(cfg, repo)
    log = card_log(repo)
    with log.locked():
        book = Backlog.load(repo)
        params: dict[str, str] = {}
        new_module: dict | None = None
        kind = "task"
        for name in filled:
            if name == "issue":
                try:
                    params["issue"] = intake.issue_number(_text(fields["issue"], "issue"))
                except ValueError as exc:
                    raise Invalid(str(exc)) from exc
            elif name in ("task", "topic"):
                params[name] = _text(fields[name], name)
            else:
                new_module = _new_module_fields(fields["new_module"], nodes, book, work_source.noun(cfg),
                                                finished.recorded(repo, hand_marks=work_source.hand_marks(cfg)))
                params["module"], kind = new_module["module"], "module"
        refs = _check_after(cfg, repo, after, nodes, book)
        ref = synced_issues.ref_text(cfg, str(params.get("issue") or ""))
        if "issue" in params:
            _refuse_duplicate_issue(params["issue"], ref, book, list_runs(repo))
        if new_module is not None:
            clash = [r for r in live_runs(list_runs(repo)) if (r.state.get("params") or {}).get("module") == params["module"]]
            if clash:
                raise Refused(f"module {params['module']} already has a live run ({clash[0].id})")
        label = (f"{new_module['module']} — {_one_line(new_module['responsibility'], 50)}"
                 + (f" · {ref}" if "issue" in params else "") if new_module
                 else ref if "issue" in params
                 else _one_line(params.get("task") or params.get("topic") or ""))
        ident = uuid.uuid4().hex[:8]
        log.append("item_added", by=BY, id=ident, lane=lane, kind=kind, source="form", params=params,
                   new_module=new_module, after=refs, to_phase=to_phase, label=label)
    return Backlog.load(repo).items[ident]


def refuse_starting_issue(number: str, ref: str, book: Backlog) -> None:
    """A synced issue whose start is in flight has no run yet, so only its record says it is taken here."""
    record = book.issue_overlay(number)
    if record is not None and record.status == "starting":
        raise Refused(f"{ref} is starting from its synced card")


def _refuse_duplicate_issue(issue: str, ref: str, book: Backlog, runs: list[Run]) -> None:
    for item in book.items.values():
        if item.status in LIVE and item.source == "form" and item.params.get("issue") == issue:
            raise Refused(f"{ref} is already in Backlog")
    refuse_starting_issue(issue, ref, book)
    for run in live_runs(runs):
        if str((run.state.get("params") or {}).get("issue")) == issue:
            raise Refused(f"{ref} already has a live run ({run.id})")


def remove(cfg: Config, repo: Path, item_id: str) -> None:
    """Take a card off Backlog. Refused while another card runs after it, or once it has become a run."""
    repo = Path(repo)
    log = card_log(repo)
    with log.locked():
        book = Backlog.load(repo)
        item = book.items.get(item_id)
        if item is None or item.status == "removed":
            raise Refused("no such card")
        if item.source != "form":
            raise Refused(unremovable(cfg))
        if item.status != "backlog":
            raise Refused(f"the card is {'starting' if item.status == 'starting' else 'already a run'}")
        waiting = [i for i in book.items.values()
                   if i.status in LIVE and i.id != item.id and f"card:{item.id}" in i.after]
        if waiting:
            names = ", ".join(f"{w.label} ({w.id})" for w in waiting)
            raise Refused(f"{item.label} cannot be removed: {names} runs after it. Remove those first")
        log.append("item_removed", by=BY, id=item.id)
