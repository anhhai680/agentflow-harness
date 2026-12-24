"""The runner's reads and stops for the `resolutions` pin of a transitive npm patch bump; `transitive_pin` holds the
rules.

The check runs after a clean probe at `patch` (a refusal goes to the step's fix loop) and at `advisory_green` (a
refusal stops for a person), and `recheck` is the audit's and each later push's door to it. A check that can't run
never passes: it stops for a person, and approving the stop only runs it again. Each verdict is one `pin_checked`
event, bound to the tree it read. Direct or transitive is read at the run's fork commit; the pins it compares with are
the merge base's. The work tree's `package.json` is untrusted: it is never read through a symlink, and nothing is
written."""

from __future__ import annotations

import subprocess
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Literal

from agentflow import gitops, safeio, vuln, vuln_pr
from agentflow.gates import GateResult
from agentflow.gitops import GitError
from agentflow.guards import snapshot
from agentflow.hitl import clean_fact, raise_hitl
from agentflow.transitive_pin import (
    CANNOT_RUN,
    MANIFEST_MAX,
    OK,
    REFUSED,
    PinRule,
    Verdict,
    check,
    last_passed,
    rule_for,
    workspace_owner,
)

if TYPE_CHECKING:
    from agentflow.config import Config
    from agentflow.state import Run

GATE = "transitive_pinned"
WAYS_OUT = ('Approving this only runs the check again. Fix it by hand in the work tree and approve, or set '
            'vuln.transitive_pin: "off" in the pack and start a new run.')
_GIT_ERRORS = (GitError, subprocess.CalledProcessError, OSError)
_MAX_PATH_CHARS = 200  # of a path quoted in a reason


class _CannotRun(Exception):
    """The check can't be made. Its text is the reason: one line, bounded."""


def current_rule(cfg: Config, run: Run) -> PinRule | None:
    """The run's pin rule; None when nothing is checked, before the triage, and where the alert can't decide."""
    worktree = str(run.state.get("worktree") or "")
    if not worktree or not _applies(cfg, run):
        return None
    try:
        found = _rule(run, _alert(run), Path(worktree))
    except (_CannotRun, *_GIT_ERRORS):
        return None
    return found[0] if found else None


def run_check(cfg: Config, run: Run, worktree: Path, key: str) -> Verdict | None:
    """Check the work tree's `package.json` and record one `pin_checked`; None, with no event, when nothing is
    checked."""
    if not _applies(cfg, run):
        return None
    package, mode, tree = "", "", None
    try:
        alert = _alert(run)
        package = _package(alert)
        found = _rule(run, alert, worktree)
        if found is None:
            return None
        rule, folder = found
        mode = rule.mode
        _require_standalone(run, worktree, folder)
        tree = snapshot(worktree)  # before the manifest is read: the verdict is about this tree or a later one
        base = _blob_text(worktree, _comparison_sha(run), _join(folder, "package.json"))
        verdict = check(rule, _head_text(worktree, folder), base)
    except _CannotRun as exc:
        verdict = Verdict(CANNOT_RUN, str(exc))
    except _GIT_ERRORS as exc:
        verdict = Verdict(CANNOT_RUN, f"git could not read the repository ({type(exc).__name__})")
    if tree is None:
        tree = _tree_or_empty(worktree)
    run.emit("pin_checked", key=key, ok=verdict.status == OK, status=verdict.status, tree=tree, package=package,
             mode=mode, fields=list(verdict.fields), version=verdict.version, reason=verdict.reason)
    return verdict


def go_on(cfg: Config, run: Run, key: str, verdict: Verdict | None, refused_kind: str) -> bool:
    """True when `verdict` lets the run go on; else raise its stop: `refused_kind` for a refusal, `blocked` for a
    check that can't run. A `blocked` one is for a person only."""
    if verdict is None or verdict.status == OK:
        return True
    refused = verdict.status == REFUSED
    kind = refused_kind if refused else "blocked"
    what = "refused package.json" if refused else "cannot run"
    raise_hitl(cfg, run, kind, key, f"The transitive pin check {what}: {verdict.reason}. {WAYS_OUT}",
               human_only=kind == "blocked")
    return False


