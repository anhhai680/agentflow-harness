"""Step control flow: which step of a phase runs next, and what each kind of step does.

`StepControl` is mixed into `lanes.Executor`, which owns the agent step lifecycle (`run_agent_step`).
`run_steps` walks a step list in order; `run_step` settles one step:

- a step already done (or skipped) is not looked at again, so a resumed run walks quickly to where it
  stopped; `when`/`unless` are decided only before a step starts (a refine round decides them again,
  except that a step which ran is not skipped by a condition on the file it wrote itself: `condition_kept`);
- a condition that comes out unknown follows its `on_unknown`: `ask_human` raises a `condition` stop
  with one yes/no question, `agent` asks one `mechanical`-role agent call first (`true`/`false` were
  already applied by `evaluate`);
- `type: group` runs its steps (with `repeat`, once per round under `r<round>/`, and a `max_rounds`
  stop when `until` never holds), `next:` jumps forward to a later step, `type: checkpoint` stops for a human,
  gate steps run their gates (with `fix_loop` or `on_fail: block`, `bug_eval` runs them), `type: commit`
  commits; `foreach: plan_task` and `type: finish` are the feature lane's (`feature_lane`).
- a step whose `lanes:` tag leaves out this run's lane is not part of the run, so nothing records it;
- a top-level step the run's applied route profile names in its `skip` (`route.skips`) is recorded as skipped
  (`route:<profile>`) before its `when` is decided; a `reconciles` step keeps its own check first;
- a group or foreach in which nothing ran (every child skipped, every plan task ticked) is
  recorded as skipped (`all steps skipped`), so its phase is skipped rather than approved.

A dry run walks the same steps and prints what would run (`_dry_steps`), touching nothing.
"""

from __future__ import annotations

import json
import re
import shlex
import sys
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Literal, TextIO

from agentflow import doubt, integrations, route, safeio, sources, vuln, vuln_batch, vuln_bump
from agentflow.conditions import Ctx, evaluate, fmt, paths_read
from agentflow.commit_checks import runner_head
from agentflow.config import RECONCILE_CHANGED, Config, Phase, Step, for_lane, resolve_turn_cap
from agentflow.step_agent import step_agent
from agentflow.gates import GateResult, gates_ok, record_results, resolve, run_gates_reusing, summarize
from agentflow.guards import snapshot
from agentflow.gitops import CommitRejected, NothingToCommit, commit
from agentflow.hitl import (
    Option,
    Question,
    ResultError,
    clean_fact,
    parse_answers,
    question_objects,
    raise_hitl,
    record_agreement,
    read_result,
    render_inbox,
    write_answers,
    write_applied,
)
from agentflow.policy import applicable
from agentflow.state import TERMINAL, speculating

if TYPE_CHECKING:
    from agentflow.state import Run

Outcome = Literal["done", "skipped", "stopped"]
DONE_STATUSES = ("done", "unchanged")
PRERUN_SKIP = (*DONE_STATUSES, "skipped", "running", "waiting_human")  # resumed or finished: no fresh evidence
EVIDENCE_TAIL = 30  # lines of each gate's output a `gates_first` session is shown


def gate_evidence(results: list[GateResult], tree: str) -> str:
    """What the runner's gates said on `tree`, for a `gates_first` step's prompt."""
    lines = [f"The runner ran these gates on tree `{tree[:12]}` just before this session:", ""]
    for r in results:
        mark = "skipped" if r.skipped else "passed" if r.passed else f"FAILED ({r.reason})"
        log = f", log `{r.log_path}`" if r.log_path else ""
        lines.append(f"- `{r.name}`: {mark}{log}")
    for r in results:
        tail = "\n".join(r.tail.splitlines()[-EVIDENCE_TAIL:]).strip()
        if tail and not r.skipped:
            lines += ["", f"Last lines of `{r.name}`:", "```", tail, "```"]
    return "\n".join(lines)
UNSTARTED = (None, "pending", "refine_pending")
CONDITION_QID = "answer"
YES = ("y", "yes", "true", "approve", "approved")
NO = ("n", "no", "false")
QUESTIONS_SUFFIX = "questions.md"
TRIAGE_SUFFIX = "triage.md"
TRIAGE_FIELDS = (("relationship", "Relationship"), ("current_version", "Current version"),
                 ("target_version", "Target version"), ("bump", "Bump"), ("method", "Method"), ("parent", "Parent"),
                 ("locked_versions", "Locked versions"), ("release_date", "Release date"), ("notes", "Notes"))
NOTHING_RAN = "all steps skipped"
_STOPPED = "stopped"


def halted(status: str | None) -> bool:
    """Whether the runner must not start another step: the run ended, or a human paused it."""
    return status in TERMINAL or status == "paused"


INLINE = "inline condition"
NO_QUESTIONS = "no questions to answer"


def condition_label(cond: Any) -> str:
    """A condition's name for logs and questions: the name itself, a composition of names spelled out
    (`not spec_has_open_questions`, `any of (a, b)`), or `inline condition` for anything with an inline check."""
    if isinstance(cond, str):
        return cond
    if isinstance(cond, dict) and "not" in cond:
        inner = condition_label(cond["not"])
        return INLINE if inner == INLINE else f"not {inner}"
    for kind in ("any", "all"):
        members = cond.get(kind) if isinstance(cond, dict) else None
        if isinstance(members, list) and members:
            labels = [condition_label(m) for m in members]
            return INLINE if INLINE in labels else f"{kind} of ({', '.join(labels)})"
    return INLINE


def _yes_no(text: str) -> bool | None:
    words = re.split(r"\W+", text.strip().lower())
    word = words[0] if words else ""
    return True if word in YES else False if word in NO else None


def _fact_rows(cleaned: dict[str, str]) -> list[str]:
    """The labelled rows of one triage entry; `Notes:` only when there are any."""
    return [f"{label}: {cleaned[field] or '(not given)'}" for field, label in TRIAGE_FIELDS
            if cleaned[field] or field != "notes"]


