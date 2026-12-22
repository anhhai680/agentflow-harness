# Spec: `lanes.py` moves the cap decisions into the pure rule module `cap_rules.py` — V1

Status: proposed

**Depends on:** issue-256

Module `issue-262`, from GitHub issue #262 (candidate 7 of 7 of an architecture review of `agentflow/lanes.py`,
issues #256–#262). It is a **pure move**: no behaviour, cap value, prompt text, stop text, event, command, flag or
config key changes. The human's answers to the four idea questions (q1–q4) are settled and recorded as D1–D4. D5–D9
are derived from the issue, the spec of #256 and the code at `8396f787`.

In short:

- Today the per-call turn and spend caps, the wrap-up turn and the text of a cap stop are decided by methods of
  `Executor` in `agentflow/lanes.py` (2,227 lines, the largest file in `docs/large-files.md`). They can only be tested
  by running a step.
- After this change the decisions and their constants live in a new module, `agentflow/cap_rules.py`, as plain
  functions. `Executor` keeps the methods that emit an event, change the `StepRun` or raise the stop, and they call
  the functions.
- `lanes.py` gets shorter (an estimate of about 60 lines, not a target: D4).

## Objective

**Who benefits:** contributors (and the agents of later runs) who change a cap or the wrap-up turn. The rules sit in
one small module beside the behaviour, as CLAUDE.md's convention asks ("a pure rule module beside it"), and can be
tested without an `Executor`.

**What "done" means:** every name in §Design 1 is defined once, in `cap_rules.py`; `lanes.py` defines none of them;
the cap tests in `test_agent_step.py` pass with only the `TODO_SHOWN` reads changed; new unit tests cover the rules;
the golden `explain` files and the invariants baseline are byte-identical.

## Assumptions

1. The issue's line numbers were taken before #256 merged. This spec uses those at `8396f787`; the build reads them
   again, because another issue of the series may merge first.
