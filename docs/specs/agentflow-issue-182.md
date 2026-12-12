# Spec: config.py: move the validator into its own module, config_validate.py — V1

Status: proposed

**Depends on:** none

Module `issue-182`, from GitHub issue #182 ("config.py: move the validator into its own module, config_validate.py"),
candidate 1 of 4 from an architecture review of `agentflow/config.py`. It is a **pure move with no behaviour change**.
The issue is the design. This spec writes it down as the module's contract and adds what the code shows.

The run's idea step asked one question (the run's `questions.md`), answered as recommended (D1): the moved validator
is about 2,300 lines, which is over CLAUDE.md's 1,000-line limit for a source file and over the limit that
`.claude/hooks/check-loc.py` enforces. So the class's methods are split verbatim into mixin classes in sibling files,
and `config_validate.py` stays the one module callers import. In short:

- `agentflow/config_validate.py` holds the three entry points `validate`, `validate_usage` and `deprecation_notes`,
  with the same signatures, plus `WORK_SOURCE_DEPRECATED` and a `_Validator` class assembled from three mixins.
- Three sibling files hold `_Validator`'s methods, moved verbatim in their current order. A small leaf module holds the
  module-level helpers that more than one mixin uses.
- `config.py` keeps the dataclasses, `Issue`, `ConfigError`, `load_config`, `_build` and the shared vocabulary. It
  no longer defines the validator, and it doesn't re-export it.
- The validator's inline imports become top-level imports. The one real cycle that remains is
  `config_validate → module_queue / retro / reverts_run → … → governor`, and `governor.py` breaks it with one inline
  import and a comment that names the cycle (D3).
- Callers (`flow.py`, `governor.py`, `config_edit.py` and the tests) import from `config_validate`.

## Objective

`agentflow/config.py` is 4,499 lines. About half of it is the validator:

- `class _Validator` (`config.py:2139`–`4359`, 95 methods)
- the helpers `_lane_step_ids`, `_walk_steps`, `_lane_finish_syncs`, `_all_step_ids`, `_condition_names`,
  `_find_cycle` and `_find_keys` (`config.py:4360`–`4430`)
- `validate_usage`, `WORK_SOURCE_DEPRECATED`, `deprecation_notes` and `validate` (`config.py:4433`–`4499`)
- the four checks above the class: `_graph_pattern_problem`, `_label_problem`, `_same_label` and `_bad_source_path`
  (`config.py:2108`–`2136`)

The validator checks a config against modules that themselves import `config`. That's why `config.py` reaches them
through inline imports, 16 import statements in all (the issue counts 14): `gitops` (`:2276`, `:2506`, `:3253`), `pack_fix` (`:2289`),
`backlog_file`, `finished`, `module_queue`, `work_source` (`:2620`, `:2686`, `:3715`, `:4109`), `guards` (`:2989`),
`feature_map` (`:3253`), `lessons`, `signals` (`:3696`), `datetime` (`:3830`), `reverts`, `reverts_run` (`:3832`),
`hitl` (`:3895`), `lessons`, `precedent`, `retro` (`:3940`), `integrations_run` (`:4206`) and `github_auth` (`:4261`).
The loader half (`config.py:1`–`2104`) is imported by 88 modules. The validator is called only by `flow.cmd_validate`
(`flow.py:59`), `config_edit.py` (`:59`, `:730`, `:1548`), `governor.py:337` (`validate_usage`) and about 22 test files.

The two halves share only `Config` (with its dataclasses) and `Issue`. Splitting them leaves every concept where it
was and removes the import cycles the validator causes in `config.py`.

**Who benefits:** contributors. A change to a validation rule touches a file under 1,000 lines whose imports sit at
the top. A change to the loader no longer scrolls past 2,300 lines of checks. Operators see no difference:
`agentflow validate` prints exactly what it printed before.

## Assumptions

1. "No behaviour change" covers every `Issue` that `validate`, `validate_usage` and `deprecation_notes` return, and
   their order, level, path, message and `fixable` flag. It also covers `agentflow validate`'s printed output and
   exit code, the dashboard Settings save checks (`config_edit.py`), and the governor's usage re-check.
2. A verbatim move keeps each method's body byte-identical. Only these may change: the class a method sits in, the
   import lines, and a method's indentation if the class nesting changes (it doesn't: each mixin is a top-level class,
   like `_Validator` today).
