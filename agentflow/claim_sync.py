"""A run's side of the claims (`claims`): the claim a start makes on its backlog item, before the run exists.

A start claims its item where `place` says. On a pack whose tracker is Azure Boards (`backlog.claims` on) a run from a
work item (`params.issue`) claims the work item itself (`Place("boards", ...)`: a tag and a progress comment,
`claims_boards`), never also a git ref. Any other start claims its backlog item when `backlog_writes` would write to
it (a `module` param in the item's lane, or in `module_lane` when the item names none), in a `backlog` pack with
`backlog.claims` on and an `origin` remote (`claims.enabled`): a ref on `origin` (`Place("git", ...)`); anything else
claims nothing (`place` is None). The claim names the run, so `start` reserves the run's id first (`Run.next_id`) and
the caller creates exactly that run once the claim is made. A refused claim is a `ValueError` whose text is the
refusal, with nothing created: no run, no worktree, no branch, no claim.

Once the run exists, `sync` moves the claim with the run's phase and status (`CLAIM_STATUS`), and releases it when
the run fails, is cancelled or is archived; a done run keeps its claim, `waiting`, until its PR merges (a claim on a
work item also frees when the PR is closed without merging, `release_merged`). A claim another
clone deleted or replaced is never pushed over: the run stops with `claim_lost` (a person's stop, `NEVER_RESOLVED`),
and once that stop is approved the next `sync` claims the item again, or stops again naming whoever holds it. A run
that holds no claim (`state["claim"]` is None) makes no git call here. `origin` that can't be reached is not a lost
claim: `claim_sync_failed` is recorded, the run goes on, and the next `sync` catches the claim up. The syncs of one
run are serialised by a lock file in its directory, so two processes of it never race their own pushes.

Text that came from `origin` (a claimant's `by`, git's messages) is validated by `claims` or cut here to
`TEXT_MAX` printable characters before it reaches an event or a refusal.
"""
from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from agentflow import backlog_writes, claims, claims_boards, gitops, integrations_run, pack, platform_compat, work_source
from agentflow.backlog_file import BacklogItem
from agentflow.config import CLAIM_STEP_ID, Config, backlog_path
from agentflow.forge import HostError
from agentflow.hitl import raise_hitl
from agentflow.state import TERMINAL, Run, list_runs

if TYPE_CHECKING:
    from agentflow.pipeline import RunOptions

TEXT_MAX = 300
NO_CLAIMS = "set backlog.claims: false to start without claims"

CLAIM_STEP = CLAIM_STEP_ID  # the stop of a lost claim is `<phase>/claim`, a step id `validate` reserves
LOCK_FILE = "claim.lock"
# The run's status to its claim's (`claims.STATUSES`); `failed` and `cancelled` release the claim instead.
CLAIM_STATUS = {"running": "running", "refining": "running", "waiting_human": "waiting",
                "awaiting_approval": "waiting", "ready": "waiting", "paused": "paused", "error": "stopped",
                "done": "waiting"}
RELEASED_BY = ("failed", "cancelled")

__all__ = ["CLAIM_STATUS", "Place", "place", "record", "release_merged", "release_owed", "release_run", "release_start",
           "start", "sync", "sync_quietly"]


def _cut(text: object) -> str:
    """`text` as one printable line of at most `TEXT_MAX` characters."""
    return "".join(c if c.isprintable() else "?" for c in str(text))[:TEXT_MAX]


def _item(cfg: Config, repo: Path, item_id: str) -> BacklogItem | None:
    """Item `item_id` as `backlog_writes.plan_start` finds it: in the file at the tip of `project.fork_from`, else in
    the main checkout's work tree (read only), else None."""
    sha = gitops.commit_at(repo, cfg.project.fork_from)
    found = next((i for i in work_source.items_at(cfg, repo, sha) if i.id == item_id), None)
    return found if found is not None else work_source.item(cfg, pack.checkout_root(repo), item_id)


@dataclass(frozen=True)
class Place:
    """Where a start's claim lives."""

    where: str  # "git" | "boards"
    item: str  # the claim's item id: the backlog item, or "ab-<N>" (a run from a work item that names no module)
    work_item: str = ""  # "N" when `where` is "boards", else ""


