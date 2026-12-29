"""The doctor's GitLab rows (issue-279, C10), then `gitlab git auth` (issue-280, C7): whether git, given the header
the runner would give it, can read `origin`; then `gitlab merge settings` (issue-282, C7), only when `ci.auto_merge`
lists a lane: whether the project's settings fit `ci.merge_method`; and last `gitlab ci config` (issue-281, C11):
whether a change to the project's CI file is one `verify.ci_paths` sees. `doctor.run_checks` imports this module only
for a repository whose pair needs a GitLab switch.

The public row functions and `connect_git_row` also check a connection that is not saved yet (issue-284)."""

from __future__ import annotations

import os
import re
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from agentflow import (
    auto_merge,
    forge,
    git_auth,
    git_network,
    gitops,
    integrations,
    integrations_run,
    layers,
    token_store,
    untrusted,
)
from agentflow.ci_evidence import ci_paths_changed, effective_ci_paths
from agentflow.claims import one_line
from agentflow.config import Config
from agentflow.doctor import Check, _last_line, run_bounded
from agentflow.doctor_integrations import SETTINGS_FIX

if TYPE_CHECKING:
    from agentflow.gitlab_http import GitLabError
    from agentflow.integrations_gitlab import GitLabConnection

EXPIRY_WARN_DAYS = 7
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_SELF = ["personal_access_tokens", "self"]
DEVELOPER = 30
OLDEST_VERSION = (15, 6)
CI_FILE = ".gitlab-ci.yml"  # what GitLab reads when the project names no other file
_CI_PATH_SHOWN = 200
_OLDEST = ".".join(map(str, OLDEST_VERSION))
_VERSION = re.compile(r"([0-9]{1,4})\.([0-9]{1,4})(?:\.[0-9]{1,4})?(?:-[A-Za-z0-9.]{1,32})?")
GITLAB_GIT_FIX = ("check `token` and `git_auth` of {kind}.connections[{index}] in your user config, "
                  "and that git can reach {hostname}")
GIT_CA_FIX = "; for the certificate, point git's http.sslCAInfo at a file that holds the public CAs and your company's CA"
GIT_CA_FIX_WINDOWS = ("; for the certificate, set git's http.sslBackend to schannel, "
                      "or point http.sslCAInfo at your company's CA")


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _expiry(value: object) -> date | None:
    """GitLab's `expires_at`, or None for anything that is not a date: no other text of it is ever shown."""
    if not isinstance(value, str) or _DATE.fullmatch(value) is None:
        return None
    try:
        return untrusted.iso_date(value, 10)
    except ValueError:
        return None


def _tls_fix() -> str:
    platform = token_store.platform_name()
    if platform == "win32":
        return "Add your company's CA to the Windows certificate store."
    fix = "Set SSL_CERT_FILE to a file that holds the public CAs and your company's CA."
    return fix + (" A CA in Keychain isn't seen." if platform == "darwin" else "")


def _error_fix(kind: str, conn: GitLabConnection) -> str:
    who = f"{conn.hostname}/{conn.path}"
    if kind == "tls":
        return _tls_fix()
    fixes = {
        "auth": f"replace the token of {who} with one that {conn.hostname} accepts",
        "scope": f"give the token of {who} the `api` scope",
        "forbidden": f"check the role of the token of {who} in GitLab",
        "not_found": f"check the repository's `origin` and that the token of {who} can see it",
        "network": f"check that {conn.hostname} can be reached from this machine, and the proxy settings",
        "moved": "update the repository's `origin`",
        "refused": f"check that {conn.hostname} is a GitLab server",
    }
    return fixes.get(kind, "run `agentflow doctor` again later")


def _problem_row(name: str, error: GitLabError, conn: GitLabConnection, warn: frozenset[str]) -> Check:
    """The row of a failed call: a warning for a kind in `warn`, else a failure. A refused token leaves the cache."""
    if error.kind == "auth":
        from agentflow import gitlab_auth

        gitlab_auth.drop_cached(conn)
    return Check(name, "warn" if error.kind in warn else "fail", error.message, _error_fix(error.kind, conn))


