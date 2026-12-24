"""The checks of a vuln run's parameters that `pipeline.start` makes before anything is read or created."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agentflow.config import Config


def _past_triage(cfg: Config, phase: str) -> bool:
    """Whether `phase` comes after `define`, the phase of the vuln lane's triage and its approval (a pack with no
    `define` phase: after the first)."""
    names = list(cfg.phases)
    gate = names.index("define") if "define" in names else 0
    return phase in names and names.index(phase) > gate


def check(cfg: Config, lane: str, params: Mapping, from_phase: str | None) -> None:
    """`ValueError` for a start of `lane` that the vuln lane's rules refuse: a `--from` past the triage, no probe, or
    parameters that don't name one alert or advisory (or name one for another lane)."""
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
    if has_alert and has_advisory:
        raise ValueError("--alert and --advisory start a run each: give one")
    if (has_package or has_manifest) and not has_advisory:
        raise ValueError("--package and --manifest go with --advisory")
    if has_advisory and not (has_package and has_manifest):
        raise ValueError("--advisory needs --package NAME and --manifest PATH")
    if lane == "vuln" and not (has_alert or has_advisory):
        raise ValueError("the vuln lane starts from a Dependabot alert or an advisory: agentflow run vuln --alert N, "
                         "or --advisory ID --package NAME --manifest PATH")
    if (has_alert or has_advisory) and lane != "vuln":
        raise ValueError(f"--alert and --advisory start a vuln run, not a {lane} run: agentflow run vuln --alert N, "
                         "or --advisory ID --package NAME --manifest PATH")
