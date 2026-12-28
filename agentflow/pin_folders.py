"""The folder checks of the pin lane: in each folder that holds an npm target, `resolutions` stays in step with npm's
`overrides` and with the `overrides` of a pnpm-workspace.yaml. `transitive_pin` and `workspace_pins` hold the rules;
this reads the workspace file at the work tree and at the merge base, and puts the rules in order. `pin_lane` runs it.

The work tree's file is untrusted: it is never read through a symlink. The merge base's is read as a git blob, and a
symlink blob is refused. A file that can't be read is never a pass."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import NamedTuple

from agentflow import gitops, safeio, vuln_pr
from agentflow.hitl import clean_fact
from agentflow.transitive_pin import (
    CANNOT_RUN,
    OK,
    REFUSED,
    Verdict,
    override_problem,
    resolutions_of,
    rule_for,
    workspace_problem,
)
from agentflow.vuln_bump import assess
from agentflow.workspace_pins import MAX_BYTES, WorkspaceFileError, foreign_change, read_overrides, unchanged

NAME = "pnpm-workspace.yaml"
_MAX_PATH_CHARS = 200  # of a path quoted in a reason


class _Side(NamedTuple):
    """The workspace file on one side; `present` says something is at its path, readable or not."""

    present: bool
    data: bytes | None = None
    overrides: Mapping[str, str] = MappingProxyType({})
    problem: str = ""  # why it can't be read; "" when it was, or there is none


class Workspace(NamedTuple):
    """A folder's workspace file, at the head and at the merge base."""

    path: str
    head: _Side
    base: _Side | None  # None: the merge base's tree can't be listed
    changed: bool


class Targets(NamedTuple):
    """What the rules need of one folder's targets."""

    versions: dict[str, str]  # package: the triage's exact target version, or ""
    major: bool  # one of them is a major bump


def targets_of(found: Sequence[tuple[str, Mapping | None]]) -> Targets:
    """`Targets` of (package, its triage facts) pairs."""
    versions: dict[str, str] = {}
    for package, facts in found:
        # with no manifest nothing is listed, so a rule always comes back, with the target cleaned
        versions[package] = versions.get(package) or rule_for("npm", facts or {}, None, package, ()).target
    return Targets(versions, any(facts is not None and assess(facts).major for _, facts in found))


def read(worktree: Path, folder: str, sha: str, tree: str) -> Workspace:
    """The workspace file of `folder` in the work tree, whose snapshot is `tree`, and at the merge base `sha`."""
    path = f"{folder}/{NAME}" if folder else NAME
    head, base = _head(worktree, folder), _base(worktree, sha, path)
    if base is None or head.present != base.present:
        changed = True
    elif head.data is not None and base.data is not None:
        changed = head.data != base.data
    else:  # a side's bytes can't be had (a link, say): what git holds for the path tells
        changed = gitops.blob_id(worktree, tree, path) != gitops.blob_id(worktree, sha, path)
    return Workspace(path, head, base, changed)


def copies(workspace: Workspace, unruled: Mapping[str, str]) -> dict[str, str]:
    """The overrides `resolutions` may repeat: those unchanged since the merge base, and the raise of an `unruled`
    target (package: version, one with no pin rule of its own) to its exact version, which `judge` wants in both
    files."""
    head = workspace.head.overrides
    found = unchanged(head, workspace.base.overrides) if workspace.base else {}
    for key, value in head.items():
        if any(value == version and version and not foreign_change({key: value}, {}, {package})
               for package, version in unruled.items()):
            found[key] = value
    return found


def judge(workspace: Workspace, head_text: str | None, base_text: str | None,
          targets: Targets) -> tuple[Verdict, int]:
    """The folder's verdict, the first failure of the rules, and how many workspace overrides were compared.
    `head_text` and `base_text` are its `package.json`. The workspace file is judged only when `resolutions` is not
    empty or the branch changed the file."""
    resolutions = resolutions_of(head_text) or {}
    failed, keys = None, 0
    if resolutions or workspace.changed:
        failed = _workspace_failure(workspace, resolutions, targets)
        keys = len(workspace.head.overrides) if resolutions else 0
    if failed is None and (reason := override_problem(head_text, base_text, targets.versions)):
        failed = Verdict(REFUSED, reason)
    return failed or Verdict(OK), keys


