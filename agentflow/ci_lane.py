"""The `ci` step: wait for GitHub CI on the run's pull request, fix what fails, mark it ready. Never merge, except
for a lane `ci.auto_merge` lists (`_auto_merge`).

The runner does every `gh` call and every push; an agent only edits the tree, under the same guards as any
step, plus the step's `forbid`. Each round is:

1. Poll `gh pr checks` every `ci.poll_s` seconds (the first wait comes before the first poll, so a check that
   has not restarted yet is not read as this round's). A pause or a cancel ends the wait. GitHub reporting no
   checks for `ci.appear_min` minutes, or any still pending after `ci.timeout_min`, is a `ci_failed` stop, unless
   GitHub calls the pull request `CONFLICTING`: it runs no pull-request CI on a branch that cannot merge, so the
   target is brought in through the pipeline's `finish` sync and pushed (`ci_synced`, at most `ci.sync_rounds` since a
   human's approval, then a `blocked` stop) and the round is watched again (`_conflict_sync`). With
   `ci.watch_max_h` above 0, checks still pending at `ci.timeout_min` are watched instead: the run is held
   (`run_held`, reason `ci_pending`, which frees its queue slot) for up to that many hours of wall-clock time, and
   a human is told once that nothing is needed. During the watch a `gh` error or no checks is no verdict; past its
   end the hold ends, then the `ci_failed` stop is raised. Every way out of the watch ends the hold, once.
2. All passing or skipped: in a vuln run with `vuln.dependency_review`, GitHub's dependency review of the pushed head
   must name no new advisory at or above `vuln.min_severity` (`vuln.review_dependencies`); a hit is a `new_advisory`
   stop and a review that cannot be read a `dependency_review_failed` one, and a person's approval accepts that head
   only. With `verify.evidence: ci` (and the audit's `waiting_ci` finding), the named checks (`verify.ci_checks`) of the
   pushed commit must pass first (`_evidence`, `ci_evidence.judge`): `ci_evidence` is recorded and the conformance
   audit run again. A named check that fails takes the fix path below; one that is still running past
   `ci.timeout_min` is a `ci_failed` stop; one that never reports within `ci.appear_min` is `ci_evidence_missing`,
   and the verify gates run in full on the pushed tree instead (`ci_local_verified`; a failure goes to the fix path).
   No pull request is marked ready or merged for a commit with neither (`_evidenced`). Then refresh the pull request's body and mark it ready. A run of a lane `ci.auto_merge` lists then merges
   the pull request itself when it is eligible and mergeable (`_auto_merge`, `auto_merge.py`); every other run, and
   an eligible one that is not mergeable, finishes with the pull request ready for review.

A draft opened early (`ci.early_pr_after`, `pr_opened` with `early`) is watched only once `finish` has audited and
updated it (`pr_updated`); before that the step stops as if no pull request were open. Its checks are read only while
GitHub's head for it (`headRefOid`) is the sha the runner pushed last (`pr_updated`, the merge `finish` pushes again
for a conflicting PR, or a fix round's `ci_round`): until then they count as none yet, under the same `appear_min` and
watch limits, so the early push's checks never pass it. A head GitHub moved ahead of that sha by merging the target in
(its "Update branch") and that adds no other commit is adopted (`head_adopted`, `_adopt_head`) and read; any other
head stays stale.
3. A failure: run the step's `gates` (the environment), then its `fix` session with the failed jobs' logs. The
   session's own gates hold before the runner commits. A commit is pushed (in a vuln run only once the probe on it
   passed, `conformance.probe_before_push`, so a fix that pins the package back stops there); no commit means the
   session found nothing in the code to change, so the failed jobs run again, at most `ci.rerun_rounds` times.
4. After `ci.fix_rounds` fixes, a `ci_failed` stop. A human's approval earns fresh rounds.

On Azure Repos the same loop runs (`docs/agentflow-issue-158-proposal.md`, section 3), with these differences: each poll
first queues the draft's builds (`queue_builds`), a rerun requeues the failed build policies instead of rerunning jobs,
the non-check policies are recorded as `ci_policies` once per change, `checks_at` takes the pull request's url, and a
pull request published with a `[WIP]` title (`ci_wip_published`) is marked ready with its own title back. There is no
dependency review there.

On GitLab the same loop watches the merge request's head pipeline (issue-281). The head is always checked against the
pushed sha, a pipeline that does not count is no checks yet (`ChecksNotReady`), commit statuses alone pass only after
`ci.appear_min`, and failures a job is allowed are recorded (`ci_gitlab_lane`). A listed lane then merges, or `merge`
leaves the merge request ready for a person (`forge.MergeSkipped`). There is no dependency review there either.
"""

from __future__ import annotations

import subprocess
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from agentflow import auto_merge, azure_checks, claim_sync, forge, overlays
from agentflow.autonomy import AUTO_BY
from agentflow.ci_evidence import EVIDENCE_GATE_SET, Judgement, ci_paths_changed, effective_ci_paths, judge, left_to_ci
from agentflow.ci_gitlab_lane import (FAILED_UNSEEN, MERGE_LATE, STATE_UNREAD, CIGitLabLane, host_name, job_word,
                                      none_yet)
from agentflow.ci_target import target_red_note
from agentflow.config import PR_SYNC_PIPELINE, Config, Phase, Step
from agentflow.conformance import probe_before_push, recheck, satisfied_by_ci
from agentflow.flow_control import halted
from agentflow.feature_lane import work_item_for
from agentflow.forge import Check, ChecksNotReady, HostError, ManualJobFailed, MergeState
from agentflow.gate_report import failed_paths
from agentflow.gates import failure_report, gates_ok, record_results, run_gates
from agentflow.gates import resolve as resolve_gates
from agentflow.gitops import (GitError, base_contained, changed_since, delete_remote_branch, fetch_remote_branch, head,
                              merge_base, only_target_merged_since, push, remote_branch_sha)
from agentflow.guards import changed_paths, snapshot
from agentflow.hitl import EVENT_EXTRA_MAX, notify_run, raise_hitl
from agentflow.issue_status import link
from agentflow.sync_lane import DEFAULT_ROUNDS, MERGEABLE_TRIES
from agentflow.vuln import REVIEW_STOPS, code_change_paths, review_dependencies
from agentflow.vuln_policy import merge_code_paths

if TYPE_CHECKING:
    from agentflow.reverts import Rate
    from agentflow.state import Run

Outcome = Literal["done", "skipped", "stopped"]
MergeOutcome = Literal["done", "stopped", "wait"]
Verdict = Literal["pass", "fail", "stopped", "conflict"]
GOOD = ("pass", "skipping")
PENDING = ("pending",)
STOP = "ci_failed"
HOLD_REASON = "ci_pending"  # checks still pending after `ci.timeout_min`, watched for up to `ci.watch_max_h`
UNPROVEN_MAX = 20  # the names an `ci_evidence_missing` event lists as unproven
NO_REQUEUE_NOTE = "no code change, and no failed check can be run again on Azure Repos"
POLICIES_SAY = "Azure's policies say a check of"  # the start of the `blocked` stop of a policy that fails with no failed check


