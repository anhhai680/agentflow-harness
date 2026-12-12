# issue-182: move the validator out of config.py into config_validate.py — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move `config.py`'s validator (lines `2105`–`4499` at `7f5171a2`) verbatim into `config_validate.py`, three
mixin files and a leaf helpers module, each under 1,000 lines, and change no behaviour.

**Architecture:** `config_validate.py` keeps the three public entry points and assembles
`_Validator(_StepChecks, _LaneChecks, _HostChecks)`. Each mixin file holds one contiguous run of the old class's methods
in their old order. `config_validate_rules.py` is a leaf that holds the module-level helpers. The validator's 16 inline
imports move to the top of the mixin file that uses them. The one cycle that remains (`… → governor`) is broken by one
inline import in `governor.py`.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, pytest, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-issue-182.md` (decisions D1–D5, contracts C1–C5)

## Global Constraints

- Pure move: every method body stays byte-identical. Only these may change: the class a method sits in, import lines,
  and the removal of a method's inline `import`/`from … import` lines (spec Assumptions 2, Design §3).
- Method order never changes. A method may move across a mixin boundary only to keep files under 1,000 lines.
- Every `agentflow/config_validate*.py` file stays under 1,000 lines. `.claude/hooks/check-loc.py` blocks a new file
  over the limit.
- No re-export or shim in `config.py` (C4). The names `validate`, `validate_usage`, `deprecation_notes`,
  `WORK_SOURCE_DEPRECATED`, `_Validator` and the eleven helpers are gone from it.
- `config_validate*.py` contains no inline import. The only new inline import is in `governor.py`, with a comment that
  names the cycle (D3).
- Engine imports stay stdlib + `yaml`. No new `# noqa`, `# type: ignore` or `# pragma: no cover`
  (`test_invariants.py` baseline).
- Never touch `agentflow/tests/fixtures/explain/*.txt`, `.claude/**`, `.agentflow/**`, or completed plans and specs.
- Version bump `3.76` → `3.77` (or past `main`) in `pyproject.toml` and `agentflow/pack.py` `ENGINE_VERSION`, with a
  `CHANGELOG.md` entry.
- `uvx ruff@0.17.4 check .` must print `All checks passed!` before each commit.

## Review Focus

1. **A removed inline import exposes a local name.** If a method both had `from agentflow import X` and assigns `X`
   (or `datetime`, `lessons`, `retro`, `signals`, `precedent`, `gitops`, `work_source`, `backlog_file`) somewhere in its
   body, the name is local for the whole function, and once the import line is gone a read raises `UnboundLocalError`.
   Expected: no method's behaviour changes. Pinned by ruff (`F821`/`F823`) and by the Task 1 Step 6 shadow check.
2. **Import order from other entry points.** `config_edit` (loaded by the dashboard) now imports `config_validate` at
   the top, and that pulls `module_queue`, `retro` and `reverts_run` in eagerly. Expected: importing any of
   `governor`, `module_queue`, `retro`, `reverts_run`, `config_edit`, `dashboard` or `flow` first in a fresh
   interpreter works. Pinned by `test_import_orders_are_cycle_safe` (Task 1).
3. **`validate` called with a `str` repo** (`config_edit` and the tests do this). Expected: it still works through
   `Path(repo)` (C1). Pinned by `test_validate_accepts_a_str_repo` (Task 1).
4. **Issue identity.** Callers compare levels and check `isinstance(…, Issue)` with `config.Issue`. Expected: the
   results are `agentflow.config.Issue` instances, not a copy of the class. Pinned by
   `test_results_are_config_issues` (Task 1).
5. **`validate_usage` reads no repository** (the governor calls it from any cwd). Expected: from a directory that
   isn't a git repo, it returns no error for the `python` fixture pack. Pinned by
   `test_validate_usage_reads_no_repo` (Task 1).

