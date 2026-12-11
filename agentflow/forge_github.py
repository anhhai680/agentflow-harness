"""The GitHub forge: every pull-request and CI call the engine makes through `gh`.

This is the actor behind `agentflow.forge`: it runs `gh`, and `forge.for_repo` hands out its one `GitHubForge`. The
functions are moved here unchanged from `gitops`; `GitHubForge`'s methods are thin calls of them, looked up by name
when they run, so a test that patches a function in this module reaches the forge too. It imports nothing from
`gitops`, which re-exports these names for code outside this repository.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from agentflow.auto_merge import MERGE_METHODS
from agentflow.forge import Check, CommitChecks, HostError, MergeState, Policy, PrRef, Requeue

JOB_LINK = re.compile(r"/actions/runs/(\d+)/job/(\d+)")
PR_URL = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")  # the dashboard's PR link
PR_NUMBER = re.compile(r"/pull/(\d{1,9})\Z")
PR_URL_ANY_HOST = re.compile(r"^https://[A-Za-z0-9.-]+/[A-Za-z0-9_./-]+/pull/\d+$")  # the graph's pr node url
NOT_ON_GITHUB = "That call is for Azure Repos only, so agentflow does not make it on GitHub."


class GhError(HostError):
    """`gh` is missing, exited non-zero, timed out or printed something that is not JSON."""


def gh_json(args: list[str], cwd: Path | None = None) -> Any:
    """Run `gh <args>` and return its parsed JSON output."""
    try:
        proc = subprocess.run(
            ["gh", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", timeout=60,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GhError(f"gh could not run: {exc}") from exc
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or f"gh exited {proc.returncode}")
    try:
        return json.loads(proc.stdout or "null")
    except json.JSONDecodeError as exc:
        raise GhError(f"gh printed invalid JSON: {exc}") from exc


def _gh(args: list[str], cwd: Path, timeout: int = 120) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["gh", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                              timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GhError(f"gh could not run: {exc}") from exc


def pr_checks(worktree: Path, url: str) -> list[dict] | None:
    """The pull request's checks (`name`, `bucket`, `link`); None when GitHub reports none yet.

    The verdict is each check's `bucket`, never the exit code: with `--json`, a failed check still exits 0 (seen
    on real pull requests with gh 2.103), and the plain form's documented 1 and 8 are accepted too. No checks is
    exit 1 and a line on stderr, with nothing on stdout."""
    proc = _gh(["pr", "checks", url, "--json", "name,state,bucket,link"], Path(worktree))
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


def _commit_rows(worktree: Path, sha: str, endpoint: str, jq: str) -> list[dict] | None:
    """The objects `gh api --paginate <commit endpoint> --jq <jq>` prints, one JSON object per line and every page;
    None for a `sha` that is not a full lower-case hex object name (nothing is run), when `gh` cannot run or fails.
    A line that is not a JSON object is skipped. Reads only."""
    if not isinstance(sha, str) or not _FULL_SHA.fullmatch(sha):
        return None
    try:
        proc = _gh(["api", "--paginate", f"repos/{{owner}}/{{repo}}/commits/{sha}/{endpoint}", "--jq", jq],
                   Path(worktree))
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


def check_runs_at(worktree: Path, sha: str) -> list[dict] | None:
    """The check runs of one commit (`id`, `name`, `status`, `conclusion`, `app`, `url`); None when they cannot be read."""
    return _commit_rows(
        worktree, sha, "check-runs?per_page=100",
        ".check_runs[] | {id, name, status, conclusion, app: .app.slug, url: .html_url}")


def statuses_at(worktree: Path, sha: str) -> list[dict] | None:
    """The commit statuses of one commit (`id`, `context`, `state`, `url`); None when they cannot be read."""
    return _commit_rows(worktree, sha, "status", ".statuses[] | {id, context, state, url: .target_url}")


def job_log(worktree: Path, job_id: str) -> str:
    """The failed steps' log of one Actions job, or a line saying why it cannot be had."""
    proc = _gh(["run", "view", "--job", job_id, "--log-failed"], Path(worktree), timeout=180)
    return proc.stdout if proc.returncode == 0 else f"(gh could not fetch this log: {proc.stderr.strip()})"


