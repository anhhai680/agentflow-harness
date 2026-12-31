"""The GitHub forge: every pull-request and CI call the engine makes through `gh`.

This is the actor behind `agentflow.forge`: it runs `gh`, and `forge.for_repo` hands out its one `GitHubForge`. The
functions are moved here unchanged from `gitops`; `GitHubForge`'s methods are thin calls of them, looked up by name
when they run, so a test that patches a function in this module reaches the forge too. It imports nothing from
`gitops`, which re-exports these names for code outside this repository.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agentflow import integrations_run
from agentflow.auto_merge import MERGE_METHODS
from agentflow.forge import (
    GITHUB_ENTERPRISE,
    Check,
    CommitChecks,
    HostError,
    ManualJob,
    MergeState,
    Policy,
    PrRef,
    Remote,
    Requeue,
)

if TYPE_CHECKING:
    from agentflow.config import Config
    from agentflow.integrations import GheConnection

JOB_LINK = re.compile(r"/actions/runs/(\d+)/job/(\d+)")
PR_URL = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")  # the dashboard's PR link
PR_NUMBER = re.compile(r"/pull/(\d{1,9})\Z")
PR_URL_ANY_HOST = re.compile(r"^https://[A-Za-z0-9.-]+/[A-Za-z0-9_./-]+/pull/\d+$")  # the graph's pr node url
NOT_ON_GITHUB = "That call is for Azure Repos only, so agentflow does not make it on GitHub."
GHE_ORIGIN_LINE = "This GitHub Enterprise call is for {host}, but the repository's origin is not on that host; nothing was sent."


class GhError(HostError):
    """`gh` is missing, exited non-zero, timed out or printed something that is not JSON."""


@dataclass(frozen=True)
class GhHost:
    """Which host a `gh` call is for. `GITHUB_COM` (no hostname) runs `gh` as it always has; an Enterprise host carries
    its hostname and `token_env`, which builds the call's environment when a call is made and never earlier."""

    hostname: str | None
    token_env: Callable[[], dict[str, str]] | None


GITHUB_COM = GhHost(None, None)


def enterprise_host(connection: GheConnection) -> GhHost:
    """The host of one GitHub Enterprise connection. No token is read until a call runs `token_env`."""

    def token_env() -> dict[str, str]:
        from agentflow import ghe_auth

        return ghe_auth.gh_env(connection, ghe_auth.token(connection), os.environ)

    return GhHost(connection.hostname, token_env)


def _call_env(host: GhHost, cwd: Path | None) -> dict[str, str] | None:
    """The environment of one `gh` call: None (inherit) for github.com. For Enterprise, in this order: the repository's
    origin must be on the host (else nothing is sent and no token is read), then the host's token environment, then
    `GH_REPO` pins the call to the origin's `<host>/<owner>/<name>` so `gh` never picks another repository."""
    if host.hostname is None or host.token_env is None:
        return None
    if cwd is None:
        raise GhError(GHE_ORIGIN_LINE.format(host=host.hostname))
    remote = Remote.parse(integrations_run._origin_url(Path(cwd)), frozenset({host.hostname}))
    if remote is None or remote.host != GITHUB_ENTERPRISE or remote.hostname != host.hostname:
        raise GhError(GHE_ORIGIN_LINE.format(host=host.hostname))
    from agentflow import ghe_auth

    try:
        env = host.token_env()
    except ghe_auth.GhEnterpriseAuthError as exc:
        raise GhError(f"{exc} {exc.fix}") from exc
    env["GH_REPO"] = f"{host.hostname}/{remote.owner}/{remote.name}"
    return env