def row(folder: str, verdict: Verdict, keys: int) -> dict:
    """A folder's row of the `pin_checked` event."""
    return {"folder": folder, "status": verdict.status, "reason": verdict.reason, "keys": keys}


def failure(rows: Sequence[Mapping]) -> Verdict | None:
    """The first refused folder, else the first that can't be checked; None when all pass."""
    failed = (next((r for r in rows if r["status"] == REFUSED), None)
              or next((r for r in rows if r["status"] != OK), None))
    if failed is None:
        return None
    where = f"{failed['folder'][:_MAX_PATH_CHARS]}: " if failed["folder"] else ""
    return Verdict(failed["status"], where + failed["reason"])


def pr_lines(rows: Sequence[Mapping]) -> list[str]:
    """The pull request's line on the folders whose overrides were compared and passed; [] when there is none."""
    parts = []
    for found in rows:
        keys = found.get("keys")
        if found.get("status") != OK or not keys:
            continue
        folder = found.get("folder")
        path = vuln_pr.code(clean_fact(f"{folder}/{NAME}" if folder else NAME))
        parts.append(f"`resolutions` holds all {keys} override{'' if keys == 1 else 's'} of {path}")
    return [f"Workspace pins: {'; '.join(parts)}"] if parts else []


# --------------------------------------------------------------------------- the reads and the order of the rules


def _parsed(data: bytes) -> _Side:
    try:
        return _Side(True, data, read_overrides(data))
    except WorkspaceFileError as exc:
        return _Side(True, data, problem=str(exc))


def _head(worktree: Path, folder: str) -> _Side:
    path = Path(worktree)
    try:
        for part in PurePosixPath(folder).parts:
            path = path / part
            if path.is_symlink():
                return _Side(True, problem="is behind a symlink")
        data = safeio.read_bytes(path / NAME, MAX_BYTES)
    except safeio.SymlinkRefused:
        return _Side(True, problem="is a symlink")
    except (ValueError, OSError):
        return _Side(True, problem=f"cannot be read as a regular file of at most {MAX_BYTES} bytes")
    return _Side(False) if data is None else _parsed(data)


def _base(repo: Path, sha: str, path: str) -> _Side | None:
    listed = gitops.verified_tree_paths(repo, sha)
    if listed is None:
        return None
    if path not in listed:
        return _Side(False)
    data = gitops.read_blob(repo, sha, path, MAX_BYTES)  # verified, but it follows a link
    try:
        plain = gitops.blob_at(repo, sha, path, MAX_BYTES)  # refuses one
    except ValueError:
        return _Side(True, problem=f"is not a regular file of at most {MAX_BYTES} bytes")
    if data is None or data != plain:
        return _Side(True, problem="cannot be read")
    return _parsed(data)


def _workspace_failure(workspace: Workspace, resolutions: Mapping[str, object], targets: Targets) -> Verdict | None:
    """The workspace file's part of `judge`: unreadable, removed, another package's override changed (left to the
    reviewer in a folder with a major target), then a target's override at another version, then an incomplete
    `resolutions`."""
    path, head, base, changed = workspace
    path = path[:_MAX_PATH_CHARS]
    if base is None:
        return Verdict(CANNOT_RUN, f"{path}: the tree at the merge base cannot be listed")
    if not head.present:
        return Verdict(REFUSED, f"{path} was removed") if base.present else None
    if head.problem:  # the fix session can repair only what the branch changed
        return Verdict(REFUSED if changed else CANNOT_RUN, f"{path} {head.problem}")
    if base.problem:
        return Verdict(CANNOT_RUN, f"{path} at the merge base {base.problem}")
    if base.overrides and not head.overrides:
        return Verdict(REFUSED, f"{path}: its overrides were removed")
    reason = "" if targets.major else foreign_change(head.overrides, base.overrides, targets.versions)
    reason = reason or workspace_problem(resolutions, head.overrides, targets.versions, base.overrides)
    return Verdict(REFUSED, reason) if reason else None