---

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/config_validate.py` (new) | entry points and `_Validator` assembly | `validate(cfg: Config, repo: Path) -> list[Issue]`, `validate_usage(cfg: Config) -> list[Issue]`, `deprecation_notes(cfg: Config) -> list[Issue]`, `WORK_SOURCE_DEPRECATED: str`; private `_Validator` with `__init__(cfg, repo)`, `add(level, path, message, fixable=False)`, `error(path, message)` | `flow.py` (`cmd_validate`, inline as today), `config_edit.py` (top), `governor.py` (inline, D3), tests |
| `agentflow/config_validate_steps.py` (new) | `class _StepChecks`: methods `condition` … `claude_session` (`config.py:2154`–`2900`) | private mixin (C5) | `config_validate.py` only |
| `agentflow/config_validate_lanes.py` (new) | `class _LaneChecks`: methods `gate_definitions` … `policy` (`:2901`–`3583`) | private mixin (C5) | `config_validate.py` only |
| `agentflow/config_validate_hosts.py` (new) | `class _HostChecks`: methods `route` … `backlog` (`:3584`–`4359`) | private mixin (C5) | `config_validate.py` only |
| `agentflow/config_validate_rules.py` (new) | leaf helpers: `_graph_pattern_problem`, `_label_problem`, `_same_label`, `_bad_source_path` (`:2108`–`2136`), `_lane_step_ids`, `_walk_steps`, `_lane_finish_syncs`, `_all_step_ids`, `_condition_names`, `_find_cycle`, `_find_keys` (`:4360`–`4430`) | private functions, signatures unchanged | the three mixins (and `config_validate.py` only if an entry point uses one) |
| `agentflow/config.py` | loses line `2105` (`# ---- validation` banner) to EOF and the imports only that code used | everything else unchanged | 88 modules, as today |
| `agentflow/tests/test_config_validate.py` (new) | structural and contract tests for the split | — | pytest |

Import direction: `config_validate` → mixins → `config_validate_rules` → `config`. Mixins also import the old inline
dependencies at the top. Nothing imports `config_validate` from `config.py` or from a mixin.

Inline import → destination, at `7f5171a2`:
- `config_validate_steps.py`: `gitops` (`:2276`, `:2506`), `pack_fix` (`:2289`), `backlog_file`, `finished`,
  `module_queue`, `work_source` (`:2620`, `:2686`).
- `config_validate_lanes.py`: `from agentflow.guards import has_bash_allow_rule` (`:2989`), `feature_map`, `gitops`
  (`:3253`).
- `config_validate_hosts.py`: `lessons`, `signals` (`:3696`), `backlog_file` (`:3715`), `from datetime import UTC,
  datetime` (`:3830`), `reverts`, `reverts_run` (`:3832`, from `from . import` to `from agentflow import`),
  `from agentflow.hitl import PARKABLE` (`:3895`), `lessons`, `precedent`, `retro` (`:3940`, the same change),
  `work_source` (`:4109`), `integrations_run` (`:4206`), `github_auth` (`:4261`).

If a method moves across a boundary to balance sizes, its imports go with it.

---

### Task 1: Move the validator into `config_validate*.py` and retarget every caller

**Depends on:** none

**Files:**
- Create: `agentflow/config_validate.py`, `agentflow/config_validate_steps.py`, `agentflow/config_validate_lanes.py`,
  `agentflow/config_validate_hosts.py`, `agentflow/config_validate_rules.py`
- Create: `agentflow/tests/test_config_validate.py`
- Modify: `agentflow/config.py:2105-4499` (delete), and its unused imports (`unicodedata`, `posixpath`, `Literal` if
  unused: ruff `F401` decides)
- Modify: `agentflow/flow.py:59`, `agentflow/governor.py:337`, `agentflow/config_edit.py:59`
- Modify (import lines only): `agentflow/tests/test_{switches,issue_status,lessons,ask_cli,portability,autonomy,pack,sync,hardening,work_source,vuln_lane,config,guards,config_edit,design_lane,doubt_flow,constraint,backlog_deprecation,gates,pack_fix}.py`
  and any file Step 1's grep adds

**Interfaces:**
- Consumes: `agentflow.config` names by bare import (`Config`, `Issue`, `Step`, `Phase`, constants, helpers), as the
  moved bodies use them today.
- Produces: `agentflow.config_validate.validate(cfg: Config, repo: Path) -> list[Issue]`,
  `validate_usage(cfg: Config) -> list[Issue]`, `deprecation_notes(cfg: Config) -> list[Issue]`,
  `WORK_SOURCE_DEPRECATED: str`. `Issue` and `ConfigError` stay in `agentflow.config`.