def gh_json(args: list[str], cwd: Path | None = None, *, host: GhHost = GITHUB_COM) -> Any:
    """Run `gh <args>` and return its parsed JSON output."""
    env = _call_env(host, cwd)
    try:
        proc = subprocess.run(
            ["gh", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", timeout=60,
            stdin=subprocess.DEVNULL, env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GhError(f"gh could not run: {exc}") from exc
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or f"gh exited {proc.returncode}")
    try:
        return json.loads(proc.stdout or "null")
    except json.JSONDecodeError as exc:
        raise GhError(f"gh printed invalid JSON: {exc}") from exc


def _gh(args: list[str], cwd: Path, timeout: int = 120, *, host: GhHost = GITHUB_COM) -> subprocess.CompletedProcess:
    env = _call_env(host, cwd)
    try:
        return subprocess.run(["gh", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                              timeout=timeout, stdin=subprocess.DEVNULL, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GhError(f"gh could not run: {exc}") from exc


def pr_checks(worktree: Path, url: str, *, host: GhHost = GITHUB_COM) -> list[dict] | None:
    """The pull request's checks (`name`, `bucket`, `link`); None when GitHub reports none yet.

    The verdict is each check's `bucket`, never the exit code: with `--json`, a failed check still exits 0 (seen
    on real pull requests with gh 2.103), and the plain form's documented 1 and 8 are accepted too. No checks is
    exit 1 and a line on stderr, with nothing on stdout."""
    proc = _gh(["pr", "checks", url, "--json", "name,state,bucket,link"], Path(worktree), host=host)
    if "no checks reported" in proc.stderr:
        return None
    if proc.returncode not in (0, 1, 8) or not proc.stdout.strip():
        raise GhError(proc.stderr.strip() or f"gh exited {proc.returncode}")
    try:
        checks = json.loads(proc.stdout)
    except ValueError as exc:
        raise GhError(f"gh printed invalid JSON: {exc}") from exc
    if not isinstance(checks, list):
        raise GhError("gh pr checks did not print a list")
    return checks


_FULL_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def _commit_rows(worktree: Path, sha: str, endpoint: str, jq: str, *, host: GhHost = GITHUB_COM) -> list[dict] | None:
    """The objects `gh api --paginate <commit endpoint> --jq <jq>` prints, one JSON object per line and every page;
    None for a `sha` that is not a full lower-case hex object name (nothing is run), when `gh` cannot run or fails.
    A line that is not a JSON object is skipped. Reads only."""
    if not isinstance(sha, str) or not _FULL_SHA.fullmatch(sha):
        return None
    try:
        proc = _gh(["api", "--paginate", f"repos/{{owner}}/{{repo}}/commits/{sha}/{endpoint}", "--jq", jq],
                   Path(worktree), host=host)
    except GhError:
        return None
    if proc.returncode != 0:
        return None
    rows: list[dict] = []
    for line in proc.stdout.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def check_runs_at(worktree: Path, sha: str, *, host: GhHost = GITHUB_COM) -> list[dict] | None:
    """The check runs of one commit (`id`, `name`, `status`, `conclusion`, `app`, `url`); None when they cannot be read."""
    return _commit_rows(
        worktree, sha, "check-runs?per_page=100",
        ".check_runs[] | {id, name, status, conclusion, app: .app.slug, url: .html_url}", host=host)


def statuses_at(worktree: Path, sha: str, *, host: GhHost = GITHUB_COM) -> list[dict] | None:
    """The commit statuses of one commit (`id`, `context`, `state`, `url`); None when they cannot be read."""
    return _commit_rows(worktree, sha, "status", ".statuses[] | {id, context, state, url: .target_url}", host=host)


def job_log(worktree: Path, job_id: str, *, host: GhHost = GITHUB_COM) -> str:
    """The failed steps' log of one Actions job, or a line saying why it cannot be had."""
    proc = _gh(["run", "view", "--job", job_id, "--log-failed"], Path(worktree), timeout=180, host=host)
    return proc.stdout if proc.returncode == 0 else f"(gh could not fetch this log: {proc.stderr.strip()})"


_ALLOW_ESCAPES = "--allow-escape-sequences"  # without it `gh api` refuses a log with terminal colour codes


def _try_gh(args: list[str], worktree: Path, host: GhHost) -> subprocess.CompletedProcess | None:
    try:
        return _gh(args, Path(worktree), timeout=180, host=host)
    except (GhError, ValueError):  # ValueError: a log that is not UTF-8
        return None


def _log_of(proc: subprocess.CompletedProcess | None) -> str | None:
    """What a log read printed; None when it failed or printed only blanks."""
    if proc is None or proc.returncode != 0 or not proc.stdout.removeprefix("\ufeff").strip():
        return None
    return proc.stdout


def _through_last_error(text: str) -> str:
    """`text` up to the end of its last `##[error]` line, else all of it. REST returns the whole job, and the cleanup
    steps after a failure would fill the lines a session gets."""
    at = text.rfind("##[error]")
    end = text.find("\n", at) if at >= 0 else -1
    return text if end < 0 else text[: end + 1]


def early_job_log(worktree: Path, job_id: str, *, host: GhHost = GITHUB_COM) -> str | None:
    """One Actions job's log while its workflow run may still be going, or None when it can't be read yet; never
    raises. REST gives the job's whole log, cut after its last error line, with its terminal codes (`ci_log.plain_log`
    removes them). When it gives nothing, the read of `job_log` is tried, which `gh` answers only once the run has
    finished."""
    rest = ["api", f"repos/{{owner}}/{{repo}}/actions/jobs/{job_id}/logs"]
    proc = _try_gh([*rest, _ALLOW_ESCAPES], worktree, host)
    if proc is not None and proc.returncode != 0 and f"unknown flag: {_ALLOW_ESCAPES}" in proc.stderr:
        proc = _try_gh(rest, worktree, host)  # an older `gh`, which prints any log as it is
    text = _log_of(proc)
    if text is not None:
        return _through_last_error(text)
    return _log_of(_try_gh(["run", "view", "--job", job_id, "--log-failed"], worktree, host))


def rerun_failed(worktree: Path, run_id: str, *, host: GhHost = GITHUB_COM) -> None:
    """Run the failed jobs of one Actions run again."""
    proc = _gh(["run", "rerun", run_id, "--failed"], Path(worktree), host=host)
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or f"gh exited {proc.returncode}")


def update_pr_body(worktree: Path, url: str, body_file: Path, *, host: GhHost = GITHUB_COM) -> None:
    proc = _gh(["pr", "edit", url, "--body-file", str(body_file)], Path(worktree), host=host)
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or f"gh exited {proc.returncode}")


def pr_head(worktree: Path, url: str, *, host: GhHost = GITHUB_COM) -> str:
    """The sha GitHub has for the pull request's head (`headRefOid`), "" when it names none. Reads only."""
    proc = _gh(["pr", "view", url, "--json", "headRefOid"], Path(worktree), host=host)
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or f"gh exited {proc.returncode}")
    try:
        data = json.loads(proc.stdout)
    except ValueError as exc:
        raise GhError(f"gh printed invalid JSON: {exc}") from exc
    return str((data or {}).get("headRefOid") or "") if isinstance(data, dict) else ""