def recheck(cfg: Config, run: Run, worktree: Path, key: str) -> bool:
    """The check before a push (the audit, each later push): True to go on, False when a stop was raised."""
    return go_on(cfg, run, key, run_check(cfg, run, worktree, key), "gate_failed")


def pr_lines(cfg: Config | None, run: Run, pushed_tree: str) -> list[str]:
    """The `Pin:` line of the pull request, the last of its Security advisory section; [] for a run with no readable
    alert. A pin, or "not required" for its bump, shows only when the last check on `pushed_tree` passed under the
    rule's mode. With no `cfg` the line never says "switched off"."""
    try:
        alert = _alert(run)
    except _CannotRun:
        return []
    return [_pin_line(cfg, run, alert, pushed_tree)]


class PinLane:
    """The `patch` step's part, mixed into `lanes.Executor` beside `bug_eval.BugEvalLane`, which calls it."""

    cfg: Config
    run: Run
    worktree: Path

    def _check_pinned(self, sr: Any) -> list[GateResult] | Literal["stopped"]:
        verdict = run_check(self.cfg, self.run, self.worktree, sr.key)
        if verdict is not None and verdict.status == REFUSED:
            return [GateResult(GATE, False, False, verdict.reason, None, "")]
        return [] if go_on(self.cfg, self.run, sr.key, verdict, "blocked") else "stopped"


# --------------------------------------------------------------------------- the reads


def _applies(cfg: Config, run: Run) -> bool:
    return run.state.get("pipeline") == "vuln" and cfg.vuln.transitive_pin != "off"


def _alert(run: Run) -> dict:
    try:
        return vuln.read_alert(run.dir)
    except (vuln.AlertError, RecursionError) as exc:
        raise _CannotRun("alert.json cannot be read or names no advisory id") from exc


def _package(alert: Mapping) -> str:
    name = alert.get("package")
    return name if isinstance(name, str) and name.isprintable() else ""


def _folder(alert: Mapping) -> str:
    """The folder of the alert's manifest, "" for the root; `_CannotRun` unless the path is clean and relative."""
    path = alert.get("manifest")
    if isinstance(path, str) and path.isprintable() and "\\" not in path:
        pure = PurePosixPath(path)
        if pure.parts and not pure.is_absolute() and not any(p == ".." or p.lower() == ".git" for p in pure.parts):
            return "/".join(pure.parts[:-1])
    raise _CannotRun("alert.json names no manifest path that is relative and stays in the repository")


def _rule(run: Run, alert: Mapping, repo: Path) -> tuple[PinRule, str] | None:
    """(the rule, the alert's folder), or None for a package nothing is checked for."""
    ecosystem, package = alert.get("ecosystem"), _package(alert)
    if ecosystem not in vuln.ECOSYSTEMS or not package:
        raise _CannotRun("alert.json names no usable ecosystem or package")
    folder = _folder(alert)
    if ecosystem != "npm":
        return None
    facts = _triage_facts(run)
    if facts is None:
        raise _CannotRun("the run has no usable triage (no triage_rendered event)")
    advisories = alert.get("advisories")
    patched = [a.get("patched") for a in advisories if isinstance(a, dict)] if isinstance(advisories, list) else []
    fork = _blob_text(repo, str(run.state.get("base_sha") or ""), _join(folder, "package.json"))
    rule = rule_for(ecosystem, facts, fork, package, patched)
    return None if rule is None else (rule, folder)


def _triage_facts(run: Run) -> Mapping | None:
    """The facts of the last `triage_rendered` event; None when there is none."""
    triage = next((e for e in reversed(run.events.read()) if e["type"] == "triage_rendered"), {})
    facts = triage.get("facts")
    return facts if isinstance(facts, Mapping) else None


