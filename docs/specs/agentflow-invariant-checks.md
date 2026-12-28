# Spec: invariant checks — the engine's prose invariants as tests — V1

Status: approved (2026-12-10)

Module 1 of the slop-prevention map (`docs/proposals/agentflow-slop-prevention-proposal.md` §3.1 and §3.2, narrowed;
the map is in "Capability map" below). It has no dependencies.

## Objective

CLAUDE.md's "Invariants that changes must keep" are read by every agent in a run, and some of them are checked by
nothing. An agent that breaks one gets no signal until a human reads the diff. Measured on `main` (2026-12-10):

1. **Engine dependencies stay stdlib + `pyyaml`.** No test reads the engine process's imports. Today one module,
   `graph_syntax.py`, imports a third-party package (`tree_sitter`), and it is meant to be loaded only by
   `graph_worker.py`, the separate `uv` script. Nothing stops `flow.py` or a module it reaches from importing it, or
   from importing any other package. `pyproject.toml` and `flow.py`'s script header both declare `pyyaml>=6` alone,
   and nothing checks those either.
2. **Every config key has a playbook §14 line and a Settings field or `_PROTECTED_KEYS` entry.** Of the 194 keys
   in `agentflow/defaults/config.yaml` (open-ended maps such as `gates` and `phases` counted once, not walked), 134
   appear in §14 by their full dotted name, 50 only by their last segment, and 10 not at all: `parallel`, `slots`,
   `queue`, `graph`, `issues.lane_labels.agentflow:review-finding`, `azure_devops`, `forge`, `tracker`,
   `phase_approval.refine_prompt` and `phase_approval.show`. No test checks that a key has a form field or is
   protected.
3. **"Fix the code instead of adding a `noqa`."** There are 171 suppression markers (`# noqa`, `# type: ignore`,
   `# pragma: no cover`) in 23 engine modules and 15 test files. `ruff`'s RUF100 reports 94 of the `noqa` markers as
   suppressing nothing: 60 of them name `BLE001`, which `pyproject.toml` does not select. Nothing stops a run from
   adding one more.

**Success:** a change that breaks one of these fails the pack's `portability` gate, which runs in `setup` and after
every `build` task. The failure message names the file, the line or key, the rule, and what to do instead, so the
agent's fix round fixes the cause. The tree on `main` passes on day one.

## Decided (the user's choices, 2026-12-10)

- **Suppression markers only, not comments.** The proposal's ban on explanatory comments (§3.2) is dropped: `ruff`
  can't tell a rationale from an excuse, and much of the engine's roughly 940 comment lines is deliberate design
  rationale. Suppression markers are the escape hatch that can be counted.
- **The checks live in engine tests, not in `bin/agentflow validate`.** `validate` checks a pack in any repository.
  These invariants belong to this repository's engine source, so they're tests, and the `portability` gate runs them.
- `project.docs.specs` is `docs/specs` and `spec_file` is `agentflow-{module}.md`. Module specs of this map go there.
- Codex stays disabled. `cross-model-review` is deferred to V2 (see the map).

Settled while grilling (2026-12-10):

- RUF100 removes the 60 `noqa: BLE001` markers now. Selecting `BLE001` is a later change of its own (see Out of
  scope).
- `RUF100` stays selected for good, so a future `noqa` that suppresses nothing fails `ruff` in CI.
- B2 decides "protected" with `config_edit._protected_changes`, the Settings page's own rule, and not by matching
  `_PROTECTED_KEYS` strings: `agents.<name>` and `phases.<name>` are protected "all but" a few keys, in code.
- A file with fewer markers than its baseline passes. Only a human lowers the baseline, because a run can't edit a
  forbidden path, and a run that removes a marker must still be able to pass its own gate.
- The ratchet counts markers in `agentflow/tests/**` too, except `agentflow/tests/fixtures/**`.
- A fourth import rule covers the modules only the parser worker loads (A, Rule 4).
- The checks run in the `portability` gate, so they run in `setup` and after every `build` task, not only in
  `verify`.
- The baseline lives in `agentflow/tests/fixtures/invariants/` and is a forbidden path, not under `.agentflow/`,
  because engine tests don't read the pack.
- §14 keeps its parent-bullet style: a key named by its last segment in its parent's bullet is documented.
- The 4 Settings gaps go into the baseline, and closing them is the backlog item `settings-gaps`.

## Capability map (approved 2026-12-10)

