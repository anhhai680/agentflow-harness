"""The worktree cleanup's one check: remove a finished run's git worktree once its pull request merged.

`clean` gathers the facts `worktree_cleanup.verdict` needs (the run's lock, the recorded path, git, `gh`) and acts
on the verdict. Every trigger (the merge, the sweep, an archive) calls this one function.

What it never does: fetch, delete a branch or a shelf ref, touch a path other than the one the run recorded (and
only when that is the run's own path under `worktrees_root`), follow a symlink, or raise. A tree it cannot prove
merged, pushed and clean is kept, and each look records one event the board and `status` read.
"""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path

from agentflow import auto_merge, config_trust, forge, integrations, platform_compat
from agentflow import worktree_cleanup as wc
from agentflow.claims import one_line
from agentflow.forge import HostError
from agentflow.config import Config, worktrees_root
from agentflow.gitops import (
    GitError,
    dirty_paths,
    head,
    is_ancestor,
    remove_worktree,
    tree_bytes,
    worktree_paths,
)
from agentflow.events import parse_iso
from agentflow.state import ENGINE_PIPELINES, Run, list_runs, runs_root

SIZE_MAX_ENTRIES = 200_000  # `tree_bytes` gives up past this many entries: the size is then not recorded
SWEEP_GH_MAX = 5  # the `gh pr view` reads one sweep pass makes; the rest wait for a later pass
LOCK_NAME = "worktree_cleanup.lock"  # under the runs root: held by a sweep pass


def clean(cfg: Config, repo: Path, run: Run, trigger: str, read_gh: bool) -> str:
    """Check `run`'s worktree and remove it when `worktree_cleanup.verdict` says so. Returns the reason of the event
    recorded (`worktree_removed` or `worktree_kept`), or "" when it recorded none. `trigger` is "after_merge", "sweep" or
    "archived". `read_gh=False` decides from the run's own log only. Never raises."""
    try:
        return _clean(cfg, Path(repo), run, trigger, read_gh)
    except Exception as exc:  # the cleanup is advice: a bug in it must never fail a run
        try:
            run.emit("worktree_kept", reason=wc.ERROR, trigger=trigger, detail=one_line(f"{type(exc).__name__}: {exc}"))
        except Exception:
            return wc.ERROR
        return wc.ERROR


def _other_gitlab(cfg: Config, run: Run) -> bool:
    """Whether the run's forge and the pack's differ and one of them is GitLab: the pack's GitLab connection is not
    asked about another host's pull request, nor another host about a merge request."""
    forges = {cfg.hosts.forge, config_trust.run_hosts(run).forge}
    return len(forges) > 1 and not forges.isdisjoint(integrations.GITLAB_KINDS)


def _candidate(cfg: Config, run: Run) -> bool:
    """Whether the run is one whose worktree this cleanup may look at."""
    state = run.state
    return bool(
        cfg.project.cleanup_worktree_on_merge
        and not _other_gitlab(cfg, run)
        and state.get("pipeline") not in ENGINE_PIPELINES
        and state.get("status") == "done"
        and state.get("pr_url")
        and state.get("worktree")
        and not state.get("worktree_removed")
    )


def _clean(cfg: Config, repo: Path, run: Run, trigger: str, read_gh: bool) -> str:
    if not _candidate(cfg, run):
        return ""
    lock = run.lock()
    try:
        if not lock.acquire():
            return _runner_live(run, trigger)
        run.refresh()  # another trigger may have removed the tree while this one waited
        if not _candidate(cfg, run):
            return ""
        return _check(cfg, repo, run, trigger, read_gh)
    finally:
        lock.release()


def _runner_live(run: Run, trigger: str) -> str:
    kept = [e for e in run.events.read() if e.get("type") == "worktree_kept"]
    if not kept or kept[-1].get("reason") != wc.RUNNER_LIVE:
        run.emit("worktree_kept", reason=wc.RUNNER_LIVE, trigger=trigger)
    return wc.RUNNER_LIVE


def _keep(run: Run, reason: str, trigger: str, **extra: object) -> str:
    run.emit("worktree_kept", reason=reason, trigger=trigger, **{k: v for k, v in extra.items() if v is not None})
    return reason