2. No pack, prompt or skill names any of the moved names: a pack is config only (CLAUDE.md, "What this repository
   is"). In the repository, only `lanes.py`, one comment in `hitl.py` and one test in `test_agent_step.py` do.

## Design

### 1. The new module: `agentflow/cap_rules.py`

A short module docstring that says what it decides (a step's per-call caps, its one wrap-up turn and a cap stop's
text) and that it is pure: no file, clock or `gh`, no event, and no change to its arguments.

**Constants**, moved word for word with their comments: `WRAP_UP_TURNS`, `WRAP_UP_BUDGET_USD`, `WRAP_UP_PROMPT`,
`CAP_KINDS`, `CAP_WORDS`, `TODO_SHOWN` (`lanes.py:114-125`, with the three-line comment above them).
`WAVE_TIMEOUT_MARGIN_MIN` (`:119`), which sits between them, stays in `lanes.py`.

**Functions:**

| Today in `lanes.py` | In `cap_rules.py` |
|---|---|
| `Executor._call_caps` (`:1136`, a static method) | `call_caps(sr: StepRun, wrap_up: bool) -> tuple[int \| None, float \| None]` |
| `Executor._cap_value` (`:1641`) | `cap_value(cfg: Config, sr: StepRun, cap: str, wrapped: bool) -> int \| float \| None` |
| `Executor._wrap_up_turn` (`:1636`) | `wrap_up_turn(sr: StepRun, cap: str, contract: str) -> Turn` |
| the text part of `Executor._cap_stop` (`:1671-1697`) | `stop_text(cfg: Config, sr: StepRun, cap: str, result: StepResult \| None, wrapped: bool, how: str \| None = None) -> tuple[str, str]` |

The bodies are today's, with only these edits:

- `self.cfg` becomes the `cfg` argument, and calls between the functions drop `self.`.
- `wrap_up_turn` takes the text the turn ends with as `contract`, because `Executor._result_partial` reads a prompt
  template and stays on `Executor` (D5).
- `stop_text` returns `(summary, extra)` where `_cap_stop` goes on to raise. `extra` is `""` when there is nothing left
  to list. The part of `_cap_stop`'s docstring about `clean_fact` and `how` moves with the code it describes.

**Imports** (top of the file only): `agentflow.config.Config`, `agentflow.hitl.StepResult`,
`agentflow.hitl.clean_fact`, `agentflow.step_state.StepRun`, `agentflow.step_state.Turn`. The module never imports
`lanes` or a `*_lane` module. `lanes.py` already imports all three at the top of the file and none of them imports
`lanes` at module level, so there is no cycle. `doubt.py` already imports `clean_fact` the same way.

### 2. `agentflow/lanes.py`

- Delete the moved constants and `_call_caps`, `_cap_value` and `_wrap_up_turn`. Import the module
  (`from agentflow import …, cap_rules, …`) and call everything through it (`cap_rules.call_caps(...)`), as
  `step_state`'s functions are called (D6).
- These stay on `Executor` with their names and signatures: `_set_caps` (unchanged; `cross_review_lane.py:63` calls it
  too), `_emit_capped`, `_capped` and `_cap_stop`. `_cap_stop` becomes:

  ```python
  def _cap_stop(self, sr: StepRun, cap: str, result: StepResult | None, wrapped: bool, how: str | None = None) -> None:
      """Stop as `turn_cap` or `budget_cap`, with the text `cap_rules.stop_text` builds."""
      summary, extra = cap_rules.stop_text(self.cfg, sr, cap, result, wrapped, how)
      self._stop(sr, cap_rules.CAP_KINDS[cap], summary, extra=extra)
  ```

- Four other places change, on the moved name only:
  - the restart check in `run_agent_step` (`:801-802`): `cap_rules.CAP_KINDS`, and
    `cap_rules.wrap_up_turn(sr, str(last["cap"]), self._result_partial(sr))`. The check itself stays there (D3);
  - `_agent_call` (`:1060`): `cap_rules.call_caps(sr, bool(turn.wrap_up))`;
  - `_emit_capped` (`:1654`): `cap_rules.cap_value(self.cfg, sr, cap, bool(turn.wrap_up))`;
  - `_capped` (`:1665`): `cap_rules.wrap_up_turn(sr, cap, self._result_partial(sr))`, still after the event is emitted.
- `_loop` and `_replace_brief` do not change: they call only methods that stay.
- `clean_fact`, `StepResult`, `resolve_turn_cap` and `session_budget` are still used in `lanes.py`, so their imports
  stay.

### 3. `agentflow/hitl.py`

The comment on `CAP_STOPS` (`:66`) names `lanes.CAP_KINDS`; it becomes `cap_rules.CAP_KINDS`. Nothing else changes, and
the file (1,368 lines, over the limit) does not grow.

### 4. Tests

- `agentflow/tests/test_agent_step.py:2993` and `:2997` (`test_a_long_todo_list_is_cut`): `lanes.TODO_SHOWN` →
  `cap_rules.TODO_SHOWN`, with `cap_rules` added to the import at `:20`. No other existing test changes.
- New `agentflow/tests/test_cap_rules.py`, which builds no `Executor` and runs no step. It builds a `StepRun` directly
  and covers:
  - `call_caps`: the step's own caps on a normal call; on a wrap-up turn, 3 turns and the smaller of $2.50 and the
    step's spend cap; no spend cap on a wrap-up turn when the step has none;
  - `cap_value`: the turns or the USD in force, for a normal call and a wrap-up turn; the agent's `max_turns` when the
    step has no turn cap; `None` when the config does not name the agent;
  - `wrap_up_turn`: the prompt says `turn` or `spend`, ends with `contract`, resumes the step's session and records the
    cap in `wrap_up`;
  - `stop_text`: the review sentence, the wrap-up sentence with its reason (from `how`, from the result's summary,
    `no summary`, `no result`), the "after its wrap-up turn was used" sentence, and the unknown limit; the "Left to do"
    list cleaned, cut at `TODO_SHOWN` with `(<k> more)`, skipping items that are not strings, and `""` when `todo` is
    missing, is not a list or has nothing left after cleaning.

### 5. Docs, version and changelog

- `docs/large-files.md`: the `lanes.py` row shows the new `wc -l` count, and the header sentence records the recount
  after issue 262, in the style of the entry for issue 256. The row stays (the file is still over 1,000 lines).
- `ARCHITECTURES.md` §5 module map: a row under **Agent step**, directly after `step_state.py`: `cap_rules.py` — "Pure:
  a step's per-call turn and spend caps, its one wrap-up turn, and the text of a `turn_cap` or `budget_cap` stop.
  `lanes.py` emits the events and raises the stop."
- `CHANGELOG.md`: one `Changed` line: "`lanes.py`'s cap decisions moved into `cap_rules.py` (no behaviour change)."
  Then the version bump per CLAUDE.md: `3.97` → `3.98` in `pyproject.toml` and `pack.ENGINE_VERSION`, or past `main` if
  it moved on.
- Unchanged: `docs/feature-map.md` (nothing an operator sees changes), playbook §14 (no config key) and `pack_fix.py`
  (no text in `agentflow/prompts/` changes).

## Contracts

### Contracts this module provides

- **`agentflow.cap_rules`**: the six constants and four functions of §Design 1. The constants keep today's values:
  `WRAP_UP_TURNS = 3`, `WRAP_UP_BUDGET_USD = 2.5`, `TODO_SHOWN = 20`,
  `CAP_KINDS = {"turns": "turn_cap", "budget": "budget_cap"}`, `CAP_WORDS = {"turns": "turn", "budget": "spend"}`, and
  `WRAP_UP_PROMPT` with its `{cap}` slot.
- `cap` is always a key of `CAP_KINDS`. The callers guarantee it, as today, and the functions do not check it.
- The functions return new values and change none of their arguments. Exactly:
  - `call_caps(sr, wrap_up)` returns `(turns, usd)`. With `wrap_up` false it is `(sr.max_turns, sr.budget_usd)` as they
    are: turns `0` means "no `--max-turns`" and `None` means "none configured". With `wrap_up` true it is
    `WRAP_UP_TURNS` and `min(WRAP_UP_BUDGET_USD, sr.budget_usd)`, or `None` for the USD when `sr.budget_usd` is `None`
    or `0`.
  - `cap_value(cfg, sr, cap, wrapped)` returns the turns (`int`) for `"turns"` and the USD (`float`) for `"budget"`, from
    `call_caps(sr, wrapped)`. Only turns of `None` (not `0`) fall back to `cfg.agents[sr.agent_name].max_turns`, and
    only when `cfg.agents` has that agent. `None` means the runner set no such cap.
  - `wrap_up_turn(sr, cap, contract)` returns
    `Turn(f"{WRAP_UP_PROMPT.format(cap=CAP_WORDS[cap])}\n\n{contract}", sr.session, wrap_up=cap)`. `contract` is used as
    given, with nothing stripped or added. Counting the turn (`sr.wrap_ups`) and emitting `session_capped` stay with the
    caller.
  - `stop_text(cfg, sr, cap, result, wrapped, how=None)` returns `(summary, extra)`, the two texts `_stop` takes.
    `summary` is one non-empty line. A review step's sentence comes first, whatever `wrapped` is; `how` and
    `result.summary` are read only for a wrap-up turn of another role, and `how` wins over `result`. `extra` is `""`, or
    `### Left to do`, a blank line and the list, with no newline at the end; it depends on `result` only. All agent text
    in either goes through `clean_fact`.
- `wrap_up` and `wrapped` both say that the call in question is itself a wrap-up turn (it may have ended without
  hitting its own cap). They keep today's two names. They are not `session_capped`'s `wrap_up` field, which says that a wrap-up turn follows.
- Unchanged for readers outside the module: the `session_capped` event (`key`, `cap`, `session_id`, `limit`, `wrap_up`),
  the stop kinds `turn_cap` and `budget_cap`, and the inbox text. There is no route, message or stored model.

### Contracts this module needs

- From `issue-256`: `step_state.StepRun` and `step_state.Turn`.
- `hitl.clean_fact(text: str) -> str`, `hitl.StepResult` (only `summary: str` and `signals: dict` are read) and
  `config.Config` (only `agents[<name>].max_turns` is read), unchanged.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_cap_rules.py agentflow/tests/test_agent_step.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
wc -l agentflow/lanes.py agentflow/cap_rules.py
```

## Project structure

- New: `agentflow/cap_rules.py`, `agentflow/tests/test_cap_rules.py`.
- Edited: `agentflow/lanes.py`, `agentflow/hitl.py` (one comment), `agentflow/tests/test_agent_step.py`,
  `docs/large-files.md`, `ARCHITECTURES.md`, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` (version only).

## Testing strategy

- The existing cap tests in `test_agent_step.py` ("per-call caps and the wrap-up turn") are the check that behaviour
  did not change: they run whole steps and read the calls, the events and the inbox.
- `test_cap_rules.py` tests the rules directly.
- Locally: those two files, the `portability` gate and `test_packaging.py`. The full suite runs in CI only.

## Boundaries

- **Always:** move code and text word for word apart from the edits in §Design 1; keep the order of events and stops;
  read the current line numbers before editing.
- **Ask first:** moving any code that §Design 1 does not name.
- **Never:** change a cap's value, `WRAP_UP_PROMPT` or a stop's wording; move `_cap_stop`, `_hold` or `_rollover`;
  import `lanes` from `cap_rules.py`; keep an alias of an old name; add a `# noqa`, `# type: ignore` or
  `# pragma: no cover`; edit the `explain` goldens or the invariants baseline.

## Success criteria

- [ ] `agentflow/cap_rules.py` defines the six constants and four functions of §Design 1, imports neither `lanes` nor a
      `*_lane` module, and is under 1,000 lines.
- [ ] `agentflow/lanes.py` defines none of them, has no alias of an old name, and is shorter than before.
- [ ] `_set_caps`, `_emit_capped`, `_capped` and `_cap_stop` are still on `Executor` with the same signatures.
- [ ] `test_cap_rules.py` passes and builds no `Executor`; in the existing tests, only the `TODO_SHOWN` reads and their
      import change.
- [ ] `test_agent_step.py`, `test_invariants.py`, `test_portability.py` and `test_packaging.py` pass;
      `agentflow/tests/fixtures/explain/*.txt` and `agentflow/tests/fixtures/invariants/baseline.json` are unchanged.
- [ ] `docs/large-files.md` shows the real `lanes.py` count; `ARCHITECTURES.md` §5 names `cap_rules.py`;
      `docs/feature-map.md` is unchanged.
- [ ] The version is bumped in `pyproject.toml` and `pack.ENGINE_VERSION`, with a `CHANGELOG.md` entry.
- [ ] `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Out of scope (deferred)

- The restart check in `run_agent_step` that counts used wrap-up turns (D3).
- `resolve_turn_cap` and `session_budget`, which are already plain functions in `config.py`.
- The other moves of the series: #257 (prompt and brief builders), #258 (`StepPrompts`), #259 (`StepBrief`), #260
  (`StepGates`), #261 (`StepOutput`).
- Bringing `lanes.py` under 1,000 lines: this move alone cannot (D4).

## Decisions

- **D1 (q1, answer A).** The move goes ahead now, before #257–#261. Its only blocker, #256, is merged and the file is
  far over the limit. This settles the issue's "the last issue to take". Whichever open issue merges later takes in
  `main` and bumps the version again.
- **D2 (q2, answer A).** The text of a cap stop moves, word for word, as `stop_text`. `_cap_stop` keeps its name, its
  signature and the raise, so it has not moved in the sense of the issue's "Out of scope".
- **D3 (q3, answer A).** The restart check stays in `run_agent_step`. Only the names it uses change.
- **D4 (q4, answer A).** The issue's "about 125 fewer lines" is replaced: no fixed number. The move is done when the
  agreed code is out of `lanes.py`, the file is shorter and `docs/large-files.md` shows the real count.
- **D5 (derived).** `wrap_up_turn` takes the result reminder as an argument. `_result_partial` reads a prompt template,
  so calling it from the rule module would break "reads no file".
- **D6 (derived from #256, D1 and D3).** The functions drop the leading underscore and are called through the module.
  The old names get no alias.
- **D7 (derived).** `_set_caps` changes the `StepRun`, `_emit_capped` writes an event and `_capped` does both, so they
  are not pure and stay on `Executor`.
- **D8 (derived).** `cap_value` and `stop_text` take the whole `Config` first, as `config.resolve_turn_cap` and
  `config.session_budget` do.
- **D9 (derived).** `stop_text` works out the cap's value itself through `cap_value`, so `_cap_stop` passes on what it
  was given and decides nothing.

## Open Questions

None. The four idea questions are answered (D1–D4), and the rest is settled by the issue or derived above.

**Resolved (2026-12-22, API review)**

1. Checked: the module has no routes, messages or stored models, only the Python interface of `agentflow.cap_rules`. Its
   signatures and constant values match the code in `lanes.py`; no other spec lists `issue-262` as a dependency; its
   imports (`config`, `hitl`, `step_state`) load without `lanes` or a `*_lane` module; and no module or test reaches a
   moved name by string. The only change was to spell out the provided contract (return values, `0` against `None`, which
   text wins in `stop_text`) and the fields it reads. No decision changed and no question was needed.

## Next step

A human approves this spec (edit `Status: proposed` to `approved`), then `writing-plans` writes
`docs/plans/YYYY-MM-DD-issue-262.md`.
