# Spec: `lanes.py` moves the step's start baseline and finish bookkeeping into a `StepOutput` mixin — V1

Status: proposed

**Depends on:** issue-256

Module `issue-261`, from GitHub issue #261 (candidate 6 of 7 of an architecture review of `agentflow/lanes.py`, issues
#256–#262). It is a **pure move**: no behaviour, guard, commit message, event, command, flag or config key changes. The
human's answer to the one idea question (q1) is settled and recorded as D1. D2–D9 are derived from the issue, the specs
of #256 and #258, and the code at `068ccff4`, where #256, #257, #258 and #262 have merged. Line numbers are from that
commit; the issue's own are older.

In short:

- Today ten methods of `Executor` in `agentflow/lanes.py` (1,515 lines) keep the git-state records of how a step starts
  and how it ends.
- After this change they are methods of a new mixin, `StepOutput`, in `agentflow/step_output_lane.py`. `Executor`
  inherits them, so every caller works as before.
- One existing test changes, because it patches two names these methods call.
- In a trial move in a scratch copy, `lanes.py` fell to 1,315 lines and the new module came to about 240. These are
  measurements of a trial, not targets (D6).

## Objective

**Who benefits:** contributors (and the agents of later runs) who change what a step starts from, or what happens when
it finishes or fails. That code sits in one file, apart from the loop that runs the agent.

**What "done" means:** the ten methods are defined once, in `StepOutput`; the existing tests pass with only the patch
lines of one test changed; the golden `explain` files and the invariants baseline are byte-identical.

## Assumptions

1. #259 and #260 are being built at the same time and either may merge first. The build reads the line numbers again
   before it edits. The annotations of §Design 1 still hold: they name what `Executor` provides, not where.
2. No pack, prompt or skill names a moved method: a pack is config only (CLAUDE.md, "What this repository is").

## Design

### 1. New module `agentflow/step_output_lane.py`

A short module docstring says what the mixin does: it records and checks the baseline a step starts from, and it records,
commits or fails the step at its end.

**Constant**, moved word for word, because only `_fail` uses it (D3): `READ_ONLY_REVERT`.

**`Outcome`**: the module defines `Outcome = Literal["done", "skipped", "stopped"]` itself, as `sync_lane.py:79` does.
`lanes.py` keeps its own, which `pipeline.py` imports.

**`class StepOutput`**, with these methods in today's order. Names, signatures, docstrings, comments and bodies do not
change:

| Group | Methods | Today in `lanes.py` |
|---|---|---|
| Finish | `_finish`, `_record_output`, `_remember_code_map`, `_remember_lessons_cited` | `:1070`–`:1140` |
| Fence and reconcile start | `_outside_output`, `_reconcile_start` | `:1198`–`:1253` |
| Failure | `_fail` | `:1255`–`:1266` |
| Start baseline | `_uncommitted_forbidden`, `_baseline`, `_since_step_started` | `:1460`–`:1515` |

**Annotations.** The class declares what it relies on, as `StepPrompts` does (`prompt_lane.py:39`). They are annotations
only and get no value, so they never shadow the real attribute:

| Annotation | Provided by |
|---|---|
| `cfg: Config`, `run: Run`, `ctx: Ctx`, `worktree: Path` | `Executor` |
| `_fenced: Callable[[Step, str], bool]` | `Executor` |
| `_forbid: Callable[[StepRun], list[str]]` | `Executor` |
| `_values: Callable[[StepRun], dict[str, str]]` | `prompt_lane.StepPrompts` |

**Imports** are at the top of the file and hold only what the moved code uses. Names used only in annotations may sit
under `TYPE_CHECKING`. The functions a test patches (`outside_only`, `git_state_changes`) are imported by name from
`gitops`, as `lanes.py` does today, so they can be patched on this module. The module never imports `lanes`, not even
under `TYPE_CHECKING`.

### 2. `agentflow/lanes.py`

- Delete the ten methods, `READ_ONLY_REVERT` and the comment `# -- event log`, which then heads nothing. Import
  `StepOutput` and add it at the end of `Executor`'s base list. No other base defines any of the ten names, so the
  position changes nothing.
- Remove the imports the move leaves unused; `ruff` names them. In the trial they were `os`, `backlog_file`,
  `backlog_writes`, `RUNNER_COMMITS`, `refine_subject`, `CommitRejected`, `NothingToCommit`, `commit`,
  `commit_artifact`, `commits_between`, `outside_only`, `reconcile_baseline`, `shown` and `path_matches`. If #260 has
  merged, `GitError` may be unused too. Do not keep an import for a test's sake.
