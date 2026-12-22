# Spec: `lanes.py` moves the prompt and brief builders into `prompt_build.py` — V1

Status: proposed

**Depends on:** none

Module `issue-257`, from GitHub issue #257 (candidate 1 of 7 of an architecture review of `agentflow/lanes.py`, issues
#256–#262). It is a **pure move**: no behaviour, prompt text, event, command, flag or config key changes. The human's
answers to the four idea questions (q1–q4) are settled and recorded as D1–D4. D5–D10 are derived from the issue, the
specs of #256 and #262, and the code at `dc6833c3`, where both of those have merged. Line numbers are from that commit.

In short:

- Today the functions that build a step's prompt and its run brief sit in `agentflow/lanes.py` (2,166 lines). Five lane
  modules import `lanes` inside a method to reach them, because `lanes` imports those modules for `Executor`'s bases.
- After this change they live in a new module, `agentflow/prompt_build.py`. Every module that needs them imports it at
  the top of the file, except `graph_lane.py` (D3).
- `lanes.py` gets about 430 lines shorter, by a trial move in a scratch copy. That is an estimate, not a target (D8).

## Objective

**Who benefits:** contributors (and the agents of later runs) who change a prompt or the brief. The builders sit in one
module of their own, and a lane can use them without reaching back into `Executor`'s module. #258 and #259, which move
`Executor`'s prompt and brief methods, build on it.

**What "done" means:** every name in §Design 1 is defined once, in `prompt_build.py`; no module imports a builder from
`lanes`; the existing tests pass with only module and name changes; the golden `explain` files and the invariants
baseline are byte-identical.

## Assumptions

1. Another issue of the series may merge first, so the build reads the line numbers again before it edits.
2. No pack, prompt or skill names a moved name: a pack is config only (CLAUDE.md, "What this repository is").

## Design

### 1. The new module: `agentflow/prompt_build.py`

A short module docstring says what it builds: a step's prompt (`build_prompt`) and a fresh session's run brief
(`build_brief`). It also says that it is not a pure rule module: it reads prompt and skill files, git and today's date.

**Constants**, moved word for word with their comments and keeping their names (D2):

- file names and defaults: `PREAMBLE`, `RESULT`, `STEP_HEAD`, `DEFAULT_TEMPLATE`, `DEFAULT_REFINE`, `DEFAULT_ROLE`;
- prompt text and patterns: `EMPTY_SLOT`, `CODE_MAP_LEAD`, `SKILL_LINE`, `SKILL_HEADING`, `SKILL_BLOCK`,
  `SKILL_POINTER_BLOCK`, `SELF_CHECKS_NONE`, `SELF_CHECKS`, `HANDOFF_LINE`, `READ_ONLY_NOTE`;
- the brief: `FULL_SHA`, `BRIEF_DIR`, `BRIEF_REASON_MAX`.

**Functions other modules call.** They lose the leading underscore (D1); signatures do not change:

| Today in `lanes.py` | In `prompt_build.py` |
|---|---|
| `_template` (`:147`) | `template(cfg, name) -> str` |
| `_values` (`:163`) | `step_values(cfg, step, ctx, extra) -> dict[str, str]` |
| `_lessons` (`:223`) | `lessons(cfg, repo, phase, today) -> lessons_mod.Selection` |
| `_refine_values` (`:231`) | `refine_values(ctx, rec) -> dict[str, str]` |
| `_read_file_skills` (`:258`) | `read_file_skills(text, skills_dir, inlined=frozenset(), resolve=None) -> str` |
| `_skill_path` (`:273`) | `skill_path(repo, skills_dir) -> Callable[[str], str]` |
| `build_prompt` (`:328`) | unchanged |
| `build_brief` (`:440`) | unchanged |

**Functions used only inside the module** keep their names: `_self_checks`, `_parallel_candidates`, `_run_facts`,
`_code_map`, `_phase_artifacts`, `_drop_skill_section`, `_inlined_skill`, `_brief_pointer`, `_assemble_brief`,
`_brief_partial`, `_repo_skill`, `_rules_fallback`.