def valid_row(conn: GitLabConnection, token: str) -> tuple[Check, dict | None, str | None]:
    """The `gitlab token valid` row, the token's description and the error's kind, so later rows ask nothing twice."""
    from agentflow import gitlab_http

    name = "gitlab token valid"
    try:
        reply = gitlab_http.get(conn, token, _SELF)
        if not isinstance(reply, dict):
            raise gitlab_http.GitLabError("refused")
    except gitlab_http.GitLabError as exc:
        if exc.kind == "scope":  # GitLab only names a missing scope for a token it accepts
            return Check(name, "ok", "the token is accepted"), None, exc.kind
        if exc.kind == "not_found":
            row = Check(name, "warn", "this GitLab server can't describe a token",
                        "nothing to change unless another `gitlab` row fails")
            return row, None, exc.kind
        return _problem_row(name, exc, conn, frozenset({"throttled", "server"})), None, exc.kind
    if reply.get("revoked") is True or reply.get("active") is False:
        state = "revoked" if reply.get("revoked") is True else "not active"
        return Check(name, "fail", f"the token is {state}", _error_fix("auth", conn)), reply, None
    expires = _expiry(reply.get("expires_at"))
    if expires is None:
        return Check(name, "ok", "the token is accepted"), reply, None
    detail = f"the token is accepted; it expires on {expires.isoformat()}"
    if (expires - _today()).days > EXPIRY_WARN_DAYS:
        return Check(name, "ok", detail), reply, None
    return Check(name, "warn", detail, f"replace the token of {conn.hostname}/{conn.path} before it expires"), reply, None


def scopes_row(conn: GitLabConnection, description: dict | None, kind: str | None) -> Check:
    name = "gitlab scopes"
    fix = f"give the token of {conn.hostname}/{conn.path} the `api` scope"
    if kind == "scope":
        return Check(name, "fail", "the token is missing the `api` scope", fix)
    scopes = None if description is None else description.get("scopes")
    if not isinstance(scopes, list):
        return Check(name, "warn", "couldn't read the token's scopes", fix)
    if "api" in scopes:
        return Check(name, "ok", "`api`")
    return Check(name, "fail", "the token is missing the `api` scope", fix)


def _level(access: object) -> int | None:
    """The `access_level` of one reply object, when it is an integer."""
    level = access.get("access_level") if isinstance(access, dict) else None
    return level if type(level) is int else None


def _disabled(project: dict, feature: str) -> bool:
    """The newer `<feature>_access_level` decides; a server that doesn't send it is read by `<feature>_enabled`."""
    newer = f"{feature}_access_level"
    if newer in project:
        return project[newer] == "disabled"
    return project.get(f"{feature}_enabled") is False


def project_row(conn: GitLabConnection, token: str, path: str, description: dict | None) -> Check:
    """Is the project visible, are merge requests and issues enabled, and is the role high enough, in that order."""
    from agentflow import gitlab_http

    name = "gitlab project"
    try:
        project = gitlab_http.get(conn, token, ["projects", path])
        if not isinstance(project, dict):
            raise gitlab_http.GitLabError("refused")
    except gitlab_http.GitLabError as exc:
        return _problem_row(name, exc, conn, frozenset({"throttled", "server"}))
    for feature, label in (("merge_requests", "merge requests"), ("issues", "issues")):
        if _disabled(project, feature):
            return Check(name, "fail", f"{label} are disabled", f"enable {label} in the project's settings")
    ok = Check(name, "ok", "the project is visible; the role is Developer or higher")
    low = Check(name, "fail", "the role is lower than Developer", "give the token the Developer role in the project")
    unread = Check(name, "warn", "couldn't read the role", "check that the token has the Developer role in the project")
    permissions = project.get("permissions")
    if isinstance(permissions, dict):
        levels = (_level(permissions.get(key)) for key in ("project_access", "group_access"))
        if any(level is not None and level >= DEVELOPER for level in levels):
            return ok
    user = None if description is None else description.get("user_id")
    if type(user) is not int or user <= 0:
        return unread
    try:
        member = gitlab_http.get(conn, token, ["projects", path, "members", "all", str(user)])
    except gitlab_http.GitLabError as exc:
        if exc.kind == "not_found":
            return Check(name, "fail", "the token's user is not a member of the project", low.fix)
        return _problem_row(name, exc, conn, frozenset(gitlab_http.KINDS))
    level = _level(member)
    if level is None:
        return unread
    return ok if level >= DEVELOPER else low


