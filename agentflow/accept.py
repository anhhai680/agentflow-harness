"""Find the commits a person made in a run's work tree, and record that they accept them (`commits_accepted`).

`find` lists them over the whole run, from its fork commit to `HEAD`, by the rule `foreign_commits` uses before the
push, so a commit buried under later runner commits is listed too. `accept` takes them all, for the one `HEAD` the
person named, after a fetch of the target branch; `accept_rules` says who may and what may not be. Git output is data:
it is read with `HARDENED` and `-z`, and control characters are removed from what a refusal prints."""

from __future__ import annotations

import math
import os
import shlex
import subprocess
from collections.abc import Callable, Collection
from dataclasses import replace
from pathlib import Path

from agentflow import accept_rules, hitl, vuln
from agentflow.accept_rules import Commit, Found
from agentflow.artifacts import NotFound
from agentflow.commit_checks import HEAD_FIELDS, runner_head, unrecorded
from agentflow.conditions import forbidden_plan_files
from agentflow.config import Config
from agentflow.events import lock_state, parse_iso
from agentflow.gitops import GitError, fetch_remote_branch, head, merge_base, read_blob, remote_branch_sha
from agentflow.guards import HARDENED, check_message, path_matches
from agentflow.plan_view import PLAN_MAX_BYTES, run_plan
from agentflow.run_control import live_agents
from agentflow.sources import parse_plan_text
from agentflow.state import ENGINE_PIPELINES, Run

__all__ = ["Refused", "accept", "find", "holds_any", "offer", "refuse_unaccepted", "rerun_stale"]


class Refused(hitl.NotWaiting):
    """These commits are not accepted: the message says why and what to do."""


def _spot(run: Run) -> tuple[Path, str] | None:
    """`(work tree, fork commit)` of a run whose commits a person can accept, or None."""
    state = run.refresh()
    worktree, base = state.get("worktree"), state.get("base_sha")
    if state.get("pipeline") in ENGINE_PIPELINES or not worktree or not base or not Path(worktree).is_dir():
        return None
    return Path(worktree), str(base)


def _read(worktree: Path, *args: str) -> str:
    proc = subprocess.run(["git", *HARDENED, *args], cwd=worktree, capture_output=True, check=False)
    if proc.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed: {proc.stderr.decode('utf-8', errors='replace').strip()}")
    return proc.stdout.decode("utf-8", errors="replace")


def _sessions(run: Run) -> list[tuple[int, float]]:
    """`(start, end)` in epoch seconds of each agent session of the run; an unfinished one has no end."""
    found = []
    for row in [*run.state.get("exited", []), *run.state.get("agents", {}).values()]:
        start, end = parse_iso(row.get("started_at")), parse_iso(row.get("exited_at"))
        if start is not None:
            found.append((int(start.timestamp()), end.timestamp() if end else math.inf))  # git dates are whole seconds
    return found


def _commit(worktree: Path, sha: str, sessions: list[tuple[int, float]]) -> Commit:
    shown = _read(worktree, "log", "-1", "--no-show-signature", "--encoding=UTF-8", "--format=%an%x00%ct%x00%s%x00%B",
                  sha)
    author, date, subject, message = shown.split("\0", 3)
    try:
        when = int(date)
        in_session = any(start <= when <= end for start, end in sessions)
    except ValueError:  # a date no honest commit has: do not vouch for it
        in_session = True
    # `-c`: a merge lists only the files that differ from every parent, so what came from the target is left out
    names = _read(worktree, "diff-tree", "-r", "-c", "--root", "--no-commit-id", "--no-renames",
                  "--ignore-submodules=none", "--name-only", "-z", sha)
    return Commit(sha, author, subject, message, tuple(p for p in names.split("\0") if p), in_session)


def _matching(commits: tuple[Commit, ...], patterns: list[str]) -> tuple[str, ...]:
    paths = dict.fromkeys(p for c in commits for p in c.paths)
    return tuple(p for p in paths if any(path_matches(p, pattern) for pattern in patterns))


def _head_without(run: Run, worktree: Path, base: str, listed: set[str]) -> str | None:
    """The last head the runner recorded that has none of the `listed` commits in its history, or None."""
    recorded = [str(e[HEAD_FIELDS[e["type"]]]) for e in run.events.read()
                if e["type"] in HEAD_FIELDS and e.get(HEAD_FIELDS[e["type"]])]
    try:
        return next((s for s in reversed(recorded)
                     if listed.isdisjoint(_read(worktree, "rev-list", s, f"^{base}").split())), None)
    except GitError:
        return None