The bodies are today's; only calls to a renamed function change. The order of the functions and the two section banners
("prompts" and "the run brief") move with them.

**Imports:** only what the moved code uses, all at the top of the file, including `graph_lane` (for `graph_cmd`). The
module never imports `lanes`. `lessons` is still imported as `lessons_mod`, so it does not clash with the function
`lessons`.

### 2. `agentflow/lanes.py`

- Delete the moved constants and functions. Import the module (`from agentflow import …, prompt_build, …`) and reach
  every moved name through it (`prompt_build.template(...)`, `prompt_build.RESULT`), so a test's patch takes effect
  (D5).
- **These stay:**
  - `footer_next` and `FOOTER`, as the issue says;
  - the constants only `Executor` or a function that stays uses: `RESULT_REMINDER`, `BRIEF_LEAD`, `BRIEF_CARRIED`,
    `BRIEF_FLAGS`, `RESOLVER_FINDINGS_SHOWN`, `RESOLVER_FINDING_MAX` (D2);
  - `_pin`, `_pin_ok`, `_same_flags`, `PIN_FIELDS`, `PIN_OPTIONAL`, `PIN_SHA` (D7), under the "run brief" banner;
  - `_seconds` and every method of `Executor`, including its own `_values(self, sr)`, which now calls
    `prompt_build.step_values`.
- Remove the imports the move leaves unused; `ruff` names them (15 in the trial move). Do not keep one for a test's
  sake.

### 3. The other importers

| File | Today | After |
|---|---|---|
| `wave_lane.py:398`, `:646` | `build_prompt` imported in the method | top-level import of `prompt_build` |
| `sizing_lane.py:98`, `:371` | `_template`, `DEFAULT_TEMPLATE` imported in the method | the same |
| `precedent_lane.py:160` | `_template` imported in the method | the same |
| `route_lane.py:121` | `_template` imported in the method | the same (not in the issue's list: D6) |
| `retro.py:65` | `READ_ONLY_NOTE`, `build_prompt` imported from `.lanes` | `prompt_build` added to the import at `:55`; `Executor` still from `.lanes` |
| `graph_lane.py:582` | `from agentflow import lanes` in `_has_slot` | `from agentflow import prompt_build`, still in the method, with the comment `# prompt_build imports this module` (D3) |

All of them call through the module, as in §2. `graph_lane.py:585` keeps its `# type: ignore[attr-defined]`, which is
for `self.cfg`. `retro.py` is over 1,000 lines and does not grow.

**Comments and docstrings** that name `lanes.<moved name>` now name `prompt_build.<name>`: `pack.py:24`,
`config.py:174`, `:193` and `:1542`, `config_validate_steps.py:142`, `agents.py:68`, `:779` and `:780`, `state.py:336`.
Each stays on its line, so no file grows.

### 4. Tests

Only the module or the name changes, never what a test checks (D4).

- **Patches** (nine `monkeypatch.setattr(lanes, …)` calls, with the `real = lanes.…` line beside them where there is
  one):
  - `build_prompt`: `test_feature_lane.py:437`, `:1868`, `:1937`;
  - `_template`: `test_agent_step.py:132`, `:2018`, `:2027`, `test_graph_lane.py:476`;
  - `build_brief`: `test_agent_step.py:2222`;
  - `_lessons`: `test_agent_step.py:2334`.
- **Imports from `agentflow.lanes`:** `test_workflow.py:17`, `test_workspace.py:12`, `test_agent_step.py:25`
  (`build_prompt`), `test_doubt_flow.py:20` (`HANDOFF_LINE`, `build_prompt`), `test_pack.py:297` (`_read_file_skills`).
- **Reads of a moved name through `lanes`:** in `test_agent_step.py` (`PREAMBLE`, `CODE_MAP_LEAD`, `READ_ONLY_NOTE`,
  `_read_file_skills`, `_code_map`), `test_graph_lane.py` (`_values`, `build_prompt`, `_template`, `STEP_HEAD`) and
  `test_headless.py` (`SELF_CHECKS_NONE`).
- **`lanes.skill_text`** in `test_agent_step.py:1505-1511` becomes `prompt_build.skill_text`: `lanes.py` no longer
  imports it.
- `lanes.BRIEF_CARRIED` and `RESULT_REMINDER` stay in `lanes.py`, so their reads do not change.

No new test file: the existing prompt and brief tests cover the moved code.

### 5. Docs, version and changelog

- `docs/large-files.md`: the `lanes.py` row shows the new `wc -l` count and moves to its place in the order (largest
  first, with the `#` column renumbered). The header sentence records the recount after issue 257, as it does for issue
  262. The row stays, because the file is still over 1,000 lines.
- `ARCHITECTURES.md` §5 module map: a row under **Agent step**, directly after `cap_rules.py`: `prompt_build.py` —
  "Builds a step's prompt (`build_prompt`) and a fresh session's run brief and its pin (`build_brief`), with their
  placeholder values and fixed texts. Used by `lanes.py`, its mixins and `retro.py`."
- `CHANGELOG.md`: one `Changed` line: "`lanes.py`'s prompt and brief builders moved into `prompt_build.py` (no behaviour
  change)." Then the version bump per CLAUDE.md: `3.98` → `3.99` in `pyproject.toml` and `pack.ENGINE_VERSION`, or past
  `main` if it moved on.