_PR_STATES = ("OPEN", "MERGED", "CLOSED")
_HEAD_SHA = re.compile(r"[0-9a-fA-F]{40}")


def pr_merge_state(worktree: Path, url: str, *, host: GhHost = GITHUB_COM) -> MergeState:
    """What GitHub says about merging the pull request, in one `gh pr view`. Reads only.

    Raises `GhError` for a failed call and for any reply that is not exactly what a merge decision needs: JSON
    with a 40-hex `headRefOid`, a str `title`, an int `number`, a `state` of OPEN, MERGED or CLOSED, a bool
    `isDraft` and a str `headRefName`. The two enums GitHub may leave out (`mergeable`, `mergeStateStatus`)
    become `UNKNOWN`."""
    proc = _gh(["pr", "view", url, "--json",
                "mergeable,mergeStateStatus,headRefOid,title,number,state,isDraft,headRefName"], Path(worktree), host=host)
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or f"gh exited {proc.returncode}")
    try:
        data = json.loads(proc.stdout)
    except ValueError as exc:
        raise GhError(f"gh printed invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise GhError("gh pr view did not print an object")
    head_sha, title, number = data.get("headRefOid"), data.get("title"), data.get("number")
    state = str(data.get("state") or "").upper()
    if not isinstance(head_sha, str) or not _HEAD_SHA.fullmatch(head_sha):
        raise GhError("gh pr view printed no 40-hex head commit")
    if not isinstance(title, str):
        raise GhError("gh pr view printed no title")
    if not isinstance(number, int) or isinstance(number, bool):
        raise GhError("gh pr view printed no pull request number")
    if state not in _PR_STATES:
        raise GhError("gh pr view printed an unknown state")
    draft, branch = data.get("isDraft"), data.get("headRefName")
    if not isinstance(draft, bool):
        raise GhError("gh pr view printed no draft flag")
    if not isinstance(branch, str):
        raise GhError("gh pr view printed no head branch")
    return MergeState(str(data.get("mergeable") or "UNKNOWN").upper(),
                      str(data.get("mergeStateStatus") or "UNKNOWN").upper(), head_sha, title, number, state,
                      draft, branch)


def pr_mergeable(worktree: Path, url: str, *, host: GhHost = GITHUB_COM) -> str:
    """GitHub's verdict on merging the pull request into its target: `MERGEABLE`, `CONFLICTING` or `UNKNOWN`
    (GitHub has not worked it out yet, or the call failed). Reads only."""
    kw = {} if host.hostname is None else {"host": host}  # github.com calls the reader as it always has
    try:
        return pr_merge_state(worktree, url, **kw).mergeable
    except GhError:
        return "UNKNOWN"


def merge_args(method: str, url: str, sha: str, title: str, number: int, trailer: str) -> list[str]:
    """The argv of `gh pr merge`, pinned to `sha`. Never `--admin`, `--auto` or `--delete-branch`."""
    if method not in MERGE_METHODS:
        raise ValueError(f"unknown merge method: {method!r}")
    if not _HEAD_SHA.fullmatch(sha):
        raise ValueError("the head to merge must be a 40-hex commit sha")
    args = ["pr", "merge", url, f"--{method}", "--match-head-commit", sha]
    if method != "rebase":
        args += [f"--subject={title} (#{number})", f"--body={trailer}"]
    return args


_MERGE_FORBIDDEN = ("--admin", "--auto", "--delete-branch")


def pr_merge(worktree: Path, args: list[str], *, host: GhHost = GITHUB_COM) -> None:
    """Run `gh <args>`, which must be a `pr merge`. Raises `ValueError`, before `gh` runs, for anything else and for
    `--admin` (skips branch protection), `--auto` (merges later, unattended) and `--delete-branch` (the runner
    deletes the branch itself, after a check). Raises `GhError` when the merge fails."""
    if args[:2] != ["pr", "merge"] or any(flag in args for flag in _MERGE_FORBIDDEN):
        raise ValueError("pr_merge runs only `gh pr merge`, never with --admin, --auto or --delete-branch")
    proc = _gh(args, Path(worktree), host=host)
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or f"gh exited {proc.returncode}")