def _buried(worktree: Path, base: str, every: Collection[str], listed: set[str]) -> bool:
    """Whether a commit of the runner's (not among `every` unrecorded one) sits on top of one of the `listed` ones."""
    above = set(listed)
    for line in _read(worktree, "rev-list", "--topo-order", "--reverse", "--parents", "HEAD", f"^{base}").splitlines():
        sha, *parents = line.split()
        if not above.isdisjoint(parents):
            if sha not in every:
                return True
            above.add(sha)
    return False


def _asked(run: Run, cfg: Config, sha: str | None) -> set[str]:
    """The forbidden files an open plan task names, from the plan at `sha`, which `_head_without` chose (a commit cannot
    ask for its own files, and a runner commit on top of it holds its plan edit too). Empty when there is no such head
    or the plan cannot be read."""
    repo = Path(run.repo)
    try:
        path = run_plan(run, repo, cfg)["path"]
    except (NotFound, GitError, OSError, ValueError):
        return set()
    raw = read_blob(repo, sha, path, PLAN_MAX_BYTES) if sha and path else None
    if raw is None:
        return set()
    tasks = parse_plan_text(raw.decode("utf-8", errors="replace"))
    return {p.removeprefix("./") for paths in forbidden_plan_files(cfg, tasks).values() for p in paths}


def find(run: Run, cfg: Config) -> Found | None:
    """What a person would accept now, or None when the run holds no commit the runner did not record."""
    spot = _spot(run)
    if spot is None:
        return None
    worktree, base = spot
    every = unrecorded(run, worktree, base)
    if not every:
        return None
    tip = remote_branch_sha(worktree, cfg.project.fork_from)
    own = unrecorded(run, worktree, base, exclude=[tip]) if tip else every
    target = (merge_base(worktree, "HEAD", tip) or None) if len(own) < len(every) else None
    sessions = _sessions(run)
    commits = tuple(_commit(worktree, sha, sessions) for sha in reversed(own))
    forbidden = _matching(commits, cfg.guardrails.forbidden_paths)
    listed = {c.sha for c in commits}
    clean = _head_without(run, worktree, base, listed)
    asked = _asked(run, cfg, clean) if forbidden else set()
    return Found(head(worktree), runner_head(run) or base, commits, target, forbidden,
                 tuple(p for p in forbidden if p not in asked), branch=cfg.project.fork_from, back=clean or base,
                 buried=_buried(worktree, base, set(every), listed))


def offer(run: Run, cfg: Config) -> Found | None:
    """`find` after a fetch of the target branch, so what a person is shown is what `accept` takes. A failed fetch
    still lists; `accept` refuses then."""
    spot = _spot(run)
    if spot:
        fetch_remote_branch(spot[0], cfg.project.fork_from)
    return find(run, cfg)


def refuse_unaccepted(run: Run, cfg: Config, action: str) -> None:
    """Raise `Refused` with the command to run when `run` holds commits no one has accepted, for a surface that cannot
    ask (the dashboard). `action` is the dashboard's name for it; `pause`, `cancel` and `archive` continue nothing."""
    if action in ("pause", "cancel", "archive") or not holds_any(run) or lock_state(run.dir) != "idle":
        return
    found = find(run, cfg)
    if found is None:
        return
    verb, rest = action, []
    if action in ("approve", "reject"):
        waiting = run.state.get("waiting") or {}
        target = waiting.get("phase") if waiting.get("kind") == "phase_approval" else waiting.get("key")
        rest = [str(target or "<phase>")]
        if action == "reject":
            rest += ["--note", "<what to change>"]
    elif action == "done":
        verb, rest = "resume", ["--mark-done"]
    # no list was shown here, so no forbidden file is filled in: `accept` refuses and names each one
    raise Refused(f"{run.id} holds commits that are not accepted, which the dashboard cannot do. Run this in a "
                  f"terminal: {accept_rules.command(run.id, verb, replace(found, unasked=()), rest)}")


def holds_any(run: Run) -> bool:
    """Whether the run holds a commit the runner did not record; False where git cannot say. Needs no config."""
    spot = _spot(run)
    if spot is None:
        return False
    try:
        return bool(unrecorded(run, *spot))
    except GitError:
        return False


