"""The worktree cleanup's one check: remove a finished run's git worktree once its pull request merged.

`clean` gathers the facts `worktree_cleanup.verdict` needs (the run's lock, the recorded path, git, `gh`) and acts
on the verdict. Every trigger (the merge, the sweep, an archive) calls this one function.

What it never does: fetch, delete a branch or a shelf ref, touch a path other than the one the run recorded (and
only when that is the run's own path under `worktrees_root`), follow a symlink, or raise. A tree it cannot prove
merged, pushed and clean is kept, and each look records one event the board and `status` read.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from agentflow import worktree_cleanup as wc
from agentflow.claims import one_line
from agentflow.config import Config, worktrees_root
from agentflow.gitops import (
    GhError,
    GitError,
    dirty_paths,
    head,
    is_ancestor,
    pr_merge_state,
    remove_worktree,
    tree_bytes,
    worktree_paths,
)
from agentflow.state import ENGINE_PIPELINES, Run

SIZE_MAX_ENTRIES = 200_000  # `tree_bytes` gives up past this many entries: the size is then not recorded


def clean(cfg: Config, repo: Path, run: Run, trigger: str, read_gh: bool) -> str:
    """Check `run`'s worktree and remove it when `worktree_cleanup.verdict` says so. Returns the reason of the event
    recorded (`worktree_removed` or `worktree_kept`), or "" when it recorded none. `trigger` is "merge", "sweep" or
    "archived". `read_gh=False` decides from the run's own log only. Never raises."""
    try:
        return _clean(cfg, Path(repo), run, trigger, read_gh)
    except Exception as exc:  # the cleanup is advice: a bug in it must never fail a run
        try:
            run.emit("worktree_kept", reason=wc.ERROR, trigger=trigger, detail=one_line(f"{type(exc).__name__}: {exc}"))
        except Exception:
            return wc.ERROR
        return wc.ERROR


def _candidate(cfg: Config, state: dict) -> bool:
    """Whether the run is one whose worktree this cleanup may look at."""
    return bool(
        cfg.project.cleanup_worktree_on_merge
        and state.get("pipeline") not in ENGINE_PIPELINES
        and state.get("status") == "done"
        and state.get("pr_url")
        and state.get("worktree")
        and not state.get("worktree_removed")
    )


def _clean(cfg: Config, repo: Path, run: Run, trigger: str, read_gh: bool) -> str:
    if not _candidate(cfg, run.state):
        return ""
    lock = run.lock()
    try:
        if not lock.acquire():
            return _runner_live(run, trigger)
        run.refresh()  # another trigger may have removed the tree while this one waited
        if not _candidate(cfg, run.state):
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
            merge = pr_merge_state(repo, str(run.state["pr_url"]))
            pr_state, pr_head = merge.state, merge.head
        except GhError as exc:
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