def rerun_failed(worktree: Path, run_id: str) -> None:
    """Run the failed jobs of one Actions run again."""
    proc = _gh(["run", "rerun", run_id, "--failed"], Path(worktree))
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or f"gh exited {proc.returncode}")


def update_pr_body(worktree: Path, url: str, body_file: Path) -> None:
    proc = _gh(["pr", "edit", url, "--body-file", str(body_file)], Path(worktree))
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or f"gh exited {proc.returncode}")


def pr_head(worktree: Path, url: str) -> str:
    """The sha GitHub has for the pull request's head (`headRefOid`), "" when it names none. Reads only."""
    proc = _gh(["pr", "view", url, "--json", "headRefOid"], Path(worktree))
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or f"gh exited {proc.returncode}")
    try:
        data = json.loads(proc.stdout)
    except ValueError as exc:
        raise GhError(f"gh printed invalid JSON: {exc}") from exc
    return str((data or {}).get("headRefOid") or "") if isinstance(data, dict) else ""


_PR_STATES = ("OPEN", "MERGED", "CLOSED")
_HEAD_SHA = re.compile(r"[0-9a-fA-F]{40}")


def pr_merge_state(worktree: Path, url: str) -> MergeState:
    """What GitHub says about merging the pull request, in one `gh pr view`. Reads only.

    Raises `GhError` for a failed call and for any reply that is not exactly what a merge decision needs: JSON
    with a 40-hex `headRefOid`, a str `title`, an int `number`, a `state` of OPEN, MERGED or CLOSED, a bool
    `isDraft` and a str `headRefName`. The two enums GitHub may leave out (`mergeable`, `mergeStateStatus`)
    become `UNKNOWN`."""
    proc = _gh(["pr", "view", url, "--json",
                "mergeable,mergeStateStatus,headRefOid,title,number,state,isDraft,headRefName"], Path(worktree))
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


def pr_mergeable(worktree: Path, url: str) -> str:
    """GitHub's verdict on merging the pull request into its target: `MERGEABLE`, `CONFLICTING` or `UNKNOWN`
    (GitHub has not worked it out yet, or the call failed). Reads only."""
    try:
        return pr_merge_state(worktree, url).mergeable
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


def pr_merge(worktree: Path, args: list[str]) -> None:
    """Run `gh <args>`, which must be a `pr merge`. Raises `ValueError`, before `gh` runs, for anything else and for
    `--admin` (skips branch protection), `--auto` (merges later, unattended) and `--delete-branch` (the runner
    deletes the branch itself, after a check). Raises `GhError` when the merge fails."""
    if args[:2] != ["pr", "merge"] or any(flag in args for flag in _MERGE_FORBIDDEN):
        raise ValueError("pr_merge runs only `gh pr merge`, never with --admin, --auto or --delete-branch")
    proc = _gh(args, Path(worktree))
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or f"gh exited {proc.returncode}")


def pr_comment(worktree: Path, url: str, body: str) -> None:
    """Add a comment to the pull request. `body` is one argv element (`--body=`), so it is never read as a flag."""
    proc = _gh(["pr", "comment", url, f"--body={body}"], Path(worktree))
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or f"gh exited {proc.returncode}")


def mark_pr_ready(worktree: Path, url: str) -> None:
    """Take the pull request out of draft. This is as far as the runner goes: a human merges, unless the lane is in
    `ci.auto_merge`."""
    proc = _gh(["pr", "ready", url], Path(worktree))
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or f"gh exited {proc.returncode}")


def create_draft_pr(worktree: Path, base: str, branch: str, title: str, body_file: Path) -> str:
    """Open a draft pull request with `gh` and return its URL (the last line `gh` prints)."""
    args = ["pr", "create", "--draft", "--base", base, "--head", branch, "--title", title, "--body-file", str(body_file)]
    try:
        proc = subprocess.run(["gh", *args], cwd=worktree, capture_output=True, text=True, encoding="utf-8",
                              timeout=120, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GhError(f"gh could not run: {exc}") from exc
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or f"gh exited {proc.returncode}")
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    if not lines:
        raise GhError("gh pr create printed no URL")
    return lines[-1]