3. No engine module or test reads a validator name through the `config` module object (`config._Validator`,
   `config.validate`, …) except `governor.py:337`. No test monkeypatches a `config` attribute the validator reads.
   The only `monkeypatch.setattr(config.subprocess, …)` (`test_work_source.py:332`) patches the shared stdlib
   `subprocess` module and keeps working. The plan re-checks both points with grep before the move.
4. No validator method uses name mangling (`self.__x`), `super()` or the class name, so splitting it into mixins
   changes no attribute lookup (checked: none at `7f5171a2`).
5. The four checks above the class are validator-only. Every call site is inside `_Validator` (`:2585`, `:2635`,
   `:3216`, `:3286`, `:3486`, `:3489`, `:3493`, `:4142`), and no other module or test imports them. So all four
   move (issue step 5). `GRAPH_PATTERN_MAX` is shared vocabulary and stays in `config.py`.

## Design

### 1. The new files

All four new files sit in `agentflow/`. Line counts are estimates from `7f5171a2`, and every file must end under 1,000
lines (D1). The plan may move a method or two across a boundary to balance the files, but the methods' order never
changes.

| File | Holds | Moved from `config.py` | ≈ lines |
|---|---|---|---|
| `config_validate.py` | the entry points `validate_usage`, `deprecation_notes`, `validate`; `WORK_SOURCE_DEPRECATED`; `class _Validator(_StepChecks, _LaneChecks, _HostChecks)` with `__init__`, `add` and `error` | `:2139`–`2153`, `:4433`–`4499` | 120 |
| `config_validate_steps.py` | `class _StepChecks`: the `# ---- conditions` and `# ---- steps` blocks, then the `# ---- sections` methods from `project` to `claude_session` | `:2154`–`2900` | 780 |
| `config_validate_lanes.py` | `class _LaneChecks`: `gate_definitions` to `policy` (lanes, phases, reconcile, effort, context, memory, graph, verify, issue policy, guardrails, watchdog, parallel, slots, usage, vuln) | `:2901`–`3583` | 720 |
| `config_validate_hosts.py` | `class _HostChecks`: `route` to `backlog` (route, lessons, approval, autonomy, merge doors, ramp, hitl, precedent, overlays, dashboard, workspace, integrations, Azure Boards, GitHub token, PATs) | `:3584`–`4359` | 810 |
| `config_validate_rules.py` | the leaf helpers: `_graph_pattern_problem`, `_label_problem`, `_same_label`, `_bad_source_path`, `_lane_step_ids`, `_walk_steps`, `_lane_finish_syncs`, `_all_step_ids`, `_condition_names`, `_find_cycle`, `_find_keys` | `:2108`–`2136`, `:4360`–`4430` | 110 |

- **Import direction (no cycle among the new files).** `config_validate` → the three mixin modules →
  `config_validate_rules` → `config`. A mixin never imports `config_validate`, and `config_validate_rules` imports only
  `config` and the stdlib. The helpers sit in their own leaf because more than one mixin calls them (for example
  `_walk_steps` at `:3101` and `:3667`). If they stayed in `config_validate.py`, every mixin would have to import its
  own importer, which is a cycle (D2).
- **Names.** Each module imports what its own methods use, by bare name (`from agentflow.config import Config, Step,
  …`), so every moved body stays byte-identical. The leading underscores stay: none of these names is a new public
  interface. Method names are unique across the three mixins, so the order of the mixins in `_Validator`'s bases
  changes nothing. A test pins this (Testing strategy).
- **Section comments.** The `# ---- …` comments move with their methods. Each new file opens with a docstring that
  says what it checks and that it is part of `config_validate`.

### 2. What `config.py` keeps and loses

- It keeps lines `1`–`2104`: constants, dataclasses, `Issue`, `ConfigError`, `load_config`, `_build`, `@ref`
  resolution and the model helpers. Its own inline imports (`:905` `agents`, `:1725` `integrations_run`) belong to
  the loader, so they're out of scope and stay.
- It loses the `# ---- validation` banner and everything after it. Imports that only the moved code used (for example
  `unicodedata` and `posixpath`, plus `Literal` if nothing else uses it) are removed, and ruff confirms (`F401`).
- **No re-export.** `config.py` doesn't define or import `_Validator`, `validate`, `validate_usage`,
  `deprecation_notes` or `WORK_SOURCE_DEPRECATED`. A re-export would bring the cycle back (issue step 4).

### 3. The inline imports

- Every inline import in the moved code become top-level imports in the mixin file whose methods use them.
  `datetime` (`:3830`) is stdlib and goes to the top as well. When a method body only had its inline `import` line
  removed, its other lines don't change. Wherever a method body used to bind a module name locally, the plan checks
  that no local variable of the same name shadows the new global.
