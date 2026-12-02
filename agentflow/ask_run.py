"""`agentflow ask`: what must hold before anything is created, and the one-at-a-time lock.

`refusal` is the whole list of reasons an ask does not start, in the order a person should fix them. Each is one line
and each is checked before a run directory, a session or a pinned copy exists. `run_ask` takes the lock, asks
`refusal`, then runs one metered read-only session over a pinned copy of the index and prints only the claims whose
citations resolve in that copy. See docs/agentflow-agentflow-knowledge-graph-k7-proposal.md §1.
"""
from __future__ import annotations

import dataclasses
import fcntl
import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from agentflow import ask, doctor, gitops, governor, graph_pin, graph_store, pack, pipeline, retro, safeio, workspace
from agentflow.agents import make_agents
from agentflow.config import ASK_PIPELINE, Config, Phase, Step, worktrees_root
from agentflow.lanes import Executor
from agentflow.metrics import run_metrics
from agentflow.state import TERMINAL, Run, runs_root

LOCK = "ask.lock"
BUSY = "another ask is running"
REFUSED_EXIT = 2
ASK_MAX_TURNS = 30
ASK_TIMEOUT_S = 600
KEY = "ask/ask"
NO_RESULT = "No valid result.json"  # how `lanes.py` words the stop of a session that gave no usable result
# Stops that end an ask with no claims and exit 0: the session ran out of time or turns, asked a question nobody at the
# terminal can answer mid-ask, or gave no usable result (spec §7).
NOT_FOUND_STOPS = ("step_timeout", "turn_cap", "needs_human")


@contextmanager
def _lock(repo: Path) -> Iterator[bool]:
    """Hold `<runs root>/ask.lock` for the whole ask; yield False at once when another ask holds it (no waiting)."""
    path = runs_root(repo) / LOCK
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _index_missing(cfg: Config, repo: Path) -> bool:
    """True when the base branch has no usable index yet (a missing, corrupt or wrong-schema store)."""
    try:
        graph_store.open_read(graph_store.path_for(pack.state_dir(repo)), checkout=pack.checkout_root(repo)).close()
    except graph_store.Unusable:
        return True
    return False


def _claude_problem(cfg: Config, repo: Path) -> str | None:
    """Why the Claude agent cannot run an ask, or None. It fails closed: anything unknown is a reason."""
    spec = cfg.agents.get("claude")
    if spec is None:
        return "`agents.claude` is not configured"
    if not spec.enabled:
        return "`agents.claude` is disabled"
    check = doctor.agent_check(cfg, repo, "claude")
    if check.status != "ok":
        return doctor.printable(check.detail)
    if "review" not in spec.read_only_roles:
        return "review is not a read-only role"
    return None


def _governor_hold(cfg: Config) -> str | None:
    """The usage window's reason to start nothing now, or None (`observe` and `off` never hold). Like the queue's
    `usage_hold`, a governor that cannot answer holds nothing."""
    try:
        return governor.start_gate(governor.current_usage(cfg), governor.account_of(cfg))
    except Exception:  # noqa: BLE001 - a scheduling aid never stops an ask
        return None


def refusal(cfg: Config, repo: Path, question: str) -> str | None:
    """The first line that stops this ask, or None: the graph is off, no index, a bad question, no usable Claude
    agent, a held usage governor (in that order)."""
    if not cfg.graph.enabled:
        return "the knowledge graph is off (graph.enabled)"
    if _index_missing(cfg, repo):
        return "no index yet: run agentflow graph build"
    if not ask.check_question(question):
        return "the question is empty, too long or holds control characters"
    problem = _claude_problem(cfg, repo)
    if problem is not None:
        return f"ask needs the Claude agent: {problem}"
    hold = _governor_hold(cfg)
    if hold is not None:
        return f"usage governor: {hold}"
    return None


def run_ask(cfg: Config, repo: Path, question: str, *, as_json: bool = False) -> int:
    """Answer `question` from the base branch's index: 0 an answer or `not found in the index`, 1 the session stopped
    (`read_only_edit`, `blocked`, `failed`, `cancelled`), 2 refused before anything was created (spec §7)."""
    repo = Path(repo).resolve()
    with _lock(repo) as held:
        if not held:
            print(BUSY, file=sys.stderr)
            return REFUSED_EXIT
        line = refusal(cfg, repo, question)
        if line is not None:
            print(line, file=sys.stderr)
            return REFUSED_EXIT
        with retro._signals_interrupt():
            return _Ask(cfg, repo, question, as_json).go()


