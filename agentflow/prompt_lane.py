"""A step's prompts and reports, mixed into `lanes.Executor`.

`StepPrompts` builds the text of each of a step's turns and of the reports its stops show, and checks the spec for owed
citations. The text itself comes from `prompt_build.py` and the citation rule from `precedent.py`.
"""

from __future__ import annotations

import dataclasses
import subprocess
from typing import TYPE_CHECKING

from agentflow import graph_lane, overlays, precedent, prompt_build, step_state
from agentflow.autonomy import AUTO_BY, PRECEDENT_BY
from agentflow.conditions import fmt
from agentflow.gates import failure_report, resume_report
from agentflow.guards import HARDENED, changed_paths
from agentflow.step_state import DENIED_SHOWN

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from agentflow.conditions import Ctx
    from agentflow.config import Config
    from agentflow.context_pack import Pack
    from agentflow.gates import GateResult
    from agentflow.state import Run
    from agentflow.step_state import StepRun

RESULT_REMINDER = ("When you finish, write your result JSON to `{result_file}` again (the runner removed the last "
                   "one), as the \"When you finish\" section of your instructions says.")
RESOLVER_FINDINGS_SHOWN = 3
RESOLVER_FINDING_MAX = 600
DENIED_TEXT_MAX = 200
READ_ONLY_DENIED = "This step runs read-only (`agents.claude.read_only_roles`): these denials are by design."


