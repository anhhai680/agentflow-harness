# Issue 261: move the step's start baseline and finish bookkeeping out of `lanes.py` into a `StepOutput` mixin — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move ten `Executor` methods that record how a step starts and ends into a new mixin, `StepOutput`, with no behaviour change.

**Architecture:** `agentflow/step_output_lane.py` holds the mixin and `Executor` inherits it, so `lanes.py`, `bug_eval.py`, `flow_control.py` and `feature_lane.py` call the methods through the executor as before. The git reads and commits stay in `gitops.py`; the new module imports them by name.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, pytest via `uv`, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-issue-261.md` (§Design 1–4, §Boundaries, Decisions D1–D9). Read §Design before Task 1.

## Global Constraints

- Move methods, docstrings, comments and text word for word. Keep the order of checks, snapshots and events.
- `step_output_lane.py` never imports `lanes`, not even under `TYPE_CHECKING`. `lanes.py` keeps no alias of a moved name, and no import that only a test needs.
- The mixin's annotations get no value: a value would shadow the real attribute.
- Moving code that §Design 1 does not name, or extracting a rule from a moved method, needs a human: stop and ask.
- Do not edit `guards.py` or `gitops.py`, and do not change a guard, what counts as an outside edit, or a commit message.
- No new `# noqa`, `# type: ignore` or `# pragma: no cover`. `agentflow/tests/fixtures/explain/*.txt` and `agentflow/tests/fixtures/invariants/baseline.json` stay byte-identical.
- Of the existing tests, only `test_the_reconcile_commit_holds_only_the_artifact_even_unchecked` and its file's import line change.
- Never run the full suite locally. Never commit: the runner does.
- Line numbers are those of `068ccff4`. #259 and #260 may merge first, so read the current ones before editing.

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/step_output_lane.py` (new) | Records and checks the baseline a step starts from; records, commits or fails the step at its end | `StepOutput` (ten methods), `READ_ONLY_REVERT`, `Outcome` | `lanes.py`; `test_doubt_flow.py` patches two of its names |
| `agentflow/lanes.py` | `Executor` and the step lifecycle | unchanged; `Executor` gains the base `StepOutput` | as today |

No other engine module changes, apart from the version in `pack.py`.

## Review Focus

Ways a slip would reach a person, most likely first, each with what catches it. All of these tests exist already.

1. A moved guard, message or event that differs by a word: Task 1 Step 5 compares each method and the constant with the old file.
2. A stray file reaching the artifact commit of a fenced step when the tree checks miss it: `test_the_reconcile_commit_holds_only_the_artifact_even_unchecked` (Task 1 Step 1).
3. A resumed or approved step adopting a changed git state: `test_an_approval_never_adopts_a_changed_git_state` (Task 1 Step 6).
4. A guard failure raised from another mixin that no longer reaches `_fail` or `_uncommitted_forbidden`: `test_bug_eval_security.py` (Task 1 Step 6).
5. An import cycle that shows only when the new module loads first: Task 1 Step 4 loads each on its own.

---

### Task 1: Move the ten methods into `StepOutput`

**Depends on:** none

One task, because no alias is kept: the module, `Executor` and the test's patches change together or the test breaks.

**Files:**
- Create: `agentflow/step_output_lane.py`
- Modify: `agentflow/lanes.py`: imports `:21-73`, `READ_ONLY_REVERT` `:133`, the base list `:139-141`, methods `:1070-1140`, `:1198-1266` and `:1460-1515`
- Test: `agentflow/tests/test_doubt_flow.py:16` and `:602-604`

**Interfaces:**
- Consumes: `step_state.StepRun`, `step_state.mtime`, `step_state.violation_text`; what `Executor` provides (Step 2's annotations).
- Produces: `agentflow.step_output_lane.StepOutput` and `agentflow.step_output_lane.READ_ONLY_REVERT`.

- [x] **Step 1: Point the existing test at the new module**

Line 16 becomes `from agentflow import conditions, doubt, lanes, metrics, step_output_lane`. The two patch lines of `test_the_reconcile_commit_holds_only_the_artifact_even_unchecked` become three; its assertions do not change:

```python
monkeypatch.setattr(step_output_lane, "outside_only", lambda *_a, **_k: [])  # every tree check blinded
monkeypatch.setattr(step_output_lane, "git_state_changes", lambda *_a, **_k: [])
monkeypatch.setattr(lanes, "git_state_changes", lambda *_a, **_k: [])  # the check in `_call`
```

Run: `uv run --no-project --with pyyaml --with pytest pytest "agentflow/tests/test_doubt_flow.py::test_the_reconcile_commit_holds_only_the_artifact_even_unchecked" --import-mode=prepend -q`
Expected: a collection error, `ImportError: cannot import name 'step_output_lane' from 'agentflow'`.

- [x] **Step 2: Create `agentflow/step_output_lane.py`**

Laid out as `prompt_lane.py`:

- A short module docstring, as spec §Design 1 describes it, then `from __future__ import annotations` and the imports below.
- `Outcome = Literal["done", "skipped", "stopped"]` and `READ_ONLY_REVERT`, word for word.
- `class StepOutput` with a one-line docstring, then these annotations, with a comment that they are annotations only: `cfg: Config`, `run: Run`, `ctx: Ctx`, `worktree: Path`, `_fenced: Callable[[Step, str], bool]`, `_forbid: Callable[[StepRun], list[str]]`, `_values: Callable[[StepRun], dict[str, str]]`.
- The ten methods in today's order: `_finish`, `_record_output`, `_remember_code_map`, `_remember_lessons_cited`, `_outside_output`, `_reconcile_start`, `_fail`, `_uncommitted_forbidden`, `_baseline`, `_since_step_started`.

Imports at the top of the file:

| Needed at run time | From |
|---|---|
| `os`, `Literal`, `TYPE_CHECKING` | stdlib |
| `backlog_file`, `backlog_writes`, `step_state`, `vuln` | `agentflow` |
| `RUNNER_COMMITS`, `runner_head` | `agentflow.commit_checks` |
| `fmt` | `agentflow.conditions` |
| `current_refine`, `refine_note_block`, `refine_subject` | `agentflow.flow_control` |
| `CommitRejected`, `GitError`, `NothingToCommit`, `commit`, `commit_artifact`, `commits_between`, `git_state_changes`, `head`, `outside_only`, `reconcile_baseline`, `shown` | `agentflow.gitops` |
| `Violation`, `changed_paths`, `path_matches`, `snapshot` | `agentflow.guards` |
| `raise_hitl` | `agentflow.hitl` |

`Callable`, `Path`, `Ctx`, `Config`, `Step`, `StepResult` (`agentflow.hitl`), `Run` and `StepRun` are used only in annotations, so they go under `TYPE_CHECKING`.

- [x] **Step 3: Clean up `lanes.py`**

- Delete the ten methods, `READ_ONLY_REVERT` and the comment `# -- event log`.
- Add `from agentflow.step_output_lane import StepOutput`, and `StepOutput` as the last base of `Executor`.
- Remove the imports left unused. At `068ccff4` they are `os`, `backlog_file`, `backlog_writes`, `RUNNER_COMMITS`, `refine_subject`, `CommitRejected`, `NothingToCommit`, `commit`, `commit_artifact`, `commits_between`, `outside_only`, `reconcile_baseline`, `shown` and `path_matches`; `ruff` has the last word.
- Keep `_fenced`, `_forbid`, `_stop`, `_read_only_edits_left` and the tree check in `_call` (`:740`), with the import of `git_state_changes` it uses. Keep `Outcome`: `pipeline.py` imports it.

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