def _pin_line(cfg: Config | None, run: Run, alert: Mapping, pushed_tree: str) -> str:
    """The first line that holds. The parent is the triage's model text, so it and the pin are inline code: a bare
    `@name` would mention a GitHub user. Each is cleaned on its own, because cleaning the whole line could cut off the
    closing backtick of a long one."""
    ecosystem = alert.get("ecosystem")
    if ecosystem != "npm":
        return f"Pin: not checked ({ecosystem if ecosystem in vuln.ECOSYSTEMS else 'unknown'})"
    if cfg is not None and cfg.vuln.transitive_pin == "off":
        return "Pin: not checked (switched off)"
    unchecked = "Pin: not re-checked on the pushed head"
    worktree = str(run.state.get("worktree") or "")
    if not worktree:
        return unchecked
    try:
        found = _rule(run, alert, Path(worktree))
    except (_CannotRun, *_GIT_ERRORS):
        return unchecked
    if found is None:
        return "Pin: not required (direct dependency)"
    mode = found[0].mode
    passed = last_passed(run.events.read(), pushed_tree)
    if passed is None or passed.get("mode") != mode:
        return unchecked
    if mode != "required":
        return f"Pin: not required ({'minor' if mode == 'optional' else 'major'} bump)"
    pin = vuln_pr.code(clean_fact(f"{passed['fields'][0]} = {passed['version']}"))
    parent = clean_fact(str((_triage_facts(run) or {}).get("parent") or ""))[:vuln_pr.TARGET_MAX]
    via = ""
    if parent.replace("`", "").strip() and parent != "none":
        via = f"; via {vuln_pr.code(parent)}, from the triage"
    return f"Pin: {pin} (not listed in the root package.json{via})"


def _require_standalone(run: Run, repo: Path, folder: str) -> None:
    """`_CannotRun` unless the fork commit has a `package.json` in `folder` that no workspace above it owns."""
    sha = str(run.state.get("base_sha") or "")
    manifest = _join(folder, "package.json")
    listed = gitops.verified_tree_paths(repo, sha)
    if listed is None:
        raise _CannotRun(f"{_shown(manifest)}: the tree at the fork commit cannot be listed")
    paths = set(listed)
    if manifest not in paths:
        raise _CannotRun(f"there is no {_shown(manifest)} at the fork commit")
    parts = PurePosixPath(folder).parts
    above = ["/".join(parts[:depth]) for depth in range(len(parts))]
    manifests = {path: _blob_text(repo, sha, path)
                 for path in (_join(a, "package.json") for a in above) if path in paths}
    pnpm = {a for a in above if _join(a, "pnpm-workspace.yaml") in paths}
    if owner := workspace_owner(folder, manifests, pnpm):
        raise _CannotRun(f"{_shown(owner)} at the fork commit makes {_shown(folder)} part of a workspace, or cannot "
                         "be read")


def _comparison_sha(run: Run) -> str:
    """The last merged target tip the run recorded, else its fork commit; a session can't move either."""
    synced = [str(e["target"]) for e in run.events.read()
              if e["type"] in ("base_synced", "auto_merge_synced") and e.get("target")]
    return synced[-1] if synced else str(run.state.get("base_sha") or "")


def _join(folder: str, name: str) -> str:
    return f"{folder}/{name}" if folder else name


def _shown(path: str) -> str:
    return path if len(path) <= _MAX_PATH_CHARS else f"{path[:_MAX_PATH_CHARS]}..."


def _decoded(data: bytes | None) -> str | None:
    try:
        return None if data is None else data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _blob_text(repo: Path, sha: str, path: str) -> str | None:
    return _decoded(gitops.read_blob(repo, sha, path, MANIFEST_MAX))


def _head_text(worktree: Path, folder: str) -> str | None:
    """The work tree's `package.json` in `folder`; None when it is missing, unreadable, or behind a symlink."""
    path = Path(worktree)
    try:
        for part in PurePosixPath(folder).parts:
            path = path / part
            if path.is_symlink():
                return None
        return _decoded(safeio.read_bytes(path / "package.json", MANIFEST_MAX))
    except (ValueError, OSError):  # `safeio.SymlinkRefused` is an OSError
        return None


def _tree_or_empty(worktree: Path) -> str:
    try:
        return snapshot(worktree)
    except _GIT_ERRORS:
        return ""
