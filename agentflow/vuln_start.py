"""The start of a vuln run: the checks of its parameters that `pipeline.start` makes before anything is read or
created, and the intake of `--all-alerts`, which reads every open Dependabot alert through `gh` into `alert.json` and
`alert.md`."""

from __future__ import annotations

import dataclasses
import functools
import json
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from agentflow import vuln, vuln_batch, vuln_holds
from agentflow.forge import HostError

if TYPE_CHECKING:
    from agentflow.config import Config
    from agentflow.state import Run

DESCRIPTION_MAX = 2000  # characters of one advisory's description in a batch's `alert.md`
CAPPED = f"only the first {vuln.ALERTS_MAX} open alerts were read: run again after this pull request merges"
_STARTS = ("agentflow run vuln --alert N, agentflow run vuln --all-alerts, or --advisory ID --package NAME "
           "--manifest PATH")


def _past_triage(cfg: Config, phase: str) -> bool:
    """Whether `phase` comes after `define`, the phase of the vuln lane's triage and its approval (a pack with no
    `define` phase: after the first)."""
    names = list(cfg.phases)
    gate = names.index("define") if "define" in names else 0
    return phase in names and names.index(phase) > gate


def check(cfg: Config, lane: str, params: Mapping, from_phase: str | None) -> None:
    """`ValueError` for a start of `lane` that the vuln lane's rules refuse: a `--from` past the triage, no probe, or
    parameters that don't name one alert, every open alert or one advisory (or name them for another lane)."""
    if lane == "vuln" and from_phase and _past_triage(cfg, from_phase):
        raise ValueError(f"a vuln run can't start --from {from_phase}: it would skip the triage and its approval in "
                         "`define`, where a human approves the upgrade path (a major bump among them). Start it from "
                         "the first phase")
    if lane == "vuln" and not cfg.vuln.probe:
        raise ValueError("the vuln lane needs `vuln.probe`, the audit gate that must name the advisory before the patch "
                         "and not after: set it in the pack's config (the starters set `audit`)")
    has_alert = params.get("alert") not in (None, "")
    has_advisory = params.get("advisory") not in (None, "")
    has_package, has_manifest = params.get("package") not in (None, ""), params.get("manifest") not in (None, "")
    has_all = bool(params.get("all_alerts"))
    if has_all and (has_alert or has_advisory or has_package or has_manifest):
        raise ValueError("--all-alerts takes every open alert: give it without --alert, --advisory, --package and "
                         "--manifest")
    if has_alert and has_advisory:
        raise ValueError("--alert and --advisory start a run each: give one")
    if (has_package or has_manifest) and not has_advisory:
        raise ValueError("--package and --manifest go with --advisory")
    if has_advisory and not (has_package and has_manifest):
        raise ValueError("--advisory needs --package NAME and --manifest PATH")
    if lane == "vuln" and not (has_alert or has_advisory or has_all):
        raise ValueError(f"the vuln lane starts from Dependabot alerts or an advisory: {_STARTS}")
    if (has_alert or has_advisory or has_all) and lane != "vuln":
        raise ValueError(f"--alert, --all-alerts and --advisory start a vuln run, not a {lane} run: {_STARTS}")


# --------------------------------------------------------------------------- intake: `--all-alerts`


def _batch_refusal(hold: vuln_holds.Hold) -> str:
    """Why a second batch may not start beside `hold`: there is one batch pull request at a time."""
    run = hold.run_id
    if hold.live:
        return (f"the --all-alerts run {run} is still going, and there is one batch pull request at a time: wait for "
                f"it, or `agentflow cancel {run}`")
    what = "is open" if hold.pr and hold.pr.state else "could not be read, so it still holds its alerts"
    return f"the pull request of the --all-alerts run {run} {what}: merge or close it, or `agentflow archive {run}`"


def _listing(cfg: Config, repo: Path) -> object:
    try:
        return vuln.list_open_alerts(repo, cfg.vuln.min_severity, cfg)
    except HostError as exc:
        text = str(exc)
        if "HTTP 403" in text or "HTTP 404" in text:
            raise HostError(f"gh could not list Dependabot alerts ({text[:300]}). {vuln.PERMISSION_HINT}") from exc
        raise


def _left_warning(left: vuln_batch.LeftOut) -> str:
    numbers = ", ".join(f"#{n}" for n in left.alerts) or "with no number"
    where = f" ({left.package} in {left.manifest})" if left.package else ""
    return f"Dependabot alert {numbers}{where} is left out: {left.reason}"


def _description(text: str) -> str:
    return text if len(text) <= DESCRIPTION_MAX else text[:DESCRIPTION_MAX] + " […]"


