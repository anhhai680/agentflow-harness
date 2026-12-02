"""`agentflow ask`: what must hold before anything is created, and the one-at-a-time lock.

`refusal` is the whole list of reasons an ask does not start, in the order a person should fix them. Each is one line
and each is checked before a run directory, a session or a pinned copy exists. `run_ask` takes the lock, asks
`refusal`, and (once the session is built) runs it. See docs/agentflow-agentflow-knowledge-graph-k7-proposal.md §1.
"""
from __future__ import annotations

import fcntl
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from agentflow import ask, doctor, governor, graph_store, pack
from agentflow.config import Config
from agentflow.state import runs_root

LOCK = "ask.lock"
BUSY = "another ask is running"
REFUSED_EXIT = 2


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
    """Answer `question` from the base branch's index. Exit 2 means it was refused and nothing was created."""
    with _lock(repo) as held:
        if not held:
            print(BUSY, file=sys.stderr)
            return REFUSED_EXIT
        line = refusal(cfg, repo, question)
        if line is not None:
            print(line, file=sys.stderr)
            return REFUSED_EXIT
        print("error: the ask session is not built yet", file=sys.stderr)
        return 1


__all__ = ["BUSY", "LOCK", "REFUSED_EXIT", "refusal", "run_ask"]