def place(cfg: Config, repo: Path, pipeline: str, params: dict, new_module: dict | None) -> Place | None:
    """Where a start of `pipeline` with `params` claims its item, or None when it claims nothing. A run from a work item
    on an Azure Boards tracker (`params.issue`, bare digits after intake) claims the work item, whatever the work
    source kind and with or without an `origin`; its item id is `params.module` when set, else `ab-<N>`. Every other
    start is today's git rule: a `--new-module` item is claimed by its id, though it exists only in the run's first
    commit (its lane is the run's, `plan_start`), and any other item when `backlog_writes` would write to it."""
    issue = str(params.get("issue") or "")
    if issue and cfg.hosts.tracker == "azure_boards" and cfg.backlog.claims:
        return Place("boards", str(params.get("module") or "") or f"ab-{issue}", issue)
    item_id = str(params.get("module") or "")
    if not item_id or backlog_path(cfg.work_source) is None or not claims.enabled(cfg, Path(repo)):
        return None
    if new_module is not None:
        return Place("git", item_id)
    applies = backlog_writes.applies_to(cfg, pipeline, params, _item(cfg, Path(repo), item_id))
    return Place("git", item_id) if applies else None


def _first_phase(cfg: Config, pipeline: str, opts: RunOptions) -> str:
    from agentflow.views import lane_first_phase  # here, not at the top: `views` imports `run_control`

    return opts.from_phase or lane_first_phase(cfg, pipeline) or next(iter(cfg.phases))


def _claimed(item_id: str, held: claims.Claim) -> str:
    if held.unreadable:
        return (f"module {item_id} has a claim on origin that agentflow can't read ({_cut(held.unreadable)}): "
                f"agentflow backlog release {item_id} frees it")
    by, run, phase, status, updated = (_cut(getattr(held, key)) for key in ("by", "run", "phase", "status", "updated"))
    return (f"module {item_id} is claimed by {by}: run {run}, phase {phase}, {status}, "
            f"updated {updated} (agentflow backlog release {item_id} frees it)")


def _refused(cfg: Config, exc: claims.HostRefused) -> str:
    """The refusal of a start whose claim ref `origin` refused: git's own words, then the advice that can help. The
    `backlog.claim_ref: branch` fallback is a maybe (credentials or read-only access refuse a push too), and a pack
    already on `branch` is never sent there."""
    advice = ("if origin refuses custom refs, set backlog.claim_ref: branch in config.yaml, or "
              if cfg.backlog.claim_ref == "refs" else "")
    return f"origin refused the claim ref {exc.name}: {_cut(exc.detail)}; {advice}{NO_CLAIMS}"


def start(cfg: Config, repo: Path, pipeline: str, params: dict, opts: RunOptions,
          new_module: dict | None) -> tuple[str, claims.Claim | claims_boards.Taken] | None:
    """Claim the item of a start that claims one (`place`), for the run id `Run.next_id` reserves; the id and the
    claim, or None when the start claims nothing. A claim that can't be made raises `ValueError` with the refusal: the
    item is claimed (by whom, or that the claim can't be read), `origin` refused the ref, or `origin` or Azure Boards
    can't be reached. Nothing is left behind by a refusal."""
    found = place(cfg, repo, pipeline, params, new_module)
    if found is None:
        return None
    repo = Path(repo)
    run_id = Run.next_id(cfg, repo, pipeline, params)
    phase = _first_phase(cfg, pipeline, opts)
    if found.where == "boards":  # `BoardsClaimed` and the refusal texts are `ValueError`s
        return run_id, claims_boards.take(cfg, repo, found.work_item, item_id=found.item, run=run_id, phase=phase,
                                          status="running")
    item_id = found.item
    try:
        held = claims.create(cfg, repo, item_id, run=run_id, lane=pipeline, phase=phase)
    except claims.Claimed as exc:
        raise ValueError(_claimed(item_id, exc.claim)) from exc
    except claims.HostRefused as exc:
        raise ValueError(_refused(cfg, exc)) from exc
    except claims.Unreachable as exc:
        raise ValueError(f"could not reach origin to claim {item_id}: {_cut(exc)}; start again when it is reachable, "
                         f"or {NO_CLAIMS}") from exc
    except claims.ClaimError as exc:  # a local git failure while the claim's commit was built
        raise ValueError(f"could not claim {item_id}: {_cut(exc)}; start again, or {NO_CLAIMS}") from exc
    return run_id, held


def _where(row: dict) -> dict:
    """The `where` field every claim event of a Boards claim carries; a git claim's events carry none, so a git run's
    log is byte-identical to what it was before Boards claims."""
    return {"where": "boards"} if row.get("where") == "boards" else {}


