"""The doctor's GitLab rows (issue-279, C10). `doctor.run_checks` imports this module only for a repository whose pair
needs a GitLab switch."""

from __future__ import annotations

from pathlib import Path

from agentflow import integrations, integrations_run, layers
from agentflow.config import Config
from agentflow.doctor import Check
from agentflow.doctor_integrations import gitlab_fix


def gitlab_checks(cfg: Config, repo: Path, on: integrations.Switches) -> list[Check]:
    """The `gitlab` rows. A row that cannot go on ends the list."""
    name = "gitlab connection"
    host = cfg.hosts.forge  # a GitLab forge goes only with its own tracker, so it names the pair's switch
    if not getattr(on, host):
        line = integrations.PARKED_LINE[host]
        return [Check(name, "fail", line, gitlab_fix(host, line))]
    try:
        conn = integrations_run.gitlab_connection_for(repo, cfg)
    except layers.LayerError as exc:
        return [Check(name, "fail", f"could not read the user file: {exc}", "repair the user file")]
    if conn is None:
        line = integrations.NO_GITLAB_CONNECTION_LINE[host]
        return [Check(name, "fail", line, gitlab_fix(host, line))]
    rows = [Check(name, "ok", f"{conn.hostname}/{conn.path} ({host}.connections[{conn.index}])")]
    from agentflow import gitlab_auth

    try:
        gitlab_auth.token(conn)
    except gitlab_auth.GitLabAuthError as exc:
        return [*rows, Check("gitlab token", "fail", str(exc), exc.fix)]
    rows.append(Check("gitlab token", "ok", gitlab_auth.source_label(conn.token)))
    return rows
