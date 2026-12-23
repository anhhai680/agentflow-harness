# Issue 259: move the step's brief and read-only session methods out of `lanes.py` into a `StepBrief` mixin — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move 13 `Executor` methods, three pin functions and six constants from `agentflow/lanes.py` into a new module, `agentflow/brief_lane.py`, with no behaviour change.

**Architecture:** `brief_lane.py` holds the mixin `StepBrief`, with the pin functions and constants beside it. `Executor` inherits the mixin, so every caller and every patch on `Executor` works as before. `StepBrief` and `StepPrompts` call each other's methods through the executor; neither module imports the other.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, pytest via `uv`, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-issue-259.md` (§Design 1–4, §Security, §Boundaries, Decisions D1–D9). Read §Design and §Security before Task 1.

## Global Constraints

- Move code, docstrings, comments and text word for word. Change no check, no order of checks and no reason text.
- `brief_lane.py` never imports `lanes`, not even under `TYPE_CHECKING`. `lanes.py` keeps no alias of a moved name.
- The mixin's annotations get no value: a value would shadow the real attribute. The mixin has no `__init__`.
- Moving code that spec §Design 1 does not name needs a human: stop and ask.
- Do not change `brief.py`, `guards.py`, `.agentflow/**` or CLAUDE.md. Adding `brief_lane.py` to the security overlay paths is a human's follow-up (D1).
- No new `# noqa`, `# type: ignore` or `# pragma: no cover`. `agentflow/tests/fixtures/explain/*.txt` and `agentflow/tests/fixtures/invariants/baseline.json` stay byte-identical.
- Of the existing tests, only one import line and two `BRIEF_CARRIED` reads in `test_agent_step.py` change. No new tests (D7).
- Never run the full suite locally. Never commit: the runner does.
- Line numbers are those of `068ccff4`. Read the current ones before editing.

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/brief_lane.py` (new, about 270 lines) | Decides whether a fresh session runs read-only and which brief it gets, pins that brief, and checks the pin before every call | `StepBrief` (13 methods, for `Executor` only), `BRIEF_CARRIED`. Private to the module: `_pin`, `_pin_ok`, `_same_flags`, `BRIEF_FLAGS`, `BRIEF_LEAD`, `PIN_FIELDS`, `PIN_OPTIONAL`, `PIN_SHA` | `lanes.py`; `test_agent_step.py` reads `BRIEF_CARRIED` |
| `agentflow/lanes.py` (about 1,290 lines after) | `Executor` and the step lifecycle | unchanged; `Executor` gains the base `StepBrief` | as today |

No other engine module changes, apart from the version in `pack.py`.

## Review Focus

Ways a slip would reach a person, most likely first, each with what catches it. All are covered by existing checks, so none adds a test.

1. A moved check, reason or lead that differs by a word: Task 1 Step 5 compares every moved piece with the old file.
2. A forged or foreign pin that is trusted after a restart: `test_a_malformed_pin_is_replaced_not_trusted`, `test_a_pin_bound_to_another_session_is_replaced`.
3. A resumed or restarted review that may edit files again: `test_a_resumed_review_keeps_read_only`, `test_the_read_only_guard_stays_on_for_a_restarted_runner`, and `test_a_forced_review_edit_fails_the_step` in `test_feature_lane.py` (the spec's `-k` filter misses it, so Task 1 Step 6 adds it).
4. A replaced brief that loses the human's answers or the gate output: `test_a_replaced_brief_keeps_the_answers_the_session_was_about_to_get`, `test_a_replaced_brief_keeps_the_gate_output_of_a_fix_turn`.
5. An import cycle that shows only when one module loads first: Task 1 Step 4 loads each on its own.

---

### Task 1: Move the methods, functions and constants into `brief_lane.py`

**Depends on:** none

One task, because no alias is kept: the module, `Executor` and the test import change together or nothing loads.

**Files:**
- Create: `agentflow/brief_lane.py`
- Modify: `agentflow/lanes.py`: imports `:32-74`, constants `:83-88`, pin functions and constants `:101-126`, the base list `:139-141`, methods `:1268-1458`
- Test: `agentflow/tests/test_agent_step.py:20`, `:504`, `:2440`

**Interfaces:**
- Consumes: `prompt_build` (`build_brief`, `template`, `READ_ONLY_NOTE`, `DEFAULT_TEMPLATE`, `BRIEF_DIR`, `BRIEF_REASON_MAX`), `step_state.Turn`, `step_state.StepRun`, all unchanged.
- Produces: `agentflow.brief_lane.StepBrief` and `agentflow.brief_lane.BRIEF_CARRIED`.

- [ ] **Step 1: Point the existing tests at the new module**

In `test_agent_step.py`, add `brief_lane` to the `from agentflow import ...` line (`:20`), after `agents`, and change `lanes.BRIEF_CARRIED` to `brief_lane.BRIEF_CARRIED` at `:504` and `:2440`. Change nothing else.

Run: `uv run --no-project --with pyyaml --with pytest pytest "agentflow/tests/test_agent_step.py::test_a_replaced_brief_keeps_the_answers_the_session_was_about_to_get" --import-mode=prepend -q`
Expected: a collection ERROR, `ImportError: cannot import name 'brief_lane' from 'agentflow'`.

- [ ] **Step 2: Create `agentflow/brief_lane.py`**

In this order:

- A short module docstring, as spec §Design 1 describes it, then `from __future__ import annotations`.
- The imports:

| Needed at run time | From |
|---|---|
| `re`, `subprocess`, `Path` | stdlib |
| `brief as brief_mod`, `prompt_build`, `safeio` | `agentflow` |
| `read_only_allow` | `agentflow.agents` |
| `fmt` | `agentflow.conditions` |
| `results_table` | `agentflow.gates` |
| `changed_paths` | `agentflow.guards` |
| `Turn` | `agentflow.step_state` |

| Under `TYPE_CHECKING` | From |
|---|---|
| `Callable` | `collections.abc` |
| `Config` | `agentflow.config` |
| `Run` | `agentflow.state` |
| `StepRun` | `agentflow.step_state` |

- `BRIEF_FLAGS`, `BRIEF_LEAD`, `BRIEF_CARRIED`, then `_pin`, `PIN_FIELDS`, `PIN_OPTIONAL`, `PIN_SHA`, `_pin_ok`, `_same_flags`, with their comments.
- `class StepBrief` with a one-line docstring, then these annotations, laid out as in `prompt_lane.py:42-53`:

```python
    cfg: Config
    run: Run
    dry_run: bool
    briefs: bool
    worktree: Path
    _brief_texts: dict[str, tuple[str, dict]]  # created in `Executor.__init__`
    # provided by `lanes.Executor` and its other mixins; annotations only, so they never shadow the real methods
    _cap_stop: Callable[..., None]
    _values: Callable[[StepRun], dict[str, str]]
    _prompt: Callable[[StepRun], str]
    _fix_lead: Callable[..., str]