def record(cfg: Config, run: Run, held: claims.Claim | claims_boards.Taken) -> None:
    """Record the claim `held` as the run's: `item_claimed`, with its ref. A Boards claim also records the state move
    it made (`work_item_moved`) or why it made none (`work_item_not_moved`), and `claim_sync_failed` when its progress
    comment could not be posted (the next confirm posts it)."""
    if not isinstance(held, claims_boards.Taken):
        run.emit("item_claimed", item=held.item, ref=claims.ref(cfg, held.item), sha=held.sha, phase=held.phase,
                 status=held.status)
        return
    row = {"where": "boards"}
    run.emit("item_claimed", item=held.item, **row, work_item=held.work_item, ref=f"AB#{held.work_item}", sha="",
             phase=held.phase, status=held.status, rev=held.rev, comment=held.comment, by=held.by, tag=held.tag)
    if held.move.to_state:
        run.emit("work_item_moved", issue=held.work_item, to=held.move.to_state, **{"from": held.move.from_state})
    elif held.move.reason:
        run.emit("work_item_not_moved", issue=held.work_item, reason=held.move.reason)
    if held.comment_error:
        run.emit("claim_sync_failed", item=held.item, **row, action="comment", error=_cut(held.comment_error))


def release_start(cfg: Config, repo: Path, run: Run | None, held: claims.Claim | claims_boards.Taken,
                  reason: str = "failed") -> str:
    """Release the claim of a start that failed (`reason: failed`) or was interrupted (`interrupted`) after it was
    made (a leased delete; for a work item, the tag removed and the progress comment finished), recording
    `claim_released` or `claim_release_failed` on `run` when the run exists. Never raises: returns "" when the claim
    was released, else why not. A run interrupted before it recorded the claim records it first, so the release marks
    it and the run's next `sync` stops it rather than run unclaimed; a failure to record it (or to log the outcome)
    never skips the release."""
    try:
        if run is not None and _row(run.refresh()) is None:
            record(cfg, run, held)
    except Exception:  # never hide the failure of the start itself, and release all the same
        pass
    row = ({"where": "boards", "work_item": held.work_item, "comment": held.comment, "tag": held.tag}
           if isinstance(held, claims_boards.Taken) else {})
    where = _where(row)
    try:
        if isinstance(held, claims_boards.Taken):
            comment_why = claims_boards.release(cfg, Path(repo), row, final=claims_boards.final_line("start", None))
            if comment_why:  # the claim is released; only the comment's last line could not be written
                _log(run, "claim_sync_failed", item=held.item, **where, action="comment", error=_cut(comment_why))
        else:
            claims.release(cfg, Path(repo), held)
    except Exception as exc:  # never hide the failure of the start itself
        why = _error(exc)
        _log(run, "claim_release_failed", item=held.item, **where, error=why)
        return why
    _log(run, "claim_released", item=held.item, **where, reason=reason)
    return ""


def _log(run: Run | None, kind: str, **fields: object) -> None:
    """`run.emit(kind, **fields)` when the run exists, where a log that can't be written is not an error."""
    if run is None:
        return
    try:
        run.emit(kind, **fields)
    except Exception:  # the log itself can't be written: nothing more to do here
        pass


# --------------------------------------------------------------------------- the claim follows the run


def _error(exc: BaseException) -> str:
    return _cut(str(exc) or type(exc).__name__)


@contextmanager
def _serial(run: Run) -> Iterator[None]:
    """Hold the run's claim lock: one `sync` of the run at a time, across its processes, so the claim's pushes and
    their events stay in order. It is never held while the run's log lock is."""
    fd = platform_compat.open_nofollow(run.dir / LOCK_FILE, os.O_CREAT | os.O_RDWR, 0o644, nonblock=False)
    try:
        platform_compat.lock(fd)
        yield
    finally:
        os.close(fd)  # closing it releases the lock


def _row(state: dict) -> dict | None:
    row = state.get("claim")
    return row if isinstance(row, dict) else None


def _idle(state: dict) -> bool:
    """Nothing for `sync` to do, decided from the state alone: no claim, or an ended run whose claim is released or
    lost (a lost claim is not the run's to release)."""
    row = _row(state)
    return row is None or (state["status"] in TERMINAL and bool(row.get("released") or row.get("lost")))


def _lost_stop_open(state: dict) -> bool:
    """A `claim_lost` stop no person has settled yet: the run's wait, queued behind an approval, or parked."""
    waits = [state.get("waiting") or {}, *state.get("waiting_queue", []), *(state.get("parked") or {}).values()]
    return any(w.get("kind") == "claim_lost" for w in waits)


