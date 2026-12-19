# Spec: flow.py: move the read-only commands and their printers into `views_cli.py` — V1

Status: proposed

**Depends on:** issue-224

Module `issue-227`, from GitHub issue #227 ("flow.py: move the read-only commands and their printers into one module").
It is candidate 5 of 5 from an architecture review of `agentflow/flow.py`, marked speculative by the issue. It needs
#224 (`cli_context.py`, CHANGELOG 3.88), which has landed, and is related to #225 (`graph_cli.py`, 3.89), #226
(`run_cli.py`, 3.90), both landed, and #228 (not landed). This spec is built on the issue and on the two answers to the
run's idea questions (D1, D2). Line numbers are those at `880b0eef`; the issue's line numbers predate #225 and #226 and
are stale.

In short:

- It is a **pure move with no behaviour change**. The read-only commands (`status`, `inbox`, `agents`, `metrics`,
  `scorecard`, `lessons`, `dashboard`), the `--watch` loop and the printers they use leave `flow.py` for a new
  `agentflow/views_cli.py`. Each one keeps its name, signature, body, docstring and comments.
- `flow.py` keeps `build_parser`, `main` and the other commands. It imports back only the names its remaining code uses.
- `views_cli.py` imports nothing from `flow.py`. Existing tests change only in an import or a reference.

## Objective