- The relative imports (`from . import reverts, reverts_run`, `from . import lessons, precedent, retro`) become
  `from agentflow import …`, as in the rest of the file.
- **The one remaining cycle (D3).** At `7f5171a2`, three of the validator's dependencies reach `governor` at import
  time: `module_queue → governor`, `retro → pipeline → governor` and `reverts_run → retro → pipeline → governor`. If
  `governor.py` imported `config_validate` at the top, the result would be the cycle `governor → config_validate →
  config_validate_* → module_queue → governor`. So `governor.py` imports `config_validate` inside the function that
  calls `validate_usage` (today `governor.py:337`), with a comment that names that chain. `config_validate*.py` holds no
  inline import at all.
- None of the validator's dependencies reaches `flow` or `config_edit` at import time (checked at `7f5171a2`), so both
  import `config_validate` with no inline import (`flow.py` keeps its import inside `cmd_validate` as today, and only
  the module name changes).

### 4. Callers

| Caller | Today | After |
|---|---|---|
| `flow.py:59` (`cmd_validate`) | `from agentflow.config import deprecation_notes, validate` | `from agentflow.config_validate import deprecation_notes, validate` |
| `governor.py:337` | `config.validate_usage(fresh)` | `config_validate.validate_usage(fresh)`, imported in the function (D3) |
| `config_edit.py:59` | `validate` in the `from agentflow.config import (…)` list | `from agentflow.config_validate import validate` (the issue didn't list this caller) |
| about 22 test files | `from agentflow.config import …, validate[, validate_usage, deprecation_notes]`, or `config.validate(...)` | the validator names from `agentflow.config_validate`, everything else still from `agentflow.config` |

The test files at `7f5171a2`: `test_switches`, `test_issue_status`, `test_lessons`, `test_ask_cli`, `test_portability`,
`test_autonomy`, `test_pack`, `test_sync`, `test_hardening`, `test_work_source`, `test_vuln_lane`, `test_config`,
`test_guards`, `test_config_edit`, `test_design_lane`, `test_doubt_flow`, `test_constraint`, `test_backlog_deprecation`,
`test_gates`, `test_pack_fix`. The plan re-greps for any caller added since then. Only import lines change in these
files. No assertion changes.

### 5. Docs, changelog, version

- `ARCHITECTURES.md` §5 module map (the **Config** row, `:320`) lists `config_validate.py` (and its mixin and rules
  files) as "check a config against the checkout". The diagrams at `:119` and `:199` say that `config.py` builds the
  dataclasses and `config_validate.py` validates them.
- `docs/feature-map.md:19`: the code links name `config_validate.py`.
- `CLAUDE.md:81`: "`config.py` resolves `@a.b.c` references and implements `validate`" becomes "`config.py` resolves
  `@a.b.c` references; `config_validate.py` implements `validate`". (`CLAUDE.md` isn't a forbidden path. Only
  `.claude/**` is.)
- Finished plans and specs in `docs/plans/` and `docs/specs/` that say `config.validate` are records, and they aren't
  edited.
- `CHANGELOG.md` under `## [Unreleased]`, `Changed`: "The config validator moved from `config.py` to
  `config_validate.py`: import `validate`, `validate_usage` and `deprecation_notes` from `agentflow.config_validate`."
  Then the version bump required by CLAUDE.md: `3.76` → `3.77` (or past whatever `main` holds when the PR is opened)
  in `pyproject.toml` and `pack.ENGINE_VERSION`, with the changelog section renamed.
- No engine prompt changes, so there's no `pack_fix.py` `Retired` entry. No config key changes, so there's no Settings
  field, §14 line or `test_config_edit.py` case.

## Contracts

### Contracts this module provides

- **C1 — `agentflow.config_validate.validate(cfg: Config, repo: Path) -> list[Issue]`**: the same body, the same check
  order and the same result as `config.validate` at `7f5171a2`. `repo` is still wrapped in `Path(repo)`, so a `str`
  still works. Each `Issue` is `config.Issue(level, path, message, fixable)`, deduplicated in insertion order, as today.
- **C2 — `agentflow.config_validate.validate_usage(cfg: Config) -> list[Issue]`**: unchanged. It builds
  `_Validator(cfg, Path("."))` and runs only `usage()`, so it reads no repository (the governor relies on that).