class StepPrompts:
    """The prompt, citation-check and report methods of `lanes.Executor`."""

    cfg: Config
    run: Run
    ctx: Ctx
    dry_run: bool
    worktree: Path
    # provided by `lanes.Executor` and its other mixins; annotations only, so they never shadow the real methods
    _decide_brief: Callable[[StepRun], None]
    _decide_read_only: Callable[[StepRun], None]
    _set_read_only_note: Callable[[StepRun], None]
    _self_contained: Callable[[StepRun], bool]
    context_for: Callable[[StepRun], Pack | None]
    set_features: Callable[[StepRun], None]

    # ------------------------------------------------------------------ prompt pieces

    def _rec(self, sr: StepRun) -> dict:
        return {**(self.run.state["steps"].get(sr.key) or {}), "agent": sr.agent_name, "role": sr.role}

    def _step_extra(self, key: str, extra: dict | None) -> dict:
        """`extra` plus the result path, written out because a headless agent cannot read its environment."""
        return {**(extra or {}), "result_file": str(self.run.agent_result_path(key)), "phase": key.split("/")[0]}

    def _values(self, sr: StepRun) -> dict[str, str]:
        return prompt_build.step_values(self.cfg, sr.step, self.ctx, sr.extra)

    def _prompt(self, sr: StepRun, resume: str | None = None) -> str:
        """The step's prompt for a turn that resumes session `resume`, or for a fresh session when it is None.

        A fresh session (the first turn, a rollover, a refine round whose session is gone)
        holds nothing yet, so it is never built as a continuation: the skill's text goes in again."""
        step = sr.step if resume else dataclasses.replace(sr.step, continuation=False)
        if resume is None:  # decided before the prompt is built: the prompt leaves out what the brief holds
            self._decide_read_only(sr)
            self._decide_brief(sr)
            self._set_read_only_note(sr)
            if not (self.dry_run or sr.dry):
                self.set_features(sr)
        # The one builder of a step's whole prompt: a fix, continue, reminder or refine turn never gets a new pack.
        sr.context_pack = (self.context_for(sr) if not (self.dry_run or sr.dry) and sr.role != "mechanical"
                           and graph_lane.takes_context(self.cfg, sr.step, sr.key, sr.mode) else None)
        prompt = prompt_build.build_prompt(self.cfg, step, self.ctx, self._rec(sr), sr.extra, sr.mode, brief=sr.brief,
                              self_contained=self._self_contained(sr),
                              context=sr.context_pack.text if sr.context_pack else "")
        return f"{sr.lead}\n\n{prompt}" if sr.lead else prompt

    # ------------------------------------------------------------------ resumed turns

    def _result_partial(self, sr: StepRun) -> str:
        """What a resume turn ends with: the one-line reminder, which names the result file. A session with no brief
        has no `_result.md` in its system prompt, so the contract follows the reminder."""
        text = RESULT_REMINDER if sr.brief is not None else f"{RESULT_REMINDER}\n\n{prompt_build.template(self.cfg, prompt_build.RESULT).strip()}"
        return fmt(text, self._values(sr)).strip() + "\n"

    def _refine_prompt(self, sr: StepRun) -> str:
        """A refine round that resumes its session: the note and what it needs, no more. The session already holds the
        step (its preamble, head and body, or its brief), so there is no preamble, no step head and no body again, only
        the lead (gate output, when the round starts in a fix), the refine template filled in, the overlay's skill
        lines (the overlay may have become active since the first round) and the result reminder."""
        rec = self._rec(sr)
        template = prompt_build.template(self.cfg, self.cfg.phase_approval.get("refine_prompt") or prompt_build.DEFAULT_REFINE).strip()
        values = {**self._values(sr), **prompt_build.refine_values(self.ctx, rec)}
        parts = [fmt(template, values)]
        skills = overlays.skill_lines(self.cfg, self.ctx, sr.role, parts[0],
                                      security=bool(sr.extra.get(overlays.SECURITY_EXTRA)))
        if skills and self._self_contained(sr):  # the call has no skills listing: the lines name the files
            skills = prompt_build.read_file_skills(skills, self.cfg.project.skills_dir,
                                       resolve=prompt_build.skill_path(self.ctx.repo, self.cfg.project.skills_dir))
        if skills:
            parts.append(skills)
        parts.append(self._result_partial(sr).strip())
        text = "\n\n".join(parts) + "\n"
        return f"{sr.lead}\n\n{text}" if sr.lead else text

    def _continue_prompt(self, sr: StepRun, answers: dict[str, str], approved: dict | None = None,
                         result: bool = True) -> str:
        if answers:
            lines = "\n".join(f"{qid}: {text}" for qid, text in answers.items())
            by = self._answered_by(sr.key)
            who = ("The runner took a precedent's answer for each question" if by == PRECEDENT_BY
                   else "The runner took the option you recommended for each question" if by == AUTO_BY
                   else "A human answered your questions")
            lead = f"{who}:\n\n{lines}\n\nCarry on with the step using these answers."
        elif approved is not None and approved["type"] == "step_reopened":
            lead = str(approved.get("note") or "The runner reopened this step: carry on with it.")
        elif approved is not None:
            progress = self._values(sr)["progress"]
            note = f"Their note: {approved['note']}\n\n" if approved.get("note") else ""
            lead = (
                f"The runner stopped this step ({approved.get('kind')}: {approved.get('summary') or 'no summary'}). "
                f"A human looked at it and approved going on. {note}Carry on where you left off: "
                f"check the work tree and `{progress}`, then finish the step. If a command was denied earlier, "
                "try it once more, because the rules may have changed. If it is denied again, stop as `blocked` "
                "and name the exact command."
            )
        else:
            progress = self._values(sr)["progress"]
            lead = (
                "The runner stopped while this step was running. Carry on where you left off: "
                f"check the work tree and `{progress}`, then finish the step."
            )
        return f"{lead}\n\n{self._result_partial(sr)}" if result else lead

    def _answered_by(self, key: str) -> str | None:
        answered = [e for e in self.run.events.read() if e["type"] == "hitl_answered" and e.get("key") == key]
        return answered[-1].get("by") if answered else None

    def _reminder_prompt(self, sr: StepRun, error: str) -> str:
        return (
            f"The runner found no valid result.json for this step ({error}). "
            "If the step is finished, write the result file now; otherwise finish the step first.\n\n"
            f"{self._result_partial(sr)}"
        )

    def _citation_prompt(self, sr: StepRun, needles: str) -> str:
        return (
            f"The runner answered a question from a precedent, and the spec has no citation of it yet: {needles}. "
            "End the decision's line with the citation, as `(precedent: <that source>)`, under a "
            "`**Resolved (YYYY-MM-DD, from a precedent)**` heading. Then write the result file again.\n\n"
            f"{self._result_partial(sr)}"
        )

    # ------------------------------------------------------------------ citation check

    def _spec_git(self, *args: str) -> str | None:
        """A hardened, read-only git call in the work tree; `None` when it fails (the check then stays quiet)."""
        try:
            proc = subprocess.run(["git", *HARDENED, *args], cwd=self.worktree, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=60, check=False)
        except (OSError, subprocess.SubprocessError):
            return None
        return proc.stdout if proc.returncode == 0 else None

    def _citations_due(self, sr: StepRun, tree: str) -> list[str]:
        """The needles of the applied precedents this step must cite in the spec; empty unless it changed the spec
        (`tree` is the work tree after the step; the caller asks only for a `done` result). A record step owes only its
        own question's citation, any other step the phase's. A precedent the spec already cites at the step's start is
        not due again. Runs that applied no precedent return before any git call."""
        spec = self.ctx.values.get("spec")
        if not isinstance(spec, str) or not spec or not sr.start_tree:
            return []
        record = self.cfg.record_step
        owed = precedent.citations_owed(self.run.events.read(), sr.key, sr.phase.name,
                                        recording=record is not None and sr.step.id == record.id)
        if not owed or spec not in changed_paths(self.worktree, sr.start_tree, tree):
            return []
        return precedent.citations_due(owed, self._spec_git("show", f"{sr.start_tree}:{spec}") or "")

    def _missing_citations(self, sr: StepRun, tree: str) -> list[str]:
        """The due needles that no line the step added to the spec contains (a plain substring test)."""
        needles = self._citations_due(sr, tree)
        if not needles:
            return []
        spec = str(self.ctx.values.get("spec"))
        diff = self._spec_git("diff", "--no-ext-diff", "--no-textconv", "--no-color", "-U0", sr.start_tree, tree,
                              "--", spec)
        if diff is None:
            return []
        return precedent.citations_missing(needles, diff)

    # ------------------------------------------------------------------ reports and fix turns

    def stop_report(self, key: str) -> str:
        """What the resolver is told beyond the stop's summary: the inbox page a human would have read."""
        path = self.run.inbox_path(key)
        report = path.read_text(encoding="utf-8") if path.is_file() else "(no report)"
        earlier = self._earlier_resolver_findings(key)
        return f"{report.rstrip()}\n\n{earlier}" if earlier else report

    def _earlier_resolver_findings(self, key: str) -> str:
        """The last few resolver summaries the run has for steps other than `key`, so a second resolver does not
        start from nothing. A summary is model text: one line, cut."""
        found = [(e.get("key"), " ".join(str(e.get("summary") or "").split())[:RESOLVER_FINDING_MAX])
                 for e in self.run.events.read() if e["type"] == "resolve_finished" and e.get("key") != key]
        shown = [f"- `{k}`: {summary}" for k, summary in found if summary][-RESOLVER_FINDINGS_SHOWN:]
        return "### Earlier resolver findings in this run\n\n" + "\n".join(shown) if shown else ""

    def _denied_report(self, key: str, read_only: bool = False) -> str:
        """The inbox section naming what was denied since the last approval, each once, so one fix covers it. A
        `read_only` step's denials are by design, so no rule is suggested for them."""
        seen: dict[str, None] = {}
        for event in step_state.after_approval(self.run.events.read(), key):
            if event["type"] == "permission_denied" and event.get("key") == key:
                tool_input = event.get("input") if isinstance(event.get("input"), dict) else {}
                target = tool_input.get("command") or tool_input.get("file_path") or ""
                seen[f"{event.get('tool')}: {str(target)[:DENIED_TEXT_MAX]}"] = None
        if not seen:
            return ""
        shown = list(seen)[:DENIED_SHOWN]
        more = f"\n- and {len(seen) - len(shown)} more" if len(seen) > len(shown) else ""
        lines = "\n".join(f"- `{line}`" for line in shown)
        if read_only:
            return f"### Denied in this step\n\n{lines}{more}\n\n{READ_ONLY_DENIED}"
        rules = self.worktree / ".claude" / "settings.local.json"
        return (f"### Denied in this step\n\n{lines}{more}\n\nTo allow one in this run, add a narrow rule to `{rules}`. "
                "The session reads the worktree's settings, and a change to `.claude/settings.json` there is a guard "
                "violation. To keep it for later runs, add it to `.claude/settings.json` on the main checkout.")

    def _gate_report(self, failed: list[GateResult]) -> str:
        return failure_report(failed)

    def _fix_lead(self, sr: StepRun, failed: list[GateResult], attempt: int, excerpt: bool) -> str:
        """The fix turn's lead. A session that has seen this step gets `excerpt`: the gate output cut to
        `context.resume_gate_lines`, each gate's log path kept. A step that starts fresh gets the whole report."""
        lead = (
            f"The gates failed (fix attempt {attempt} of {self.cfg.defaults.fix_attempts}). "
            "Fix the cause in this session: never weaken a check, skip a test or add a suppression. "
            "Re-run only what failed (the failing tests, or the one lint or type check), with quiet flags, not the "
            "whole gate, then write the result file again: the runner runs every gate after you."
        )
        report = resume_report(failed, self.cfg.context.resume_gate_lines) if excerpt else self._gate_report(failed)
        return f"{lead}\n\n{report}"

    def _fix_prompt(self, sr: StepRun, failed: list[GateResult]) -> str:
        return f"{self._fix_lead(sr, failed, sr.fixes, excerpt=True)}\n\n{self._result_partial(sr)}"
