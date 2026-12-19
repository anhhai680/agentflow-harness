# Spec: flow.py: move the run lifecycle commands into `run_cli.py` — V1

Status: proposed

**Depends on:** issue-224

Module `issue-226`, from GitHub issue #226 ("flow.py: move the run lifecycle commands (answer, approve, reject, resume,
retry, run) into one module"). It is candidate 3 of 5 from an architecture review of `agentflow/flow.py`. It needs #224
(`cli_context.py`, CHANGELOG 3.88), which has landed, and is related to #225 (`graph_cli.py`, CHANGELOG 3.89), #227 and
#228. This spec is built on the issue and on the two answers to the run's idea questions (D1, D2). Line numbers are
those at `867fbc0c`; the issue's line numbers predate #225 and are stale.

In short:

- It is a **pure move with no behaviour change**. The six commands that start or continue a run (`answer`, `approve`,
  `reject`, `run`, `resume`, `retry`), their shared tail and the argument helpers they use leave `flow.py` for a new
  `agentflow/run_cli.py`. Each one keeps its name, signature, body, docstring and comments.
- `flow.py` keeps `build_parser`, `main` and the other commands. It imports back only the names its remaining code uses.
- `run_cli.py` imports nothing from `flow.py`. Existing tests change only in an import, a reference or a monkeypatch
  target.

## Objective

