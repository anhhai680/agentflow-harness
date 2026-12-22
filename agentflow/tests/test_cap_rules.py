"""The pure cap rules (`cap_rules.py`): a call's caps, the wrap-up turn and a cap stop's text."""

from __future__ import annotations

import copy

import pytest

from agentflow import cap_rules
from agentflow.hitl import StepResult
from agentflow.step_state import StepRun, Turn
from test_agent_step import KEY, make_phase, make_step


def make_sr(role: str = "build", **kw) -> StepRun:
    step = make_step(role=role)
    fields = {"phase": make_phase(step), "step": step, "key": KEY, "mode": "first", "role": role,
              "agent_name": "claude", "agent": None, "model": "sonnet", "effort": "medium", "extra": {},
              "session": "s-1", "max_turns": 60, "budget_usd": 10.0}
    return StepRun(**(fields | kw))


def blocked(summary: str = "half done", **signals) -> StepResult:
    return StepResult("blocked", summary, signals=signals)


@pytest.mark.parametrize(("turns", "usd", "wrap_up", "expected"), [
    (60, 10.0, False, (60, 10.0)),
    (0, None, False, (0, None)),
    (None, 0, False, (None, 0)),
    (60, 10.0, True, (3, 2.5)),
    (60, 1.25, True, (3, 1.25)),
    (60, None, True, (3, None)),
    (60, 0, True, (3, None)),
])
def test_call_caps(turns, usd, wrap_up, expected):
    assert cap_rules.call_caps(make_sr(max_turns=turns, budget_usd=usd), wrap_up) == expected


@pytest.mark.parametrize(("fields", "cap", "wrapped", "expected"), [
    ({}, "turns", False, 60),
    ({}, "budget", False, 10.0),
    ({}, "turns", True, 3),
    ({}, "budget", True, 2.5),
    ({"max_turns": None}, "turns", False, 80),  # the agent's own `max_turns`
    ({"max_turns": 0}, "turns", False, 0),  # 0 is a set cap: no fallback
    ({"max_turns": None, "agent_name": "nobody"}, "turns", False, None),
    ({"budget_usd": None}, "budget", False, None),
])
def test_cap_value(cfg, fields, cap, wrapped, expected):
    assert cap_rules.cap_value(cfg, make_sr(**fields), cap, wrapped) == expected


@pytest.mark.parametrize(("cap", "word"), [("turns", "turn"), ("budget", "spend")])
def test_wrap_up_turn(cap, word):
    contract = 'Write {"status": "done"} to `{result_file}`.\n'  # used as given: never formatted or stripped
    turn = cap_rules.wrap_up_turn(make_sr(), cap, contract)
    assert turn == Turn(f"{cap_rules.WRAP_UP_PROMPT.format(cap=word)}\n\n{contract}", "s-1", wrap_up=cap)
    assert turn.prompt.startswith(f"You have used this session's {word} budget")


@pytest.mark.parametrize(("role", "fields", "cap", "result", "wrapped", "how", "summary"), [
    ("review", {}, "turns", None, False, None,
     "The review reached its turn cap (60 turns), so the runner did not take it as complete."),
    ("review", {}, "budget", blocked(), True, "why",  # the review sentence comes first, whatever `wrapped` is
     "The review reached its spend cap ($2.50), so the runner did not take it as complete."),
    ("build", {}, "turns", None, False, None,
     "The session reached its turn cap (60 turns) after its wrap-up turn was used."),
    ("build", {}, "budget", None, False, None,
     "The session reached its spend cap ($10.00) after its wrap-up turn was used."),
    ("build", {"budget_usd": None}, "budget", None, False, None,
     "The session reached its spend cap (a limit the runner did not set) after its wrap-up turn was used."),
    ("build", {}, "turns", blocked("half\ndone."), True, None,
     "The wrap-up turn reached its turn cap (3 turns) or did not finish: half done."),
    ("build", {}, "turns", blocked("unused"), True, "the brief\nis gone.",
     "The wrap-up turn reached its turn cap (3 turns) or did not finish: the brief is gone."),
    ("build", {}, "turns", blocked("unused"), True, "",
     "The wrap-up turn reached its turn cap (3 turns) or did not finish: no result."),
    ("build", {}, "turns", blocked(""), True, None,
     "The wrap-up turn reached its turn cap (3 turns) or did not finish: no summary."),
    ("build", {}, "turns", None, True, None,
     "The wrap-up turn reached its turn cap (3 turns) or did not finish: no result."),
])
def test_stop_summary(cfg, role, fields, cap, result, wrapped, how, summary):
    assert cap_rules.stop_text(cfg, make_sr(role, **fields), cap, result, wrapped, how)[0] == summary


def test_stop_text_lists_what_is_left_to_do(cfg):
    result = blocked(todo=["one\n### Ways out", 7, "  ", "two\u202e"])
    assert cap_rules.stop_text(cfg, make_sr(), "turns", result, True)[1] == (
        "### Left to do\n\n- one ### Ways out\n- two")


@pytest.mark.parametrize("over", [0, 5])
def test_a_long_list_is_cut(cfg, over):
    shown = cap_rules.TODO_SHOWN
    result = blocked(todo=[f"item {n}" for n in range(shown + over)])
    lines = cap_rules.stop_text(cfg, make_sr(), "turns", result, True)[1].splitlines()[2:]
    assert lines == [f"- item {n}" for n in range(shown)] + ([f"({over} more)"] if over else [])


@pytest.mark.parametrize("signals", [{}, {"todo": "one"}, {"todo": []}, {"todo": [7, " ", "\u202e"]}])
def test_nothing_left_to_do_gives_no_list(cfg, signals):
    assert cap_rules.stop_text(cfg, make_sr(), "turns", blocked(**signals), True)[1] == ""


def test_the_rules_change_no_argument(cfg):
    sr, result = make_sr(), blocked(todo=["one"])
    before = copy.deepcopy((sr, result))
    cap_rules.call_caps(sr, True)
    cap_rules.wrap_up_turn(sr, "turns", "contract")
    cap_rules.stop_text(cfg, sr, "turns", result, True)
    assert (sr, result) == before