- Unchanged: `docs/feature-map.md`, playbook §14 (no config key) and `pack_fix.py` (no text in `agentflow/prompts/`
  changes).

## Contracts

- **Provided:** `agentflow.prompt_build`, with the constants and the eight public functions of §Design 1. #258 and #259
  build on these names. Signatures, return values, defaults and the exceptions raised (`FileNotFoundError` from
  `template` for a prompt that is in neither place) are today's.
- **Needed:** `graph_lane.graph_cmd(run)` and the functions the moved code already calls, all unchanged.
- There is no route, message, event or stored model. The brief's pin keeps its fields.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agent_step.py agentflow/tests/test_feature_lane.py agentflow/tests/test_graph_lane.py agentflow/tests/test_doubt_flow.py agentflow/tests/test_headless.py agentflow/tests/test_pack.py agentflow/tests/test_workflow.py agentflow/tests/test_workspace.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_wave_lane.py agentflow/tests/test_route_lane.py agentflow/tests/test_precedent_lane.py agentflow/tests/test_retro.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uv run --no-project --with pyyaml python -c "import agentflow.prompt_build"
uv run --no-project --with pyyaml python -c "import agentflow.graph_lane"
uvx ruff@0.17.4 check .
wc -l agentflow/lanes.py agentflow/prompt_build.py
```

## Project structure

- New: `agentflow/prompt_build.py`.
- Edited, code: `agentflow/lanes.py`, `wave_lane.py`, `sizing_lane.py`, `precedent_lane.py`, `route_lane.py`,
  `graph_lane.py`, `retro.py`.
- Edited, comments only: `agentflow/config.py`, `config_validate_steps.py`, `agents.py`, `state.py`, and `pack.py` (also
  the version).
- Edited, tests: the eight files of the first command above.
- Edited, docs and version: `docs/large-files.md`, `ARCHITECTURES.md`, `CHANGELOG.md`, `pyproject.toml`.

`pack.py` and `agents.py` are on CLAUDE.md's security overlay list, so the overlay applies to the plan and the review,
though neither file changes behaviour.

## Testing strategy

- The existing tests are the check that behaviour did not change: they build prompts and briefs, run whole steps with
  the fake agent and read what it was sent.
- A patch left on `lanes` fails with `AttributeError`, because no alias is kept.
- The two `import` commands check that the modules load in either order, with no cycle.
- Locally: the commands above. The full suite runs in CI only.

## Boundaries

- **Always:** move code, comments and text word for word apart from the renames in §Design 1; call moved names through
  the module; read the current line numbers before editing.
- **Ask first:** moving any code that §Design 1 does not name.
- **Never:** change a prompt's text; import `lanes` from `prompt_build.py`; keep an alias of an old name in `lanes.py`;
  move an `Executor` method; add a `# noqa`, `# type: ignore` or `# pragma: no cover`; edit the `explain` goldens or the
  invariants baseline.