- **C3 — `agentflow.config_validate.deprecation_notes(cfg: Config) -> list[Issue]`** and
  **`WORK_SOURCE_DEPRECATED: str`** (a `str.format` template with one `{kind}` field) are unchanged. Notes have level
  `note` and never count toward `validate`'s warning total.
- **C4 — `agentflow.config`** no longer has these four names (`validate`, `validate_usage`, `deprecation_notes`,
  `WORK_SOURCE_DEPRECATED`), nor `_Validator` and the eleven helpers. No other module or test referenced the helpers or
  `WORK_SOURCE_DEPRECATED` at `7f5171a2`. Every other name in `config.py` keeps its signature. `Issue` and
  `ConfigError` stay in `config.py`, and callers still import them from there.
- **C5 — the internal mixin contract (private, no new public name).** `_StepChecks`, `_LaneChecks` and `_HostChecks`
  have no `__init__`. They use only the state that `_Validator.__init__` sets (`self.cfg: Config`, `self.repo: Path`,
  `self.issues: list[Issue]`, `self.roles: set[str]`) and `_Validator`'s `add(level, path, message, fixable=False)` and
  `error(path, message)`, plus methods of any mixin through `self`. Nothing outside `config_validate*.py` imports a
  mixin or `config_validate_rules`.

### Contracts this module needs

- `agentflow.config`: `Config`, `Issue`, the step and phase dataclasses, the constants and helpers that the validator
  reads today. They're imported by name, and nothing about them changes.