| Module id | Responsibility | Depends on |
|---|---|---|
| `invariant-checks` | This spec | — |
| `feature-map` | `docs/feature-map.md` of operator-facing capabilities, plus a test that every `flow.py` subcommand is in it | — |
| `verify-proof` | The runner checks verify's `signals.verification` claims against what actually ran, and a `proven` obligation | `feature-map` |
| `retro-checks` | Each retro lesson names its enforcement (`test`, `lint`, `validate`, `prose`), and anything that isn't prose becomes a backlog item | `invariant-checks` |
| `merge-doors` | A revert-rate signal, and path exclusions for `ci.auto_merge` | `verify-proof` |

Build order: `invariant-checks`, `feature-map` → `verify-proof` → `retro-checks` → `merge-doors`.

## Behaviour

All three checks live in one new test file, `agentflow/tests/test_invariants.py`. It reads source files and data
only: it runs no command and imports no engine module except `config_edit` and `layers`, for their key tables.

### A. The engine process imports stdlib and `pyyaml` only

- **Reach.** Start at `agentflow/flow.py` and follow every import of a sibling module, at module level and inside
  functions alike, using `ast`. The reached set is every module the engine process can load. `graph_worker.py`
  is never followed, because it's a separate process.
- **Rule 1.** In every reached module, the top-level name of each absolute import is in `sys.stdlib_module_names`,
  is `yaml`, or is a sibling module in `agentflow/`. A relative import is a sibling.
