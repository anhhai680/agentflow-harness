"""Cap rules: a step's per-call turn and spend caps, its one wrap-up turn, and a cap stop's text.

Pure: no file, clock or `gh`, no event, and no change to its arguments.
"""

from __future__ import annotations

from agentflow.config import Config
from agentflow.hitl import StepResult, clean_fact
from agentflow.step_state import StepRun, Turn

# A capped call (`AgentOutcome.capped`) of an editing step that wrote no valid result gets one wrap-up turn per step
# since the last approval or reopen: the same session, resumed with these caps and `WRAP_UP_PROMPT`. A review step
# (`role: review`) gets none: a capped review stops at once, so a truncated review is never taken as complete.
WRAP_UP_TURNS = 3
WRAP_UP_BUDGET_USD = 2.5  # never more than the role's own spend cap; none when the role has none
WRAP_UP_PROMPT = ("You have used this session's {cap} budget, so the runner stopped it. Write your result now with what "
                  "you have, and do not start new work: `done` if the step is finished, else `blocked`, with what is "
                  "left in `signals.todo` as a list of one-line strings.")
CAP_KINDS = {"turns": "turn_cap", "budget": "budget_cap"}  # a cap's name -> the stop kind it raises
CAP_WORDS = {"turns": "turn", "budget": "spend"}  # `WRAP_UP_PROMPT`'s `{cap}`
TODO_SHOWN = 20  # `signals.todo` items listed in a cap stop's report


def call_caps(sr: StepRun, wrap_up: bool) -> tuple[int | None, float | None]:
    """A call's turn and spend caps: the step's own, or a wrap-up turn's (`WRAP_UP_TURNS`, and
    `WRAP_UP_BUDGET_USD` but never more than the step's spend cap, none when the step has none)."""
    if not wrap_up:
        return sr.max_turns, sr.budget_usd
    return WRAP_UP_TURNS, (min(WRAP_UP_BUDGET_USD, sr.budget_usd) if sr.budget_usd else None)


def cap_value(cfg: Config, sr: StepRun, cap: str, wrapped: bool) -> int | float | None:
    """The cap in force on the call that hit `cap`: its turns or its USD (a wrap-up turn's own when `wrapped`)."""
    turns, usd = call_caps(sr, wrapped)
    if cap != "turns":
        return usd
    if turns is None and sr.agent_name in cfg.agents:  # what `argv` passes when the call names none
        return cfg.agents[sr.agent_name].max_turns
    return turns


def wrap_up_turn(sr: StepRun, cap: str, contract: str) -> Turn:
    """The wrap-up turn after `cap`: the same session, told to write its result now."""
    return Turn(f"{WRAP_UP_PROMPT.format(cap=CAP_WORDS[cap])}\n\n{contract}", sr.session, wrap_up=cap)


def stop_text(cfg: Config, sr: StepRun, cap: str, result: StepResult | None, wrapped: bool,
              how: str | None = None) -> tuple[str, str]:
    """The `(summary, extra)` of a `turn_cap` or `budget_cap` stop. The agent's own text (the wrap-up's summary and
    `signals.todo`) goes through `clean_fact`, one line each. `how` says why a wrap-up turn did not finish when no
    call answered (it is cleaned the same way)."""
    what = "turn cap" if cap == "turns" else "spend cap"
    value = cap_value(cfg, sr, cap, wrapped)
    if value is None:
        limit = "a limit the runner did not set"
    else:
        limit = f"{value} turns" if cap == "turns" else f"${float(value):.2f}"
    if sr.step.role == "review":
        summary = f"The review reached its {what} ({limit}), so the runner did not take it as complete."
    elif wrapped:
        if how is not None:
            why = clean_fact(how).rstrip(".") or "no result"
        elif result is not None:
            why = clean_fact(result.summary).rstrip(".") or "no summary"
        else:
            why = "no result"
        summary = f"The wrap-up turn reached its {what} ({limit}) or did not finish: {why}."
    else:
        summary = f"The session reached its {what} ({limit}) after its wrap-up turn was used."
    extra = ""
    todo = result.signals.get("todo") if result is not None else None
    if isinstance(todo, list):
        items = [line for line in (clean_fact(item) for item in todo if isinstance(item, str)) if line]
        if items:
            lines = [f"- {line}" for line in items[:TODO_SHOWN]]
            if len(items) > TODO_SHOWN:
                lines.append(f"({len(items) - TODO_SHOWN} more)")
            extra = "### Left to do\n\n" + "\n".join(lines)
    return summary, extra
