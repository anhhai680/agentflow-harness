"""`agentflow doctor`: whether this machine can run the pack, checked before a run spends money.

It looks at the agent CLIs and their logins, `gh`, Dependabot alert access (when the pack can run the `vuln` lane: `vuln` in
`lanes`, `vuln.source` `dependabot` and a `vuln.probe`; one read-only `gh api` call), the dependency review API (with
`vuln.dependency_review`; one more read-only `gh api` call), the merge method (with `ci.auto_merge`; one more read-only
`gh api repos/{owner}/{repo}` call), on Azure DevOps the claim branch rows (`ado claims branch`: one permission evaluation sent as a POST, and `ado claims policy`) and `ado boards` (the work item types, and, unless `azure_boards.sync_tag` is `""`, the Backlog's query with `$top` 1; reads only), the `origin` remote, the claims on it (with `backlog.claims` in a `backlog` pack; one read-only `git ls-remote`), Docker (when a gate runs it), the state dir and the programs each gate
and the vuln probe run. Every external command is bounded by `TIMEOUT_S`. It changes nothing except
creating the state dir and a probe file there that it removes at once.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shlex
import shutil
import subprocess
import urllib.parse
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal, Sequence

from agentflow import claims, forge, ghe_checks, integrations, integrations_run, keepawake, layers, metrics, pack, platform_compat, platform_report, repo_set, run_env, safeio
from agentflow.config import AzureBoardsPolicy, Config, ConfigError, load_config
from agentflow.integrations import Connection, Hosts
from agentflow.state import runs_root
from agentflow.vuln import REVIEW_API

TIMEOUT_S = 20  # each external command
MAX_USER_SETTINGS_BYTES = 256 * 1024  # the most of the user's Claude settings file that is read
USER_SETTINGS_RISK_KEYS = ("env", "apiKeyHelper", "permissions")  # keys a run that skips the user settings loses

LOGIN_CHECKS = {"claude": ("auth", "status", "run `claude auth login`"),
                "codex": ("login", "status", "run `codex login`")}
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_OPERATOR_CHARS = set("();|&\n")
_BUILTINS = frozenset("true false test [ [[ cd export set source . exec command env time if then elif else fi for do "
                      "done while until case esac { } ! exit trap".split())
_PREFIXES = frozenset("if then elif else do while until { ! time".split())  # a keyword the command follows on


@dataclass(frozen=True)
class Check:
    name: str
    status: Literal["ok", "warn", "fail"]
    detail: str
    fix: str = ""


def simple_commands(command: str) -> list[list[str]]:
    """The words of each simple command in a shell `command`, in order, once `NAME=value` prefixes and a leading
    keyword (`if`, `then`, `do`, `!` ...) are skipped; an empty command is left out. Raises `ValueError` when the
    command can't be tokenised (an unbalanced quote)."""
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";()<>|&\n")
    lexer.commenters = "#"
    lexer.whitespace = " \t\r"  # a newline separates commands, like `;`
    lexer.whitespace_split = True
    segments: list[list[str]] = [[]]
    for token in lexer:
        if token and set(token) <= _OPERATOR_CHARS:
            segments.append([])
        else:
            segments[-1].append(token)
    commands: list[list[str]] = []
    for words in segments:
        rest = list(words)
        while rest and (_ASSIGNMENT.match(rest[0]) or rest[0] in _PREFIXES):
            rest.pop(0)
        if rest:
            commands.append(rest)
    return commands


def gate_programs(command: str) -> list[str]:
    """The programs a gate's shell `command` runs, in order and without repeats: the first word of each simple
    command (`simple_commands`). A shell builtin or keyword, and a word starting with `$`, is no program. Raises
    `ValueError` when the command can't be tokenised (an unbalanced quote)."""
    programs: list[str] = []
    for words in simple_commands(command):
        if words[0] in _BUILTINS or words[0].startswith("$") or words[0] in programs:
            continue
        programs.append(words[0])
    return programs