```

- The 13 methods in today's order, `_decide_read_only` to `_fresh_session`, under their two section comments (`# -- read-only roles ...` and `# -- the run brief`).

- [ ] **Step 3: Clean up `lanes.py`**

- Delete the 13 methods, the three functions, the six constants and the three section comments that would head nothing (`the run brief`, twice, and `read-only roles`).
- Keep `_uncommitted_forbidden`, `_rollover`, `_fresh_refine`, `_cap_stop`, `_fail`, `READ_ONLY_REVERT`, `_seconds`, and `self.briefs` and `self._brief_texts` in `__init__`.
- Add `from agentflow.brief_lane import StepBrief`, and `StepBrief` as the last base of `Executor`, after `StepPrompts`.
- Remove the imports left unused: `brief as brief_mod`, `safeio`, `read_only_allow`, `results_table`.

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

- [ ] **Step 4: Load each module on its own**

Four separate commands; each prints nothing and exits 0:

```bash
uv run --no-project --with pyyaml python -c "import agentflow.brief_lane"
uv run --no-project --with pyyaml python -c "import agentflow.prompt_lane"
uv run --no-project --with pyyaml python -c "import agentflow.lanes"
uv run --no-project --with pyyaml python -c "import agentflow.retro"
```

- [ ] **Step 5: Compare the moved code with the old file**

```bash
uv run --no-project --with pyyaml python -c "
import ast, subprocess
def parts(src, cls):
    out = {}
    for n in ast.parse(src).body:
        if isinstance(n, ast.ClassDef) and n.name == cls:
            out |= {f.name: ast.get_source_segment(src, f) for f in n.body if isinstance(f, ast.FunctionDef)}
        elif isinstance(n, ast.FunctionDef):
            out[n.name] = ast.get_source_segment(src, n)
        elif isinstance(n, (ast.Assign, ast.AnnAssign)):
            out[ast.unparse(n.targets[0] if isinstance(n, ast.Assign) else n.target)] = ast.get_source_segment(src, n)
    return out
old = parts(subprocess.run(['git', 'show', '068ccff4:agentflow/lanes.py'], capture_output=True, text=True, check=True).stdout, 'Executor')
new = parts(open('agentflow/brief_lane.py', encoding='utf-8').read(), 'StepBrief')
left = parts(open('agentflow/lanes.py', encoding='utf-8').read(), 'Executor')
print(len(new), sorted(k for k in new if new[k] != old.get(k)), sorted(set(new) & set(left)), sorted(set(old) - set(new) - set(left)), sorted(k for k in left if left[k] != old.get(k)))
"
```

