"""The doctor's last GitHub Enterprise rows: `ghe git auth` (whether git, given the header the runner would give it,
can read `origin`) and the vuln lane's `dependabot alerts` and `dependency review` on that host. `doctor._ghe_checks`
imports this module only once the other `ghe` rows have passed, so with GitHub Enterprise off (or a row before it
failed) nothing here loads."""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

from agentflow import doctor, forge, ghe_auth, ghe_checks, git_auth, git_network, gitops, integrations_run
from agentflow.config import Config
from agentflow.doctor import Check, _last_line, run_bounded
from agentflow.integrations import GheConnection

GHE_GIT_FIX = ("replace the token of github_enterprise.connections[{index}] with one that may read this repository, "
               "or check origin")


def _source(repo: Path) -> str:
    """What the ok row names: the token's source, `credential manager`, or `ssh` when no header applies."""
    source = git_auth.ghe_source(repo)
    if source is None:
        return "ssh"
    if source == "credential_manager":
        return "credential manager"
    return f"token from {source}"


def _ls_remote(repo: Path, env: dict[str, str]) -> tuple[int | None, str]:
    """`git ls-remote origin HEAD` for `repo` with `env`, bounded; the output has the token `env` carries removed."""
    code, output = run_bounded(["git", *git_network.network_args(repo, env), "ls-remote", "origin", "HEAD"], repo, env)
    return code, git_auth.redact(output, env)


def _unreadable(detail: str) -> str:
    return f"git could not read origin: {detail}"


def connect_git_row(repo: Path, conn: GheConnection, token: str) -> Check:
    """`ghe git auth` for a connection that is not saved yet: as `ghe_git_row`, with `token` as the header when the
    connection's `git_auth` is `token` and no header otherwise. It reads no user file."""
    name = "ghe git auth"
    fix, _ = ghe_checks.connect_fix(name, "", conn.hostname, conn.organization)
    try:
        header = git_auth.ghe_header(conn.hostname, token) if conn.git_auth == "token" else {}
    except gitops.GitError as exc:
        return Check(name, "fail", str(exc), fix)
    code, output = _ls_remote(repo, {**os.environ, "GIT_TERMINAL_PROMPT": "0", **header})
    if code == 0:
        return Check(name, "ok", "git reads origin")
    return Check(name, "fail", _unreadable(_last_line(output) or f"exit {code}"), fix)


def ghe_git_row(repo: Path, conn: GheConnection) -> Check:
    """`ghe git auth`: `git ls-remote origin HEAD` with prompts off, given the header the runner would give it
    (`gitops._origin_env`). The output is redacted before any of it is shown."""
    name = "ghe git auth"
    try:
        env = gitops._origin_env(repo, {**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    except gitops.GitError as exc:
        cause = exc.__cause__
        if isinstance(cause, ghe_auth.GhEnterpriseAuthError):
            return Check(name, "fail", str(cause), cause.fix)
        return Check(name, "fail", str(exc), GHE_GIT_FIX.format(index=conn.index))
    code, redacted = _ls_remote(repo, env)
    if code == 0:
        return Check(name, "ok", f"git reads origin ({_source(repo)})")
    explained = git_auth.explain(redacted, env)
    if explained != redacted:
        detail = explained.splitlines()[0]
    else:
        detail = _last_line(redacted) or f"exit {code}"
    return Check(name, "fail", _unreadable(detail), GHE_GIT_FIX.format(index=conn.index))


def ghe_vuln_rows(cfg: Config, repo: Path, conn: GheConnection, token: str) -> list[Check]:
    """`dependabot alerts` (the pack can run the vuln lane) and `dependency review` (`vuln.dependency_review`), read on
    the connection's host with its token, for the repository `origin` names. The token is removed from each detail."""
    alerts = "vuln" in cfg.lanes and cfg.vuln.source == "dependabot" and bool(cfg.vuln.probe)
    review = "vuln" in cfg.lanes and cfg.vuln.dependency_review
    remote = forge.Remote.parse(integrations_run._origin_url(repo), integrations_run.enterprise_hosts())
    if not (alerts or review) or remote is None or not remote.owner or not remote.name:
        return []
    env = {**ghe_auth.gh_env(conn, token, os.environ), "GH_REPO": f"{conn.hostname}/{remote.owner}/{remote.name}"}
    rows = [doctor._dependabot_check(repo, env)] if alerts else []
    if review:
        rows.append(doctor._dependency_review_check(repo, cfg.project.fork_from, env))
    return [replace(row, detail=doctor._scrubbed(row.detail, token)) for row in rows]