def _check(cfg: Config, repo: Path, run: Run, trigger: str, read_gh: bool) -> str:
    recorded = str(run.state["worktree"])
    path = Path(recorded)
    expected = str((worktrees_root(cfg, repo) / run.id).resolve())
    main_checkout = path.resolve() == repo.resolve()
    symlink = path.is_symlink() or str(path.resolve()) != recorded
    exists = path.is_dir()
    path_ok = recorded == expected and not symlink and not main_checkout
    base = {
        "lock_held": True,
        "recorded": recorded,
        "expected": expected,
        "main_checkout": main_checkout,
        "symlink": symlink,
        "exists": exists,
    }
    if not path_ok or not exists:  # nothing needs git or gh: the path decides
        return _act(repo, run, trigger, wc.verdict(wc.Facts(**base)), recorded, None, None)

    try:
        registered: bool | None = recorded in worktree_paths(repo)
    except GitError:
        registered = None

    events = run.events.read()
    pr_state: str | None
    pr_head: str | None
    detail = None
    known = wc.known_merge(events)
    if known is not None:
        pr_state, pr_head = known
    elif read_gh:
        try:
            merge = forge.for_repo(repo, cfg).pr_merge_state(repo, str(run.state["pr_url"]))
            pr_state, pr_head = merge.state, merge.head
        except HostError as exc:
            pr_state, pr_head, detail = None, None, one_line(exc)
    else:
        return ""

    dirty = tree_head = ancestor = None
    if pr_state == "MERGED":
        try:
            dirty = tuple(dirty_paths(path))
        except (GitError, OSError):
            dirty = None
        try:
            tree_head = head(path)
        except (OSError, subprocess.SubprocessError):  # `head` lets a failed `git rev-parse` escape as such
            tree_head = None
        if tree_head and pr_head and tree_head != pr_head:
            ancestor = is_ancestor(repo, tree_head, pr_head)

    verdict = wc.verdict(
        wc.Facts(
            **base,
            registered=registered,
            pr_state=pr_state,
            pr_head=pr_head,
            dirty=dirty,
            tree_head=tree_head,
            ancestor=ancestor,
        )
    )
    return _act(repo, run, trigger, verdict, recorded, pr_state, pr_head, dirty=dirty, detail=detail)


def _act(
    repo: Path,
    run: Run,
    trigger: str,
    verdict: wc.Verdict,
    recorded: str,
    pr_state: str | None,
    pr_head: str | None,
    dirty: tuple[str, ...] | None = None,
    detail: str | None = None,
) -> str:
    """Record a keep, or remove the tree and record what was confirmed."""
    known = {"pr_state": pr_state, "head": pr_head}
    if verdict.action == "keep":
        count = len(dirty) if verdict.reason == wc.DIRTY and dirty else None
        return _keep(run, verdict.reason, trigger, **known, count=count,
                     detail=detail if verdict.reason == wc.GH_FAILED else None)
    path = Path(recorded)
    freed = 0 if verdict.reason == wc.MISSING else tree_bytes(path, SIZE_MAX_ENTRIES)
    remove_worktree(repo, path)
    try:
        gone = not path.exists() and recorded not in worktree_paths(repo)
    except GitError:
        gone = False
    if not gone:
        return _keep(run, wc.REMOVE_FAILED, trigger, **known)
    run.emit("worktree_removed", path=recorded, reason=verdict.reason, trigger=trigger, freed_bytes=freed)
    return verdict.reason


# --------------------------------------------------------------------------- the triggers


def after_turn(cfg: Config, run: Run) -> None:
    """The run's own merge: when the turn that just ended left the run `done` and it merged its pull request itself,
    remove its tree, deciding from its own log (no `gh`). Never throttled, never raises."""
    try:
        if run.refresh()["status"] == "done" and auto_merge.merged_here(run.events.read()):
            clean(cfg, Path(run.repo), run, "after_merge", read_gh=False)
    except Exception:  # the cleanup is advice: the sweep is the second try
        pass


def _kept_at(events: list[dict]) -> datetime | None:
    last = None
    for ev in events:
        if isinstance(ev, dict) and ev.get("type") == "worktree_kept":
            last = ev
    return parse_iso(last.get("ts")) if last else None


def sweep(cfg: Config, repo: Path, now: datetime | None = None) -> list[str]:
    """One pass over the finished lane runs of `repo` whose tree is still there: look at each one that is due (a
    run never looked at, or one kept `wc.CHECK_EVERY_S` ago), never-checked runs first, then the longest kept.
    A run whose log knows its merge is decided from the log; the others read `gh`, at most `SWEEP_GH_MAX` per
    pass. One pass at a time per repository (`runs/worktree_cleanup.lock`; another pass holding it ends this one
    at once). Returns the ids of the runs whose tree it removed. Never raises."""
    if not cfg.project.cleanup_worktree_on_merge:
        return []
    try:
        path = runs_root(Path(repo)) / LOCK_NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            try:
                platform_compat.lock(handle, blocking=False)
            except OSError:
                return []
            try:
                return _sweep(cfg, Path(repo), now or datetime.now(UTC))
            finally:
                platform_compat.unlock(handle)
    except Exception:  # a sweep that cannot run is tried again at the next tick
        return []


def _sweep(cfg: Config, repo: Path, now: datetime) -> list[str]:
    never = datetime.min.replace(tzinfo=UTC)
    due: list[tuple[tuple[int, datetime, str], Run, list[dict]]] = []
    for run in list_runs(repo):
        if not _candidate(cfg, run):
            continue
        events = run.events.read()
        if not wc.due(events, now):
            continue
        kept = _kept_at(events)
        due.append(((0, never, run.id) if kept is None else (1, kept, run.id), run, events))
    due.sort(key=lambda row: row[0])

    removed: list[str] = []
    reads = 0
    for _, run, events in due:
        known = wc.known_merge(events) is not None
        if not known:
            if reads >= SWEEP_GH_MAX:
                continue
            reads += 1
        if clean(cfg, repo, run, "sweep", read_gh=not known) in wc.REMOVED_REASONS:
            removed.append(run.id)
    return removed
