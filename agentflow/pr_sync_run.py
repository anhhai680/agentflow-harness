"""`agentflow sync-prs`: one pass that keeps each finished run's ready pull request mergeable.

The rules are `pr_sync` (pure). This module acts on them. The pass takes `runs/pr_sync.lock` without waiting (a
second pass says so and leaves), reads the finished runs (`pr_sync.candidates`), asks GitHub about each one's pull
request and, for one GitHub calls conflicting whose head is the sha the runner pushed last, creates a `pr_sync`
record (an engine pipeline, so no phase of its own) and runs it to its end before the next one: a detached work
tree at the pull request's head, the lane's `finish` sync (the target merged in, the sync gates at the full tier,
a push of the sha, never a force), then the CI watch of the lane's `ci` step (a failing round gets a fix session and
a push, as in a run). The source run's own log is never written.

A `vuln` run's pull request is never synced or continued: the vuln probe and the other checks on its fix do not run
on a record's pushes, so the pass skips it (`vuln`) and a person resolves its conflict.

A stop is the record's: it waits in the inbox for `approve` or `reject`, and its work tree stays. A record that ends
`done`, `failed` or `cancelled` drops its work tree. Only a stop notifies a person (`raise_hitl`); a success is quiet.
`url` and the branch come only from the source run's own events and state: GitHub's `headRefName` is only compared.
"""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from . import forge, integrations, keepawake, pack, platform_compat, pr_sync, retro, run_cap, safeio, slots
from .agents import make_agents
from .conditions import make_ctx
from .config import PR_SYNC_PIPELINE, Config, Phase, Step, for_lane, worktrees_root
from .forge import HostError, MergeState
from .gitops import (
    add_detached_worktree,
    fetch_remote_branch,
    merge_in_progress,
    remote_branch_sha,
    remove_worktree,
)
from .hitl import EVENT_EXTRA_MAX, NotWaiting, raise_hitl
from .lanes import Executor
from .state import TERMINAL, Run, list_runs, runs_root
from .sync_lane import DEFAULT_ROUNDS, MERGEABLE_TRIES

LOCK_NAME = "pr_sync.lock"  # under the runs root: held by a pass, and waited for by a resume
PASS_FILE = Path("pr_sync") / "last_pass.json"  # under the state dir: what the last pass saw


# --------------------------------------------------------------------------- the pass lock


@contextmanager
def _pass_lock(repo: Path, *, blocking: bool) -> Iterator[bool]:
    """Hold `runs/pr_sync.lock` for the block. Yields False (holding nothing) when `blocking` is off and another
    holder has it."""
    path = runs_root(repo) / LOCK_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        try:
            platform_compat.lock(handle, blocking=blocking)
            held = True
        except OSError:
            held = False
        try:
            yield held
        finally:
            if held:
                platform_compat.unlock(handle)


def pass_running(repo: Path) -> bool:
    """Whether a pass holds the lock now: a try that releases it at once."""
    with _pass_lock(Path(repo), blocking=False) as held:
        return not held


# --------------------------------------------------------------------------- the last pass


def last_pass(repo: Path) -> dict | None:
    """What the last pass wrote (`{"at": iso, "prs": [...]}`), or None when there is none or it cannot be read."""
    raw = safeio.read_bytes(pack.state_dir(Path(repo)) / PASS_FILE, 1 << 20)
    if raw is None:
        return None
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        return None
    return data if isinstance(data, dict) and isinstance(data.get("prs"), list) else None


def _write_pass(repo: Path, rows: list[dict]) -> None:
    path = pack.state_dir(repo) / PASS_FILE
    body = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "prs": rows}
    try:
        safeio.ensure_dir(path.parent)
        safeio.write_text(path, json.dumps(body, indent=2) + "\n")
    except OSError:
        pass  # advice for a reader: a pass that cannot write it still did its work


# --------------------------------------------------------------------------- the pass


