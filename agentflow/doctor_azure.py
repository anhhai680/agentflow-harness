"""`ado git auth`: whether git reads `origin` with what a connection would give it. `doctor` runs it, and so does
Connect, before the connection is saved.

An actor module, imported only when Azure is on. An agent can write `.git/config`, so the repository's own credential
helper and askpass program never run, its config can't switch the certificate check off, and git is not run at all
when it sets a proxy or says whom to trust.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from agentflow import doctor, git_auth, git_network, gitops, integrations, integrations_run
from agentflow.doctor import Check
from agentflow.integrations import Connection

_VERIFY = "AGENTFLOW_SSL_VERIFY"
NOT_RUN = "git was not run: "  # how a row starts when the repository's own config stopped the check
# `http.<name>` (and `http.<url>.<name>`) keys that reroute a request or change whom it trusts, as git prints them
_HTTP_KEYS = {"proxy": "http.proxy", "sslcainfo": "http.sslCAInfo", "sslcapath": "http.sslCAPath",
              "curloptresolve": "http.curloptResolve"}


def _redirects(repo: Path, env: dict[str, str]) -> list[str] | None:
    """The names of the settings of `repo`'s own config (its includes and worktree file too) that could send the
    request, and the token with it, to someone else; None when the config can't be listed. The user's system and global
    settings are not looked at, so a company proxy or CA set there works. A name holds no URL and no value."""
    try:
        done = subprocess.run(["git", "config", "--show-scope", "--includes", "-z", "--name-only", "--list"], cwd=repo,
                              env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=doctor.TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    fields = done.stdout.split("\0")
    found: set[str] = set()
    for scope, key in zip(fields[::2], fields[1::2]):
        if scope not in ("local", "worktree"):
            continue
        section, _, name = key.partition(".")
        name = name.rsplit(".", 1)[-1]
        if section == "http" and name in _HTTP_KEYS:
            found.add(_HTTP_KEYS[name])
        elif section == "remote" and name == "proxy":
            found.add("remote.<name>.proxy")
    return sorted(found)


def _over_the_repository(url: str | None) -> list[str]:
    """Settings that win over `.git/config`. A repository's `http.<url>.sslVerify` beats the plain key, so `url` gets
    its own, through `--config-env`: `-c` would split a URL at its first `=`."""
    args = ["-c", "http.sslVerify=true", "-c", "core.askPass="]
    if url and url.startswith("https://"):
        args.append(f"--config-env=http.{url}.sslVerify={_VERIFY}")
    return args


def ado_git_row(conn: Connection, token: str, repo: Path) -> Check:
    """`git ls-remote origin HEAD` with prompts off. With `git_auth: pat` the token reaches git through its environment
    (`git_auth.azure_header`), never argv, and only for an HTTP(S) `origin`: any other transport runs a program."""
    name = "ado git auth"
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", _VERIFY: "true"}
    redirects = _redirects(repo, env)
    if redirects is None:
        return Check(name, "fail", f"{NOT_RUN}{repo.name}'s git config could not be read",
                     "run `git config --list` in that repository and fix what it reports")
    if redirects:
        return Check(name, "fail",
                     f"{NOT_RUN}{repo.name}'s git config sets {', '.join(redirects)}, which could send the token to "
                     "someone else",
                     "remove it from that repository's git config, or set it in your own global git config")
    url = integrations_run._origin_url(repo)
    if conn.git_auth == "pat" and url and url.lower().startswith(("https://", "http://")):
        try:
            env.update(git_auth.azure_header(conn, token, url))
        except gitops.GitError as exc:
            return Check(name, "fail", str(exc))
        env["GIT_ALLOW_PROTOCOL"] = "https:http"  # `origin` is asked once per process, and may have changed since
    code, output = doctor.run_bounded(
        ["git", *git_network.network_args(repo, env), *_over_the_repository(url), "ls-remote", "origin", "HEAD"],
        repo, env)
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