- **These stay on `Executor`:** `_fenced`, `_forbid`, `_stop`, `_read_only_edits_left`, and the tree check in `_call`
  (`:740`). `lanes.py` therefore keeps its import of `git_state_changes`.

No other engine module changes. `bug_eval.py`, `flow_control.py` and `feature_lane.py` reach the moved methods through
the executor.

### 3. Tests

One existing test changes: `test_the_reconcile_commit_holds_only_the_artifact_even_unchecked`
(`test_doubt_flow.py:602`). `git_state_changes` now has a caller in each module, so the test has three patch lines (D1):

```python
monkeypatch.setattr(step_output_lane, "outside_only", lambda *_a, **_k: [])  # every tree check blinded
monkeypatch.setattr(step_output_lane, "git_state_changes", lambda *_a, **_k: [])
monkeypatch.setattr(lanes, "git_state_changes", lambda *_a, **_k: [])  # the check in `_call`
```

The file's import line gains `step_output_lane`. The assertions do not change. No other test patches a name that only
the moved methods use.

No new test is needed: nothing new is decided, and existing tests already run each group with the fake agent (§Testing
strategy).

### 4. Docs, version and changelog

- `docs/large-files.md`: the `lanes.py` row shows the new `wc -l` count and moves to its place in the order (largest
  first, with the `#` column renumbered). The header sentence records the recount after issue 261. This move alone
  leaves the file over 1,000 lines, so the row stays. If #259 and #260 have both merged first, the file may fall under
  1,000 lines; the row is then dropped, as the issue asks (D7).
- `ARCHITECTURES.md` §5 module map: a row under **Agent step**, after the rows of the other step mixins:
  `step_output_lane.py` — "`StepOutput`, the `Executor` mixin that records and checks the baseline a step starts from
  (also after a resume, and for a fenced step), and ends the step: the output check, the commit, the backlog record, the
  code map and cited lessons, or the guard failure." The "Executor mixins" box of the diagram gains `step_output_lane`.
- `CHANGELOG.md`: one `Changed` line: "`lanes.py`'s start-baseline and finish methods moved into the `StepOutput` mixin
  (`step_output_lane.py`) (no behaviour change)." Then the version bump per CLAUDE.md: `3.101` → `3.102` in
  `pyproject.toml` and `pack.ENGINE_VERSION`, or past `main` if it moved on. #259 and #260 bump too, so a second bump is
  likely.
- Unchanged: `docs/feature-map.md`, playbook §14 (no config key) and `pack_fix.py` (no text in `agentflow/prompts/`
  changes).

## Contracts

- **Provided:** `agentflow.step_output_lane.StepOutput`, for `Executor` only.
- **Needed:** `step_state` (`StepRun`, `mtime`, `violation_text`) from #256, and the attributes in the table of
  §Design 1. All are unchanged.
- There is no route, message or stored model. The events `progress_not_updated`, `step_committed`, `step_finished`,
  `code_noted`, `lesson_cited`, `reconcile_baseline`, `guard_tripped` and `step_rebased` keep their fields, text and
  order.

## Commands

The commands do not depend on each other, so run them at the same time. The two slow files are each split with `-k` into
a part and its complement, which together run every test of the file.

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agent_step.py -k "gate or fix or cap or budget" --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agent_step.py -k "not (gate or fix or cap or budget)" --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doubt_flow.py -k "reconcile" --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doubt_flow.py -k "not reconcile" --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_bug_eval_security.py agentflow/tests/test_hardening.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_lane.py -k "read_only or forced_review or parking_runs or parked or resume or override" --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uv run --no-project --with pyyaml python -c "import agentflow.step_output_lane"
uvx ruff@0.17.4 check .
wc -l agentflow/lanes.py agentflow/step_output_lane.py
```

## Project structure

- New: `agentflow/step_output_lane.py`.
- Edited, code: `agentflow/lanes.py`, `agentflow/pack.py` (the version only).
- Edited, tests: `agentflow/tests/test_doubt_flow.py` (one import, the patches of one test).
- Edited, docs and version: `docs/large-files.md`, `ARCHITECTURES.md`, `CHANGELOG.md`, `pyproject.toml`.

`pack.py` is on CLAUDE.md's security overlay list, so the overlay applies to the plan and the review, though only its
version line changes. The moved code also carries guard checks, so the review compares each moved body with the original.

## Code style

As `prompt_lane.py`: a module docstring, `from __future__ import annotations`, type-only imports under `TYPE_CHECKING`,
then the class with its annotations before its methods.

## Testing strategy

- The existing whole-step tests check that behaviour did not change: `test_agent_step.py` (finish, code map, cited
  lessons, resume, read-only edits), `test_doubt_flow.py` (fence and reconcile), `test_bug_eval_security.py` (`_fail` and
  `_uncommitted_forbidden` from another mixin), `test_hardening.py`, and the rebase tests of `test_feature_lane.py`.
- The changed test is checked by its own assertions: with every tree check blinded, the commit still holds only the
  artifact.
- The `import` command checks that the module loads on its own, with no cycle through `lanes`.
- Locally: the commands above. The full suite runs in CI only.

## Boundaries

- **Always:** move methods, docstrings, comments and text word for word; keep the order of checks, snapshots and events;
  read the current line numbers before editing.
- **Ask first:** moving any code that §Design 1 does not name; extracting a rule from a moved method.
- **Never:** change a guard, what counts as an outside edit, or a commit message; edit `guards.py` or `gitops.py`; import
  `lanes` from `step_output_lane.py`; keep an alias of a moved name in `lanes.py`; give an annotation of the mixin a
  value; add a `# noqa`, `# type: ignore` or `# pragma: no cover`; edit the `explain` goldens or the invariants baseline.