def merged_heads(worktree: Path, limit: int) -> set[str]:
    """The head branch names of the `limit` most recent merged pull requests."""
    prs = gh_json(["pr", "list", "--state", "merged", "--json", "headRefName", "--limit", str(limit)], cwd=worktree)
    return {str(pr.get("headRefName", "")) for pr in prs or []}


def branch_merged(worktree: Path, branch: str) -> bool:
    """Whether a pull request from `branch` is merged."""
    prs = gh_json(
        ["pr", "list", "--head", branch, "--state", "merged", "--json", "number,mergedAt", "--limit", "1"],
        cwd=worktree,
    )
    return bool(prs)


class GitHubForge:
    """`forge.Forge` for GitHub, over the functions above."""

    name = "github"

    def create_draft_pr(
        self, wt: Path, base: str, branch: str, title: str, body_file: Path, *, work_item: str | None = None
    ) -> str:
        return create_draft_pr(wt, base, branch, title, body_file)

    def update_pr_body(self, wt: Path, url: str, body_file: Path) -> None:
        update_pr_body(wt, url, body_file)

    def body_thread(self, wt: Path, url: str) -> str:
        return ""

    def pr_head(self, wt: Path, url: str) -> str:
        return pr_head(wt, url)

    def pr_merge_state(self, wt: Path, url: str, *, policies: bool = False) -> MergeState:
        return pr_merge_state(wt, url)

    def pr_mergeable(self, wt: Path, url: str) -> str:
        return pr_mergeable(wt, url)

    def comment(self, wt: Path, url: str, body: str) -> None:
        pr_comment(wt, url, body)

    def mark_ready(self, wt: Path, url: str, *, title: str | None = None) -> None:
        if title is not None:
            raise HostError(NOT_ON_GITHUB)
        mark_pr_ready(wt, url)

    def checks(self, wt: Path, url: str) -> list[Check] | None:
        rows = pr_checks(wt, url)
        if rows is None:
            return None
        return [Check(str(row.get("name")), str(row.get("bucket") or ""), str(row.get("link") or "")) for row in rows]

    def checks_at(self, wt: Path, sha: str, *, url: str = "") -> CommitChecks:
        return CommitChecks(check_runs_at(wt, sha), statuses_at(wt, sha))

    def policies(self, wt: Path, url: str) -> list[Policy] | None:
        return None

    def requeue(self, wt: Path, url: str, evaluation: str) -> Requeue:
        raise HostError(NOT_ON_GITHUB)

    def publish_wip(self, wt: Path, url: str, title: str) -> None:
        raise HostError(NOT_ON_GITHUB)

    def job_of(self, check: Check) -> str | None:
        match = JOB_LINK.search(check.link)
        return match.group(2) if match else None

    def failed_log(self, wt: Path, check: Check) -> str:
        job = self.job_of(check)
        if job is None:
            raise ValueError("the check has no Actions job to read a log from")
        return job_log(wt, job)

    def rerun(self, wt: Path, checks: Sequence[Check]) -> None:
        for run_id in sorted({m.group(1) for c in checks if (m := JOB_LINK.search(c.link))}):
            rerun_failed(wt, run_id)

    def merge(
        self, wt: Path, url: str, sha: str, method: str, title: str, number: int, trailer: str, *, transition: bool = False
    ) -> None:
        del transition  # GitHub closes an issue by its own keyword, never by the merge call
        pr_merge(wt, merge_args(method, url, sha, title, number, trailer))

    def merged_branches(self, wt: Path, limit: int) -> set[str]:
        return merged_heads(wt, limit)

    def branch_merged(self, wt: Path, branch: str) -> bool:
        return branch_merged(wt, branch)

    def pr_url_pattern(self) -> re.Pattern[str]:
        return PR_URL

    def pr_ref(self, url: str) -> PrRef | None:
        match = PR_NUMBER.search(url)
        if not match:
            return None
        return PrRef(match.group(1), url if PR_URL_ANY_HOST.fullmatch(url) else "")


FORGE = GitHubForge()
