"""A step's gates while it runs, mixed into `lanes.Executor`.

`StepGates` runs a step's gates and doc checks at the tier the step gets, starts a fix attempt with the failed tests,
and waits for the other gates when one timed out. The tier rules come from `gate_tier.py`. `run_lockfiles` runs the
vuln lane's frozen installs.
"""

from __future__ import annotations

import subprocess
import time
from typing import TYPE_CHECKING

from agentflow import gate_registry, gate_report, gate_tier, pin_lane, verification
from agentflow.config import gate_timeout_s
from agentflow.flow_control import halted
from agentflow.gate_select import LOCKFILES, matching
from agentflow.gates import GateResult, gates_ok, record_results, run_doc_checks, run_gates_reusing
from agentflow.gates import resolve as resolve_gates
from agentflow.gitops import GitError, changed_since
from agentflow.guards import HARDENED, changed_paths, snapshot

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from agentflow.config import Config, Step
    from agentflow.state import Run
    from agentflow.step_state import StepRun

TIMEOUT_POLL_S = 10.0  # how often a timed-out gate looks again for the other gates it waits on (`_settle_timeouts`)


def _seconds(seconds: float) -> str:
    """A gate's timeout for a stop summary: `1.2 s`, or minutes from a minute on (`30 min`)."""
    return f"{seconds / 60:g} min" if seconds >= 60 else f"{seconds:g} s"


def run_lockfiles(cfg: Config, run: Run, worktree: Path, key: str) -> list[GateResult]:
    """In a vuln run, run (or reuse) the frozen installs of `gate_sets.lockfiles` whose `inputs` match a file changed
    since the merge base (`pin_lane.comparison_sha`), and record them on `key`; [] for any other run, with no such set
    or with no member to run. Changes that cannot be read are one failing result named `lockfiles`, never []."""
    if run.state.get("pipeline") != "vuln" or LOCKFILES not in cfg.gate_sets:
        return []
    tree = ""
    try:
        tree = snapshot(worktree)
        changed = changed_paths(worktree, pin_lane.comparison_sha(run), tree)
    except (GitError, subprocess.CalledProcessError, OSError, UnicodeError) as exc:
        results = [GateResult(LOCKFILES, False, False, "the files changed since the merge base cannot be read", None,
                              str(exc))]
    else:
        names = [g.name for g in resolve_gates(cfg, LOCKFILES) if matching(g, changed)]
        if not names:
            return []
        results = run_gates_reusing(cfg, run, key, names, worktree, run.gate_log_dir(key), tree)
    record_results(run, key, results, tree, with_tail=True)
    return results