class _Ask:
    """One ask, from its record to its printed answer; every path ends the record terminal and removes what it made."""

    def __init__(self, cfg: Config, repo: Path, question: str, as_json: bool) -> None:
        self.cfg = cfg
        self.repo = repo
        self.question = question
        self.as_json = as_json
        self.worktree: Path | None = None

    def go(self) -> int:
        run = Run.create(self.cfg, self.repo, ASK_PIPELINE, {}, engine_pipeline=True)
        self.run = run
        lock = run.lock()
        if not lock.acquire():
            run.emit("run_failed", reason=f"another runner holds the lock of the new record {run.id}")
            print(f"error: another runner holds the lock of the new record {run.id}", file=sys.stderr)
            return 1
        try:
            return self._go()
        except BaseException as exc:  # Ctrl-C, SIGTERM and SIGHUP too: the record never stays `running`
            self._end_failed(exc)
            if isinstance(exc, Exception):
                print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        finally:
            graph_pin.release(run)
            if self.worktree is not None:
                gitops.remove_worktree(self.repo, self.worktree)
            lock.release()

    def _end_failed(self, exc: BaseException) -> None:
        run = self.run
        try:
            run.refresh()
            if run.state["status"] in TERMINAL:
                return
            if isinstance(exc, Exception):
                run.emit("run_failed", reason=f"{type(exc).__name__}: {exc}"[:2000])
            else:
                run.emit("run_cancelled", reason=f"interrupted: {type(exc).__name__} {exc}".rstrip()[:2000])
        except Exception:  # noqa: BLE001 - the log is out of reach: nothing more can be recorded
            pass

    def _go(self) -> int:
        cfg, run = self.cfg, self.run
        why = graph_pin.pin_copy(cfg, self.repo, run)
        if why is not None:
            print(f"the index could not be copied: {why}", file=sys.stderr)
            run.emit("run_failed", reason=f"the index could not be copied: {why}"[:2000])
            return REFUSED_EXIT
        run.refresh()
        pinned = run.state.get("graph") or {}
        commit = str(pinned.get("commit") or "")
        run.emit("ask_started", question_len=len(self.question), question_sha=ask.question_sha(self.question),
                 commit=commit)
        worktree = (worktrees_root(cfg, self.repo) / run.id).resolve()
        gitops.add_detached_worktree(self.repo, worktree, commit)
        self.worktree = worktree
        run.emit("run_updated", worktree=str(worktree), base_sha=commit)
        shared, tree = gitops.git_state(worktree, None), gitops.tree_state(worktree)

        local = dataclasses.replace(
            cfg, defaults=dataclasses.replace(cfg.defaults, step_timeout_min=max(1, ASK_TIMEOUT_S // 60)),
            hitl={**cfg.hitl, "notify": []})  # the person is at the terminal: a stop notifies nobody
        step = Step(id="ask", type="agent", role="review", prompt="ask_step.md")
        phase = Phase(name=ASK_PIPELINE, agent="claude", model=None, skip_if=None, steps=[step])
        executor = Executor(local, run, make_agents(local), pipeline._ctx(local, run, worktree), {}, briefs=False)
        outcome = executor.run_agent_step(phase, step, KEY, extra={"question": self.question}, role="review",
                                          size=False, turn_cap=ASK_MAX_TURNS)
        run.refresh()

        if self._edited(worktree, shared, tree):
            run.emit("guard_violation", key=KEY, kind="read_only_edit")
            run.emit("run_failed", kind="read_only_edit", reason="the ask session changed the checkout")
            print("the ask session changed files; no claim is printed", file=sys.stderr)
            print(ask.format_cost(self._cost()))
            return 1
        claims: list = []
        if outcome == "done":
            claims = ask.parse_claims(self._result())
        else:
            waiting = run.state.get("waiting") or {}
            kind = waiting.get("kind")
            no_result = kind == "blocked" and str(waiting.get("summary") or "").startswith(NO_RESULT)
            if kind not in NOT_FOUND_STOPS and not no_result:
                run.emit("run_failed", kind=str(kind or "stopped"), reason=str(waiting.get("summary") or "")[:2000])
                print(f"the ask session stopped ({kind or 'stopped'}); see the record {run.id}", file=sys.stderr)
                print(ask.format_cost(self._cost()))
                return 1
        return self._answer(claims, commit)

    def _edited(self, worktree: Path, shared: dict, tree: dict) -> bool:
        """The session changed the checkout: a `read_only_edit` guard tripped, or the git state or tree differ."""
        for event in self.run.events.read():
            if event["type"] == "guard_tripped" and any(
                    isinstance(v, dict) and v.get("kind") == "read_only_edit" for v in event.get("violations") or []):
                return True
        return gitops.git_state(worktree, None) != shared or gitops.tree_state(worktree) != tree

    def _result(self) -> object:
        """The session's raw result, or None when it is missing, too large or not JSON (zero claims)."""
        try:
            data = safeio.read_bytes(self.run.result_path(KEY), workspace.RESULT_LIMIT)
            return None if data is None else json.loads(data.decode("utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            return None

    def _cost(self) -> dict:
        m = run_metrics(self.run.events.read(), datetime.now(UTC))
        return {"usd": m["cost_usd"], "tokens": sum(m["tokens"].values()),
                "turns": sum(sum(r["turns"]) for r in m["by_step_kind"].values())}

    def _answer(self, claims: list, commit: str) -> int:
        run = self.run
        copy = graph_pin.snapshot_path(run)
        kept: list = []
        dropped: list = []
        if claims and copy is not None:
            conn = graph_store.open_read(copy, checkout=pack.checkout_root(self.repo))
            try:
                kept, dropped = ask.check_claims(claims, lambda node_id: graph_store.node(conn, node_id))
            finally:
                conn.close()
        elif claims:
            dropped = [ask.Dropped("unknown_node") for _ in claims]
        cost = self._cost()
        run.emit("ask_answered", kept=len(kept), dropped=[d.reason for d in dropped], cost=cost)
        run.emit("run_finished", by="runner")
        answer = ask.Answer(ask.question_sha(self.question), commit, tuple(kept), tuple(dropped), cost, run.id)
        print(ask.render_json(answer) if self.as_json else ask.render_text(answer))
        return 0


__all__ = ["ASK_MAX_TURNS", "ASK_TIMEOUT_S", "BUSY", "KEY", "LOCK", "REFUSED_EXIT", "refusal", "run_ask"]
