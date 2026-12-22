# Issue 262: move the cap decisions out of `lanes.py` into `cap_rules.py` — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the per-call caps, the wrap-up turn and the text of a cap stop from `Executor` methods in `agentflow/lanes.py` into plain functions in a new module `agentflow/cap_rules.py`, with no behaviour change.

**Architecture:** A pure move. `cap_rules.py` decides (values and text) and returns; `Executor` keeps every method that emits an event, changes the `StepRun` or raises the stop, and calls the rules through the module (`cap_rules.call_caps(...)`). The new unit tests build a `StepRun` directly and never an `Executor`; the existing flow tests in `test_agent_step.py` prove that behaviour did not change.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, pytest via `uv`, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-issue-262.md` (§Design 1–5, §Contracts, Decisions D1–D9). Read §Design 1 and §Contracts before Task 1.

## Global Constraints

- Move code, text and comments word for word, apart from the edits §Design 1 names. No change to a cap's value, `WRAP_UP_PROMPT`, a stop's wording, or the order of events and stops.
- `cap_rules.py` is pure: no file, clock or `gh`, no event, no change to its arguments. It never imports `lanes` or a `*_lane` module.
- `_set_caps`, `_emit_capped`, `_capped`, `_cap_stop`, `_hold`, `_rollover`, `_result_partial` and the restart check in `run_agent_step` stay in `lanes.py`, with the same signatures. So does `WAVE_TIMEOUT_MARGIN_MIN`.
- No alias of an old name. Moving code that §Design 1 does not name needs a human: stop and ask.
- No new `# noqa`, `# type: ignore` or `# pragma: no cover`. `agentflow/tests/fixtures/explain/*.txt` and `agentflow/tests/fixtures/invariants/baseline.json` stay byte-identical.
- `lanes.py` gets shorter (no fixed number, D4); `hitl.py` does not grow.
- Never run the full suite locally. Never commit: the runner does.
- Line numbers below are those of `a73bfd19`. Read the current ones before editing.

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/cap_rules.py` (new) | Decides a step's per-call caps, its one wrap-up turn and a cap stop's text | six constants and four functions (Task 1, Produces) | `lanes.py`, `test_cap_rules.py`, `test_agent_step.py` |
| `agentflow/tests/test_cap_rules.py` (new) | Tests the rules without an `Executor` | — | — |
| `agentflow/lanes.py` | Emits `session_capped`, counts wrap-ups, raises the stop | unchanged method signatures | as today |
| `agentflow/hitl.py` | One comment names the constant's new home | unchanged | as today |

Imports run one way: `cap_rules` → `config`, `hitl`, `step_state`; `lanes` → `cap_rules`.

## Review Focus

Inputs a slip in the move would break and no existing flow test pins. Each has a test in Task 1.

1. A step with a turn cap of `0` ("no `--max-turns`"): `cap_value` returns `0` and does not fall back to the agent's `max_turns`; only `None` does.
2. A step with a spend cap below $2.50, of `0`, or of `None`: the wrap-up turn gets the smaller cap, or no spend cap.
3. A `contract` with braces (the result contract is JSON): it is appended after formatting, so it is neither formatted nor stripped.
4. An empty `how`, or a result with an empty summary: the sentence says `no result` or `no summary`, never an empty reason; `how` wins over the result.
5. `signals.todo` that is a string, or a list of blanks and non-strings: `extra` is `""`, with no empty heading.

---

### Task 1: Move the cap rules into `cap_rules.py`

**Depends on:** none

**Files:**
- Create: `agentflow/cap_rules.py`
- Create: `agentflow/tests/test_cap_rules.py`
- Modify: `agentflow/lanes.py:36`, `:114-125`, `:801-802`, `:1060`, `:1135-1141`, `:1636-1698`
- Modify: `agentflow/hitl.py:66` (comment only)
- Test: `agentflow/tests/test_agent_step.py:20`, `:2993`, `:2997`

**Interfaces:**
- Consumes: `step_state.StepRun`, `step_state.Turn(prompt, resume, wrap_up=None)`, `hitl.StepResult`, `hitl.clean_fact(text: str) -> str`, `config.Config`.
- Produces, in `agentflow/cap_rules.py`:
  - `WRAP_UP_TURNS`, `WRAP_UP_BUDGET_USD`, `WRAP_UP_PROMPT`, `CAP_KINDS`, `CAP_WORDS`, `TODO_SHOWN`
  - `call_caps(sr: StepRun, wrap_up: bool) -> tuple[int | None, float | None]`
  - `cap_value(cfg: Config, sr: StepRun, cap: str, wrapped: bool) -> int | float | None`
  - `wrap_up_turn(sr: StepRun, cap: str, contract: str) -> Turn`
  - `stop_text(cfg: Config, sr: StepRun, cap: str, result: StepResult | None, wrapped: bool, how: str | None = None) -> tuple[str, str]`

- [x] **Step 1: Write the failing tests in `agentflow/tests/test_cap_rules.py`**

`cfg` is the `conftest.py` fixture (the `python` pack, whose `claude` agent has `max_turns: 80`).

```python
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
```

- [x] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_cap_rules.py --import-mode=prepend -q`
Expected: a collection error, `cannot import name 'cap_rules' from 'agentflow'`.