## Success criteria

- [ ] `agentflow/prompt_build.py` defines every constant and function of §Design 1, does not import `lanes`, and is
      under 1,000 lines.
- [ ] `agentflow/lanes.py` defines none of them, has no alias of an old name, and is shorter than before; `footer_next`
      is still there.
- [ ] No engine module imports a builder or a prompt constant from `lanes`. The only in-method import of `prompt_build`
      is in `graph_lane.py`.
- [ ] Both `import` commands of §Commands succeed.
- [ ] In the tests, only modules and names change; the nine patches point at `prompt_build`.
- [ ] The test files of §Commands pass; `agentflow/tests/fixtures/explain/*.txt` and
      `agentflow/tests/fixtures/invariants/baseline.json` are unchanged.
- [ ] `docs/large-files.md` shows the real `lanes.py` count; `ARCHITECTURES.md` §5 names `prompt_build.py`;
      `docs/feature-map.md` is unchanged.
- [ ] The version is bumped in `pyproject.toml` and `pack.ENGINE_VERSION`, with a `CHANGELOG.md` entry.
- [ ] `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Out of scope (deferred)

- `Executor`'s prompt methods (`_prompt`, `_refine_prompt`, …): #258.
- The brief's session methods, and the pin checks they use (D7): #259.
- Moving `graph_cmd` out of `graph_lane.py`, which would let `graph_lane.py` import at the top too (D3).
- The other open moves of the series: #260 (`StepGates`) and #261 (`StepOutput`).
- Bringing `lanes.py` under 1,000 lines: this move alone cannot.

## Decisions

- **D1 (q1, answer A).** Functions that other modules call drop the leading underscore; helpers used only inside the
  module keep their names, even where a test reads one (`_code_map`). `_values` becomes `step_values`, because
  `build_prompt` has a local named `values`.
- **D2 (q2, answer A).** Only the constants the moved functions use move, plus `READ_ONLY_NOTE`, which the issue names.
  The others stay until the methods that use them move.
- **D3 (q3, answer A).** `graph_lane.py` keeps one import inside `_has_slot`, now of `prompt_build`. A top-level import
  would be a cycle, because the moved code calls `graph_lane.graph_cmd`. This is the one exception to the issue's
  "import it at the top of the file".
- **D4 (q4, answer A).** Test imports and reads of the moved names change too, not only the patches. This replaces the
  issue's "that is the only test change". `lanes.py` keeps no copy of an old name.
- **D5 (derived from #256 and #262).** Callers use `prompt_build.<name>` rather than importing the names. One patch on
  the module then reaches every caller.
- **D6 (derived).** `route_lane.py:121` has the same in-method import of `_template`, though the issue does not list it.
  It would break once `_template` is gone from `lanes`, so it changes in the same way.
- **D7 (derived).** `_pin`, `_pin_ok`, `_same_flags` and the `PIN_*` constants stay. The issue does not list them, and
  only `Executor`'s brief session methods use them.
- **D8 (derived from #262, D4).** The issue's "about 450 fewer lines" is not a fixed target. The move is done when the
  agreed code is out and `docs/large-files.md` shows the real count.
- **D9 (derived).** Of the modules the moved code imports, only `graph_lane` imports a builder back, and it does so
  inside a method. None imports `lanes` at module level (checked at `dc6833c3`), so the top-level imports are safe.
- **D10 (derived).** The issue's proposed module name, `prompt_build.py`, is kept: nothing in the repository uses it.

## Open Questions

None. The four idea questions are answered (D1–D4), and the rest is settled by the issue or derived above.

## Next step

A human approves this spec (edit `Status: proposed` to `approved`), then `writing-plans` writes
`docs/plans/YYYY-MM-DD-issue-257.md`.