def _triage_of(run_dir: Path, reported: object, major_path: str) -> tuple[list[str], dict[str, str], list[dict]]:
    """`(lines, facts, targets)` of what a triage step `reported`: `triage.md` below its summary, and the
    `facts` and `targets` of `triage_rendered`. A target's identity comes from `alert.json`, never from the model. With
    no readable `alert.json` there are no targets and the one entry is shown as it is, with no `Path:` line. The run's
    `Path:` line comes first and leaves out the targets proposed for a skip: approving the triage approves those."""
    try:
        data = vuln.read_alert(run_dir)
        targets = vuln_batch.targets_of(data)
    except vuln.AlertError:
        data, targets = {}, []
    batch = bool(targets) and vuln_batch.is_batch(data)
    entries, unknown = vuln_batch.match_triage(targets, reported) if targets else ([], 0)
    if not batch:  # one block: the run's only entry
        entries = entries or [reported if isinstance(reported, dict) else None]
    found = [{field: clean_fact(str((e or {}).get(field) or "")) for field, _ in TRIAGE_FIELDS} for e in entries]
    skips = [clean_fact(str((e or {}).get("skip") or "")) for e in entries]
    rows = [{"ecosystem": t.ecosystem, "package": t.package, "manifest": t.manifest, "matched": entry is not None,
             "scope": t.scope, "relationship": t.relationship,  # GitHub's, from alert.json: never the model's
             "skip": skip, "facts": facts} for t, entry, skip, facts in zip(targets, entries, skips, found)]
    lines: list[str] = []
    for index, facts in enumerate(found):
        if batch:
            t = targets[index]
            lines += ["", f"### {clean_fact(t.package)} ({t.ecosystem}) in {clean_fact(t.manifest)}"]
        lines += _fact_rows(facts)
        if batch and vuln_bump.assess(facts).major:
            lines.append(vuln_bump.path_line(vuln_bump.path_of(rows[index], major_path)))
        skip = skips[index] if rows else ""  # with no target a skip could not be applied
        if skip:
            lines.append(f"Skip: {skip} (approving removes this target from the run)")
        if batch and entries[index] is None:
            lines.append("Triage: no entry for this target, so it counts as a major bump")
        for other, their_skip in zip(targets, skips) if batch and skip else ():
            shared = [i for i in targets[index].ids if i in other.ids]
            if shared and not their_skip:
                lines.append(f"Shared id: {', '.join(shared)} also belong to {clean_fact(other.package)} in "
                             f"{clean_fact(other.manifest)}; the run cannot clear while the skipped one is still "
                             "reported")
    if batch and unknown:
        lines += ["", f"Entries that match no target: {unknown}"]
    if kept := [row for row, skip in zip(rows, skips) if not skip]:
        lines.insert(0, vuln_bump.path_line(vuln_bump.path_of_targets(kept, major_path)))
    return lines, {} if batch else found[0], rows


def current_refine(run: Run, phase: str) -> dict | None:
    """The refine round `phase` is in (`{phase, round, note}`), or None."""
    refine = run.state.get("refine") or {}
    return refine if refine.get("phase") == phase else None


def refine_subject(label: str, title: str) -> str:
    """The subject of a commit made in a refine round: `Refine <step id | Task N>: <title>`."""
    return f"Refine {label}: {title}"


def refine_note_block(refine: dict) -> str:
    """The rejection note, for the body of a commit made in its refine round (or in a reconcile round, whose note
    holds the findings it answers: it is not a human's round, so it has no round number of theirs)."""
    if refine.get("kind") == doubt.RECONCILE:
        return f"Reconcile round note:\n{refine.get('note', '')}"
    return f"Refine round {refine.get('round')} note:\n{refine.get('note', '')}"


def writes_questions(step: Step) -> bool:
    return bool(step.output) and str(step.output).endswith(QUESTIONS_SUFFIX)


def writes_triage(step: Step) -> bool:
    """A triage step (the vuln lane's): its `output` names `triage.md`, which the runner renders from the result."""
    return bool(step.output) and str(step.output).endswith(TRIAGE_SUFFIX)


