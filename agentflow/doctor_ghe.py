"""The doctor's `ghe git auth` row: whether git, given the header the runner would give it, can read a GitHub
Enterprise `origin`. `doctor._ghe_checks` imports this module only once the other `ghe` rows have passed, so with
GitHub Enterprise off (or a row before it failed) nothing here loads."""

from __future__ import annotations

import os
from pathlib import Path

from agentflow import ghe_auth, git_auth, git_network, gitops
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
    code, output = run_bounded(["git", *git_network.network_args(repo, env), "ls-remote", "origin", "HEAD"], repo, env)
    if code == 0:
        return Check(name, "ok", f"git reads origin ({_source(repo)})")
    redacted = git_auth.redact(output, env)
    explained = git_auth.explain(redacted, env)
    if explained != redacted:
        detail = explained.splitlines()[0]
    else:
        detail = _last_line(redacted) or f"exit {code}"
    return Check(name, "fail", f"git could not read origin: {detail}", GHE_GIT_FIX.format(index=conn.index))