def _phase(state: dict, row: dict) -> str:
    return str(state.get("phase") or row.get("phase"))


def _summary(item: str, why: str, row: dict | None = None) -> str:
    if (row or {}).get("where") == "boards":
        return f"Stopped before changing the claim on {item} on Azure Boards: {why}. Nothing was changed over it."
    return f"Stopped before changing the claim on {item} on origin: {why}. Nothing was pushed over it."


def _lose(cfg: Config, run: Run, item: str, phase: str, why: str) -> bool:
    """Record that the run no longer holds its claim (`claim_lost`, naming its stop's key) and stop the run for a
    person (`claim_lost`, never resolved by the runner); False, the value `sync` returns."""
    why, key = _cut(why), f"{phase}/{CLAIM_STEP}"
    row = _row(run.state)
    run.emit("claim_lost", item=item, **_where(row or {}), why=why, key=key)
    raise_hitl(cfg, run, "claim_lost", key, _summary(item, why, row))
    return False


def _last_lost(run: Run, phase: str) -> tuple[dict, str, bool]:
    """The run's last `claim_lost` event, its stop's key, and whether a person approved that stop since: a
    `hitl_approved` on the key after the event (`approve`, or `retry` of the key). Only that settles it: a stop that
    left the wait any other way (dropped with a speculated phase, never raised) is not an approval."""
    events = run.events.read()
    lost = next((e for e in reversed(events) if e["type"] == "claim_lost"), {})
    key = str(lost.get("key") or f"{phase}/{CLAIM_STEP}")
    approved = any(e["type"] == "hitl_approved" and e.get("key") == key and e["seq"] > lost.get("seq", -1)
                   for e in events)
    return lost, key, approved


def sync(cfg: Config, run: Run) -> bool:
    """Bring the run's claim on `origin` to its phase and status now; False when the run must stop, having raised
    (or still waiting on) its `claim_lost` stop.

    The claim moves (`claims.advance`, leased on the sha the run holds) only when `(phase, CLAIM_STATUS[status])`
    differs from what `state["claim"]` records, so a second `sync` with no change pushes nothing. A `failed` or
    `cancelled` run, or an archived one, releases it (`release_run`). A claim that is gone from `origin` or held by
    another claim stops the run (`claim_lost`); so does a live run whose claim was released (its start was
    interrupted after the claim): it never claims again by itself. Only once a person approved that stop
    (`hitl_approved` on its key, after the last `claim_lost`) does the next `sync` claim the item again
    (`claims.create`, which needs the ref not to exist), and it stops again naming the claimant when another holds
    it; a stop that left the wait without an approval is raised again. When the run's own claim commit can't be read
    here, `origin` is asked: its claim is adopted only when it is this run's. A claim `origin` could not be reached for is `claim_sync_failed`, and True: the run goes on.
    A run with no claim, or a released one, is a no-op: True."""
    if _idle(run.refresh()):
        return True
    with _serial(run):
        return _sync(cfg, run)


def _sync(cfg: Config, run: Run) -> bool:
    state = run.refresh()  # again, under the claim lock: another process may have moved the claim meanwhile
    row = _row(state)
    if row is None or _idle(state):
        return True
    status, item, phase = state["status"], str(row["item"]), _phase(state, row)
    if status in RELEASED_BY or (status in TERMINAL and state.get("archived")):
        if not row["released"] and not row["lost"]:
            release_run(cfg, run, status if status in RELEASED_BY else "archived")
        return True
    if row["lost"]:
        if _lost_stop_open(state):
            return False
        lost, key, approved = _last_lost(run, phase)
        if not approved:  # its stop is not open and no person approved it: raise it again, never claim by itself
            raise_hitl(cfg, run, "claim_lost", key, _summary(item, _cut(lost.get("why") or "the claim was lost"), row))
            return False
        return _claim_again(cfg, run, state, item, phase, key)
    if row["released"]:
        if status in TERMINAL:
            return True
        return _lose(cfg, run, item, phase, f"the claim on {item} was released when this run's start was "
                                            "interrupted, and the run claims nothing again by itself")
    want = CLAIM_STATUS.get(status)
    if want is None or (phase, want) == (row["phase"], row["status"]):
        return True
    if row.get("where") == "boards":
        return _sync_boards(cfg, run, row, item, phase, want)
    repo = Path(run.repo)
    try:
        held = _held(cfg, repo, run, item, str(row["sha"]))
        moved = None if isinstance(held, str) else claims.advance(cfg, repo, held, phase=phase, status=want)
    except claims.Lost as exc:
        if claims.own(repo, str(row["sha"]), run.id, exc.claim):  # another process of this run moved it twice
            run.emit("claim_sync_failed", item=item, action="advance", error=_error(exc))
            return True
        return _lose(cfg, run, item, phase, str(exc))
    except (claims.ClaimError, ValueError, OSError) as exc:  # `origin` can't be reached, or a local git failure
        run.emit("claim_sync_failed", item=item, action="advance", error=_error(exc))
        return True
    if moved is None:  # `origin` says the claim is lost: a stop, outside the `try`, as one a push found
        return _lose(cfg, run, item, phase, str(held))
    run.emit("claim_advanced", item=item, sha=moved.sha, phase=moved.phase, status=moved.status)
    return True


