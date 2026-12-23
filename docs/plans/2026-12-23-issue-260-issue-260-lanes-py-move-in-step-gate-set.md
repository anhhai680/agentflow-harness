# Issue 260: move the in-step gate methods out of `lanes.py` into a `StepGates` mixin — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the 11 `Executor` methods that run and settle a step's gates into a new mixin, `StepGates`, and make the tier rules three pure functions, with no behaviour change.

**Architecture:** `agentflow/gate_tier.py` holds the decisions as pure functions; `agentflow/step_gates_lane.py` holds the mixin, which does the git and snapshot reads. `Executor` inherits the mixin, so every caller works as before. The rules come first and are used in place in `lanes.py`; then the methods move.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, pytest via `uv`, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-issue-260.md` (§Design 1–5, §Boundaries, Decisions D1–D10). Read §Design before Task 1.

## Global Constraints

- Move methods, docstrings and comments word for word, apart from the bodies of `_gate_tier` and `_ci_scope`.
- Keep the order of the reads: a fix session that names its paths asks neither `_ci_tier` nor git, and only a step that needs the diff since its start commit runs that diff.
- Neither new module imports `lanes`, not even under `TYPE_CHECKING`. `lanes.py` keeps no alias of a moved name.
- `gate_tier.py` reads no file, git, clock or `gh`, emits no event and does not change its arguments.
- The mixin's annotations get no value: a value would shadow the real attribute.
- Moving code that spec §Design 1 does not name (`_ci_tier` included), or changing which gates run, their tier, order or timeouts, needs a human: stop and ask.
- `flow_control.py`, `graph_lane.py`, `gates.py`, `gate_registry.py` and `docs/feature-map.md` do not change.
- No new `# noqa`, `# type: ignore` or `# pragma: no cover`. `agentflow/tests/fixtures/explain/*.txt` and `agentflow/tests/fixtures/invariants/baseline.json` stay byte-identical.
- Of the existing tests, only `test_gate_timeout.py` changes: its eight patches and its import line.
- Never run the full suite locally. Never commit: the runner does.
- Line numbers are those of `068ccff4`, this run's fork commit. Read the current ones before editing.

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/gate_tier.py` (new) | Pure: which tier a step's gates run at, and what the verify step's affected tier covers when CI is the evidence | `fix_paths`, `choose`, `ci_scope` | `lanes.py` in Task 1, `step_gates_lane.py` from Task 2 |
| `agentflow/step_gates_lane.py` (new) | Runs a step's gates and doc checks, the failed-first fix round and the retry of a timed-out gate; does the reads the rules need | `StepGates` (11 methods), `TIMEOUT_POLL_S` | `lanes.py`; `test_gate_timeout.py` patches `TIMEOUT_POLL_S` |
| `agentflow/lanes.py` | `Executor` and the step lifecycle | unchanged; `Executor` gains the base `StepGates` | as today |
| `agentflow/tests/test_gate_tier.py` (new) | Unit tests of the three rules; builds no `Executor` | – | – |

`ci_lane.py` changes in one comment and `pack.py` in the version only.

## Review Focus

Ways a slip would reach a person, most likely first, each with what catches it.

1. A moved method that differs by a word, so a gate runs, waits or is reported differently: Task 2 Step 6 compares each method's source with the old file.
2. A path with an unusual character (`\r`, U+2028) in `ci_fix_paths`, which must stay one path (only `\n` separates paths): `test_fix_paths_splits_on_newlines_only` (Task 1).
3. A changed test file that also imports a changed file, which is listed twice today and must stay so: `test_ci_scope_repeats_a_source_that_also_changed` (Task 1).
4. A CI tier that carries no paths, which must still win over the step's own tier (the test is `is not None`): the `choose` cases of Task 1.
5. An import cycle that shows only when one module loads first: Task 2 Step 5 loads each on its own.

---

### Task 1: The tier rules as pure functions in `gate_tier.py`

**Depends on:** none

`lanes.py` uses the rules in this task already: `test_invariants.py` fails on an engine module that nothing imports.

**Files:**
- Create: `agentflow/gate_tier.py`
- Modify: `agentflow/lanes.py`: the import at `:34`, the bodies of `_gate_tier` (`:967-975`) and `_ci_scope` (`:994-996`)
- Test: `agentflow/tests/test_gate_tier.py` (new)

**Interfaces:**
- Consumes: `ci_evidence.untested(changed: Sequence[str], patterns: Sequence[str]) -> list[str]`.
- Produces:
  - `fix_paths(extra: Mapping[str, str]) -> list[str]`
  - `choose(fix: list[str], ci_tier: dict | None, step_tier: str, start_head: str) -> dict | None`
  - `ci_scope(changed: Sequence[str], edges: Sequence[tuple[str, str]], patterns: Sequence[str]) -> tuple[list[str], list[str]]`

- [x] **Step 1: Write the failing tests**

```python
"""The tier a step's gates run at, and the verify step's scope when CI is the evidence (issue 260)."""
from __future__ import annotations