def failed_checks(checks: list[Check]) -> list[Check]:
    return [c for c in checks if c.bucket not in (*GOOD, *PENDING)]


def _failed_names(checks: list[Check]) -> list[str]:
    """The sorted names of the failed checks."""
    return sorted({c.name for c in failed_checks(checks)})


class CILane(CIGitLabLane):
    """`run_ci` for `lanes.Executor`; relies on its `cfg`, `run`, `worktree`, `run_agent_step` and
    `runner_commits_only` and `write_pr_body`."""

    cfg: Config
    run: Run
    worktree: Path
    _ci_report: str = ""  # the last fix round's failed-job report, for its `ci_round` event

    def run_ci(self, phase: Phase, step: Step, key: str) -> Outcome:
        self.run.refresh()
        if self.run.state["waiting"] is not None:
            return "stopped"
        events = self.run.events.read()
        opened = [e for e in events if e["type"] == "pr_opened"]
        if not opened or (opened[-1].get("early") and not self._finish_took(events)):
            return self._ci_stop(key, "There is no pull request to watch: `finish` has not opened one.")
        url = str(opened[-1]["url"])
        self._early = bool(opened[-1].get("early"))
        link(self.run, self.cfg)  # a link that failed at `finish` gets another try; a no-op once `issue_linked` is logged
        ready = [i for i, e in enumerate(events) if e["type"] == "pr_marked_ready"]
        lane = str(self.run.state.get("pipeline") or "")
        merges = auto_merge.listed(self.cfg, lane)
        if ready and not (
            merges and not any(e["type"] in ("pr_merged", "auto_merge_skipped") for e in events[ready[-1] :])
        ):
            self.run.emit("step_finished", key=key, status="done", summary=f"ready for review: {url}")
            return "done"
        first = True

        def again() -> None:
            link(self.run, self.cfg)  # and again on every later round, until GitHub lists the link

        while True:
            if not first:
                again()
            first = False
            if self.watch_ci(phase, step, key, url, each_round=again) != "pass":
                return "stopped"
            # GitHub's dependency review: there is none on Azure Repos or GitLab (the call would import `forge_github`)
            review, summary = (("off", "") if self._on_azure() or self._on_gitlab()
                               else review_dependencies(self.cfg, self.run, self.worktree, key, self._pushed_sha()))
            if review in REVIEW_STOPS:
                self._ci_raise(review, key, summary)
                return "stopped"
            if self._ready(key, url) != "done":
                return "stopped"
            if not merges:
                self.run.emit("step_finished", key=key, status="done", summary=f"ready for review: {url}")
                return "done"
            outcome = self._auto_merge(phase, key, url)
            if outcome != "wait":
                return outcome

    def watch_ci(self, phase: Phase, step: Step, key: str, url: str, *,
                 each_round: Callable[[], None] | None = None) -> Literal["pass", "stopped"]:
        """Watch the pull request's CI until it passes ("pass") or a stop is raised ("stopped"): a failing round runs
        a fix session and pushes it, or reruns the checks, up to `ci.fix_rounds` and `ci.rerun_rounds`. `each_round`
        is called at the top of each round after the first."""
        first = True
        while True:
            if not first and each_round is not None:
                each_round()
            first = False
            fixes, reruns = self._rounds(key)
            self.run.emit("ci_watching", url=url, round=fixes + reruns)
            verdict, detail, checks = self._wait(key, url)
            if verdict == "stopped":
                return "stopped"
            self._record_policies(key, url)  # Azure Repos: the non-check policies, once per change
            if verdict == "conflict":  # no CI can start until the target is merged in: sync, push, watch again
                if self._conflict_sync(phase, key, url) != "wait":
                    return "stopped"
                continue
            if verdict == "pass":
                if self._needs_evidence(self._pushed_sha()):  # CI's named checks stand in for the verify gates
                    verdict, detail, checks = self._evidence(key, url)
                    if verdict == "stopped":
                        return "stopped"
            if verdict == "pass":
                return "pass"
            moved = self._moved_target_sync(phase, key, url)  # the red may be the target's own, or fixed there since
            if moved == "stopped":
                return "stopped"
            if moved == "wait":
                continue
            if fixes >= int(self.cfg.ci["fix_rounds"]):
                self._ci_stop(key, f"CI is still failing after {fixes} fix round(s): {detail}." + self._target_note(checks, url),
                              self._report(key, checks))
                return "stopped"
            before = head(self.worktree)
            if self._fix(phase, step, key, self._next_session(key, step), checks) != "done":
                return "stopped"
            if head(self.worktree) != before:
                if not self._push(key, fixes + 1, checks):
                    return "stopped"
            elif reruns < int(self.cfg.ci["rerun_rounds"]):
                if not self._rerun(key, checks, reruns + 1, url):
                    return "stopped"
            else:
                self._ci_stop(key, f"CI failed ({detail}), and the fix session found nothing in the code to change."
                              + self._target_note(checks, url), self._report(key, checks))
                return "stopped"

    def _finish_took(self, events: list[dict]) -> bool:
        """`finish` audited the tree and opened or updated the pull request: a `pr_updated`, or a `pr_opened` that is
        not early, carrying the key of a `finish` step."""
        keys = _finish_keys(self.cfg)
        return any(e.get("key") in keys and (e["type"] == "pr_updated"
                                              or (e["type"] == "pr_opened" and not e.get("early")))
                   for e in events)

    def _pushed_sha(self) -> str:
        """The sha the runner pushed last to the pull request: of the `pr_updated`, `pr_opened`, `ci_round` and
        `base_synced` events (the merge `confirm_mergeable` pushes when GitHub calls the PR conflicting),
        `auto_merge_synced` events (the merge the auto-merge pushes before it merges) and `pr_synced` events (the
        merge a `pr_sync` run pushes) that carry one, the latest by seq; "" when none does. `finish`'s own merge comes before its `pr_updated`, so it never
        shadows it. A merge committed but never pushed names a sha GitHub does not show: that is stale, never a pass."""
        shas = [str(e["sha"]) for e in self.run.events.read()
                if e["type"] in ("pr_updated", "pr_opened", "ci_round", "base_synced", "auto_merge_synced",
                                 "pr_synced", "head_adopted")
                and e.get("sha")]
        return shas[-1] if shas else ""

    def _stale_head(self, url: str) -> str:
        """Why the checks cannot be read yet ("" when they can): for an early draft, a pull request updated after a
        person's commits were accepted (`commits_accepted`) or synced by the auto-merge (`auto_merge_synced`) or the
        watch (`ci_synced`), and always on GitLab. A host head other than the sha pushed last never counts."""
        pushed_again = any(e["type"] in ("commits_accepted", "auto_merge_synced", "ci_synced")
                           for e in self.run.events.read())
        if not (self._early or pushed_again or self._on_gitlab()):
            return ""
        want = self._pushed_sha()
        if not want:  # `_finish_took` guarantees one for a real early PR: none is never read as a match
            return f"no pushed commit is recorded for {url}"
        host = host_name(self.cfg.hosts.forge)
        try:
            got = self._forge().pr_head(self.worktree, url)
        except HostError as exc:
            return f"{host}'s head for {url} could not be read: {exc}"
        if got == want:
            return ""
        if self._adopt_head(want, got):
            return ""
        return f"{host} still shows {url} at {got[:12] or 'no commit'}, not the pushed {want[:12]}"

    def _adopt_head(self, want: str, got: str) -> bool:
        """GitHub's head moved past the pushed sha by itself (its "Update branch" button merges the target in): when
        it descends from `want` and adds no commit but a merge of the target, it is the pushed head from now on
        (`head_adopted`, with the target, which every reader of a pushed sha knows) and its checks count. Any other
        head, one with a commit of someone else's, stays stale."""
        target = self.cfg.project.fork_from
        branch = str(self.run.state.get("branch") or "")
        if not branch or not fetch_remote_branch(self.worktree, branch) or remote_branch_sha(self.worktree, branch) != got:
            return False  # `got` must be the branch's head as origin has it, and be here to be read
        if not only_target_merged_since(self.worktree, target, want, got):
            return False
        self.run.emit("head_adopted", sha=got, target=target, previous=want)
        return True

    def _next_session(self, key: str, step: Step) -> int:
        """The next fix session's number. Sessions are counted, not rounds: a round can reuse no finished session,
        whether its session changed nothing or a human's approval started the rounds again. A session a stop
        interrupted is resumed rather than counted past."""
        prefix = f"{key}/{step.fix.id if step.fix else 'fix'}-"
        rows = {k: r for k, r in self.run.state["steps"].items() if k.startswith(prefix)}
        unfinished = [k for k, r in rows.items() if r.get("status") not in ("done", "unchanged")]
        return int(unfinished[0].rsplit("-", 1)[1]) if unfinished else len(rows) + 1

    def _rounds(self, key: str) -> tuple[int, int]:
        """`(fixes, reruns)` since a human last approved a stop on this step."""
        events = self.run.events.read()
        for index in range(len(events) - 1, -1, -1):
            if events[index]["type"] == "hitl_approved" and events[index].get("key") == key:
                events = events[index + 1 :]
                break
        rounds = [e for e in events if e["type"] == "ci_round"]
        return (sum(1 for e in rounds if e.get("action") == "fix"), sum(1 for e in rounds if e.get("action") == "rerun"))

    def _wait(self, key: str, url: str) -> tuple[Verdict, str, list[Check]]:
        """Poll until the checks settle: `(verdict, what is wrong, checks)`.

        `appear_min` and `timeout_min` are measured on `monotonic`; the watch past `timeout_min` on the wall clock,
        as the runner's other holds are, since `monotonic` stops while the machine sleeps."""
        settings = self.cfg.ci
        poll = float(settings["poll_s"])
        timeout_min = settings["timeout_min"]
        watch_h = settings.get("watch_max_h") or 0
        started = time.monotonic()
        error = ""
        deadline: float | None = None  # epoch seconds: the end of the watch, once it started
        held = False  # a `run_held` not ended yet: the `finally` ends it on any way out not already ended
        try:
            while True:
                time.sleep(poll)
                self.run.refresh()
                if halted(self.run.state["status"]):
                    held = self._end_hold(key, held)
                    return "stopped", "", []
                if self._on_azure() and self.queue_builds(key, url) == "stopped":  # a human is needed
                    held = self._end_hold(key, held)
                    return "stopped", "", []
                waited = (time.monotonic() - started) / 60
                stale = self._stale_head(url)  # a head that is not the pushed sha: none yet
                unready = ""  # why no pipeline counts yet (GitLab), as `stale` says why the head does not
                try:
                    checks = [] if stale else self._forge().checks(self.worktree, url)
                    error = ""
                except ChecksNotReady as exc:
                    checks, error, unready = [], "", str(exc)
                except HostError as exc:  # the host being unreachable for a moment is no verdict on the code
                    checks, error = [], str(exc)
                self._note_manual(key, checks or [])
                manual = self._manual_wait(key, url, checks or [])  # before any verdict, and on every poll
                if manual == "again":
                    continue
                if manual == "stopped":
                    held = False  # it ended the hold
                    return "stopped", "", []
                if not checks and not error and deadline is None:  # none yet: the host has not seen the push, or no CI
                    if waited >= float(settings["appear_min"]):
                        if not stale and self._syncs_conflicts() and self._mergeable(url) == "CONFLICTING":
                            return "conflict", "", []
                        what, after = none_yet(self.cfg.hosts.forge, url)
                        if stale or unready:
                            what, after = stale or unready, ""
                        self._ci_stop(key, f"{what} after {waited:.0f} minutes. {after}".rstrip())
                        return "stopped", "", []
                    continue
                failed = failed_checks(checks or [])
                pending = [c for c in checks or [] if c.bucket in PENDING]
                if checks and not failed and not pending:
                    if self._awaits_pipeline(checks, waited):
                        continue
                    held = self._end_hold(key, held)
                    self._note_allowed(key, checks)
                    return "pass", "", checks
                if checks and failed and all(c.held for c in pending):  # only a person can move what is left
                    held = self._end_hold(key, held)
                    return "fail", ", ".join(_failed_names(checks)), checks
                if deadline is not None:  # watching: a `gh` error or no checks (just after a re-run) is no verdict
                    # a long watch keeps this machine busy for hours: a merge of an item whose run finished here
                    # lands meanwhile, and its claim is this machine's to release (never raises)
                    claim_sync.release_merged(self.cfg, Path(self.run.repo), fetch=True)
                    if time.time() >= deadline:
                        silent = f"{host_name(self.cfg.hosts.forge)} reported no checks"
                        why = error or stale or unready or (f"{len(pending)} check(s) still pending" if checks else silent)
                        held = self._end_hold(key, held)  # before the stop: `metrics` reads the hold's end as a wait's
                        self._ci_stop(key, f"CI did not settle within {timeout_min} minutes and {watch_h} h of "
                                           f"watching: {why}.")
                        return "stopped", "", []
                    continue
                if waited >= float(timeout_min):
                    if float(watch_h) > 0:
                        now = time.time()
                        deadline = now + float(watch_h) * 3600
                        self.run.emit("run_held", key=key, reason=HOLD_REASON,
                                      until=datetime.fromtimestamp(deadline, UTC).isoformat(timespec="seconds"))
                        held = True
                        notify_run(self.cfg, self.run, f"{key}: CI is still running after {timeout_min} min; the run "
                                                       f"watches it for up to {watch_h} h and needs nothing from you.")
                        continue
                    why = error or f"{len(pending)} check(s) still pending"
                    self._ci_stop(key, f"CI did not settle within {timeout_min} minutes: {why}.")
                    return "stopped", "", []
        finally:
            if held:
                self.run.emit("run_hold_ended", key=key)

    _early: bool = False  # the pull request watched is a draft opened early: its head is checked before its checks

    def _end_hold(self, key: str, held: bool) -> bool:
        """End the CI watch's hold if one is open; returns the new `held` (False)."""
        if held:
            self.run.emit("run_hold_ended", key=key)
        return False

    # -- `verify.evidence: ci`: the named checks on the pushed commit stand in for the verify gates

    _judged: Judgement | None = None  # what `_ci_evidence` last read, for the failed names and links
    _local_failed: tuple = ()  # the failed results of the last `_local_full_verify`

    def _needs_evidence(self, sha: str) -> bool:
        """Whether the pull request may not be ready or merged yet: `verify.evidence` is `ci`, the audit left the verify
        gates to CI (a `waiting_ci` finding, or one a `ci_evidence` event met) and `sha` has neither a `ci_evidence`
        event nor a full local pass of the verify gates (`ci_local_verified`) of its own."""
        if self.cfg.verify.evidence != "ci" or not sha:
            return False
        events = self.run.events.read()
        if not left_to_ci(events):
            return False
        return not (satisfied_by_ci(events, sha)
                    or any(e["type"] == "ci_local_verified" and e.get("sha") == sha for e in events))

    def _evidenced(self) -> bool:
        """The negation of `_needs_evidence` for the commit pushed last: `_ready` and `_auto_merge` ask it again."""
        return not self._needs_evidence(self._pushed_sha())

    def _ci_evidence(self, key: str, sha: str, waited_s: float,
                     url: str = "") -> Literal["met", "failed", "pending", "missing"]:
        """Read the named checks of `sha` (its check runs and commit statuses, nothing of another commit) and record
        them: `ci_evidence` when all passed, `ci_evidence_missing` when a name has not reported `appear_min` minutes
        after `waited_s` began (on Azure Repos, with the `unproven` names its builds could not tie to `sha`). A name
        still unreported before that is `pending`. `url` is the pull request's, which only Azure Repos reads."""
        names = list(self.cfg.verify.ci_checks)
        found = self._forge().checks_at(self.worktree, sha, url=url)
        judged = judge(found.check_runs, found.statuses, names)
        self._judged = judged
        if judged.state == "met":
            self.run.emit("ci_evidence", key=key, sha=sha, checks=[c.as_event() for c in judged.counted])
            return "met"
        if judged.state == "missing":
            if waited_s < float(self.cfg.ci["appear_min"]) * 60:
                return "pending"
            extra = {"unproven": [str(n) for n in found.unproven][:UNPROVEN_MAX]} if found.unproven else {}
            self.run.emit("ci_evidence_missing", key=key, sha=sha, missing=list(judged.missing), **extra)
        return judged.state

    def _evidence(self, key: str, url: str = "") -> tuple[Verdict, str, list[Check]]:
        """The verdict on the pushed commit's CI evidence: `pass` (recorded, conformance re-audited), `fail` (a named
        check failed, or the local run that stood in for a check that never reported: the checks are the failures,
        for the fix round) or `stopped` (still pending after `ci.timeout_min`, or the run was paused)."""
        sha = self._pushed_sha()
        poll, limit = float(self.cfg.ci["poll_s"]), float(self.cfg.ci["timeout_min"]) * 60
        started = time.monotonic()
        while True:
            waited = time.monotonic() - started
            state = self._ci_evidence(key, sha, waited, url)
            if state == "met":
                self._recheck(key, sha)
                return "pass", "", []
            if state == "failed":
                judged = self._judged or Judgement(state="failed")
                urls = {c.name: c.url for c in judged.counted}
                host = self._forge()
                rows = [Check(n, "fail", urls.get(n, ""),
                              "" if host.job_of(Check(n, "fail", urls.get(n, ""))) is not None
                              else f"{n} did not pass on {sha[:12]}")
                        for n in judged.failed]
                return "fail", ", ".join(judged.failed), rows
            if state == "missing":
                missing = ", ".join(self._judged.missing) if self._judged else ""
                if self._local_full_verify(key):
                    self._recheck(key, "")
                    return "pass", "", []
                failed = self._local_failed
                return "fail", f"{missing} never reported; the full local run failed: " + ", ".join(r.name for r in failed), [
                    Check(r.name, "fail", "", failure_report([r])) for r in failed]
            if waited >= limit:
                names = ", ".join(self.cfg.verify.ci_checks)
                self._ci_stop(key, f"CI's check(s) {names} had not settled on {sha[:12]} after {self.cfg.ci['timeout_min']} "
                                   "minutes: nothing is merged or marked ready without them.")
                return "stopped", "", []
            time.sleep(poll)
            self.run.refresh()
            if halted(self.run.state["status"]):
                return "stopped", "", []

    def _local_full_verify(self, key: str) -> bool:
        """Run the verify gates at the full tier on the pushed tree, as the stand-in for a check that never reported.
        The results are recorded, so `gates:verify` is satisfied again by them, and a pass writes `ci_local_verified`
        for the commit. On a failure `_local_failed` holds the failed results."""
        tree = snapshot(self.worktree)
        results = run_gates(self.cfg, EVIDENCE_GATE_SET, self.worktree, self.run.gate_log_dir(key))
        record_results(self.run, key, results, tree, with_tail=True)
        self._local_failed = tuple(r for r in results if not (r.passed or r.skipped))
        if gates_ok(results):
            self.run.emit("ci_local_verified", key=key, sha=self._pushed_sha())
            return True
        return False

    def _recheck(self, key: str, ci_sha: str) -> None:
        """Audit the obligations again after the evidence: `conformance_checked` is the PR body's Conformance section."""
        recheck(self.cfg, self.run, self.worktree, self.ctx, key, ci_sha=ci_sha)

    def _forge(self) -> forge.Forge:
        """The host the run's repository uses."""
        return forge.for_repo(self.run.repo, self.cfg)

    def _report(self, key: str, checks: list[Check]) -> str:
        """The failed checks with the tail of each job's log, the log itself kept in the run."""
        keep = int(self.cfg.context.gate_output_lines)
        logs = self.run.gate_log_dir(key)
        logs.mkdir(parents=True, exist_ok=True)
        parts: list[str] = []
        seen: set[str] = set()
        host = self._forge()
        for check in failed_checks(checks):
            if check.detail:  # evidence the runner judged itself (no GitHub job): the text is the report
                parts.append(f"### {check.name}\n\n```\n{check.detail}\n```")
                continue
            job = host.job_of(check)
            if job is None:
                parts.append(f"### {check.name}\n\nNot {job_word(host.name)}, so no log: {check.link or 'no link'}")
                continue
            name = check.name
            if name in seen:  # `pull_request` and `push` each run the workflow: one log per check is enough
                continue
            seen.add(name)
            text = host.failed_log(self.worktree, check)
            (logs / f"ci-{job}.log").write_text(text, encoding="utf-8")
            tail = "\n".join(text.splitlines()[-keep:])
            parts.append(f"### {check.name} (job {job})\n\n```\n{tail}\n```")
        return "\n\n".join(parts) or "(no failed job could be named)"

    def _fix(self, phase: Phase, step: Step, key: str, round_: int, checks: list[Check]) -> Outcome:
        if step.gates:
            results = run_gates(self.cfg, step.gates, self.worktree, self.run.gate_log_dir(key))
            if not gates_ok(results):
                failed = ", ".join(r.name for r in results if not (r.passed or r.skipped))
                return self._ci_stop(key, f"The environment for a CI fix did not come up: {failed}.")
        fix = step.fix
        if fix is None:
            raise ValueError(f"step {key}: a ci step needs `fix` (agentflow validate checks this)")
        plain = Phase(name=phase.name, agent=phase.agent, model=None, skip_if=None, steps=[])
        self._ci_report = self._report(key, checks)  # kept for this round's `ci_report` and `ci_round` event
        extra = {"ci_report": self._ci_report}
        if self.cfg.verify.evidence == "ci":
            # CI is the evidence: a fix may not edit what CI runs on, and its gates run at the affected tier over what
            # the run changed and the files the failed output names (`StepGates._gate_tier`)
            fix = replace(fix, forbid=[*fix.forbid, *effective_ci_paths(self.cfg.verify.ci_paths, self.cfg.hosts.forge)])
            paths = self._ci_fix_paths(fix, self._ci_report)
            if paths:
                extra["ci_fix_paths"] = "\n".join(paths)
        return self.run_agent_step(plain, fix, f"{key}/{fix.id}-{round_}", extra=extra, role=fix.role)

    def _ci_fix_paths(self, fix: Step, report: str) -> list[str]:
        """The paths a CI fix's gates run over at the affected tier: what the run changed since its fork commit, then
        the tracked files the failure `report` names that the gates' `affected.paths` match. None (empty) when the fork
        commit or the changes cannot be read: the gates then run in full."""
        base = self.run.state.get("base_sha")
        if not fix.gates or not isinstance(base, str) or not base:  # a fix with no gates has nothing to scope
            return []
        try:
            changed = changed_since(self.worktree, base)
        except GitError:
            return []
        patterns = [p for g in resolve_gates(self.cfg, fix.gates) if g.affected is not None for p in g.affected.paths]
        named = failed_paths(None, report, self._tracked_paths(), patterns) if patterns else []
        return list(dict.fromkeys([*changed, *named]))

    def _push(self, key: str, round_: int, checks: list[Check]) -> bool:
        """Push the fix commit; in a vuln run only once the probe on it passed (`probe_before_push`): the commit
        probed is the commit pushed."""
        if not self.runner_commits_only(key):
            return False
        branch = str(self.run.state.get("branch") or "")
        try:
            sha = head(self.worktree)
        except (GitError, subprocess.CalledProcessError) as exc:
            self._ci_raise("blocked", key, f"Could not read HEAD of {self.worktree}: {exc}")
            return False
        if not probe_before_push(self.cfg, self.run, self.worktree, key):
            return False
        try:
            push(self.worktree, branch, sha=sha)
        except GitError as exc:
            self._ci_raise("blocked", key, f"Could not push the CI fix to {branch}: {exc}")
            return False
        self.run.emit("ci_round", key=key, action="fix", round=round_, sha=sha, note="fixed and pushed",
                      failed=_failed_names(checks), tail=self._ci_report[-EVENT_EXTRA_MAX:])
        return True

    def _rerun(self, key: str, checks: list[Check], round_: int, url: str = "") -> bool:
        """Nothing to fix in the code: a flake, or the infrastructure. Run the failed jobs again."""
        if self._on_azure():
            return self._requeue_failed(key, checks, round_, url)
        seen = self._seen_manual()  # GitLab only: a retry must not start a manual job again
        try:
            self._forge().rerun(self.worktree, failed_checks(checks), **({"seen_manual": seen} if seen else {}))
        except ManualJobFailed as exc:
            self._ci_stop(key, str(exc))
            return False
        except HostError as exc:
            self._ci_raise("blocked", key, f"Could not run the failed CI jobs again: {exc}")
            return False
        self.run.emit("ci_round", key=key, action="rerun", round=round_, note="no code change: failed jobs run again",
                      failed=_failed_names(checks))
        return True

    def _requeue_failed(self, key: str, checks: list[Check], round_: int, url: str) -> bool:
        """Azure Repos runs a failed build again by queueing its policy's evaluation: each build policy (not skipping)
        named like a failed check is requeued (`ci_queued`, why `rerun`; a refused or retry verdict records nothing),
        then the `rerun` round is recorded, so `ci.rerun_rounds` bounds it. With no such policy (only statuses failed,
        which nothing can run again) the round is a `fix` round instead, so `ci.fix_rounds` bounds it. A host error is a
        `blocked` stop."""
        names = {c.name for c in failed_checks(checks)}
        host, sha = self._forge(), self._pushed_sha()
        try:
            due = [p for p in host.policies(self.worktree, url) or []
                   if p.kind == azure_checks.BUILD_KIND and p.state != "skipping" and p.name in names]
            for one in {p.evaluation: p for p in due}.values():
                if host.requeue(self.worktree, url, one.evaluation).verdict == "queued":
                    self.run.emit("ci_queued", key=key, sha=sha, evaluation=one.evaluation, name=one.name, why="rerun")
        except HostError as exc:
            self._ci_raise("blocked", key, f"Could not run the failed CI jobs again: {exc}")
            return False
        if due:
            self.run.emit("ci_round", key=key, action="rerun", round=round_, note="no code change: failed jobs run again",
                          failed=_failed_names(checks))
        else:
            self.run.emit("ci_round", key=key, action="fix", round=self._rounds(key)[0] + 1, note=NO_REQUEUE_NOTE,
                          failed=_failed_names(checks))
        return True

    def _on_azure(self) -> bool:
        return self.cfg.hosts.forge == forge.AZURE_REPOS

    def _transition(self) -> bool:
        """Whether the completion also completes the run's linked work item (`auto_merge.transition`)."""
        params = self.run.state.get("params") or {}
        return auto_merge.transition(
            self.cfg.hosts.tracker, self.cfg.azure_boards.complete_on_merge, work_item_for(params, self.cfg),
            bool(params.get("issue_epic")))

    def _ready(self, key: str, url: str) -> Outcome:
        if not self._evidenced():  # never ready on CI's word for another commit, or on none
            return self._no_evidence(key)
        wip = any(e["type"] == "ci_wip_published" for e in self.run.events.read())
        try:
            host = self._forge()
            host.update_pr_body(self.worktree, url, self.write_pr_body())
            if wip:  # the draft was published with a `[WIP]` title: the same request drops the prefix
                host.mark_ready(self.worktree, url, title=self._pr_title())
            else:
                host.mark_ready(self.worktree, url)
        except HostError as exc:
            if not self._merged_since_ready(url):  # GitLab only: a merged one is `_auto_merge`'s to judge
                self._ci_raise("blocked", key, f"CI passed, but {url} could not be marked ready: {exc}")
                return "stopped"
        if not any(e["type"] == "pr_marked_ready" for e in self.run.events.read()):
            self.run.emit("pr_marked_ready", by=AUTO_BY, url=url, key=key)
        self._record_policies(key, url)  # what the reviewers' policies say now that the pull request is out of draft
        return "done"

    def _no_evidence(self, key: str) -> Literal["stopped"]:
        sha = self._pushed_sha()
        self._ci_stop(key, f"There is no CI evidence for the pushed commit {sha[:12] or '(none)'}: the pull request is "
                           "not marked ready or merged without it.")
        return "stopped"

    def _auto_merge(self, phase: Phase, key: str, url: str) -> MergeOutcome:
        """Merge the ready pull request when its lane is listed and it is eligible and mergeable: "done" (merged,
        or skipped with `auto_merge_skipped`, the step finished either way), "stopped", or "wait" (CI must pass again
        first). Nothing is merged for a run that is paused or ended by now."""
        sha = self._pushed_sha()
        if not self._evidenced():  # the sha may have moved since the evidence (a sync pushed): CI must speak for it
            return self._no_evidence(key)
        lane = str(self.run.state.get("pipeline") or "")
        security = overlays.security_path(self.cfg, self.ctx)
        excluded = self._excluded_changed(sha)
        rate = self._lane_rate(lane)
        reason = auto_merge.eligibility(
            self.cfg, self.run.events.read(), lane, security, self._vuln_changed(sha), excluded=excluded, rate=rate
        )
        if reason:
            return self._merge_skip(key, reason, auto_merge.skip_detail(reason, excluded, rate))
        try:
            state = self._settled_state(key, url)
        except HostError as exc:
            host = "Azure Repos" if self._on_azure() else host_name(self.cfg.hosts.forge)
            unread = STATE_UNREAD.format(host=host, error=exc).replace("Repos's", "Repos'", 1)  # as Azure's read before
            return self._merge_skip(key, "unknown", unread)
        if state is None:  # still unsettled at `ci.timeout_min` (the stop is raised), or paused or cancelled meanwhile
            return "stopped"
        action = auto_merge.pre_merge(state, base_contained(self.worktree, self.cfg.project.fork_from, sha))
        if action.kind == "skip" and action.reason == "closed":  # merged or closed by a person: no merge, no sync
            if state.state == "MERGED":  # the item it carried is done: its claim goes, as for a merge made here
                claim_sync.release_merged(self.cfg, Path(self.run.repo), fetch=True)
            return self._merge_skip(key, action.reason, action.detail)
        if state.head != sha:  # a person pushed to the branch: that head was never checked here
            return self._merge_skip(key, "head_moved", state.head)
        if action.kind == "sync":
            return self._merge_sync(phase, key, url, action.reason)
        if action.kind == "wait":  # Azure Repos: a policy failed (a fix round can help) or none has settled for this sha
            return self._merge_wait(key, sha, action.reason)
        if action.kind == "skip":
            return self._merge_skip(key, action.reason, action.detail)
        self.run.refresh()
        if halted(self.run.state["status"]):  # a pause or a cancel since the wait: the merge waits for a person
            return "stopped"
        method = auto_merge.method(self.cfg)
        if self._on_azure():  # a completion may be in flight even if the runner dies while it is polled
            self.run.emit("merge_requested", key=key, url=url, sha=sha, method=method)
        try:
            self._forge().merge(self.worktree, url, sha, method, state.title, state.number,
                                self.cfg.project.commit_trailer, transition=self._transition())
        except forge.MergeSkipped as exc:  # GitLab: left ready for a person, not a stop (issue-282, C1)
            if (exc.reason, str(exc)) == ("closed", "MERGED"):
                claim_sync.release_merged(self.cfg, Path(self.run.repo), fetch=True)
            return self._merge_skip(key, exc.reason, str(exc))
        except HostError as exc:
            return self._merge_refused(key, url, sha, exc)
        self._after_merge(key, url, sha)
        return "done"

    def _merge_wait(self, key: str, sha: str, reason: str) -> MergeOutcome:
        """The policies are not passing for `sha`: "wait" (the watch reads CI again and fixes a failed build), unless the
        watch already ran for this very `sha` with no round since and the policies still failed (D8), which is a
        `blocked` stop: no second `auto_merge_waiting` is recorded."""
        if self._wait_guard(key, sha):
            gitlab = FAILED_UNSEEN.format(host=host_name(self.cfg.hosts.forge), sha=sha[:12])
            azure = f"{POLICIES_SAY} {sha[:12]} failed or is still running, but the CI watch finds none."
            self._ci_raise("blocked", key, gitlab if self._on_gitlab() else azure)
            return "stopped"
        self.run.emit("auto_merge_waiting", key=key, sha=sha, reason=reason)
        return "wait"

    def _wait_guard(self, key: str, sha: str) -> bool:
        """True when this step already waited on `sha` since a human last approved a stop on it, and no CI round of it
        came after: another pass through the watch would change nothing."""
        events = self.run.events.read()
        for index in range(len(events) - 1, -1, -1):
            if events[index]["type"] == "hitl_approved" and events[index].get("key") == key:
                events = events[index + 1 :]
                break
        for event in reversed(events):
            if event.get("key") != key:
                continue
            if event["type"] == "ci_round":
                return False
            if event["type"] == "auto_merge_waiting":
                return event.get("sha") == sha
        return False

    def _merge_refused(self, key: str, url: str, sha: str, error: HostError) -> MergeOutcome:
        """The merge failed. A head the host now has other than the pushed one means a person pushed since the merge
        state was read (each host's merge call names the head and refuses another): the pull request stays ready, never
        merged, never watched again. Any other failure is a `merge_failed` stop; an approve re-enters the wait loop for
        one more try, and a second failure is a new stop. A timeout is recorded first (`merge_cancelled`)."""
        timeout = error if isinstance(error, forge.MergeTimeout) else None
        if timeout is not None:
            self.run.emit("merge_cancelled", key=key, url=url, sha=sha, cancelled=timeout.cancelled)
        try:
            head = self._forge().pr_merge_state(self.worktree, url).head
        except HostError:
            head = sha  # unreadable: the refusal itself is what a person must look at
        if head != sha:
            self.run.emit("auto_merge_refused", key=key, head=head)
            return self._merge_skip(key, "head_moved", head)
        if timeout is not None:
            late = f"{url} did not complete within {self.cfg.ci['timeout_min']} minutes"
            gitlab = MERGE_LATE.format(url=url, minutes=self.cfg.ci["timeout_min"], host=host_name(self.cfg.hosts.forge))
            azure = f"{late}; the completion was withdrawn." if timeout.cancelled else (
                f"{late}, and the completion could not be withdrawn: Azure may still complete it.")
            self._ci_raise("merge_failed", key, gitlab if self._on_gitlab() else azure)
            return "stopped"
        method = auto_merge.method(self.cfg)
        self._ci_raise("merge_failed", key, f"{url} could not be merged ({method}): {str(error)[:EVENT_EXTRA_MAX]}")
        return "stopped"

    def _merge_state(self, url: str, *, policies: bool = False) -> MergeState:
        """The host's merge state of the pull request; an `UNKNOWN` verdict (the host is still working it out) is read
        again, as `SyncLane._mergeable` does, and is left for `pre_merge` to turn into a skip once the tries run out.
        `policies` (Azure Repos only) also reads the policy evaluations; GitHub is always read with two arguments.
        Raises `HostError` when it cannot be read."""
        pause = min(float(self.cfg.ci.get("poll_s", 0) or 0), 3.0)
        host = self._forge()

        def read() -> MergeState:
            if policies and self._on_azure():
                return host.pr_merge_state(self.worktree, url, policies=True)
            return host.pr_merge_state(self.worktree, url)

        state = read()
        for _ in range(MERGEABLE_TRIES - 1):
            if state.mergeable != "UNKNOWN" or state.state != "OPEN":
                break
            time.sleep(pause)
            state = read()
        return state

    def _settled_state(self, key: str, url: str) -> MergeState | None:
        """The merge state to decide on. Azure Repos and GitLab (`_settled_on_gitlab`) wait out a `PENDING` one, up to
        `ci.timeout_min`, then raise `ci_failed`: that, a pause or a cancel is `None`. Raises `HostError`."""
        if self._on_gitlab():
            return self._settled_on_gitlab(key, url)
        if not self._on_azure():
            return self._merge_state(url)
        poll, limit = float(self.cfg.ci["poll_s"]), float(self.cfg.ci["timeout_min"]) * 60
        started = time.monotonic()
        while True:
            state = self._merge_state(url, policies=True)
            if state.state != "OPEN" or state.merge_state != "PENDING":
                return state
            if time.monotonic() - started >= limit:
                self._ci_stop(key, f"CI did not settle within {self.cfg.ci['timeout_min']} minutes: Azure's policies are "
                                   f"still evaluating {self._pushed_sha()[:12]}.")
                return None
            self.requeue_expired(key, url, self._pushed_sha())  # publish may have expired the builds
            time.sleep(poll)
            self.run.refresh()
            if halted(self.run.state["status"]):  # a pause or a cancel while waiting
                return None

    def _merge_syncs(self, key: str) -> int:
        """The syncs the auto-merge made since a human last approved a stop on this step."""
        return self._syncs_since_approval(key, "auto_merge_synced")

    def _syncs_since_approval(self, key: str, event: str) -> int:
        """The `event` syncs this step made since a human last approved a stop on it."""
        events = self.run.events.read()
        for index in range(len(events) - 1, -1, -1):
            if events[index]["type"] == "hitl_approved" and events[index].get("key") == key:
                events = events[index + 1 :]
                break
        return sum(1 for e in events if e["type"] == event and e.get("key") == key)

    def _syncs_conflicts(self) -> bool:
        """Whether the watch syncs a conflicting pull request itself: a run's `ci` step does; a `pr_sync` record
        keeps its own sync loop and counts (`pr_sync_run`), so its watch stops as before."""
        return self.run.state.get("pipeline") != PR_SYNC_PIPELINE

    def _conflict_sync(self, phase: Phase, key: str, url: str) -> Literal["wait", "stopped"]:
        """GitHub runs no pull-request CI on a pull request that conflicts with its target, so no check would ever
        appear: bring the target in through the pipeline's `finish` sync and push it (`ci_synced`), then watch again
        ("wait"). At most `ci.sync_rounds` syncs since a human last approved a stop on this step, then a `blocked`
        stop ("stopped")."""
        used, limit = self._syncs_since_approval(key, "ci_synced"), int(self.cfg.ci.get("sync_rounds", DEFAULT_ROUNDS))
        if used >= limit:
            self._ci_raise("blocked", key, f"{url} still conflicts with origin/{self.cfg.project.fork_from} after "
                                           f"{used} sync(s), and {host_name(self.cfg.hosts.forge)} runs no CI on a "
                                           "conflicting pull request.")
            return "stopped"
        status = self._sync_for("ci_synced", phase, key, "conflicts", used, url=url)
        return "wait" if status == "wait" else "stopped"

    def _moved_target_sync(self, phase: Phase, key: str, url: str) -> Literal["wait", "stopped", "none"]:
        """Issue #197: checks came back red while `origin/<target>` is not in the pushed head, so the failure may be the
        target's own or already fixed there. Merge the target in and push it (`ci_synced`, `base_moved`) before a fix
        session or a rerun is spent on the branch: "wait" (watch the new head), "stopped", or "none" when the target is
        in the head, no sync applies (a `pr_sync` record, no pushed sha, no `sync:` on `finish`) or `ci.sync_rounds`
        syncs are used up, so the ordinary fix path goes on."""
        sha = self._pushed_sha()
        step = _ci_finish_step(self.cfg, phase)
        if not sha or step is None or not self._syncs_conflicts():
            return "none"
        used = self._syncs_since_approval(key, "ci_synced")
        if used >= int(self.cfg.ci.get("sync_rounds", DEFAULT_ROUNDS)):
            return "none"
        if base_contained(self.worktree, self.cfg.project.fork_from, sha):
            return "none"
        status = self._sync_for("ci_synced", phase, key, "base_moved", used, url=url)
        return "wait" if status == "wait" else "stopped"

    def _merge_sync(self, phase: Phase, key: str, url: str, reason: str) -> MergeOutcome:
        """Bring the target in and push it, because the pull request conflicts with it (`conflicts`) or the target
        moved on since the last push (`base_moved`): "wait" (CI must pass on the new head), or "stopped", or "done"
        (skipped, the target kept moving). At most `ci.sync_rounds` syncs a stop; a person's approval earns fresh ones."""
        used, limit = self._merge_syncs(key), int(self.cfg.ci.get("sync_rounds", DEFAULT_ROUNDS))
        target = self.cfg.project.fork_from
        if used >= limit:
            if reason == "base_moved":
                return self._merge_skip(key, "base_moving", f"origin/{target} moved again after {used} sync(s)")
            self._ci_raise("blocked", key, f"{url} still conflicts with origin/{target} after {used} sync(s).")
            return "stopped"
        status = self._sync_for("auto_merge_synced", phase, key, reason, used, url=url)
        return "wait" if status == "wait" else "stopped"

    def _sync_for(self, event: str, phase: Phase, key: str, reason: str, used: int, *, moved_ok: bool = False,
                  url: str = "") -> Literal["wait", "moved", "stopped"]:
        """Bring the target in through the pipeline's `finish` sync and push it: "wait" once it is pushed and `event`
        is recorded (CI must pass on the new head), "moved" when `moved_ok` and the remote branch moved, "stopped"
        when a stop is raised, or when the pipeline's `finish` step has no `sync:`."""
        step = _ci_finish_step(self.cfg, phase)
        if step is None:
            self._ci_raise("blocked", key, f"{url} needs origin/{self.cfg.project.fork_from} merged in ({reason}), but "
                                           "this pipeline's finish step has no `sync:` to do it.")
            return "stopped"
        status, sha = self.sync_and_push(phase, step, key, moved_ok=moved_ok)
        if status == "moved":
            return "moved"
        if status != "done":
            return "stopped"
        self.run.emit(event, key=key, sha=sha, round=used + 1, reason=reason)
        return "wait"

    def _after_merge(self, key: str, url: str, sha: str) -> None:
        """Everything after a merge that landed, none of it a stop: each failure is an event and the next step goes on."""
        method = auto_merge.method(self.cfg)
        self.run.emit("pr_merged", key=key, url=url, sha=sha, method=method)
        claim_sync.release_merged(self.cfg, Path(self.run.repo), fetch=True)
        branch = str(self.run.state.get("branch") or "")
        try:
            delete_remote_branch(self.worktree, branch, self.cfg.project.fork_from)
        except GitError as exc:
            self.run.emit("branch_delete_failed", key=key, branch=branch, error=str(exc)[:EVENT_EXTRA_MAX])
        notify_run(self.cfg, self.run, f"merged {url} at {sha} ({method})")
        try:
            self._forge().comment(self.worktree, url, f"Merged by agentflow run {self.run.id} after CI passed on {sha}")
        except HostError as exc:
            self.run.emit("pr_comment_failed", key=key, url=url, error=str(exc)[:EVENT_EXTRA_MAX])
        self.run.emit("step_finished", key=key, status="done", summary=f"merged: {url}")

    def _merge_skip(self, key: str, reason: str, detail: str = "") -> MergeOutcome:
        """The pull request stays ready for review: record why it was not merged, and finish the step."""
        opened = [e for e in self.run.events.read() if e["type"] == "pr_opened"]
        url = str(opened[-1]["url"]) if opened else ""
        self.run.emit("auto_merge_skipped", key=key, reason=reason, detail=detail[:EVENT_EXTRA_MAX])
        self.run.emit("step_finished", key=key, status="done", summary=f"ready for review: {url}")
        return "done"

    def _vuln_code_paths(self, sha: str, *, merging: bool = False) -> list[str]:
        """The paths `sha` changes since the run's base (or the last merge it pushed) that are no dependency file; with
        `merging`, also the files the merge door counts as code (`vuln_policy.MERGE_CODE_GLOBS`). Raises `GitError` or `subprocess.CalledProcessError` when git cannot list them."""
        events = self.run.events.read()
        synced = [str(e["target"]) for e in events if e["type"] in ("base_synced", "auto_merge_synced") and e.get("target")]
        start = synced[-1] if synced else str(self.run.state.get("base_sha") or "")
        changed = changed_paths(self.worktree, f"{start}^{{tree}}", f"{sha}^{{tree}}")
        code = code_change_paths(self.cfg, changed)
        return merge_code_paths(changed, code) if merging else code

    def _vuln_changed(self, sha: str) -> list[str]:
        """What a vuln run changed beside dependency files, for `auto_merge.eligibility`; none for any other run.
        Paths git cannot list count as a code change: no merge rests on a diff nobody read."""
        if self.run.state.get("pipeline") != "vuln":
            return []
        try:
            return self._vuln_code_paths(sha, merging=True)
        except (GitError, subprocess.CalledProcessError):
            return ["(unreadable)"]

    def _excluded_changed(self, sha: str) -> list[str]:
        """What `sha` changes since it left the base branch among `auto_merge.exclusions` (the CI paths and the pack's
        `ci.auto_merge_exclude`); none for a lane that does not merge. Paths git cannot list count as excluded: no
        merge rests on a diff nobody read."""
        lane = str(self.run.state.get("pipeline") or "")
        if not auto_merge.listed(self.cfg, lane):
            return []
        try:
            base = merge_base(self.worktree, f"origin/{self.cfg.project.fork_from}", sha)
            if not base:
                return ["(unreadable)"]
            changed = changed_paths(self.worktree, f"{base}^{{tree}}", f"{sha}^{{tree}}")
        except (GitError, subprocess.CalledProcessError):
            return ["(unreadable)"]
        return ci_paths_changed(changed, auto_merge.exclusions(self.cfg))

    def _lane_rate(self, lane: str) -> Rate | None:
        """The lane's revert rate for `auto_merge.eligibility`; none for a lane that does not merge."""
        if not auto_merge.listed(self.cfg, lane):
            return None
        from agentflow import reverts_run  # in the function: `reverts_run` reaches `retro`, which reaches this module

        return reverts_run.rates(Path(self.run.repo), self.cfg, datetime.now(UTC), [lane])[lane]

    def _target_note(self, checks: list[Check], url: str) -> str:
        """" origin/<target> fails the same checks itself ..." when it does, else "" (`ci_target.target_red_note`)."""
        return target_red_note(self._forge(), self.worktree, self.cfg.project.fork_from, checks, url)

    def _ci_stop(self, key: str, summary: str, extra: str = "") -> Outcome:
        self._ci_raise(STOP, key, summary, extra)
        return "stopped"

    def _ci_raise(self, kind: str, key: str, summary: str, extra: str = "") -> None:
        raise_hitl(self.cfg, self.run, kind, key, summary, extra=extra)


def _ci_finish_step(cfg: Config, phase: Phase) -> Step | None:
    """The phase's first `type: finish` step that has a `sync:` sub-step (inside groups too): the one whose session
    the pre-merge sync runs. None when the phase has none."""
    del cfg  # the phase carries its own steps

    def walk(steps: list[Step]) -> Step | None:
        for step in steps:
            if step.type == "finish" and step.sync is not None:
                return step
            found = walk(step.steps)
            if found is not None:
                return found
        return None

    return walk(phase.steps)


def _finish_keys(cfg: Config) -> set[str]:
    """The step keys of every `type: finish` step, inside groups too."""
    keys: set[str] = set()

    def walk(steps: list[Step], prefix: str) -> None:
        for step in steps:
            key = f"{prefix}/{step.id}"
            if step.type == "finish":
                keys.add(key)
            walk(step.steps, key)

    for name, phase in cfg.phases.items():
        walk(phase.steps, name)
    return keys