def _row(cand: pr_sync.Candidate, v: pr_sync.Verdict, record: str | None = None, status: str | None = None) -> dict:
    return {"run": cand.run_id, "url": cand.url, "verdict": v.action, "reason": v.reason, "detail": v.detail,
            "record": record, "status": status}


def _read_state(cfg: Config, cwd: Path, url: str) -> MergeState:
    """GitHub's merge state, read again while it is `UNKNOWN` on an open pull request (as a run's `ci` step does).
    Raises `HostError`."""
    pause = min(float(cfg.ci.get("poll_s", 0) or 0), 3.0)
    host = forge.for_repo(cwd, cfg)
    state = host.pr_merge_state(cwd, url)
    for _ in range(MERGEABLE_TRIES - 1):
        if state.mergeable != "UNKNOWN" or state.state != "OPEN":
            break
        time.sleep(pause)
        state = host.pr_merge_state(cwd, url)
    return state


def run_pass(cfg: Config, repo: Path, *, dry_run: bool = False, as_json: bool = False,
             out: TextIO | None = None) -> int:
    """One pass (the module doc); returns the CLI's exit code. With `ci.keep_mergeable` empty it prints one line and
    does nothing else; else a GitLab repository is refused (exit 2). `dry_run` takes no lock, creates no record and
    writes nothing."""
    out = out or sys.stdout
    repo = Path(repo).resolve()
    if not cfg.ci.get("keep_mergeable"):
        print("ci.keep_mergeable lists no lane: nothing to keep mergeable", file=out)
        return 0
    if cfg.hosts.forge in integrations.GITLAB_KINDS:
        print(integrations.GITLAB_NO_SYNC, file=sys.stderr)
        return 2
    if dry_run:
        return _pass(cfg, repo, True, as_json, out)
    with _pass_lock(repo, blocking=False) as held:
        if not held:
            print("another sync-prs pass is running; nothing done", file=out)
            return 0
        with retro._signals_interrupt():
            return _pass(cfg, repo, False, as_json, out)


def _pass(cfg: Config, repo: Path, dry_run: bool, as_json: bool, out: TextIO) -> int:
    runs = list_runs(repo)
    pairs = [(dict(r.refresh()), r.events.read()) for r in runs]
    events_of = {str(state.get("run_id")): events for state, events in pairs}
    records = [r for r in runs if r.state.get("pipeline") == PR_SYNC_PIPELINE]
    vuln_runs = {str(state.get("run_id")) for state, _ in pairs if state.get("pipeline") == "vuln"}
    rows: list[dict] = []
    for cand in pr_sync.candidates(cfg, pairs):
        if cand.lane == "vuln":
            why = "sync-prs cannot check a vuln run's fix: resolve its conflict by hand"
            rows.append(_row(cand, pr_sync.Verdict("skip", "vuln", why)))
            continue
        # a vuln run's record is refused on resume, which can leave it `running`: it does not hold up the others
        live = next((r for r in records if r.refresh()["status"] == "running"
                     and (r.state.get("params") or {}).get("source_run") not in vuln_runs), None)
        if live is not None:
            print(f"{live.id} is still running; the pass stops here", file=out)
            break
        mine = [r for r in records if (r.state.get("params") or {}).get("source_run") == cand.run_id]
        mine_events = [r.events.read() for r in mine]
        if mine and mine[-1].state["status"] not in TERMINAL:
            why = f"{mine[-1].id} is {mine[-1].state['status']}"
            rows.append(_row(cand, pr_sync.Verdict("skip", "waiting", why)))
            continue
        verdict = _judge(cfg, repo, cand, events_of.get(cand.run_id, []), mine_events)
        record: Run | None = None
        status: str | None = None
        if verdict.action == "sync" and not dry_run:
            record, status = _sync_one(cfg, repo, cand)
            if record is None:
                verdict = pr_sync.Verdict("skip", "waiting", status or "")
                status = None
            else:
                records.append(record)
        rows.append(_row(cand, verdict, record.id if record is not None else None, status))
    _report(rows, as_json, out)
    if not dry_run:
        _write_pass(repo, rows)
    return 0