import pytest

from agentflow import gate_tier

FULL = {"tier": "full", "changed": ()}
CI = {"tier": "affected", "changed": ["ci.py"]}
TESTS = ["tests/**"]


@pytest.mark.parametrize("extra", [{}, {"ci_fix_paths": ""}])
def test_fix_paths_without_paths_is_empty(extra):
    assert gate_tier.fix_paths(extra) == []


def test_fix_paths_drops_blank_lines_and_keeps_the_order():
    assert gate_tier.fix_paths({"ci_fix_paths": "\nb.py\n\na.py\n"}) == ["b.py", "a.py"]


def test_fix_paths_splits_on_newlines_only():
    assert gate_tier.fix_paths({"ci_fix_paths": "a\r.py\nb\u2028.py"}) == ["a\r.py", "b\u2028.py"]


@pytest.mark.parametrize("ci_tier", [None, CI])
@pytest.mark.parametrize("step_tier", ["affected", "full"])
def test_choose_fix_paths_win(ci_tier, step_tier):
    assert gate_tier.choose(["a.py"], ci_tier, step_tier, "abc") == {"tier": "affected", "changed": ["a.py"]}


@pytest.mark.parametrize("ci_tier", [CI, FULL, {}])
@pytest.mark.parametrize("step_tier", ["affected", "full"])
def test_choose_a_ci_tier_wins_over_the_steps_own(ci_tier, step_tier):
    assert gate_tier.choose([], ci_tier, step_tier, "abc") is ci_tier


def test_choose_a_full_step_is_full():
    assert gate_tier.choose([], None, "full", "abc") == FULL


def test_choose_an_affected_step_without_a_start_commit_is_full():
    assert gate_tier.choose([], None, "affected", "") == FULL


def test_choose_an_affected_step_with_a_start_commit_leaves_the_diff_to_the_caller():
    assert gate_tier.choose([], None, "affected", "abc") is None


def test_ci_scope_adds_each_test_file_once_after_the_changed_paths():
    edges = [("tests/test_b.py", "b.py"), ("tests/test_a.py", "a.py"), ("tests/test_b.py", "a.py")]
    paths, _ = gate_tier.ci_scope(["a.py", "b.py"], edges, TESTS)
    assert paths == ["a.py", "b.py", "tests/test_b.py", "tests/test_a.py"]


def test_ci_scope_repeats_a_source_that_also_changed():
    paths, _ = gate_tier.ci_scope(["tests/test_a.py", "a.py"], [("tests/test_a.py", "a.py")], TESTS)
    assert paths == ["tests/test_a.py", "a.py", "tests/test_a.py"]


def test_ci_scope_a_path_an_edge_ends_at_is_not_untested():
    assert gate_tier.ci_scope(["a.py"], [("tests/test_a.py", "a.py")], TESTS)[1] == []


