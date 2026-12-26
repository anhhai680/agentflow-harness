"""The doctor's host rows. The first is `integrations`: the forge and tracker a repository uses, the parked line that
says why a run cannot start (issue-279, D19), or a warning for an `origin` on a host agentflow doesn't know
(connect-hosts H1). `host_rows` picks the other hosts' rows. `doctor.run_checks` imports this module."""

from __future__ import annotations

from pathlib import Path

from agentflow import doctor, integrations, integrations_run, layers
from agentflow.config import Config
from agentflow.doctor import Check

SETTINGS_FIX = "open Your settings → Integrations in `agentflow dashboard`"
UNKNOWN_FIX = ("if it is GitHub Enterprise or GitLab, connect it in Your settings → Integrations in `agentflow "
               "dashboard`; if it is an SSH alias for github.com, set forge.host: github in the pack")
ADDRESS_FIX = ("agentflow reads https:// addresses with no port, and ssh addresses with the user git; change origin "
               "to one of them")


def gitlab_fix(host: str, line: str) -> str:
    """The fix for a parked GitLab `host`: Your settings has no GitLab toggle, so it names the user config key."""
    if line == integrations.PARKED_LINE[host]:
        return f"set {host}.enabled: true in your user config"
    return f"add a connection for this repository under {host}.connections in your user config"


def integrations_check(cfg: Config, repo: Path) -> Check:
    """The first row."""
    name = "integrations"
    try:
        found = integrations_run.setup_repo(name, repo, cfg)
    except layers.LayerError as exc:
        return Check(name, "fail", f"could not read the user file: {exc}", "repair the user file")
    parked, unknown = found.parked, found.unknown
    if parked is not None:
        fix = gitlab_fix(parked.host, parked.line) if parked.host in integrations.GITLAB_KINDS else SETTINGS_FIX
        return Check(name, "fail", parked.line, fix)
    if unknown is not None and not found.forge_set:  # a warning only: the host can be an SSH alias for github.com
        detail = f"origin is on {unknown.hostname}, which agentflow doesn't know, so it is treated as github.com"
        return Check(name, "warn", detail, UNKNOWN_FIX if unknown.connectable else ADDRESS_FIX)
    return Check(name, "ok", f"forge {cfg.hosts.forge}, tracker {cfg.hosts.tracker}")


def host_rows(cfg: Config, repo: Path, on: integrations.Switches) -> list[Check]:
    """The Azure DevOps, GitHub Enterprise and GitLab rows this repository needs, then one warning per owed write."""
    rows: list[Check] = []
    if on.azure_devops:
        rows.extend(doctor._ado_checks(cfg, repo))
    needed = integrations.needs(cfg.hosts)
    if integrations.GHE in needed:
        rows.extend(doctor._ghe_checks(cfg, repo, on))
    if needed & set(integrations.GITLAB_KINDS):
        from agentflow import doctor_gitlab  # here: a repository that is not on GitLab loads no GitLab module

        rows.extend(doctor_gitlab.gitlab_checks(cfg, repo, on))
    return [*rows, *doctor._owed_checks(repo)]
