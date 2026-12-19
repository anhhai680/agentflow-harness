# Issue 227: move flow.py's read-only commands and their printers into `views_cli.py`: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the 17 read-only definitions (`status`, `inbox`, `agents`, `metrics`, `scorecard`, `lessons`, `dashboard`, the `--watch` loop and their printers) out of `agentflow/flow.py` into a new `agentflow/views_cli.py`, unedited, so `flow.py` drops from 1,299 to about 930 lines, under the 1,000 limit.

**Architecture:** A pure move. `views_cli.py` takes the definitions in the spec's §1 order and imports three `cli_context` names at the top. Every other `agentflow` import stays lazy inside the function bodies. `flow.py` keeps `build_parser`, `main` and the other commands, and imports back the ten names its remaining code uses. The only test change is one import and two references.

**Tech Stack:** Python 3.12 stdlib + `pyyaml`; pytest via `uv`; ruff 0.17.4.

**Spec:** `docs/specs/agentflow-issue-227.md` (decisions D1–D5, contracts C1–C3). Line numbers below are the ones at the fork commit `880b0eef`. They equal the numbers at `HEAD` because the branch's later commits touch only `backlog.yml` and the spec.

## Global Constraints

- A pure move. Each moved definition keeps its name (leading underscore included), signature, annotations, body, docstring and comments, byte for byte, in the spec's §1 order (Boundaries "Always" and "Never: rename").
- `views_cli.py` never imports `agentflow.flow`, at the top or in a function (C2).
- `views_cli.py`'s top-level imports are exactly the spec's "Code style" block: the module docstring, `from __future__ import annotations`, `argparse`, `json`, `re`, `from pathlib import Path` and `from agentflow.cli_context import _find_repo, _human_errors, _load_cfg`. Every other `agentflow` import stays lazy, and so do the function-level stdlib imports (`datetime`, `errno`, `secrets`, `json as _json`) (spec §2).
- `flow.py` imports exactly `from agentflow.views_cli import (_print_retro_due, _print_usage_wait, _table, cmd_agents, cmd_dashboard, cmd_inbox, cmd_lessons, cmd_metrics, cmd_scorecard, cmd_status)` at module level. The import goes after the `run_cli` import and before `__all__`, with no `__all__` entry, and `flow.py` re-exports nothing else (D2, C3).
- `flow.py` keeps all its stdlib imports and all nine `cli_context` names (spec Assumption 5). `build_parser`, `_VERDICT_MARK`, `_explain_row`, `cmd_explain`, `cmd_next`, `cmd_queue`, `cmd_workspace_list`, the control commands, `_continue_flags` and `_since_date` stay unchanged. The `# ---- run control and live views` comment (`:570`) stays, unedited, above `cmd_pause` (D4).
- Tests change only in the import and the two references of spec §4. No assertion, fixture or expected output changes. `agentflow/tests/fixtures/` (the `explain/*.txt` goldens included) doesn't change.
- No new `# noqa`, `# type: ignore` or `# pragma: no cover`; no third-party import; no project string.
- Completed plans, approved specs and proposals are records: never edit the `flow.*` names in them.
- Version: the next minor, `3.91` → `3.92` (or past whatever `main` holds when Task 2 runs), in `pyproject.toml` and `agentflow/pack.py` `ENGINE_VERSION`. No `pack_fix.py` `Retired` entry, since no prompt changes. No change to the feature map, playbook §14 or `config_edit.py` (spec Assumption 2).
- Every Python file stays under 1,000 lines (`views_cli.py` ≈ 385, `flow.py` ≈ 930).
- `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Review Focus

1. **`flow.py` run as a script** (`bin/agentflow`): the `views_cli` import must sit beside the `cli_context`, `graph_cli` and `run_cli` imports, after the `sys.path` insert and before `__all__`. Otherwise the CLI fails to start. Pinned by `test_portability.py` and `test_layout.py` (Task 1 Step 6).
2. **`next` and `workspace list` still print their lines:** after the move, `cmd_next` and `cmd_workspace_list` reach `_print_retro_due`, `_print_usage_wait` and `_table` only through the import-back. A name missing from it is an F821, or a `NameError` at run time. Pinned by ruff (Step 8) and by `test_next_queue.py`, `test_retro.py` and `test_workspace_cli.py` (Step 6).
3. **An import cycle, or `views_cli` loading `flow`** (C2): `import agentflow.views_cli` must not put `agentflow.flow` in `sys.modules`. Pinned by the grep and the `sys.modules` check in Task 1 Step 7.
4. **A lazy import turned top-level, or a body edited while moving:** either one changes import cost, or the rule that a switched-off host's modules are never imported (`dashboard`, `repo_context`, `doctor`). Pinned by the one-time `ast` comparison (Step 5), which compares source text byte for byte.
5. **Dashboard and `--watch` patches still land:** `test_workspace_cli.py` and `test_dashboard.py` patch `dashboard`, `views` and `layers` on those modules, and the moved code imports them lazily, so the patches still reach it. A failure there means a lazy import was hoisted. Pinned by Step 6's first test run.

## File Structure

| File | Change | Responsibility / interface | Imported by |
|---|---|---|---|
| `agentflow/views_cli.py` | **Create** | The read-only commands, the `--watch` loop and their printers: the 17 names of spec §1 (C1). Notably the seven `cmd_status`, `cmd_inbox`, `cmd_agents`, `cmd_metrics`, `cmd_scorecard`, `cmd_lessons`, `cmd_dashboard`, each `(args: argparse.Namespace) -> int`. Also `_print_retro_due(cfg, repo: Path) -> None`, `_print_usage_wait(cfg) -> None`, `_table(rows: list[list[str]]) -> list[str]`, `_print_run_detail(run) -> None` and `_watch(args: argparse.Namespace, build) -> int`. Its top-level imports are the stdlib and `agentflow.cli_context` only. | `flow.py` (module level), `test_worktree_cleanup.py` |
| `agentflow/flow.py` | Modify | Loses `:175-349` (`_print_retro_due` … `cmd_inbox` and the two blank lines after it), `:573-683` (`_watch` … `cmd_lessons` and the two blank lines after it) and `:756-840` (`_user_file_shown` … `cmd_dashboard` and the two blank lines after it). Gains the `views_cli` import. | unchanged (tests only) |
| `agentflow/tests/test_worktree_cleanup.py` | Modify | one import and two references (spec §4) | — |
| `ARCHITECTURES.md`, `docs/large-files.md`, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | Modify | docs and version (Task 2) | — |

No security overlay path is touched (spec Assumption 1). The lazy `dashboard`, `layers` and `doctor` imports move unedited, so nothing about what the dashboard binds to, or how a printed value is escaped, changes. The one-time comparison (Task 1 Step 5) is the check that they moved unedited.

---

### Task 1: Move the read-only commands into `agentflow/views_cli.py`

**Depends on:** none

This task is atomic: the retargeted test, `flow.py` and the new module break each other if they are split.

**Files:**
- Create: `agentflow/views_cli.py`
- Modify: `agentflow/flow.py:28-30,175-349,573-683,756-840`
- Test: `agentflow/tests/test_worktree_cleanup.py:656,659,665`

**Interfaces:**
- Consumes: `agentflow.cli_context._find_repo() -> Path`, `_load_cfg(args)` and `_human_errors()` (issue-224 C1).
- Produces: `agentflow.views_cli`, with the 17 names of spec §1 (C1). `flow._print_retro_due`, `flow._print_usage_wait`, `flow._table` and the seven `flow.cmd_*` are the same objects as the `views_cli` names. The other seven moved names (`_money`, `_spend`, `_print_run_detail`, `_print_last_pass`, `_watch`, `_user_file_shown`, `_dashboard_notes`) are no longer attributes of `flow` (C3).

- [ ] **Step 1: Retarget the test (the failing test)**

Make exactly these edits and nothing else (spec §4). In `test_status_shows_worktree_removed`, `flow` has no other use, so the import is replaced, not kept:

| File:line | Today | After |
|---|---|---|
| `test_worktree_cleanup.py:656` | `from agentflow import flow` | `from agentflow import views_cli` |
| `test_worktree_cleanup.py:659` | `flow._print_run_detail(run)` | `views_cli._print_run_detail(run)` |
| `test_worktree_cleanup.py:665` | `flow._print_run_detail(other)` | `views_cli._print_run_detail(other)` |

These stay unchanged on purpose, because none of them reaches the moved code: `test_ask_cli.py:215` (`"agentflow.flow._load_cfg"`, drives `ask`), `test_guards.py:364` (`flow._find_repo`, drives `validate`) and `test_next_queue.py:563,573,894,985` (`"agentflow.flow._preflight"`, drive `queue`). Tests that drive commands through `flow.main([...])` don't change either.

- [ ] **Step 2: Run the retargeted test and see it fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest "agentflow/tests/test_worktree_cleanup.py::test_status_shows_worktree_removed" --import-mode=prepend -q`
Expected: FAIL with `ImportError: cannot import name 'views_cli' from 'agentflow'`.