def _pr_text(cfg: Config, run: Run) -> str | None:
    """How the progress comment names the run's pull request (`claims_boards.pr_ref`), None before one is opened."""
    from agentflow import config_trust  # here: it imports config, which imports this module's callers

    return claims_boards.pr_ref(run.state.get("pr_url"), config_trust.run_hosts(run).forge)


def _sync_boards(cfg: Config, run: Run, row: dict, item: str, phase: str, want: str) -> bool:
    """`sync` for a claim on a work item: the heartbeat (`claims_boards.confirm`). A tag taken off, a work item that is
    gone, or another run's progress comment is a lost claim (a stop); any other Azure failure is `claim_sync_failed`
    and the run goes on, the next `sync` trying again."""
    where = _where(row)
    try:
        found = claims_boards.confirm(cfg, Path(run.repo), row, run=run.id, phase=phase, status=want,
                                      pr=_pr_text(cfg, run))
    except (HostError, OSError) as exc:  # `AdoError` is a `HostError`
        run.emit("claim_sync_failed", item=item, **where, action="confirm", error=_error(exc))
        return True
    if found.kind == "lost":
        return _lose(cfg, run, item, phase, found.why)
    extra: dict[str, str] = {}
    if found.kind == "reposted":
        run.emit("claim_comment_posted", item=item, **where, comment=found.comment, reposted=bool(row.get("comment")))
        extra = {"comment": found.comment}
    run.emit("claim_advanced", item=item, **where, sha="", phase=phase, status=want, **extra)
    return True


def _held(cfg: Config, repo: Path, run: Run, item: str, sha: str) -> claims.Claim | str:
    """The claim the run holds, to move: its own commit `sha`, read here; when that can't be read here (the object
    is gone), the claim on `origin` if it is this run's (`sha` itself, or a newer commit of the run built on it).
    Else why the claim is lost, as text. `Unreachable` when `origin` can't be read."""
    try:
        return claims.held(cfg, repo, item, sha, run.id)
    except claims.ClaimError:
        pass
    current = claims.read(cfg, repo, item)  # fetching it also brings `sha` back when it is an ancestor
    if current is None:
        return str(claims.Lost(None, item))
    if current.unreadable or current.run != run.id or not (current.sha == sha or claims.own(repo, sha, run.id,
                                                                                           current)):
        return str(claims.Lost(current, item))
    return current


def _claim_again(cfg: Config, run: Run, state: dict, item: str, phase: str, key: str) -> bool:
    """Claim `item` again after a person approved the `claim_lost` stop `key`: the ref must not exist. A claim in the
    way stops the run again, naming it; so does an `origin` that can't be reached, since the run must not go on
    unclaimed. Each new stop needs its own approval."""
    status = CLAIM_STATUS.get(state["status"], "running")
    row = _row(state) or {}
    if row.get("where") == "boards":
        return _claim_again_boards(cfg, run, row, item, phase, status, key)
    try:
        held = claims.create(cfg, Path(run.repo), item, run=run.id, lane=str(state["pipeline"]), phase=phase,
                             status=status)
    except claims.Claimed as exc:
        return _lose(cfg, run, item, phase, f"the claim on {item} was taken: {claims.describe(exc.claim)}")
    except claims.HostRefused as exc:
        return _lose(cfg, run, item, phase, _error(exc))  # "origin refused the claim ref <ref>: <git's reason>"
    except (claims.ClaimError, ValueError, OSError) as exc:
        error = _error(exc)
        run.emit("claim_sync_failed", item=item, action="claim", error=error)
        return _lose(cfg, run, item, phase, f"could not claim {item} on origin again ({error}); approve once origin "
                                            "is reachable to try again")
    record(cfg, run, held)
    return _settle_stop(run, item, key)