- **Rule 2.** Every module that is *not* reached, other than `graph_worker.py`, is a worker-only module: one that
  `graph_worker.py` reaches. A module that neither entry reaches is reported as dead (it is either unused or
  loaded by a path the test doesn't know, and both need a human). `__init__.py` is exempt. On `main` today, `flow.py`
  reaches 144 of the 173 modules and `graph_worker.py` reaches 28 more, so nothing is dead.
- **Rule 3.** `pyproject.toml`'s `[project] dependencies` and `flow.py`'s `# /// script` `dependencies` are both
  exactly `["pyyaml>=6"]`.
- **Rule 4.** Every module `graph_worker.py` reaches imports only the stdlib, a package whose top-level name
  starts with `tree_sitter`, and sibling modules. The worker's script header declares only the tree-sitter packages,
  so a `yaml` import there kills the parser at run time. The six modules both entries reach (`graph_model`,
  `graph_http`, `graph_bind`, `graph_http_csharp`, `graph_pages_csharp`, `graph_paths_csharp`) satisfy Rules 1
  and 4 together: they import only the stdlib and siblings.
- An `importlib.import_module` or `__import__` call with a non-constant name in a reached module is a failure. One
  with a constant name is treated as an import.

Message:

```
agentflow/foo.py:12 imports `requests`, and foo.py is loaded by the engine process (flow.py -> lanes.py -> foo.py).
The engine runs on the stdlib and pyyaml only (CLAUDE.md, "Invariants"). Use the stdlib instead (urllib.request,
json, sqlite3). Code that needs a parser package belongs behind graph_worker.py, the separate uv script.
```

### B. Every config key is documented and editable or protected

- **The key set.** Walk `agentflow/defaults/config.yaml` into dotted keys. Maps whose children are names the user
  chooses (`gates`, `gate_sets`, `conditions`, `phases`, `record_step`, `resolve_step`, `retro_step`, `prices`,
  `models`, `skills`, `checkpoints`, `route`, `policy.obligations`, `lanes`) count as one key and aren't walked. The
  list lives in the test as `OPEN_MAPS`.
- **B1 — playbook §14.** A key is documented when §14's text, from `## 14.` to `## 15.`, holds one of these:
  - its full dotted name in backticks;
  - its last segment in backticks inside the bullet (`- \`<ancestor>\`: …`) of its nearest ancestor that has a
    bullet of its own;
  - for a map key with no bullet of its own: documentation for every one of its children.

  The change writes §14 lines for the 10 keys that are documented nowhere today, so B1 has no exceptions.
- **B2 — Settings. Replaced on 2026-12-26 by `agentflow-settings-coverage.md` §7:** each key is a form field or is
  matched by a `Locked` entry (`config_keys.py`), protection alone does not pass, the keys come from five sources,
  there is no allowlist and `settings_gaps` is no longer read. What follows is the rule as first approved.
  Each leaf key in the set passes one of three checks:
  - it lies at or under a form field key (`config_edit.form_fields`);
  - it is a user key that the Your settings section writes (`USER_FIELD_KEYS`);
  - it is protected: setting it to a sentinel value in a copy of the defaults makes
    `config_edit._protected_changes(defaults, copy)` report a change.

  Measured this way on `main`, four keys pass none of the checks: `agents.claude.prices` (left editable on purpose
  in `AGENT_FREE_KEYS`, but with no form field), `ci.sync_rounds` (its sibling `ci.fix_rounds` has a field),
  `checkpoints` and `lanes`. They go into the baseline file (section D) as `settings_gaps`. The test fails on a key
  that has a gap and isn't listed there. Closing these four is the backlog item `settings-gaps`.
- Message:

  ```
  config key `queue.max_parallel` has no line in docs/agentflow-playbook.md §14 "Pack reference". Every config key
  ships with one (CLAUDE.md, "Invariants"): add `- \`queue.max_parallel\`: <meaning>. <Protected. | The Settings
  page may change it.>` in §14.
  ```

### C. Suppression markers never increase

- **Markers.** `# noqa` in any form (bare, or with codes), `# type: ignore` in any form, and `# pragma: no cover`,
  in every `agentflow/**/*.py`, tests included, except `agentflow/tests/fixtures/**`, which holds toy repositories
  that are test input.
- **Counting.** For each file, a count per marker kind (`noqa:<CODE>`, with a bare `noqa` counted as `noqa:*`,
  `type-ignore:<code>` and `pragma-no-cover`).
- **Ratchet.** Every (file, kind) count is at most its count in the baseline. A file or kind the baseline doesn't
  list has a baseline of 0. A count below the baseline passes, and lowering the baseline is a human's edit.
- **First, remove the dead markers.** Select `RUF100` in `pyproject.toml` for good, and remove the 94 unused
  `noqa` markers (`uvx ruff@0.17.4 check . --select RUF100 --fix`), so the baseline records only markers that
  suppress something. That removes the 60 `noqa: BLE001` markers too, because `BLE001` isn't selected.
- Message:

  ```
  agentflow/lanes.py:812 adds `# noqa: E731`; lanes.py may hold 3 of those and now holds 4. Fix the code instead
  of suppressing the rule (CLAUDE.md, "Lint is required"): for E731, write a `def`.
  ```

  The test keeps a short table of one-line fixes for the codes on `main` (E402, E731, BLE001, and the mypy codes
  `attr-defined` and `arg-type`). Any other code gets the generic sentence.

### D. The baseline is a forbidden path

`agentflow/tests/fixtures/invariants/baseline.json` holds `suppressions` (`{path: {kind: count}}`) and
`settings_gaps` (a sorted list of dotted keys). The pack adds `agentflow/tests/fixtures/invariants/**` to
`guardrails.forbidden_paths`, so no agent in a run can raise a count or add a gap. Like the `explain` golden files,
only a human changes it.

### E. Wiring

- The pack's `portability` gate runs `test_portability.py` and `test_invariants.py` together. The full suite
  (`engine_tests`) includes the new file as usual.
- The scans that `check-l-0006` moved into `test_invariants.py` are in [`agentflow-check-l-0006.md`](agentflow-check-l-0006.md).
- In CLAUDE.md's "Invariants" section, the stdlib + `pyyaml` and config-key bullets each name the test that
  enforces them now. The "Lint is required" paragraph names the suppression ratchet.
- `CHANGELOG.md` gets one line under `Changed`.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_invariants.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q   # the gate
uvx ruff@0.17.4 check .                        # must print "All checks passed!" with RUF100 selected
bin/agentflow validate                         # must print "0 warnings" after the pack edit
```

The full suite runs in CI only (the `test` check).

## Project structure

```
agentflow/tests/test_invariants.py                  new: checks A, B and C
agentflow/tests/fixtures/invariants/baseline.json   new: the suppression and Settings-gap baseline (forbidden in runs)
pyproject.toml                                      RUF100 added to [tool.ruff.lint] select
agentflow/**/*.py                                   the 94 unused noqa markers removed (no other code change)
docs/agentflow-playbook.md                          §14: lines for the 10 undocumented keys
.agentflow/config.yaml                              the portability gate's command, and one forbidden path
CLAUDE.md, CHANGELOG.md                             as section E says
```

## Code style

These are ordinary engine tests: module-level helpers, plain `assert`, and one test per rule. A failure collects
every hit and asserts on all of them at once, so one run lists everything there is to fix:

```python
def test_the_engine_process_imports_only_the_stdlib_and_yaml():
    reached = _reach(ENGINE / "flow.py")
    hits = [_import_message(mod, line, name, reached[mod])
            for mod in sorted(reached) for line, name in _absolute_imports(mod)
            if name not in sys.stdlib_module_names and name != "yaml" and name not in SIBLINGS]
    assert not hits, "\n\n".join(hits)
```

## Testing strategy

- The checks are themselves tests, and they must pass on the change's own tree.
- Every rule is also tested against a small synthetic tree under `tmp_path`: a third-party import reached through a
  lazy import, a worker-only module imported by `flow.py`, a worker-only module importing `yaml`, a dead module, a non-constant `import_module`, a
  dependency list with a second entry, a key with no §14 line, a key protected only through `agents.<name>`, a key documented only in its ancestor's bullet, a map
  key documented through its children, a new `noqa`, a lowered count, and a new file with a marker. Each one fails
  or passes with the expected message. To make this possible, the helpers take the root path and the file texts as
  arguments, and the real tests pass the repository's.
- No test calls a model, `gh` or the network.

## Boundaries

- **Always:** run `uvx ruff@0.17.4 check .` and the two gate files before calling the work done. Keep every message
  in the form "what, where, the rule, the fix". Bump the version and add the changelog entry as CLAUDE.md says.
- **Ask first:** selecting `BLE001` or any other new `ruff` rule beyond `RUF100`. Removing a marker that RUF100
  does *not* report. Changing what counts as a config key beyond `OPEN_MAPS`.
- **Never:** add a third-party import. Change `agentflow/tests/fixtures/explain/*.txt`. Raise a baseline count to
  make a check pass. Change engine behaviour: apart from removing dead markers, no engine module changes.

## Success criteria

1. `test_invariants.py` passes on the change's tree, and the `portability` gate runs it.
2. Adding `import requests` to any module reached from `flow.py`, at module level or inside a function, fails the
   gate with a message that names the module, the line, the import chain and the fix.
3. Importing `graph_syntax` from `flow.py` fails Rule 1 (it reaches `tree_sitter`) and names `graph_worker.py`.
   Importing `yaml` in a module only the worker reaches fails Rule 4.
4. A second entry in `pyproject.toml`'s `dependencies` or in `flow.py`'s script header fails Rule 3.
5. A new key in `agentflow/defaults/config.yaml` with no §14 line fails B1, and one with no form field that
   `_protected_changes` doesn't report fails B2. Both messages name the key. `settings_gaps` in the baseline is
   exactly `agents.claude.prices`, `checkpoints`, `ci.sync_rounds` and `lanes`.
   (The B2 half no longer holds: see `agentflow-settings-coverage.md` §7.)
6. All 194 current keys pass B1, with no exception list.
7. One more `# noqa`, `# type: ignore` or `# pragma: no cover` in any engine or test file fails C and names the
   file, line and code. Removing a marker passes.
8. `uvx ruff@0.17.4 check .` passes with `RUF100` selected, and the repository has no unused `noqa` left.
9. `agentflow/tests/fixtures/invariants/**` is in the pack's `guardrails.forbidden_paths`, and
   `bin/agentflow validate` prints `0 warnings`.
10. `agentflow explain` output is byte-identical (`test_explain_golden.py` passes).

## Out of scope (deferred)

- **Checking that a config key has a `validate` check or a `test_config_edit.py` case.** No signal for these is
  more than a name match, which an agent can satisfy without doing the work. They stay human review items.
- **Closing today's four Settings gaps (B2).** They're recorded in the baseline. Each one is a Settings-page
  decision, so the backlog item `settings-gaps` owns them.
- **Selecting `BLE001`.** This would make the 159 broad `except`s that have no marker fail `ruff`, so each would be
  fixed or marked. It's a change of its own, with that count in hand.
- **Lowering the suppression baseline** beyond the dead markers. That happens as later changes fix code.
- **Comment bans.** Dropped (see Decided).
- **Running these checks in other repositories.** They're this engine's tests. A pack-level version would be a
  `validate` feature, and `retro-checks` may propose one.

## Open Questions

None.

**Resolved (2026-12-10, grilling)**

1. *The 60 `noqa: BLE001` markers:* RUF100 removes them now. Selecting `BLE001` is deferred to a change of its own
   (see Out of scope).
2. The other nine decisions are listed under "Decided".