- [ ] **Step 1: Re-check the spec's assumptions with grep (record the results in progress.md)**

Run each of these:
`grep -rnE 'config\.(validate|validate_usage|deprecation_notes|_Validator|WORK_SOURCE_DEPRECATED)\b|setattr\([^)]*config[,.]' agentflow`
`grep -rlnE '\b(validate|validate_usage|deprecation_notes)\b' agentflow --include=*.py`
`grep -nE 'self\.__|super\(\)|_Validator\b' agentflow/config.py`
Expected: the callers are exactly the ones in Files (plus `test_issue_status.py`, which uses `config.validate(...)` at
`:54`, `:91`, `:117`, `:124`, `:138`, so switch it to `config_validate.validate`). The only `setattr` on `config` is
`test_work_source.py:332` (`config.subprocess`), which patches the shared stdlib module and needs no change.
`_Validator` appears only at its definition and in the three entry points. If a new caller shows up, add it to this
task's file list.

- [ ] **Step 2: Write `agentflow/tests/test_config_validate.py` (failing)**

Use `PYTHON_CONFIG`/`tmp_cfg` from `conftest` as `test_config.py` does. `ROOT = Path(__file__).resolve().parents[2]`,
`FILES = sorted((ROOT / "agentflow").glob("config_validate*.py"))`. Tests:

```python
METHODS = {  # _Validator's 95 methods at 7f5171a2, in config.py order
    "__init__", "add", "error", "condition", "conditions", "skill", "prompt", "steps", "unique_ids", "_walk",
    "templates", "brief_overrides", "prompt_drift", "brief", "step", "repeat", "branch", "gates", "small_plan", "batch",
    "project", "agent_rules", "paths", "work_source", "specs_source", "backlog_source", "_backlog_path",
    "backlog_policy", "skills_map", "removed_defaults", "env_inherit", "budgets", "agents", "caps", "read_only_roles",
    "claude_session", "gate_definitions", "affected", "bug_lane", "vuln_lane", "phases", "reconcile_placement",
    "reconcile_steps", "reconcile_order", "lanes", "approval_note", "phase_model", "effort", "context", "memory",
    "graph", "verify", "feature_map", "step_head_context", "issue_policy", "preflight", "guardrails", "watchdog",
    "parallel", "slots", "usage", "vuln", "issue_sync", "policy", "route", "_route_skip", "lessons", "lesson_checks",
    "approval", "autonomy", "keep_mergeable", "auto_merge", "ramp", "hitl", "early_pr_after", "precedent_mode",
    "non_blocking_severities", "overlays", "dashboard", "workspace", "personal_in_pack", "integrations", "host_keys",
    "boards_keys", "boards_finding_type", "claim_ref_on_azure_repos", "boards_sync_keys", "boards_sync_lanes",
    "user_connections", "connection_for_repo", "keychain_tool", "az_tool", "github_token", "pat_values", "backlog",
}
```

1. `test_config_no_longer_has_the_validator`: for each of `_Validator`, `validate`, `validate_usage`,
   `deprecation_notes`, `WORK_SOURCE_DEPRECATED`, `_lane_step_ids`, `_walk_steps`, `_lane_finish_syncs`,
   `_all_step_ids`, `_condition_names`, `_find_cycle`, `_find_keys`, `_graph_pattern_problem`, `_label_problem`,
   `_same_label`, `_bad_source_path`: `assert not hasattr(agentflow.config, name)` (C4).
2. `test_every_validator_file_is_under_1000_lines`: `len(FILES) == 5` and each file's
   `len(text.splitlines()) < 1000`.
3. `test_no_inline_imports`: for each file, parse with `ast`. Every `ast.Import`/`ast.ImportFrom` found by `ast.walk`
   is in `tree.body` (module level).