def pr_comment(worktree: Path, url: str, body: str, *, host: GhHost = GITHUB_COM) -> None:
    """Add a comment to the pull request. `body` is one argv element (`--body=`), so it is never read as a flag."""
    proc = _gh(["pr", "comment", url, f"--body={body}"], Path(worktree), host=host)
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or f"gh exited {proc.returncode}")


def mark_pr_ready(worktree: Path, url: str, *, host: GhHost = GITHUB_COM) -> None:
    """Take the pull request out of draft. This is as far as the runner goes: a human merges, unless the lane is in
    `ci.auto_merge`."""
    proc = _gh(["pr", "ready", url], Path(worktree), host=host)
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or f"gh exited {proc.returncode}")


def create_draft_pr(
    worktree: Path, base: str, branch: str, title: str, body_file: Path, *, host: GhHost = GITHUB_COM
) -> str:
    """Open a draft pull request with `gh` and return its URL (the last line `gh` prints)."""
    args = ["pr", "create", "--draft", "--base", base, "--head", branch, "--title", title, "--body-file", str(body_file)]
    proc = _gh(args, Path(worktree), host=host)
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or f"gh exited {proc.returncode}")
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    if not lines:
        raise GhError("gh pr create printed no URL")
    return lines[-1]


def merged_heads(worktree: Path, limit: int, *, host: GhHost = GITHUB_COM) -> set[str]:
    """The head branch names of the `limit` most recent merged pull requests."""
    prs = gh_json(["pr", "list", "--state", "merged", "--json", "headRefName", "--limit", str(limit)], cwd=worktree, host=host)
    return {str(pr.get("headRefName", "")) for pr in prs or []}