def test_ci_scope_a_path_a_pattern_matches_is_not_untested():
    assert gate_tier.ci_scope(["tests/test_a.py"], [], TESTS)[1] == []


def test_ci_scope_any_other_changed_path_is_untested():
    changed = ["a.py", "c.py", "tests/test_x.py", "b.md"]
    assert gate_tier.ci_scope(changed, [("tests/test_a.py", "a.py")], TESTS)[1] == ["c.py", "b.md"]


def test_ci_scope_without_patterns_leaves_nothing_untested():
    assert gate_tier.ci_scope(["a.py"], [], []) == (["a.py"], [])


def test_ci_scope_does_not_change_its_arguments():
    changed, edges, patterns = ["a.py", "c.py"], [("tests/test_a.py", "a.py")], ["tests/**"]
    gate_tier.ci_scope(changed, edges, patterns)
    assert (changed, edges, patterns) == (["a.py", "c.py"], [("tests/test_a.py", "a.py")], ["tests/**"])
```

- [x] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gate_tier.py --import-mode=prepend -q`
Expected: a collection error, `ImportError: cannot import name 'gate_tier' from 'agentflow'`.

- [x] **Step 3: Create `agentflow/gate_tier.py`**

A short module docstring, then the three functions with the signatures and docstrings of spec §Design 2. The conditions are today's, from `lanes.py:967-975` and `:994-996`. Split on `"\n"`, not `splitlines()`. The only engine import is `from agentflow import ci_evidence`; `Mapping` and `Sequence` come from `collections.abc`.

- [x] **Step 4: Call the rules from `lanes.py`**

- `_gate_tier`: keep the signature and docstring; the body is the one in spec §Design 2.
- `_ci_scope`: keep everything up to and including the `edges = …` line, with its `# type: ignore` (Task 2 removes it); then `return gate_tier.ci_scope(changed, edges, patterns)`.
- In the import at `:34`, `gate_tier` replaces `ci_evidence`, which `lanes.py` no longer uses.

The file must not grow (`check-loc` hook): it gets a few lines shorter.

- [x] **Step 5: Run the tests and lint**

The test commands can run at the same time. Expected: all pass.

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gate_tier.py agentflow/tests/test_verify_ci.py agentflow/tests/test_ci_evidence_lane.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
```

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

- [x] **Step 6: Leave the commit to the runner**

---

### Task 2: Move the methods into `StepGates`

**Depends on:** Task 1

One task, because no alias is kept: the module, `Executor` and the test's patches change together.

**Files:**
- Create: `agentflow/step_gates_lane.py`
- Modify: `agentflow/lanes.py`: imports `:21-73`, `TIMEOUT_POLL_S` `:78`, `_seconds` `:128-130`, the base list `:139-141`, methods `:862-1068`
- Modify: `agentflow/ci_lane.py:520` (comment)
- Test: `agentflow/tests/test_gate_timeout.py:12` and its eight patches (`:39`, `:53`, `:71`, `:108`, `:126`, `:155`, `:165`, `:176`)

**Interfaces:**
- Consumes: Task 1's three functions, called through the module (`gate_tier.choose`).
- Produces: `agentflow.step_gates_lane.StepGates` and `agentflow.step_gates_lane.TIMEOUT_POLL_S` (10.0).

- [x] **Step 1: Point the existing tests at the new module**

`test_gate_timeout.py:12` becomes `from agentflow import autonomy, gate_registry, run_control, step_gates_lane`. Each of the eight patches becomes `monkeypatch.setattr(step_gates_lane, "TIMEOUT_POLL_S", 0.05)`. Change nothing else in the file.

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gate_timeout.py --import-mode=prepend -q`
Expected: a collection error, `ImportError: cannot import name 'step_gates_lane' from 'agentflow'`.

- [x] **Step 2: Create `agentflow/step_gates_lane.py`**

