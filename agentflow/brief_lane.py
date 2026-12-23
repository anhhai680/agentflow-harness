"""A session's read-only setting and run brief, mixed into `lanes.Executor`.

`StepBrief` decides whether a fresh session runs read-only and which brief it gets, pins that brief, and checks the pin
before every call. The brief's text comes from `prompt_build.py` and `brief.py`.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from agentflow import brief as brief_mod
from agentflow import prompt_build, safeio
from agentflow.agents import read_only_allow
from agentflow.conditions import fmt
from agentflow.gates import results_table
from agentflow.guards import changed_paths
from agentflow.step_state import Turn

if TYPE_CHECKING:
    from collections.abc import Callable

    from agentflow.config import Config
    from agentflow.state import Run
    from agentflow.step_state import StepRun

BRIEF_FLAGS = ("rules", "skill", "files")
BRIEF_LEAD = ("This is a fresh session: the runner could not give this step's earlier session its brief again. "
              "Continue the step from `{progress}` and `{handoff}`: read them first, check the work tree, and do not "
              "redo finished work.")
BRIEF_CARRIED = ("## The message the earlier session was about to get\n\nThe runner was about to send this to the earlier "
                 "session. Whatever it holds (answers, a note, gate output) still applies to this step: act on it.")


def _pin(value: object) -> dict | None:
    """A recorded pin, or None (no brief, or a session from before the brief)."""
    return value if isinstance(value, dict) else None


PIN_FIELDS: dict[str, type] = {"path": str, "sha256": str, "rules": bool, "skill": bool, "files": bool, "phase": str,
                               "role": str}  # what `build_brief` pins, every one of them
PIN_OPTIONAL: dict[str, type] = {"rules_fallback": str}
PIN_SHA = re.compile(r"[0-9a-f]{64}")


def _pin_ok(pin: dict) -> bool:
    """`pin` has exactly the fields `build_brief` gives, of their types (a flag is a bool, never a truthy stand-in) and
    a full SHA-256 digest. Anything else is malformed: the session's brief is replaced, never trusted."""
    fields = {**PIN_FIELDS, **PIN_OPTIONAL}
    if not set(PIN_FIELDS) <= set(pin) <= set(fields):
        return False
    return all(type(pin[key]) is fields[key] for key in pin) and bool(PIN_SHA.fullmatch(pin["sha256"]))


def _same_flags(a: dict, b: dict) -> bool:
    return all(type(a.get(flag)) is bool and a.get(flag) is b.get(flag) for flag in BRIEF_FLAGS)