4. `test_mixin_methods_are_unique_and_validator_defines_three`: the method-name sets of `_StepChecks`, `_LaneChecks`
   and `_HostChecks` (from each class's `__dict__`, functions only) are pairwise disjoint. The set from
   `_Validator.__dict__` is `{"__init__", "add", "error"}`. No mixin defines `__init__`.
5. `test_no_method_was_dropped`: the union of the four sets above `== METHODS`, and `len(METHODS) == 95`.
6. `test_import_orders_are_cycle_safe` (parametrized over `["agentflow.governor", "agentflow.module_queue",
   "agentflow.retro", "agentflow.reverts_run", "agentflow.config_edit", "agentflow.dashboard", "agentflow.flow"]`):
   `subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r}); import {first}; import agentflow.config_validate"], …)`
   returns 0, and so does the reverse order (`config_validate` first, then `first`).
7. `test_validate_accepts_a_str_repo(tmp_cfg)`: with `path = tmp_cfg({})`,
   `validate(load_config(path), str(path.parent.parent)) == validate(load_config(path), path.parent.parent)`.
8. `test_results_are_config_issues(tmp_cfg)`: patch `tmp_cfg` with an unknown condition name in a step (copy the
   patch an existing `test_config.py` error case uses) and check that every item of the result is an
   `agentflow.config.Issue` and that at least one has `level == "error"`.
9. `test_validate_usage_reads_no_repo(tmp_cfg, tmp_path, monkeypatch)`: load `tmp_cfg({})`, then
   `monkeypatch.chdir(tmp_path)` (not a git repo), and `[i for i in validate_usage(cfg) if i.level == "error"] == []`.
10. `test_deprecation_template_has_one_kind_field`: `WORK_SOURCE_DEPRECATED.format(kind="specs")` works and contains
    `specs` (C3).

- [ ] **Step 3: Run the new test to verify it fails**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_validate.py --import-mode=prepend -q`
Expected: FAIL (collection error: `No module named 'agentflow.config_validate'`).

- [ ] **Step 4: Create the five modules by copying line ranges, not retyping**

Copy each range from `agentflow/config.py` with `sed -n 'A,Bp'` (for example
`sed -n '2154,2900p' agentflow/config.py`) so that the bodies stay byte-identical. Then add, above the copied lines:
`from __future__ import annotations`, a docstring ("Part of `config_validate`: checks …"), the stdlib imports, the
`from agentflow.config import …` names, the `config_validate_rules` helpers and the old inline dependencies that the
methods use, and the `class _StepChecks:` / `_LaneChecks` / `_HostChecks` header. In `config_validate.py`: `__init__`,
`add` and `error` (`:2139`–`2153`) under `class _Validator(_StepChecks, _LaneChecks, _HostChecks):`, followed by
`:4433`–`4499` (`validate_usage`, `WORK_SOURCE_DEPRECATED`, `deprecation_notes`, `validate`) as they are.
`Literal` (used by `add`) is imported here. Then delete each inline `import`/`from … import` line in the moved methods
and its trailing comment. If that leaves a blank line that used to separate the import from code (as at `:3831` and
`:3941`), delete it too. Change no other line.

- [ ] **Step 5: Cut `config.py` and retarget callers**

Delete `config.py` from line `2105` (`# ---- validation`) to EOF, and keep the file ending in a single newline. Run
ruff and drop every import it reports as `F401` in `config.py`. Callers (spec Design §4):
- `flow.py:59` → `from agentflow.config_validate import deprecation_notes, validate` (stays inside `cmd_validate`).
- `config_edit.py:59`: remove `validate` from the `agentflow.config` list and add the top-level
  `from agentflow.config_validate import validate`.
- `governor.py:337` → `issues = config_validate.validate_usage(fresh)`, with the line
  `from agentflow import config_validate  # inline: config_validate -> module_queue/retro/reverts_run -> governor`
  at the start of `current_usage`'s `try:` body.
- Tests: only import lines change. The validator names come from `agentflow.config_validate`, everything else still
  from `agentflow.config`. In `test_issue_status.py`, `config.validate(` → `config_validate.validate(`. Change no
  assertion.

- [ ] **Step 6: Check that the move is byte-identical and nothing is shadowed**

Run `uvx ruff@0.17.4 check .` and expect `All checks passed!` (`F821`/`F823`/`F401` catch a missing, shadowed or
unused name). Then confirm byte identity with a one-off check that you don't commit: for every method in `METHODS`,
the source segment of the method in the new file (`ast.get_source_segment`) must equal its segment in
`git show 7f5171a2:agentflow/config.py`, after the removed inline-import lines (and their trailing blank line) are
taken out. Do the same for the eleven helpers and the three entry points. For each of the old inline names, grep the
method that used it for an assignment to that name (`^\s+NAME\s*=`, `for NAME in`, `as NAME`). Expected: no hits.
Record the outcome in progress.md.

- [ ] **Step 7: Run the touched tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_validate.py agentflow/tests/test_config.py agentflow/tests/test_config_edit.py agentflow/tests/test_governor.py agentflow/tests/test_work_source.py agentflow/tests/test_issue_status.py --import-mode=prepend -q`
Then: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_pack.py --import-mode=prepend -q`
Then: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_switches.py agentflow/tests/test_lessons.py agentflow/tests/test_ask_cli.py agentflow/tests/test_autonomy.py agentflow/tests/test_sync.py agentflow/tests/test_hardening.py agentflow/tests/test_vuln_lane.py agentflow/tests/test_guards.py agentflow/tests/test_design_lane.py agentflow/tests/test_doubt_flow.py agentflow/tests/test_constraint.py agentflow/tests/test_backlog_deprecation.py agentflow/tests/test_gates.py agentflow/tests/test_pack_fix.py --import-mode=prepend -q`
Expected: all pass. Also run `wc -l agentflow/config.py agentflow/config_validate*.py`: every `config_validate*`
file is under 1,000 lines and `config.py` is about 2,104. Run `git diff --stat agentflow/tests/fixtures/explain/`:
empty.

- [ ] **Step 8: Check that `agentflow validate` prints the same output**

Run `bin/agentflow validate` and compare it with the same command's output at the fork commit (run it from a
throwaway `git worktree add` of `7f5171a2` outside the repo, or read the `0 warnings` line the define phase recorded).
Expected: byte-identical, ending in `0 warnings`.

- [ ] **Step 9: Commit** (the runner commits in an agentflow run)

`git add agentflow/config.py agentflow/config_validate*.py agentflow/flow.py agentflow/governor.py agentflow/config_edit.py agentflow/tests/`
Message: "Move the config validator from config.py into config_validate.py and its mixin modules."

---

### Task 2: Docs, changelog and version bump

**Depends on:** Task 1

**Files:**
- Modify: `ARCHITECTURES.md` (§5 **Config** row near `:320`, diagrams near `:119` and `:199`)
- Modify: `docs/feature-map.md:19` (code links)
- Modify: `CLAUDE.md:81`
- Modify: `CHANGELOG.md`, `pyproject.toml:7`, `agentflow/pack.py:27`

**Interfaces:**
- Consumes: the file names from Task 1's File Structure.
- Produces: none.

- [ ] **Step 1: Update the docs**

- `ARCHITECTURES.md` §5 Config row: add `config_validate.py` (with `config_validate_steps.py`, `_lanes.py`,
  `_hosts.py`, `_rules.py`) as "check a config against the checkout". In the two diagrams, `config.py` builds the
  dataclasses and `config_validate.py` validates them.
- `docs/feature-map.md:19`: the validate entry's code links name `config_validate.py`.
- `CLAUDE.md:81`: "`config.py` resolves `@a.b.c` references and implements `validate`" →
  "`config.py` resolves `@a.b.c` references; `config_validate.py` implements `validate`".
- Don't edit finished plans or specs.

- [ ] **Step 2: Changelog and version**

Under `## [Unreleased]` → `### Changed`: "The config validator moved from `config.py` to `config_validate.py`: import
`validate`, `validate_usage` and `deprecation_notes` from `agentflow.config_validate`." Then set the version to
`3.77` in `pyproject.toml` and in `ENGINE_VERSION` (or past `main`'s version if it has moved: check it with
`git show origin/main:pyproject.toml`). Rename `## [Unreleased]` to `## [3.77] - <today>` and add an empty
`## [Unreleased]` above it. Leave `.agentflow/config.yaml`'s `version:` alone.

- [ ] **Step 3: Run the doc and packaging tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_feature_map.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: PASS. Then `uvx ruff@0.17.4 check .` should print `All checks passed!`, and `bin/agentflow validate` should
print `0 warnings`.

- [ ] **Step 4: Commit** (the runner commits in an agentflow run)

`git add ARCHITECTURES.md docs/feature-map.md CLAUDE.md CHANGELOG.md pyproject.toml agentflow/pack.py`
Message: "Document config_validate.py and bump the version to 3.77."
