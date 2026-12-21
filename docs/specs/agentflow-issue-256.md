# Spec: `lanes.py` moves the step's shared state types and event readers into `step_state.py` — V1

Status: proposed

**Depends on:** none

Module `issue-256`, from GitHub issue #256 (candidate 2 of 7 of an architecture review of `agentflow/lanes.py`,
issues #256–#262). It is a **pure move**: no behaviour, command, flag, config key, event or prompt changes. The
human's answers to the three idea questions (q1–q3) are settled and recorded as D1–D3. D4–D7 are derived from the
code at `4e2a4035` and decide nothing new.

In short:

- Today the state every step mixin works on (`_Turn`, `_Called`, `_StepRun`) and six plain readers of the event
  log or a path (`_mtime`, `_count`, `_answers`, `_approved`, `_after_approval`, `_violation_text`) are private names
  in `agentflow/lanes.py` (2,365 lines, the largest file, listed in `docs/large-files.md`). `cross_review_lane.py`,
  `sizing_lane.py` and `proof_lane.py` import the types from `lanes` under `TYPE_CHECKING`, and
  `cross_review_lane.py` imports `_Turn` inside a method at run time, because `lanes` imports those modules for
  `Executor`'s bases.
- After this change they live in a new module, `agentflow/step_state.py`, under public names. `lanes.py` and the
  three sibling lanes import it at the top of the file. No `TYPE_CHECKING` or in-method import from `lanes` remains
  for these names.
- `lanes.py` is about 140 lines shorter. Wave 2 of the series (#258–#262) builds on the new module.

## Objective

**Who benefits:** contributors (and the agents of later runs) who change a step mixin. The types every mixin works
on get a small module of their own that any mixin can import without a cycle, and `lanes.py` moves towards the
1,000-line limit in CLAUDE.md ("Code Structure & Size Limits").

**What "done" means:** every name below is defined once, in `step_state.py`; every caller in the repository uses the
new name; the full suite, `test_invariants.py` and `test_portability.py` pass with no test changed beyond the two
reads named in §Design 4; the golden `explain` files and the invariants baseline are byte-identical.

## Assumptions

1. The issue's line numbers were taken at an earlier commit; this spec uses those at `4e2a4035` (types `:580-651`,
   readers `:659-724`). The build re-reads them, since #257 may merge first and shift them.
2. `from __future__ import annotations` is in force in every touched module (it is today), so the annotations of
   the dataclasses are not evaluated at import time.
