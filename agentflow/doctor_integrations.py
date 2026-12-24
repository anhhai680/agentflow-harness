"""The doctor's host rows. The first is `integrations`: the forge and tracker a repository uses, the parked line that
says why a run cannot start, or a warning that runs are not available for it yet (issue-279, D19). `host_rows` picks
the other hosts' rows. `doctor.run_checks` imports this module."""

from __future__ import annotations

from pathlib import Path

from agentflow import doctor, integrations, integrations_run, layers
from agentflow.config import Config
from agentflow.doctor import Check

SETTINGS_FIX = "open Your settings → Integrations in `agentflow dashboard`"
NOT_YET_FIX = "you can set up and check the connection now; runs come in a later version"


def gitlab_fix(host: str, line: str) -> str:
    """The fix for a parked GitLab `host`: Your settings has no GitLab toggle, so it names the user config key."""
    if line == integrations.PARKED_LINE[host]:
        return f"set {host}.enabled: true in your user config"
    return f"add a connection for this repository under {host}.connections in your user config"


def integrations_check(cfg: Config, repo: Path) -> Check:
    """The first row."""
    name = "integrations"
    try:
        parked = integrations_run.parked(cfg, repo)
        line = None if parked is not None else integrations_run.start_line(cfg, repo)
    except layers.LayerError as exc:
        return Check(name, "fail", f"could not read the user file: {exc}", "repair the user file")
    if parked is not None:
        fix = gitlab_fix(parked.host, parked.line) if parked.host in integrations.GITLAB_KINDS else SETTINGS_FIX
        return Check(name, "fail", parked.line, fix)
    if line == integrations.GITLAB_NOT_AVAILABLE:
        return Check(name, "warn", line, NOT_YET_FIX)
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