- A short module docstring, as spec §Design 1 describes it.
- `TIMEOUT_POLL_S` with its comment, and `_seconds`, word for word.
- `class StepGates` with a one-line docstring, then the annotations of the §Design 1 table, laid out as in `prompt_lane.py:39-53`: `cfg`, `run`, `worktree`, `_stop`, `_gate_report`, `_ci_tier`, `_test_edges`.
- The 11 methods in today's order, `_failed_gates` to `_failed_first`, with the `# -- G2` comment between `_last_fix_gates` and `_full_failures`. The only edit: in `_ci_scope`, the last two lines become `return gate_tier.ci_scope(changed, self._test_edges(changed, patterns), patterns)`, with no `# type: ignore`.

Imports at the top of the file:

| Needed at run time | From |
|---|---|
| `subprocess`, `time` | stdlib |
| `gate_registry`, `gate_report`, `gate_tier`, `verification` | `agentflow` |
| `gate_timeout_s` | `agentflow.config` |
| `halted` | `agentflow.flow_control` |
| `gates_ok`, `record_results`, `run_doc_checks`, `run_gates_reusing`, `resolve as resolve_gates` | `agentflow.gates` |
| `GitError`, `changed_since` | `agentflow.gitops` |
| `HARDENED`, `changed_paths`, `snapshot` | `agentflow.guards` |

`Callable`, `Sequence`, `Path`, `Config`, `Step`, `GateResult`, `Run` and `StepRun` are used only in annotations; with `from __future__ import annotations` they may sit under `TYPE_CHECKING`.

Security check (untrusted repository content): `_tracked_paths` moves unchanged, so git still gets an argument list with `HARDENED`, no shell, and `-z` output split on NUL.

- [x] **Step 3: Clean up `lanes.py` and the stale comment**

- Delete the 11 methods, the `# -- G2` comment, `TIMEOUT_POLL_S` and `_seconds`. `HOLD_POLL_S`, `HOLD_SLACK_S`, `_loop`, `_stop` and `_finish` stay.
- Add `from agentflow.step_gates_lane import StepGates`, and `StepGates` as the last base of `Executor`, after `StepPrompts`.
- Remove the imports left unused; `ruff` names them. Expect ten: `gate_registry`, `gate_tier`, `gate_timeout_s`, `gates_ok`, `record_results`, `run_doc_checks`, `run_gates_reusing`, `resolve_gates`, `changed_since`, `HARDENED`. `gate_report` stays: `_loop` reads `MAX_FAILED_SHOWN`.
- In the comment at `ci_lane.py:520`, `lanes._gate_tier` becomes `StepGates._gate_tier`.

- [x] **Step 4: Lint**

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

- [x] **Step 5: Load each module on its own**

Six separate commands; each prints nothing and exits 0:

```bash
uv run --no-project --with pyyaml python -c "import agentflow.step_gates_lane"
uv run --no-project --with pyyaml python -c "import agentflow.gate_tier"
uv run --no-project --with pyyaml python -c "import agentflow.lanes"
uv run --no-project --with pyyaml python -c "import agentflow.graph_lane"
uv run --no-project --with pyyaml python -c "import agentflow.flow_control"
uv run --no-project --with pyyaml python -c "import agentflow.autonomy"
```

- [x] **Step 6: Compare the moved code with the old file**

```bash
uv run --no-project --with pyyaml python -c "
import ast, subprocess
def functions(src, cls):
    tree = ast.parse(src)
    body = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls).body
    return {n.name: ast.get_source_segment(src, n) for n in [*tree.body, *body] if isinstance(n, ast.FunctionDef)}
old = functions(subprocess.run(['git', 'show', '068ccff4:agentflow/lanes.py'], capture_output=True, text=True, check=True).stdout, 'Executor')
new = functions(open('agentflow/step_gates_lane.py', encoding='utf-8').read(), 'StepGates')
left = functions(open('agentflow/lanes.py', encoding='utf-8').read(), 'Executor')
print(len(new), sorted(k for k in new if new[k] != old.get(k)), sorted(set(new) & set(left)), sorted(set(old) - set(new) - set(left)))
"
```

