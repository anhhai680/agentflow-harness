"""The Backlog's Dependabot alert cards: reading the open alerts, checking the cached groups, and naming the vuln run
that holds one.

`backlog` owns `backlog_state.json` and the cards themselves; nothing here writes, and this module never imports it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agentflow import module_queue, vuln
from agentflow.forge import HostError
from agentflow.state import TERMINAL, Run

if TYPE_CHECKING:
    from agentflow.config import Config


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


def holder(group: dict, vuln_runs: list[tuple[Run, dict | None]]) -> Run | None:
    """The vuln run that holds `group`, preferring a live one and then the newest (`vuln_runs` is oldest first).
    A run that is not finished (live, or stopped on an error, since it can be resumed) holds the group's package in
    its manifest whatever its alerts: its `alert.json` names the group's ecosystem, package and manifest, or the
    alert it was started with (`params.alert`) is in the group, even before `alert.json` exists. A `done` run with
    its pull request open holds it only while one of its alerts is still in the group: once none is open, its fix
    landed and the run is history. A failed, cancelled or archived run does not hold it."""
    want = (group["ecosystem"], group["package"], group["manifest"])
    alerts = set(group["alerts"])
    live: list[Run] = []
    finished: list[Run] = []
    for run, facts in vuln_runs:
        named = facts is not None and (facts.get("ecosystem"), facts.get("package"), facts.get("manifest")) == want
        if run.state["status"] not in TERMINAL:
            started = str((run.state.get("params") or {}).get("alert") or "")
            if named or (started.isascii() and started.isdigit() and int(started) in alerts):
                live.append(run)
        elif named and facts is not None and _int_set(facts.get("alerts")) & alerts:
            finished.append(run)
    held = live or finished
    return held[-1] if held else None