def rerun_stale(run: Run, cfg: Config) -> None:
    """Retry, as the runner, each step an accepted commit made stale (`accept_rules.stale_steps`). Not while a
    phase approval waits: an approval given after the retry settles its phase again, and the step would never rerun."""
    run.refresh()
    if (run.state.get("waiting") or {}).get("kind") == "phase_approval":
        return
    for key in accept_rules.stale_steps(cfg, run.state["steps"], run.events.read()):
        run.emit("step_retry", by="runner", key=key, reason="a person's commit was accepted")


def _shown(text: str) -> str:
    return "".join(ch if ch.isprintable() else "?" for ch in text)


def _refuse_live(run: Run, cfg: Config) -> None:
    run.refresh()
    if lock_state(run.dir) == "live":
        raise Refused(f"a runner is working on {run.id}: `agentflow pause {run.id}`, and accept once it stops")
    pids = live_agents(run, cfg)
    if pids:
        raise Refused(f"an agent of {run.id} is still running (pid {', '.join(map(str, pids))}): wait for it to "
                      "finish, then accept")


def accept(run: Run, cfg: Config, sha: str, by: str, forbidden_ok: Collection[str] = (),
           show: Callable[[Found], None] | None = None) -> dict:
    """Record `by`'s acceptance of every commit `find` lists at `HEAD` `sha`, and return the `commits_accepted` event.
    `forbidden_ok` names the forbidden files no plan task asked for that they accept too. `show` is handed what `HEAD`
    holds before its content is judged. `Refused` writes nothing."""
    problem = accept_rules.person_problem(by, os.environ)
    if problem:
        raise Refused(problem)
    spot = _spot(run)
    if spot is None:
        raise Refused(f"{run.id} has no work tree whose commits could be accepted: run this without --accept-commits")
    worktree, base = spot
    _refuse_live(run, cfg)
    branch = cfg.project.fork_from
    if not fetch_remote_branch(worktree, branch):  # a stale or moved origin/<branch> would pass for the target's own
        raise Refused(f"could not fetch origin/{branch}, so your commits cannot be told from the target's: check that "
                      "origin is reachable, then run this again")
    with run.locked():
        _refuse_live(run, cfg)
        now = head(worktree)
        if sha != now:
            raise Refused(f"HEAD is {now}, not {sha!r}: name the HEAD you accept in full (`--accept-commits {now}`), "
                          "after reading the commits it holds")
        known = runner_head(run) or base
        if merge_base(worktree, known, now) != known:
            raise Refused(f"the history was rewritten: HEAD does not descend from {known}, the last HEAD the runner "
                          f"recorded. Put it back with `git reset --keep {known}` in {worktree} (keep your work on "
                          "another branch first), then commit your fix on top")
        wave = accept_rules.open_wave(run.events.read())
        if wave:
            raise Refused(f"the wave {wave} is open, and giving a wave up restores its start tree, which would lose "
                          f"your commit: keep it on another branch, `git reset --keep {known}` in {worktree}, and "
                          "commit it again once the wave has closed")
        found = find(run, cfg)
        if found is None:
            raise Refused(f"{run.id} holds no commit of yours to accept: run this without --accept-commits")
        if found.head != sha:  # a commit that landed since the check above was never shown
            raise Refused(f"HEAD is {found.head}, not {sha}: a commit landed while accepting. Read it, then run this "
                          "again")
        if show:
            show(found)
        rejected = {c.sha: ", ".join(v.detail for v in bad) for c in found.commits
                    if (bad := check_message(cfg, c.message))}
        scanner = _matching(found.commits, vuln.run_forbidden(cfg, run))
        problem = accept_rules.content_problem(found, rejected, [_shown(p) for p in scanner])
        if problem:
            raise Refused(problem)
        yes = {p.removeprefix("./") for p in forbidden_ok}
        missing = [_shown(p) for p in found.unasked if p not in yes]
        if missing:
            flags = " ".join(f"--accept-forbidden {shlex.quote(p)}" for p in missing)
            raise Refused(f"no stop asked for these forbidden files, and an agent's edit can end up in your commit "
                          f"through `git add -A`: {', '.join(missing)}. Read their changes, then accept them by name "
                          f"(add {flags}), or take them out of your commits")
        key = str((run.state.get("waiting") or {}).get("key") or run.state.get("step") or "")
        return run.emit("commits_accepted", by=accept_rules.person_name(by), key=key, sha=now,
                        commits=[c.sha for c in found.commits],
                        paths=list(dict.fromkeys(p for c in found.commits for p in c.paths)),
                        forbidden=list(found.forbidden), target=found.target)
