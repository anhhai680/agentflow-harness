"""The fix round of the `ci` step (issue-306, part 6), for `ci_lane.CILane`: its sessions, the report they read and
what they were handed. The rules are in `ci_early.py`.

A round starts when a check fails, fix rounds are left and the check's log can be read, even while other checks still
run. One push is one round. In a round that started early, a session that commits is followed by one more read of the
checks: a failure that came up meanwhile gets a session of its own before the push. After a session that changed
nothing, every check is waited for.
A name is handed over once per round, and a round has at most `ci_early.MAX_SESSIONS` sessions. Passing, the CI
evidence, the dependency review and the auto-merge still need every check to finish.

A failed check whose log can't be read at two polls in a row, while others run, is recorded (`ci_early_blocked`).

What a round has handed over is read from the run's events, so `resume` goes on with it."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from agentflow.ci_early import MAX_SESSIONS, PENDING, Round, failed_checks, failed_names, open_round, ready_early
from agentflow.ci_gitlab_lane import job_word
from agentflow.ci_log import plain_log
from agentflow.config import Config, Phase, Step
from agentflow.forge import Check, HostError
from agentflow.gates import gates_ok, run_gates
from agentflow.gitops import head

if TYPE_CHECKING:
    from agentflow.state import Run

RoundEnd = Literal["pushed", "unchanged", "again", "stopped"]
FINISHED = ("done", "unchanged")  # the statuses of a session that is not to be resumed


class CIEarlyLane:
    """For `ci_lane.CILane`; relies on its `cfg`, `run`, `worktree`, `run_agent_step`, `_forge`, `_stale_head`,
    `_pushed_sha`, `_wait`, `_push`, `_late_open`, `_evidence_fix` and `_ci_stop`."""

    cfg: Config
    run: Run
    worktree: Path
    _ci_report: str = ""  # the last fix round's failed-job reports, for its `ci_round` event
    _early_logs: Mapping[str, str] = {}  # by check name: the logs of a failure acted on while other checks still run
    _unread: frozenset[str] = frozenset()  # the failed checks whose log the last read for an early fix couldn't get
    _settled: tuple[str, list[Check]] | None = None  # the detail and checks that ended an `unchanged` round

    def _ci_fix_round(self, phase: Phase, step: Step, key: str, url: str, fixes: int, checks: list[Check]) -> RoundEnd:
        """Hand the failed checks to fix sessions and push once: "pushed", or "unchanged" (no commit: rerun or stop),
        "again" (nothing is failing any more: back to the watch) or "stopped". An interrupted round goes on: the names
        of an unfinished session count as not handed over, so `_next_session` resumes it."""
        whole = open_round(self.run.events.read(), key)
        first = whole.head if whole else head(self.worktree)
        early = whole.early if whole else bool(self._early_logs)
        todo, ran, reports = self._to_hand(key, checks), False, []
        self._settled = None
        while True:
            if todo:
                number = self._next_session(key, step)
                self.run.emit("ci_handed", key=key, session=f"{key}/{step.fix.id if step.fix else 'fix'}-{number}",
                              names=failed_names(todo), head=first, early=early)
                if self._fix(phase, step, key, number, todo) != "done":
                    return "stopped"
                ran = True
                reports.append(self._ci_report)
                self._ci_report = "\n\n".join(reports)
            if head(self.worktree) != first:
                # else all had settled already; and no session starts while a late review of this round is open
                todo = self._failed_meanwhile(key, url) if early and not self._late_open(key) else []
                if todo:
                    continue
                return "pushed" if self._push(phase, step, key, fixes + 1, checks) else "stopped"
            if not (early and ran):  # every check had settled, or there was nothing left to hand over
                return "unchanged"
            self.run.emit("ci_watching", url=url, round=sum(self._rounds(key)))
            verdict, detail, checks = self._wait(key, url, settle=True)
            if verdict != "fail":
                return "stopped" if verdict == "stopped" else "again"
            todo = self._to_hand(key, checks)
            if not todo:
                self._settled = (detail, checks)
                return "unchanged"

    def _finished(self, key: str) -> Round | None:
        """The part of the round in progress whose sessions finished."""
        rows = self.run.state["steps"]
        return open_round([e for e in self.run.events.read() if e["type"] != "ci_handed"
                           or rows.get(str(e.get("session")), {}).get("status") in FINISHED], key)

    def _to_hand(self, key: str, checks: list[Check]) -> list[Check]:
        """The failed checks the round's next session gets; none once it has had its sessions."""
        done = self._finished(key)
        if done and done.sessions >= MAX_SESSIONS:
            return []
        return [c for c in failed_checks(checks) if not done or c.name not in done.handed]

    def _unpushed(self, key: str) -> bool:
        """An interrupted round left a commit that was never pushed, and no session to resume."""
        whole = open_round(self.run.events.read(), key)
        if whole is None or head(self.worktree) == whole.head:
            return False
        done = self._finished(key)
        return done is not None and done.sessions == whole.sessions

    def _early_ready(self, key: str, checks: list[Check]) -> list[Check]:
        """The failed checks a session can start on now, their logs kept for its report: `ready_early`'s, one per
        name, whose log can be read."""
        done = self._finished(key)
        if done and done.sessions >= MAX_SESSIONS:
            return []
        found: dict[str, Check] = {}
        logs: dict[str, str] = {}
        ready = ready_early(checks, self._rounds(key)[0], int(self.cfg.ci["fix_rounds"]), done.handed if done else ())
        for check in ready:
            text = None if check.name in found else self._forge().early_log(self.worktree, check)
            if text is not None:
                found[check.name], logs[check.name] = check, text
        self._early_logs = logs
        self._unread = frozenset(c.name for c in ready) - found.keys()
        return list(found.values())

    def _poll_ready(self, key: str, checks: list[Check]) -> list[Check]:
        """`_early_ready` at a poll of the watch; no `checks` when the poll looks for no early fix. A log unread at two
        polls in a row is recorded (`ci_early_blocked`), once per check and head: else nothing says why no fix starts."""
        before, self._unread = self._unread, frozenset()
        ready = self._early_ready(key, checks) if checks else []
        again = before & self._unread
        if again:
            sha = self._pushed_sha()
            said = {name for e in self.run.events.read()
                    if e["type"] == "ci_early_blocked" and e.get("key") == key and e.get("sha") == sha
                    for name in e.get("names") or ()}
            if again - said:
                self.run.emit("ci_early_blocked", key=key, sha=sha, names=sorted(again - said))
        return ready

    def _failed_meanwhile(self, key: str, url: str) -> list[Check]:
        """The checks read once before the push: the new failures a session can still start on. None when the checks
        can't be read: the runner pushes, and the new head gets fresh checks anyway."""
        if self._stale_head(url):
            return []
        try:
            checks = self._forge().checks(self.worktree, url) or []
        except HostError:
            return []
        ready = self._early_ready(key, checks)
        if not any(c.bucket in PENDING for c in checks):
            self._early_logs = {}  # all settled: `_report` reads `failed_log`
        return ready

    def _round_fields(self, key: str, checks: list[Check]) -> dict:
        """A `ci_round`'s `failed` (every name the round's sessions had) and `early`."""
        whole = open_round(self.run.events.read(), key)
        if whole is None:
            return {"failed": failed_names(checks), "early": False}
        return {"failed": sorted(whole.handed), "early": whole.early}

    def _next_session(self, key: str, step: Step) -> int:
        """The next fix session's number. Sessions are counted, not rounds: a round can reuse no finished session,
        whether its session changed nothing or a human's approval started the rounds again. A session a stop
        interrupted is resumed rather than counted past."""
        prefix = f"{key}/{step.fix.id if step.fix else 'fix'}-"
        rows = {k: r for k, r in self.run.state["steps"].items() if k.startswith(prefix)}
        unfinished = [k for k, r in rows.items() if r.get("status") not in FINISHED]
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
            text = self._early_logs.get(name)  # read while other checks still ran: the host has no other yet
            if text is None:
                text = host.failed_log(self.worktree, check)
            text = plain_log(text)  # every host's: a session never reads terminal codes
            (logs / f"ci-{job}.log").write_text(text, encoding="utf-8")
            tail = "\n".join(text.splitlines()[-keep:])
            parts.append(f"### {check.name} (job {job})\n\n```\n{tail}\n```")
        return "\n\n".join(parts) or "(no failed job could be named)"

    def _fix(self, phase: Phase, step: Step, key: str, round_: int, checks: list[Check]) -> str:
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
            fix, paths = self._evidence_fix(fix, self._ci_report)
            if paths:
                extra["ci_fix_paths"] = "\n".join(paths)
        return self.run_agent_step(plain, fix, f"{key}/{fix.id}-{round_}", extra=extra, role=fix.role)
