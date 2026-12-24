"""The Backlog's Dependabot alert cards: reading the open alerts, checking the cached groups, naming the vuln run
that holds one, and, with `vuln.batch`, the one card for all of them and the pull request states it waits on.

`backlog` owns `backlog_state.json` and the cards themselves; nothing here writes, and this module never imports it.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agentflow import module_queue, vuln, vuln_batch, vuln_holds
from agentflow.forge import HostError
from agentflow.state import TERMINAL, Run, list_runs

if TYPE_CHECKING:
    from agentflow.config import Config

ALL = "all"  # the name of the one card of `vuln.batch`: its key is `alert:all`
ALL_LABEL = "all open alerts"
CARD_LABEL = "Security alerts"
NO_FIX = "no patched version yet"
PR_READS = 10  # pull request states one refresh reads
_CACHED_STATES = ("OPEN", "MERGED", "CLOSED", "")
_UNREAD = vuln_holds.Pr("", None)


def reason_of(exc: BaseException) -> str:
    """The first non-blank line of `exc`, cut to 300 characters (its type's name when it has no text)."""
    text = next((ln.strip() for ln in str(exc).splitlines() if ln.strip()), "") or type(exc).__name__
    return text[:300]


def alerts_on(cfg: Config) -> bool:
    return bool(cfg.vuln.sync and cfg.vuln.source == "dependabot" and "vuln" in cfg.lanes)


def read(cfg: Config, repo: Path) -> dict:
    """Read the open Dependabot alerts at or above `vuln.min_severity`, grouped by package and manifest, as the keys of
    `backlog_state.json` to save. It never raises: when `gh` fails, only `alerts_note` is returned, so the last list
    stays and the note says why. One call reads the alerts and one the open Dependabot PRs."""
    floor = cfg.vuln.min_severity
    try:
        listing = vuln.list_open_alerts(repo, floor, cfg)
        groups, skipped = vuln.group_alerts(listing, floor)
    except (HostError, OSError, ValueError, TypeError, RecursionError) as exc:  # AlertError is a ValueError
        return {"alerts_note": f"Dependabot alerts not updated: {reason_of(exc)}"}
    notes = []
    try:
        prs = vuln.open_dependabot_prs(repo, cfg)
    except (HostError, OSError, ValueError, TypeError, RecursionError):
        prs = []
        notes.append("Dependabot pull requests not read")
    for group in groups:
        group["dependabot_prs"] = vuln.prs_naming(group["package"], prs)
    if skipped:
        notes.append(f"{skipped} alert(s) could not be read and are not shown")
    if len(listing) >= vuln.ALERTS_MAX:
        notes.append(f"only the first {vuln.ALERTS_MAX} open alerts are shown")
    return {"alerts": groups, "alerts_note": "; ".join(notes),
            "alerts_at": datetime.now(UTC).isoformat(timespec="seconds")}


def refreshed(cfg: Config, repo: Path, cached: object) -> dict:
    """`read`, and with `vuln.batch` also `alert_prs` (`pr_states`, given the `cached` one): the one card waits on a
    run's pull request, so keep what the host says of it now. It never raises when `gh` fails."""
    changes = read(cfg, repo)
    if cfg.vuln.batch:
        changes["alert_prs"] = pr_states(cfg, list_runs(repo), cached)
    return changes


def synced(cfg: Config, state: dict) -> list[dict]:
    """The cached alert groups that pass `vuln.check_group` and sit at or above the current `vuln.min_severity`."""
    if not alerts_on(cfg) or not isinstance(state.get("alerts"), list):
        return []
    # A group is filtered by its highest severity only, so after `vuln.min_severity` is raised a below-floor fixable
    # member can stay as Start's target until the next refresh; intake then refuses it with a visible reason.
    groups = (vuln.check_group(entry) for entry in state["alerts"])
    kept: list[dict] = []
    taken: set[int] = set()
    for g in groups:
        if not g or not vuln.severity_at_least(g["severity"], cfg.vuln.min_severity):
            continue
        if taken & set(g["alerts"]):  # a tampered cache: no two cards may share an `alert:N` key
            continue
        taken.update(g["alerts"])
        kept.append(g)
    return kept


def vuln_runs(runs: list[Run]) -> list[tuple[Run, dict | None]]:
    """Each vuln run here that may hold an alert group, with its `alert.json` facts read once (None when they can't
    be: a run whose facts are unreadable holds a group only by the alert number it was started with)."""
    found: list[tuple[Run, dict | None]] = []
    for run in runs:
        if run.state.get("pipeline") != "vuln" or not module_queue.issue_run_holds(run):
            continue
        try:
            found.append((run, vuln.read_alert(run.dir)))
        except vuln.AlertError:
            found.append((run, None))
    return found


def _int_set(value: Any) -> set[int]:
    return {n for n in value if isinstance(n, int) and not isinstance(n, bool)} if isinstance(value, list) else set()


def _group_key(group: dict) -> vuln_batch.Key:
    return group["ecosystem"], group["package"], group["manifest"]


def _target_keys(facts: dict) -> list[vuln_batch.Key]:
    try:
        return [target.key for target in vuln_batch.targets_of(facts)]
    except (vuln.AlertError, RecursionError):  # damaged targets name nothing
        return []


def holder(group: dict, vuln_runs: list[tuple[Run, dict | None]]) -> Run | None:
    """The vuln run that holds `group`, preferring a live one and then the newest (`vuln_runs` is oldest first).
    A run that is not finished (live, or stopped on an error, since it can be resumed) holds the group's package in
    its manifest whatever its alerts: its `alert.json` names the group's ecosystem, package and manifest, or the
    alert it was started with (`params.alert`) is in the group, even before `alert.json` exists. A `done` run with
    its pull request open holds it only while one of its alerts is still in the group: once none is open, its fix
    landed and the run is history. A failed, cancelled or archived run does not hold it. A run of several packages
    holds each of its targets."""
    want = _group_key(group)
    alerts = set(group["alerts"])
    live: list[Run] = []
    finished: list[Run] = []
    for run, facts in vuln_runs:
        named = facts is not None and ((facts.get("ecosystem"), facts.get("package"), facts.get("manifest")) == want
                                       or want in _target_keys(facts))
        if run.state["status"] not in TERMINAL:
            started = str((run.state.get("params") or {}).get("alert") or "")
            if named or (started.isascii() and started.isdigit() and int(started) in alerts):
                live.append(run)
        elif named and facts is not None and _int_set(facts.get("alerts")) & alerts:
            finished.append(run)
    held = live or finished
    return held[-1] if held else None


# --------------------------------------------------------------------------- one card for every alert (`vuln.batch`)


def _cached_prs(value: object, runs: list[Run]) -> dict[str, vuln_holds.Pr]:
    """`alert_prs` of `backlog_state.json`, checked as untrusted input: the entry of each run here whose state is one
    of the known ones and whose number is a positive int or None. Every other entry is dropped, so it counts as not
    read."""
    if not isinstance(value, dict):
        return {}
    found: dict[str, vuln_holds.Pr] = {}
    for run in runs:
        entry = value.get(run.id)
        if not isinstance(entry, dict):
            continue
        state, number = entry.get("state"), entry.get("number")
        if state in _CACHED_STATES and (number is None or (type(number) is int and number > 0)):
            found[run.id] = vuln_holds.Pr(state, number)
    return found


def pr_states(cfg: Config, runs: list[Run], cached: object) -> dict:
    """`{run_id: {"state", "number"}}` for each done vuln run whose pull request may hold alerts, to save as
    `alert_prs`. At most `PR_READS` are read, the newest runs first. A merged or closed one is not read again, and one
    that is not read, or whose read fails, keeps its last state ("" when it has none)."""
    known = _cached_prs(cached, runs)
    found: dict[str, dict] = {}
    reads = 0

    def read(run: Run) -> vuln_holds.Pr:
        nonlocal reads
        pr = known.get(run.id, _UNREAD)
        if pr.state not in ("MERGED", "CLOSED") and reads < PR_READS:
            reads += 1
            fresh = vuln_holds.read_pr(cfg, run)
            if fresh.state:
                pr = fresh
        found[run.id] = {"state": pr.state, "number": pr.number}
        return pr

    vuln_holds.holds(runs[::-1], read)
    return found


def cached_holds(runs: list[Run], cached: object) -> list[vuln_holds.Hold]:
    """The holds of the vuln runs, each pull request as the last refresh cached it (`cached` is `alert_prs`): no call
    to the host."""
    known = _cached_prs(cached, runs)
    return vuln_holds.holds(runs, lambda run: known.get(run.id, _UNREAD))


def _holds_group(hold: vuln_holds.Hold, group: dict) -> bool:
    """Whether `--all-alerts` would leave `group` out for this run: it is one of the run's targets, or, while the run's
    facts can't be read, it has the alert the run was started with."""
    if not hold.targets and not hold.left_open:
        return hold.started_alert in group["alerts"]
    return any(target.key == _group_key(group) for target in hold.targets)


def _waiting(hold: vuln_holds.Hold, open_alerts: set[int]) -> str:
    """What waits on the pull request of the batch run `hold`."""
    pr = f"PR #{hold.pr.number}" if hold.pr is not None and hold.pr.number else "its PR"
    parts = []
    if hold.targets or hold.left_open:  # unreadable facts can't say which alerts are new
        left = {n for entry in hold.left_open for n in entry.alerts}
        new = len(open_alerts - left - {n for target in hold.targets for n in target.alerts})
        if new:
            parts.append(f"{new} new alert{'' if new == 1 else 's'} waiting on {pr}")
        if open_alerts & left:
            parts.append(f"{len(open_alerts & left)} left open by run {hold.run_id}")
    return " · ".join(parts) or f"{pr} is open"


def _batch_status(groups: list[dict], holds: list[vuln_holds.Hold]) -> tuple[str, str]:
    """The card's status and note, the first that applies (`holds` is oldest first)."""
    batch = [hold for hold in holds if hold.batch]
    live = [hold for hold in batch if hold.live]
    if live:
        return "in_progress", f"run {live[-1].run_id} holds it"
    if batch:
        return "in_progress", _waiting(batch[-1], {n for group in groups for n in group["alerts"]})
    fixable = [group for group in groups if group["fixable"]]
    if not fixable:
        return "no_fix", NO_FIX
    held = [group for group in fixable if any(_holds_group(hold, group) for hold in holds)]
    if not held:
        return "ready", ""
    newest = [hold for hold in holds if any(_holds_group(hold, group) for group in held)][-1].run_id
    if len(held) == len(fixable):
        return "in_progress", f"held by run {newest}"
    packages = len({(group["ecosystem"], group["package"]) for group in held})
    return "ready", f"{packages} package{'' if packages == 1 else 's'} held by run {newest}"


def batch_card(groups: list[dict], holds: list[vuln_holds.Hold]) -> dict | None:
    """The fields of the `alert:all` card for the synced `groups`, given the `holds` of the vuln runs: None with no
    open alert."""
    if not groups:
        return None
    status, note = _batch_status(groups, holds)
    return {
        "severity": max((group["severity"] for group in groups), key=vuln.SEVERITIES.index),
        "alerts": sorted(n for group in groups for n in group["alerts"]),
        "packages": len({(group["ecosystem"], group["package"]) for group in groups}),
        "manifests": list(dict.fromkeys(group["manifest"] for group in groups)),
        "dependabot_prs": sorted({n for group in groups for n in group["dependabot_prs"]}),
        "status": status,
        "note": note,
    }


# --------------------------------------------------------------------------- the cards' part of the Backlog


def picture(cfg: Config, runs: list[Run], groups: list[dict], cached: object) -> dict:
    """The alert part of the Backlog's picture for the `synced` groups, from files only: `alerts` (the groups), `batch`
    (`batch_card`, with `vuln.batch`; `cached` is `alert_prs`) and `alert_runs` (with it off, the lowest alert number
    of each held group -> the run that holds it)."""
    if cfg.vuln.batch:
        card = batch_card(groups, cached_holds(runs, cached)) if groups else None
        return {"alerts": groups, "batch": card, "alert_runs": {}}
    found = vuln_runs(runs) if groups else []
    held = {g["alerts"][0]: run for g in groups if (run := holder(g, found)) is not None}
    return {"alerts": groups, "batch": None, "alert_runs": held}


def _batch_item(pic: dict, make: Callable[..., dict]) -> dict:
    batch = pic["batch"]
    fields = {k: v for k, v in batch.items() if k not in ("status", "note")}
    card = make(f"alert:{ALL}", "alert", ALL, CARD_LABEL, "vuln", pic["book"].alert_overlay(ALL), **fields)
    if card["status"] != "starting":
        card["status"], card["note"] = batch["status"], batch["note"]
    return card


def _group_item(group: dict, pic: dict, make: Callable[..., dict]) -> dict:
    lowest = group["alerts"][0]
    number, run = str(lowest), pic["alert_runs"].get(lowest)
    card = make(f"alert:{number}", "alert", number, f"{group['package']} ({group['ecosystem']})", "vuln",
                pic["book"].alert_overlay(number), severity=group["severity"], manifest=group["manifest"],
                alerts=group["alerts"], ids=group["ids"], dependabot_prs=group["dependabot_prs"], url=group["url"])
    if card["status"] != "starting":
        if run is not None:
            card["status"], card["note"] = "in_progress", f"run {run.id} holds it"
        elif not group["fixable"]:
            card["status"], card["note"] = "no_fix", NO_FIX
        else:
            card["status"] = "ready"
    return card


def param_label(name: str, value: object) -> str:
    """A run parameter as a refusal names it."""
    return ALL_LABEL if name == "all_alerts" else f"{name} {value}"


def cards(pic: dict, make: Callable[..., dict]) -> list[dict]:
    """The Backlog's alert cards for `pic`, each built by `make`, the card builder of `backlog.snapshot`."""
    if pic["batch"] is not None:
        return [_batch_item(pic, make)]
    return [_group_item(group, pic, make) for group in pic["alerts"]]


def start_params(cfg: Config, pic: dict, name: str) -> tuple[dict, str]:
    """`(run parameters, "")` for Start on the alert card `alert:<name>`, or `({}, why it can't start)`."""
    if not alerts_on(cfg):
        return {}, "alert sync is off"
    floor = cfg.vuln.min_severity
    if name == ALL:
        batch = pic["batch"]
        if not cfg.vuln.batch:
            return {}, "vuln.batch is off: start an alert group (alert:<number>)"
        if batch is None:
            return {}, f"there is no open alert at or above {floor} as of the last refresh"
        if batch["status"] != "ready":
            return {}, f"{ALL_LABEL}: {batch['note']}"
        return {"all_alerts": True}, ""
    if cfg.vuln.batch:
        return {}, f"alert #{name}: vuln.batch is on, so Start runs every open alert from alert:{ALL}"
    group = next((g for g in pic["alerts"] if str(g["alerts"][0]) == name), None)
    if group is None:
        return {}, f"alert #{name} is not an open alert group at or above {floor} as of the last refresh"
    if not group["fixable"]:
        return {}, f"alert #{name}: {NO_FIX}"
    run = pic["alert_runs"].get(group["alerts"][0])
    if run is not None:
        return {}, f"alert #{name}: run {run.id} holds {group['package']} in {group['manifest']}"
    return {"alert": str(group["fixable"][0])}, ""
