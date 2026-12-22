# Issue 257: move the prompt and brief builders out of `lanes.py` into `prompt_build.py` — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the functions and constants that build a step's prompt and its run brief from `agentflow/lanes.py` into a new module `agentflow/prompt_build.py`, with no behaviour change.

**Architecture:** A pure move. `prompt_build.py` holds the builders; `lanes.py`, its mixins and `retro.py` call them through the module (`prompt_build.template(...)`), so one patch on the module reaches every caller. Only `graph_lane.py` keeps an in-method import, because `prompt_build` imports it for `graph_cmd`. The existing prompt and brief tests, pointed at the new module, prove that behaviour did not change.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, pytest via `uv`, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-issue-257.md` (§Design 1–5, §Boundaries, Decisions D1–D10). Read §Design 1–4 before Task 1.

## Global Constraints

- Move code, comments and text word for word, apart from the six renames of §Design 1. No prompt text changes.
- `prompt_build.py` never imports `lanes`. `lanes.py` keeps no alias of an old name, and no import only a test needs.
- No `Executor` method moves or is renamed: `Executor._values(self, sr)` and every `self._values(sr)` call stay.
- Moving code that §Design 1 does not name needs a human: stop and ask.
- In the tests only modules and names change, never what a test checks. No new test file (spec §Design 4).
- No new `# noqa`, `# type: ignore` or `# pragma: no cover`. `agentflow/tests/fixtures/explain/*.txt` and `agentflow/tests/fixtures/invariants/baseline.json` stay byte-identical.
- A file over 1,000 lines may not grow, tests included (CI's `policy` job). Here: `config.py`, `state.py`, `agents.py`, `retro.py`, `test_agent_step.py` (3166), `test_feature_lane.py` (2768), `test_graph_lane.py` (1144).
- Never run the full suite locally. Never commit: the runner does.
- Line numbers are those of `dc6833c3`. Read the current ones before editing.

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/prompt_build.py` (new) | Builds a step's prompt and a fresh session's run brief with its pin | the constants and eight public functions of Task 1, Produces | `lanes.py`, `wave_lane.py`, `sizing_lane.py`, `precedent_lane.py`, `route_lane.py`, `retro.py`; `graph_lane.py` in a method |
| `agentflow/lanes.py` | `Executor` and the step lifecycle, the pin checks, `footer_next` | `Executor`, `Outcome`, `footer_next` unchanged | as today |
| the five lane modules, `retro.py` | unchanged | unchanged | as today |

`prompt_build` imports, all at the top: `doubt`, `gitops`, `graph_lane`, `overlays`, `pack`, `sources`, `speculation`, `verification`, `waves`, `brief as brief_mod`, `lessons as lessons_mod`, and names from `conditions`, `config`, `gates`, `gitops`, `state`, `step_state`. None of them imports `lanes` or `prompt_build` at module level.

## Review Focus

Ways a slip in this move would reach a person. The spec allows no new test, so each line names the existing test or the Task 1 step that catches it.

1. A prompt or brief text that differs by a word or a blank line: Step 7's comparison with the old file.
2. An import cycle that shows only when a certain module loads first (`prompt_build` or `graph_lane`): Step 6 loads each one alone.
3. A context pack silently dropped: `_has_slot` in `graph_lane.py` catches every exception, so a wrong name there gives `False` and no error. `test_graph_lane.py::test_feature_run_injects_context_in_the_right_steps` fails if so.
4. A brief built from a working tree instead of the run's fork commit: the brief tests in `test_agent_step.py`, and Step 7.
5. `Executor._values` renamed by a search-and-replace, which breaks every step at run time: the flow tests of Step 8.

---

### Task 1: Move the builders into `prompt_build.py` and switch every caller

**Depends on:** none

One task, because no alias is kept: the tests, the new module and every caller change together or nothing loads.

**Files:**
- Create: `agentflow/prompt_build.py`
- Modify: `agentflow/lanes.py:19-84` (imports), `:87-136` (constants), `:144-539` (functions), and the call sites of Step 4
- Modify: `agentflow/wave_lane.py:55`, `:398`, `:408`, `:646`, `:657`
- Modify: `agentflow/sizing_lane.py:39`, `:98`, `:120`, `:127`, `:371`, `:390`
- Modify: `agentflow/precedent_lane.py:22`, `:160`, `:168`
- Modify: `agentflow/route_lane.py:45`, `:121`, `:139`
- Modify: `agentflow/graph_lane.py:582-585`
- Modify: `agentflow/retro.py:55`, `:65`, `:1091-1092`
- Modify, comments only: `agentflow/pack.py:24`, `agentflow/config.py:174`, `:193`, `:1542`, `agentflow/config_validate_steps.py:142`, `agentflow/agents.py:68`, `:779`, `:780`, `agentflow/state.py:336`
- Test: `agentflow/tests/test_agent_step.py`, `test_feature_lane.py`, `test_graph_lane.py`, `test_doubt_flow.py`, `test_headless.py`, `test_pack.py`, `test_workflow.py`, `test_workspace.py`

**Interfaces:**
- Consumes: `graph_lane.graph_cmd(run) -> str` and the other functions the moved code calls today, all unchanged.
- Produces, in `agentflow/prompt_build.py` (`lanes.py` name in brackets where it changes):
  - `template(cfg: Config, name: str) -> str` [`_template`]
  - `step_values(cfg: Config, step: Step, ctx: Ctx, extra: dict) -> dict[str, str]` [`_values`]
  - `lessons(cfg: Config, repo: Path, phase: str | None, today: date) -> lessons_mod.Selection` [`_lessons`]
  - `refine_values(ctx: Ctx, rec: dict) -> dict[str, str]` [`_refine_values`]
  - `read_file_skills(text: str, skills_dir: str, inlined: frozenset[str] = frozenset(), resolve: Callable[[str], str] | None = None) -> str` [`_read_file_skills`]
  - `skill_path(repo: Path, skills_dir: str) -> Callable[[str], str]` [`_skill_path`]
  - `build_prompt(...)` and `build_brief(...)`, with today's signatures
  - the constants of Step 3

- [x] **Step 1: Point the tests at the new module**

In the eight test files, only these edits:

- `lanes.<name>` → `prompt_build.<new name>` for `_template`, `_values`, `_read_file_skills`, `_code_map` (keeps its name), `build_prompt`, `build_brief`, `skill_text`, `PREAMBLE`, `STEP_HEAD`, `CODE_MAP_LEAD`, `READ_ONLY_NOTE`, `SELF_CHECKS_NONE`.
- The nine `monkeypatch.setattr(lanes, "<name>", …)` calls of spec §Design 4 → `setattr(prompt_build, "<new name>", …)`; `"_template"` becomes `"template"` and `"_lessons"` becomes `"lessons"`.
- `lanes.BRIEF_CARRIED`, `RESULT_REMINDER`, `lanes.exhausted_kind`, `lanes.Executor`, `lanes.__file__` and every other patch on `lanes` stay.

Imports, adding no line to a file over 1,000 lines:

| File | Import after the change |
|---|---|
| `test_agent_step.py:20`, `:25` | `prompt_build` added to the existing line; `from agentflow.prompt_build import build_prompt` |
| `test_feature_lane.py:15` | `from agentflow import lanes, prompt_build` |
| `test_feature_lane.py:430`, `:1864` | `from agentflow import prompt_build` (in the function, as today) |
| `test_graph_lane.py:24` | `    lanes, prompt_build,` on the one line where `    lanes,` is now |
| `test_doubt_flow.py:20` | `from agentflow.lanes import Executor`, then `from agentflow.prompt_build import HANDOFF_LINE, build_prompt` |
| `test_headless.py:11` | `from agentflow import integrations_run, prompt_build, sizing` |
| `test_pack.py:297`, `:299` | `from agentflow.prompt_build import read_file_skills`, and the call |
| `test_workflow.py:17`, `test_workspace.py:12` | `from agentflow.prompt_build import build_prompt` |

- [x] **Step 2: Run two of the files to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_headless.py agentflow/tests/test_workspace.py --import-mode=prepend -q`
Expected: collection errors, `cannot import name 'prompt_build' from 'agentflow'` and `No module named 'agentflow.prompt_build'`.

- [x] **Step 3: Create `agentflow/prompt_build.py`**

- Module docstring: it builds a step's prompt (`build_prompt`) and a fresh session's run brief (`build_brief`); it is not a pure rule module, because it reads prompt and skill files, git and today's date.
- `from __future__ import annotations`, then only the imports the moved code uses, all at the top (File Structure lists the modules). `ruff` names a missing or unused one.
- The constants, in today's order with their comments: `PREAMBLE`, `RESULT`, `STEP_HEAD`, `DEFAULT_TEMPLATE`, `DEFAULT_REFINE`, `DEFAULT_ROLE`, `EMPTY_SLOT`, `CODE_MAP_LEAD`, `SKILL_LINE`, `SKILL_HEADING`, `SKILL_BLOCK`, `SKILL_POINTER_BLOCK`, `FULL_SHA`, `BRIEF_DIR`, `BRIEF_REASON_MAX`, `SELF_CHECKS_NONE`, `SELF_CHECKS`, `HANDOFF_LINE`, `READ_ONLY_NOTE` (with the two-line comment above it).
- `lanes.py:144-539` in today's order: the "prompts" banner, `_template` to `build_prompt`, the "the run brief" banner, `build_brief` to `_rules_fallback`. Rename the six functions of Produces at their definitions and at the calls between them. Continuation lines keep today's indentation.

- [x] **Step 4: Switch `lanes.py` over**

- Delete what Step 3 moved. The constants that stay are between the moved ones: `RESULT_REMINDER`, `RESOLVER_FINDINGS_SHOWN`, `RESOLVER_FINDING_MAX`, `BRIEF_FLAGS`, `BRIEF_LEAD`, `BRIEF_CARRIED`, `RESUMABLE`, `WAVE_TIMEOUT_MARGIN_MIN`, `UNSTARTED_STEP`, `FOOTER`. `footer_next` stays too.
- Keep the "the run brief" banner above `_pin`, `PIN_FIELDS`, `PIN_OPTIONAL`, `PIN_SHA`, `_pin_ok` and `_same_flags`; `_seconds` and what follows it stay.
- Add `prompt_build` to the `from agentflow import (...)` at `:36`, and qualify the moved names at `:664`, `:826`, `:1200`, `:1719`, `:1736`, `:1766`, `:1835-1846`, `:1881`, `:1887`, `:1936`, `:1945-1951`. Names in docstrings and comments stay as they are.
- Remove the 15 imports this leaves unused: `Callable`, `PurePosixPath`, `lessons_mod`, `doubt`, `gitops`, `sources`, `speculation`, `waves`, `skill_text`, `BRIEF_PLACEHOLDERS`, `EFFORT_BLOCK`, `PREAMBLE_SLOT`, `brief_partial`, `agent_checks`, `workspaces_root`.

- [x] **Step 5: Switch the other importers and the comments**

- `wave_lane.py`, `sizing_lane.py`, `precedent_lane.py`, `route_lane.py`: delete the in-method imports (with their comments), add `prompt_build` to the top-level `from agentflow import …`, and call `prompt_build.build_prompt`, `prompt_build.template` and `prompt_build.DEFAULT_TEMPLATE`.
- `graph_lane.py:582`: `from agentflow import prompt_build  # prompt_build imports this module`, still inside `_has_slot`. `:585` uses `prompt_build.template(self.cfg, prompt_build.STEP_HEAD)` and keeps its `# type: ignore[attr-defined]`.
- `retro.py`: `prompt_build` joins the import at `:55`, `:65` becomes `from .lanes import Executor`, and `:1091-1092` use `prompt_build.READ_ONLY_NOTE` and `prompt_build.build_prompt`.
- Comments and docstrings: `lanes.<name>` → `prompt_build.<name>` at the nine places in **Files**, each on its own line. `pack.py` and `agents.py` are on the security overlay's paths: nothing but these comments may change in them.

- [x] **Step 6: Check the modules load in either order, and lint**

Run: `uv run --no-project --with pyyaml python -c "import agentflow.prompt_build"`
Run: `uv run --no-project --with pyyaml python -c "import agentflow.graph_lane"`
Expected: both exit 0 and print nothing.
Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

- [x] **Step 7: Check the move is complete and verbatim**

- Run this, which prints the lines of the new module that the old `lanes.py` does not have:

```bash
python3 -c "import subprocess, pathlib; old = set(subprocess.run(['git', 'show', 'HEAD:agentflow/lanes.py'], capture_output=True, text=True).stdout.splitlines()); print(*[l for l in pathlib.Path('agentflow/prompt_build.py').read_text().splitlines() if l not in old], sep='\n')"
```

  Expected: only the docstring, import lines, the six renamed `def` lines and ten lines that call a renamed function.
- Run: `git diff agentflow/lanes.py`. Expected: every deleted line is in `prompt_build.py`, is an unused import, or is a call site of Step 4.
- Grep `agentflow/` (`*.py`) for `lanes\.(_template|_values|_lessons|_refine_values|_read_file_skills|_skill_path|_code_map|build_prompt|build_brief|skill_text|PREAMBLE|RESULT\b|STEP_HEAD|DEFAULT_|CODE_MAP_LEAD|SKILL_|SELF_CHECKS|HANDOFF_LINE|READ_ONLY_NOTE|BRIEF_DIR|BRIEF_REASON_MAX)|from (agentflow)?\.lanes import .*(_template|build_prompt|READ_ONLY_NOTE|HANDOFF_LINE|_read_file_skills)`. Expected: no match.
- Grep `agentflow/` (`*.py`, not `tests/`) for `^ +from agentflow import prompt_build`. Expected: one match, in `graph_lane.py`.
- Security check: grep `agentflow/prompt_build.py` for `read_blob|verified_tree_paths|read_rules|read_skill|read_brief_files`. Expected: the same five calls as in the old `_assemble_brief` and `_brief_partial`, each still given `checkout` and `base`, and two docstring mentions.
- Run: `git status --short agentflow/tests/fixtures`. Expected: empty.
- Run: `wc -l agentflow/prompt_build.py agentflow/lanes.py agentflow/retro.py agentflow/tests/test_agent_step.py agentflow/tests/test_feature_lane.py agentflow/tests/test_graph_lane.py`. Expected: `prompt_build.py` under 1,000 (about 500), `lanes.py` about 1,730, `retro.py` at most 1423, and the tests at most 3166, 2768 and 1144.

- [x] **Step 8: Run the tests**

These five commands do not depend on each other. Run them as separate calls, at the same time where the session can.

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agent_step.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_lane.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_lane.py agentflow/tests/test_doubt_flow.py agentflow/tests/test_headless.py agentflow/tests/test_pack.py agentflow/tests/test_workflow.py agentflow/tests/test_workspace.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_wave_lane.py agentflow/tests/test_sizing_lane.py agentflow/tests/test_route_lane.py agentflow/tests/test_precedent_lane.py agentflow/tests/test_retro.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
```

Expected: all pass. A failure that is not a wrong module or name in a test means the move changed behaviour: fix the move, not the test.

- [x] **Step 9: Leave the commit to the runner**

Suggested message: "Move lanes.py's prompt and brief builders into prompt_build.py".

---

### Task 2: Docs, changelog and version bump

**Depends on:** Task 1

**Files:**
- Modify: `pyproject.toml:7`, `agentflow/pack.py:27` (the version string only)
- Modify: `CHANGELOG.md:8`
- Modify: `docs/large-files.md:3` and the table
- Modify: `ARCHITECTURES.md:281` (insert a row after it)
- Test: `agentflow/tests/test_packaging.py` (unchanged; it checks the versions and the changelog entry)

**Interfaces:**
- Consumes: `agentflow/prompt_build.py` and the shorter `agentflow/lanes.py` from Task 1.
- Produces: nothing code uses.

`pack.py` is on the security overlay's paths. The check here is that this task changes only its version line.

- [ ] **Step 1: Bump the version first, so `test_packaging.py` fails**

`"3.98"` → `"3.99"` in `pyproject.toml` (`[project] version`) and `agentflow/pack.py` (`ENGINE_VERSION`); if `origin/main` already has `3.99` or later, the next minor past it. Leave `version:` in `.agentflow/config.yaml` alone.

- [ ] **Step 2: Run the packaging test to see it fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q`
Expected: FAIL, because the changelog has no `## [3.99]` entry.

- [ ] **Step 3: Write the changelog**

Rename `## [Unreleased]` to `## [3.99] - 2026-12-22` (the date it is built) and add a fresh, empty `## [Unreleased]` above it. The new entry holds:

```markdown
### Changed

- `lanes.py`'s prompt and brief builders moved into `prompt_build.py` (no behaviour change).
```

- [ ] **Step 4: Run the packaging test to see it pass**

Run: the Step 2 command.
Expected: PASS.

- [ ] **Step 5: Update `docs/large-files.md` and `ARCHITECTURES.md`**

Run: `wc -l agentflow/lanes.py`

- `docs/large-files.md`: set the `lanes.py` row (now `2166`, number 2) to the real count and move it to its place, largest first. At about 1,730 lines that is number 7, between `gitops.py` (1801) and `config_edit.py` (1699), and the five rows from `config.py` to `gitops.py` become 2 to 6. Change no other row's count. Append to the paragraph at `:3`: "`lanes.py` recounted again on 2026-12-22, after issue 257 moved the prompt and brief builders into `prompt_build.py` (<count> lines)."
- `ARCHITECTURES.md` §5, directly after the `cap_rules.py` row:

```markdown
| | `prompt_build.py` | Builds a step's prompt (`build_prompt`) and a fresh session's run brief and its pin (`build_brief`), with their placeholder values and fixed texts. Used by `lanes.py`, its mixins and `retro.py`. |
```

- [ ] **Step 6: Run the gates and lint**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_packaging.py --import-mode=prepend -q`
Expected: all pass.
Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`
Run: `git diff agentflow/pack.py`
Expected: only the `ENGINE_VERSION` line (and the `:24` comment, if Task 1 is not committed yet).
Run: `git status --short docs/feature-map.md docs/agentflow-playbook.md agentflow/pack_fix.py agentflow/prompts agentflow/tests/fixtures`
Expected: empty.

- [ ] **Step 7: Leave the commit to the runner**

Suggested message: "Record the prompt_build move in the docs and bump the version to 3.99".