## Success criteria

- [ ] `agentflow/step_output_lane.py` defines `StepOutput` with the ten methods, and `READ_ONLY_REVERT`; it does not
      import `lanes` and is under 1,000 lines.
- [ ] `agentflow/lanes.py` defines none of them, `Executor` has `StepOutput` as a base, and the file is about 200 lines
      shorter than before.
- [ ] Each moved body is identical to the original.
- [ ] Of the existing tests, only `test_the_reconcile_commit_holds_only_the_artifact_even_unchecked` and its file's
      import line changed, with the three patches of §Design 3.
- [ ] The commands of §Commands pass; `agentflow/tests/fixtures/explain/*.txt` and
      `agentflow/tests/fixtures/invariants/baseline.json` are unchanged.
- [ ] `docs/large-files.md` shows the real `lanes.py` count, or has no `lanes.py` row if the file is under 1,000 lines;
      `ARCHITECTURES.md` §5 names `step_output_lane.py`; `docs/feature-map.md` is unchanged.
- [ ] The version is bumped in `pyproject.toml` and `pack.ENGINE_VERSION`, with a `CHANGELOG.md` entry.
- [ ] `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Out of scope (deferred)

- The brief and read-only session methods: #259 (`StepBrief`). The in-step gate methods: #260 (`StepGates`).
- Any change to the guards, to what counts as an outside edit, or to the commit message; `guards.py` and `gitops.py`.
- Moving the tree check out of `_call`: q1's option C, not chosen.
- Pure rules for the moved methods: the issue asks for none.

## Decisions

- **D1 (q1, answer A).** The blinded-checks test patches both names on the new module and keeps its patch of
  `lanes.git_state_changes`, so every check stays blinded as today, and no engine code changes beyond the move.
- **D2 (derived).** The names the issue proposes, `StepOutput` and `step_output_lane.py`, are kept: nothing in the
  repository uses them. Exactly the ten methods it lists move, and they keep their names, because other mixins call them.
- **D3 (derived from #258, D3).** A constant moves when only moved methods use it, so `READ_ONLY_REVERT` moves.
- **D4 (derived from #256 and #258).** `lanes.py` keeps no alias of a moved name. Its own use of `git_state_changes` is
  not an alias.
- **D5 (derived).** `_fenced` stays: `run_agent_step`, `_loop` and `_call` use it too, and the issue does not list it.
- **D6 (derived from #258, D6).** The issue's "about 190 fewer lines" is not a fixed target. The move is done when the
  agreed code is out and `docs/large-files.md` shows the real count.
- **D7 (derived from the issue's to-do list).** Whether the `docs/large-files.md` row stays depends on the real count at
  the last commit, because #259 and #260 each take over 200 lines out as well.
- **D8 (derived).** `StepOutput` goes last in the base list. The order has no effect, and the end is the smallest edit
  for the parallel issues to rebase over. Whichever issue merges later takes in `main` and bumps the version again.
- **D9 (from the trial).** The new module loads on its own, so its top-level imports make no cycle. With the moved
  patches, `test_doubt_flow.py`, `test_agent_step.py`, `test_bug_eval_security.py`, `test_hardening.py`,
  `test_portability.py`, `test_invariants.py` and the `test_feature_lane.py` selection of §Commands all passed in the
  scratch copy.

## Open Questions

None. The idea question is answered (D1), and the rest is settled by the issue or derived above.

## Next step

A human approves this spec (edit `Status: proposed` to `approved`), then `writing-plans` writes
`docs/plans/YYYY-MM-DD-issue-261.md`.
