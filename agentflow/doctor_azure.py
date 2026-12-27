"""`ado git auth`: whether git reads `origin` with what a connection would give it. `doctor` runs it, and so does
Connect, before the connection is saved.

An actor module, imported only when Azure is on. The repository's own credential helper never runs.
"""

from __future__ import annotations

import os
from pathlib import Path

from agentflow import doctor, git_auth, git_network, gitops, integrations, integrations_run
from agentflow.doctor import Check
from agentflow.integrations import Connection


def ado_git_row(conn: Connection, token: str, repo: Path) -> Check:
    """`git ls-remote origin HEAD` with prompts off. With `git_auth: pat` the token reaches git through its environment
    (`git_auth.azure_header`), never argv."""
    name = "ado git auth"
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    if conn.git_auth == "pat":
        try:
            env.update(git_auth.azure_header(conn, token, integrations_run._origin_url(repo)))
        except gitops.GitError as exc:
            return Check(name, "fail", str(exc))
    code, output = doctor.run_bounded(
        ["git", *git_network.network_args(repo, env), "ls-remote", "origin", "HEAD"], repo, env)
    if code == 0:
        return Check(name, "ok", f"git reads origin ({conn.git_auth})")
    if code is None and output == "timed out":
        detail = "timed out"
    else:
        detail = doctor._last_line(doctor._scrubbed(output, token)) or f"exit {code}"
    if conn.git_auth == "credential_manager":
        fix = "sign in with your git credential manager, or set `git_auth: pat` on this connection"
    elif conn.token == integrations.AZ_CLI:
        fix = "run `az login`, and check that your account can read the repository"
    else:
        fix = "check that the token has the Code scope and that origin is right"
    return Check(name, "fail", f"git could not read origin: {detail}", fix)
