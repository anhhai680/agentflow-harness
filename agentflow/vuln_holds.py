"""Which vuln runs of this checkout still hold alerts: a live one, and a `done` one while its pull request is open
(or can't be read). A run that is archived, failed or cancelled holds nothing."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from agentflow import vuln, vuln_batch

if TYPE_CHECKING:
    from agentflow.config import Config
    from agentflow.state import Run

_PR_STATES = ("OPEN", "MERGED", "CLOSED")


@dataclass(frozen=True)
class Pr:
    state: str  # OPEN, MERGED or CLOSED, or "" when it was not read
    number: int | None


@dataclass(frozen=True)
class Hold:
    run_id: str
    live: bool
    batch: bool  # started with --all-alerts
    pr: Pr | None  # read only for a `done` run
    targets: tuple[vuln_batch.Target, ...]  # both empty when the run's facts can't be read
    left_open: tuple[vuln_batch.LeftOut, ...]
    started_alert: int | None  # the `--alert` the run was started with


def read_pr(cfg: Config, run: Run) -> Pr:
    """The state of the run's pull request as the host says it now. Never raises: a run with none, a host that fails
    and a host that is off are all `Pr("", None)`."""
    from agentflow import config_trust, forge  # here: they import config, which reaches the callers of this module

    url = run.state.get("pr_url")
    if not isinstance(url, str) or not url:
        return Pr("", None)
    try:
        found = forge.for_repo(run.repo, config_trust.pin_hosts(run, cfg)).pr_merge_state(Path(run.repo), url)
    except Exception:  # a host error, or a host that is off: not an answer
        return Pr("", None)
    return Pr(found.state if found.state in _PR_STATES else "", found.number)


def _started_alert(params: Mapping) -> int | None:
    text = str(params.get("alert") or "")
    return int(text) if text.isascii() and text.isdigit() and len(text) <= 10 else None


def _standing(run: Run) -> vuln_batch.Standing:
    try:
        return vuln_batch.standing(vuln.read_alert(run.dir), run.events.read())
    except (vuln.AlertError, RecursionError):  # the facts are not there yet, or are damaged
        return vuln_batch.Standing((), ())


def holds(runs: list[Run], read: Callable[[Run], Pr]) -> list[Hold]:
    """The holds of the vuln runs among `runs`, in their order (oldest first, as `list_runs` gives them). `read` is
    called once for each `done` run that has a pull request."""
    from agentflow import module_queue  # here: `intake` reaches this module, so a top import could close a cycle

    found: list[Hold] = []
    for run in runs:
        if run.state.get("pipeline") != "vuln" or not module_queue.issue_run_holds(run):
            continue
        live = run.state["status"] != "done"
        pr = None
        if not live:
            if not run.state.get("pr_url"):
                continue
            pr = read(run)
            if pr.state not in ("OPEN", ""):
                continue
        params = run.state.get("params") or {}
        standing = _standing(run)
        found.append(Hold(run.id, live, params.get("all_alerts") is True, pr, standing.kept, standing.left_open,
                          _started_alert(params)))
    return found
