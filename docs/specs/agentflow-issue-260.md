# Spec: `lanes.py` moves the in-step gate methods into a `StepGates` mixin — V1

Status: proposed

**Depends on:** issue-256

Module `issue-260`, from GitHub issue #260 (candidate 5 of 7 of an architecture review of `agentflow/lanes.py`, issues
#256–#262). It is a **pure move**: no gate, tier, order, timeout, event, command, flag or config key changes. The human's
answers to the three idea questions are settled and recorded as D1–D3. D4–D10 are derived from the issue, the specs of
#256, #258 and #262, and the code at `79152a92`, where #256, #257, #258 and #262 have merged. Line numbers are from that
commit; the issue's own are older.

In short:

- Today 11 methods of `Executor` in `agentflow/lanes.py` (1,515 lines) decide which gates a step runs, at what tier, and
  how a timed-out gate waits for the others.
- After this change they are methods of a new mixin, `StepGates`, in `agentflow/step_gates_lane.py`. `Executor` inherits
  them, so every caller works as before.
- The tier choice and the CI scope rule become three pure functions in a new module, `agentflow/gate_tier.py`, with unit
  tests. The git and snapshot reads stay in the mixin.
- In a trial move in a scratch copy, `lanes.py` fell to about 1,300 lines and `step_gates_lane.py` came to about 250.
  These are estimates, not targets (D8).

## Objective

**Who benefits:** contributors (and the agents of later runs) who change how a step's gates run. That policy sits in one
file, apart from the step's lifecycle, and the tier rules can be tested without running a step.

**What "done" means:** the 11 methods are defined once, in `StepGates`; the tier rules read no file, git or clock; the
existing tests pass with only the `TIMEOUT_POLL_S` patches and one import changed; the golden `explain` files and the
invariants baseline are byte-identical.

## Assumptions

1. #259 or #261 may merge first, so the build reads the line numbers again before it edits. If #261 has moved `_stop`,
   the annotation of §Design 1 still holds: it names what `Executor` provides, not where.
2. No pack, prompt or skill names a moved method: a pack is config only (CLAUDE.md, "What this repository is").

## Design

### 1. New module `agentflow/step_gates_lane.py`

A short module docstring says what the mixin does: it runs a step's gates and doc checks at the tier the step gets,
starts a fix attempt with the failed tests, and waits for the other gates when one timed out. The tier rules come from
`gate_tier.py`.

**Module level**, moved word for word because only `_settle_timeouts` uses them: `TIMEOUT_POLL_S` (`lanes.py:78`) and
`_seconds` (`:128`).

**`class StepGates`**, with these methods in today's order (`lanes.py:862`–`:1068`, one unbroken block, with its `# -- G2`
comment). Names, signatures, docstrings and bodies are today's, except for the bodies of `_gate_tier` and `_ci_scope`
(§Design 2):

| Group | Methods |
|---|---|
| Run and settle | `_failed_gates`, `_settle_timeouts` |
| Tier | `_gate_tier`, `_ci_verifies`, `_ci_scope`, `_note_untested` |
| Fix rounds | `_last_fix_gates`, `_full_failures`, `_note_failed_paths`, `_tracked_paths`, `_failed_first` |

**Annotations.** The class declares what it relies on, as `StepPrompts` does (`prompt_lane.py:39`). They are annotations
only and get no value, so they never shadow the real attribute:

