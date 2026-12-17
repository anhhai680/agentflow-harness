"""Cross-model review: the pure rules. A `role: review` step may name its own agent (`agent:`), so a different model
than the one that built the code reads it. These functions decide what counts as cross-model, when a review may fall
back to its phase's agent, and how a review is worded on the pull request and the approval page. They read no file,
clock or `gh`: the events and the config come in as arguments."""

from __future__ import annotations

from dataclasses import dataclass

from agentflow.config import Config, Phase, Step, for_lane

CROSS = "cross-model"  # the review ran on an agent that did not build the code
SINGLE = "single-model"  # it ran on an agent that built it (another model of that agent counts as the same)
REASONS = ("disabled", "not_installed", "failed", "timeout")  # why a review ran on its phase's agent, not its own
DETAIL_MAX = 80


@dataclass(frozen=True)
class ReviewRun:
    key: str  # `<phase>/<step id>`
    wanted: str  # the agent the step's `agent:` names
    ran_on: str  # the agent its last start ran on
    model: str
    reason: str | None = None  # one of `REASONS` when `ran_on` is not `wanted`
    detail: str = ""


def _phase_agent(cfg: Config, phase: Phase) -> str:
    return phase.agent or cfg.defaults.agent


def wanted_agents(cfg: Config, lane: str) -> dict[str, str]:
    """`<phase>/<step id>` -> the step's `agent:`, for each top-level step of `lane` whose `agent:` is not its phase's."""
    return {f"{name}/{step.id}": step.agent
            for name, phase in cfg.phases.items() for step in for_lane(phase.steps, lane)
            if step.agent and step.agent != _phase_agent(cfg, phase)}


def can_fall_back(cfg: Config, phase: Phase, step: Step, ran_on: str) -> bool:
    """Whether a step that ran on `ran_on` may run again on its phase's agent: it has an `agent:` of its own that its
    phase's does not match, and that is the agent it just ran on."""
    return bool(step.agent) and step.agent != _phase_agent(cfg, phase) and ran_on == step.agent


def fallback_trigger(*, timed_out: bool, stalled: bool, refused_flag: str | None, exit_code: int,
                     result_error: str | None) -> tuple[str, str] | None:
    """`(reason, detail)` when a call on the step's own agent calls for a fallback, else None. `result_error is None`
    means a valid result was read."""
    if timed_out:
        return "timeout", "step timeout"
    if stalled:
        return "timeout", "idle watchdog"
    if refused_flag:
        return "failed", f"refused {refused_flag}"
    if result_error is not None:
        return "failed", f"exit {exit_code}, no valid result"
    return None


def build_agents(events: list[dict], configured: str) -> set[str]:
    """The agents that built the code: each `agent_started` of role `build` that is not a sizer's. Without one,
    `{configured}`."""
    built = {str(e.get("agent")) for e in events
             if e.get("type") == "agent_started" and e.get("role") == "build" and not e.get("sizing")}
    return built or {configured}


def review_runs(events: list[dict], wanted: dict[str, str]) -> list[ReviewRun]:
    """One run per key of `wanted` that has a `step_started`: its last one. When it ran on another agent than the one
    wanted, the reason is that of the last `review_agent_fallback` of the key before that start."""
    runs = []
    for key, agent in wanted.items():
        starts = [i for i, e in enumerate(events) if e.get("type") == "step_started" and e.get("key") == key]
        if not starts:
            continue
        last = events[starts[-1]]
        ran_on, reason, detail = str(last.get("agent")), None, ""
        if ran_on != agent:
            falls = [e for e in events[:starts[-1]] if e.get("type") == "review_agent_fallback" and e.get("key") == key]
            if falls:
                reason, detail = falls[-1].get("reason"), str(falls[-1].get("detail") or "")
        runs.append(ReviewRun(key, agent, ran_on, str(last.get("model")), reason, detail))
    return runs


def label(run: ReviewRun, build: set[str]) -> str:
    """`CROSS` when the review ran on an agent that did not build, else `SINGLE`."""
    return CROSS if run.ran_on not in build else SINGLE


def _one_line(text: str) -> str:
    """`text` on one line of at most `DETAIL_MAX` characters, with the characters that do not print dropped."""
    line = " ".join("".join(c if c.isprintable() or c.isspace() else "" for c in text).split())
    return line if len(line) <= DETAIL_MAX else line[:DETAIL_MAX - 3].rstrip() + "..."


def _reason_text(run: ReviewRun) -> str:
    detail = _one_line(run.detail)
    return {
        "disabled": f"{run.wanted} is disabled",
        "not_installed": f"{run.wanted} was not installed",
        "failed": f"{run.wanted} failed ({detail})",
        "timeout": f"{run.wanted} timed out ({detail})",
    }.get(run.reason or "", "")


def review_lines(runs: list[ReviewRun], build: set[str]) -> list[str]:
    """One line per run: `<key>`: <agent> (<model>), <label>, then the reason when it fell back."""
    lines = []
    for run in runs:
        line = f"`{run.key}`: {run.ran_on} ({run.model}), {label(run, build)}"
        text = _reason_text(run) if run.ran_on != run.wanted else ""
        lines.append(f"{line}: {text}" if text else line)
    return lines


def summary_lines(cfg: Config, events: list[dict], lane: str, phase: str | None = None) -> list[str]:
    """`review_lines` for the steps of `lane` that set `agent:`, only those under `phase` when given; `[]` when no
    step sets one. The agent that built is the `build` phase's, else `defaults.agent`, when no build event names it."""
    wanted = wanted_agents(cfg, lane)
    if phase is not None:
        wanted = {key: agent for key, agent in wanted.items() if key.startswith(f"{phase}/")}
    build_phase = cfg.phases.get("build")
    configured = _phase_agent(cfg, build_phase) if build_phase else cfg.defaults.agent
    return review_lines(review_runs(events, wanted), build_agents(events, configured))


def page_lead(cfg: Config, events: list[dict], lane: str, phase: str) -> list[str]:
    """`summary_lines` of `phase` and a blank line after them, to put above an approval page's findings; `[]` with none."""
    lines = summary_lines(cfg, events, lane, phase)
    return [*lines, ""] if lines else []