def _judge(cfg: Config, repo: Path, cand: pr_sync.Candidate, run_events: list[dict],
           mine_events: list[list[dict]]) -> pr_sync.Verdict:
    """The verdict on one candidate: a failed read, or a url that is not an https one (never passed to `gh`), is a
    skip as `unknown`."""
    if not cand.url.startswith("https://"):
        return pr_sync.Verdict("skip", "unknown", "the pull request's url is not an https url")
    try:
        state = _read_state(cfg, repo, cand.url)
    except HostError as exc:
        return pr_sync.Verdict("skip", "unknown", str(exc)[:EVENT_EXTRA_MAX])
    return pr_sync.verdict(state, cand.branch, pr_sync.last_pushed(run_events, mine_events),
                           pr_sync.declined(mine_events))


def _report(rows: list[dict], as_json: bool, out: TextIO) -> None:
    if as_json:
        print(json.dumps({"prs": rows}, indent=2), file=out)
        return
    if not rows:
        print("no finished run holds a ready pull request to keep mergeable", file=out)
    for row in rows:
        tail = f" -> {row['record']} {row['status']}" if row["record"] else ""
        print(f"{row['url']} {row['verdict']} {row['reason']}{tail}", file=out)


def _sync_one(cfg: Config, repo: Path, cand: pr_sync.Candidate) -> tuple[Run | None, str | None]:
    """Create the candidate's record and run it to its end: `(record, its status)`, or `(None, why)` when no slot is
    free (nothing was created)."""
    source = Run.load(repo, cand.run_id)
    try:
        with slots.starting(cfg, repo) as take:
            record = Run.create(cfg, repo, PR_SYNC_PIPELINE, {"source_run": cand.run_id, "url": cand.url},
                                engine_pipeline=True)
            slot = take(record)
    except slots.SlotsFull as exc:
        return None, str(exc)[:EVENT_EXTRA_MAX]
    lock = record.lock()
    if not lock.acquire():
        raise RuntimeError(f"another runner holds the lock of the new run {record.id}")
    return record, _Sync(slots.render(cfg, slot), repo, record, source, cand.url).run(lock)


# --------------------------------------------------------------------------- one record


def drop_worktree(cfg: Config | None, repo: Path, run: Run) -> None:
    """Remove the record's work tree. Never raises."""
    del cfg
    try:
        path = run.refresh().get("worktree")
        if path:
            remove_worktree(Path(repo), Path(str(path)))
    except Exception:
        pass


def _ci_step(steps: list[Step], lane: str, prefix: str) -> tuple[Step, str] | None:
    """The first `type: ci` step the lane walks, inside groups too, with its key under `prefix`."""
    for step in for_lane(steps, lane):
        key = f"{prefix}/{step.id}"
        if step.type == "ci":
            return step, key
        found = _ci_step(step.steps, lane, key)
        if found is not None:
            return found
    return None