def _batch_text(targets: tuple[vuln_batch.Target, ...], listing: list) -> str:
    """`alert.md` of a batch: the targets, then each one's alerts with the text GitHub gives them today, as data."""
    from agentflow.intake import DATA_NOTE  # here: `intake` imports this module

    alerts = {}
    for entry in listing:
        try:
            alert = vuln.parse_alert(entry)
        except vuln.AlertError:
            continue
        alerts[(alert.ecosystem, alert.package, alert.manifest), alert.number] = alert
    lines = [DATA_NOTE, "", f"# Dependabot alerts: {len(targets)} targets", ""]
    lines += [f"- {t.package} ({t.ecosystem}) in {t.manifest}: {t.severity}; alerts "
              f"{', '.join(f'#{n}' for n in t.alerts)}; {', '.join(t.ids)}" for t in targets]
    for target in targets:
        lines += ["", f"## {target.package} ({target.ecosystem}) in {target.manifest}"]
        for number in target.alerts:
            alert = alerts[target.key, number]
            lines += ["", f"### Alert #{number} ({alert.severity}): {', '.join(alert.ids)}", "",
                      f"- Vulnerable: {alert.vulnerable_range}", f"- Patched in: {alert.patched}",
                      f"- URL: {vuln._url(alert.url) or '(none)'}", "", "#### Summary", "", alert.summary or "(none)",
                      "", "#### Description", "", _description(alert.description) or "(none)"]
            if alert.references:
                lines += ["", "#### References", "", *(f"- {ref}" for ref in alert.references)]
    return "\n".join(lines) + "\n"


def gather_all(cfg: Config, repo: Path, fork: str) -> tuple[dict, dict[str, bytes], list[str]]:
    """`(params_update, files, warnings)` for `--all-alerts`, with the contract of `vuln.gather_alert`: every open
    alert at or above `vuln.min_severity` that no other run holds, each manifest a file at the branch `fork`.
    `params_update` holds `all_alerts`, `slug` and `advisory_ids`. A refusal raises `ValueError` or `HostError`."""
    from agentflow import gitops
    from agentflow.state import list_runs, slugify

    if cfg.vuln.source != "dependabot":
        raise ValueError('vuln.source is off ("" in the pack), so --all-alerts can\'t start a run: set vuln.source: '
                         'dependabot, or fix the dependencies by hand or with `agentflow run bug --task ...`')
    repo = Path(repo)
    held = vuln_holds.holds(list_runs(repo), lambda run: vuln_holds.read_pr(cfg, run))
    batch = next((h for h in held if h.batch), None)
    if batch is not None:
        raise ValueError(_batch_refusal(batch))
    listing = _listing(cfg, repo)
    sha = gitops.commit_at(repo, f"refs/heads/{fork}") if fork else None

    @functools.cache
    def is_file(path: str) -> bool:
        return sha is not None and gitops.read_blob(repo, sha, path, vuln.MANIFEST_MAX) is not None

    def holder(key: vuln_batch.Key, alerts: Collection[int]) -> str | None:
        for hold in held:
            unreadable = not hold.targets and not hold.left_open
            if any(t.key == key for t in hold.targets) or (unreadable and hold.started_alert in alerts):
                return hold.run_id
        return None

    selection = vuln_batch.select(listing, cfg.vuln.min_severity, is_file, holder)
    if not selection.targets:
        why = "; ".join(_left_warning(o) for o in selection.left_out) or (
            f"there is no open Dependabot alert at or above {cfg.vuln.min_severity}")
        raise ValueError(f"no alert can start a batch run: {why}")
    warnings = [_left_warning(o) for o in selection.left_out]
    if selection.capped:
        warnings.append(CAPPED)
    try:
        prs = vuln.open_dependabot_prs(repo, cfg)
    except HostError as exc:
        prs = []
        warnings.append(f"the open Dependabot pull requests could not be read ({str(exc)[:300]}), so this run does "
                        "not name them")
    targets = tuple(dataclasses.replace(t, dependabot_prs=tuple(vuln.prs_naming(t.package, prs)))
                    for t in selection.targets)
    warnings += dict.fromkeys(f"Dependabot PR #{n} is open for {t.package}; this run's PR will supersede it"
                              for t in targets for n in t.dependabot_prs)
    facts = {"source": "dependabot", "alert": None, "ecosystem": "", "package": "", "manifest": "",
             **vuln_batch.union(targets), "targets": [t.row() for t in targets],
             "left_out": [o.row() for o in selection.left_out], "capped": selection.capped}
    files = {vuln.ALERT_JSON: (json.dumps(facts, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
             vuln.ALERT_FILE: _batch_text(targets, listing).encode("utf-8")}
    params = {"all_alerts": True, "slug": slugify(f"batch-{targets[0].ids[0]}"), "advisory_ids": facts["ids"]}
    return params, files, warnings


def refuse_second_batch(run: Run) -> None:
    """`ValueError` when `run` is a batch and another live one started before it: the check `gather_all` made may have
    been passed by two starts at once, so the later run stops before it writes anything."""
    from agentflow.state import TERMINAL, list_runs

    def batch(state: Mapping) -> bool:
        return state.get("pipeline") == "vuln" and (state.get("params") or {}).get("all_alerts") is True

    def age(other: Run) -> tuple[str, str]:
        ts = next((e.get("ts") for e in other.events.read() if e.get("type") == "run_started"), "")
        return str(ts or ""), other.id

    if not batch(run.state):
        return
    mine = age(run)
    for other in list_runs(run.repo):
        state = other.state
        if (other.id != run.id and batch(state) and not state.get("archived") and state["status"] not in TERMINAL
                and age(other) < mine):
            raise ValueError(f"the --all-alerts run {other.id} started first, and there is one batch pull request at "
                             "a time")
