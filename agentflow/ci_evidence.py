"""What a pull request's CI can stand in for when `verify.evidence` is `ci`: the pure rules.

This module is pure: it reads no file, no clock and no network, and imports no other agentflow module, so
`config.py` can take its constants.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

# The paths whose change always makes the verify step run its full local suite, whatever `verify.ci_paths` says: a run
# that edits the workflows cannot trust the CI those workflows describe.
CI_PATHS_FLOOR = (".github/workflows/**",)
# What an Azure Repos repository adds to that floor: the files its build pipelines are defined in.
AZURE_CI_PATHS_FLOOR = ("azure-pipelines*.yml", ".azure-pipelines/**", ".azuredevops/**")
# The same for a GitLab repository. `*` does not cross a `/`, so the first pattern matches in the root only.
GITLAB_CI_PATHS_FLOOR = (".gitlab-ci*.yml", ".gitlab-ci/**", ".gitlab/ci/**")
# The gate set the engine floor requires (`gate_sets.verify`), which a `ci_evidence` stands in for: named here so the
# ci step's module names no phase.
EVIDENCE_GATE_SET = "verify"

# What `judge` keeps of a check's text: GitHub (and so a repository's workflow) chooses these, so they are cut.
_TEXT_MAX = 200
# The app a commit status is counted under: a status has none of its own.
STATUS_APP = "status"
_STATUS_BLOCKS = ("failure", "error")


def left_to_ci(events: Sequence[dict]) -> bool:
    """Whether the run's own audit left the verify gates to CI: some `conformance_checked` finding is `waiting_ci` or
    was met `via` a `ci_evidence` event. A log with no audit (a `pr_sync` record's) gives False."""
    return any(f.get("status") == "waiting_ci" or f.get("via") == "ci_evidence"
               for e in events if e.get("type") == "conformance_checked" for f in e.get("obligations") or [])


def effective_ci_paths(pack_paths: Sequence[str] | None, host: str = "") -> list[str]:
    """The floor first, then the pack's own `verify.ci_paths`, each pattern once and in order. A pack can add
    paths but never drop the floor, and `None` or an empty list leaves the floor alone. On `host` `azure_repos` (the
    forge key, compared as a plain string) the floor also holds `AZURE_CI_PATHS_FLOOR`, and on `gitlab` or
    `gitlab_enterprise` it holds `GITLAB_CI_PATHS_FLOOR`; any other host gets the floor it always had."""
    floor = CI_PATHS_FLOOR
    if host == "azure_repos":
        floor += AZURE_CI_PATHS_FLOOR
    elif host in ("gitlab", "gitlab_enterprise"):
        floor += GITLAB_CI_PATHS_FLOOR
    out: list[str] = []
    for path in (*floor, *(pack_paths or ())):
        if path not in out:
            out.append(path)
    return out


def ci_paths_changed(paths: Sequence[str], patterns: Sequence[str]) -> list[str]:
    """The paths of `paths` that any of `patterns` (the effective `verify.ci_paths`) matches, in order, each once.
    The glob rule is `guards`' (imported here for the same reason as in `untested`)."""
    from agentflow.guards import path_matches

    return [p for p in dict.fromkeys(paths) if any(path_matches(p, pattern) for pattern in patterns)]


def untested(changed: Sequence[str], patterns: Sequence[str]) -> list[str]:
    """The paths of `changed` that none of `patterns` (the verify gates' `affected.paths`) matches, in order, each once.
    The caller leaves out a path it already mapped to a test file. The glob rule is `guards`' (`**` crosses `/`, `*`
    and `?` do not), imported here so that `config.py` can still take this module's constants."""
    from agentflow.guards import path_matches

    return [p for p in dict.fromkeys(changed) if not any(path_matches(p, pattern) for pattern in patterns)]


@dataclass(frozen=True)
class Counted:
    """One check that counted toward a judgement: it is what the `ci_evidence` event records."""

    name: str
    conclusion: str
    app: str
    url: str

    def as_event(self) -> dict[str, str]:
        return {"name": self.name, "conclusion": self.conclusion, "app": self.app, "url": self.url}


@dataclass(frozen=True)
class Judgement:
    """`met`: every named check passed. `failed`: one that counts did not. `pending`: one is still running, or the
    checks could not be read. `missing`: a named check has not reported at all."""

    state: Literal["met", "failed", "pending", "missing"]
    counted: tuple[Counted, ...] = ()
    failed: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()


def _text(value: object) -> str | None:
    """A field of a check as safe text: only a `str`, control characters dropped, cut to 200 characters."""
    if not isinstance(value, str):
        return None
    return "".join(ch for ch in value if ch.isprintable())[:_TEXT_MAX]


def _id(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else -1


def _entries(rows: object, name_key: str) -> list[tuple[str, int, dict]]:
    """The usable rows of one list as (name, id, row); anything that is not a list, a dict or a named row is left out."""
    out: list[tuple[str, int, dict]] = []
    if not isinstance(rows, list):
        return out
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = _text(row.get(name_key))
        if name:
            out.append((name, _id(row.get("id")), row))
    return out


def _latest(entries: list[tuple[str, int, dict]], app_of) -> dict[tuple[str, str], tuple[int, dict]]:
    """The newest row (the highest integer `id`; the first one on a tie) of each (name, app)."""
    latest: dict[tuple[str, str], tuple[int, dict]] = {}
    for name, ident, row in entries:
        key = (name, app_of(row))
        if key not in latest or ident > latest[key][0]:
            latest[key] = (ident, row)
    return latest


def _run_app(row: dict) -> str:
    return _text(row.get("app")) or ""


def _verdict_of_run(row: dict) -> tuple[str, str]:
    """(`ok` | `blocks` | `pending`, the conclusion to record) of a check run."""
    status = row.get("status")
    conclusion = row.get("conclusion")
    shown = _text(conclusion) or ""
    if status != "completed":
        return "pending", shown or (_text(status) or "")
    return ("ok" if conclusion == "success" else "blocks"), shown


def _verdict_of_status(row: dict) -> tuple[str, str]:
    state = row.get("state")
    shown = _text(state) or ""
    if state == "success":
        return "ok", shown
    if state in _STATUS_BLOCKS:
        return "blocks", shown
    return "pending", shown


def judge(check_runs: object, statuses: object, names: Sequence[str]) -> Judgement:
    """Judge a commit's checks against the check names `names`. It never raises: the input is whatever GitHub printed.

    The newest check run of each (name, app) and the newest commit status of each context count, and only when the
    name is one of `names`. A named check blocks unless it is a completed `success` (`neutral`, `skipped`,
    `cancelled`, `timed_out`, `action_required` and `stale` all block), so a check of another app with the same name
    cannot be outvoted. The order of the state is `failed`, then `pending` (a check that is queued or running, or a
    list that could not be read: None), then `missing` (a name nothing reported), then `met`."""
    wanted = list(dict.fromkeys(name for name in (_text(n) for n in names) if name))
    runs = _latest(_entries(check_runs, "name"), _run_app)
    stats = _latest(_entries(statuses, "context"), lambda row: STATUS_APP)
    counted: list[Counted] = []
    failed: list[str] = []
    pending = check_runs is None or statuses is None
    reported: set[str] = set()
    for name in wanted:
        found = [(key, ident_row, _verdict_of_run) for key, ident_row in sorted(runs.items()) if key[0] == name]
        found += [(key, ident_row, _verdict_of_status) for key, ident_row in sorted(stats.items()) if key[0] == name]
        for (_, app), (_, row), verdict_of in found:
            verdict, shown = verdict_of(row)
            reported.add(name)
            url = _text(row.get("url")) or ""
            counted.append(Counted(name=name, conclusion=shown, app=app, url=url))
            if verdict == "blocks" and name not in failed:
                failed.append(name)
            elif verdict == "pending":
                pending = True
    missing = tuple(name for name in wanted if name not in reported)
    if failed:
        state: Literal["met", "failed", "pending", "missing"] = "failed"
    elif pending:
        state = "pending"
    elif missing:
        state = "missing"
    else:
        state = "met"
    return Judgement(state=state, counted=tuple(counted), failed=tuple(failed), missing=missing)