class _Sync:
    """One `pr_sync` record, from its work tree to its end (the module doc)."""

    def __init__(self, cfg: Config, repo: Path, record: Run, source: Run, url: str) -> None:
        self.cfg = cfg
        self.repo = repo
        self.record = record
        self.source = source
        self.url = url
        self.branch = str(source.refresh().get("branch") or "")
        self.lane = str(source.state.get("pipeline") or "")
        self.key = "pr_sync"

    # -- the record's own turn

    def run(self, lock: Any, *, resume: bool = False) -> str:
        """The record's turn, which holds its run lock (released here): its status when the turn ends."""
        try:
            with keepawake.holding(), run_cap.turn(self.record, self.cfg), retro._signals_interrupt():
                return self._resume() if resume else self._start()
        except BaseException as exc:
            self.record.refresh()
            if self.record.state["status"] not in TERMINAL and self.record.state["waiting"] is None:
                if isinstance(exc, Exception):
                    self.record.emit("run_failed", reason=f"{type(exc).__name__}: {exc}"[:2000])
                else:
                    self.record.emit("run_cancelled",
                                     reason=f"interrupted: {type(exc).__name__} {exc}".rstrip()[:2000])
            if self.record.refresh()["status"] in TERMINAL:
                drop_worktree(self.cfg, self.repo, self.record)
            raise
        finally:
            lock.release()

    def _events(self) -> list[list[dict]]:
        """The events of every record of this source run, in creation order."""
        found = []
        for run in list_runs(self.repo):
            if run.refresh().get("pipeline") == PR_SYNC_PIPELINE \
                    and (run.state.get("params") or {}).get("source_run") == self.source.id:
                found.append(run.events.read())
        return found

    def _pushed(self) -> str:
        return pr_sync.last_pushed(self.source.events.read(), self._events())

    def _status(self) -> str:
        return str(self.record.refresh()["status"])

    def _end(self, event: str, **data: Any) -> str:
        """End the record `done` (after `event`) and drop its work tree."""
        self.record.emit(event, **data)
        self.record.emit("run_finished")
        drop_worktree(self.cfg, self.repo, self.record)
        return "done"

    def _moved(self) -> str:
        return self._end("pr_sync_skipped", reason="head_moved", url=self.url)

    def _stop(self, summary: str) -> str:
        raise_hitl(self.cfg, self.record, "blocked", self.key, summary)
        return self._status()

    # -- the start

    def _at_pushed(self, pushed: str) -> bool:
        """Whether `origin/<branch>` is the sha the runner pushed last (fetched now)."""
        return bool(pushed) and fetch_remote_branch(self.repo, self.branch) \
            and remote_branch_sha(self.repo, self.branch) == pushed

    def _start(self) -> str:
        pushed = self._pushed()
        if not self._at_pushed(pushed):
            return self._moved()
        path = (worktrees_root(self.cfg, self.repo) / self.record.id).resolve()
        add_detached_worktree(self.repo, path, pushed)
        self.record.emit("run_updated", branch=self.branch, worktree=str(path), base_sha=pushed)
        return self._go(at_sync=True)

    def _resume(self) -> str:
        """Go on from a stop a person settled: re-read GitHub, and enter the loop where the work stands."""
        path = Path(str(self.record.refresh().get("worktree") or ""))
        if not path.is_dir():
            return self._moved()
        try:
            state = _read_state(self.cfg, path, self.url)
        except HostError as exc:
            return self._stop(f"Could not read {self.url}: {str(exc)[:EVENT_EXTRA_MAX]}")
        if state.head != self._pushed():
            return self._moved()
        conflicting = state.mergeable == "CONFLICTING" or state.merge_state == "DIRTY"
        return self._go(at_sync=conflicting or merge_in_progress(path))

    # -- the loop

    def _go(self, *, at_sync: bool) -> str:
        cfg, record = self.cfg, self.record
        ctx = make_ctx(cfg, self.repo, self.lane, dict(self.source.state.get("params") or {}), record)
        ctx.base_ref = f"origin/{cfg.project.base_branch}"
        executor = Executor(cfg, record, make_agents(cfg), ctx, {}, briefs=False)
        executor._early = True  # the checks are read only for the sha the runner pushed last
        phase: Phase | None = None
        found: tuple[Step, str] | None = None
        for candidate in cfg.phases.values():
            found = _ci_step(candidate.steps, self.lane, candidate.name)
            if found is not None:
                phase = candidate
                break
        if found is None or phase is None:
            return self._stop(f"The {self.lane} pipeline has no ci step, so {self.url} cannot be kept mergeable.")
        ci_step, self.key = found
        limit = int(cfg.ci.get("sync_rounds", DEFAULT_ROUNDS))
        target = cfg.project.fork_from
        sync = at_sync
        while True:
            if sync:
                used = pr_sync.failed_in_a_row(self._events())
                if used >= limit:
                    return self._stop(f"{self.url} still conflicts with origin/{target} after {used} sync(s).")
                got = executor._sync_for("pr_synced", phase, self.key, "conflicts", used, moved_ok=True, url=self.url)
                if got == "moved":
                    # A push the remote refused (a protected branch, a rule) reads like a move: only a remote head that
                    # differs from the sha pushed last is one. Otherwise a person hears of it, and no pass repeats it.
                    if self._at_pushed(self._pushed()):  # not `_pushed_sha`: the refused merge's `base_synced` is in the log
                        return self._stop(f"Could not push the sync of {self.url}: the remote refused it.")
                    return self._moved()
                if got == "stopped":
                    return self._status()
            sync = True
            if executor.watch_ci(phase, ci_step, self.key, self.url) == "stopped":
                return self._status()
            try:
                state = executor._merge_state(self.url)
            except HostError as exc:
                return self._stop(f"Could not read {self.url} after CI passed: {str(exc)[:EVENT_EXTRA_MAX]}")
            sha = executor._pushed_sha() or self._pushed()
            if not sha or state.head != sha:
                return self._moved()
            if state.mergeable == "CONFLICTING" or state.merge_state == "DIRTY":
                continue
            return self._end("pr_sync_finished", outcome="ok", sha=sha, url=self.url)