def branch_merged(worktree: Path, branch: str, *, host: GhHost = GITHUB_COM) -> bool:
    """Whether a pull request from `branch` is merged."""
    prs = gh_json(
        ["pr", "list", "--head", branch, "--state", "merged", "--json", "number,mergedAt", "--limit", "1"],
        cwd=worktree, host=host,
    )
    return bool(prs)


class GitHubForge:
    """`forge.Forge` for GitHub, over the functions above. `host` is github.com unless the forge was built for one
    GitHub Enterprise connection (`forge_for_enterprise`); then every call carries it, and only that host's links
    and pull-request URLs are read."""

    def __init__(self, host: GhHost = GITHUB_COM) -> None:
        self.host = host
        self.name = "github" if host.hostname is None else GITHUB_ENTERPRISE
        self._kw: dict[str, GhHost] = {} if host.hostname is None else {"host": host}
        self._pr_url: re.Pattern[str] | None = None
        self._job_link: re.Pattern[str] | None = None
        if host.hostname is not None:
            name = re.escape(host.hostname)
            self._pr_url = re.compile(rf"^https://{name}/[\w.-]+/[\w.-]+/pull/\d{{1,9}}$")
            self._job_link = re.compile(rf"^https://{name}/[\w.-]+/[\w.-]+/actions/runs/(\d+)/job/(\d+)")

    def _job(self, check: Check) -> re.Match[str] | None:
        return (self._job_link or JOB_LINK).search(check.link)

    def create_draft_pr(
        self, wt: Path, base: str, branch: str, title: str, body_file: Path, *, work_item: str | None = None
    ) -> str:
        return create_draft_pr(wt, base, branch, title, body_file, **self._kw)

    def update_pr_body(self, wt: Path, url: str, body_file: Path) -> None:
        update_pr_body(wt, url, body_file, **self._kw)

    def body_thread(self, wt: Path, url: str) -> str:
        return ""

    def pr_head(self, wt: Path, url: str) -> str:
        return pr_head(wt, url, **self._kw)

    def pr_merge_state(self, wt: Path, url: str, *, policies: bool = False) -> MergeState:
        return pr_merge_state(wt, url, **self._kw)

    def pr_mergeable(self, wt: Path, url: str) -> str:
        return pr_mergeable(wt, url, **self._kw)

    def comment(self, wt: Path, url: str, body: str) -> None:
        pr_comment(wt, url, body, **self._kw)

    def mark_ready(self, wt: Path, url: str, *, title: str | None = None) -> None:
        if title is not None:
            raise HostError(NOT_ON_GITHUB)
        mark_pr_ready(wt, url, **self._kw)

    def checks(self, wt: Path, url: str) -> list[Check] | None:
        rows = pr_checks(wt, url, **self._kw)
        if rows is None:
            return None
        return [Check(str(row.get("name")), str(row.get("bucket") or ""), str(row.get("link") or "")) for row in rows]

    def checks_at(self, wt: Path, sha: str, *, url: str = "") -> CommitChecks:
        return CommitChecks(check_runs_at(wt, sha, **self._kw), statuses_at(wt, sha, **self._kw))

    def policies(self, wt: Path, url: str) -> list[Policy] | None:
        return None

    def requeue(self, wt: Path, url: str, evaluation: str) -> Requeue:
        raise HostError(NOT_ON_GITHUB)

    def publish_wip(self, wt: Path, url: str, title: str) -> None:
        raise HostError(NOT_ON_GITHUB)

    def job_of(self, check: Check) -> str | None:
        match = self._job(check)
        return match.group(2) if match else None

    def failed_log(self, wt: Path, check: Check) -> str:
        job = self.job_of(check)
        if job is None:
            raise ValueError("the check has no Actions job to read a log from")
        return job_log(wt, job, **self._kw)

    def early_log(self, wt: Path, check: Check) -> str | None:
        match, job = self._job(check), self.job_of(check)
        # Stricter than `job_of`: the id is ASCII digits and ends the link's path.
        if match is None or job is None or not job.isascii() or check.link[match.end():][:1] not in ("", "?", "#"):
            return None
        return early_job_log(wt, job, **self._kw)

    def rerun(self, wt: Path, checks: Sequence[Check], *, seen_manual: Sequence[ManualJob] = ()) -> None:
        """Run the failed jobs of each check's Actions run again. `seen_manual` is ignored (no manual jobs here)."""
        for run_id in sorted({m.group(1) for c in checks if (m := self._job(c))}):
            rerun_failed(wt, run_id, **self._kw)

    def merge(
        self, wt: Path, url: str, sha: str, method: str, title: str, number: int, trailer: str, *, transition: bool = False
    ) -> None:
        del transition  # GitHub closes an issue by its own keyword, never by the merge call
        pr_merge(wt, merge_args(method, url, sha, title, number, trailer), **self._kw)

    def merged_branches(self, wt: Path, limit: int) -> set[str]:
        return merged_heads(wt, limit, **self._kw)

    def branch_merged(self, wt: Path, branch: str) -> bool:
        return branch_merged(wt, branch, **self._kw)

    def pr_url_pattern(self) -> re.Pattern[str]:
        return self._pr_url or PR_URL

    def pr_ref(self, url: str) -> PrRef | None:
        match = PR_NUMBER.search(url)
        if not match:
            return None
        kept = self._pr_url.fullmatch(url) if self._pr_url else PR_URL_ANY_HOST.fullmatch(url)
        return PrRef(match.group(1), url if kept else "")