3. No pack, prompt or skill names any of the moved names: a pack is config only (CLAUDE.md, "What this repository
   is"), so the old private names have no caller outside the engine and its tests.

## Design

### 1. The new module: `agentflow/step_state.py`

A module docstring of one or two lines ("The state one agent step works on, and the pure readers of its event log"),
then, moved **verbatim** (bodies, docstrings and comments unchanged, only the names), in this order:

| Old name in `lanes.py` | New name in `step_state.py` | Kind |
|---|---|---|
| `Mode` (`:82`) | `Mode` | type alias `Literal["first", "refine"]` (D4) |
| `_Turn` (`:584`) | `Turn` | dataclass |
| `_Called` (`:593`) | `Called` | dataclass |
| `_StepRun` (`:601`) | `StepRun` | dataclass |
| `REOPENING` (`:681`) | `REOPENING` | constant (D2) |
| `DENIED_SHOWN` (`:682`) | `DENIED_SHOWN` | constant (D2) |
| `READ_ONLY_EDITS_SHOWN` (`:686`) | `READ_ONLY_EDITS_SHOWN` | constant, still `= DENIED_SHOWN` (D2) |
| `_mtime` (`:659`) | `mtime` | `(path: Path) -> float \| None` |
| `_count` (`:666`) | `count` | `(events: list[dict], etype: str, key: str) -> int` |
| `_answers` (`:670`) | `answers` | `(events: list[dict], key: str) -> dict[str, str]` |
| `_approved` (`:689`) | `approved` | `(events: list[dict], key: str) -> dict \| None` |
| `_after_approval` (`:701`) | `after_approval` | `(events: list[dict], key: str) -> list[dict]` |
| `_violation_text` (`:709`) | `violation_text` | `(violations: list[Violation]) -> str` |

Signatures and return values are unchanged. Docstrings that name an old private name of a moved item are updated to
the new name (for example `_violation_text`'s mention of `READ_ONLY_EDITS_SHOWN` stays; a mention of `_StepRun`
becomes `StepRun`). References in moved comments to methods that stay on `Executor` (`_ensure_brief`,
`_decide_read_only`, `_guard_read_only`, `_prompt`, `_load_pin`, `build_brief`) stay as written.

**Imports** (top of the file only): `dataclasses`, `json`, `dataclass`, `Path`, `Literal`, and from the engine
`agents.Agent`, `agents.AgentOutcome`, `config.Phase`, `config.Step`, `context_pack.Pack`, `gates.GateResult`,
`guards.Violation`. None of those modules imports `lanes`, `step_state` or a sibling lane, so there is no cycle
(D5). `step_state` imports nothing else: it reads no file except through `mtime`'s `stat`, no clock and no `gh`,
which fits CLAUDE.md's "pure rule module" convention.

The module is about 150 lines, far under 1,000.

### 2. `agentflow/lanes.py`

- Delete the moved definitions and the `# executor state` section banner (`:580`). What stays between `_same_flags`
  and `# executor` is `_seconds` (`:654`, out of scope, #260) and the four constants `DENIED_TEXT_MAX`,
  `READ_ONLY_DENIED`, `READ_ONLY_REVERT` (D6). `Mode = Literal[...]` at `:82` goes (D4).
- Add to the import block: `from agentflow import step_state` and
  `from agentflow.step_state import DENIED_SHOWN, Called, Mode, StepRun, Turn` (D1). `Literal` stays imported only
  if `lanes.py` still uses it elsewhere; `dataclasses`, `dataclass` and `json` likewise (ruff F401 decides).
- Every use is renamed, nothing else changes on those lines:
  - the types: `_Turn` → `Turn`, `_Called` → `Called`, `_StepRun` → `StepRun` (annotations and constructors);
  - the readers are called through the module (D1): `_approved(` → `step_state.approved(` (`:859`, `:869`, `:928`),
    `_answers(` → `step_state.answers(` (`:869`), `_after_approval(` → `step_state.after_approval(` (`:930`,
    `:2275`), `_count(` → `step_state.count(` (`:931`, `:932`), `_mtime(` → `step_state.mtime(` (`:965`, `:1673`),
    `_violation_text(` → `step_state.violation_text(` (`:1897`);
  - `DENIED_SHOWN` at `:2282` is the imported name.
- The module docstring is unchanged.

### 3. The sibling lanes

- `cross_review_lane.py`: the `TYPE_CHECKING` line `from agentflow.lanes import _Called, _StepRun, _Turn` (`:16`)
  and the in-method `from agentflow.lanes import _Turn` (`:56`) go; a top-level
  `from agentflow.step_state import Called, StepRun, Turn` replaces them, and every use is renamed. The rest of its
  `TYPE_CHECKING` block (`Phase`, `Step`, `StepResult`) stays.
- `sizing_lane.py`: the `TYPE_CHECKING` line `from agentflow.lanes import _StepRun` (`:53`) goes; a top-level
  `from agentflow.step_state import StepRun` replaces it, and the two annotations are renamed. The comment on
  `:50` ("`lanes` imports this module for `Executor`'s bases") stays if the block still holds `Path`.
- `proof_lane.py`: the same for `:30`, its annotations, and the docstring at `:40` (`` `_StepRun`'s `` →
  `` `StepRun`'s ``).
- `bug_eval.py:81`: the docstring's `` `lanes._StepRun` `` → `` `step_state.StepRun` ``.

A top-level import is safe: `step_state` imports none of the lane modules (D5).

### 4. Tests

Only the two tests that read moved names change, and only on those lines (D3):

- `agentflow/tests/test_sizing_lane.py:96`: `from agentflow.lanes import _StepRun` →
  `from agentflow.step_state import StepRun`, and the constructor at `:105` uses `StepRun`.
- `agentflow/tests/test_agent_step.py:2625`: `lanes.READ_ONLY_EDITS_SHOWN` → `step_state.READ_ONLY_EDITS_SHOWN`
  (plus the import of `step_state` in that test or file). The comment on `:2626` keeps its text.

No new test is needed: the move is checked by the existing suite. `test_invariants.py` requires every engine module to
be reached from `flow.py`; `step_state` is, through `lanes`.

### 5. Docs, version and changelog

- `docs/large-files.md`: the `lanes.py` row shows the new `wc -l` count, and the header sentence records the recount
  ("after issue 256 moved the step's state types and event readers into `step_state.py`"), in the style of the
  existing `flow.py` entries. The row stays (the file is still over 1,000 lines).
- `ARCHITECTURES.md` §5 module map: a row under **Agent step**, directly after `lanes.py`:
  `step_state.py` — "The state one agent step works on (`StepRun`, `Turn`, `Called`) and the pure readers of its event
  log (`answers`, `approved`, `after_approval`, `count`), shared by `lanes.py` and its mixins." The mermaid diagram is
  not changed (it shows `lanes.py` only).
- `CHANGELOG.md`: one `Changed` line under `## [Unreleased]`: "`lanes.py`'s step state types and event readers moved
  into `step_state.py` (no behaviour change)." Then the version bump per CLAUDE.md: `3.96` → `3.97` in
  `pyproject.toml` and `pack.ENGINE_VERSION` (or past `main` if it moved on), `## [Unreleased]` renamed to
  `## [3.97] - <date>` with a fresh empty `## [Unreleased]` above it.
- `docs/feature-map.md`: unchanged (no operator-facing change). Playbook §14: unchanged (no config key).
- No engine prompt changes, so no `pack_fix.py` `Retired` entry.

## Contracts

### Contracts this module provides

- **`agentflow.step_state`** (stdlib + engine imports listed in §Design 1; never imports `lanes` or a `*_lane`
  module): `Mode`, `Turn`, `Called`, `StepRun`, `REOPENING`, `DENIED_SHOWN`, `READ_ONLY_EDITS_SHOWN`, `mtime`,
  `count`, `answers`, `approved`, `after_approval`, `violation_text`, with the fields, defaults, signatures and
  behaviour they have today in `lanes.py`. Wave 2 (#258–#262) imports from it. Exactly:
  - `Turn(prompt: str, resume: str | None, wrap_up: str | None = None)`;
    `Called(outcome: AgentOutcome | None, after: str, refused: list[Violation] = [] (default_factory), brief_error: str | None = None)`;
    `StepRun`: the fields at `lanes.py:604-651` (`4e2a4035`), same names, order, types and defaults, `mode: Mode`.
    All three stay plain mutable `@dataclass`es (not frozen, no `slots`), since the mixins assign their fields.
  - `Mode = Literal["first", "refine"]`; `REOPENING = ("hitl_approved", "step_reopened")`; `DENIED_SHOWN = 15`;
    `READ_ONLY_EDITS_SHOWN = DENIED_SHOWN`.
  - The six readers keep the signatures in §Design 1's table. They never raise on a missing optional key
    (`e.get("key")`) and read `e["type"]` as today. `answers` returns a fresh `dict`; `after_approval` returns a slice
    after the last `REOPENING` event, or the input list itself when there is none (callers must not mutate it).
  - The import path is `agentflow.step_state`. `lanes` also binds `Called`, `DENIED_SHOWN`, `Mode`, `StepRun` and
    `Turn` (its own imports, D1/D4), but that is not a re-export: no caller imports them from `lanes` (D3), and
    `build_prompt`'s `mode: Mode` annotation is unchanged.

### Contracts this module needs

- `agents.Agent`, `agents.AgentOutcome`, `config.Phase`, `config.Step`, `context_pack.Pack`, `gates.GateResult`,
  `guards.Violation`: unchanged, and importable without importing `lanes`.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_sizing_lane.py agentflow/tests/test_agent_step.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
wc -l agentflow/lanes.py agentflow/step_state.py
```

## Project structure

- New: `agentflow/step_state.py`.
- Edited: `agentflow/lanes.py`, `agentflow/cross_review_lane.py`, `agentflow/sizing_lane.py`,
  `agentflow/proof_lane.py`, `agentflow/bug_eval.py` (docstring), `agentflow/tests/test_sizing_lane.py`,
  `agentflow/tests/test_agent_step.py`, `docs/large-files.md`, `ARCHITECTURES.md`, `CHANGELOG.md`,
  `pyproject.toml`, `agentflow/pack.py` (version only).

## Testing strategy

- The existing suite is the check: no behaviour changes, so every test that passed passes unchanged, except the two
  reads in §Design 4.
- Locally: the two touched test files, the `portability` gate (`test_portability.py`, `test_invariants.py`) and
  `test_packaging.py` (version and changelog). The full suite runs in CI only.
- `git diff --stat` shows no change under `agentflow/tests/fixtures/` (the `explain/*.txt` goldens and
  `invariants/baseline.json`).
- A grep finds none of `_StepRun`, `_Turn`, `_Called`, `_mtime(`, `_answers(`, `_approved(`, `_after_approval(`,
  `_violation_text(` or `lanes.READ_ONLY_EDITS_SHOWN` left in `agentflow/` that refers to a moved name (other modules'
  own private `_count`/`_answers`/`_approved` helpers, e.g. in `activity.py`, `views.py`, `test_signals.py`, are
  unrelated and stay).

## Boundaries

- **Always:** move code verbatim apart from the names; keep every signature, default and return value; read the
  current line numbers before editing (#257 may have merged first).
- **Ask first:** any change to behaviour, an event, a prompt, or a name not in §Design 1's table.
- **Never:** move an `Executor` method, `_pin`, `_pin_ok`, `_same_flags` or `_seconds` (later issues); add a `# noqa`,
  `# type: ignore` or `# pragma: no cover`; edit the `explain` goldens or the invariants baseline; keep aliases for the
  old private names (D3); grow `lanes.py`.

## Success criteria

- [ ] `agentflow/step_state.py` defines every name in §Design 1's table, verbatim apart from the names, and is under
      1,000 lines.
- [ ] `agentflow/lanes.py` is about 140 lines shorter and defines none of them; no alias of an old name remains.
- [ ] `cross_review_lane.py`, `sizing_lane.py` and `proof_lane.py` import the types from `step_state` at the top of
      the file; no `TYPE_CHECKING` or in-method import of these names from `lanes` remains.
- [ ] Only `test_sizing_lane.py:96`/`:105` and `test_agent_step.py:2625` (and its import) change among the tests.
- [ ] `test_invariants.py`, `test_portability.py` and `test_packaging.py` pass; `agentflow/tests/fixtures/explain/*.txt`
      and `agentflow/tests/fixtures/invariants/baseline.json` are unchanged.
- [ ] `docs/large-files.md` shows the new `lanes.py` count; `ARCHITECTURES.md` §5 names `step_state.py`.
- [ ] The version is bumped in `pyproject.toml` and `pack.ENGINE_VERSION`, with a `CHANGELOG.md` entry.
- [ ] `uvx ruff@0.17.4 check .` prints `All checks passed!`; `docs/feature-map.md` is unchanged.

## Out of scope (deferred)

- Moving any `Executor` method: #258 (`StepPrompts`), #259 (`StepBrief`), #260 (`StepGates`), #261 (`StepOutput`),
  #262 (cap rules).
- `_pin`, `_pin_ok`, `_same_flags` (#259) and `_seconds` (#260).
- `DENIED_TEXT_MAX`, `READ_ONLY_DENIED`, `READ_ONLY_REVERT` (D6): they serve `Executor` methods that later issues move.
- The prompt and brief builders: #257 (wave 1, in parallel; merged one at a time).
- Any new, renamed or removed command, flag or config key.

## Decisions

- **D1 (q1, answer A).** Drop only the leading underscore. The three types (and `Mode`, `DENIED_SHOWN`) are imported
  by name; the reader functions are called through the module (`step_state.answers(...)`), so the generic names never
  shadow the `answers` and `approved` parameters of `Executor._continue_prompt` (`lanes.py:2157`) or any local.
- **D2 (q2, answer A).** `REOPENING`, `DENIED_SHOWN` and `READ_ONLY_EDITS_SHOWN` move into `step_state.py`, keeping
  `READ_ONLY_EDITS_SHOWN = DENIED_SHOWN` so the two stay linked. `lanes.py` imports `DENIED_SHOWN` for its one use
  (`:2282`), and `test_agent_step.py:2625` reads `step_state.READ_ONLY_EDITS_SHOWN`. No unused import and no `noqa`.
- **D3 (q3, answer A).** No aliases. Every caller in the repository switches to the new names; the old names were
  private and packs are config only.
- **D4 (derived).** `Mode` moves too: `StepRun.mode` is typed with it, `step_state` must not import `lanes`, and
  `Mode` is used only in `lanes.py`. `lanes.py` imports it back by name.
- **D5 (derived).** The imports of `step_state` (`agents`, `config`, `context_pack`, `gates`, `guards`) do not import
  `lanes` or any sibling lane at module level (checked at `4e2a4035`), so the siblings can import `step_state` at the
  top of the file.
- **D6 (derived).** `DENIED_TEXT_MAX`, `READ_ONLY_DENIED` and `READ_ONLY_REVERT` sit between the readers but are used
  only by `Executor` methods (`:1902`, `:2279`, `:2286`); they stay in `lanes.py`, as the issue's list does not name
  them.
- **D7 (derived).** The section banner `# executor state` goes with the types; the `# executor` banner stays.

## Open Questions

None. The three idea questions are answered (D1–D3), and the rest is settled by the issue or derived above.

**Resolved (2026-12-21, API review)**

1. Checked: the module has no routes, messages or wire models, only the Python interface of `agentflow.step_state`.
   Its names and signatures match the code at `lanes.py:580-724`; no other spec names `issue-256` in a "Contracts
   this module needs" section; `step_state`'s imports (`agents`, `config`, `context_pack`, `gates`, `guards`) do not
   import `lanes` at module level; and no module or test reaches a moved name by string (`setattr`/`getattr`), only
   the callers §Design 2–4 list. The only change was to spell out the provided contract (dataclass fields and
   defaults, constant values, reader behaviour, `lanes` binding the imported names without re-exporting them); no
   decision changed and no question was needed.

## Next step

A human approves this spec (edit `Status: proposed` to `approved`), then `writing-plans` writes
`docs/plans/YYYY-MM-DD-issue-256.md`.