- [ ] **Step 3: Create `agentflow/views_cli.py`**

Make the header exactly the spec's "Code style" block: the module docstring, `from __future__ import annotations`, `argparse`, `json`, `re`, `from pathlib import Path`, and `from agentflow.cli_context import _find_repo, _human_errors, _load_cfg`. Add no uv script header and no `sys.path` code: only `flow.py` is run as a script. Then copy these ranges, unedited and in this order, with two blank lines between top-level definitions:
1. `flow.py:175-347` (`_print_retro_due` through `cmd_inbox`);
2. `flow.py:573-681` (`_watch` through `cmd_lessons`), without the section comment at `:570` (D4);
3. `flow.py:756-838` (`_user_file_shown` through `cmd_dashboard`).

The research grep found that the moved bodies use, at module level, only `argparse`, `json`, `re`, `Path`, `_find_repo`, `_human_errors` and `_load_cfg`, and no other top-level `flow.py` name. Ruff in Step 8 has the final word.

- [ ] **Step 4: Cut the blocks from `flow.py` and import the ten names**

Delete `flow.py:756-840`, then `:573-683`, then `:175-349` (bottom first, so the line numbers hold). This leaves two blank lines between `cmd_init` and `_VERDICT_MARK`, between the section comment's two trailing blank lines and `cmd_pause`, and between `cmd_attach` and `_continue_flags`. After the `run_cli` import (`:28-29`) and before `__all__` (`:30`), add:

```python
from agentflow.views_cli import (_print_retro_due, _print_usage_wait, _table, cmd_agents, cmd_dashboard, cmd_inbox,
                                 cmd_lessons, cmd_metrics, cmd_scorecard, cmd_status)
```

Leave every stdlib import, the `cli_context` import and `__all__` unchanged. Don't touch `build_parser`.

- [ ] **Step 5: Run the one-time move comparison**

This check comes from the spec's "Testing strategy". Report its output in the task summary; don't commit it. Write a throwaway script under `/tmp` (not in the repo). It parses `git show 880b0eef:agentflow/flow.py` and the new `agentflow/views_cli.py` with `ast`. For each of the 17 names, it takes the `FunctionDef`'s source segment (`ast.get_source_segment`) and checks three things: the name is defined exactly once at top level in `views_cli.py`; its text equals the fork commit's; and the name is no longer defined at top level in the new `flow.py` (an imported-back name is an `ImportFrom`, not a definition). Run it with `uv run --no-project python /tmp/<script>.py`.
Expected: 17 matches, 0 differences, 0 still defined in `flow.py`.

- [ ] **Step 6: Run the tests and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_worktree_cleanup.py agentflow/tests/test_workspace_cli.py agentflow/tests/test_dashboard.py agentflow/tests/test_control_cmds.py --import-mode=prepend -q`
Expected: all pass.

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_hitl.py agentflow/tests/test_state.py agentflow/tests/test_next_queue.py agentflow/tests/test_retro.py agentflow/tests/test_lessons.py agentflow/tests/test_scorecard.py --import-mode=prepend -q`
Expected: all pass, with no test file edited.

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_switches.py agentflow/tests/test_user_seed.py agentflow/tests/test_run_cap.py agentflow/tests/test_slots.py --import-mode=prepend -q`
Expected: all pass, with no test file edited.

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py agentflow/tests/test_layout.py agentflow/tests/test_explain_golden.py --import-mode=prepend -q`
Expected: all pass. This shows that `views_cli.py` is reached from `flow.py` and imports only the stdlib and `yaml`, that it adds no suppression marker, that `flow.py` still runs as a script, and that the `explain` output is byte-identical.

If a test fails only because a patch on `flow.<name>` no longer reaches a moved caller, move its target to `views_cli` (spec §4) and record it in the task summary. Any other test edit is "Ask first" (spec Boundaries): stop with `needs_human`.

- [ ] **Step 7: Check the import direction and leftovers (C2, C3)**

Run: `grep -n -E 'from agentflow import .*\bflow\b|agentflow\.flow' agentflow/views_cli.py`
Expected: no output.

Run: `grep -rn -E 'flow\.(_money|_spend|_print_run_detail|_print_last_pass|_watch|_user_file_shown|_dashboard_notes)\b' agentflow`
Expected: no output.

Run: `uv run --no-project --with pyyaml python -c "import sys, agentflow.views_cli; assert 'agentflow.flow' not in sys.modules, 'flow was imported'"`
Expected: exits 0 with no output.

Run: `git diff --exit-code -- agentflow/tests/fixtures/`
Expected: exits 0.

Run: `wc -l agentflow/flow.py agentflow/views_cli.py`
Expected: `flow.py` about 930 lines (1,299 − 371 + 2), and `views_cli.py` under 1,000 (≈ 385). Note both numbers for Task 2.