- [x] **Step 3: Create `agentflow/cap_rules.py`**

- Module docstring: what it decides (a step's per-call caps, its one wrap-up turn, a cap stop's text) and that it is pure (no file, clock or `gh`, no event, no change to its arguments). Then `from __future__ import annotations` and the imports of §Design 1, at the top of the file.
- The six constants from `lanes.py:114-125`, word for word with their comments, including the three-line comment above them. Leave out `WAVE_TIMEOUT_MARGIN_MIN`.
- The four functions with the signatures above, bodies and docstrings from `_call_caps`, `_cap_value`, `_wrap_up_turn` and `_cap_stop`, with only these edits: `self.cfg` → `cfg`; calls between them drop `self._`; `wrap_up_turn` ends with `contract` where `self._result_partial(sr)` was; `stop_text` ends with `return summary, extra` where `_cap_stop` called `self._stop`.
- `stop_text`'s docstring says it returns `(summary, extra)`, and keeps the parts of `_cap_stop`'s about `clean_fact` and `how`. Keep the review test on `sr.step.role`, not `sr.role`.

- [x] **Step 4: Run the new tests to see them pass**

Run: the Step 2 command.
Expected: all pass.

- [x] **Step 5: Switch `lanes.py` over**

- Add `cap_rules` to the `from agentflow import (...)` at `:36`.
- Delete the six constants and their comments (`:114-125`), keeping `WAVE_TIMEOUT_MARGIN_MIN`. Delete `_call_caps` (with its `@staticmethod`), `_wrap_up_turn` and `_cap_value`.
- Restart check (`:801-802`): `cap_rules.CAP_KINDS`, and `turn = cap_rules.wrap_up_turn(sr, str(last["cap"]), self._result_partial(sr))`.
- `_agent_call` (`:1060`): `cap_rules.call_caps(sr, bool(turn.wrap_up))`.
- `_emit_capped`: `limit=cap_rules.cap_value(self.cfg, sr, cap, bool(turn.wrap_up))`.
- `_capped`: `return cap_rules.wrap_up_turn(sr, cap, self._result_partial(sr))`, still after the event.
- `_cap_stop` becomes exactly:

```python
    def _cap_stop(self, sr: StepRun, cap: str, result: StepResult | None, wrapped: bool, how: str | None = None) -> None:
        """Stop as `turn_cap` or `budget_cap`, with the text `cap_rules.stop_text` builds."""
        summary, extra = cap_rules.stop_text(self.cfg, sr, cap, result, wrapped, how)
        self._stop(sr, cap_rules.CAP_KINDS[cap], summary, extra=extra)
```

In `hitl.py:66`, the comment's `lanes.CAP_KINDS` becomes `cap_rules.CAP_KINDS`.

- [x] **Step 6: Point the one existing test at the new home**

In `test_agent_step.py`, add `cap_rules` to the import at `:20`, and change the three `lanes.TODO_SHOWN` reads in `test_a_long_todo_list_is_cut` to `cap_rules.TODO_SHOWN`. Change no other existing test.