def version_row(conn: GitLabConnection, token: str) -> Check:
    from agentflow import gitlab_http

    name = "gitlab version"
    try:
        reply = gitlab_http.get(conn, token, ["version"])
    except gitlab_http.GitLabError as exc:
        return _problem_row(name, exc, conn, frozenset(gitlab_http.KINDS))
    version = reply.get("version") if isinstance(reply, dict) else None
    found = _VERSION.fullmatch(version) if isinstance(version, str) else None
    if found is None:
        return Check(name, "warn", "couldn't read the version", f"check that GitLab is {_OLDEST} or newer")
    if (int(found.group(1)), int(found.group(2))) < OLDEST_VERSION:
        return Check(name, "warn", f"{version} is older than {_OLDEST}", f"upgrade GitLab to {_OLDEST} or newer")
    return Check(name, "ok", version)


def path_row(conn: GitLabConnection, token: str, path: str, description: dict | None) -> Check:
    """`gitlab project` with no local repository: `path` is asked for as a project, and if there is none as a group
    that holds a project where the token is at least Developer. The detail starts with `path`."""
    row = project_row(conn, token, path, description)
    if error_kind(row) == "not_found":
        row = _group_row(conn, token, path)
    return replace(row, detail=f"{path}: {row.detail}")


def _group_row(conn: GitLabConnection, token: str, path: str) -> Check:
    """Has the group `path`, or a subgroup of it, a project where the token is at least Developer? One is enough."""
    from agentflow import gitlab_http

    name = "gitlab project"
    none = Check(name, "fail", "no project here where the token is at least Developer",
                 f"give the address of a project under `{path}`")
    query = {"include_subgroups": "true", "min_access_level": str(DEVELOPER)}
    try:
        found = gitlab_http.get(conn, token, ["groups", path, "projects"], query=query)
        if not isinstance(found, list):
            raise gitlab_http.GitLabError("refused")
    except gitlab_http.GitLabError as exc:
        if exc.kind == "not_found":
            return none
        return _problem_row(name, exc, conn, frozenset({"throttled", "server"}))
    return Check(name, "ok", "a project here gives the token the Developer role or higher") if found else none


def error_kind(row: Check) -> str | None:
    """The `gitlab_http.KINDS` member whose fixed text `row.detail` holds, at its start or after a project's path was
    put in front; None for any other row."""
    from agentflow import gitlab_http

    after = row.detail.partition(": ")[2]
    return next((kind for kind, text in gitlab_http.MESSAGES.items()
                 if row.detail.startswith(text) or after.startswith(text)), None)


def _project_path(repo: Path) -> str:
    """`<owner>/<name>` of `origin`, which `gitlab_connection_for` has already read as a GitLab remote."""
    remote = forge.Remote.parse(
        integrations_run._origin_url(repo), integrations_run.enterprise_hosts(), integrations_run.gitlab_hosts())
    return "" if remote is None else f"{remote.owner}/{remote.name}"


def _git_source(repo: Path) -> str:
    """What the ok row names: the token's source, `credential manager`, or `ssh` when no header applies."""
    source = git_auth.gitlab_source(repo)
    if source is None:
        return "ssh"
    return "credential manager" if source == "credential_manager" else source


def _git_fix(conn: GitLabConnection) -> str:
    return GITLAB_GIT_FIX.format(kind=conn.kind, index=conn.index, hostname=conn.hostname)