Expected: `12 ['_ci_scope', '_gate_tier'] [] []` (the 11 methods and `_seconds`; two changed, none defined twice, none lost). Then read the diff to check the docstrings of those two, `TIMEOUT_POLL_S` and the `# -- G2` comment word for word.

- [x] **Step 7: Run the affected tests**

They do not depend on each other, so they can run at the same time. Expected: all pass.

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gate_tier.py agentflow/tests/test_gate_timeout.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_verify_ci.py agentflow/tests/test_ci_evidence_lane.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agent_step.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_lane.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
```

- [x] **Step 8: Leave the commit to the runner**

---

### Task 3: Docs, changelog and version bump

**Depends on:** Task 2

**Files:**
- Modify: `docs/large-files.md`, `ARCHITECTURES.md` (`:174`, `:283`), `CHANGELOG.md`, `pyproject.toml:7`, `agentflow/pack.py:27`
- Test: `agentflow/tests/test_packaging.py` (exists, unchanged)

**Interfaces:**
- Consumes: the final `lanes.py` of Task 2.
- Produces: nothing a later task uses.

- [x] **Step 1: Recount `lanes.py` in `docs/large-files.md`**

Run: `wc -l agentflow/lanes.py agentflow/step_gates_lane.py agentflow/gate_tier.py`
Expected: `lanes.py` below 1515 (about 1,300), the other two under 1,000.

Put the real count `<N>` in the `lanes.py` row, move the row to its place (largest first; at about 1,300 that is near `module_queue.py` 1311 and `agents.py` 1273) and renumber the `#` column. After the header's sentence on issue 258, add: "`lanes.py` recounted again on <build date>, after issue 260 moved the in-step gate methods into `step_gates_lane.py` (<N> lines)."

- [x] **Step 2: Update `ARCHITECTURES.md` §5**

Directly after the `prompt_lane.py` row, add:

```markdown
| | `step_gates_lane.py` | `StepGates`, the `Executor` mixin that runs a step's gates and doc checks: the tier, the failed-first fix round, and the one retry of a timed-out gate after it waited for the others. |
| | `gate_tier.py` | Pure: which tier a step's gates run at, and the paths the verify step's affected tier covers when CI is the evidence. `step_gates_lane.py` does the reads. |
```

In the diagram's "Executor mixins" box, add ` · step_gates_lane` after `prompt_lane`.

- [x] **Step 3: Bump the version**

Read `main`'s current version with `git show origin/main:agentflow/pack.py`. The new version is `3.102`, or the next minor past `main` if it moved on. Set it in `pyproject.toml` and in `ENGINE_VERSION`; change nothing else in `pack.py` and leave the pack's `version:` key alone.

In `CHANGELOG.md`, rename `## [Unreleased]` to `## [3.102] - <build date, YYYY-MM-DD>`, add a fresh, empty `## [Unreleased]` above it, and give the new version:

```markdown
### Changed

- `lanes.py`'s in-step gate methods moved into the `StepGates` mixin (`step_gates_lane.py`), and the tier rules into `gate_tier.py` (no behaviour change).
```

- [x] **Step 4: Verify**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_packaging.py --import-mode=prepend -q`
Expected: all pass.

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

Run: `git diff --stat 068ccff4 -- agentflow/tests/fixtures docs/feature-map.md agentflow/flow_control.py agentflow/graph_lane.py agentflow/gates.py agentflow/gate_registry.py`
Expected: no output.

Run: `git diff 068ccff4 -- agentflow/pack.py`
Expected: only the `ENGINE_VERSION` line. `pack.py` is on the security overlay's list, so the review checks this too.

- [x] **Step 5: Leave the commit to the runner**