- [x] **Step 7: Run both test files**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_cap_rules.py agentflow/tests/test_agent_step.py --import-mode=prepend -q`
Expected: all pass. A failing flow test means the move changed behaviour: fix the move, not the test.

- [x] **Step 8: Check the move is complete and verbatim**

- Grep `agentflow/` (`*.py`) for `(self\.|def )_(call_caps|cap_value|wrap_up_turn)\b|lanes\.(TODO_SHOWN|CAP_KINDS|CAP_WORDS|WRAP_UP_)`. Expected: no match.
- Grep `agentflow/lanes.py` for `^(WRAP_UP_|CAP_KINDS|CAP_WORDS|TODO_SHOWN)`. Expected: no match.
- Grep `agentflow/cap_rules.py` for `^(from|import) `. Expected: only `__future__`, `agentflow.config`, `agentflow.hitl` and `agentflow.step_state`.
- Run: `git diff agentflow/lanes.py agentflow/hitl.py`, and compare the deleted lines with `cap_rules.py`. Expected: they differ only by the edits of Step 3.
- Run: `git status --short agentflow/tests/fixtures`. Expected: empty.

- [x] **Step 9: Run the portability gate and lint**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: all pass.
Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

- [x] **Step 10: Leave the commit to the runner**

Suggested message: "Move lanes.py's cap decisions into cap_rules.py".

---

### Task 2: Docs, changelog and version bump

**Depends on:** Task 1

**Files:**
- Modify: `pyproject.toml:7`, `agentflow/pack.py:27` (the version string only)
- Modify: `CHANGELOG.md:8`
- Modify: `docs/large-files.md:3`, `:7-8`
- Modify: `ARCHITECTURES.md:280` (insert a row after it)
- Test: `agentflow/tests/test_packaging.py` (unchanged; it checks the versions and the changelog entry)

**Interfaces:**
- Consumes: `agentflow/cap_rules.py` and the shorter `agentflow/lanes.py` from Task 1.
- Produces: nothing code uses.

`pack.py` is on the pack's security overlay path. The check here is that its diff is the one version line.

- [x] **Step 1: Bump the version first, so `test_packaging.py` fails**

`"3.97"` → `"3.98"` in `pyproject.toml` (`[project] version`) and `agentflow/pack.py` (`ENGINE_VERSION`); if `origin/main` already has `3.98` or later, the next minor past it. Leave `version:` in `.agentflow/config.yaml` alone.

- [x] **Step 2: Run the packaging test to see it fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q`
Expected: FAIL, because the changelog has no `## [3.98]` entry.

- [x] **Step 3: Write the changelog**

Rename `## [Unreleased]` to `## [3.98] - 2026-12-22` (the date it is built) and add a fresh, empty `## [Unreleased]` above it. The new entry holds:

```markdown
### Changed

- `lanes.py`'s cap decisions moved into `cap_rules.py` (no behaviour change).
```

- [x] **Step 4: Run the packaging test to see it pass**

Run: the Step 2 command.
Expected: PASS.

- [x] **Step 5: Update `docs/large-files.md` and `ARCHITECTURES.md`**

Run: `wc -l agentflow/lanes.py agentflow/cap_rules.py`

- `docs/large-files.md`: set the `lanes.py` row (now `2227`) to the real count. The table is "largest first" and `backlog.py` has 2289 lines, so swap the two rows and their numbers: `backlog.py` is 1, `lanes.py` is 2. Append to the paragraph at `:3`: "`lanes.py` recounted again on 2026-12-22, after issue 262 moved the cap decisions into `cap_rules.py` (<count> lines)."
- `ARCHITECTURES.md` §5, directly after the `step_state.py` row:

```markdown
| | `cap_rules.py` | Pure: a step's per-call turn and spend caps, its one wrap-up turn, and the text of a `turn_cap` or `budget_cap` stop. `lanes.py` emits the events and raises the stop. |
```

- [x] **Step 6: Run the gates and lint**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_packaging.py --import-mode=prepend -q`
Expected: all pass.
Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`
Run: `git diff agentflow/pack.py`
Expected: only the `ENGINE_VERSION` line changes.
Run: `git status --short docs/feature-map.md docs/agentflow-playbook.md agentflow/pack_fix.py agentflow/tests/fixtures`
Expected: empty.

- [x] **Step 7: Leave the commit to the runner**

Suggested message: "Record the cap_rules move in the docs and bump the version to 3.98".