| Annotation | Provided by |
|---|---|
| `cfg: Config`, `run: Run`, `worktree: Path` | `Executor` |
| `_stop: Callable[..., str]` | `Executor` (#261 may move it) |
| `_gate_report: Callable[[list[GateResult]], str]` | `prompt_lane.StepPrompts` |
| `_ci_tier: Callable[[Step, str], dict \| None]` | `flow_control.StepControl` (D3) |
| `_test_edges: Callable[[Sequence[str], Sequence[str]], list[tuple[str, str]]]` | `graph_lane.GraphLane` |

With `_test_edges` declared, the `# type: ignore[attr-defined]` at `lanes.py:993` goes. The new module has none.

**Imports** are at the top of the file and hold only what the moved code uses. Names used only in annotations may sit
under `TYPE_CHECKING`. The module never imports `lanes`, not even there.

### 2. New module `agentflow/gate_tier.py`

Three pure functions. They take plain values, read no file, git, clock or `gh`, emit no event and do not change their
arguments. The only engine module they need is `ci_evidence`, for `untested`.

```python
def fix_paths(extra: Mapping[str, str]) -> list[str]:
    """The paths a `ci` step's fix session names for its gates (`ci_fix_paths`, one per line), blank lines dropped."""

def choose(fix: list[str], ci_tier: dict | None, step_tier: str, start_head: str) -> dict | None:
    """`run_gates_reusing`'s `tier` and `changed` for a step, or None: the affected tier over the paths changed since
    `start_head`, which the caller reads."""

def ci_scope(changed: Sequence[str], edges: Sequence[tuple[str, str]],
             patterns: Sequence[str]) -> tuple[list[str], list[str]]:
    """The paths the verify step's affected tier covers when CI is the evidence, and the changed paths left untested.
    `edges` are `(test file, changed path)` pairs; `patterns` are the verify gates' `affected.paths`."""
```

What each keeps from today's code:

- `choose`, first match wins (`lanes.py:967`–`:975`):

  | Case | Result |
  |---|---|
  | `fix` has paths | `{"tier": "affected", "changed": fix}` |
  | `ci_tier` is not None | `ci_tier`, as given |
  | `step_tier` is not `affected`, or `start_head` is empty | `{"tier": "full", "changed": ()}` |
  | otherwise | None |

- `ci_scope` (`:994`–`:996`): the first list is `changed`, then each edge's source once, in edge order. A source that is
  also in `changed` appears twice, as today. The second list is `ci_evidence.untested` over the changed paths that are no
  edge's target. With no patterns it is empty.

The mixin's two methods keep their names and signatures. They read, and leave the decisions to the rules:

```python
def _gate_tier(self, sr: StepRun, tree: str) -> dict:
    fix_paths = gate_tier.fix_paths(sr.extra)
    ci_tier = None if fix_paths else self._ci_tier(sr.step, sr.key)
    tier = gate_tier.choose(fix_paths, ci_tier, sr.step.gate_tier, sr.start_head)
    if tier is None:
        return {"tier": "affected", "changed": changed_paths(self.worktree, sr.start_head, tree)}
    return tier
```

`_ci_scope` still reads `base_sha`, then `changed_since`, returns None when either is missing or fails, builds the
patterns from the gates, and ends with
`return gate_tier.ci_scope(changed, self._test_edges(changed, patterns), patterns)`.

**The order of the reads is part of the contract:** a fix session that names its paths asks neither `_ci_tier` nor git,
and only a step that needs the diff since its start commit runs that diff.

### 3. Other engine files

- `agentflow/lanes.py`: delete the 11 methods, `TIMEOUT_POLL_S` and `_seconds`. Import `StepGates` and add it at the end
  of `Executor`'s base list. No other base defines any of the 11 names, so the position changes nothing. Remove the
  imports the move leaves unused; `ruff` names them (ten names in the trial move). `_loop` stays and calls
  `_failed_gates`, `_full_failures` and `_note_failed_paths` as today.
- `agentflow/ci_lane.py:520`: the comment names `lanes._gate_tier`; it becomes `StepGates._gate_tier`. No code changes.
- `agentflow/flow_control.py` and `agentflow/graph_lane.py` do not change. They reach `_ci_verifies`, `_ci_scope` and
  `_tracked_paths` through the executor, and the comments that say `Executor._gate_tier` and
  `Executor._settle_timeouts` are still right.

### 4. Tests

- **`test_gate_timeout.py`:** the eight `TIMEOUT_POLL_S` patches target `step_gates_lane` instead of `lanes`, and its
  import line (`:12`) names `step_gates_lane` instead of `lanes`, which the file no longer uses. No alias stays in
  `lanes.py`: a patch there would no longer reach the code.
- **No other existing test changes.** The one other test that replaces a moved method does so on an executor instance
  (`test_agent_step.py:2103`), which still works.
- **New `test_gate_tier.py`**, which builds no `Executor` and runs no step, one behaviour per test:
  - `fix_paths`: no key and an empty value give `[]`; blank lines are dropped and the order is kept.
  - `choose`: fix paths win over a CI tier and over a `full` step; a CI tier wins over the step's own tier, whether it is
    `affected` or `full`; a `full` step is full; an `affected` step with no start commit is full; an `affected` step with
    one gives None.
  - `ci_scope`: test files follow the changed paths, each once; a changed path that an edge ends at is not untested; a
    changed path that a pattern matches is not untested; any other changed path is; no patterns leave nothing untested;
    the arguments are not changed.

The whole-step tests of the tiers, the timeouts and the fix rounds stay as they are. They check that the wiring did not
change.

### 5. Docs, version and changelog

- `docs/large-files.md`: the `lanes.py` row shows the new `wc -l` count and moves to its place in the order (largest
  first, with the `#` column renumbered). The header sentence records the recount after issue 260. The row stays while
  the file is over 1,000 lines.
- `ARCHITECTURES.md` §5 module map: two rows under **Agent step**, directly after `prompt_lane.py`:
  - `step_gates_lane.py` — "`StepGates`, the `Executor` mixin that runs a step's gates and doc checks: the tier, the
    failed-first fix round, and the one retry of a timed-out gate after it waited for the others."
  - `gate_tier.py` — "Pure: which tier a step's gates run at, and the paths the verify step's affected tier covers when
    CI is the evidence. `step_gates_lane.py` does the reads."

  The "Executor mixins" box of the diagram gains `step_gates_lane`.
- `CHANGELOG.md`: one `Changed` line: "`lanes.py`'s in-step gate methods moved into the `StepGates` mixin
  (`step_gates_lane.py`), and the tier rules into `gate_tier.py` (no behaviour change)." Then the version bump per
  CLAUDE.md: `3.101` → `3.102` in `pyproject.toml` and `pack.ENGINE_VERSION`, or past `main` if it moved on.
- Unchanged: `docs/feature-map.md`, playbook §14 (no config key) and `pack_fix.py` (no text in `agentflow/prompts/`
  changes).

## Contracts

- **Provided:** `agentflow.step_gates_lane.StepGates`, for `Executor` only, and `TIMEOUT_POLL_S` (10.0), which tests
  patch; `gate_tier.fix_paths`, `choose` and `ci_scope`, as in §Design 2.
- **Needed:** `step_state.StepRun` from #256, and the attributes in the table of §Design 1. All are unchanged.
- There is no route, message or stored model. The events `gate_result`, `gates_deferred`, `gate_timeout_wait` and
  `untested_paths`, and the text of a `gate_timeout` stop, keep their fields and wording.

## Commands

The test commands do not depend on each other, so they can run at the same time.

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gate_tier.py agentflow/tests/test_gate_timeout.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_verify_ci.py agentflow/tests/test_ci_evidence_lane.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agent_step.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_lane.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uv run --no-project --with pyyaml python -c "import agentflow.step_gates_lane"
uvx ruff@0.17.4 check .
wc -l agentflow/lanes.py agentflow/step_gates_lane.py agentflow/gate_tier.py
```

## Project structure

- New: `agentflow/step_gates_lane.py`, `agentflow/gate_tier.py`, `agentflow/tests/test_gate_tier.py`.
- Edited, code: `agentflow/lanes.py`, `agentflow/ci_lane.py` (one comment), `agentflow/pack.py` (the version only).
- Edited, tests: `agentflow/tests/test_gate_timeout.py` (eight patches and one import).
- Edited, docs and version: `docs/large-files.md`, `ARCHITECTURES.md`, `CHANGELOG.md`, `pyproject.toml`.

`pack.py` is on CLAUDE.md's security overlay list, so the overlay applies to the plan and the review, though only its
version line changes.

## Testing strategy

- The new unit tests are written first and fail, because `gate_tier.py` does not exist yet. They fix the rules'
  behaviour before the methods call them.
- The existing whole-step tests check that behaviour did not change: they run steps with the fake agent and read the
  events and the gates' commands.
- The `import` command checks that the module loads on its own, with no cycle through `lanes`.
- Locally: the commands above. The full suite runs in CI only.

## Boundaries

- **Always:** move methods, docstrings and comments word for word, apart from the bodies of `_gate_tier` and `_ci_scope`;
  keep the order of the reads; read the current line numbers before editing.
- **Ask first:** moving any code that §Design 1 does not name, `_ci_tier` included; changing which gates run, their tier,
  their order or their timeouts.
- **Never:** edit `gates.py` or `gate_registry.py`; import `lanes` from either new module; keep an alias of a moved name
  in `lanes.py`; give an annotation of the mixin a value; add a `# noqa`, `# type: ignore` or `# pragma: no cover`; edit
  the `explain` goldens or the invariants baseline.

## Success criteria

- [ ] `agentflow/step_gates_lane.py` defines `StepGates` with the 11 methods, plus `TIMEOUT_POLL_S` and `_seconds`; it
      does not import `lanes`, has no `# type: ignore`, and is under 1,000 lines.
- [ ] `agentflow/lanes.py` defines none of them, `Executor` has `StepGates` as a base, and the file is shorter than
      before.
- [ ] `gate_tier.py` holds `fix_paths`, `choose` and `ci_scope`, reads no file, git or clock, and each case of §Design 4
      has a passing test.
- [ ] Of the existing tests, only `test_gate_timeout.py` changed: its eight patches and its import line.
- [ ] `flow_control.py`, `graph_lane.py`, `gates.py` and `gate_registry.py` are unchanged.
- [ ] The commands of §Commands pass; `agentflow/tests/fixtures/explain/*.txt` and
      `agentflow/tests/fixtures/invariants/baseline.json` are unchanged.
- [ ] `docs/large-files.md` shows the real `lanes.py` count; `ARCHITECTURES.md` §5 names both new modules;
      `docs/feature-map.md` is unchanged.
- [ ] The version is bumped in `pyproject.toml` and `pack.ENGINE_VERSION`, with a `CHANGELOG.md` entry.
- [ ] `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Out of scope (deferred)

- `_ci_tier` in `flow_control.py`: one branch of the tier choice stays there (D3).
- The patterns line that `_ci_scope` shares with `ci_lane._ci_fix_paths`: removing the repetition is not part of a move.
- The other open moves of the series: #259 (`StepBrief`) and #261 (`StepOutput`).
- Lowering the counts in `baseline.json`: only a human does that. A count below the baseline passes.
- Bringing `lanes.py` under 1,000 lines: this move alone cannot.

## Decisions

- **D1 (q1, answer A).** `_gate_tier` and `_ci_scope` stay methods and do the reads in today's order; pure, unit-tested
  functions make the decisions. The issue says both "read no file", but `_gate_tier` runs git, and `_ci_scope` runs git
  and reads the run's graph snapshot, so neither can be pure as a whole.
- **D2 (q2, answer A).** The pure functions go into a new module, `agentflow/gate_tier.py`, with its own
  `test_gate_tier.py`: a mixin plus a pure rule module beside it, as CLAUDE.md asks.
- **D3 (q3, answer A).** `_ci_tier` stays in `flow_control.py`, unchanged, because the `gates_first` pre-run uses it too.
  `StepGates` only declares it as an annotation.
- **D4 (derived).** The names the issue proposes, `StepGates` and `step_gates_lane.py`, are kept: nothing in the
  repository uses them. Exactly the methods it lists move, and they keep their names, because other mixins and tests call
  them.
- **D5 (derived from D1).** `choose` returns None for "read the diff since the start commit" instead of taking the diff
  as an argument. Taking it would run git for every step, also where the answer is the full tier.
- **D6 (derived).** The rules are called through the module (`gate_tier.choose`), as `cap_rules` is (#262, D6).
- **D7 (derived from #256 and #258).** `lanes.py` keeps no alias of a moved name, so `test_gate_timeout.py` changes.
- **D8 (derived from #262, D4 and #258, D6).** The issue's "about 200 fewer lines" is not a fixed target. The move is
  done when the agreed code is out and `docs/large-files.md` shows the real count.
- **D9 (derived).** `StepGates` goes last in the base list. The order has no effect, and the end is the smallest edit for
  the parallel issues to rebase over. Whichever of #259 and #261 merges later takes in `main` and bumps the version again.
- **D10 (derived).** The top-level imports are safe. The trial move loaded `step_gates_lane`, `gate_tier`, `lanes`,
  `graph_lane`, `flow_control` and `autonomy` each on its own, and neither new module pulled in `lanes`. With the eight
  patches moved, the existing tests of §Commands passed on it, apart from `test_packaging.py`, which was not run.

## Open Questions

None. The idea questions are answered (D1–D3), and the rest is settled by the issue or derived above.

## Next step

A human approves this spec (edit `Status: proposed` to `approved`), then `writing-plans` writes
`docs/plans/YYYY-MM-DD-issue-260.md`.
