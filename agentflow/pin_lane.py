"""The runner's reads and stops for the `resolutions` pin of a transitive npm patch bump; `transitive_pin` holds the
rules.

The check runs after a clean probe at `patch` (a refusal goes to the step's fix loop) and at `advisory_green` (a
refusal stops for a person), and `recheck` is the audit's and each later push's door to it. A check that can't run
never passes: it stops for a person, and approving the stop only runs it again. Each verdict is one `pin_checked`
event, bound to the tree it read. Direct or transitive is read at the run's fork commit; the pins it compares with are
the merge base's. In a batch run (`vuln_batch`) one check covers every kept target, each in its own manifest's folder,
and passes only when all of them do. Each folder that holds an npm target, a direct dependency's and a major's
included, is also checked by `pin_folders`, one `workspace` row each in that event. The work tree's `package.json` is
untrusted: it is never read through a symlink, and nothing is written."""

from __future__ import annotations

import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

from agentflow import gitops, pin_folders, safeio, vuln, vuln_batch, vuln_pr
from agentflow.gates import GateResult
from agentflow.gitops import GitError
from agentflow.guards import snapshot
from agentflow.hitl import clean_fact, raise_hitl
from agentflow.transitive_pin import (
    CANNOT_RUN,
    MANIFEST_MAX,
    OK,
    REFUSED,
    REQUIRED,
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
_UNCHECKED = "not re-checked on the pushed head"  # the `Pin:` line's


class _CannotRun(Exception):
    """The check can't be made. Its text is the reason: one line, bounded."""


class _Row(NamedTuple):
    """The verdict on one target; `mode` is "" when it got no rule."""

    package: str
    manifest: str
    mode: str
    verdict: Verdict


def current_rule(cfg: Config, run: Run) -> PinRule | None:
    """The run's pin rule: a `required` one if any kept target has one, else the first. None when nothing is checked,
    before the triage, and where the alert can't decide."""
    worktree = str(run.state.get("worktree") or "")
    if not worktree or not _applies(cfg, run):
        return None
    try:
        found = _rules(run, _targets(run, _alert(run)), Path(worktree))
    except (_CannotRun, *_GIT_ERRORS):
        return None
    rules = [ruled[0] for _, ruled in found if not isinstance(ruled, Verdict)]
    return next((rule for rule in rules if rule.mode == REQUIRED), rules[0] if rules else None)


def run_check(cfg: Config, run: Run, worktree: Path, key: str) -> Verdict | None:
    """Check the work tree's `package.json` of each target, and each npm folder, and record one `pin_checked`; None,
    with no event, when there is neither a pin rule nor an npm folder."""
    if not _applies(cfg, run):
        return None
    batch, package, tree = False, "", ""
    rows: list[_Row] = []
    workspace: list[dict] = []
    verdict = None
    try:
        alert = _alert(run)
        batch = vuln_batch.is_batch(alert)
        package = "" if batch else _package(alert)
        targets = _targets(run, alert)
        found, folders = _rules(run, targets, worktree), _npm_folders(targets)
        if not found and not folders:
            return None
        tree = snapshot(worktree)  # before a manifest is read: the verdicts are about this tree or a later one
        rows, workspace = _judged(run, worktree, tree, found, folders)
    except (_CannotRun, *_GIT_ERRORS) as exc:
        verdict = _cannot_run(exc)
    verdict = verdict or (_overall(rows) if batch or not rows else rows[0].verdict)
    if verdict.status == OK and (failed := pin_folders.failure(workspace)):  # the pin's own failure comes first
        verdict = Verdict(failed.status, failed.reason, verdict.fields, verdict.version)
    modes = [row.mode for row in rows if row.mode]
    mode = REQUIRED if REQUIRED in modes else next(iter(modes), "")
    each = {"targets": [_event_row(row) for row in rows]} if batch else {}
    run.emit("pin_checked", key=key, ok=verdict.status == OK, status=verdict.status,
             tree=tree or _tree_or_empty(worktree), package=package, mode=mode, fields=list(verdict.fields),
             version=verdict.version, reason=verdict.reason, workspace=workspace, **each)
    return verdict


def go_on(cfg: Config, run: Run, key: str, verdict: Verdict | None, refused_kind: str) -> bool:
    """True when `verdict` lets the run go on; else raise its stop: `refused_kind` for a refusal, `blocked` for a
    check that can't run. A `blocked` one is for a person only."""
    if verdict is None or verdict.status == OK:
        return True
    refused = verdict.status == REFUSED
    kind = refused_kind if refused else "blocked"
    what = "refused package.json or pnpm-workspace.yaml" if refused else "cannot run"
    raise_hitl(cfg, run, kind, key, f"The transitive pin check {what}: {verdict.reason}. {WAYS_OUT}",
               human_only=kind == "blocked")
    return False


def recheck(cfg: Config, run: Run, worktree: Path, key: str) -> bool:
    """The check before a push (the audit, each later push): True to go on, False when a stop was raised."""
    return go_on(cfg, run, key, run_check(cfg, run, worktree, key), "gate_failed")


def unproven(events: Sequence[Mapping], tree: str) -> bool:
    """Whether the audit has to check `tree`: no check passed on it, or the one that did was made by an engine that
    did not check the folders."""
    passed = last_passed(events, tree)
    return passed is None or "workspace" not in passed


def pr_lines(cfg: Config | None, run: Run, pushed_tree: str) -> list[str]:
    """The `Pin:` line of the pull request, then the `Workspace pins:` line of a check that passed on `pushed_tree`,
    the last of its Security advisory section; [] for a run with no readable alert. A batch run has a `Pin:` line for
    each kept npm target, naming it. A pin, or "not required" for its bump, shows only when the last check on
    `pushed_tree` passed under the rule's mode. With no `cfg` the line never says "switched off"."""
    try:
        alert = _alert(run)
    except _CannotRun:
        return []
    passed = last_passed(run.events.read(), pushed_tree) or {}
    folders = pin_folders.pr_lines(passed.get("workspace") or [])
    if not vuln_batch.is_batch(alert):
        return [_pin_line(cfg, run, alert, _triage_facts(run), pushed_tree), *folders]
    try:
        targets = _targets(run, alert)
    except _CannotRun:
        return [f"Pin: {_UNCHECKED}"]
    lines = [_pin_line(cfg, run, target, facts, pushed_tree, batch=True)
             for target, facts in targets if target.get("ecosystem") == "npm"]
    return (lines or ["Pin: not checked (no npm target)"]) + folders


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


def _targets(run: Run, alert: Mapping) -> list[tuple[Mapping, Mapping | None]]:
    """(a target as `alert.json` names it, its triage facts) for each one to check: the alert itself, or in a batch
    run each kept target with its row of the last triage."""
    if not vuln_batch.is_batch(alert):
        return [(alert, _triage_facts(run))]
    try:
        kept = vuln_batch.standing(alert, run.events.read()).kept
    except vuln.AlertError as exc:
        raise _CannotRun("alert.json names no usable targets") from exc
    rows = _last_triage(run).get("targets")
    facts = {(row.get("ecosystem"), row.get("package"), row.get("manifest")): row.get("facts")
             for row in (rows if isinstance(rows, list) else []) if isinstance(row, Mapping)}
    return [(target.row(), found if isinstance(found := facts.get(target.key), Mapping) else None) for target in kept]


def _npm_folders(targets: list[tuple[Mapping, Mapping | None]]) -> dict[str, list[tuple[str, Mapping | None]]]:
    """The (package, facts) of the npm targets of each folder, a direct dependency's too. A target with no usable
    package or manifest path is left to `_rules`, which says why it can't be checked."""
    folders: dict[str, list[tuple[str, Mapping | None]]] = {}
    for target, facts in targets:
        if target.get("ecosystem") != "npm" or not _package(target):
            continue
        try:
            folder = _folder(target)
        except _CannotRun:
            continue
        folders.setdefault(folder, []).append((_package(target), facts))
    return folders


def _rules(run: Run, targets: list[tuple[Mapping, Mapping | None]],
           repo: Path) -> list[tuple[Mapping, tuple[PinRule, str] | Verdict]]:
    """Each of `targets` that has a pin rule, with its (rule, folder), or with the verdict that says why it has
    none."""
    found: list[tuple[Mapping, tuple[PinRule, str] | Verdict]] = []
    for target, facts in targets:
        try:
            ruled: tuple[PinRule, str] | Verdict | None = _rule(run, target, facts, repo)
        except (_CannotRun, *_GIT_ERRORS) as exc:
            ruled = _cannot_run(exc)
        if ruled is not None:
            found.append((target, ruled))
    return found


def _rule(run: Run, alert: Mapping, facts: Mapping | None, repo: Path) -> tuple[PinRule, str] | None:
    """(the rule, the manifest's folder) of one target, or None for a package nothing is checked for."""
    ecosystem, package = alert.get("ecosystem"), _package(alert)
    if ecosystem not in vuln.ECOSYSTEMS or not package:
        raise _CannotRun("alert.json names no usable ecosystem or package")
    folder = _folder(alert)
    if ecosystem != "npm":
        return None
    if facts is None:
        raise _CannotRun("the run has no usable triage (no triage_rendered event)")
    advisories = alert.get("advisories")
    patched = [a.get("patched") for a in advisories if isinstance(a, dict)] if isinstance(advisories, list) else []
    fork = _blob_text(repo, str(run.state.get("base_sha") or ""), _join(folder, "package.json"))
    rule = rule_for(ecosystem, facts, fork, package, patched)
    return None if rule is None else (rule, folder)


def _judged(run: Run, worktree: Path, tree: str, found: list[tuple[Mapping, tuple[PinRule, str] | Verdict]],
            folders: Mapping[str, list[tuple[str, Mapping | None]]]) -> tuple[list[_Row], list[dict]]:
    """The verdict on each of `found`, then the `workspace` row of each of `folders`, whose files are read once. The
    other rules of the same folder are `check`'s `also`, so an entry one rule lets pass is judged by its own."""
    ruled = [r for _, r in found if not isinstance(r, Verdict)]
    ruled_in = {folder: {rule.package for rule, theirs in ruled if theirs == folder} for folder in folders}
    targets = {folder: pin_folders.targets_of(mine) for folder, mine in folders.items()}
    read = {folder: _read_folder(run, worktree, tree, folder, standalone=bool(ruled_in[folder])) for folder in folders}
    rows = []
    for target, mine in found:
        mode, verdict = "", mine
        if not isinstance(mine, Verdict):
            rule, folder = mine
            mode, verdict = rule.mode, read[folder]
            if not isinstance(verdict, Verdict):
                texts, workspace = verdict
                unruled = {p: v for p, v in targets[folder].versions.items() if p not in ruled_in[folder]}
                verdict = check(rule, *texts, ruled_in[folder] - {rule.package},
                                pin_folders.copies(workspace, unruled))
        rows.append(_Row(_package(target), str(target.get("manifest") or ""), mode, verdict))
    judged = []
    for folder, got in read.items():
        verdict, keys = (got, 0) if isinstance(got, Verdict) else pin_folders.judge(got[1], *got[0], targets[folder])
        judged.append(pin_folders.row(folder, verdict, keys))
    return rows, judged


def _read_folder(run: Run, worktree: Path, tree: str, folder: str, *,
                 standalone: bool) -> tuple[tuple[str | None, str | None], pin_folders.Workspace] | Verdict:
    """`folder`'s `package.json` texts and workspace file, or why they can't be judged."""
    texts = _manifests(run, worktree, folder, standalone=standalone)
    if isinstance(texts, Verdict):
        return texts
    try:
        return texts, pin_folders.read(worktree, folder, comparison_sha(run), tree)
    except _GIT_ERRORS as exc:
        return _cannot_run(exc)


def _manifests(run: Run, worktree: Path, folder: str, *,
               standalone: bool) -> tuple[str | None, str | None] | Verdict:
    """The texts of `folder`'s `package.json` in the work tree and at the merge base, or why they can't be judged.
    `standalone`, for a folder with a pin rule, also refuses one that a workspace above it owns."""
    try:
        if standalone:
            _require_standalone(run, worktree, folder)
        base = _blob_text(worktree, comparison_sha(run), _join(folder, "package.json"))
    except (_CannotRun, *_GIT_ERRORS) as exc:
        return _cannot_run(exc)
    return _head_text(worktree, folder), base


def _cannot_run(exc: Exception) -> Verdict:
    reason = str(exc) if isinstance(exc, _CannotRun) else f"git could not read the repository ({type(exc).__name__})"
    return Verdict(CANNOT_RUN, reason)


def _overall(rows: list[_Row]) -> Verdict:
    """A batch run's verdict: the first refusal, else the first check that can't run, else ok."""
    failed = (next((r for r in rows if r.verdict.status == REFUSED), None)
              or next((r for r in rows if r.verdict.status != OK), None))
    if failed is None:
        return Verdict(OK)
    return Verdict(failed.verdict.status, f"{failed.package} in {_shown(failed.manifest)}: {failed.verdict.reason}")


def _event_row(row: _Row) -> dict:
    return {"package": row.package, "manifest": row.manifest, "ok": row.verdict.status == OK,
            "status": row.verdict.status, "mode": row.mode, "fields": list(row.verdict.fields),
            "version": row.verdict.version, "reason": row.verdict.reason}


def _last_triage(run: Run) -> Mapping:
    return next((e for e in reversed(run.events.read()) if e["type"] == "triage_rendered"), {})


def _triage_facts(run: Run) -> Mapping | None:
    """The facts of the last `triage_rendered` event; None when there is none."""
    facts = _last_triage(run).get("facts")
    return facts if isinstance(facts, Mapping) else None


def _pin_line(cfg: Config | None, run: Run, alert: Mapping, facts: Mapping | None, pushed_tree: str, *,
              batch: bool = False) -> str:
    """The first line that holds for one target; `batch` names it. The parent is the triage's model text, so it and the
    pin are inline code: a bare `@name` would mention a GitHub user. Each is cleaned on its own, because cleaning the
    whole line could cut off the closing backtick of a long one."""
    who = "Pin: "
    if batch:
        package, path = (vuln_pr.code(clean_fact(str(alert.get(k) or ""))) for k in ("package", "manifest"))
        who = f"Pin: {package} in {path}: "
    ecosystem = alert.get("ecosystem")
    if ecosystem != "npm":
        return f"{who}not checked ({ecosystem if ecosystem in vuln.ECOSYSTEMS else 'unknown'})"
    if cfg is not None and cfg.vuln.transitive_pin == "off":
        return f"{who}not checked (switched off)"
    worktree = str(run.state.get("worktree") or "")
    if not worktree:
        return who + _UNCHECKED
    try:
        found = _rule(run, alert, facts, Path(worktree))
    except (_CannotRun, *_GIT_ERRORS):
        return who + _UNCHECKED
    if found is None:
        return f"{who}not required (direct dependency)"
    mode = found[0].mode
    passed = last_passed(run.events.read(), pushed_tree)
    if passed is not None and batch:  # the event holds a row per target
        passed = next((row for row in passed.get("targets") or []
                       if (row.get("package"), row.get("manifest")) == (alert.get("package"), alert.get("manifest"))),
                      None)
    if passed is None or passed.get("mode") != mode:
        return who + _UNCHECKED
    if mode != "required":
        return f"{who}not required ({'minor' if mode == 'optional' else 'major'} bump)"
    pin = vuln_pr.code(clean_fact(f"{passed['fields'][0]} = {passed['version']}"))
    parent = clean_fact(str((facts or {}).get("parent") or ""))[:vuln_pr.TARGET_MAX]
    via = ""
    if parent.replace("`", "").strip() and parent != "none":
        via = f"; via {vuln_pr.code(parent)}, from the triage"
    return f"{who}{pin} (not listed in the root package.json{via})"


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


def comparison_sha(run: Run) -> str:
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