def _ls_remote(repo: Path, env: dict[str, str]) -> tuple[int | None, str]:
    """`git ls-remote origin HEAD` for `repo` with `env`, bounded; the output has the token `env` carries removed."""
    code, output = run_bounded(["git", *git_network.network_args(repo, env), "ls-remote", "origin", "HEAD"], repo, env)
    return code, git_auth.redact(output, env)


def _git_failed(conn: GitLabConnection, code: int | None, redacted: str, line: str | None = None) -> Check:
    """The failed `gitlab git auth` row of git's redacted output: `line`, else its last line, and the fix, with the
    certificate's part when the output names one."""
    fix = _git_fix(conn)
    if "certificate" in redacted.lower() or "sec_e_" in redacted.lower():
        fix += GIT_CA_FIX_WINDOWS if token_store.platform_name() == "win32" else GIT_CA_FIX
    detail = line or f"git could not read origin: {_last_line(redacted) or f'exit {code}'}"
    return Check("gitlab git auth", "fail", detail, fix)


def connect_git_row(repo: Path, conn: GitLabConnection, token: str) -> Check:
    """`gitlab git auth` for a connection that is not saved yet: as `gitlab_git_row`, with `token` as the header when
    the connection's `git_auth` is `token` and no header otherwise. It reads no user file."""
    name = "gitlab git auth"
    try:
        header = git_auth.gitlab_header(conn.hostname, token) if conn.git_auth == "token" else {}
    except gitops.GitError as exc:
        return Check(name, "fail", str(exc), _git_fix(conn))
    code, redacted = _ls_remote(repo, {**os.environ, "GIT_TERMINAL_PROMPT": "0", **header})
    if code == 0:
        return Check(name, "ok", "git reads origin")
    return _git_failed(conn, code, redacted)