`flow.py` is 1,695 lines (`docs/large-files.md`, after #224 and #225), and CLAUDE.md limits a source file to 1,000. Six
commands share one tail (`_run_cfg`, `_preflight`, `_spawn_resume`, `_survive_hangup`, `_report`, `_continue`), but they
sit far apart: `cmd_answer` at `:409`, `cmd_approve` at `:481`, `cmd_reject` at `:507`, `cmd_run` at `:661`,
`cmd_resume` at `:704` and `cmd_retry` at `:1124`, 700 lines away from the `_continue` it calls (`:589`). `cmd_run`
repeats that tail by hand (`:680`–`:694` against `:605`–`:620`), which is easy to miss when the tail changes.

**Who uses it:** contributors. Operators see no change: every command, flag, message, refusal, exit code and event stays
the same.

**What success looks like:** the run lifecycle lives in one module of about 420 lines, under the 1,000 limit. `flow.py`
is about 390 lines shorter (near 1,310).

## Assumptions

1. Neither `run_cli.py` nor `flow.py` is a security overlay path (CLAUDE.md "Invariants"). The moved code still reaches
   `config_trust` (`_run_cfg`, `_note_changed_layers`) and `safeio` (`_survive_hangup`), but only through lazy imports
   that move unedited, so their trust decisions don't change.
2. Nothing operator-facing changes: no command, tab, config key or prompt. So `docs/feature-map.md`, playbook §14,
   `config_edit.py` and `pack_fix.py` don't change. `test_feature_map.py` reads the commands from `build_parser`, which
   stays in `flow.py`, and the feature map has no Code link to `flow.py`.
3. No engine module imports `flow` (checked with grep); only tests do. So the only callers to retarget are tests.
4. The moved block has no `# noqa`, `# type: ignore` or `# pragma: no cover`, so the `test_invariants.py` baseline
   doesn't change.

## Design

### 1. What moves

These definitions, in this order, and nothing else:

| Name | Today (`flow.py`) | Role | Other users that stay in `flow.py` |
|---|---|---|---|
| `_print_usage_note(cfg, from_phase=None)` | `:195` | `run`'s note when a usage window governs the run | none |
| `_parse_sets(pairs)` | `:376` | `answer --set q1=…` | none |
| `_ask_interactively(run, key, waiting)` | `:386` | `answer`'s prompts | none |
| `cmd_answer(args)` | `:409` | `agentflow answer` | `build_parser` |
| `_after_answer(run, key, args)` | `:435` | continue after answers; offer the phase's approval | none |
| `_approval_offer(cfg, run, key)` | `:467` | the phase to offer approving | none |
| `cmd_approve(args)` | `:481` | `agentflow approve` | `build_parser` |
| `cmd_reject(args)` | `:507` | `agentflow reject` | `build_parser` |
| `PARAM_FLAGS` | `:528` | the run parameter flags | `build_parser` (`:1350`) |
| `_run_cfg(run, args)` | `:531` | the config a run continues with | `cmd_attach` (`:1144`) |
| `_preflight(cfg)` | `:540` | refuse when an agent's command is missing | `cmd_queue` (`:811`), `cmd_retro` (`:845`) |
| `_report(run, status)` | `:549` | the lines after `advance` | none |
| `_spawn_resume(run, args)` | `:566` | `--detach` | none |
| `_survive_hangup(run)` | `:574` | keep a foreground runner going on hangup | none |
| `_continue(run, args, cfg=None, recorded=True)` | `:589` | the shared tail | none |
| `_note_changed_layers(run, cfg)` | `:624` | the changed-layer note | none |
| `_parse_new_module(text)` | `:635` | `run --new-module` | none |
| `cmd_run(args)` | `:661` | `agentflow run` | `build_parser` |
| `cmd_resume(args)` | `:704` | `agentflow resume` | `build_parser` |
| `_parse_models(pairs, phases)` | `:720` | `--model phase=model` | `cmd_explain` (`:758`) (D3) |
| `cmd_retry(args)` | `:1124` | `agentflow retry` | `build_parser` |

The `# ---- running` section comment (`:525`) moves with `PARAM_FLAGS`. `_print_usage_wait` (`:186`) and
`_print_retro_due` (`:175`) stay: `cmd_next` and `cmd_status` use them. `cmd_queue`, `cmd_retro`, `cmd_next`,
`cmd_explain`, the control commands (`pause`, `cancel`, `archive`, `attach`), `_continue_flags` and `build_parser` stay.

### 2. The new module (D1)

`agentflow/run_cli.py` gets a module docstring that says what it is: the commands that start a run (`run`) or continue
one after a human acts (`answer`, `approve`, `reject`, `resume`, `retry`), with their shared tail `_continue`;
`flow.py`'s parser dispatches here and `cmd_queue`, `cmd_retro` and `cmd_attach` reuse `_preflight` and `_run_cfg`;
it never imports `flow`.

- **Top-level imports:** `from __future__ import annotations`, then the stdlib the moved bodies use at module level
  (`argparse`, `json`, `os`, `shutil`, `signal`, `sys`), and
  `from agentflow.cli_context import _by, _find_repo, _human_errors, _load_cfg` (the `cli_context` names the block
  calls, checked with grep). The plan confirms the exact list against the bodies so ruff's F401 and F821 stay clean.
- **The other `agentflow` imports stay lazy,** inside the function bodies, as they are today (`hitl`, `pipeline`,
  `state`, `config`, `config_trust`, `run_control`, `governor`, `platform_compat`, `safeio`, `module_queue`,
  `pr_sync_run`, `events`, `pack`). This keeps import cost and the rule that a switched-off host's modules are never
  imported.
- It never imports `agentflow.flow`, at the top or inside a function.
- Every name keeps its spelling, leading underscore included. Internal calls (`_continue` → `_run_cfg`, `_preflight`,
  `_spawn_resume`, `_note_changed_layers`, `_survive_hangup`, `_report`) resolve inside `run_cli`.

### 3. How `flow.py` uses it (D2, D3)

`flow.py` imports, at module level, after the `graph_cli` import and before `__all__`, exactly the moved names its
remaining code uses:

```python
from agentflow.run_cli import (PARAM_FLAGS, _parse_models, _preflight, _run_cfg, cmd_answer, cmd_approve, cmd_reject,
                               cmd_resume, cmd_retry, cmd_run)
```

Each is used by `build_parser`, `cmd_queue`, `cmd_retro`, `cmd_attach` or `cmd_explain` (section 1's last column), so
the import needs no `__all__` entry. `flow.py` re-exports nothing else from `run_cli`. Stdlib imports that only the
moved code used leave `flow.py` (`shutil` and `signal`; `json`, `os`, `re`, `subprocess`, `sys` and `traceback` are
still used), so F401 stays clean. A `cli_context` name no longer used in `flow.py` after the move leaves its import too,
unless `__all__` lists it.

### 4. Existing tests

A patch lands where the name is looked up. After the move, the code in `run_cli` looks up `run_cli.<name>`, and
`cmd_queue` / `cmd_retro` / `cmd_attach` / `cmd_explain` still look up `flow.<name>` (the imported-back object). The
tests change as follows, and in no other way:

| Test | Today | Drives | Change |
|---|---|---|---|
| `test_hitl.py:864` | patch `(flow, "_preflight")` | `resume` → `_continue` | patch `(run_cli, "_preflight")` |
| `test_pr_sync.py:766` | patch `(flow, "_preflight")` | `approve`, `resume` → `_continue` | patch `(run_cli, "_preflight")` |
| `test_vuln.py:332` | patch `(flow, "_survive_hangup")` | `run` | patch `(run_cli, "_survive_hangup")` |
| `test_control_cmds.py:635` | call `flow._survive_hangup` | — | `run_cli._survive_hangup` |
| `test_next_queue.py:1790,1794` | call `flow._print_usage_note` | — | `run_cli._print_usage_note` |
| `test_pipeline.py:119` | call `flow._run_cfg` | — | `run_cli._run_cfg` (D2) |
| `test_next_queue.py:563,573,894,985` | patch `"agentflow.flow._preflight"` | `queue` only | **no change**: `cmd_queue` stays in `flow.py` and looks up `flow._preflight` |

Each changed file adds `run_cli` to its `from agentflow import ...` line (or its local import), and drops `flow` only if
nothing else in it uses `flow`. Tests that drive commands through `flow.main([...])` don't change. If a test fails after
the move only because its patch no longer reaches a moved caller, its target moves to `run_cli`; if a test drives both
`cmd_queue` and the `_continue` path, it patches both `flow._preflight` and `run_cli._preflight`. No assertion, fixture
or expected output changes.

### 5. Docs, changelog, version (D4)

Only living docs change. Completed plans, approved specs and proposals stay as records.

- `ARCHITECTURES.md` §5.1 "Module reference" gets a **CLI** row for `run_cli.py`, under `graph_cli.py`: the run
  lifecycle commands (`cmd_run`, `cmd_answer`, `cmd_approve`, `cmd_reject`, `cmd_resume`, `cmd_retry`) and their
  shared tail `_continue` (`_run_cfg`, `_preflight`, `_report`, `_spawn_resume`, `_survive_hangup`); dispatched by
  `flow.py`'s parser, with `_preflight` and `_run_cfg` reused by `queue`, `retro` and `attach`; imports `cli_context`,
  never `flow`. The `flow.py` row keeps its command list, as it did for `graph_cli.py`.
- `ARCHITECTURES.md` §6.2 "The phase loop" gets one sentence, before its first paragraph, naming the entry: `run_cli`'s
  `cmd_run` starts a run with `pipeline.start` and `advance`, and every command that continues one after a human acts
  (`answer`, `approve`, `reject`, `resume`, `retry`) goes through `run_cli._continue`, which ends in `advance` (or, for a
  `pr_sync` record, `pr_sync_run.resume_record`).
- `docs/large-files.md` shows `flow.py`'s new line count, with the date and commit it was counted at, and re-sorts the
  table if `flow.py`'s rank changes. `run_cli.py` is under 1,000 lines, so it gets no row.
- `CHANGELOG.md` gets one `Changed` line under `## [Unreleased]`. The version goes to the next minor (`3.89` → `3.90`,
  or past whatever `main` holds then) in `pyproject.toml` and `pack.ENGINE_VERSION`, per CLAUDE.md "Changelog and
  versions". No `pack_fix.py` `Retired` entry, since no prompt changes.

## Contracts

### Contracts this module provides

The module has no route, message or stored data model. Its contracts are between Python modules.

- **C1: `agentflow.run_cli`** defines the 21 names of section 1, each with today's signature, annotations, return value,
  printed output, exit code, recorded events and exceptions, copied unedited. In particular:
  - `cmd_run`, `cmd_answer`, `cmd_approve`, `cmd_reject`, `cmd_resume`, `cmd_retry`, each
    `(args: argparse.Namespace) -> int`, the parser's `func` for its command.
  - `_preflight(cfg) -> str | None`: a message when an enabled agent's command is not on `PATH`, else `None`.
  - `_run_cfg(run, args: argparse.Namespace)`: the run's config (`--config`, else the trusted one it started with,
    else the pack), with hosts pinned.
  - `_parse_models(pairs: list[str], phases: dict) -> dict[str, str]`, raising `ValueError` with today's messages.
  - `PARAM_FLAGS`: the same tuple of ten flag names, in the same order.
- **C2: the import direction.** `run_cli` never imports `agentflow.flow`. #227 and #228 rely on this.
- **C3: `flow`'s names.** `flow.PARAM_FLAGS`, `flow._parse_models`, `flow._preflight`, `flow._run_cfg` and the six
  `flow.cmd_*` are the same objects as the `run_cli` names. The other moved names are no longer attributes of `flow`.
  A monkeypatch on `flow.<name>` reaches only the code that stays in `flow.py`; to reach the moved code, patch
  `run_cli.<name>` (section 4).

### Contracts this module needs

- `cli_context`'s C1–C2 (from `docs/specs/agentflow-issue-224.md`): `_by`, `_find_repo`, `_human_errors` and
  `_load_cfg` with their signatures, and `cli_context` never importing `flow`.
- `pipeline`, `hitl`, `state`, `config`, `config_trust`, `run_control`, `governor`, `events`, `pr_sync_run`,
  `module_queue`, `platform_compat`, `safeio` and `pack` as they are on `main`, each imported lazily inside the function
  that uses it. No new dependency.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_hitl.py agentflow/tests/test_pr_sync.py agentflow/tests/test_vuln.py agentflow/tests/test_control_cmds.py agentflow/tests/test_next_queue.py agentflow/tests/test_pipeline.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_new_module.py agentflow/tests/test_refine.py agentflow/tests/test_design_lane.py agentflow/tests/test_control.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
git diff --exit-code -- agentflow/tests/fixtures/
```

## Project structure

```
agentflow/run_cli.py                         → new: the 21 names of section 1
agentflow/flow.py                            → loses them; imports ten back from run_cli; drops shutil and signal
agentflow/tests/test_hitl.py, test_pr_sync.py, test_vuln.py → patch targets (section 4)
agentflow/tests/test_control_cmds.py, test_next_queue.py, test_pipeline.py → references (section 4)
ARCHITECTURES.md, docs/large-files.md        → §5.1 row, §6.2 sentence, line count
CHANGELOG.md, pyproject.toml, agentflow/pack.py → changelog line and version
```

## Code style

Move each definition with its docstring and comments, unedited, keeping section 1's order. The new module's top looks
like:

```python
"""The commands that start a run (`run`) or continue one after a human acts (`answer`, `approve`, `reject`, `resume`,
`retry`), with their shared tail `_continue`. `flow.py`'s parser dispatches here, and its `queue`, `retro`, `attach`
and `explain` reuse `_preflight`, `_run_cfg` and `_parse_models`; this module never imports `flow`."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import sys

from agentflow.cli_context import _by, _find_repo, _human_errors, _load_cfg
```

## Testing strategy

- **The existing tests** prove the behaviour. They pass with only the edits of section 4, and `agentflow/tests/fixtures/`
  (`explain/*.txt` included) doesn't change.
- **The move is checked once, during the build.** Parse `flow.py` at the fork commit and `run_cli.py` after the move,
  and compare: each of the 21 definitions appears exactly once in `run_cli.py` with identical source text, and none is
  still defined in `flow.py`. This is a check to run and report, not a test to keep.
- **`test_portability.py`** runs `flow.py` as a script, which proves the module-level import works.
- **`test_invariants.py`** shows that `run_cli.py` is reached from `flow.py`, imports only the stdlib and `yaml`, and
  adds no suppression marker.
- C2 is checked by grep (`from agentflow import flow` / `agentflow.flow` absent from `run_cli.py`) and by review. No new
  test file: the issue asks only for the move.

## Boundaries

- **Always:** move a definition with its docstring and comments, unedited. Keep the lazy `agentflow` imports lazy. Run
  the touched tests and `uvx ruff@0.17.4 check .`. Bump the version with a changelog line.
- **Ask first:** moving any name not in section 1's table. Any edit to a moved body. Any test change beyond an import,
  a reference or a patch target. Splitting `run_cli.py` into two modules.
- **Never:** rename a moved name. Merge `cmd_run`'s tail into `_continue` (out of scope). Move `cmd_queue`, `cmd_retro`,
  `cmd_next`, `cmd_explain` or the control commands. Change what a command prints, refuses or records. Import `flow`
  from `run_cli`. Re-export more names from `flow` than section 3 lists (D2). Edit a completed plan, an approved spec or
  a proposal. Change a fixture or the `explain` golden files. Add a third-party import, a project string, a `noqa`, a
  `type: ignore` or a `pragma: no cover`.

## Success criteria

- [ ] The 21 names of section 1 live in `agentflow/run_cli.py`, which is under 1,000 lines and imports nothing from
      `flow.py` at any level.
- [ ] The one-time comparison finds each of the 21 exactly once, with its source text unchanged, and none of them is
      still defined in `flow.py`.
- [ ] `flow.py` imports exactly the ten names of section 3 from `run_cli` at module level, and `build_parser` is
      unchanged.
- [ ] `flow.py` is about 390 lines shorter than 1,695.
- [ ] The tests in "Commands" pass, and the test diff has only imports, references and monkeypatch targets.
- [ ] `test_invariants.py`, `test_portability.py` and `test_feature_map.py` pass, with no new `# noqa`.
- [ ] `agentflow/tests/fixtures/explain/*.txt` are unchanged.
- [ ] `ARCHITECTURES.md` §5.1 has a row for `run_cli.py`, and §6.2 names `run_cli` as where a run starts and continues.
- [ ] `docs/large-files.md` shows `flow.py`'s new line count.
- [ ] The version is bumped in both places with a `CHANGELOG.md` entry, and `test_packaging.py` passes.
- [ ] `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Out of scope (deferred)

- Merging `cmd_run`'s hand-written tail into `_continue`: behaviour-adjacent (`cmd_run` has no changed layers to note),
  so a follow-up if at all.
- Moving `cmd_queue`, `cmd_retro`, `cmd_next`, `cmd_explain` or the control commands (`pause`, `cancel`, `archive`,
  `attach`): #227 and later.
- Moving `build_parser`'s sections: #228.
- Public names (no leading underscore) for `_preflight`, `_run_cfg` and `_parse_models`, now used across modules.
- Updating `flow.*` names in completed plans, approved specs and proposals: they are records.

## Decisions

| # | Decision |
|---|---|
| D1 | The module is `agentflow/run_cli.py`, the issue's suggestion, following the `<area>_cli.py` naming of `graph_cli.py`. (idea q1, answer A) |
| D2 | `flow.py` imports back only the names its remaining code uses (section 3), as `graph_cli.py` did in #225, and re-exports nothing else. Tests that reach other moved names through `flow.`, and `test_pipeline.py:119`'s `_run_cfg`, are retargeted to `run_cli`. (idea q2, answer A) |
| D3 | `_parse_models` moves to `run_cli` and `flow.py` imports it back for `cmd_explain`, as the issue does for `_preflight` and `cmd_queue` / `cmd_retro`. It isn't an "argument helper only these use", but `cmd_run` needs it and `run_cli` may not import `flow`, so it can't stay. Derived from the issue's constraints. |
| D4 | Only living docs change: `ARCHITECTURES.md` §5.1 and §6.2, and `docs/large-files.md`. The feature map names none of the moved code, so it doesn't change. Derived from the issue's to-do list and the #225 precedent. |
| D5 | `test_next_queue.py:563,573,894,985` keep their `"agentflow.flow._preflight"` patch: they drive only `cmd_queue`, which stays in `flow.py` and looks the name up there. The issue lists them as candidates; retargeting them would make the patch miss. Derived from the issue's "a patch lands where the name is looked up". |

## Open Questions

None. The run's idea questions q1 and q2 were answered before this draft (D1, D2), and D3–D5 follow from them and from
the issue. A reviewer who would rather put `_parse_models` in `cli_context.py` than in `run_cli.py` (D3) should say so
before approval.

**Resolved (2026-12-19, API review)**

1. The module has no route, message or stored model; its contracts are the 21 Python names (C1), the import
   direction (C2) and `flow`'s imported-back names (C3). Checked C1 against `flow.py` at the fork commit: the six
   `cmd_*` are `(args: argparse.Namespace) -> int` (`:409,481,507,661,704,1124`), `_preflight(cfg) -> str | None`
   (`:540`), `_run_cfg(run, args: argparse.Namespace)` returns `pin_hosts(run, load_config(run_config_path(...)))`
   (`:531`), `_parse_models(pairs: list[str], phases: dict) -> dict[str, str]` (`:720`), and `PARAM_FLAGS` is the
   ten-name tuple (`:528`). The section 1 table lists exactly 21 names. The moved bodies call only `_by`, `_find_repo`,
   `_human_errors` and `_load_cfg` from `cli_context`, which exist as issue-224's C1 fixes them (`cli_context.py:22,39,
   45,49`), so section 2's import line is right. No other spec yet names `issue-226` in its "Contracts this module
   needs" (#227 and #228 have no spec), and C2–C3 reuse the wording issue-224 and issue-225 decided. Nothing needed
   changing.

## Next step

A human approves this spec (`Status: proposed` → `approved`), then `writing-plans`.
