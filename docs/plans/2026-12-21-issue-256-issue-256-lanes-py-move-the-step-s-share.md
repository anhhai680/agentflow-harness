# Issue 256: move the step's shared state types and event readers into `step_state.py` — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move `lanes.py`'s step state types (`_Turn`, `_Called`, `_StepRun`, `Mode`), its six event/path readers and three constants into a new module `agentflow/step_state.py` under public names, with every caller switched over and no behaviour change.

**Architecture:** A pure move. `step_state.py` is a leaf module (stdlib plus `agents`, `config`, `context_pack`, `gates`, `guards`; never `lanes` or a `*_lane`), so `lanes.py` and its mixins import it at the top of the file instead of from `lanes` under `TYPE_CHECKING`. Types and `Mode`/`DENIED_SHOWN` are imported by name; the readers are called through the module (`step_state.answers(...)`) so they never shadow `Executor._continue_prompt`'s `answers`/`approved` parameters.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, pytest via `uv`, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-issue-256.md` (§Design 1–5, §Contracts, Decisions D1–D7). Read §Design 1's table before Task 1.

## Global Constraints

- Pure move: no behaviour, command, flag, config key, event or prompt changes. Bodies, docstrings and comments move verbatim; only names change (and a docstring's mention of a moved old name becomes the new name).
- No aliases for the old private names (D3); nothing imports the moved names from `lanes` (lanes binds them only for its own use).
- Never move an `Executor` method, `_pin`, `_pin_ok`, `_same_flags`, `_seconds`, `DENIED_TEXT_MAX`, `READ_ONLY_DENIED` or `READ_ONLY_REVERT` (later issues, D6).
- No new `# noqa`, `# type: ignore` or `# pragma: no cover`; `agentflow/tests/fixtures/explain/*.txt` and `agentflow/tests/fixtures/invariants/baseline.json` stay byte-identical.
- `lanes.py` only shrinks; `step_state.py` stays far under 1,000 lines.
- Engine imports stay stdlib + `yaml`. No project strings in the engine (`test_portability.py`).
- Re-read line numbers before editing: #257 may merge first and shift them. At `ae507ccd` they match the spec (`lanes.py` is 2365 lines, version `3.96`).
- `uvx ruff@0.17.4 check .` must print `All checks passed!`. Never run the full suite locally.
- Agents in a run never commit: each task's last step leaves the commit to the runner.

## Review Focus

1. **Import cycle at start-up** — if `step_state.py` imports `lanes` or any `*_lane` module (directly or through its five engine imports), `import agentflow.lanes` fails before any test reaches it. Task 1 Step 5 imports `step_state` on its own and greps its imports.
2. **The run-time import in `cross_review_lane.fall_back`** (`from agentflow.lanes import _Turn`, `:56`) — missing it only fails when a step falls back to its phase's agent. Task 1 Step 6's grep must find no `from agentflow.lanes import` of a moved name anywhere.
3. **A reader called by bare name in `lanes.py`** — `from agentflow.step_state import answers` would be shadowed inside `_continue_prompt(self, sr, answers, approved, ...)`. Task 1 Step 6 greps that lanes calls every reader as `step_state.<reader>(`.
4. **A field, default or order of `StepRun` drifting in the move** — mixins and tests construct it by keyword and assign its fields; a changed default silently changes a resumed step. Task 1 Step 6 reviews the move with `git diff --color-moved` so only renamed lines show as changed.
5. **A leftover unused or missing import** (`json`, `dataclass`, `Pack` in `lanes.py`; `Path` still under `TYPE_CHECKING` in `sizing_lane.py`/`proof_lane.py`) — ruff F401/F821 catch it; Task 1 Step 7 runs ruff.

---

## File Structure

| File | Change | Responsibility after the change |
|---|---|---|
| `agentflow/step_state.py` | Create (~150 lines) | The state one agent step works on and the pure readers of its event log. Public interface: `Mode`, `Turn`, `Called`, `StepRun`, `REOPENING`, `DENIED_SHOWN`, `READ_ONLY_EDITS_SHOWN`, `mtime`, `count`, `answers`, `approved`, `after_approval`, `violation_text` (spec §Contracts). Imported by `lanes.py`, `cross_review_lane.py`, `sizing_lane.py`, `proof_lane.py`, two tests. Reached from `flow.py` through `lanes` (`test_invariants.py`). |
| `agentflow/lanes.py` | Modify | Loses the moved definitions, the `# executor state` banner and `Mode` at `:82`; imports `step_state`. |
| `agentflow/cross_review_lane.py` | Modify | Top-level import of `Called, StepRun, Turn`. |
| `agentflow/sizing_lane.py`, `agentflow/proof_lane.py` | Modify | Top-level import of `StepRun`. |
| `agentflow/bug_eval.py` | Modify (docstring `:81`) | — |
| `agentflow/tests/test_sizing_lane.py`, `agentflow/tests/test_agent_step.py` | Modify (two reads, D3) | — |
| `docs/large-files.md`, `ARCHITECTURES.md`, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | Modify | Recount, module map row, changelog and version bump. |

---

### Task 1: Create `step_state.py` and switch every caller to it

**Depends on:** none

**Files:**
- Create: `agentflow/step_state.py`
- Modify: `agentflow/lanes.py` (`:21-22`, `:30`, `:48`, `:82`, `:580-652`, `:659-724` removed; call sites `:831`, `:859`, `:869-885`, `:928-932`, `:965`, `:978-984`, `:1673`, `:1897`, `:2275`, `:2282`, and every `_StepRun`/`_Turn`/`_Called` annotation)
- Modify: `agentflow/cross_review_lane.py:15-19`, `:47-86`
- Modify: `agentflow/sizing_lane.py:50-53`, `:96`, `:165`
- Modify: `agentflow/proof_lane.py:25-31`, `:40`, `:47-91`
- Modify: `agentflow/bug_eval.py:81`
- Test: `agentflow/tests/test_sizing_lane.py:96`, `:105`; `agentflow/tests/test_agent_step.py:20`, `:2625`

**Interfaces:**
- Consumes: nothing from other tasks.
- Produces (spec §Contracts, exact): module `agentflow.step_state` with
  - `Mode = Literal["first", "refine"]`
  - `@dataclass class Turn(prompt: str, resume: str | None, wrap_up: str | None = None)`
  - `@dataclass class Called(outcome: AgentOutcome | None, after: str, refused: list[Violation] = field(default_factory=list), brief_error: str | None = None)`
  - `@dataclass class StepRun` — the fields of `lanes.py:604-651` in the same order, types and defaults, `mode: Mode`; plain mutable dataclasses (not frozen, no `slots`)
  - `REOPENING = ("hitl_approved", "step_reopened")`, `DENIED_SHOWN = 15`, `READ_ONLY_EDITS_SHOWN = DENIED_SHOWN`
  - `mtime(path: Path) -> float | None`, `count(events: list[dict], etype: str, key: str) -> int`, `answers(events: list[dict], key: str) -> dict[str, str]`, `approved(events: list[dict], key: str) -> dict | None`, `after_approval(events: list[dict], key: str) -> list[dict]`, `violation_text(violations: list[Violation]) -> str`

- [x] **Step 1: Switch the two tests to the new names (they fail first)**

`agentflow/tests/test_sizing_lane.py:96`: `from agentflow.lanes import _StepRun` → `from agentflow.step_state import StepRun`; the constructor at `:105` → `StepRun(...)` (arguments unchanged).
`agentflow/tests/test_agent_step.py`: add `step_state` to the `from agentflow import ...` line at `:20` (keep it sorted: `..., sizing, step_state`); at `:2625` `lanes.READ_ONLY_EDITS_SHOWN` → `step_state.READ_ONLY_EDITS_SHOWN`. The comment at `:2626` keeps its text. No other test line changes.

- [x] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_sizing_lane.py agentflow/tests/test_agent_step.py --import-mode=prepend -q`
Expected: FAIL — `ImportError`/`ModuleNotFoundError: No module named 'agentflow.step_state'` (collection error for `test_agent_step.py`).

- [x] **Step 3: Create `agentflow/step_state.py`**

A one- or two-line module docstring ("The state one agent step works on, and the pure readers of its event log."), `from __future__ import annotations`, then top-level imports only: `dataclasses`, `json`, `from dataclasses import dataclass`, `from pathlib import Path`, `from typing import Literal`, and `from agentflow.agents import Agent, AgentOutcome`, `from agentflow.config import Phase, Step`, `from agentflow.context_pack import Pack`, `from agentflow.gates import GateResult`, `from agentflow.guards import Violation`. Then, in this order, cut from `lanes.py` and pasted verbatim with only the names changed (spec §Design 1 table): `Mode`, `Turn`, `Called`, `StepRun`, `REOPENING`, `DENIED_SHOWN`, `READ_ONLY_EDITS_SHOWN` (with its comment, still `= DENIED_SHOWN`), `mtime`, `count`, `answers`, `approved`, `after_approval`, `violation_text`. `approved`/`after_approval` keep reading `REOPENING`; `violation_text` keeps reading `READ_ONLY_EDITS_SHOWN`. Comments naming `Executor` methods (`_ensure_brief`, `_decide_read_only`, `_guard_read_only`, `_prompt`, `_load_pin`, `build_brief`) stay as written.

- [x] **Step 4: Rewire `lanes.py` and the siblings**

`lanes.py`:
- Delete `Mode = Literal[...]` (`:82`; `Outcome` at `:81` stays, so `Literal` stays), the `# ---- executor state` banner and the three dataclasses (`:580-652`), and `_mtime`, `_count`, `_answers`, `REOPENING`, `DENIED_SHOWN`, `READ_ONLY_EDITS_SHOWN`, `_approved`, `_after_approval`, `_violation_text`. Keep `_seconds`, `DENIED_TEXT_MAX`, `READ_ONLY_DENIED`, `READ_ONLY_REVERT` where they are, and the `# ---- executor` banner.
- Imports: add `step_state` to an `from agentflow import ...` line and add `from agentflow.step_state import DENIED_SHOWN, Called, Mode, StepRun, Turn`. Remove the imports that become unused — expected `import json`, `from dataclasses import dataclass`, `from agentflow.context_pack import Pack`; ruff F401 is the judge (`dataclasses` stays: `:751`, `:892`, `:1925`).
- Rename: `_Turn` → `Turn`, `_Called` → `Called`, `_StepRun` → `StepRun` everywhere; `_approved(` → `step_state.approved(` (`:859`, `:869`, `:928`), `_answers(` → `step_state.answers(` (`:869`), `_after_approval(` → `step_state.after_approval(` (`:930`, `:2275`), `_count(` → `step_state.count(` (`:931`, `:932`), `_mtime(` → `step_state.mtime(` (`:965`, `:1673`), `_violation_text(` → `step_state.violation_text(` (`:1897`). `DENIED_SHOWN` at `:2282` is the imported name. Nothing else on those lines changes; the module docstring is unchanged.

`cross_review_lane.py`: delete `from agentflow.lanes import _Called, _StepRun, _Turn` from the `TYPE_CHECKING` block (the block keeps `Phase`, `Step`, `StepResult`) and the in-method `from agentflow.lanes import _Turn` (`:56`, with the blank line after it); add top-level `from agentflow.step_state import Called, StepRun, Turn`; rename every use.
`sizing_lane.py`: delete `from agentflow.lanes import _StepRun` (`:53`) and its preceding blank line; the block keeps `Path` and its comment at `:50`; add top-level `from agentflow.step_state import StepRun`; rename `:96`, `:165`. Leave the in-method `from agentflow.lanes import DEFAULT_TEMPLATE, _template` lines alone.
`proof_lane.py`: delete `from agentflow.lanes import _StepRun` (`:30`) from the `TYPE_CHECKING` block; add top-level `from agentflow.step_state import StepRun`; rename the annotations and the docstring at `:40` (`` `_StepRun`'s `` → `` `StepRun`'s ``).
`bug_eval.py:81`: `` `lanes._StepRun` `` → `` `step_state.StepRun` ``.

- [x] **Step 5: Run the tests and the import check**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_sizing_lane.py agentflow/tests/test_agent_step.py agentflow/tests/test_cross_review_lane.py --import-mode=prepend -q`
Expected: all pass.
Run: `uv run --no-project --with pyyaml python -c "import agentflow.step_state"`
Expected: no output, exit 0 (the module imports on its own, before `lanes`).
Run Grep for `^from agentflow|^import` in `agentflow/step_state.py`
Expected: only the imports Step 3 lists — no `lanes`, no `*_lane`.

- [x] **Step 6: Check nothing refers to an old name and the move is verbatim**

Grep in `agentflow/` (`*.py`, tests included) for `\b(_StepRun|_Turn|_Called|_violation_text|_after_approval)\b|lanes\.READ_ONLY_EDITS_SHOWN` (the `\b` keeps `replan_after_approval` in `pipeline.py`/`speculation.py` out).
Expected: no match.
Grep `agentflow/lanes.py` (PCRE) for `(?<![\w.])(mtime|count|answers|approved|after_approval|violation_text)\(`, and for `\b_(mtime|count|answers|approved)\(`.
Expected: no match (every reader is called as `step_state.<reader>(`; `_continue_prompt`'s `answers`/`approved` stay parameters only; other modules' own `_count`/`_answers` helpers are unrelated).
Run: `git diff --stat -- agentflow/tests/fixtures`
Expected: empty (goldens and invariants baseline untouched).
Run: `git diff --color-moved=zebra agentflow/lanes.py agentflow/step_state.py`
Expected: the moved blocks show as moved; the only non-moved changed lines are the renames, the imports and the deletions listed in Step 4.

- [x] **Step 7: Run the gates and lint**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: all pass.
Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

- [x] **Step 8: Leave the commit to the runner**

Suggested message: "Move lanes.py's step state types and event readers into step_state.py". Do not commit yourself.

---

### Task 2: Docs, changelog and version bump

**Depends on:** Task 1

**Files:**
- Modify: `docs/large-files.md:3`, `:7`
- Modify: `ARCHITECTURES.md:279` (insert a row after it)
- Modify: `CHANGELOG.md:8`
- Modify: `pyproject.toml:7`, `agentflow/pack.py:27`
- Test: `agentflow/tests/test_packaging.py` (unchanged; it checks the versions and the changelog entry)

**Interfaces:**
- Consumes: `agentflow/step_state.py` and the shrunk `agentflow/lanes.py` from Task 1.
- Produces: nothing code uses.

- [x] **Step 1: Bump the version first, so `test_packaging.py` fails**

`pyproject.toml` `[project] version` and `agentflow/pack.py` `ENGINE_VERSION`: `"3.96"` → `"3.97"` (if `main` already has `3.97` or later, the next minor past it). Leave `.agentflow/config.yaml`'s `version:` alone.

- [x] **Step 2: Run the packaging test to see it fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q`
Expected: FAIL — the changelog has no `## [3.97]` entry.

- [x] **Step 3: Write the changelog**

Under `## [Unreleased]` add a `### Changed` heading and the line: "- `lanes.py`'s step state types and event readers moved into `step_state.py` (no behaviour change)." Then rename that `## [Unreleased]` to `## [3.97] - 2026-12-21` (today's date when built) and add a fresh, empty `## [Unreleased]` above it.

- [x] **Step 4: Run the packaging test to see it pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q`
Expected: PASS.

- [x] **Step 5: Update `docs/large-files.md` and `ARCHITECTURES.md`**

Run `wc -l agentflow/lanes.py agentflow/step_state.py`. In `docs/large-files.md`, set the `lanes.py` row's count (`:7`, now `2370`) to the new `lanes.py` count, and append to the header sentence at `:3`, in the style of the `flow.py` entries: "`lanes.py` recounted on <date>, after issue 256 moved the step's state types and event readers into `step_state.py` (<n> lines)." The row stays (still over 1,000).
In `ARCHITECTURES.md` §5.1, directly after the `lanes.py` row (`:279`), add: `| | `step_state.py` | The state one agent step works on (`StepRun`, `Turn`, `Called`) and the pure readers of its event log (`answers`, `approved`, `after_approval`, `count`), shared by `lanes.py` and its mixins. |`. The mermaid diagram is unchanged. `docs/feature-map.md` and playbook §14 are unchanged.

- [x] **Step 6: Run the gates and lint**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_packaging.py --import-mode=prepend -q`
Expected: all pass.
Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`
Run: `git diff --stat -- docs/feature-map.md agentflow/tests/fixtures`
Expected: empty.

- [x] **Step 7: Leave the commit to the runner**

Suggested message: "Record the step_state move in the docs and bump the version to 3.97". Do not commit yourself.