class StepBrief:
    """The read-only setting and run brief methods of `lanes.Executor`."""

    cfg: Config
    run: Run
    dry_run: bool
    briefs: bool
    worktree: Path
    _brief_texts: dict[str, tuple[str, dict]]  # created in `Executor.__init__`
    # provided by `lanes.Executor` and its other mixins; annotations only, so they never shadow the real methods
    _cap_stop: Callable[..., None]
    _values: Callable[[StepRun], dict[str, str]]
    _prompt: Callable[[StepRun], str]
    _fix_lead: Callable[..., str]

    # -- read-only roles (`agents.<name>.read_only_roles`)

    def _decide_read_only(self, sr: StepRun) -> None:
        """A fresh session's read-only setting (`sr.read_only`): its role is one of the agent's `read_only_roles`, the
        agent takes the setting, and the allow rule can name the workspace exactly. A workspace path it can't name runs
        the step as before, never read-only, and says so once per run (`read_only_skipped`); a dry run says nothing."""
        sr.read_only = False
        spec = self.cfg.agents.get(sr.agent_name)
        if spec is None or sr.role not in spec.read_only_roles or not getattr(sr.agent, "takes_read_only_role", False):
            return
        try:
            read_only_allow([self.run.agent_dir])  # the rules `agents.argv` builds: it raises the same way
        except ValueError as exc:
            if not (self.dry_run or sr.dry) and not any(
                    e["type"] == "read_only_skipped" for e in self.run.events.read()):
                self.run.emit("read_only_skipped", key=sr.key, reason=str(exc))
            return
        sr.read_only = sr.read_only_seen = True

    def _set_read_only_note(self, sr: StepRun) -> None:
        """A fresh read-only session's `{read_only_note}`: the note (its `{progress}` filled in here, because a value's
        own placeholders are never filled) and the table of the run's gate results to date when it has any. Any other
        fresh session, or a resumed turn, has none: a resumed session was told at its start."""
        extra = {k: v for k, v in sr.extra.items() if k != "read_only_note"}
        if sr.read_only:
            note = fmt(getattr(sr.agent, "read_only_note", None) or prompt_build.READ_ONLY_NOTE, {"progress": self._values(sr)["progress"]})
            table = results_table(self.run.events.read())
            extra["read_only_note"] = f"{note}\n\n{table}" if table else note
        sr.extra = extra

    def _load_read_only(self, sr: StepRun, row: dict, session: str) -> None:
        """A resumed session's read-only setting, from its step row (`agent_started.read_only`), whatever the config
        says now. A session from before the setting, or a row whose setting belongs to another session, is False."""
        sr.read_only = row.get("read_only") is True and row.get("read_only_session") == session
        sr.read_only_seen = sr.read_only_seen or sr.read_only

    def _guard_read_only(self, sr: StepRun) -> bool:
        """The tree guard's `read_only` (`check_step`): this session is read-only, or an earlier session of the step
        since its baseline was (`read_only_seen`), whatever a fresh session decided since. The argv and the prompt
        follow `sr.read_only` alone."""
        return sr.read_only or sr.read_only_seen

    def _self_contained(self, sr: StepRun) -> bool:
        """The call gets no skills listing (`--disable-slash-commands`), so its prompt names skill files, not skills: a
        read-only session, a reconcile step and the record step."""
        record = self.cfg.record_step
        return sr.read_only or sr.step.reconciles or (record is not None and sr.step.id == record.id)

    def _read_only_edits_left(self, since: list[dict], tree: str) -> list[str]:
        """The paths the step's last `read_only_edit` violation named that `tree` still has changed against the start
        of that failed session (its `step_started`, the first of `since`). A restart must not adopt them."""
        if not since or not since[0].get("start_tree"):
            return []
        named: list[str] = []
        for event in since:
            if event["type"] == "guard_tripped":
                found = [str(v.get("detail")) for v in event.get("violations") or []
                         if isinstance(v, dict) and v.get("kind") == "read_only_edit"]
                named = found or named
        if not named:
            return []
        try:
            still = set(changed_paths(self.worktree, str(since[0]["start_tree"]), tree))
        except (subprocess.CalledProcessError, OSError):  # the start tree can't be read: every named path counts
            return named
        return [path for path in named if path in still]

    # -- the run brief

    def _decide_brief(self, sr: StepRun) -> None:
        """A fresh session's brief: built and written (`sr.brief`, `sr.brief_text`) when this executor gives briefs,
        `context.run_brief` is on and the agent takes one; a brief that can't be built or written gives none, and
        the reason goes on the call's `agent_started` (`sr.brief_skipped`). A dry run builds it and writes nothing."""
        sr.brief = sr.brief_text = sr.brief_skipped = sr.brief_invalid = None
        if not (self.briefs and self.cfg.context.run_brief and getattr(sr.agent, "takes_brief", False)):
            return
        if sr.brief_refused:
            sr.brief_skipped = sr.brief_refused
            return
        built = self._build_brief(sr, sr.phase.name, sr.role)
        if isinstance(built, str):
            sr.brief_skipped = built
            return
        text, pin = built
        if not (self.dry_run or sr.dry):
            why = self._write_brief(pin, text)
            if why:
                sr.brief_skipped = why
                return
        sr.brief, sr.brief_text = pin, text
        self._brief_texts[pin["sha256"]] = (text, pin)

    def _build_brief(self, sr: StepRun, phase_name: str, role: str) -> tuple[str, dict] | str:
        try:
            body = prompt_build.template(self.cfg, sr.step.prompt or prompt_build.DEFAULT_TEMPLATE).strip()
        except (OSError, UnicodeError) as exc:
            return f"the step's template could not be read: {exc}"[:prompt_build.BRIEF_REASON_MAX]
        return prompt_build.build_brief(self.cfg, self.run, phase_name, sr.step, role, body, self._values(sr))

    def _write_brief(self, pin: dict, text: str) -> str | None:
        """Write the brief file afresh (whatever is at its path is replaced, never followed); why it failed, or None."""
        try:
            safeio.ensure_dir(self.run.dir / prompt_build.BRIEF_DIR)
            safeio.replace_file(Path(str(pin["path"])), text.encode("utf-8"))
        except OSError as exc:
            return f"the brief file could not be written: {exc}"[:prompt_build.BRIEF_REASON_MAX]
        return None

    def _load_pin(self, sr: StepRun, row: dict, session: str) -> None:
        """A resumed session's pin, from its step row in state; its text when this executor wrote it, else rebuilt
        before the call. A pin that is malformed (`_pin_ok`) or bound to another session than `session` (the row's
        `brief_session`) is refused at the call (`sr.brief_invalid`), which then starts a fresh session."""
        sr.brief = _pin(row.get("brief"))
        sr.brief_invalid = None
        if sr.brief is not None and not _pin_ok(sr.brief):
            sr.brief_invalid = "the pinned brief is malformed"
        elif sr.brief is not None and row.get("brief_session") != session:
            sr.brief_invalid = "the pinned brief belongs to another session"
        cached = self._brief_texts.get(str(sr.brief.get("sha256"))) if sr.brief is not None else None
        sr.brief_text = cached[0] if cached is not None and _same_flags(cached[1], sr.brief) else None

    def _ensure_brief(self, sr: StepRun) -> str | None:
        """Before every call of a session with a pin: the pinned file holds exactly the pinned text. The text is the
        one kept in memory, or after a restart `build_brief` run again for the pinned phase and role; it must have the
        pinned digest and flags, and the pinned path must be this run's brief file named by that digest. Why the call
        can't have it, or None."""
        pin = sr.brief
        if pin is None:
            return None
        if sr.brief_invalid is not None:
            return sr.brief_invalid
        try:
            phase, role, sha = str(pin["phase"]), str(pin["role"]), str(pin["sha256"])
            path = Path(str(pin["path"]))
        except (KeyError, TypeError, ValueError):
            return "the pinned brief is malformed"
        text = sr.brief_text
        if text is None:
            built = self._build_brief(sr, phase, role)
            if isinstance(built, str):
                return f"the brief could not be rebuilt: {built}"[:prompt_build.BRIEF_REASON_MAX]
            text, rebuilt = built
            if not _same_flags(rebuilt, pin):
                return "the rebuilt brief does not hold what its pin says"
        if brief_mod.digest(text) != sha:
            return "the brief does not match its pinned digest"
        if path != self.run.dir / prompt_build.BRIEF_DIR / brief_mod.file_name(phase, role, text):
            return "the pinned path is not this run's brief file"
        why = self._write_brief(pin, text)
        if why:
            return why
        sr.brief_text = text
        self._brief_texts[sha] = (text, pin)
        return None

    def _replace_brief(self, sr: StepRun, turn: Turn, why: str) -> Turn | None:
        """The session's brief can't be given to its next call (a template changed between a shared session's tasks,
        an engine upgrade, a tampered file): a fresh session, which records a new pin, as `_rollover` does. A fresh
        session whose own brief failed this way goes on without one, so this never loops. A resumed turn's own message
        (a human's or the runner's answers, an approval or reopen note, a fix turn's gate output) goes after the fresh
        prompt, under `BRIEF_CARRIED`, so nothing it said is lost; a fresh turn's prompt is built again whole. During a
        wrap-up turn it stops as the cap's kind instead (None), as a wrap-up turn's rollover does (`_loop`)."""
        if turn.wrap_up:  # recorded, but nothing is replaced: no fresh session starts
            self.run.emit("brief_replaced", key=sr.key, reason=why, session_id=turn.resume, wrap_up=True)
            self._cap_stop(sr, turn.wrap_up, None, wrapped=True,
                           how=f"the session's brief could not be given again: {why}")
            return None
        self.run.emit("brief_replaced", key=sr.key, reason=why, session_id=turn.resume)
        if turn.resume is None:
            sr.brief_refused = why
        old_lead = self._fresh_session(sr)
        values = self._values(sr)
        lead = BRIEF_LEAD.format(progress=values["progress"], handoff=values["handoff"])
        prompt = f"{lead}\n\n{self._prompt(sr)}"
        if turn.resume is not None:
            carried = turn.prompt.strip()
            if old_lead and carried.startswith(old_lead):  # the fresh prompt has the step's lead already, whole
                carried = carried[len(old_lead):].strip()
            prompt = f"{prompt.rstrip()}\n\n{BRIEF_CARRIED}\n\n{carried}\n"
        return Turn(prompt, None)

    def _fresh_session(self, sr: StepRun) -> str:
        """The step goes on in a fresh session (a rollover, a refine round whose session is gone, a replaced brief).
        That session has seen nothing, so a lead built with the gate excerpt for a resumed session is built again with
        the whole report. Returns the lead it had before."""
        old = sr.lead
        sr.session = None
        if sr.lead_fix is not None:
            failed, note = sr.lead_fix
            sr.lead = f"{self._fix_lead(sr, failed, 1, excerpt=False)}{note}"
        return old