def _refuse_unsettled(run: Run) -> None:
    """`NotWaiting` for a record that ended (a rejected or finished one is never resumed: its work tree is gone), or
    that still waits on a stop no person has approved or retried since it was raised."""
    state = run.refresh()
    if state["status"] in TERMINAL:
        raise NotWaiting(f"{run.id} is {state['status']}; a pr_sync record that ended is not resumed: "
                         "the next `agentflow sync-prs` pass starts a new one if the pull request needs it")
    if state["waiting"] is None:
        return
    since_raise = []
    for event in run.events.read():
        if event["type"] == "hitl_raised":
            since_raise = []
        since_raise.append(event["type"])
    if "hitl_approved" not in since_raise and "step_retry" not in since_raise:
        raise NotWaiting(f"{run.id} is waiting on {state['waiting'].get('key')!r}: approve it or retry it first")


def resume_record(cfg: Config, run: Run, *, out: TextIO | None = None) -> str:
    """Go on with a `pr_sync` record a person approved or retried: wait for any running pass, take the record's run
    lock and slot, re-read GitHub, and enter the loop where the work stands. Returns the record's status."""
    from .pipeline import RunLocked  # pipeline imports lanes, as this module does: kept local like hitl's own import

    out = out or sys.stdout
    repo = Path(run.repo)
    params = run.refresh().get("params") or {}
    with _pass_lock(repo, blocking=True):
        lock = run.lock()
        if not lock.acquire():
            raise RunLocked(f"another runner is working on {run.id}; see `agentflow status {run.id}`")
        try:
            _refuse_unsettled(run)
            source = Run.load(repo, str(params.get("source_run") or ""))
            if source.state.get("pipeline") == "vuln":
                raise NotWaiting(f"{run.id}: sync-prs cannot check a vuln run's fix, so it is not continued: resolve "
                                 f"the conflict by hand, then `agentflow cancel {run.id}`")
            slot = slots.acquire(cfg, run)
        except BaseException:
            lock.release()
            raise
        status = _Sync(slots.render(cfg, slot), repo, run, source, str(params.get("url") or "")).run(lock, resume=True)
    print(f"{run.id}: {status}", file=out)
    return status


__all__ = ["LOCK_NAME", "PASS_FILE", "drop_worktree", "last_pass", "pass_running", "resume_record", "run_pass"]