def _settle_stop(run: Run, item: str, key: str) -> bool:
    step = run.state["steps"].get(key)
    if step is not None and step.get("status") != "done":  # the approved stop's own row, as preflight settles its own
        run.emit("step_finished", key=key, status="done", summary=f"claimed {item} again")
    return True


def _claim_again_boards(cfg: Config, run: Run, row: dict, item: str, phase: str, status: str, key: str) -> bool:
    """`_claim_again` for a work item: the tag is added again (and a new progress comment posted) when the item is
    untagged; a tagged one stops the run again, naming its holder, and so does an Azure Boards that can't be reached."""
    where = _where(row)
    number = str(row.get("work_item") or "")
    try:
        taken = claims_boards.take(cfg, Path(run.repo), number, item_id=item, run=run.id, phase=phase, status=status)
    except claims_boards.BoardsClaimed as exc:
        return _lose(cfg, run, item, phase, str(exc))
    except (ValueError, HostError, OSError) as exc:  # a refusal that is Azure's: not reachable, not allowed, not found
        error = _error(exc)
        run.emit("claim_sync_failed", item=item, **where, action="claim", error=error)
        return _lose(cfg, run, item, phase, f"could not claim AB#{number} on Azure Boards again ({error}); approve once "
                                            "it is reachable to try again")
    record(cfg, run, taken)
    return _settle_stop(run, item, key)


def _run_claim(run: Run, row: dict) -> claims.Claim:
    """The claim `row` (the run's `state["claim"]`) says the run holds."""
    return claims.Claim(item=str(row["item"]), run=run.id, lane="", phase="", status="", by="", started="", updated="",
                        sha=str(row.get("sha") or ""))


def release_run(cfg: Config, run: Run, reason: str) -> None:
    """Release the run's claim (a leased delete on the sha it holds) and record `claim_released` with `reason`.
    Never raises: a failure is `claim_release_failed`, tried again by `release_merged` (the Board's refresh, a CI
    watch, an archive), since an ended run gets no further `sync`. A claim another clone holds now is not the run's
    to delete: it is recorded as `claim_lost`, and stays. A run whose forge is off (`github_off`, `ghe_off`,
    `gitlab_off`) does not push: the release is owed (`host_write_pending`) and the sweep does it once the host is
    on."""
    row = _row(run.refresh())
    if row is None or row.get("released"):
        return
    item = str(row["item"])
    if row.get("where") == "boards":
        _release_boards(cfg, run, row, reason)
        return
    if integrations_run.github_off(cfg, run):
        integrations_run.owe(run, "github", "claim_release", item, reason=reason)
        return
    if integrations_run.ghe_off(cfg, run.repo, run):
        integrations_run.owe(run, "github_enterprise", "claim_release", item, reason=reason)
        return
    if integrations_run.gitlab_off(cfg, run.repo, run):
        from agentflow import config_trust  # here: it imports config, which imports this module's callers

        integrations_run.owe(run, config_trust.run_hosts(run).forge, "claim_release", item, reason=reason)
        return
    held = _run_claim(run, row)
    repo = Path(run.repo)
    try:
        claims.release(cfg, repo, held)
    except claims.Lost as exc:
        if claims.own(repo, held.sha, run.id, exc.claim):
            run.emit("claim_release_failed", item=item, error=_error(exc))
        else:
            run.emit("claim_lost", item=item, why=_error(exc))
        return
    except Exception as exc:  # `origin` can't be reached, or anything else: the run's own end goes on
        run.emit("claim_release_failed", item=item, error=_error(exc))
        return
    run.emit("claim_released", item=item, reason=reason)


def _final(cfg: Config, run: Run, reason: str) -> str:
    """The progress comment's last line for a release with `reason` (`claims_boards.final_line`); a PR's name only for
    the two reasons that say what became of it."""
    return claims_boards.final_line(reason, _pr_text(cfg, run) if reason in ("merged", "closed") else None)


def _free_boards(cfg: Config, run: Run, row: dict, reason: str) -> None:
    """Free the work item's claim now (tag off, the comment's final line) and record `claim_released`; a comment that
    could not be finished is only `claim_sync_failed`. Raises what the tag's removal raises."""
    item, where = str(row["item"]), _where(row)
    why = claims_boards.release(cfg, Path(run.repo), row, final=_final(cfg, run, reason))
    if why:  # the claim is released; only the comment's last line could not be written
        run.emit("claim_sync_failed", item=item, **where, action="comment", error=_cut(why))
    run.emit("claim_released", item=item, **where, reason=reason)