class StepControl:
    """`run_steps`/`run_step` for `lanes.Executor`; relies on its `cfg`, `run`, `ctx`, `dry_run`,
    `out`, `worktree`, `run_agent_step`, `dry_agent_argv`, `_since_step_started` and `_gate_report`, and on `run_foreach`,
    `run_finish`, `record_decisions` and `_earlier_step_review` from `feature_lane.FeatureLane`."""

    cfg: Config
    run: Run
    ctx: Ctx
    dry_run: bool
    out: TextIO
    last_decided_by: str = "runner"  # who settled the last `decide`: runner, agent or human
    # While a phase's approval waits and the runner walks the phase after it (`pipeline._Loop.speculate`): that
    # phase's name, and what ends the walk at the next step boundary (`speculation.cut` on the approval phase).
    speculating: str | None = None
    yield_if: Callable[[dict], str | None] | None = None

    def current_wait(self) -> dict | None:
        """The wait that stops this executor's steps: the run's wait, except that a walk of the phase speculated behind
        a pending approval is stopped by that phase's own queued stop (`speculative`), never by the approval."""
        state = self.run.state
        record = speculating(state) if self.speculating is not None else None
        if record is None or record["phase"] != self.speculating:
            return state["waiting"]
        return next((w for w in state["waiting_queue"] if w.get("speculative")), None)

    # ------------------------------------------------------------------ walking steps

    def run_steps(self, phase: Phase, steps: list[Step], prefix: str) -> tuple[Outcome, bool]:
        """Run `steps` in order under `prefix`. Returns `(outcome, any step ran)`; "stopped" means a
        human is needed (or the run ended). In a dry run nothing is called and the outcome is "skipped"."""
        listed, steps = steps, for_lane(steps, self.ctx.values["lane"])
        if self.dry_run:
            return "skipped", self._dry_steps(phase, steps, prefix, "  ")
        ran = False
        ids = [step.id for step in steps]
        index = 0
        while index < len(steps):
            step = steps[index]
            outcome, step_ran = self.run_step(phase, step, prefix)
            ran = ran or step_ran
            if outcome == "stopped":
                return "stopped", ran
            index += 1
            now = for_lane(listed, self.ctx.values["lane"])  # a merge's `take_gates` changes the list in place
            if now != steps and step.id in (renewed := [s.id for s in now]):
                steps, ids, index = now, renewed, renewed.index(step.id) + 1
            if outcome != "done" or not step.next:
                continue
            target = self._branch(phase, step, prefix)
            if target == _STOPPED:
                return "stopped", ran
            if target is None:
                continue
            at = ids.index(target) if target in ids else -1
            if at < index:
                raise ValueError(f"step {prefix}/{step.id}: goto {target!r} must name a later step in the same list")
            for jumped in steps[index:at]:
                self._skip(phase, f"{prefix}/{jumped.id}", None, f"goto {target} after {step.id}")
            index = at
        return "done", ran

    def run_step(self, phase: Phase, step: Step, prefix: str) -> tuple[Outcome, bool]:
        """Settle one step as `<prefix>/<id>`: `(outcome, whether it ran)`."""
        key = f"{prefix}/{step.id}"
        self.run.refresh()
        state = self.run.state
        if halted(state["status"]):  # `pause`/`cancel` take effect here, between steps
            return "stopped", False
        if self.yield_if is not None and self.yield_if(state):  # the person rejected or held the approval it walks behind
            return "stopped", False
        rec = state["steps"].get(key) or {}
        if rec.get("status") in DONE_STATUSES:
            return "done", True
        if rec.get("status") == "skipped":
            return "skipped", False
        if not self._started(step, key, rec):
            verdict, cond, reason, failed = self._should_run(phase, step, key)
            if verdict is None:
                return "stopped", False
            if not verdict and self._own_output(phase, step, rec, failed):
                verdict = True
                self.run.emit("condition_kept", key=key, condition=cond,
                              reason=f"{reason}; it reads {fmt(str(step.output), self.ctx)}, which this step wrote, "
                                     "so the refine round still runs the step")
            if not verdict:
                self._skip(phase, key, cond, reason)
                return "skipped", False
        outcome, ran = self._dispatch(phase, step, key)
        if outcome == "done" and not ran:
            self._skip(phase, key, None, NOTHING_RAN)
            return "skipped", False
        if outcome == "done":
            self.run.refresh()
            if (self.run.state["steps"].get(key) or {}).get("status") not in DONE_STATUSES:
                self.run.emit("step_finished", key=key, status="done", summary="")
        return outcome, True

    def _dispatch(self, phase: Phase, step: Step, key: str) -> tuple[Outcome, bool]:
        """Run the step; `(outcome, ran)`, where only a composite (group, foreach) can say it did
        not run, because every one of its children was skipped."""
        if step.type == "agent" and step.foreach:
            outcome = self.run_foreach(phase, step, key)
            return outcome, self._children_ran(key)
        if step.type == "group":
            return self._run_group(phase, step, key)
        handlers = {
            "agent": self._run_agent,
            "gate": self._run_gate_step,
            "checkpoint": self._run_checkpoint,
            "commit": self._run_commit_step,
            "finish": self.run_finish,
            "ci": self.run_ci,
        }
        if step.type not in handlers:
            raise ValueError(f"step {key}: unknown step type {step.type!r}")
        if step.type in ("agent", "gate", "finish", "ci") and not self.hold_for_hosts(phase.name):
            return "stopped", False  # paused or cancelled while a host was switched off
        return handlers[step.type](phase, step, key), True

    def _children_ran(self, key: str) -> bool:
        self.run.refresh()
        child = key + "/"
        return any(k.startswith(child) and r.get("status") not in (*UNSTARTED, "skipped")
                   for k, r in self.run.state["steps"].items())

    def _started(self, step: Step, key: str, rec: dict) -> bool:
        """Whether the step has begun, so its conditions are no longer decided (they could have changed)."""
        if step.type == "group" or step.foreach:
            child = key + "/"
            return any(k.startswith(child) and r.get("status") not in UNSTARTED for k, r in self.run.state["steps"].items())
        return rec.get("status") not in UNSTARTED

    def _skip(self, phase: Phase, key: str, cond: str | None, reason: str) -> None:
        status = (self.run.state["steps"].get(key) or {}).get("status")
        if status in DONE_STATUSES or status == "skipped":
            return
        self.run.emit("step_skipped", key=key, phase=phase.name, condition=cond, reason=reason)

    def _waiting_elsewhere(self, key: str) -> bool:
        waiting = self.current_wait()
        return waiting is not None and waiting.get("key") != key

    def _waiting_on(self, key: str) -> bool:
        waiting = self.current_wait()
        return waiting is not None and waiting.get("key") == key

    # ------------------------------------------------------------------ conditions

    def _should_run(self, phase: Phase, step: Step, key: str) -> tuple[bool | None, str | None, str, Any]:
        """`(True|False|None, condition label, reason, the condition itself)`; None means the run stopped to ask.
        A `reconciles` step runs only in a reconcile round of its phase, never on a first pass or in a human's round.
        A top-level step (`<phase>/<id>`) the run's applied route profile skips is skipped before its `when` is decided."""
        if step.reconciles and not doubt.in_reconcile_round(self.run.state, phase.name):
            return False, None, doubt.RECONCILE_ONLY, None
        profile = route.skips(self.cfg, self.run.state.get("route"), key, step) if key.count("/") == 1 else None
        if profile is not None:
            return False, f"route:{profile}", f"route profile {profile} skips it", None
        if step.when is not None:
            value, reason = self.decide(phase, step.when, f"{key}.when")
            if value is None:
                return None, condition_label(step.when), reason, step.when
            if not value:
                return False, condition_label(step.when), reason, step.when
        if step.unless is not None:
            value, reason = self.decide(phase, step.unless, f"{key}.unless")
            if value is None:
                return None, condition_label(step.unless), reason, step.unless
            if value:
                return False, condition_label(step.unless), reason, step.unless
        return True, None, "", None

    def _own_output(self, phase: Phase, step: Step, rec: dict, failed: Any) -> bool:
        """In a refine round, whether the condition that would skip a step that ran reads the step's own
        `output` (as `unless: spec_exists` does for the draft that wrote the spec): it flipped because the
        step did its job, not because the refinement changed what the step is for."""
        if current_refine(self.run, phase.name) is None or not step.output or failed is None:
            return False
        if rec.get("status") != "refine_pending" or not (rec.get("session_id") or rec.get("result")):
            return False
        return fmt(str(step.output), self.ctx) in paths_read(self.cfg, failed, self.ctx)

    def decide(self, phase: Phase, cond: Any, cond_key: str) -> tuple[bool | None, str]:
        """Evaluate `cond`; when it is unknown, follow its `on_unknown`. `(None, reason)` = stopped.

        `last_decided_by` then says who decided it: `runner` (the files and git said), `agent` or `human`."""
        self.last_decided_by = "runner"
        result = evaluate(self.cfg, cond, self.ctx)
        if result.value is not None:
            return result.value, result.reason
        label = condition_label(cond)
        if result.on_unknown == "agent":
            value, why = self._ask_agent(phase, cond_key, label, result.reason)
            if value == _STOPPED:
                return None, result.reason
            if isinstance(value, bool):
                self._log_decision(cond_key, label, value, "agent", why)
                self.last_decided_by = "agent"
                return value, f"{result.reason}; an agent said {_word(value)}: {why}"
        return self._ask_human(cond_key, label, result.reason)

    def _ask_agent(self, phase: Phase, cond_key: str, label: str, reason: str) -> tuple[bool | str | None, str]:
        """One `mechanical`-role call that answers yes, no or unknown in `signals.answer`."""
        step = Step(id=cond_key.rsplit("/", 1)[-1], type="agent", role="mechanical", prompt="condition_question.md")
        plain = Phase(name=phase.name, agent=phase.agent, model=None, skip_if=None, steps=[])
        question = f"The runner could not decide the condition `{label}`: {reason}. Does `{label}` hold?"
        outcome = self.run_agent_step(plain, step, cond_key, extra={"question": question}, role="mechanical",
                                      size=False)
        if outcome != "done":
            return _STOPPED, ""
        # A session that hit a cap answered from a truncated read (in its wrap-up turn, or before the cap ended it):
        # never the agent's decision, so a human decides instead.
        if any(e["type"] == "session_capped" and e.get("key") == cond_key for e in self._since_step_started(cond_key)):
            return None, "the question's session reached its cap"
        try:
            result = read_result(self.run.result_path(cond_key))
        except ResultError as exc:
            return None, str(exc)
        return _yes_no(str(result.signals.get("answer", ""))), result.summary

    def _ask_human(self, cond_key: str, label: str, reason: str) -> tuple[bool | None, str]:
        given = self._latest_answers(cond_key)
        if given is not None:
            text = given.get(CONDITION_QID, "")
            value = _yes_no(text)
            if value is not None:
                self._log_decision(cond_key, label, value, "human", text)
                self.last_decided_by = "human"
                return value, f"{reason}; a human said {_word(value)}"
        if self._waiting_on(cond_key):
            return None, reason
        note = f" The answer {given.get(CONDITION_QID, '')!r} was neither yes nor no." if given is not None else ""
        question = Question(
            CONDITION_QID,
            f"`{label}` is unknown: {reason}. Treat as approved?",
            [Option("yes", f"Yes: treat `{label}` as true"), Option("no", f"No: treat `{label}` as false")],
            [],
            "other",
        )
        raise_hitl(self.cfg, self.run, "condition", cond_key, f"The runner could not decide `{label}`: {reason}.{note}",
                   [question])
        return None, reason

    def _latest_answers(self, key: str, after: int = 0) -> dict[str, str] | None:
        """The answers recorded for `key` since its last stop was raised (and after event `after`), if any."""
        events = self.run.events.read()
        raised = [e["seq"] for e in events if e["type"] == "hitl_raised" and e.get("key") == key]
        if not raised:
            return None
        since = max(raised[-1], after)
        answered = [e for e in events if e["type"] == "hitl_answered" and e.get("key") == key and e["seq"] > since]
        return dict(answered[-1].get("answers") or {}) if answered else None

    def _log_decision(self, cond_key: str, label: str, value: bool, by: str, why: str) -> None:
        logged = [e for e in self.run.events.read() if e["type"] == "condition_decided" and e.get("key") == cond_key]
        if logged and logged[-1].get("value") == value:
            return
        self.run.emit("condition_decided", key=cond_key, condition=label, value=value, decided_by=by, reason=why)

    def _branch(self, phase: Phase, step: Step, prefix: str) -> str | None:
        """The `goto` of the first `next:` branch that holds; decided once per pass of the step."""
        key = f"{prefix}/{step.id}"
        events = self.run.events.read()
        refined = max((e["seq"] for e in events if e["type"] == "phase_rejected" and e.get("phase") == phase.name), default=0)
        for event in reversed(events):
            if event["seq"] <= refined:
                break
            if event["type"] == "step_branched" and event.get("key") == key:
                return event.get("goto")
        for index, branch in enumerate(step.next or []):
            cond = branch.get("when")
            if cond is not None:
                value, reason = self.decide(phase, cond, f"{key}.next{index}")
                if value is None:
                    return _STOPPED
                if not value:
                    continue
            else:
                reason = "unconditional"
            self.run.emit("step_branched", key=key, goto=branch.get("goto"), reason=reason)
            return branch.get("goto")
        self.run.emit("step_branched", key=key, goto=None, reason="no branch holds")
        return None

    # ------------------------------------------------------------------ agent steps

    def _run_agent(self, phase: Phase, step: Step, key: str, extra: dict[str, str] | None = None) -> Outcome:
        if self.record_decisions(phase, key) == "stopped":
            return "stopped"
        self.run.refresh()
        rec = self.run.state["steps"].get(key) or {}
        refine = self.run.state.get("refine") or {}
        if step.reconciles:
            return self._run_reconcile(phase, step, key, extra)
        reconciling = doubt.in_reconcile_round(self.run.state, phase.name)
        if reconciling and step.blocks_on_findings and rec.get("status") not in ("running", "waiting_human"):
            if self._carried_over(phase, key):
                return "done"
        rerun = refine.get("phase") == phase.name and bool(rec.get("session_id") or rec.get("result"))
        # A review never resumes: it is told the last one's findings and the note. Nor does a step whose findings
        # hold the phase back, because `unchanged` would clear them with no check having run.
        review = step.role == "review" or step.blocks_on_findings
        turn_cap: int | None = None
        if review and rerun and reconciling and doubt.is_doubt_reviewer(self.cfg, phase.name, step, self.ctx.values["lane"]):
            log = self.run.events.read()
            # A later round's reviewer is shown what the artifact changed since the last review, then the dispositions,
            # and gets half the resolved turn cap. With no usable base (`delta_for_review`) it is the full prompt as before.
            artifact = fmt(str(doubt.reconcile_steps(phase, self.ctx.values["lane"])[0].output), self.ctx)
            delta = doubt.delta_for_review(self.worktree, log, phase.name, key, artifact)
            earlier = "\n\n".join(part for part in (delta, doubt.earlier_for_review(log, phase.name)) if part)
            extra = {**(extra or {}), "earlier_findings": earlier}
            if delta:
                agent_name = step_agent(self.cfg, phase, step)
                turn_cap = doubt.delta_turn_cap(resolve_turn_cap(self.cfg, agent_name, step, step.role))
        elif review and rerun:
            extra = {**(extra or {}), "earlier_findings": self._earlier_step_review(key, refine.get("note"))}
        mode = "refine" if rerun and not review else "first"
        fix_first = None
        if step.gates_first and not self.dry_run and rec.get("status") not in PRERUN_SKIP:
            if self.current_wait() is not None:
                return "stopped"
            evidence, fix_first = self._prerun_gates(step, key)
            extra = {**(extra or {}), "gate_evidence": evidence}
        outcome = self.run_agent_step(phase, step, key, extra=extra, mode=mode, fix_first=fix_first, turn_cap=turn_cap)
        if outcome == "done" and rec.get("status") not in DONE_STATUSES and writes_questions(step):
            self._render_questions(key, mode == "refine")
        if outcome == "done" and rec.get("status") not in DONE_STATUSES and writes_triage(step):
            self._render_triage(key, mode == "refine")
        return outcome

    # ------------------------------------------------------------------ reconcile rounds

    def _run_reconcile(self, phase: Phase, step: Step, key: str, extra: dict[str, str] | None) -> Outcome:
        """The reconcile step of a reconcile round: a fresh session (never `refine`, whose prompt asks for `unchanged`)
        that answers the round's findings and edits only its `output`. Once it is done the runner records what it
        answered (`findings_reconciled`), then stops for a human when its edit changed which steps of the phase run."""
        opened = self._round_opened(phase.name)
        number = (opened or {}).get("reconcile_round") or ""
        extra = {**(extra or {}), "reconcile_output": fmt(str(step.output), self.ctx), "refine_round": str(number)}
        outcome = self.run_agent_step(phase, step, key, extra=extra, mode="first")
        if outcome != "done":
            return outcome
        self._reconciled(phase, key)
        return "stopped" if self.conditions_changed(phase) else "done"

    def _round_opened(self, phase: str, events: list[dict] | None = None) -> dict | None:
        """The `phase_rejected` that opened the reconcile round `phase` is in, or None outside one."""
        if not doubt.in_reconcile_round(self.run.state, phase):
            return None
        events = self.run.events.read() if events is None else events
        opened = [e for e in events if e["type"] == "phase_rejected" and e.get("phase") == phase]
        return opened[-1] if opened and opened[-1].get("kind") == doubt.RECONCILE else None

    def _reconciled(self, phase: Phase, key: str) -> None:
        """Record `findings_reconciled` for the round's reconcile step `key`, once it is done and when the round has
        none for it yet (also after a crash, before the round's review runs). `before` is the artifact's digest when
        the round opened, never one taken at a restart; `after` is the digest now."""
        self.run.refresh()
        if (self.run.state["steps"].get(key) or {}).get("status") not in DONE_STATUSES:
            return
        events = self.run.events.read()
        opened = self._round_opened(phase.name, events)
        if opened is None or any(e["type"] == "findings_reconciled" and e.get("key") == key and e["seq"] > opened["seq"]
                                 for e in events):
            return
        step = next((s for s in for_lane(phase.steps, self.ctx.values["lane"]) if f"{phase.name}/{s.id}" == key), None)
        if step is None:
            return
        ids = [f["id"] for f in opened.get("findings") or [] if isinstance(f, dict) and isinstance(f.get("id"), str)]
        try:
            raw = read_result(self.run.result_path(key)).dispositions
        except ResultError:
            raw = []
        kept = doubt.parse_dispositions(raw, set(ids))
        answered = doubt.answered_boundary(events, key, int(opened["seq"]))
        digests = (self.run.state.get("refine") or {}).get("digests") or opened.get("digests") or {}
        self.run.emit("findings_reconciled", key=key, phase=phase.name, round=opened.get("reconcile_round"),
                      dispositions=[{"finding": d.finding, "class": d.cls, "note": d.note} for d in kept],
                      unresolved=doubt.unresolved(ids, kept, answered), before=str(digests.get(key) or ""),
                      after=doubt.artifact_digest(self.worktree, fmt(str(step.output), self.ctx)))

    def _carried_over(self, phase: Phase, key: str) -> bool:
        """For a review in a reconcile round: record a lost `findings_reconciled` first, and when the round's reconcile
        step left the artifact as it was, carry the last review over (`step_unchanged`) instead of running it."""
        lane = self.ctx.values["lane"]
        for step in doubt.reconcile_steps(phase, lane):
            self._reconciled(phase, f"{phase.name}/{step.id}")
        events = self.run.events.read()
        opened = self._round_opened(phase.name, events)
        if opened is None:
            return False
        records = [e for e in events if e["type"] == "findings_reconciled" and e["seq"] > opened["seq"]]
        if not records or records[-1].get("before") != records[-1].get("after"):
            return False
        self.run.emit("step_unchanged", key=key, reason="the artifact did not change, so the last review stands")
        return True

    def phase_conditions(self, phase: Phase) -> dict[str, bool]:
        """Whether each step a reconcile round does not run would run now (its `when` and `unless`, an unknown counted
        as running), and the same for the phase's doubt reviews: what a reconcile edit must not change."""
        lane = self.ctx.values["lane"]
        keys, reviews = set(doubt.round_keys(phase, lane)), set(doubt.flagged_keys(phase, lane))
        found: dict[str, bool] = {}
        for key, step in _walk(phase.steps, phase.name, lane):
            if (key not in keys or key in reviews) and (step.when is not None or step.unless is not None):
                found[key] = self._would_run(step)
        return found

    def _would_run(self, step: Step) -> bool:
        when = evaluate(self.cfg, step.when, self.ctx).value if step.when is not None else True
        unless = evaluate(self.cfg, step.unless, self.ctx).value if step.unless is not None else False
        return when is not False and unless is not True

    def conditions_changed(self, phase: Phase) -> bool:
        """After the round's reconcile step: when its edit turned a doubt review's conditions false, or another step's
        true (an Open Question makes grilling due), record `reconcile_changed_conditions` and stop for a human, once
        per round. The phase is then never settled as if the review had passed. True when the run stopped."""
        self.run.refresh()
        events = self.run.events.read()
        opened = self._round_opened(phase.name, events)
        if opened is None or not isinstance(opened.get("conditions"), dict):
            return False
        lane = self.ctx.values["lane"]
        keys = [f"{phase.name}/{s.id}" for s in doubt.reconcile_steps(phase, lane)]
        done = [k for k in keys if (self.run.state["steps"].get(k) or {}).get("status") in DONE_STATUSES]
        if not done or any(e["type"] == "reconcile_changed_conditions" and e["seq"] > opened["seq"] for e in events):
            return False
        reviews = set(doubt.flagged_keys(phase, lane))
        steps = dict(_walk(phase.steps, phase.name, lane))
        now = self.phase_conditions(phase)
        changed: dict[str, str] = {}
        for key, was in opened["conditions"].items():
            if key not in now or key not in steps or was == now[key]:
                continue
            if (key in reviews) == bool(was):  # a review that would have run, or another step that would not have
                step = steps[key]
                changed[key] = condition_label(step.when if step.when is not None else step.unless)
        if not changed:
            return False
        key = done[0]
        self.run.emit("reconcile_changed_conditions", key=key, phase=phase.name, changed=changed)
        which = ", ".join(f"`{k}` ({label})" for k, label in changed.items())
        raise_hitl(self.cfg, self.run, RECONCILE_CHANGED, key,
                   f"The reconcile edit of {key} changed which steps of {phase.name} run: {which}. The runner does not "
                   f"treat the phase as reviewed. Check the artifact: approve to go on with it as it is, or reject the "
                   f"phase with a note.")
        return True

    def _ci_tier(self, step: Step, key: str) -> dict | None:
        """The tier and changed paths of the verify step's gates when CI is the evidence, None for any other step.
        The step's own gate run (`Executor._gate_tier`) and its `gates_first` pre-run take the same value, so
        neither runs the full tier that CI stands in for."""
        if not self._ci_verifies(key):
            return None
        scope = self._ci_scope(step)
        if scope is not None:
            return {"tier": "affected", "changed": scope[0]}
        return {"tier": "full", "changed": ()}

    def _prerun_gates(self, step: Step, key: str) -> tuple[str, list[GateResult] | None]:
        """Run a `gates_first` step's gates before its session: their output is the session's evidence.

        Returns the `{gate_evidence}` text and the failed gates (None when all passed), which start the
        session in its fix loop. The tree is recorded so the gates are not run again on it afterwards."""
        tree = snapshot(self.worktree)
        # With `verify.evidence: ci` the verify step's gates run at the affected tier here too, as in its own run.
        results = run_gates_reusing(self.cfg, self.run, key, step.gates or [], self.worktree,
                                    self.run.gate_log_dir(key), tree, **(self._ci_tier(step, key) or {}))
        record_results(self.run, key, results, tree)
        # A gate that timed out is no failure for the session to fix: the step's own gate run, after the session
        # settles, waits for the other gates and runs it once more (`Executor._settle_timeouts`).
        failed = [r for r in results if not (r.passed or r.skipped or r.timed_out)]
        self.run.emit("gates_prerun", key=key, tree=tree, passed=gates_ok(results))
        return gate_evidence(results, tree), failed or None

    def _render_questions(self, key: str, refine: bool) -> None:
        """D6: questions a grilling step put in its result become `runs/<run>/questions.md`."""
        try:
            result = read_result(self.run.result_path(key), refine=refine)
        except ResultError:
            return
        if not result.questions:
            return
        path = self.run.questions_path()
        render_inbox(path, f"{self.run.id}: questions from {key}", result.summary, result.questions)
        self.run.emit("questions_rendered", key=key, path=str(path), questions=[asdict(q) for q in result.questions])

    def _render_triage(self, key: str, refine: bool) -> None:
        """The facts a triage step put in `signals.triage` become `runs/<run>/triage.md`, which the phase's approval
        page shows and the later steps read (`workspace.INPUT_FILES`). The runner writes the file, and every model
        value in it, the summary included, is passed through `hitl.clean_fact` onto one labelled line: no heading,
        no list item and no `Label:` row of its own can start in it, so the agent cannot forge the page. A run over
        several targets gets one block for each (`_triage_of`)."""
        try:
            result = read_result(self.run.result_path(key), refine=refine)
        except ResultError:
            return
        reported = result.signals.get("triage") if isinstance(result.signals, dict) else None
        lines, facts, targets = _triage_of(self.run.dir, reported, self.cfg.vuln.major_path)
        rows = [f"Summary: {clean_fact(result.summary) or '(none)'}", *lines]
        path = self.run.dir / TRIAGE_SUFFIX
        text = f"# {self.run.id}: triage from {key}\n\n" + "\n".join(rows) + "\n"
        safeio.replace_file(path, text.encode("utf-8"))
        self.run.emit("triage_rendered", key=key, path=str(path), facts=facts, **({"targets": targets} if targets else {}))

    # ------------------------------------------------------------------ groups

    def _run_group(self, phase: Phase, step: Step, key: str) -> tuple[Outcome, bool]:
        if not step.repeat:
            return self.run_steps(phase, step.steps, key)
        until = step.repeat["until"]
        rounds = int(step.repeat["max_rounds"])
        ran = False
        for round_ in range(1, rounds + 1):
            prefix = f"{key}/r{round_}"
            outcome, round_ran = self.run_steps(phase, step.steps, prefix)
            ran = ran or round_ran
            if outcome == "stopped":
                return "stopped", ran
            later = f"{key}/r{round_ + 1}/"
            if round_ < rounds and any(k.startswith(later) for k in self.run.state["steps"]):
                continue  # the next round already began: this round's `until` was decided then
            value, reason = self.decide(phase, until, f"{prefix}.until")
            if value is None:
                return "stopped", ran
            if value:
                return "done", ran
            if round_ < rounds and self._asked_nothing(step, prefix):
                # the round's questions step found nothing to ask, so the next round would read the same files
                # and ask nothing again: the condition and the questions step disagree, which a human settles
                return self._stop_rounds(key, until, f"after round {round_} of {key}, whose questions step asked "
                                                      f"none, so another round would not change it", reason), ran
        return self._stop_rounds(key, until, f"after {rounds} rounds of {key}", reason), ran

    def _asked_nothing(self, group: Step, prefix: str) -> bool:
        """Whether this round of `group` had an `answered_file` checkpoint whose latest clearing had no questions
        (only the latest counts: a phase sent back runs the round again under the same keys)."""
        keys = {f"{prefix}/{s.id}" for s in group.steps if s.type == "checkpoint" and s.wait_for == "answered_file"}
        latest = {e["key"]: e for e in self.run.events.read() if e["type"] == "checkpoint_cleared" and e.get("key") in keys}
        return any(e.get("reason") == NO_QUESTIONS for e in latest.values())

    def _stop_rounds(self, key: str, until: Any, when: str, reason: str) -> Outcome:
        """The repeat group `key` stops for a human (`max_rounds`): `until` still does not hold."""
        if not self._waiting_on(key):
            raise_hitl(self.cfg, self.run, "max_rounds", key,
                       f"`{condition_label(until)}` still does not hold {when} ({reason}). Approve to go on as it is.")
        return "stopped"

    # ------------------------------------------------------------------ checkpoints

    def _run_checkpoint(self, phase: Phase, step: Step, key: str) -> Outcome:
        if self._waiting_elsewhere(key):
            return "stopped"
        rendered = self._questions_rendered(key.rsplit("/", 1)[0])
        rec = self.run.state["steps"].get(key) or {}
        if rec.get("status") == "refine_pending" and self._reusable(phase, key, rendered):
            self.run.emit("checkpoint_reused", key=key)
            return "done"
        if step.wait_for == "answered_file":
            return self._answered_file(key, rendered)
        if self._waiting_on(key):
            return "stopped"
        raise_hitl(self.cfg, self.run, "checkpoint", key,
                   f"Checkpoint `{step.name or step.id}`: a human decides before {phase.name} goes on.")
        return "stopped"

    def _reusable(self, phase: Phase, key: str, rendered: dict | None) -> bool:
        """In a refine round, an earlier answer stands unless a refined step wrote new questions."""
        events = self.run.events.read()
        if not any(e["type"] == "checkpoint_cleared" and e.get("key") == key for e in events):
            return False
        refined = max((e["seq"] for e in events if e["type"] == "phase_rejected" and e.get("phase") == phase.name), default=0)
        return rendered is None or rendered["seq"] < refined

    def _questions_rendered(self, prefix: str) -> dict | None:
        """The latest questions file written by a step of the same list as this checkpoint."""
        for event in reversed(self.run.events.read()):
            if event["type"] == "questions_rendered" and str(event.get("key", "")).rsplit("/", 1)[0] == prefix:
                return event
        return None

    def _latest_answer_is_machine(self, key: str) -> bool:
        """Whether the latest `hitl_answered` on `key` came from the runner or a precedent, not from a person."""
        from agentflow.autonomy import MACHINE_BY  # autonomy imports this module

        latest = [e for e in self.run.events.read() if e["type"] == "hitl_answered" and e.get("key") == key]
        return bool(latest) and latest[-1].get("by") in MACHINE_BY

    def _answered_file(self, key: str, rendered: dict | None) -> Outcome:
        """Cleared once every `Answer:` in questions.md is filled (in the file, or via `agentflow answer`)."""
        questions = question_objects(rendered["questions"]) if rendered else []
        if not questions:
            self.run.emit("checkpoint_cleared", key=key, reason=NO_QUESTIONS, answers={})
            return "done"
        path = self.run.questions_path()
        if not path.exists():
            render_inbox(path, f"{self.run.id}: questions from {rendered['key']}", "", questions)
        given = self._latest_answers(key, after=rendered["seq"] if rendered else 0)
        if given:
            from agentflow import precedent  # precedent's own imports reach modules that import this one

            write_applied(path, precedent.applied_blocks(self.run.events.read(), key))  # before the answers: the block sits above its `Answer:`
            write_answers(path, given)
        answers = parse_answers(path)
        if all(answers.get(q.id) for q in questions):
            self.run.emit("checkpoint_cleared", by="questions.md", key=key, path=str(path),
                          answers={q.id: answers[q.id] for q in questions})
            if not self._latest_answer_is_machine(key):  # a precedent's own answer is no person agreeing with it
                record_agreement(self.run, key, {q.id: answers[q.id] for q in questions})  # once per found; a no-op if `answer` did
            return "done"
        if self._waiting_on(key):
            return "stopped"
        shown = self.look_for_precedents("checkpoint", key, questions)
        if not isinstance(shown, dict):  # the precedent session changed the repository: the run is already stopped
            return "stopped"
        raise_hitl(self.cfg, self.run, "checkpoint", key,
                   f"Answer the questions in {path} (every `Answer:` line), or run `agentflow answer {self.run.id}`.",
                   questions, precedents=shown)
        return "stopped"

    # ------------------------------------------------------------------ gates and commits

    def _run_gate_step(self, phase: Phase, step: Step, key: str) -> Outcome:
        """Run the step's gates; a failure stops for a human, and approving runs them again."""
        if self.current_wait() is not None:
            return "stopped"
        tree = snapshot(self.worktree)
        results = run_gates_reusing(self.cfg, self.run, key, step.gates or [], self.worktree,
                                    self.run.gate_log_dir(key), tree)
        record_results(self.run, key, results, tree)
        if gates_ok(results):
            self.run.emit("step_finished", key=key, status="done", summary=summarize(results))
            return "done"
        failed = [r for r in results if not (r.passed or r.skipped)]
        raise_hitl(self.cfg, self.run, "gate_failed", key, f"Gates failed in {key}: {', '.join(r.name for r in failed)}.",
                   extra=self._gate_report(failed))
        return "stopped"

    def _run_commit_step(self, phase: Phase, step: Step, key: str) -> Outcome:
        if self.current_wait() is not None:
            return "stopped"
        message = fmt(step.message or f"Step {key}", self.ctx)
        refine = current_refine(self.run, phase.name)
        if refine is not None:  # a refine round commits on top, with the note
            message = f"{refine_subject(step.id, message)}\n\n{refine_note_block(refine)}"
        try:
            sha = commit(self.worktree, message, self.cfg, expected_head=runner_head(self.run),
                         forbid=[*step.forbid, *vuln.run_forbidden(self.cfg, self.run)])
        except CommitRejected as exc:
            summary = f"Guard violation in {key}: {exc.kind}: {exc}"
            raise_hitl(self.cfg, self.run, "guard_violation", key, summary)
            self.run.emit("step_finished", key=key, status="failed", summary=summary)
            return "stopped"
        except NothingToCommit:
            sha = None
        if sha:
            self.run.emit("step_committed", key=key, sha=sha, summary=message)
        self.run.emit("step_finished", key=key, status="done", summary=message, sha=sha)
        return "done"

    # ------------------------------------------------------------------ dry run

    def _dry_verdict(self, step: Step) -> tuple[str, str]:
        """`run`, `skip` or `ask` (unknown, so a real run would decide it then) from `when`/`unless`. A `reconciles`
        step is skipped: a dry run never has a reconcile round."""
        if step.reconciles:
            return "skip", doubt.RECONCILE_ONLY
        for cond, skip_on in ((step.when, False), (step.unless, True)):
            if cond is None:
                continue
            result = evaluate(self.cfg, cond, self.ctx)
            if result.value is None:
                return "ask", result.reason
            if result.value is skip_on:
                return "skip", result.reason
        return "run", ""

    def _say(self, text: str) -> None:
        print(text, file=self.out or sys.stdout)

    def _dry_agent(self, phase: Phase, step: Step, key: str, indent: str, extra: dict | None = None) -> None:
        argv = self.dry_agent_argv(phase, step, key, extra)
        prompt = f"<prompt: {step.prompt or 'step.md'}, {len(argv[-1])} chars>"
        label = f" ({extra['task_title']})" if extra and extra.get("task_title") else ""
        self._say(f"{indent}{key}{label}: {shlex.join(argv[:-1])} {prompt}")
        if step.gates:
            self._dry_gates(step.gates, indent + "  ")
        for name in step.checks:
            self._say(f"{indent}  doc check {name} (on the diff since the step started)")

    def _dry_gates(self, names: str | list[str], indent: str) -> None:
        for gate in resolve(self.cfg, names):
            where = f" (in {gate.cwd})" if gate.cwd else ""
            only = f" (skipped unless {gate.when_exists} exists)" if gate.when_exists else ""
            self._say(f"{indent}gate {gate.name}: {gate.run}{where}{only}")

    def _dry_steps(self, phase: Phase, steps: list[Step], prefix: str, indent: str) -> bool:
        """Print what `steps` would do; True when any step would run."""
        ran = False
        for step in steps:
            key = f"{prefix}/{step.id}"
            verdict, why = self._dry_verdict(step)
            if verdict == "skip":
                self._say(f"{indent}– skip {key} ({why})")
                continue
            ran = True
            if verdict == "ask":
                self._say(f"{indent}? {key}: unknown condition, a real run decides it then ({why})")
            self._dry_step(phase, step, key, indent)
        return ran

    def _dry_step(self, phase: Phase, step: Step, key: str, indent: str) -> None:
        if step.type == "agent" and step.foreach:
            tasks = self._dry_tasks()
            for n, title, text in tasks:
                extra = {"task_n": n, "task_title": title, "task_text": text}
                self._dry_agent(phase, step, f"{key}/task-{n}/implement", indent, extra)
        elif step.type == "agent":
            self._dry_agent(phase, step, key, indent)
        elif step.type == "gate":
            self._say(f"{indent}{key}: gates")
            self._dry_gates(step.gates or [], indent + "  ")
        elif step.type == "group":
            repeat = step.repeat or {}
            note = (f" (repeats until {condition_label(repeat.get('until'))}, at most {repeat.get('max_rounds')} rounds)"
                    if repeat else "")
            self._say(f"{indent}{key}: group{note}")
            self._dry_steps(phase, step.steps, f"{key}/r1" if repeat else key, indent + "  ")
        elif step.type == "checkpoint":
            wait = " (answers in questions.md)" if step.wait_for == "answered_file" else ""
            self._say(f"{indent}⏸ {key}: checkpoint{wait}")
        elif step.type == "commit":
            self._say(f"{indent}{key}: git commit -m {shlex.quote(fmt(step.message or 'Step ' + key, self.ctx))}")
        elif step.type == "finish":
            base = self.cfg.project.fork_from
            opens = (f"open a draft merge request into {base}" if self.cfg.hosts.forge in integrations.GITLAB_KINDS
                     else f"gh pr create --draft --base {base} --head <branch>")
            self._say(f"{indent}{key}: git pull --no-commit origin {base}; check the result; git push -u origin <branch>; "
                      f"{opens}")
            if step.sync is not None:
                self._say(f"{indent}  (conflicts, or a failing check on the merged tree, go to {key}/{step.sync.id}-N)")
                self._dry_agent(phase, step.sync, f"{key}/{step.sync.id}-1", indent + "  ", {"sync_report": "(the conflicted files)"})
            for obligation, why in applicable(self.cfg, self.ctx, self.ctx.values["lane"]):  # the audit before the push
                require = ", ".join(str(item) for item in obligation.require)
                self._say(f"{indent}  obligation {obligation.id}: {require} ({why})")
        elif step.type == "ci":
            watch, ready = (("watch the merge request's pipeline", "mark the merge request ready")
                            if self.cfg.hosts.forge in integrations.GITLAB_KINDS
                            else ("gh pr checks <pr>", "gh pr ready <pr>"))
            self._say(f"{indent}{key}: {watch}; fix what fails and push; {ready}")

    def _dry_tasks(self) -> list[tuple[str, str, str]]:
        """The plan's unticked tasks, or one representative `Task N` when there is no plan yet."""
        rel = self.ctx.values.get("plan") or ""
        if rel and (self.ctx.repo / rel).is_file():
            tasks = [t for t in sources.parse_plan(self.ctx.repo / rel) if t.open]
            return [(str(t.n), f"Task {t.n}: {t.title}", t.text) for t in tasks]
        return [("N", "Task N (one session per plan task; no plan yet)", "(the task's text from the plan)")]


def _walk(steps: list[Step], prefix: str, lane: str) -> list[tuple[str, Step]]:
    """Every step of `lane` under `prefix` as `(key, step)`, groups recursed into (a repeated group's steps under
    their plain key, not `r<n>/`)."""
    found: list[tuple[str, Step]] = []
    for step in for_lane(steps, lane):
        key = f"{prefix}/{step.id}"
        found.append((key, step))
        found += _walk(step.steps, key, lane)
    return found


def _word(value: bool) -> str:
    return "yes" if value else "no"


def read_json(path: Path) -> Any:
    """A JSON file's content, or None when it is missing or not JSON (for reports, never for decisions)."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