def run_bounded(argv: list[str], cwd: Path, env: dict[str, str] | None = None) -> tuple[int | None, str]:
    """`(exit code, output)` of `argv`, bounded by `TIMEOUT_S`; the code is None when it timed out or could not start.
    `env` is the process environment of the command; None keeps this process's."""
    try:
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, errors="replace", **platform_compat.spawn_options())
    except OSError as exc:
        return None, str(exc)
    platform_compat.track(proc)
    try:
        output, _ = proc.communicate(timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        try:
            platform_compat.kill_tree(proc.pid)
        except OSError:
            proc.kill()
        proc.communicate()
        return None, "timed out"
    return proc.returncode, output.strip()


def _last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def _failed(name: str, code: int | None, output: str, fix: str) -> Check:
    detail = "timed out" if output == "timed out" and code is None else (_last_line(output) or f"exit {code}")
    return Check(name, "fail", detail, fix)


def agent_check(cfg: Config, repo: Path, name: str) -> Check:
    """One agent's check: its command is a bare program on PATH, and (where known) logged in."""
    spec = cfg.agents[name]
    label = f"agent:{name}"
    program = spec.command[0] if spec.command else ""
    install = f"install `{program}`, or set `agents.{name}.enabled: false`"
    if not program or "/" in program or os.sep in program:
        return Check(label, "fail", f"{program or 'no command'!r} is not a bare command name",
                     f"set `agents.{name}.command` to a program on PATH, or set `agents.{name}.enabled: false`")
    found = shutil.which(program)
    if not found:
        return Check(label, "fail", f"`{program}` is not on PATH", install)
    login = LOGIN_CHECKS.get(program)
    if login is None:
        return Check(label, "warn", f"{found} found; login not checked")
    code, output = run_bounded([*spec.command, login[0], login[1]], repo)
    if code == 0:
        return Check(label, "ok", f"{found}, logged in")
    return _failed(label, code, output, login[2])


def _agent_checks(cfg: Config, repo: Path) -> list[Check]:
    return [agent_check(cfg, repo, name) for name, spec in cfg.agents.items() if spec.enabled]


def claude_config_dir() -> Path:
    """Claude Code's config dir: `$CLAUDE_CONFIG_DIR`, else `~/.claude`."""
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(env) if env else Path.home() / ".claude"


def _read_user_settings() -> dict | None:
    """The user's Claude `settings.json` as a mapping: `{}` when there is none, None when the file is there but was
    not read (unreadable, oversize, symlinked, not a regular file, not JSON or not a mapping). This reads one file and
    runs no command."""
    try:
        raw = safeio.read_bytes(claude_config_dir() / "settings.json", MAX_USER_SETTINGS_BYTES)
        if raw is None:
            return {}
        data = json.loads(raw)
    except (OSError, ValueError, RecursionError):  # SymlinkRefused is an OSError; JSON errors are ValueErrors
        return None
    return data if isinstance(data, dict) else None


def _user_settings_check(cfg: Config) -> Check | None:
    """What a Claude run session no longer loads from the user's own settings (`agents.claude.user_settings: false`).
    Only key names and counts are reported, never a value of the user's file. None when the claude agent is off or
    keeps the user settings."""
    spec = cfg.agents.get("claude")
    if spec is None or not spec.enabled or spec.user_settings:
        return None
    name = "claude user settings"
    data = _read_user_settings()
    if data is None:  # never the path or a value: the user checks the file themselves
        return Check(name, "ok", "runs skip your user Claude settings; the file was not read (a symlink, too large, not "
                     "a file or not a JSON mapping), so check it yourself for "
                     f"{', '.join(f'`{key}`' for key in USER_SETTINGS_RISK_KEYS)}: runs don't apply them")
    risky = [key for key in USER_SETTINGS_RISK_KEYS if key in data]
    if risky:
        return Check(name, "warn",
                     f"runs skip your user Claude settings, including {', '.join(f'`{key}`' for key in risky)}: an API key "
                     "helper, provider or proxy env, or deny rules set there don't apply in runs (`doctor`'s login check "
                     "still reads them)",
                     "move them to the project's .claude/settings.json or the pack's defaults.env, or set "
                     "`agents.claude.user_settings: true` in your user file")
    plugins = data.get("enabledPlugins")
    hooks = data.get("hooks")
    plugin_count = sum(value is True for value in plugins.values()) if isinstance(plugins, dict) else 0
    hook_count = len(hooks) if isinstance(hooks, dict) else 0
    parts = []
    if plugin_count:
        parts.append(f"{plugin_count} plugin{'s' if plugin_count != 1 else ''}")
    if hook_count:
        parts.append(f"{hook_count} hook event{'s' if hook_count != 1 else ''}")
    detail = "runs skip your user Claude settings" + (f": {', '.join(parts)}" if parts else "")
    return Check(name, "ok", detail)


def _gh_check(repo: Path) -> Check:
    if not shutil.which("gh"):
        return Check("gh", "fail", "`gh` is not on PATH", "install gh (https://cli.github.com), then run `gh auth login`")
    code, output = run_bounded(["gh", "auth", "status"], repo)
    if code == 0:
        return Check("gh", "ok", "signed in (this check needs the network)")
    check = _failed("gh", code, output, "run `gh auth login`")
    return Check("gh", "fail", f"{check.detail} (this check needs the network)", check.fix)


def _gh_fields_check(repo: Path) -> Check:
    """Whether this `gh` lists `blockedBy` among the `issue list --json` fields. `gh` prints the field list when
    `--json` has no value, offline and without a login, so the exit code is ignored."""
    _, output = run_bounded(["gh", "issue", "list", "--json"], repo)
    if any(line.strip() == "blockedBy" for line in output.splitlines()):
        return Check("gh issue fields", "ok", "this gh reads issue dependencies")
    return Check("gh issue fields", "fail", "this gh cannot read issue dependencies (no blockedBy field)",
                 "update gh: the Backlog cannot read issue dependencies")


def _dependabot_check(repo: Path, env: dict[str, str] | None = None) -> Check:
    """Whether the token reads Dependabot alerts: one read-only `GET` of one alert. `{owner}` and `{repo}` are filled
    in by `gh` from the repository's remote, or from `env`'s `GH_REPO` (GitHub Enterprise)."""
    code, output = run_bounded(["gh", "api", "repos/{owner}/{repo}/dependabot/alerts?per_page=1"], repo, env)
    if code == 0:
        return Check("dependabot alerts", "ok", "Dependabot alerts readable")
    if "HTTP 403" in output:  # a warning: `run vuln --alert` refuses this token itself, naming the permission
        return Check("dependabot alerts", "warn", _last_line(output) or "HTTP 403", "the token needs \"Dependabot alerts: read\", or this may be a rate limit or SSO enforcement (see the detail); "
                     "`vuln.source: \"\"` turns this check off")
    if "HTTP 404" in output:
        return Check("dependabot alerts", "warn", "Dependabot alerts are off for this repository, or the token cannot see them",
                     "turn on Dependabot alerts in the repository's security settings, or set `vuln.source: \"\"`")
    detail = "timed out" if code is None and output == "timed out" else (_last_line(output) or f"exit {code}")
    return Check("dependabot alerts", "warn", f"could not read the alerts: {detail}", "check `gh auth status` and the network")


MERGE_METHOD_FLAGS = {"merge": "allow_merge_commit", "squash": "allow_squash_merge", "rebase": "allow_rebase_merge"}


def _merge_method_check(repo: Path, method: str) -> Check:
    """Whether the repository allows `ci.merge_method`: one read-only `GET` of the repository. A warning, never a failure."""
    fix = "set `ci.merge_method` to a method the repository's settings allow, or allow this one there"
    code, output = run_bounded(["gh", "api", "repos/{owner}/{repo}"], repo)
    if code != 0:
        detail = "timed out" if code is None and output == "timed out" else (_last_line(output) or f"exit {code}")
        return Check("merge method", "warn", f"could not read the repository's settings: {detail}", fix)
    try:
        allowed = json.loads(output).get(MERGE_METHOD_FLAGS.get(method, ""))
    except (ValueError, AttributeError):
        return Check("merge method", "warn", "the repository's settings were not JSON", fix)
    if allowed is True:
        return Check("merge method", "ok", f"the repository allows the {method} merge")
    return Check("merge method", "warn", f"the repository does not allow the {method} merge", fix)


def _dependency_review_check(repo: Path, fork_from: str, env: dict[str, str] | None = None) -> Check:
    """Whether the token reads the dependency review API: one read-only `GET` comparing the base branch with itself, so it
    answers the same permission and dependency-graph questions as a real review."""
    ref = urllib.parse.quote(fork_from, safe="")
    code, output = run_bounded(["gh", "api", f"{REVIEW_API}/{ref}...{ref}"], repo, env)
    if code == 0:
        return Check("dependency review", "ok", "dependency review readable")
    if "HTTP 403" in output:
        return Check("dependency review", "warn", _last_line(output) or "HTTP 403",
                     "a private repository needs GitHub Advanced Security; a fork can't be compared; or set `vuln.dependency_review: false`")
    if "HTTP 404" in output:
        return Check("dependency review", "warn", "the dependency review API is not available for this repository",
                     "turn on the dependency graph in the repository's settings")
    detail = "timed out" if code is None and output == "timed out" else (_last_line(output) or f"exit {code}")
    return Check("dependency review", "warn", f"could not read the dependency review: {detail}", "check `gh auth status` and the network")


def gh_sign_in(repo: Path) -> str:
    """Whether `gh` is signed in: `"signed_in"`, `"signed_out"` or `"no_gh"` (not on PATH). One bounded `gh auth status`."""
    if not shutil.which("gh"):
        return "no_gh"
    code, _ = run_bounded(["gh", "auth", "status"], repo)
    return "signed_in" if code == 0 else "signed_out"


# --------------------------------------------------------------------------- hosts (issue-156, slice A2)

SCOPES = ("Code", "Build", "Work Items")  # the Azure DevOps token scopes doctor probes, in the order it reports them
_HOST_NAMES = {"github": "GitHub", "azure_devops": "Azure DevOps", "github_enterprise": "GitHub Enterprise"}
_WIQL_PROBE = "SELECT [System.Id] FROM WorkItems WHERE [System.Id] = 0"
_FIELD_MAX = 80  # the most of an event's field a row repeats


def _integrations_check(cfg: Config, repo: Path) -> Check:
    """The first row: the forge and tracker this repository uses, or the parked line that says why a run cannot start."""
    try:
        parked = integrations_run.parked(cfg, repo)
    except layers.LayerError as exc:
        return Check("integrations", "fail", f"could not read the user file: {exc}", "repair the user file")
    if parked is not None:
        return Check("integrations", "fail", parked.line, "open Your settings → Integrations in `agentflow dashboard`")
    return Check("integrations", "ok", f"forge {cfg.hosts.forge}, tracker {cfg.hosts.tracker}")


def _switches(cfg: Config) -> integrations.Switches:
    """The host switches now (the user file, read live), or the loaded ones when the file cannot be read."""
    try:
        return integrations_run.switches()
    except layers.LayerError:
        return cfg.switches


def ado_needed_scopes(hosts: Hosts) -> tuple[str, ...]:
    """The token scopes a pair needs: Code and Build for an Azure Repos forge (its pull requests and CI), Work Items
    for an Azure Boards tracker."""
    scopes: list[str] = []
    if hosts.forge == "azure_repos":
        scopes += ["Code", "Build"]
    if hosts.tracker == "azure_boards":
        scopes.append("Work Items")
    return tuple(scopes)


def _az_org_fix(org: str) -> str:
    """The fix for an `az_cli` connection whose organization refused the signed-in account's token."""
    return (f"the signed-in account cannot use organization {org}: run `az login --tenant <the organization's tenant>` or "
            "`az account set`, or ask an administrator to add your account")


def _az_scope_fix(scope: str, project: str | None) -> str:
    """The fix for an `az_cli` connection whose account may not use `scope` (in `project`, when the connection names one)."""
    return f"ask a project administrator for access to {scope}" + (f" in {project}" if project else "")


def _ado_refusal(name: str, exc: BaseException, scope: str = "", az: bool = False) -> Check:
    """The row for a refused call, from the kind of the `AdoError` and never its reply: a missing scope or an expired
    token, a policy, or anything else (a warning: the network or the host, not the token). With `az` (an `az_cli`
    connection) an `auth` refusal names the signed-in account, and the caller fills in the place (`_az_org_fix`,
    `_az_scope_fix`), because this has no connection."""
    kind = getattr(exc, "kind", "")
    if kind == "policy":
        return Check(name, "fail", "an organization or tenant policy refused the token",
                     "ask the organization's administrator about its PAT policy (global, full-scoped and lifespan limits)")
    if kind == "auth" and az:
        detail = f"the signed-in account may not use {scope}" if scope else str(exc)
        return Check(name, "fail", detail, "run `az login`, then run doctor again")
    if kind == "auth" and scope:
        return Check(name, "fail", f"missing the {scope} scope",
                     f"make a token with the {scope} scope and save it again in Your settings → Integrations")
    if kind == "auth":
        return Check(name, "fail", str(exc), "make a new token and save it in Your settings → Integrations")
    return Check(name, "warn", str(exc), "check the network and the connection's organization, then run doctor again")


def ado_valid_row(conn: Connection, token: str) -> Check:
    """`ado token valid`: one `GET _apis/connectionData` for the organization, which any valid token may read."""
    from agentflow import ado_http

    try:
        ado_http.request(
            conn, token, "GET", ["connectionData"], project=False, api_version=ado_http.CONNECTION_DATA_API_VERSION
        )
    except ado_http.AdoError as exc:
        az = conn.token == integrations.AZ_CLI
        row = _ado_refusal("ado token valid", exc, az=az)
        return replace(row, fix=_az_org_fix(conn.org)) if az and getattr(exc, "kind", "") == "auth" else row
    return Check("ado token valid", "ok", "Azure DevOps accepts the token")


def _probe(conn: Connection, token: str, scope: str, repo_name: str | None) -> None:
    from agentflow import ado_http

    if scope == "Code":
        ado_http.request(conn, token, "GET", ["git", "repositories", *([repo_name] if repo_name else [])])
    elif scope == "Build":
        ado_http.request(conn, token, "GET", ["build", "builds"], query={"$top": "1"})
    else:
        ado_http.request(conn, token, "POST", ["wit", "wiql"], body={"query": _WIQL_PROBE})


def ado_scope_rows(conn: Connection, token: str, scopes: Sequence[str], repo_name: str | None) -> list[Check]:
    """One `ado scopes` row per scope: a cheap read the scope allows. Code reads the repository `repo_name` (the
    repositories when it is None), Build lists one build, Work Items runs a query that matches nothing."""
    from agentflow import ado_http

    rows: list[Check] = []
    for scope in scopes:
        try:
            _probe(conn, token, scope, repo_name)
        except ado_http.AdoError as exc:
            az = conn.token == integrations.AZ_CLI
            row = _ado_refusal("ado scopes", exc, scope, az)
            if az and getattr(exc, "kind", "") == "auth":
                row = replace(row, fix=_az_scope_fix(scope, conn.project))
            rows.append(row if row.status == "fail" else replace(row, detail=f"{scope}: {row.detail}"))
        else:
            rows.append(Check("ado scopes", "ok", f"{scope} scope ok"))
    return rows


def _scrubbed(text: str, token: str) -> str:
    """`text` with the token and its Basic-header form removed (git is not expected to print either)."""
    for secret in (token, base64.b64encode(f":{token}".encode()).decode("ascii")):
        if secret:
            text = text.replace(secret, "[redacted]")
    return text


def _git_auth_row(conn: Connection, token: str, repo: Path) -> Check:
    """`ado git auth`: `git ls-remote origin HEAD` with prompts off. With `git_auth: pat` the token reaches git through
    its environment (`ado_auth.git_env`), never argv."""
    from agentflow import ado_auth, ado_http

    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    if conn.git_auth == "pat":
        env.update(ado_auth.git_env(conn, token))
        if ado_http._seam_port() is not None:  # the test seam: the header's scope is the seam's URL, as git_auth's is
            env["GIT_CONFIG_KEY_0"] = f"http.{ado_http.base_url(conn)}.extraheader"
    code, output = run_bounded(["git", "ls-remote", "origin", "HEAD"], repo, env)
    if code == 0:
        return Check("ado git auth", "ok", f"git reads origin ({conn.git_auth})")
    detail = "timed out" if code is None and output == "timed out" else (_last_line(_scrubbed(output, token)) or f"exit {code}")
    if conn.git_auth == "credential_manager":
        fix = "sign in with your git credential manager, or set `git_auth: pat` on this connection"
    elif conn.token == integrations.AZ_CLI:
        fix = "run `az login`, and check that your account can read the repository"
    else:
        fix = "check that the token has the Code scope and that origin is right"
    return Check("ado git auth", "fail", f"git could not read origin: {detail}", fix)


def _github_git_auth_row(repo: Path) -> Check | None:
    """`github git auth`: `git ls-remote origin HEAD` with prompts off, given the token header the runner would give
    it (`gitops._origin_env`). None unless GitHub is on and `origin` is a `github.com` HTTPS remote."""
    from agentflow import git_auth, git_network, github_auth, gitops

    if git_auth.github_source(repo) is None:
        return None
    name = "github git auth"
    try:
        env = gitops._origin_env(repo, {**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    except gitops.GitError as exc:
        cause = exc.__cause__
        if isinstance(cause, github_auth.GitHubAuthError):
            return Check(name, "fail", str(cause), cause.fix)
        return Check(name, "fail", str(exc), GITHUB_GIT_FIX)
    code, output = run_bounded(["git", *git_network.network_args(repo, env), "ls-remote", "origin", "HEAD"], repo, env)
    if code == 0:
        try:
            source = github_auth.source_name(github_auth.configured())
        except (layers.LayerError, github_auth.GitHubAuthError):
            source = git_auth.SOURCE_UNKNOWN
        held = any(key.startswith("GIT_CONFIG_VALUE_") and value.startswith("Authorization: Basic ")
                   for key, value in env.items())
        return Check(name, "ok", f"git reads origin (token from {source})" if held else "git reads origin (no token)")
    redacted = git_auth.redact(output, env)
    explained = git_auth.explain(redacted, env)
    if explained != redacted:
        detail = explained.splitlines()[0]
    else:
        detail = _last_line(redacted) or f"exit {code}"
    return Check(name, "fail", f"git could not read origin: {detail}", GITHUB_GIT_FIX)


GITHUB_GIT_FIX = ("set `github.token` in your user config to a token that may read this repository, or run "
                  "`gh auth login`")


# --------------------------------------------------------------------------- GitHub Enterprise (C9)

_GHE_PROBES = (("contents", ""), ("pull requests", "/pulls?per_page=1"), ("issues", "/issues?per_page=1"))


def _ghe_gh(conn: integrations.GheConnection, token: str, args: list[str], cwd: Path) -> tuple[int | None, str]:
    """`gh api --hostname <host> <args>` with the connection's own environment (`ghe_auth.gh_env`: its token is the
    only one present), bounded; the output has the token removed."""
    from agentflow import ghe_auth

    code, output = run_bounded(["gh", "api", "--hostname", conn.hostname, *args], cwd,
                               ghe_auth.gh_env(conn, token, os.environ))
    return code, _scrubbed(output, token)


def ghe_valid_row(conn: integrations.GheConnection, token: str) -> Check:
    """`ghe token valid`: the host accepts the token (`GET /user`). A refused token leaves the cache."""
    name = "ghe token valid"
    code, output = _ghe_gh(conn, token, ["/user"], Path.cwd())
    if code == 0:
        return Check(name, "ok", f"{conn.hostname} accepts the token")
    from agentflow import ghe_auth

    ghe_auth.drop_cached(conn)
    kind = ghe_checks.refusal_kind(output)
    if kind == "tls":
        return Check(name, "fail", "the host's TLS certificate is not trusted", "add the host's CA certificate to the "
                     "system trust store; agentflow has no switch to skip verification")
    if kind == "auth":
        return Check(name, "fail", "the host refused the token (expired, revoked or made for another host)",
                     f"make a new token on {conn.hostname} and store it again")
    return Check(name, "fail", _last_line(output) or f"exit {code}",
                 "check the network and the hostname, then run doctor again")


def ghe_org_row(conn: integrations.GheConnection, token: str) -> Check:
    """`ghe organization`: the token can see the connection's organization (`orgs/<org>`, else `users/<org>`)."""
    for path in (f"orgs/{conn.organization}", f"users/{conn.organization}"):
        code, _ = _ghe_gh(conn, token, [path], Path.cwd())
        if code == 0:
            return Check("ghe organization", "ok", f"{conn.organization} on {conn.hostname}")
    return Check("ghe organization", "fail", f"the token cannot see {conn.organization} on {conn.hostname}",
                 "give the token access to that organization or user, or correct the connection's organization")


def _needs_workflow_scope(repo: Path) -> bool:
    """Whether the repository's base commit holds workflows. It reads git only, never the working tree."""
    from agentflow import gitops

    sha = gitops.commit_at(repo, "origin/HEAD") or gitops.commit_at(repo, "HEAD")
    return sha is not None and ghe_checks.has_workflows(gitops.verified_tree_paths(repo, sha) or [])


def ghe_scope_rows(conn: integrations.GheConnection, token: str, repo: Path | None) -> list[Check]:
    """`ghe scopes`: a classic token's `repo` scope (and `workflow` for a repository with workflows), read from the
    `X-OAuth-Scopes` header; a fine-grained token has no header, so its repository, pull requests and issues are
    probed instead. Without a repository only the classic `repo` scope is judged; a fine-grained token there is a
    warning. One failing row per missing scope or unreadable area."""
    name = "ghe scopes"
    code, output = _ghe_gh(conn, token, ["--include", "/user"], repo or Path.cwd())
    if code != 0:
        return [Check(name, "warn", f"could not read the token's scopes: {_last_line(output) or f'exit {code}'}",
                      "check the network and the hostname, then run doctor again")]
    scopes = ghe_checks.oauth_scopes(output)
    if scopes is None and repo is None:
        return [Check(name, "warn", "checked per repository by doctor")]
    if scopes is not None:
        missing = ghe_checks.missing_scopes(scopes, repo is not None and _needs_workflow_scope(repo))
        if not missing:
            return [Check(name, "ok", f"classic token with the {', '.join(scopes) or 'no'} scopes")]
        return [Check(name, "fail", f"missing the {scope} scope", "make a classic token with the repo scope (and "
                      "workflow, for a repository with .github/workflows) and store it again") for scope in missing]
    remote = forge.Remote.parse(integrations_run._origin_url(repo), integrations_run.enterprise_hosts())
    if remote is None or not remote.owner or not remote.name:
        return [Check(name, "warn", "origin names no repository to probe", "set origin to the repository's URL")]
    base = f"repos/{remote.owner}/{remote.name}"
    failed = [what for what, tail in _GHE_PROBES if _ghe_gh(conn, token, [base + tail], repo)[0] != 0]
    if not failed:
        return [Check(name, "ok", "fine-grained token reads contents, pull requests and issues")]
    return [Check(name, "fail", f"the token cannot read the repository's {what}", "give the fine-grained token read "
                  "and write access to contents, pull requests, issues and checks") for what in failed]


def ghe_version_row(conn: integrations.GheConnection, token: str) -> Check | None:
    """`ghe version`: None for a `*.ghe.com` host (a hosted service). A server below 3.14, or one whose version cannot
    be read, is a warning: runs still start."""
    if conn.hostname.endswith(".ghe.com"):
        return None
    name = "ghe version"
    code, output = _ghe_gh(conn, token, ["meta"], Path.cwd())
    version = None
    if code == 0:
        try:
            body = json.loads(output)
        except ValueError:
            body = None
        version = body.get("installed_version") if isinstance(body, dict) else None
    below = ghe_checks.version_below(version)
    if below is None:
        return Check(name, "warn", "the server's version could not be read", "check that the host answers `meta`, "
                     "then run doctor again")
    if below:
        return Check(name, "warn", f"GitHub Enterprise Server {version} is below 3.14",
                     "ask your administrator to upgrade; runs still start")
    return Check(name, "ok", f"GitHub Enterprise Server {version}")


def _ghe_checks(cfg: Config, repo: Path, on: integrations.Switches) -> list[Check]:
    """The `ghe` rows (this repository uses GitHub Enterprise): the connection, its token, whether the host accepts
    it, the organization, the scopes and the server version. Each row that cannot go on ends the list, so no request
    is made without a token."""
    name = "ghe connection"
    if not on.github_enterprise:
        return [Check(name, "fail", integrations.PARKED_LINE["github_enterprise"],
                      "set github_enterprise.enabled: true in your user config")]
    try:
        conn = integrations_run.ghe_connection_for(repo, cfg)
    except layers.LayerError:
        conn = None
    if conn is None:
        return [Check(name, "fail", integrations.NO_GHE_CONNECTION_LINE, "add a connection for this host and owner "
                      "under github_enterprise.connections in your user config")]
    from agentflow import ghe_auth

    rows = [Check(name, "ok", f"{conn.hostname}/{conn.organization} (github_enterprise.connections[{conn.index}])")]
    try:
        token = ghe_auth.token(conn)
    except ghe_auth.GhEnterpriseAuthError as err:
        return [*rows, Check("ghe token", "fail", str(err), err.fix)]
    rows.append(Check("ghe token", "ok", f"from {ghe_auth.source_label(conn.token)}"))
    valid = ghe_valid_row(conn, token)
    rows.append(valid)
    if valid.status == "fail":
        return rows
    rows.extend([ghe_org_row(conn, token), *ghe_scope_rows(conn, token, repo)])
    version = ghe_version_row(conn, token)
    if version is not None:
        rows.append(version)
    from agentflow import doctor_ghe  # here: it imports this module

    rows.extend([doctor_ghe.ghe_git_row(repo, conn), *doctor_ghe.ghe_vuln_rows(cfg, repo, conn, token)])
    return rows


def _source_label(conn: Connection) -> str:
    """How a row names the token's source: `keychain`, `file`, `az_cli`, `env:NAME`; anything else (never a value) is
    unnamed."""
    if conn.token in ("keychain", "file", integrations.AZ_CLI) or re.fullmatch(r"env:[A-Z_][A-Z0-9_]{0,63}", conn.token):
        return conn.token
    return "its configured source"


def _ado_checks(cfg: Config, repo: Path) -> list[Check]:
    """The Azure DevOps rows (the user's Azure DevOps switch is on): the test seam warning, then, when this repository
    needs Azure DevOps, the connection, its token, whether Azure DevOps accepts it, each needed scope and git's access.
    A failed connection, token or acceptance row skips the rows after it, so no request is made without a token."""
    from agentflow import ado_http

    rows: list[Check] = []
    if ado_http.seam_ignored():
        rows.append(Check("ado test seam", "warn", "AGENTFLOW_ADO_BASE is set, but the test seam applies only with "
                          "AGENTFLOW_TESTING=1 and a value of exactly http://127.0.0.1:<port>/, so it is ignored",
                          "unset AGENTFLOW_ADO_BASE"))
    if "azure_devops" not in integrations.needs(cfg.hosts):
        return rows
    try:
        conn = integrations_run.connection_for(repo, cfg)
    except layers.LayerError:
        conn = None
    if conn is None:
        return [*rows, Check("ado connection", "fail", integrations.NO_CONNECTION_LINE,
                             "add a connection in Your settings → Integrations")]
    where = conn.org + (f"/{conn.project}" if conn.project else "")
    az = conn.token == integrations.AZ_CLI
    source = "from the Azure CLI sign-in (az_cli)" if az else f"in {_source_label(conn)}"
    rows.append(Check("ado connection", "ok", f"{where}, token {source}, git auth {conn.git_auth}"))
    from agentflow import ado_auth

    if az:
        try:
            signed_in = ado_auth.az_signed_in(conn)
        except ado_auth.AdoAuthError as exc:
            return [*rows, Check("ado az", "fail", "az is not on PATH", exc.fix)]
        if not signed_in:
            return [*rows, Check("ado az", "fail", "az is not signed in",
                                 "run `az login` (add --allow-no-subscriptions for an account with no Azure subscription)")]
        rows.append(Check("ado az", "ok", "az is signed in"))
    try:
        token = ado_auth.token(conn)
    except ado_auth.AdoAuthError as exc:
        return [*rows, Check("ado token", "fail", str(exc), exc.fix)]
    if az and ado_auth.last_expiry_known(conn) is False:
        rows.append(Check("ado token", "warn", "az prints no expires_on, so the token is fetched again for every call",
                          "update the Azure CLI (`az upgrade`)"))
    else:
        rows.append(Check("ado token", "ok", "fetched from the Azure CLI sign-in" if az else f"found in {_source_label(conn)}"))
    valid = ado_valid_row(conn, token)
    rows.append(valid)
    if valid.status != "ok":
        return rows
    remote = None
    if cfg.hosts.forge == "azure_repos":
        code, output = run_bounded(["git", "remote", "get-url", "origin"], repo)
        remote = forge.Remote.parse(output) if code == 0 else None
    if conn.project is None and remote is not None and remote.project:
        conn = replace(conn, project=remote.project)
    rows.extend(ado_scope_rows(conn, token, ado_needed_scopes(cfg.hosts), remote.repo if remote is not None else None))
    if cfg.hosts.forge == "azure_repos":
        rows.append(_git_auth_row(conn, token, repo))
        names = [name for name, due in ((_CI_NAME, _ado_ci_due(cfg)), (_MERGE_NAME, _ado_merge_due(cfg))) if due]
        claims_due = _ado_claims_due(cfg)
        if (names or claims_due) and remote is not None:
            from agentflow import ado_http

            guid = project_id = None
            configs: list[object] = []
            failure: ado_http.AdoError | None = None
            try:
                guid, project_id, configs = _ado_configs(conn, token, remote)
            except ado_http.AdoError as exc:
                failure = exc
            if failure is not None:
                rows.extend(_ado_refusal(name, failure) for name in names)
            else:
                for row in (_ado_ci_row(cfg, conn, token, guid, configs), _ado_merge_row(cfg, guid, configs)):
                    if row is not None:
                        rows.append(row)
            if claims_due:
                rows.extend(_ado_claims_rows(conn, token, remote.repo, guid, project_id, configs, failure))
    if cfg.hosts.tracker == "azure_boards":
        boards, names = _ado_boards_row(cfg, conn, token, repo)
        rows.append(boards)
        finding = _ado_finding_type_row(cfg, names, integrations_run.boards_project(repo, cfg) or conn.project or "")
        if finding is not None:
            rows.append(finding)
    return rows


_CLASSIC = 1  # a build definition's `process.type` for a classic (designer) pipeline; 2 is a YAML one
_CI_NAME = "ado ci checks"
_MERGE_NAME = "ado merge method"
_FINDING_TYPE_NAME = "ado finding type"


def _ado_ci_due(cfg: Config) -> bool:
    return cfg.hosts.forge == "azure_repos" and cfg.verify.evidence == "ci" and bool(cfg.verify.ci_checks)


def _ado_merge_due(cfg: Config) -> bool:
    return cfg.hosts.forge == "azure_repos" and bool(cfg.ci.get("auto_merge"))


def _ado_configs(conn: Connection, token: str, remote: forge.Remote) -> tuple[str | None, str | None, list[object]]:
    """The repository's GUID, its project's id and the project's branch policy configurations, read once for every row
    that needs them (an id is None when the reply holds no string for it). Raises `AdoError`."""
    from agentflow import ado_http

    reply = ado_http.request(conn, token, "GET", ["git", "repositories", remote.repo])
    guid = reply.get("id") if isinstance(reply, dict) else None
    project = reply.get("project") if isinstance(reply, dict) else None
    project_id = project.get("id") if isinstance(project, dict) else None
    return (guid if isinstance(guid, str) else None, project_id if isinstance(project_id, str) else None,
            list(ado_http.pages(conn, token, ["policy", "configurations"])))


def _scope_holds(scopes: object, guid: str | None, ref: str) -> bool:
    """Whether a configuration's scope covers `ref` on this repository: an exact (or unstated) match kind names the
    branch itself, `prefix` a leading part of it; the repository is this one or unstated."""
    if not isinstance(scopes, list):
        return False
    for scope in scopes:
        if not isinstance(scope, dict) or scope.get("repositoryId") not in (guid, None):
            continue
        name = scope.get("refName")
        if not isinstance(name, str):
            continue
        kind = scope.get("matchKind")
        kind = kind.lower() if isinstance(kind, str) else "exact"  # Azure writes `Exact` and `Prefix`
        if kind == "prefix":
            if ref.lower().startswith(name.lower()):
                return True
        elif kind == "exact" and name.lower() == ref.lower():
            return True
    return False


def _scope_touches(scopes: object, guid: str | None, prefix: str) -> bool:
    """Whether a configuration's scope covers some branch under `prefix` on this repository: `_scope_holds` for a
    scope above the prefix (a prefix scope that starts it), or a scope whose `refName` starts with `prefix` (an exact or
    prefix scope inside it), compared without case. Never raises."""
    if _scope_holds(scopes, guid, prefix):
        return True
    if not isinstance(scopes, list):
        return False
    for scope in scopes:
        if not isinstance(scope, dict) or scope.get("repositoryId") not in (guid, None):
            continue
        name = scope.get("refName")
        if isinstance(name, str) and name.lower().startswith(prefix.lower()):
            return True
    return False


_CLAIMS_BRANCH = "ado claims branch"
_CLAIMS_POLICY = "ado claims policy"
_BOARDS_NAME = "ado boards"
_GIT_NAMESPACE = "2e9eb7ed-3c0a-47d4-87c1-0ffdd275fd87"  # Azure's Git Repositories security namespace
_CREATE_BRANCH = 16  # its `CreateBranch` permission bit
_GUID = re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")
_UNREADABLE = ("auth", "policy", "refused")  # an `AdoError` kind that says the token may not read permissions
_NOT_CHECKED = "not checked: the token cannot read permissions"
_TYPES_MAX = 500  # work item types read from one reply


def _ado_claims_due(cfg: Config) -> bool:
    """The claim rows apply: the forge is Azure Repos and the work source is a `backlog` with `backlog.claims` on."""
    source = cfg.work_source
    return cfg.hosts.forge == "azure_repos" and source is not None and source.kind == "backlog" and bool(cfg.backlog.claims)


def _ado_claims_rows(conn: Connection, token: str, repo_name: str, guid: str | None, project_id: str | None,
                     configs: list[object], failure: BaseException | None) -> list[Check]:
    """`ado claims branch` and `ado claims policy`: whether a claim push to `refs/heads/agentflow/claims/` would be
    accepted. Reads only: one permission evaluation (sent as a POST) and the policy configurations already read.
    `failure` is the error of that shared read, if it failed."""
    return [_claims_branch_row(conn, token, repo_name, guid, project_id, failure),
            _claims_policy_row(guid, configs, failure)]


def _claims_branch_row(conn: Connection, token: str, repo_name: str, guid: str | None, project_id: str | None,
                       failure: BaseException | None) -> Check:
    from agentflow import ado_http

    unread = Check(_CLAIMS_BRANCH, "warn", _NOT_CHECKED,
                   f"check Create branch on {repo_name} in Azure DevOps, or set backlog.claims: false")
    if failure is not None:
        return unread if getattr(failure, "kind", "") in _UNREADABLE else _ado_refusal(_CLAIMS_BRANCH, failure)
    if guid is None or project_id is None or not _GUID.fullmatch(guid) or not _GUID.fullmatch(project_id):
        return unread
    body = {"alwaysAllowAdministrators": False,
            "evaluations": [{"securityNamespaceId": _GIT_NAMESPACE, "token": f"repoV2/{project_id}/{guid}",
                             "permissions": _CREATE_BRANCH}]}
    try:
        reply = ado_http.request(conn, token, "POST", ["security", "permissionevaluationbatch"], body=body, project=False)
    except ado_http.AdoError as exc:
        return unread if exc.kind in _UNREADABLE else _ado_refusal(_CLAIMS_BRANCH, exc)
    evaluations = reply.get("evaluations") if isinstance(reply, dict) else None
    first = evaluations[0] if isinstance(evaluations, list) and evaluations else None
    allowed = first.get("value") if isinstance(first, dict) else None
    if not isinstance(allowed, bool):
        return unread
    if allowed:
        return Check(_CLAIMS_BRANCH, "ok", f"this account can create branches in {repo_name}")
    return Check(_CLAIMS_BRANCH, "fail", f"claims will be refused: this account cannot create branches in {repo_name}",
                 f"ask a project administrator for Create branch on {repo_name}, or set backlog.claims: false")


def _claims_policy_row(guid: str | None, configs: list[object], failure: BaseException | None) -> Check:
    """Fails when an enabled branch policy's scope on this repository covers a claim branch (pure over `configs`)."""
    if failure is not None:
        return _ado_refusal(_CLAIMS_POLICY, failure)
    prefix = claims._PREFIX["branch"]
    for item in configs:
        settings = item.get("settings") if isinstance(item, dict) and item.get("isEnabled") is True else None
        if isinstance(settings, dict) and _scope_touches(settings.get("scope"), guid, prefix):
            return Check(_CLAIMS_POLICY, "fail", f"a branch policy covers {prefix}, so a claim push is refused",
                         f"exclude {prefix} from the policy's scope, or set backlog.claims: false")
    return Check(_CLAIMS_POLICY, "ok", f"no branch policy covers {prefix}")


def _type_names(reply: object) -> list[str] | None:
    """The `name` of each row of a work item types (or states) reply as safe text; None when it is not a list reply."""
    from agentflow import ci_evidence

    rows = reply.get("value") if isinstance(reply, dict) else None
    if not isinstance(rows, list):
        return None
    names = (ci_evidence._text(row.get("name")) if isinstance(row, dict) else None for row in rows[:_TYPES_MAX])
    return [name for name in names if name]


def _ado_boards_row(cfg: Config, conn: Connection, token: str, repo: Path) -> tuple[Check, list[str] | None]:
    """`ado boards`: the project exists, `azure_boards.types` and `state_on_start` match what it has and, with
    a `sync_tag` (the default `"*"` is one), the Backlog's own query is accepted (`$top` 1); with `sync_tag: ""` the row
    says the sync is off and asks nothing more. Reads only. A default `types` list fails only when the
    project has none of its names; a list the pack set fails at its first missing type. The second value is the type names
    read (None when that read failed or was never made)."""
    from agentflow import ado_http, boards_sync, ci_evidence

    policy = cfg.azure_boards
    project = integrations_run.boards_project(repo, cfg) or conn.project or ""
    conn = replace(conn, project=project or None)
    shown = ci_evidence._text(project) or ""
    if policy.sync_tag:
        try:
            boards_sync.wiql(policy, project, ())  # every value's grammar, before any request
        except ValueError as exc:
            return Check(_BOARDS_NAME, "fail", str(exc), "correct that azure_boards value"), None
    try:
        found = _type_names(ado_http.request(conn, token, "GET", ["wit", "workitemtypes"]))
        if found is None:
            raise ado_http.AdoError("refused")
    except ado_http.AdoError as exc:
        if exc.kind == "not_found":
            return Check(_BOARDS_NAME, "fail", f"project {shown} not found",
                         "check the connection's project (or azure_boards.project) and the token's Work Items scope"), None
        return _ado_refusal(_BOARDS_NAME, exc), None
    have = {boards_sync.fold(name) for name in found}
    wanted = [kind for kind in policy.types if isinstance(kind, str)]
    missing = [kind for kind in wanted if boards_sync.fold(kind) not in have]
    if missing and (tuple(policy.types) != AzureBoardsPolicy().types or len(missing) == len(wanted)):
        return Check(_BOARDS_NAME, "fail",
                     f"azure_boards.types names '{ci_evidence._text(missing[0])}', which project {shown} does not have",
                     f"set azure_boards.types to work item types project {shown} has"), found
    closed: list[str] = []
    epics = {boards_sync.fold(kind) for kind in policy.epic_types}
    if policy.state_on_start or policy.sync_tag:
        for kind in (k for k in wanted if boards_sync.fold(k) in have):
            try:
                reply = ado_http.request(conn, token, "GET", ["wit", "workitemtypes", kind, "states"])
            except ado_http.AdoError as exc:
                if exc.kind in ("not_found", "refused"):
                    continue  # a type whose states are not served is left out, as the Backlog's own read does
                return _ado_refusal(_BOARDS_NAME, exc), found
            rows = reply.get("value") if isinstance(reply, dict) else None
            states = [(ci_evidence._text(row.get("name")) or "", row.get("category")) for row in rows[:200]
                      if isinstance(row, dict)] if isinstance(rows, list) else []
            closed.extend(name for name, category in states if name and category in boards_sync.CLOSED_CATEGORIES)
            wanted_state = boards_sync.fold(policy.state_on_start)
            if (wanted_state and boards_sync.fold(kind) not in epics
                    and wanted_state not in {boards_sync.fold(name) for name, _ in states}):
                return Check(_BOARDS_NAME, "fail",
                             f"type '{ci_evidence._text(kind)}' has no state '{ci_evidence._text(policy.state_on_start)}' "
                             "(azure_boards.state_on_start)",
                             "set azure_boards.state_on_start to a state that type has, or clear it"), found
    detail = f"{len(found)} work item types read"
    if policy.sync_tag:
        try:
            query = boards_sync.wiql(policy, project, closed)
            ado_http.request(conn, token, "POST", ["wit", "wiql"], body={"query": query}, query={"$top": "1"})
        except ValueError as exc:
            return Check(_BOARDS_NAME, "fail", str(exc), "correct that azure_boards value"), found
        except ado_http.AdoError as exc:
            if exc.kind in ("refused", "not_found"):
                return Check(_BOARDS_NAME, "fail", f"the sync query was refused: {exc.kind}",
                             "check azure_boards.sync_tag, area_path, team and iteration"), found
            return _ado_refusal(_BOARDS_NAME, exc), found
        detail += "; the sync query runs"
    else:
        detail += '; the Backlog sync is off (azure_boards.sync_tag is "")'
    return Check(_BOARDS_NAME, "ok", detail), found


def _ado_finding_type_row(cfg: Config, names: list[str] | None, project: str = "") -> Check | None:
    """`ado finding type`: the project has the work item type `azure_boards.finding_type` names. Absent unless the
    tracker is Azure Boards with `autonomy.residual_findings: issue` and the types were read. Pure over the names."""
    from agentflow import boards_sync, ci_evidence

    if (cfg.hosts.tracker != "azure_boards" or names is None
            or cfg.autonomy.get("residual_findings") != "issue"):
        return None
    kind = cfg.azure_boards.finding_type
    shown_type = ci_evidence._text(kind) or ""
    if boards_sync.fold(kind) in {boards_sync.fold(name) for name in names}:
        return Check(_FINDING_TYPE_NAME, "ok", f"type '{shown_type}' exists")
    shown = ci_evidence._text(project) or "the project"
    return Check(_FINDING_TYPE_NAME, "warn", f"project {shown} has no work item type '{shown_type}'",
                 "findings would stop as finding_untracked: add the type or set azure_boards.finding_type")


def _ado_merge_row(cfg: Config, guid: str | None, configs: list[object]) -> Check | None:
    """`ado merge method`: whether the branch's merge-strategy policy lets a completion use `ci.merge_method`. Absent
    unless the forge is Azure Repos and `ci.auto_merge` lists a lane. Pure over the configurations reply."""
    from agentflow import auto_merge, azure_checks, ci_evidence

    if not _ado_merge_due(cfg):
        return None
    base, method = cfg.project.fork_from, auto_merge.method(cfg)
    ref = f"refs/heads/{base}"
    for item in configs:
        if not isinstance(item, dict) or item.get("isEnabled") is not True or item.get("isBlocking") is not True:
            continue
        kind, settings = item.get("type"), item.get("settings")
        type_id = kind.get("id") if isinstance(kind, dict) else None
        if not isinstance(type_id, str) or type_id.lower() != azure_checks.MERGE_STRATEGY_TYPE:
            continue
        if not isinstance(settings, dict) or not _scope_holds(settings.get("scope"), guid, ref):
            continue
        name = (ci_evidence._text(settings.get("displayName"))
                or ci_evidence._text(kind.get("displayName")) or "Require a merge strategy")
        allowed = azure_checks.allowed_methods(settings)
        if allowed is None:
            return Check(_MERGE_NAME, "warn", f"{name} on {base} could not be read",
                         "check the branch policy in Azure DevOps")
        if method in allowed:
            return Check(_MERGE_NAME, "ok", f"{name} allows {method}")
        return Check(_MERGE_NAME, "warn",
                     f"{name} on {base} allows only {', '.join(sorted(allowed)) or 'none'}, so completing with "
                     f"ci.merge_method {method} would be refused",
                     f"set ci.merge_method to one of them, or allow {method} in the branch policy")
    return Check(_MERGE_NAME, "ok", f"no merge strategy policy on {base}: every method is allowed")


def _ado_ci_row(cfg: Config, conn: Connection, token: str, guid: str | None, configs: list[object]) -> Check | None:
    """`ado ci checks`: whether the builds `verify.ci_checks` names can stand in for verify. Absent unless the forge is
    Azure Repos and `verify.evidence` is `ci` with checks named. It warns about a check that only classic pipelines
    match (a classic build carries no source commit) and about a pipeline file `verify.ci_paths` does not cover. Reads
    only (one build definition each, on top of the shared policy read); a failed read is a warning."""
    from agentflow import ado_http, azure_checks, ci_evidence

    if not _ado_ci_due(cfg):
        return None
    try:
        ref = f"refs/heads/{cfg.project.fork_from}"
        kept: list[tuple[str, int]] = []  # each kept build policy: its display name and build definition id
        for item in configs:
            if not isinstance(item, dict) or item.get("isEnabled") is not True:
                continue
            kind = item.get("type")
            settings = item.get("settings")
            if not isinstance(kind, dict) or kind.get("id") != azure_checks.BUILD_POLICY or not isinstance(settings, dict):
                continue
            scopes = settings.get("scope")
            if not isinstance(scopes, list) or not any(
                    isinstance(s, dict) and s.get("repositoryId") in (guid, None) and s.get("refName") == ref
                    for s in scopes):
                continue
            definition = settings.get("buildDefinitionId")
            if isinstance(definition, int) and not isinstance(definition, bool):
                kept.append((ci_evidence._text(settings.get("displayName")) or "", definition))
        found: list[tuple[str, int, str]] = []  # name, process type, pipeline file
        for display, definition in kept:
            body = ado_http.request(conn, token, "GET", ["build", "definitions", str(definition)])
            if not isinstance(body, dict):
                continue
            process = body.get("process")
            process = process if isinstance(process, dict) else {}
            kind_of = process.get("type")
            yaml_file = (ci_evidence._text(process.get("yamlFilename")) or "").lstrip("/")
            found.append((display or ci_evidence._text(body.get("name")) or "", kind_of if isinstance(kind_of, int) else 0,
                          yaml_file))
    except ado_http.AdoError as exc:
        return _ado_refusal(_CI_NAME, exc)
    patterns = ci_evidence.effective_ci_paths(cfg.verify.ci_paths, cfg.hosts.forge)
    classic: list[str] = []
    uncovered: list[str] = []
    for name in cfg.verify.ci_checks:
        mine = [entry for entry in found if entry[0] == name]
        if mine and all(entry[1] == _CLASSIC for entry in mine):
            classic.append(ci_evidence._text(name) or "")
        for _, kind_of, yaml_file in mine:
            if kind_of != _CLASSIC and yaml_file and not ci_evidence.ci_paths_changed([yaml_file], patterns):
                if yaml_file not in uncovered:
                    uncovered.append(yaml_file)
    problems = []
    if classic:
        problems.append(f"{', '.join(classic)} match only classic pipelines: a classic build carries no source commit, "
                        "so CI cannot stand in for verify with it")
    problems.extend(f"{file} is the pipeline of a build that verify.ci_checks names but verify.ci_paths does not cover "
                    "it, so a run could edit the pipeline that judges it: add it to verify.ci_paths" for file in uncovered)
    if problems:
        return Check(_CI_NAME, "warn", "; ".join(problems),
                     "name YAML pipelines in verify.ci_checks and list their files in verify.ci_paths")
    return Check(_CI_NAME, "ok", "the CI checks run from YAML pipelines that verify.ci_paths covers")


def _owed_checks(repo: Path) -> list[Check]:
    """One warning per write a run owed to a host that was off (`host_write_pending` with no `host_write_done`)."""
    try:
        owed = integrations_run.pending_writes(repo)
    except Exception:  # a view for the person, never a reason to stop the other checks
        return []
    rows: list[Check] = []
    for _, event in owed:
        what, target = str(event.get("what")), str(event.get("target"))[:_FIELD_MAX]
        host = _HOST_NAMES.get(str(event.get("host")), "the host")
        if what == "issue_label_remove":
            detail = f"issue #{target} is still labelled as taken"
        elif what == "claim_release":
            detail = f"the claim on {target} is still held"
        else:
            detail = f"{what[:_FIELD_MAX]} on {target} is still owed"
        rows.append(Check("owed write", "warn", detail, f"turn {host} on to release it"))
    return rows


def _remote_check(repo: Path) -> Check:
    code, output = run_bounded(["git", "remote", "get-url", "origin"], repo)
    if code == 0 and output:
        return Check("remote", "ok", f"origin is {output}")
    return Check("remote", "fail", _last_line(output) or "no remote named origin",
                 "add a remote named origin: `finish` pushes the run's branch there")


def _claims_check(cfg: Config, repo: Path) -> Check:
    """Claims on `origin`: one read-only `git ls-remote`, never a push. `ok` with how many there are."""
    pattern = claims.prefix(cfg) + "*"
    code, output = run_bounded(["git", "ls-remote", "--refs", "origin", pattern], repo)
    if code != 0:
        first = next((line.strip() for line in output.splitlines() if line.strip()), "")  # git's `fatal:` line leads
        detail = "timed out" if code is None and output == "timed out" else (first or f"exit {code}")
        return Check("claims", "fail", f"could not read the claims on origin: {detail}",
                     "check the network and that you may read origin, or set `backlog.claims: false`")
    count = sum(1 for line in output.splitlines() if "\t" in line)
    return Check("claims", "ok", f"{count} claim{'' if count == 1 else 's'} on origin")


def docker_check(repo: Path) -> Check:
    if not shutil.which("docker"):
        return Check("docker", "fail", "`docker` is not on PATH", "start Docker (install it first)")
    code, output = run_bounded(["docker", "info"], repo)
    if code == 0:
        return Check("docker", "ok", "the daemon answers")
    return _failed("docker", code, output, "start Docker")


def _state_dir_check(repo: Path) -> Check:
    try:
        directory = pack.state_dir(repo)
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / f".doctor-{os.getpid()}"
        probe.write_text("probe\n", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        return Check("state dir", "fail", str(exc), "make `paths.state_dir` (or its default) a directory you can write to")
    return Check("state dir", "ok", f"{directory} is writable")


def _user_file() -> str:
    try:
        return str(layers.user_config_path())
    except RuntimeError:  # no home directory
        return "the user config file"


def _workspace_check() -> Check | None:
    """The workspace the user's settings name, or None when they name none."""
    where = printable(_user_file())
    try:
        found = repo_set.from_user_config()
    except repo_set.NoWorkspace:
        return None
    except layers.LayerError as exc:
        return Check("workspace", "warn", printable(exc), f"fix workspace.* in {where}")
    not_set_up = [r.name for r in found.repos if r.state != "live"]
    if not found.skipped and not not_set_up:
        return Check("workspace", "ok", f"{len(found.repos)} repositories")
    parts = [f"{printable(s.entry)}: {printable(s.reason)}" for s in found.skipped]
    parts += [f"{printable(name)}: not set up" for name in not_set_up]
    return Check("workspace", "warn", f"{len(found.repos)} repositories; " + "; ".join(parts),
                 f"edit workspace.* in {where}, or run agentflow init in a repository that is not set up")


MAX_LISTED_NAMES = 12


def _environment_check(cfg: Config) -> Check:
    """The inherited variables a run does not pass on, by name and reason; never a value."""
    rows = run_env.dropped(cfg)
    if not rows:
        return Check("inherited environment", "ok", "nothing is dropped from the environment a run inherits")
    by_reason: dict[str, list[str]] = {}
    for name, reason in rows:
        by_reason.setdefault(reason, []).append(name[:64])
    remaining = MAX_LISTED_NAMES
    parts: list[str] = []
    for reason, names in by_reason.items():
        shown = names[:remaining]
        remaining -= len(shown)
        extra = len(names) - len(shown)
        text = ", ".join(shown) + (f"{' and ' if shown else ''}{extra} more" if extra else "")
        parts.append(f"{text} ({reason})")
    return Check("inherited environment", "warn", f"{len(rows)} dropped: " + "; ".join(parts),
                 "they are dropped from runs; to keep one, set it in `defaults.env`")


def _keepawake_check() -> Check:
    """Whether a run can keep the machine awake (`keepawake`): a missing inhibitor is a warning, never a failure."""
    tool = keepawake.describe()
    if tool:
        return Check("keep awake", "ok", keepawake.describe_policy())
    return Check("keep awake", "warn", "no `caffeinate` or `systemd-inhibit`: the machine may sleep in the middle of a run",
                 "keep the machine awake yourself during long runs")


def gate_path(cfg: Config) -> str:
    """The PATH a gate's programs are looked up on: `defaults.env.PATH`, else this process's."""
    return cfg.defaults.env.get("PATH") or os.environ.get("PATH", os.defpath)


def found(program: str, path: str) -> bool:
    """True when `program` is on `path`: a bare name found there, or an absolute path that exists. A relative path
    (`./gradlew`) is never found: it may be created by setup."""
    return bool(shutil.which(program, path=path)) and (os.path.isabs(program) or "/" not in program)


def missing_programs(cfg: Config, checks: list[Check]) -> set[str]:
    """The programs behind the failed `gate:<name>` checks in `checks` that are not on the gates' PATH, and `docker`
    when the `docker` check failed (its daemon doesn't answer, so a gate running it can't run)."""
    path = gate_path(cfg)
    missing: set[str] = {"docker"} if any(c.name == "docker" and c.status == "fail" for c in checks) else set()
    for check in checks:
        name = check.name.removeprefix("gate:")
        if check.status != "fail" or name == check.name or name not in cfg.gates:
            continue
        try:
            programs = gate_programs(cfg.gates[name].run)
        except ValueError:
            continue
        missing.update(p for p in programs if not found(p, path))
    return missing


def load_checked(path: Path) -> tuple[Config, list[Check]]:
    """The config at `path`, layered. A broken user file is a failed `user config` check, and the config is loaded
    without it; any other `ConfigError` is raised."""
    try:
        return load_config(path), []
    except ConfigError as exc:
        user_file = str(layers.user_config_path())
        if user_file not in str(exc):
            raise
        check = Check("user config", "fail", str(exc), f"fix or delete {user_file} (`agentflow validate` shows the same error)")
        return load_config(path, user=False), [check]


def _gate_names(cfg: Config) -> list[str]:
    names: list[str] = []
    for members in cfg.gate_sets.values():
        for member in members:
            if member in cfg.gates and member not in names:
                names.append(member)
    return names


def _program_check(label: str, command: str, path: str, has_setup: bool, *, soft: bool = False) -> tuple[Check, list[str]]:
    """The check for one command's programs and the programs. `soft` makes a missing program a warning, never a
    failure (the vuln probe, which no gate set runs)."""
    try:
        programs = gate_programs(command)
    except ValueError as exc:
        return Check(label, "warn", f"cannot read the command: {exc}"), []
    problems: list[Check] = []
    for program in programs:
        if found(program, path):
            continue
        if "/" in program and not os.path.isabs(program):
            problems.append(Check(label, "warn", f"`{program}` is relative: it may be created by setup"))
        elif has_setup:
            problems.append(Check(label, "warn", f"`{program}` is not on PATH: it may be installed by `gate_sets.setup`"))
        else:
            problems.append(Check(label, "warn" if soft else "fail", f"`{program}` is not on PATH", f"install `{program}`"))
    if not problems:
        return Check(label, "ok", ", ".join(f"`{p}`" for p in programs) + " found" if programs else "no program to find"), programs
    worst = next((p for p in problems if p.status == "fail"), problems[0])
    return Check(label, worst.status, "; ".join(p.detail for p in problems), worst.fix), programs


def _gate_time_checks(cfg: Config, repo: Path, names: list[str]) -> list[Check]:
    """A `gate_time:<name>` warning for each gate whose median passing duration is above 70 % of its timeout (from
    this repository's runs; a gate with fewer than three passing runs, or unreadable runs, gives none)."""
    try:
        slow = metrics.slow_gates_of(cfg, runs_root(repo), names)
    except OSError:
        return []
    return [Check(f"gate_time:{row['gate']}", "warn", metrics.slow_gate_text(row),
                  f"set `gates.{row['gate']}.timeout_min` higher") for row in slow]


def _gate_checks(cfg: Config) -> tuple[list[Check], bool]:
    """The `gate:<name>` checks (then `probe:<name>` for the vuln probe, when no gate set holds it), and whether any
    gate runs `docker`."""
    path = gate_path(cfg)
    has_setup = bool(cfg.gate_sets.get("setup"))
    checks: list[Check] = []
    uses_docker = False
    names = _gate_names(cfg)
    for name in names:
        check, programs = _program_check(f"gate:{name}", cfg.gates[name].run, path, has_setup)
        uses_docker = uses_docker or "docker" in programs
        checks.append(check)
    probe = cfg.vuln.probe
    if probe and probe in cfg.gates and probe not in names:
        checks.append(_program_check(f"probe:{probe}", cfg.gates[probe].run, path, has_setup, soft=True)[0])
    return checks, uses_docker


def run_checks(cfg: Config, repo: Path) -> list[Check]:
    """Every check, in order: the integrations (the forge and tracker this repository uses, or why it is parked), the agents, the user's Claude settings a run skips, then, when GitHub is on and the repository uses it, `gh`, its issue fields (with `issues.sync_label`), Dependabot alerts (when the pack can run the vuln lane), the dependency review API (with `vuln.dependency_review`) and the merge method (with `ci.auto_merge`); the Azure DevOps rows (when it is on and the repository uses it); one warning per write owed to a host that was off; the remote, the claims on it (a `backlog` pack with `backlog.claims`), Docker (when a gate runs it), the state dir, the workspace (when the user's settings name one), the Windows platform rows (on `win32`), keeping the
    machine awake, the inherited environment, the knowledge graph (with `graph.enabled`), the gates and the vuln probe."""
    gate_checks, uses_docker = _gate_checks(cfg)
    checks = [_integrations_check(cfg, repo), *_agent_checks(cfg, repo)]
    if (settings := _user_settings_check(cfg)) is not None:
        checks.append(settings)
    on = _switches(cfg)
    if on.github and "github" in integrations.needs(cfg.hosts):
        checks.append(_gh_check(repo))
        if cfg.issues.sync_label and shutil.which("gh"):
            checks.append(_gh_fields_check(repo))
        if "vuln" in cfg.lanes and cfg.vuln.source == "dependabot" and cfg.vuln.probe and shutil.which("gh"):
            checks.append(_dependabot_check(repo))
        if cfg.vuln.dependency_review and "vuln" in cfg.lanes and shutil.which("gh"):
            checks.append(_dependency_review_check(repo, cfg.project.fork_from))
        if cfg.ci.get("auto_merge") and shutil.which("gh"):
            checks.append(_merge_method_check(repo, str(cfg.ci.get("merge_method") or "squash")))
    if on.azure_devops:
        checks.extend(_ado_checks(cfg, repo))
    if "github_enterprise" in integrations.needs(cfg.hosts):
        checks.extend(_ghe_checks(cfg, repo, on))
    checks.extend(_owed_checks(repo))
    checks.append(_remote_check(repo))
    github_git = _github_git_auth_row(repo)
    if github_git is not None:
        checks.append(github_git)
    if claims.enabled(cfg, repo):
        checks.append(_claims_check(cfg, repo))
    if uses_docker:
        checks.append(docker_check(repo))
    checks.append(_state_dir_check(repo))
    if (workspace := _workspace_check()) is not None:
        checks.append(workspace)
    checks.extend([*(Check(*row) for row in platform_report.rows()), _keepawake_check()])
    checks.append(_environment_check(cfg))
    if cfg.graph.enabled:
        checks.extend(_graph_checks(repo))
    return [*checks, *gate_checks, *_gate_time_checks(cfg, repo, _gate_names(cfg))]


def _graph_checks(repo: Path) -> list[Check]:
    """The knowledge graph's checks (`graph.enabled`): this SQLite has FTS5, and the index exists and parses what it
    holds (`graph_report.fully_read`: a language no grammar exists for, read coarse, is not a warning). It runs no
    command: FTS5 is probed in this process and the index is opened read-only (nothing is created)."""
    import sqlite3

    from agentflow import graph_report, graph_store

    if not graph_store.fts5_available():
        return [Check("graph search", "fail", "this Python's SQLite has no FTS5",
                      "use a Python whose SQLite has FTS5")]
    checks = [Check("graph search", "ok", "FTS5 is available")]
    no_index = Check("graph index", "warn", "no index yet", "agentflow graph build")
    try:
        conn = graph_store.open_read(graph_store.path_for(pack.state_dir(repo)), checkout=pack.checkout_root(repo))
        try:
            meta = graph_store.meta(conn)
            languages = graph_report.language_states(graph_store.files(conn).values(), graph_report.offered(meta))
        finally:
            conn.close()
    except (graph_store.Unusable, sqlite3.Error, TypeError, ValueError, OverflowError):  # an untrusted store
        return [*checks, no_index]
    if not meta.get("commit"):
        return [*checks, no_index]
    shown = graph_report.languages_line(languages).removeprefix("languages: ")
    detail = f"{graph_report.sha12(meta['commit'])}, {shown.replace(' · ', ', ')}"
    if graph_report.fully_read(languages):  # a language no grammar exists for is read coarse, and that is not a warning
        return [*checks, Check("graph index", "ok", detail)]
    return [*checks, Check("graph index", "warn", detail, "agentflow graph build")]


def printable(text: object) -> str:
    """`text` safe to print on a terminal: a newline or a control character (an escape sequence a repository or a
    tool's output may hold) is written as its backslash escape."""
    return "".join(ch if ch.isprintable() else ch.encode("unicode_escape").decode("ascii") for ch in str(text))


def render(checks: list[Check]) -> str:
    """One line per check (and an indented fix under a warning or failure), then a summary line. Every text is
    `printable`: a check's detail can quote the repository or a tool's output."""
    names = [printable(c.name) for c in checks]
    width = max((len(n) for n in names), default=0)
    lines: list[str] = []
    for check, name in zip(checks, names):
        lines.append(f"{check.status:<4}  {name:<{width}}  {printable(check.detail)}")
        if check.fix and check.status != "ok":
            lines.append(f"      {'':<{width}}  fix: {printable(check.fix)}")
    failed = sum(c.status == "fail" for c in checks)
    warned = sum(c.status == "warn" for c in checks)
    lines.append(f"{len(checks)} checks: {len(checks) - failed - warned} ok, {warned} warning{'s' if warned != 1 else ''}, "
                 f"{failed} failed")
    return "\n".join(lines)