Expected: `22 [] [] [] []` (13 methods, three functions and six constants; none changed, none defined twice, none lost, and nothing that stays in `lanes.py` changed). The script does not see comments after or between definitions, so also read them in:

Run: `git diff --color-moved=dimmed-zebra 068ccff4 -- agentflow/lanes.py`

- [ ] **Step 6: Run the affected tests**

They do not depend on each other, so they can run at the same time. Expected: all pass.

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agent_step.py --import-mode=prepend -q -k "brief or read_only or pin or self_contained or fresh or wrap_up"
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agent_step.py --import-mode=prepend -q -k "not (brief or read_only or pin or self_contained or fresh or wrap_up)"
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_refine.py agentflow/tests/test_cross_review_lane.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_lane.py --import-mode=prepend -q -k "brief or read_only or fresh or forced_review_edit"
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
```

- [ ] **Step 7: Check the security properties**

Use the `security-and-hardening` skill. Read all of `brief_lane.py` against the five properties of spec §Security and confirm each still holds in the moved code:

1. `_pin_ok` and `_load_pin` refuse a malformed or foreign pin; nothing repairs one.
2. `_ensure_brief` checks the flags of a rebuilt text, the digest and the path before it writes, and `_write_brief` writes only through `safeio`.
3. `_load_read_only` reads the session's own row, never the config.
4. `_guard_read_only` still counts `read_only_seen`.
5. `_read_only_edits_left` returns every named path when the start tree can't be read.

The review phase has the `security-auditor` agent read the whole file too, because the overlay's trigger is only the version line in `pack.py`.

- [ ] **Step 8: Leave the commit to the runner**

---

### Task 2: Docs, changelog and version bump

**Depends on:** Task 1

**Files:**
- Modify: `docs/large-files.md`, `ARCHITECTURES.md` (`:174`, `:283`), `CHANGELOG.md`, `pyproject.toml:7`, `agentflow/pack.py:27`
- Test: `agentflow/tests/test_packaging.py` (exists, unchanged)

**Interfaces:**
- Consumes: the final `lanes.py` of Task 1.
- Produces: nothing a later task uses.

- [ ] **Step 1: Recount `lanes.py` in `docs/large-files.md`**

Run: `wc -l agentflow/lanes.py agentflow/brief_lane.py`
Expected: `lanes.py` below 1515 (about 1,290), `brief_lane.py` under 1,000.

Put the real count `<N>` in the `lanes.py` row, move the row to its place (largest first; at about 1,290 that is between `module_queue.py` 1311 and `agents.py` 1273) and renumber the `#` column. After the header's sentence on issue 258, add: "`lanes.py` recounted again on 2026-12-23, after issue 259 moved the step's brief and read-only session methods into `brief_lane.py` (`<N>` lines)." Use the day of the build as the date.

- [ ] **Step 2: Update `ARCHITECTURES.md` §5**

- Directly after the `prompt_lane.py` row, add: `| | `brief_lane.py` | `StepBrief`, the `Executor` mixin that decides a fresh session's read-only setting and run brief, pins the brief, checks the pin before every call, and starts a fresh session when the pinned brief can't be given again. |`
- In the diagram's "Executor mixins" box, add ` · brief_lane` after `prompt_lane`.

- [ ] **Step 3: Bump the version**

Read `main`'s current version with `git show origin/main:agentflow/pack.py`. The new version is `3.102`, or the next minor past `main` if it moved on. Set it in `pyproject.toml` and in `ENGINE_VERSION`; change nothing else in `pack.py` and leave the pack's `version:` key alone.

In `CHANGELOG.md`, rename `## [Unreleased]` to `## [3.102] - <build date, YYYY-MM-DD>`, add a fresh, empty `## [Unreleased]` above it, and give the new version:

```markdown
### Changed

- `lanes.py`'s brief and read-only session methods moved into the `StepBrief` mixin (`brief_lane.py`) (no behaviour change).
```

- [ ] **Step 4: Verify**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_packaging.py --import-mode=prepend -q`
Expected: all pass.

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

Run: `git diff --stat 068ccff4 -- agentflow/tests/fixtures docs/feature-map.md agentflow/brief.py agentflow/guards.py .agentflow CLAUDE.md`
Expected: no output.

Run: `git diff 068ccff4 -- agentflow/pack.py`
Expected: only the `ENGINE_VERSION` line.

- [ ] **Step 5: Leave the commit to the runner**