- The modules that used to be inline imports, with the same functions as today.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_validate.py agentflow/tests/test_config.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_feature_map.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate          # before and after: the outputs must be byte-identical (it must print "0 warnings")
bin/agentflow explain <lane> --module <id>   # spot check; the golden files under fixtures/explain/ pin it
wc -l agentflow/config.py agentflow/config_validate*.py
```

## Project structure

```
agentflow/config.py                  → types, loader, @refs, shared vocabulary (validator removed)
agentflow/config_validate.py         → validate / validate_usage / deprecation_notes + _Validator assembly
agentflow/config_validate_steps.py   → _StepChecks (conditions, steps, first sections)
agentflow/config_validate_lanes.py   → _LaneChecks (gates, lanes, phases … policy)
agentflow/config_validate_hosts.py   → _HostChecks (route … integrations, hosts, backlog)
agentflow/config_validate_rules.py   → leaf helpers shared by the mixins
agentflow/tests/test_config_validate.py → structural tests for the split (new)
```

## Testing strategy

- **Behaviour is pinned by the existing suite.** The ~22 test files that exercise `validate` keep their assertions
  and change only their imports, so a passing suite shows that every rule, message, level and order survived the
  move. The `explain` golden files (`fixtures/explain/*.txt`) must stay byte-identical.
- **New `agentflow/tests/test_config_validate.py`** (structural, with no fixture pack needed):
  1. `agentflow.config` has none of `_Validator`, `validate`, `validate_usage`, `deprecation_notes`,
     `WORK_SOURCE_DEPRECATED` (C4).
  2. Every `agentflow/config_validate*.py` file is under 1,000 lines.
  3. No `import`/`from … import` statement appears below the module level in any `config_validate*.py` (AST walk).
  4. No method name is defined in more than one of `_StepChecks`, `_LaneChecks` and `_HostChecks`, and
     `_Validator` defines only `__init__`, `add` and `error` itself.
  5. Import order is cycle-safe. In a fresh interpreter (a subprocess with `-I` and the repository on `sys.path`),
     importing `agentflow.governor` and then `agentflow.config_validate` works, and so do the reverse order and
     `agentflow.module_queue` first.
  6. Each method of the old class is still there. The union of the mixins' methods plus `_Validator`'s own equals
     the method set listed in the test (the 95 names at `7f5171a2`), so a method can't be dropped in the move.
- `test_invariants.py` must pass with the new modules: they're reached from `flow.py` (through `cmd_validate`'s
  import and `governor`), their imports are stdlib and `yaml`, and they add no `# noqa`, `# type: ignore` or
  `# pragma: no cover`.
- **Manual equality check (verify step).** Capture `bin/agentflow validate` output on this repository before the change
  (at the fork commit) and after, and diff them. The tests cover the `python` and `node` fixture packs: the
  `test_portability.py` and `test_pack.py` validate cases run on both.

## Boundaries

- **Always:** move method bodies byte-identically and in order; keep the three entry points' signatures; keep every
  file under 1,000 lines; run `uvx ruff@0.17.4 check .` and the touched test files; bump the version with a changelog
  line.
- **Ask first:** changing any validation rule, message, level or check order; renaming or adding a public name;
  adding a re-export or compatibility shim in `config.py`; moving anything from the loader half; an inline import in
  `config_validate*.py`.
- **Never:** change `agentflow/tests/fixtures/explain/*.txt` or `.claude/**` (forbidden paths); edit `.agentflow/**`
  in a run; add a third-party import; add a `noqa`, `type: ignore` or `pragma: no cover`; edit completed plans or
  specs.

## Success criteria

- [ ] `agentflow/config_validate.py` exists with `validate`, `validate_usage` and `deprecation_notes` at their current
      signatures, and `config.py` no longer defines `_Validator`, `validate`, `validate_usage`, `deprecation_notes` or
      the eleven helpers.
- [ ] Every `config_validate*.py` file is under 1,000 lines. `config.py` drops from 4,499 to about 2,100 lines (still
      over the limit, as it already is; shrinking it further is out of scope).
- [ ] `bin/agentflow validate` prints byte-identical output before and after on this repository, and the suite's
      validate tests on the `python` and `node` fixture packs pass unchanged except for imports.
- [ ] `agentflow/tests/fixtures/explain/*.txt` are unchanged.
- [ ] No inline import remains in `config_validate*.py`. The only new inline import is in `governor.py`, and its
      comment names the cycle (D3).
- [ ] `flow.py`, `governor.py`, `config_edit.py` and every test import the validator from `agentflow.config_validate`.
- [ ] `test_config_validate.py`, `test_invariants.py`, `test_portability.py`, `test_packaging.py` and
      `test_feature_map.py` pass, and the full suite passes at verify.
- [ ] `ARCHITECTURES.md` §5 (and its two diagrams), `docs/feature-map.md` and `CLAUDE.md:81` name the new module.
- [ ] The version is bumped in `pyproject.toml` and `pack.ENGINE_VERSION`, with a `CHANGELOG.md` entry.
- [ ] `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Out of scope (deferred)

- Redesigning the validator into per-block modules with their own interfaces (review candidates 2 and 4). The mixins
  here are a mechanical split by line range, not that design (D1).
- Moving the constants block (`config.py:35`–`264`) to a leaf module (candidate 3), and bringing `config.py` itself
  under 1,000 lines.
- Any change to a validation rule, message, level or order, and new config keys.
- Removing the loader's own inline imports in `config.py` (`:905`, `:1725`).
- Breaking the `module_queue`/`retro` → `governor` import edges so that `governor.py` can import `config_validate`
  at the top.

## Decisions

| # | Decision |
|---|---|
| D1 | The validator is split verbatim into three mixin classes in sibling `config_validate_*.py` files, each under 1,000 lines, assembled into `_Validator` in `config_validate.py`; callers import only `config_validate`. (idea q1, answer A) |
| D2 | The module-level helpers (the four checks above the class and the seven below it) live in a leaf module, `config_validate_rules.py`, because more than one mixin calls them; keeping them in `config_validate.py` would make every mixin import its own importer. Derived from D1 and the issue's "no inline import except a real cycle". |
| D3 | The one real cycle left is `config_validate → module_queue / retro / reverts_run → … → governor`, so `governor.py` imports `config_validate` inside the function that calls `validate_usage`, with a comment naming the chain; `config_validate*.py` has no inline import. Derived from the issue's step 3 ("keep one only where a real cycle remains, with a comment saying which"). |
| D4 | `config_edit.py:59`, a caller the issue didn't list, is retargeted like the others (issue step 4: "update callers"). |
| D5 | All four checks `_graph_pattern_problem`, `_label_problem`, `_same_label` and `_bad_source_path` move: every call site is inside `_Validator` and no other module or test imports them (issue step 5). |

## Open Questions

None open.

**Resolved (2026-12-13, API review)**
- I checked C1–C4 against `config.py` at `7f5171a2` (the signatures at `:4433`, `:4446` and `:4455`, plus
  `WORK_SOURCE_DEPRECATED` at `:4440` and `_Validator.__init__`/`add`/`error` at `:2139`). No other spec depends on
  this module. The module has no routes, messages or data models. The only changes are precision edits: C4 now counts
  four names (it said five), C1–C3 state the coercion and the levels, and C5 records the state the mixins share. No
  decision changed and no new question came up.

## Next step

A human approves this spec (`Status: proposed` → `approved`), then `writing-plans`. The change touches none of the
security overlay's paths (`overlays.security.when_paths`), so the plan needs no `security-and-hardening` step.