- [x] **Step 4: Load each module on its own**

Two separate commands; each prints nothing and exits 0:

```bash
uv run --no-project --with pyyaml python -c "import agentflow.step_output_lane"
uv run --no-project --with pyyaml python -c "import agentflow.lanes"
```

- [x] **Step 5: Compare the moved code with the old file (security check)**

The moved methods hold guard checks, so prove they did not change. `HEAD` is still the commit before this task, because the runner commits after it.

```bash
uv run --no-project --with pyyaml python -c "
import ast, subprocess
def parts(src, cls):
    top = ast.parse(src).body
    body = next(n for n in top if isinstance(n, ast.ClassDef) and n.name == cls).body
    found = {n.name: ast.get_source_segment(src, n) for n in body if isinstance(n, ast.FunctionDef)}
    found.update({n.targets[0].id: ast.get_source_segment(src, n) for n in top if isinstance(n, ast.Assign)})
    return found
old = parts(subprocess.run(['git', 'show', 'HEAD:agentflow/lanes.py'], capture_output=True, text=True, check=True).stdout, 'Executor')
new = parts(open('agentflow/step_output_lane.py', encoding='utf-8').read(), 'StepOutput')
left = parts(open('agentflow/lanes.py', encoding='utf-8').read(), 'Executor')
print(len(new), sorted(k for k in new if new[k] != old.get(k)), sorted(set(new) & set(left)), sorted(set(old) - set(new) - set(left)))
"
```