class StepGates:
    """The in-step gate methods of `lanes.Executor`."""

    cfg: Config
    run: Run
    worktree: Path
    # provided by `lanes.Executor` and its other mixins; annotations only, so they never shadow the real methods
    _stop: Callable[..., str]
    _gate_report: Callable[[list[GateResult]], str]
    _ci_tier: Callable[[Step, str], dict | None]
    _test_edges: Callable[[Sequence[str], Sequence[str]], list[tuple[str, str]]]
    _accepted_unfinished: Callable[[str], list[dict]]

    def _failed_gates(self, sr: StepRun) -> list[GateResult] | None:
        """The step's gates, then its doc checks (`checks:`, on the diff since the step started); the failed ones.
        None when the step stopped or the run was halted while a timed-out gate waited (`_settle_timeouts`).

        A gate that already passed in this run on the tree the step has now, with the same command, is not run
        again (`run_gates_reusing`): that covers a `gates_first` step whose session changed nothing, and a step that
        changed nothing after another step gated the same tree. In a fix attempt, the gates the last attempt named
        run first; while one of them still fails, the rest wait for the next attempt (they still run, on the final
        tree, before the step can finish)."""
        results: list[GateResult] = []
        tree = snapshot(self.worktree)
        if sr.step.gates:
            names = [g.name for g in resolve_gates(self.cfg, sr.step.gates)]
            first = [n for n in dict.fromkeys(self._last_fix_gates(sr)) if n in names] if sr.fixes else []
            log_dir = self.run.gate_log_dir(sr.key)
            tiered = self._gate_tier(sr, tree)
            self._note_untested(sr)

            def run_set(which: list[str]) -> list[GateResult] | None:
                got = run_gates_reusing(self.cfg, self.run, sr.key, which, self.worktree, log_dir, tree, **tiered)
                record_results(self.run, sr.key, got, tree, with_tail=True)
                return self._settle_timeouts(sr, got, tree)

            if first:
                affected_failed = self._failed_first(sr, first, tree)
                if affected_failed:  # the failed tests still fail: another fix attempt, with no full run in between
                    return affected_failed
                settled = run_set(first)
                if settled is None:
                    return None
                results = settled
                if gates_ok(results):
                    rest = [n for n in names if n not in first]
                    more = run_set(rest) if rest else []
                    if more is None:
                        return None
                    results += more
                else:
                    self.run.emit("gates_deferred", key=sr.key, tree=tree, gates=[n for n in names if n not in first])
            else:
                settled = run_set(names)
                if settled is None:
                    return None
                results = settled
        if sr.step.checks:
            docs = self.cfg.project.docs
            checks = run_doc_checks(sr.step.checks, self.worktree, sr.start_head, docs["idea"], docs["decisions"])
            record_results(self.run, sr.key, checks, tree, with_tail=True)
            results += checks
        return [] if gates_ok(results) else [r for r in results if not (r.passed or r.skipped)]

    def _settle_timeouts(self, sr: StepRun, results: list[GateResult], tree: str) -> list[GateResult] | None:
        """A gate that timed out is no fault of the code the session wrote, so it costs no fix attempt: the runner
        waits (up to the longest timeout among the timed-out gates) for the full-tier gates other runs had running
        when it timed out (`gate_registry`), then runs just the timed-out gates once more.

        Returns `results` with each timed-out gate replaced by its retry's result (a retry that fails is an
        ordinary failure). None when the step stopped as `gate_timeout` (a retry timed out too) or a human paused
        or ended the run during the wait. Every result is recorded: the first ones by the caller, the retry here."""
        timed = [r for r in results if r.timed_out]
        if not timed:
            return results
        names = [r.name for r in timed]
        max_wait_s = max(gate_timeout_s(self.cfg, g) for g in resolve_gates(self.cfg, names))
        others = gate_registry.running(exclude_run=self.run.id)
        self.run.emit("gate_timeout_wait", key=sr.key, gates=names, max_wait_s=max_wait_s,
                      waited_on=[f"{e.repo}/{e.run}/{e.gate}" for e in others])
        deadline = time.monotonic() + max_wait_s
        pending = set(others)
        while pending:
            if halted(self.run.refresh()["status"]):
                return None
            left = deadline - time.monotonic()
            if left <= 0:
                break
            time.sleep(min(TIMEOUT_POLL_S, left))
            pending &= set(gate_registry.running(exclude_run=self.run.id))
        if halted(self.run.refresh()["status"]):
            return None
        retry = run_gates_reusing(self.cfg, self.run, sr.key, names, self.worktree, self.run.gate_log_dir(sr.key), tree,
                                  **self._gate_tier(sr, tree))
        record_results(self.run, sr.key, retry, tree, with_tail=True)
        again = [r for r in retry if r.timed_out]
        if again:
            limits = {g.name: gate_timeout_s(self.cfg, g) for g in resolve_gates(self.cfg, [r.name for r in again])}
            what = ", ".join(f"`{r.name}` (timeout {_seconds(limits[r.name])})" for r in again)
            waited = (f"; it waited on {', '.join(f'{e.repo}/{e.run}/{e.gate}' for e in others)}"
                      if others else "; no other gate was running")
            self._stop(sr, "gate_timeout",
                       f"Gate timed out twice, once more after waiting for the other gates: {what}{waited}. "
                       "Raise the gate's `timeout_min`, or look at why it is slow.", extra=self._gate_report(again))
            return None
        by_name = {r.name: r for r in retry}
        return [by_name.get(r.name, r) if r.timed_out else r for r in results]

    def _gate_tier(self, sr: StepRun, tree: str) -> dict:
        """`run_gates_reusing`'s `tier` and `changed` for the step: at `gate_tier: affected`, the paths that differ
        between the commit the step started on and `tree`, and the paths of the commits a person had accepted while the
        step was unfinished (the start commit can hold them, so the comparison alone would leave their tests out). A step
        with no start commit runs the full tier.

        With `verify.evidence: ci`, the verify step runs at the affected tier too: its paths are everything the run
        changed since its fork commit, plus the test files its pinned snapshot says import them. A gate with no
        `affected` command still runs in full (`gates.run_gates`), and a run whose changes cannot be read runs the full tier.

        A `ci` step's fix session under that evidence names its own paths (`extra["ci_fix_paths"]`, one per line): the
        run's changes and the files the failed check's log names, so its gates run at the affected tier too, over those
        and what the step itself changed."""
        fix_paths = gate_tier.fix_paths(sr.extra)
        ci_tier = None if fix_paths else self._ci_tier(sr.step, sr.key)
        touched = self._touched(sr, tree)
        tier = gate_tier.choose(fix_paths, ci_tier, sr.step.gate_tier, sr.start_head, touched)
        return tier if tier is not None else {"tier": "affected", "changed": touched}

    def _touched(self, sr: StepRun, tree: str) -> list[str] | None:
        """The paths the step changed: those that differ between its start commit and `tree` (a renamed file gives both
        names), and those a person accepted while it was unfinished. None with no start commit or when git cannot say."""
        if not sr.start_head:
            return None
        try:
            changed = set(changed_paths(self.worktree, sr.start_head, tree))
        except (subprocess.CalledProcessError, OSError, UnicodeError):
            return None
        changed.update(p for e in self._accepted_unfinished(sr.key) for p in e.get("paths") or [])
        return sorted(changed)

    def _ci_verifies(self, key: str) -> bool:
        """Whether `key` is the verify step of a run whose evidence is CI's."""
        return self.cfg.verify.evidence == "ci" and key == verification.VERIFY_KEY

    def _ci_scope(self, step: Step) -> tuple[list[str], list[str]] | None:
        """For the verify step with CI as the evidence: the paths its affected tier runs over (the changes since the
        fork commit, then the test files that import them) and the changed paths no test file was found for and no
        verify gate's `affected.paths` matches. None when the fork commit or the changes cannot be read."""
        base = self.run.state.get("base_sha")
        if not isinstance(base, str) or not base:
            return None
        try:
            changed = changed_since(self.worktree, base)
        except GitError:
            return None
        patterns = [p for g in resolve_gates(self.cfg, step.gates) if g.affected is not None for p in g.affected.paths]
        return gate_tier.ci_scope(changed, self._test_edges(changed, patterns), patterns)

    def _note_untested(self, sr: StepRun) -> None:
        """Record `untested_paths` once for a verify gate set that ran on CI's evidence, when it has paths."""
        scope = self._ci_scope(sr.step) if self._ci_verifies(sr.key) else None
        if scope and scope[1]:
            self.run.emit("untested_paths", key=sr.key, paths=scope[1])

    def _last_fix_gates(self, sr: StepRun) -> list[str]:
        """The gates the step's latest `fix_attempt` named: the ones its fix was for."""
        attempts = [e for e in self.run.events.read() if e["type"] == "fix_attempt" and e.get("key") == sr.key]
        return [str(name) for name in (attempts[-1].get("gates") or [])] if attempts else []

    # -- G2: a fix round starts with the failed tests, and a step runs a gate's full set at most twice

    def _full_failures(self, sr: StepRun, gate: str) -> int:
        """How many full-tier runs of `gate` failed (not skipped, not timed out) at `sr.key` since the step's latest
        `step_started` or approval (an approved stop starts the step's budget again, as it does `fix_attempts`).
        Read from the events, so the count survives a restart."""
        events = self.run.events.read()
        started = max((e["seq"] for e in events if e["type"] in ("step_started", "hitl_approved")
                       and e.get("key") == sr.key), default=0)
        return sum(1 for e in events if e["type"] == "gate_result" and e.get("key") == sr.key and e["seq"] > started
                   and e.get("gate") == gate and e.get("tier", "full") == "full" and not e.get("passed")
                   and not e.get("skipped") and not e.get("timed_out"))

    def _note_failed_paths(self, sr: StepRun, failed: list[GateResult]) -> None:
        """Fill `sr.failed_paths` for each failed full-tier result of a gate that has an `affected` command: the
        files its report (else its output tail) names (`gate_report.failed_paths`). `[]` when none is named."""
        runs = [(r, g.affected.paths) for r in failed if r.tier == "full" and not r.skipped and not r.timed_out
                and (g := self.cfg.gates.get(r.name)) is not None and g.affected is not None]
        if not runs:
            return
        tracked = self._tracked_paths()
        for r, patterns in runs:
            sr.failed_paths[r.name] = gate_report.failed_paths(r.report, r.raw_tail, tracked, patterns)

    def _tracked_paths(self) -> set[str]:
        """The files of the work tree as it is now (a snapshot, so a file the session added counts), or none."""
        tree = snapshot(self.worktree)
        proc = subprocess.run(["git", *HARDENED, "ls-tree", "-r", "-z", "--name-only", tree], cwd=self.worktree,
                              capture_output=True, text=True, encoding="utf-8", errors="surrogateescape", check=False)
        return {p for p in proc.stdout.split("\0") if p} if proc.returncode == 0 else set()

    def _failed_first(self, sr: StepRun, names: list[str], tree: str) -> list[GateResult] | None:
        """The affected-tier round of a fix attempt: each of `names` (the gates the last fix was for) that has an
        `affected` command and failed files on record runs on those files plus what changed since its latest full
        failure, one gate at a time. Returns the results that failed, or None when nothing ran or all passed (the
        full set follows then: an affected pass is never evidence). A timed-out result is no G2 failure: it is
        dropped, and the full run that follows deals with the timeout (`_settle_timeouts`)."""
        events = self.run.events.read()
        last = next((e for e in reversed(events) if e["type"] == "fix_attempt" and e.get("key") == sr.key), None)
        recorded = (last or {}).get("failed_paths") or {}
        failed: list[GateResult] = []
        for name in names:
            gate = self.cfg.gates.get(name)
            if gate is None or gate.affected is None:
                continue
            paths = list(sr.failed_paths.get(name) or (recorded.get(name) or {}).get("paths") or [])
            if not paths:
                continue
            base = next((e.get("tree") for e in reversed(events) if e["type"] == "gate_result" and e.get("key") == sr.key
                         and e.get("gate") == name and e.get("tier", "full") == "full" and not e.get("passed")
                         and not e.get("skipped") and not e.get("timed_out") and e.get("tree")), None)
            try:
                since = changed_paths(self.worktree, str(base), tree) if base else []
            except (subprocess.CalledProcessError, OSError):
                since = []
            got = run_gates_reusing(self.cfg, self.run, sr.key, [name], self.worktree, self.run.gate_log_dir(sr.key),
                                    tree, tier="affected", changed=[*dict.fromkeys([*paths, *since])])
            record_results(self.run, sr.key, got, tree, with_tail=True)
            failed += [r for r in got if not (r.passed or r.skipped or r.timed_out)]
        return failed or None