FORGE = GitHubForge(GITHUB_COM)


def enterprise_connection(repo: Path, cfg: Config) -> GheConnection:
    """The GitHub Enterprise connection that serves `repo`, for `forge.for_repo` and `tracker.for_repo`. It reads
    `origin` and the user file and no token. An unreadable user file or no matching connection raises `HostError`."""
    from agentflow import integrations
    from agentflow.layers import LayerError

    try:
        found = integrations_run.ghe_connection_for(repo, cfg)
    except LayerError as exc:
        raise HostError(str(exc)) from exc
    if found is None:
        raise HostError(integrations.NO_GHE_CONNECTION_LINE)
    return found


def forge_for_enterprise(connection: GheConnection) -> GitHubForge:
    """The forge for one GitHub Enterprise connection. It reads no token until a call is made."""
    return GitHubForge(enterprise_host(connection))


def host_kw(repo: Path, cfg: Config | None) -> dict[str, GhHost]:
    """The `host=` argument of the vuln lane's `gh` calls for `repo`: {} for github.com (and with no `cfg`). It raises
    before any call, so an Enterprise repository never falls back to github.com: `HostOff` for a host that is switched
    off, `HostError` for Azure Repos, GitLab or when no Enterprise connection serves the repository."""
    if cfg is None:
        return {}
    from agentflow import forge, integrations

    if cfg.hosts.forge == "azure_repos":
        raise HostError(integrations.AZURE_VULN_LANE)
    if cfg.hosts.forge in integrations.GITLAB_KINDS:
        raise HostError(integrations.AZURE_VULN_LANE.replace("Azure Repos", "a GitLab forge"))
    host = forge.for_repo(repo, cfg).host
    return {} if host.hostname is None else {"host": host}
