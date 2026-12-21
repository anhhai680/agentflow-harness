"""The state one agent step works on, and the pure readers of its event log."""

from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from agentflow.agents import Agent, AgentOutcome
from agentflow.config import Phase, Step
from agentflow.context_pack import Pack
from agentflow.gates import GateResult
from agentflow.guards import Violation

Mode = Literal["first", "refine"]


@dataclass
class Turn:
    """The next agent call: its prompt and the session it resumes (None = fresh)."""

    prompt: str
    resume: str | None
    wrap_up: str | None = None  # the cap (`turns` | `budget`) this wrap-up turn follows; None: not a wrap-up turn


@dataclass
class Called:
    outcome: AgentOutcome | None  # None only with `brief_error`: no agent was called
    after: str
    refused: list[Violation] = dataclasses.field(default_factory=list)  # found before the tree could be read safely
    brief_error: str | None = None  # the session's pinned brief could not be given to the call (`_ensure_brief`)


@dataclass
class StepRun:
    """One `run_agent_step` invocation's working state."""

    phase: Phase
    step: Step
    key: str
    mode: Mode
    role: str
    agent_name: str
    agent: Agent
    model: str
    effort: str
    extra: dict
    session: str | None
    agent_profile: str | None = None
    lead: str = ""  # put before every fresh prompt until the gates run again (a gate step's first fix)
    lead_fix: tuple[list[GateResult], str] | None = None  # what `lead` was built from: (failed gates, refine note)
    start_head: str = ""
    start_tree: str = ""
    resume_tree: str | None = None  # the tree when a human's approval resumed the session
    progress_mtime: float | None = None
    fixes: int = 0
    # G2: for each gate with an `affected` command that failed its last full run, the files that run named
    failed_paths: dict[str, list[str]] = dataclasses.field(default_factory=dict)
    rollovers: int = 0
    reminded: bool = False
    cite_reminded: bool = False  # the one reminder for a precedent citation missing from the spec (K5)
    proof_reminded: bool = False  # the one reminder for verify's claims nothing backs (`proof_lane.check_proof`)
    features: tuple[str, ...] | None = None  # the verify step's touched feature ids, computed once (`set_features`)
    holds: int = 0  # since the last result; these three reset once the agent can work again
    agent_failures: int = 0
    down_since: float | None = None
    reconcile_base: dict | None = None  # a reconcile step's `gitops.reconcile_baseline`, the checks compare against it
    brief: dict | None = None  # the session's pinned brief (`build_brief`); None: the session has none
    brief_text: str | None = None  # its text, kept in memory; None after a restart until `_ensure_brief` rebuilds it
    brief_skipped: str | None = None  # why the fresh session was refused one (`agent_started.brief_skipped`)
    brief_refused: str | None = None  # a fresh session's brief failed at the call: the next fresh one goes without
    brief_invalid: str | None = None  # why a resumed session's recorded pin can't be trusted (`_load_pin`)
    dry: bool = False  # `dry_agent_argv`: the brief is built but never written
    # A `read_only_roles` session (`_decide_read_only`): no edits, no skills listing, a shorter idle limit. A resumed
    # session keeps what it started with (`agent_started.read_only`, kept on the step row beside its session).
    read_only: bool = False
    # Any session of this step since its `step_started` was read-only (this process's, or a recorded `agent_started`):
    # the tree guard stays on, though a fresh session (a rollover, a config edit) re-decides `read_only` (`_guard_read_only`).
    read_only_seen: bool = False
    # This step's turn cap on every call of it (`config.resolve_turn_cap`, or half of it for a later doubt round's
    # review, `doubt.delta_turn_cap`): 0 passes no `--max-turns`; None: none configured at all.
    max_turns: int | None = None
    budget_usd: float | None = None  # this step's spend cap on every call (`config.session_budget`); None: none
    wrap_ups: int = 0  # wrap-up turns since the last approval or reopen (`session_capped` with `wrap_up: true`)
    context_pack: Pack | None = None  # the pack `_prompt` put in the next call's prompt (`graph_lane`); None: none


REOPENING = ("hitl_approved", "step_reopened")
DENIED_SHOWN = 15  # commands listed in a blocked inbox
READ_ONLY_EDITS_SHOWN = DENIED_SHOWN  # `read_only_edit` paths named in a stop; the event keeps them all


def mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except FileNotFoundError:
        return None


def count(events: list[dict], etype: str, key: str) -> int:
    return sum(1 for e in events if e["type"] == etype and e.get("key") == key)


def answers(events: list[dict], key: str) -> dict[str, str]:
    """The human's answers for `key` given since its last agent call, if any."""
    found: dict[str, str] = {}
    for event in events:
        if event["type"] == "agent_started" and event.get("step") == key:
            found = {}
        elif event["type"] == "hitl_answered" and event.get("key") == key:
            found = dict(event.get("answers") or {})
    return found


def approved(events: list[dict], key: str) -> dict | None:
    """Since the last agent call on `key`: the latest approval of a runner stop on it, or the runner
    reopening it (`step_reopened`, with the note for the session), if any."""
    found = None
    for event in events:
        if event["type"] == "agent_started" and event.get("step") == key:
            found = None
        elif event["type"] in REOPENING and event.get("key") == key:
            found = event
    return found


def after_approval(events: list[dict], key: str) -> list[dict]:
    """The events after the step was last approved or reopened: limits like fix attempts restart there."""
    for index in range(len(events) - 1, -1, -1):
        if events[index]["type"] in REOPENING and events[index].get("key") == key:
            return events[index + 1 :]
    return events


def violation_text(violations: list[Violation]) -> str:
    """The violations for a stop's summary. The `read_only_edit` paths are listed once, where the first one is, each
    quoted (`json.dumps`: a newline or a control character in a name stays on its line) and at most
    `READ_ONLY_EDITS_SHOWN` of them, then `and <k> more`; the `guard_tripped` event keeps every path."""
    edits = [v.detail for v in violations if v.kind == "read_only_edit"]
    parts: list[str] = []
    listed_edits = False
    for v in violations:
        if v.kind != "read_only_edit":
            parts.append(f"{v.kind}: {v.detail}")
        elif not listed_edits:
            listed_edits = True
            listed = ", ".join(json.dumps(path) for path in edits[:READ_ONLY_EDITS_SHOWN])
            more = f" and {len(edits) - READ_ONLY_EDITS_SHOWN} more" if len(edits) > READ_ONLY_EDITS_SHOWN else ""
            parts.append(f"read_only_edit: {listed}{more}")
    return "; ".join(parts)