`flow.py` is 1,299 lines (`docs/large-files.md`, after #224–#226), and CLAUDE.md limits a source file to 1,000. About
370 of those lines print what `views.py`, `metrics.py`, `scorecard.py`, `hitl.py` and `repo_context.py` compute. The
handlers are shallow (each one's interface, `args` to an exit code, is about as wide as its body), so the gain is size
and grouping, not depth: the issue says this move gains less locality than #225 or #226.

**Who uses it:** contributors. Operators see no change: every command, flag, table, column, message, exit code and the
`--watch` refresh stay the same.

**What success looks like:** the read-only commands live in one module of about 380 lines. `flow.py` is about 365 lines
shorter (near 935), which brings it **under the 1,000 limit** without #228. The issue's optional close ("if `flow.py` is
already under 1,000 lines once #225, #226 and #228 have landed") does not apply: #228 has not landed, and `flow.py` is
1,299 lines without it.

## Assumptions

1. Neither `views_cli.py` nor `flow.py` is a security overlay path (CLAUDE.md "Invariants"). The moved code reaches
   `dashboard`, `layers` and `doctor.printable` only through lazy imports that move unedited, so nothing about what
   the dashboard binds to, or how a repository-supplied value is escaped before it is printed, changes.
2. Nothing operator-facing changes: no command, tab, config key or prompt. So `docs/feature-map.md`, playbook §14,
   `config_edit.py` and `pack_fix.py` don't change. `test_feature_map.py` reads the commands from `build_parser`, which
   stays in `flow.py`, and the feature map has no Code link to `flow.py`.
3. No engine module imports `flow` (checked with grep); only tests do. So the only callers to retarget are tests.
4. The moved block has no `# noqa`, `# type: ignore` or `# pragma: no cover`, so the `test_invariants.py` baseline
   doesn't change.
5. The moved code calls only `_find_repo`, `_human_errors` and `_load_cfg` from `cli_context` (checked with grep), and
   at module level uses `argparse`, `json`, `re` and `Path`. All four are still used by the code that stays in
   `flow.py` (`json` at `:131,388,543,1260`, `re` at `:852`), so no stdlib import leaves `flow.py`.

## Design

### 1. What moves

These definitions, in this order, and nothing else:

| Name | Today (`flow.py`) | Role | Other users that stay in `flow.py` |
|---|---|---|---|
| `_print_retro_due(cfg, repo)` | `:175` | the "Retro due" line | `cmd_next` (`:402`) |
| `_print_usage_wait(cfg)` | `:186` | `next`'s usage-window line | `cmd_next` (`:403`) |
| `_money(value)` | `:195` | a dollar amount or `-` | none |
| `_spend(state)` | `:199` | a run's spend and budget | none |
| `_table(rows)` | `:208` | left-aligned text columns | `cmd_workspace_list` (`:1275`) (D2) |
| `_print_run_detail(run)` | `:213` | `status <run>` | none |
| `_print_last_pass(repo)` | `:253` | the last `sync-prs` pass | none |
| `cmd_status(args)` | `:272` | `agentflow status` | `build_parser` (`:903`) |
| `cmd_inbox(args)` | `:304` | `agentflow inbox` | `build_parser` (`:915`) |
| `_watch(args, build)` | `:573` | the `--watch` loop of `status` and `agents` | none |
| `cmd_agents(args)` | `:591` | `agentflow agents` | `build_parser` (`:910`) |
| `cmd_metrics(args)` | `:604` | `agentflow metrics` | `build_parser` (`:1068`) |
| `cmd_scorecard(args)` | `:632` | `agentflow scorecard` | `build_parser` (`:1078`) |
| `cmd_lessons(args)` | `:668` | `agentflow lessons` | `build_parser` (`:1083`) |
| `_user_file_shown()` | `:756` | the user file's printable path | none |
| `_dashboard_notes(plan)` | `:767` | a workspace dashboard's notes before it serves | none |
| `cmd_dashboard(args)` | `:798` | `agentflow dashboard` | `build_parser` (`:1138`) |

The issue names the commands and printers; `_user_file_shown` and `_dashboard_notes` are not named, but only
`cmd_dashboard` calls them, so they go with it (D3). The section comment
`# ---- run control and live views` (`:570`) stays in `flow.py`, unedited, above `cmd_pause` (D4). `_VERDICT_MARK`,
`_explain_row`, `cmd_explain`, `cmd_next`, `cmd_queue`, `cmd_workspace_list`, the control commands (`pause`, `cancel`,
`archive`, `attach`), `_continue_flags`, `_since_date` and `build_parser` stay.

### 2. The new module (D1)

`agentflow/views_cli.py` gets a module docstring that says what it is: the read-only commands (`status`, `inbox`,
`agents`, `metrics`, `scorecard`, `lessons`, `dashboard`), the `--watch` loop and their printers, which print what
`views`, `metrics`, `scorecard`, `hitl` and `repo_context` compute; `flow.py`'s parser dispatches here and its `next`
and `workspace list` reuse `_print_retro_due`, `_print_usage_wait` and `_table`; it never imports `flow`.

- **Top-level imports:** `from __future__ import annotations`, then `argparse`, `json`, `re` and
  `from pathlib import Path`, and `from agentflow.cli_context import _find_repo, _human_errors, _load_cfg`. The plan
  confirms the exact list against the bodies so ruff's F401 and F821 stay clean.
- **The other `agentflow` imports stay lazy,** inside the function bodies, as they are today (`retro`, `module_queue`,
  `state`, `views`, `pr_sync_run`, `config`, `hitl`, `park`, `reverts_run`, `scorecard`, `layers`, `doctor`,
  `dashboard`, `repo_context`), and so do the function-level stdlib imports (`datetime`, `errno`, `secrets`, and
  `json as _json`). This keeps import cost and the rule that a switched-off host's modules are never imported.
- It never imports `agentflow.flow`, at the top or inside a function.
- Every name keeps its spelling, leading underscore included. Internal calls (`cmd_status` → `_watch`,
  `_print_run_detail`, `_spend`, `_table`, `_print_last_pass`, `_print_retro_due`; `_spend` → `_money`;
  `cmd_dashboard` → `_dashboard_notes` → `_user_file_shown`) resolve inside `views_cli`.

### 3. How `flow.py` uses it (D2)

`flow.py` imports, at module level, after the `run_cli` import and before `__all__`, exactly the moved names its
remaining code uses:

```python
from agentflow.views_cli import (_print_retro_due, _print_usage_wait, _table, cmd_agents, cmd_dashboard, cmd_inbox,
                                 cmd_lessons, cmd_metrics, cmd_scorecard, cmd_status)
```

Each is used by `build_parser`, `cmd_next` or `cmd_workspace_list` (section 1's last column), so the import needs no
`__all__` entry. `flow.py` re-exports nothing else from `views_cli`. No stdlib import leaves `flow.py` (Assumption 5),
and `_find_repo`, `_human_errors` and `_load_cfg` stay in its `cli_context` import because the remaining commands use
them.

### 4. Existing tests

A reference lands where the name is defined. After the move, `_print_run_detail` is no longer an attribute of `flow`.
The tests change as follows, and in no other way:

| Test | Today | Change |
|---|---|---|
| `test_worktree_cleanup.py:656,659,665` | local `from agentflow import flow`; call `flow._print_run_detail` | `from agentflow import views_cli`; call `views_cli._print_run_detail` |

No test monkeypatches a moved name or a name the moved code looks up through `flow` (checked with grep: the patches on
`flow` are `_find_repo` in `test_guards.py:364`, which drives `validate`, `_load_cfg` in `test_ask_cli.py:215`, which
drives `ask`, and `_preflight` in `test_next_queue.py`, which drives `queue`; none reaches the moved code).
`test_workspace_cli.py` patches `dashboard`, `views` and `layers` themselves, which the moved code imports lazily, so
those patches still land. Tests that drive commands through `flow.main([...])` don't change. If a test fails after the
move only because a patch on `flow.<name>` no longer reaches a moved caller, its target moves to `views_cli`. No
assertion, fixture or expected output changes.

### 5. Docs, changelog, version

Only living docs change. Completed plans, approved specs and proposals stay as records.

- `ARCHITECTURES.md` §5.1 "Module reference" gets a **CLI** row for `views_cli.py`, under `run_cli.py`: the read-only
  commands (`cmd_status`, `cmd_inbox`, `cmd_agents`, `cmd_metrics`, `cmd_scorecard`, `cmd_lessons`, `cmd_dashboard`),
  the `--watch` loop `_watch` and their printers (`_print_run_detail`, `_print_last_pass`, `_table`, `_spend`); they
  print what `views`, `metrics`, `scorecard` and `hitl` compute. Dispatched by `flow.py`'s parser, with
  `_print_retro_due`, `_print_usage_wait` and `_table` reused by `next` and `workspace list`; imports `cli_context`,
  never `flow`. The `flow.py` row keeps its command list, as it did for `graph_cli.py` and `run_cli.py`.
- `docs/large-files.md`: `flow.py` drops under 1,000 lines, so its row leaves the table (the file lists only files over
  1,000 lines), and the header's recount sentence gets one more clause, naming issue 227, `views_cli.py` and
  `flow.py`'s new line count. The other rows keep their order; the five below it (`agents.py` to `gates.py`, ranks
  19–23) move up one rank.
  `views_cli.py` is under 1,000 lines, so it gets no row. (The issue's to-do asks that the file "shows `flow.py`'s new
  line count"; the header sentence is where it shows.)
- `CHANGELOG.md` gets one `Changed` line under `## [Unreleased]`. The version goes to the next minor (`3.91` → `3.92`,
  or past whatever `main` holds then) in `pyproject.toml` and `pack.ENGINE_VERSION`, per CLAUDE.md "Changelog and
  versions". No `pack_fix.py` `Retired` entry, since no prompt changes.

## Contracts

### Contracts this module provides

The module has no route, message or stored data model. Its contracts are between Python modules.

- **C1: `agentflow.views_cli`** defines the 17 names of section 1, each with today's signature, annotations, return
  value, printed output, exit code and exceptions, copied unedited. In particular:
  - `cmd_status`, `cmd_inbox`, `cmd_agents`, `cmd_metrics`, `cmd_scorecard`, `cmd_lessons`, `cmd_dashboard`, each
    `(args: argparse.Namespace) -> int`, the parser's `func` for its command.
  - `_print_retro_due(cfg, repo: Path) -> None` and `_print_usage_wait(cfg) -> None`: one line or nothing, never an
    error.
  - `_table(rows: list[list[str]]) -> list[str]`: each row's cells padded to the column's width, joined by two spaces,
    right-stripped. Callers pass a non-empty list whose rows all have the first row's length (a header row included),
    as today; an empty list raises `IndexError`, unchanged.
  - `_print_run_detail(run) -> None`: the lines of `status <run>`.
  - `_watch(args: argparse.Namespace, build) -> int`: `build` is a callable `(cfg, repo: Path) -> str`; the loop
    returns `0` on `KeyboardInterrupt` and `1` with an `error: …` line on a `_human_errors()` error.
  - The other private names keep today's signatures: `_money(value: float | None) -> str`, `_spend(state: dict) -> str`,
    `_print_last_pass(repo: Path) -> None`, `_user_file_shown() -> str`, `_dashboard_notes(plan) -> None`. Only
    `views_cli` itself calls them.
- **C2: the import direction.** `views_cli` never imports `agentflow.flow`.
- **C3: `flow`'s names.** `flow._print_retro_due`, `flow._print_usage_wait`, `flow._table` and the seven `flow.cmd_*` of
  section 3 are the same objects as the `views_cli` names. The other moved names are no longer attributes of `flow`.
  A monkeypatch on `flow.<name>` reaches only the code that stays in `flow.py`; to reach the moved code, patch
  `views_cli.<name>`.

### Contracts this module needs

- `cli_context`'s C1–C2 (from `docs/specs/agentflow-issue-224.md`): `_find_repo`, `_human_errors` and `_load_cfg` with
  their signatures, and `cli_context` never importing `flow`.
- `views`, `metrics` (through `views`), `scorecard`, `hitl`, `state`, `retro`, `module_queue`, `pr_sync_run`, `park`,
  `reverts_run`, `config`, `layers`, `doctor`, `dashboard` and `repo_context` as they are on `main`, each imported
  lazily inside the function that uses it. No new dependency.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_worktree_cleanup.py agentflow/tests/test_workspace_cli.py agentflow/tests/test_dashboard.py agentflow/tests/test_control_cmds.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_hitl.py agentflow/tests/test_state.py agentflow/tests/test_next_queue.py agentflow/tests/test_retro.py agentflow/tests/test_lessons.py agentflow/tests/test_scorecard.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_switches.py agentflow/tests/test_user_seed.py agentflow/tests/test_run_cap.py agentflow/tests/test_slots.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
git diff --exit-code -- agentflow/tests/fixtures/
```

## Project structure

```
agentflow/views_cli.py                        → new: the 17 names of section 1
agentflow/flow.py                             → loses them; imports ten back from views_cli
agentflow/tests/test_worktree_cleanup.py      → one import and two references (section 4)
ARCHITECTURES.md, docs/large-files.md         → §5.1 row; flow.py's row and recount
CHANGELOG.md, pyproject.toml, agentflow/pack.py → changelog line and version
```

## Code style

Move each definition with its docstring and comments, unedited, keeping section 1's order. The new module's top looks
like:

```python
"""The read-only commands (`status`, `inbox`, `agents`, `metrics`, `scorecard`, `lessons`, `dashboard`), the `--watch`
loop and their printers: they print what `views`, `metrics`, `scorecard`, `hitl` and `repo_context` compute.
`flow.py`'s parser dispatches here, and its `next` and `workspace list` reuse `_print_retro_due`, `_print_usage_wait`
and `_table`; this module never imports `flow`."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from agentflow.cli_context import _find_repo, _human_errors, _load_cfg
```

## Testing strategy

- **The existing tests** prove the behaviour. They pass with only the edits of section 4, and `agentflow/tests/fixtures/`
  (`explain/*.txt` included) doesn't change.
- **The move is checked once, during the build.** Parse `flow.py` at the fork commit and `views_cli.py` after the move,
  and compare: each of the 17 definitions appears exactly once in `views_cli.py` with identical source text, and none
  is still defined in `flow.py`. This is a check to run and report, not a test to keep.
- **`test_portability.py`** runs `flow.py` as a script, which proves the module-level import works.
- **`test_invariants.py`** shows that `views_cli.py` is reached from `flow.py`, imports only the stdlib and `yaml`, and
  adds no suppression marker.
- C2 is checked by grep (`from agentflow import flow` / `agentflow.flow` absent from `views_cli.py`) and by review. No
  new test file: the issue asks only for the move.

## Boundaries

- **Always:** move a definition with its docstring and comments, unedited. Keep the lazy imports lazy. Run the touched
  tests and `uvx ruff@0.17.4 check .`. Bump the version with a changelog line.
- **Ask first:** moving any name not in section 1's table. Any edit to a moved body. Any test change beyond an import or
  a reference (or a patch target, per section 4). Splitting `views_cli.py` into two modules.
- **Never:** rename a moved name. Change a table, a column, a message or the `--watch` refresh. Touch the dashboard
  server (`dashboard.py`) or its read-only view modules. Move `cmd_next`, `cmd_explain`, `cmd_queue`,
  `cmd_workspace_list` or the control commands. Import `flow` from `views_cli`. Re-export more names from `flow` than
  section 3 lists. Edit a completed plan, an approved spec or a proposal. Change a fixture or the `explain` golden
  files. Add a third-party import, a project string, a `noqa`, a `type: ignore` or a `pragma: no cover`.

## Success criteria

- [ ] The 17 names of section 1 live in `agentflow/views_cli.py`, which is under 1,000 lines and imports nothing from
      `flow.py` at any level.
- [ ] The one-time comparison finds each of the 17 exactly once, with its source text unchanged, and none of them is
      still defined in `flow.py`.
- [ ] `flow.py` imports exactly the ten names of section 3 from `views_cli` at module level, and `build_parser` is
      unchanged.
- [ ] `flow.py` is under 1,000 lines (about 365 lines shorter than 1,299).
- [ ] The tests in "Commands" pass, and the test diff has only the import and references of section 4.
- [ ] `test_invariants.py`, `test_portability.py` and `test_feature_map.py` pass, with no new `# noqa`.
- [ ] `agentflow/tests/fixtures/explain/*.txt` are unchanged.
- [ ] `ARCHITECTURES.md` §5.1 has a row for `views_cli.py`.
- [ ] `docs/large-files.md` shows `flow.py`'s new line count in its recount sentence, and `flow.py` has no row.
- [ ] The version is bumped in both places with a `CHANGELOG.md` entry, and `test_packaging.py` passes.
- [ ] `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Out of scope (deferred)

- Any change to a table, a column or the `--watch` refresh (the issue's own out-of-scope).
- The dashboard server and its read-only view modules (the issue's own out-of-scope).
- Moving `cmd_next`, `cmd_explain` (and `_explain_row`), `cmd_workspace_list` or the control commands: none is in the
  issue's list.
- Rewording the `# ---- run control and live views` section comment now that the live views have moved (D4).
- Moving `build_parser`'s sections: #228.
- Public names (no leading underscore) for `_print_retro_due`, `_print_usage_wait` and `_table`, now used across
  modules.
- Updating `flow.*` names in completed plans, approved specs and proposals: they are records.

## Decisions

| # | Decision |
|---|---|
| D1 | The module is `agentflow/views_cli.py`, following the `<area>_cli.py` naming of `graph_cli.py` and `run_cli.py`, rather than the issue's example `cli_views.py`. (idea q1, answer A) |
| D2 | `_table` moves to `views_cli`, and `flow.py` imports it back for `cmd_workspace_list`, as the issue does for `_print_retro_due` / `_print_usage_wait` and `cmd_next`, and as issue-226's D3 did for `_parse_models`. `flow.py` imports back only the names its remaining code uses (section 3) and re-exports nothing else. (idea q2, answer A) |
| D3 | `_user_file_shown` and `_dashboard_notes` move with `cmd_dashboard`, their only caller. The issue doesn't name them, but leaving them would make `views_cli` import `flow` (against C2) or leave dead code in `flow.py`. Derived from the issue's constraints. |
| D4 | The `# ---- run control and live views` comment stays in `flow.py`, unedited, above `cmd_pause`: the run control commands it heads stay, and a pure move edits no text. Rewording it is deferred. Derived from "pure move, no behaviour change". |
| D5 | `flow.py` ends under 1,000 lines with this change alone, so `docs/large-files.md` drops its row and records the new count in its recount sentence. Derived from the file's own rule (it lists files over 1,000 lines) and the issue's to-do. |

## Open Questions

None. The run's idea questions q1 and q2 were answered before this draft (D1, D2), and D3–D5 follow from them and from
the issue. A reviewer who would rather keep `flow.py`'s row in `docs/large-files.md` (D5), or reword the section comment
in this change (D4), should say so before approval.

**Resolved (2026-12-19, API review)**

1. Checked C1–C3 and "Contracts this module needs" against `flow.py` at the fork (every moved `def` line and
   signature), against issue-226's C1–C3 (same shape: module names, import direction, `flow`'s re-imported names) and
   issue-224's C1–C2. The module has no route, message or stored model, and no other spec lists a contract it needs
   from issue-227. Nothing needed deciding; C1 now also states `_table`'s input precondition, `_watch`'s `build`
   callable and exit codes, and the remaining private signatures, all as they are today.

## Next step

A human approves this spec (`Status: proposed` → `approved`), then `writing-plans`.