- [ ] **Step 8: Lint**

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!` Fix any F401, F821 or I001 by adjusting imports only, never a moved body.

- [ ] **Step 9: Commit** (in an agentflow run, the runner commits)

```bash
git add agentflow/views_cli.py agentflow/flow.py agentflow/tests/test_worktree_cleanup.py
git commit -m "Move flow.py's read-only commands and their printers into views_cli.py"
```

---

### Task 2: Docs, changelog and version bump

**Depends on:** Task 1

**Files:**
- Modify: `ARCHITECTURES.md:268` (new row under it)
- Modify: `docs/large-files.md:3,24` (the recount sentence and the `flow.py` row), and the ranks of rows 19–23
- Modify: `CHANGELOG.md:8`
- Modify: `pyproject.toml:7`, `agentflow/pack.py:27`
- Test: `agentflow/tests/test_packaging.py`

**Interfaces:**
- Consumes: Task 1's `agentflow/views_cli.py` and the new `wc -l agentflow/flow.py` count.
- Produces: nothing that code uses.

- [ ] **Step 1: `ARCHITECTURES.md` §5.1**

Under the `run_cli.py` row (`:268`), add a row `| | \`views_cli.py\` | ... |` that says the following. The read-only commands (`cmd_status`, `cmd_inbox`, `cmd_agents`, `cmd_metrics`, `cmd_scorecard`, `cmd_lessons`, `cmd_dashboard`), the `--watch` loop `_watch` and their printers (`_print_run_detail`, `_print_last_pass`, `_table`, `_spend`); they print what `views`, `metrics`, `scorecard` and `hitl` compute. Dispatched by `flow.py`'s parser, with `_print_retro_due`, `_print_usage_wait` and `_table` reused by `next` and `workspace list`; imports `cli_context`, never `flow`. Leave the `flow.py` row (`:265`) as it is.

- [ ] **Step 2: `docs/large-files.md`**

Delete the `flow.py` row (`:24`, rank 18), and renumber `agents.py`, `graph_map.js`, `graph_http_script.py`, `vuln.py` and `gates.py` from 19–23 to 18–22, keeping their order and counts. On line 3, shorten the issue-226 clause's closing parenthetical, `(\`flow.py\` 1299 lines at the issue-226 build; the commit is this change's own)`, to `(1299 lines)`. Before the sentence's final period, add one more clause: `, and again on 2026-12-19, after issue 227 moved its read-only commands into \`views_cli.py\` (\`flow.py\` <N> lines, under 1,000, so it has no row; the commit is this change's own)`, where `<N>` is Task 1's count. Add no row for `views_cli.py`.

- [ ] **Step 3: Changelog and version**

Under `## [Unreleased]`, add a `### Changed` line: `` The read-only commands (`status`, `inbox`, `agents`, `metrics`, `scorecard`, `lessons`, `dashboard`), the `--watch` loop and their printers moved from `flow.py` into `views_cli.py`, bringing `flow.py` under 1,000 lines. No change to any command, flag, table, output or exit code (#227). `` Then bump the version per CLAUDE.md "Changelog and versions". Check `git show origin/main:pyproject.toml` first, and go past `main` if it has moved. Set `pyproject.toml` `version` and `agentflow/pack.py` `ENGINE_VERSION` both to `3.92`. Rename `## [Unreleased]` to `## [3.92] - 2026-12-19` and add a fresh, empty `## [Unreleased]` above it. Don't touch `.agentflow/config.yaml`'s `version:` or `engine:`.

- [ ] **Step 4: Verify**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_feature_map.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: all pass.

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

- [ ] **Step 5: Commit** (in an agentflow run, the runner commits)

```bash
git add ARCHITECTURES.md docs/large-files.md CHANGELOG.md pyproject.toml agentflow/pack.py
git commit -m "Document views_cli.py and bump the version to 3.92"
```

---

## Spec coverage

| Spec item | Task |
|---|---|
| §1 what moves (17 names, order; D3 dashboard helpers; D4 section comment stays) | Task 1 Steps 3–5 |
| §2 new module, top-level vs lazy imports, never imports `flow` | Task 1 Steps 3, 5, 7 |
| §3 `flow.py` imports the ten names; no stdlib import leaves | Task 1 Steps 4, 8 |
| §4 test edits, and the patch sites left unchanged | Task 1 Step 1 |
| §5 ARCHITECTURES §5.1, large-files (D5), changelog, version | Task 2 |
| C1–C3 | Task 1 Steps 5–7 |
| Testing strategy: one-time comparison, fixtures unchanged, portability, invariants, C2 grep | Task 1 Steps 5–7 |
| Success criteria: lint, packaging, invariants, portability, feature map, line counts | Task 1 Steps 6–8; Task 2 Step 4 |
