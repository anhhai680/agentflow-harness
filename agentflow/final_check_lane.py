"""`finish`'s full `verify` run on the final tree, and the session that fixes what it finds (`final_fix`)."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from agentflow.config import Config, Phase, Step
from agentflow.gates import failure_report, gates_ok, record_results, run_gates_reusing
from agentflow.guards import snapshot
from agentflow.hitl import raise_hitl

if TYPE_CHECKING:
    from agentflow.state import Run

Outcome = Literal["done", "skipped", "stopped"]
DONE_STATUSES = ("done", "unchanged")
FINAL_FIX = "final_fix"  # `finish`'s session that fixes what the full verify run on the final tree found
FINAL_FIX_MESSAGE = "Fix what the full verify run found"


class FinalCheckLane:
    """`final_check` for `lanes.Executor`; relies on its `cfg`, `run`, `worktree`, `run_agent_step`, `_plain` and
    `_sync_report`."""

    cfg: Config
    run: Run
    worktree: Path
    # provided by the other mixins of `lanes.Executor`; annotations only, so they never shadow the real methods
    run_agent_step: Callable[..., Outcome]
    _plain: Callable[[Phase], Phase]
    _sync_report: Callable[[list[str], str], str]

    def final_check(self, phase: Phase, step: Step, key: str) -> Outcome:
        """The full `verify` set, once, on the committed tree `finish` is about to audit and push, when some step ran
        only the affected tier (`gates.deferred_full`). A pass (or a pass reused for this tree or these inputs) is
        "done", and its results are the audit's evidence. A failure goes to a session of the `sync` step, at the
        full tier, whose gates and fix loop decide and whose work the runner commits (`<key>/final_fix`); with no
        such session to run, or once it is already done, it is the audit's `gate_failed` stop. "stopped" = a human.
        A final fix that stopped is resumed by `run_finish` before anything else (`_final_fix_open`)."""
        tree = snapshot(self.worktree)
        results = run_gates_reusing(self.cfg, self.run, key, "verify", self.worktree, self.run.gate_log_dir(key), tree)
        record_results(self.run, key, results, tree)
        if gates_ok(results):
            return "done"
        failed = [r for r in results if not (r.passed or r.skipped)]
        done = (self.run.state["steps"].get(f"{key}/{FINAL_FIX}") or {}).get("status") in DONE_STATUSES
        if step.sync is not None and step.sync.fix_loop and not done:
            return self._final_fix(phase, step.sync, key, failed)
        raise_hitl(self.cfg, self.run, "gate_failed", key,
                   f"Gates failed on the tree {key} would push: {', '.join(r.name for r in failed)}.",
                   extra=failure_report(failed))
        return "stopped"

    def _final_fix(self, phase: Phase, sync: Step, key: str, failed: list | None) -> Outcome:
        """Run `<key>/final_fix`, a session of the `sync` step that checks the `verify` set at the full tier and whose
        work the runner commits; `failed` starts it in its fix loop, None resumes it (or starts it again)."""
        fixer = dataclasses.replace(sync, gates="verify", gate_tier="full", commit=True, message=FINAL_FIX_MESSAGE)
        return self.run_agent_step(self._plain(phase), fixer, f"{key}/{FINAL_FIX}",
                                   extra={"sync_report": self._sync_report([], "")}, role=sync.role, fix_first=failed)

    def _final_fix_open(self, key: str) -> bool:
        """`<key>/final_fix` started and is not finished (a stop, an approval or a retry left it open)."""
        rec = self.run.state["steps"].get(f"{key}/{FINAL_FIX}")
        return rec is not None and rec.get("status") not in (*DONE_STATUSES, "skipped")