def _release_boards(cfg: Config, run: Run, row: dict, reason: str) -> None:
    """`release_run` for a claim on a work item. With Azure DevOps off the release is owed (the sweep does it); any
    failure is `claim_release_failed`, tried again by `release_merged`. Never raises."""
    if integrations_run.azure_off(cfg, run):
        integrations_run.owe(run, "azure_devops", "boards_claim_release", f"AB#{row.get('work_item')}", reason=reason)
        return
    try:
        _free_boards(cfg, run, row, reason)
    except Exception as exc:  # Azure can't be reached, or anything else: the run's own end goes on
        run.emit("claim_release_failed", item=str(row["item"]), **_where(row), error=_error(exc))


def release_owed(cfg: Config, run: Run, reason: str) -> None:
    """The sweep's half of an owed `claim_release` (`integrations_run.settle_pending`): release the run's claim under
    its claim lock and record `claim_released`. A claim that is gone, already released or lost is nothing owed. A
    claim another clone holds is recorded as `claim_lost` and is nothing owed either. Every other failure is raised
    for the sweep to record: `claims.Lost` when the run's own claim moved again, `claims.Unreachable` and
    `claims.HostRefused` for `origin`."""
    with _serial(run):
        row = _row(run.refresh())
        if row is None or row.get("released") or row.get("lost"):
            return
        if row.get("where") == "boards":
            _free_boards(cfg, run, row, reason)  # an Azure failure is raised for the sweep to record
            return
        held, repo = _run_claim(run, row), Path(run.repo)
        try:
            claims.release(cfg, repo, held)
        except claims.Lost as exc:
            if claims.own(repo, held.sha, run.id, exc.claim):
                raise
            run.emit("claim_lost", item=held.item, why=_error(exc))
            return
        run.emit("claim_released", item=held.item, reason=reason)


# --------------------------------------------------------------------------- a merged item


def _ended(state: dict) -> str:
    """The reason an ended run releases its claim with no merge: `failed` or `cancelled`, or `archived` for an
    archived run; "" for any other run (a `done` one waits for its merge)."""
    if state["status"] in RELEASED_BY:
        return str(state["status"])
    return "archived" if state["status"] in TERMINAL and state.get("archived") else ""


def _holds(state: dict) -> bool:
    """The run's own claim is unreleased and not lost, and the run is `done` (its merge releases it) or ended
    (`_ended`: its own release failed, and no `sync` comes again to try it)."""
    row = _row(state)
    return (row is not None and not row.get("released") and not row.get("lost")
            and (state["status"] == "done" or bool(_ended(state))))


def _candidates(repo: Path) -> list[Run]:
    """The local runs `release_merged` may release (`_holds`). The state alone decides; no other run is looked at
    past its `state.json`."""
    found: list[Run] = []
    for run in list_runs(repo):
        try:
            state = run.refresh()
        except Exception:  # one unreadable run is not a reason to look at no other
            continue
        if _holds(state):
            found.append(run)
    return found


def _merged_ids(cfg: Config, repo: Path) -> set[str]:
    """The ids of the items that are `status: done` in the backlog file at `origin/<fork_from>`, as the last fetch
    left it."""
    tip = gitops.commit_at(repo, f"refs/remotes/origin/{cfg.project.fork_from}")
    return {i.id for i in work_source.items_at(cfg, repo, tip) if i.status == "done"} if tip else set()