def gitlab_git_row(repo: Path, conn: GitLabConnection) -> Check:
    """`gitlab git auth`: `git ls-remote origin HEAD` with prompts off, given the header the runner would give it
    (`gitops._origin_env`). It only reads, and the output is redacted before any of it is shown."""
    from agentflow import gitlab_auth

    name = "gitlab git auth"
    try:
        env = gitops._origin_env(repo, {**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    except gitops.GitError as exc:
        cause = exc.__cause__
        if isinstance(cause, gitlab_auth.GitLabAuthError):
            return Check(name, "fail", str(cause), cause.fix)
        return Check(name, "fail", str(exc), _git_fix(conn))
    code, redacted = _ls_remote(repo, env)
    if code == 0:
        return Check(name, "ok", f"git reads origin ({_git_source(repo)})")
    explained = git_auth.explain(redacted, env)
    # a refused token: the line in front says it all
    return _git_failed(conn, code, redacted, explained.splitlines()[0] if explained != redacted else None)


def gitlab_merge_row(cfg: Config, conn: GitLabConnection, token: str, project: str) -> Check:
    """`gitlab merge settings`: can the runner merge this project's merge requests with `ci.merge_method`? It reads the
    project, writes nothing and never fails. It can't see whether the token may merge into the target."""
    from agentflow import gitlab_http, gitlab_merge  # both load gitlab_text: never while GitLab is off

    name = "gitlab merge settings"
    method = auto_merge.method(cfg)
    try:
        reply = gitlab_http.get(conn, token, ["projects", project])
    except gitlab_http.GitLabError as exc:
        return _problem_row(name, exc, conn, frozenset(gitlab_http.KINDS))
    misfit = gitlab_merge.settings_misfit(reply, method)
    if misfit is not None:
        if misfit.reason == "unknown":
            return Check(name, "warn", "couldn't read the merge settings", "check the merge settings in the project")
        if misfit.reason == "merge_train":  # no `ci.merge_method` goes with a merge train
            fix = ("turn off merge trains (`merge_trains_enabled`) in the project's settings; "
                   "no `ci.merge_method` works with them")
        else:
            fix = "change the project's `merge_method` or `squash_option` setting, or `ci.merge_method`"
        return Check(name, "warn", misfit.detail, fix)
    if method != "squash" and reply["squash_option"] == "default_on":  # D32: each would be left for a person
        return Check(name, "warn",
                     f"new merge requests are set to squash (`squash_option: default_on`), so with "
                     f"`ci.merge_method: {method}` they are left for a person",
                     "set the project's `squash_option` to `default_off` or `never`, or set `ci.merge_method: squash`")
    return Check(name, "ok", f"the project's settings fit `ci.merge_method: {method}`")


def gitlab_ci_row(cfg: Config, conn: GitLabConnection, token: str, project: str) -> Check:
    """`gitlab ci config`: is the file that defines the project's pipelines covered by the effective `verify.ci_paths`?
    It never fails. The path is the project's own text, so it is shown only as one short line."""
    from agentflow import gitlab_http

    name = "gitlab ci config"
    unread = Check(name, "warn", "couldn't read the CI file setting",
                   "check that the project's CI/CD configuration file is covered by `verify.ci_paths`")
    try:
        reply = gitlab_http.get(conn, token, ["projects", project])
    except gitlab_http.GitLabError as exc:
        return _problem_row(name, exc, conn, frozenset(gitlab_http.KINDS))
    if not isinstance(reply, dict) or "ci_config_path" not in reply:
        return unread
    path = reply["ci_config_path"]
    if path is None or path == "":
        return Check(name, "ok", f"`{CI_FILE}` is covered by `verify.ci_paths`")
    if not isinstance(path, str):
        return unread
    shown = f"`{one_line(path, _CI_PATH_SHOWN)}`"
    if "@" in path or path.startswith(("http://", "https://")):
        return Check(name, "ok", f"{shown} is outside this repository")
    patterns = effective_ci_paths(cfg.verify.ci_paths, cfg.hosts.forge)
    # a `..` can leave the directory a pattern names (GitLab itself refuses one)
    if ".." not in path.split("/") and ci_paths_changed([path], patterns):
        return Check(name, "ok", f"{shown} is covered by `verify.ci_paths`")
    return Check(name, "warn", f"{shown} is not covered by `verify.ci_paths`", "add it to `verify.ci_paths`")


def gitlab_checks(cfg: Config, repo: Path, on: integrations.Switches) -> list[Check]:
    """The `gitlab` rows. A row that cannot go on ends the list."""
    name = "gitlab connection"
    host = cfg.hosts.forge  # a GitLab forge goes only with its own tracker, so it names the pair's switch
    if not getattr(on, host):
        line = integrations.PARKED_LINE[host]
        return [Check(name, "fail", line, SETTINGS_FIX)]
    try:
        conn = integrations_run.gitlab_connection_for(repo, cfg)
    except layers.LayerError as exc:
        return [Check(name, "fail", f"could not read the user file: {exc}", "repair the user file")]
    if conn is None:
        line = integrations.NO_GITLAB_CONNECTION_LINE[host]
        return [Check(name, "fail", line, SETTINGS_FIX)]
    rows = [Check(name, "ok", f"{conn.hostname}/{conn.path} ({host}.connections[{conn.index}])")]
    from agentflow import gitlab_auth

    try:
        token = gitlab_auth.token(conn)
    except gitlab_auth.GitLabAuthError as exc:
        return [*rows, Check("gitlab token", "fail", str(exc), exc.fix)]
    rows.append(Check("gitlab token", "ok", gitlab_auth.source_label(conn.token)))
    row, description, kind = valid_row(conn, token)
    rows.append(row)
    if row.status == "fail":
        return rows
    project = _project_path(repo)
    rows += [scopes_row(conn, description, kind), project_row(conn, token, project, description),
             version_row(conn, token), gitlab_git_row(repo, conn)]
    if cfg.ci.get("auto_merge"):
        rows.append(gitlab_merge_row(cfg, conn, token, project))
    return [*rows, gitlab_ci_row(cfg, conn, token, project)]