Expected: `12 [] ['Outcome'] []` (ten methods, `READ_ONLY_REVERT` and `Outcome`; none changed; only `Outcome` in both files; none lost).

- [x] **Step 6: Run the affected tests**

They do not depend on each other, so run them at the same time. Expected: all pass, the test of Step 1 included.

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agent_step.py -k "gate or fix or cap or budget" --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agent_step.py -k "not (gate or fix or cap or budget)" --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doubt_flow.py -k "reconcile" --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doubt_flow.py -k "not reconcile" --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_bug_eval_security.py agentflow/tests/test_hardening.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_lane.py -k "read_only or forced_review or parking_runs or parked or resume or override" --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
```

- [x] **Step 7: Leave the commit to the runner**

---

### Task 2: Docs, changelog and version bump

**Depends on:** Task 1

**Files:**
- Modify: `docs/large-files.md`, `ARCHITECTURES.md` (`:174`, `:283`), `CHANGELOG.md`, `pyproject.toml:7`, `agentflow/pack.py:27`
- Test: `agentflow/tests/test_packaging.py` (exists, unchanged)

**Interfaces:**
- Consumes: the final `lanes.py` of Task 1.
- Produces: nothing a later task uses.

- [x] **Step 1: Recount `lanes.py` in `docs/large-files.md`**

Run: `wc -l agentflow/lanes.py agentflow/step_output_lane.py`
Expected: `lanes.py` about 200 lines shorter than before (about 1,315 from 1515), the new file about 240.

Put the real count `<N>` in the `lanes.py` row, move the row to its place (largest first; at 1,315 that is between `graph.js` 1334 and `module_queue.py` 1311) and renumber the `#` column. After the header's sentence on issue 258, add: "`lanes.py` recounted again on `<build date>`, after issue 261 moved the step's start-baseline and finish methods into `step_output_lane.py` (`<N>` lines)." Write the date as YYYY-MM-DD, without backticks.

If #259 and #260 are in the branch and `<N>` is 1,000 or less, drop the row instead and end the sentence with "(`<N>` lines, so it has no row)".

- [x] **Step 2: Update `ARCHITECTURES.md` §5**

- Directly after the `prompt_lane.py` row (or after the last step mixin's row, if #259 or #260 added one), add: `| | `step_output_lane.py` | `StepOutput`, the `Executor` mixin that records and checks the baseline a step starts from (also after a resume, and for a fenced step), and ends the step: the output check, the commit, the backlog record, the code map and cited lessons, or the guard failure. |`
- In the diagram's "Executor mixins" box, add ` · step_output_lane` at the end of the list.

- [x] **Step 3: Bump the version**

Read `main`'s current version with `git show origin/main:agentflow/pack.py`. The new version is `3.102`, or the next minor past `main` if it moved on. Set it in `pyproject.toml` and in `ENGINE_VERSION`; change nothing else in `pack.py` and leave the pack's `version:` key alone.

In `CHANGELOG.md`, rename `## [Unreleased]` to `## [3.102] - <build date, YYYY-MM-DD>`, add a fresh, empty `## [Unreleased]` above it, and give the new version:

```markdown
### Changed

- `lanes.py`'s start-baseline and finish methods moved into the `StepOutput` mixin (`step_output_lane.py`) (no behaviour change).
```

- [x] **Step 4: Verify**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_packaging.py --import-mode=prepend -q`
Expected: all pass.

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

Run: `git diff --stat origin/main... -- agentflow/tests/fixtures docs/feature-map.md agentflow/guards.py agentflow/gitops.py`
Expected: no output.

Run: `git diff HEAD -- agentflow/pack.py`
Expected: only the `ENGINE_VERSION` line. `pack.py` is on the security overlay's list, so the review checks this too.

- [x] **Step 5: Leave the commit to the runner**