def release_merged(cfg: Config, repo: Path, fetch: bool = False) -> list[str]:
    """Release the claims of this clone's runs whose item is merged: a run of this clone whose own `state["claim"]`
    is unreleased and not lost, whose status is `done`, and whose item is `status: done` in the backlog file at
    `origin/<fork_from>` (`reason: merged`). It also tries again the release of an ended run of this clone whose
    own release failed (`failed`, `cancelled` or archived, its claim unreleased and not lost; no `sync` comes again
    to it), with its own reason and no merge to wait for. Returns the released item ids.

    Only the claimant's machine releases its claims (D4): a clone with no such run reads nothing and pushes nothing,
    whatever `origin` holds. `fetch` first brings `origin/<fork_from>` up to date, and only when there is a `done` run
    to release. Each release holds the run's claim lock, and the run's state is read again under it, so a live runner
    of the same run never races it. Never raises: a failure is `claim_release_failed` on the run (one line of at most
    `TEXT_MAX` characters), tried again by the next call."""
    released: list[str] = []
    try:
        repo = Path(repo)
        git_on = (backlog_path(cfg.work_source) is not None and not integrations_run.github_off(cfg)
                  and not integrations_run.ghe_off(cfg, repo)
                  and not integrations_run.gitlab_off(cfg, repo))  # no push while off
        if not git_on and cfg.hosts.tracker != "azure_boards":
            return released
        runs = _candidates(repo)
        boards = [run for run in runs if (_row(run.state) or {}).get("where") == "boards"]
        released += _release_boards_merged(cfg, boards)
        runs = [run for run in runs if run not in boards] if git_on else []
        if not runs:
            return released
        waiting = [run for run in runs if not _ended(run.state)]
        if fetch and waiting:
            gitops.fetch_remote_branch(repo, cfg.project.fork_from)
        merged = _merged_ids(cfg, repo) if waiting else set()
        for run in runs:
            item = str((_row(run.state) or {}).get("item"))
            if (_ended(run.state) or item in merged) and _release_merged(cfg, run, item):
                released.append(item)
    except Exception as exc:  # the caller (a refresh, a watch, an archive) is never stopped by this
        _log_failure(run=None, item="?", exc=exc)
    return released


BOARDS_MERGE_READS_MAX = 10  # pull request reads one `release_merged` pass makes for the claims on work items


def _pr_outcome(cfg: Config, run: Run) -> str:
    """What became of a `done` Boards run's pull request: `merged`, `closed` (abandoned), or "" (still open, never
    opened, or the forge could not be read: the run is looked at again next pass). Never raises."""
    from agentflow import config_trust, forge  # here: they import config, which imports this module's callers

    url = run.state.get("pr_url")
    if not isinstance(url, str) or not url:
        return ""
    try:
        found = forge.for_repo(run.repo, config_trust.pin_hosts(run, cfg)).pr_merge_state(Path(run.repo), url)
    except Exception:  # a host error, or a host that is off: not an answer
        return ""
    return {"MERGED": "merged", "CLOSED": "closed"}.get(found.state, "")


def _release_boards_merged(cfg: Config, runs: list[Run]) -> list[str]:
    """Release the claims on work items of the candidate `runs` (`where: boards`): an ended run's, with its own reason,
    and a `done` run's once its pull request is merged (`merged`) or was closed without merging (`closed`). At most
    `BOARDS_MERGE_READS_MAX` pull request reads, taken in the runs' order: one beyond them waits until an earlier one is
    released."""
    released: list[str] = []
    reads = 0
    for run in runs:
        item = str((_row(run.state) or {}).get("item"))
        reason = _ended(run.state)
        if not reason:
            if reads >= BOARDS_MERGE_READS_MAX:
                continue
            reads += 1
            reason = _pr_outcome(cfg, run)
        if reason and _release_merged(cfg, run, item, reason):
            released.append(item)
    return released


def _release_merged(cfg: Config, run: Run, item: str, reason: str | None = None) -> bool:
    """Release the claim of the candidate `run` (`_holds`) under its claim lock: an ended run's with its own reason,
    a `done` run's (its item merged) with `merged`, or with the `reason` a Boards claim's pull request gave. True when
    it was released."""
    try:
        with _serial(run):
            state = run.refresh()  # again, under the lock: the runner may have moved or released it meanwhile
            if not _holds(state):
                return False
            release_run(cfg, run, _ended(state) or reason or "merged")
            row = _row(run.refresh())
            return bool(row and row.get("released"))
    except Exception as exc:
        _log_failure(run, item, exc)
        return False


def _log_failure(run: Run | None, item: str, exc: BaseException) -> None:
    if run is None:
        return
    try:
        run.emit("claim_release_failed", item=item, error=_error(exc))
    except Exception:  # the log itself can't be written: nothing more to do here
        pass


def sync_quietly(cfg: Config | None, run: Run) -> None:
    """`sync` where nothing may fail: at the end of a runner's turn and after a run-control action. With no `cfg`
    the run's own config is loaded, and only when the run has a claim to sync. A failure is `claim_sync_failed`."""
    try:
        state = run.refresh()
        if _idle(state):
            return
        if cfg is None:
            from agentflow.config import load_config  # only a run with a claim loads its config here
            from agentflow.config_trust import run_config_path

            cfg = load_config(run_config_path(run))
        sync(cfg, run)
    except Exception as exc:
        row = _row(run.state) or {}
        try:
            run.emit("claim_sync_failed", item=str(row.get("item") or "?"), action="sync", error=_error(exc))
        except Exception:  # the log itself can't be written: nothing more to do here
            pass
