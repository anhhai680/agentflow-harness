# Spec: flow.py: move the shared repository helpers into `cli_context.py` — V1

Status: proposed

**Depends on:** none

Module `issue-224`, from GitHub issue #224 ("flow.py: move the shared repository helpers out of it, so each command
family can leave"). It is candidate 4 of 5 from an architecture review of `agentflow/flow.py`. It blocks #225, #226 and
#227, which move the command families out, and is related to #228. This spec is built on the issue and on the three
answers to the run's idea questions (D1–D3). Line numbers are those at `810c5740`.

In short:

- It is a **pure move with no behaviour change**. Nine helpers leave `flow.py` for a new `agentflow/cli_context.py`,
  each with its name, signature, body, docstring and comments unchanged.
- `flow.py` keeps `main`, `build_parser`, the commands and the dispatch, and imports the nine names from `cli_context`
  at the top of the file, so every call site in `flow.py` stays as it is and `flow.<name>` still resolves.
- `cli_context.py` imports nothing from `flow.py`, so #225–#227 can import it from a command module without a cycle.
- Existing tests change only in an import or a monkeypatch target, and only where the caller moved.

## Objective

`flow.py` is 2,505 lines, the largest engine file (`docs/large-files.md`), and CLAUDE.md limits a source file to 1,000.
Every command family calls a few small helpers that live in `flow.py`. So no family can move out without importing
`flow` back, which is a cycle. The graph block alone uses four of them.

**Who uses it:** contributors, and the follow-up issues #225–#227 that move each command family into its own module.
Operators see no change: every command, flag, message and exit code stays the same.

**What success looks like:** a new command module can write `from agentflow.cli_context import _find_repo, _load_cfg`
and never import `flow`. `flow.py` is about 120 lines shorter.

## Assumptions

1. `cli_context.py` is not a security overlay path, and neither is `flow.py` (CLAUDE.md "Invariants"). The moved code
   finds the main checkout and its pack through `pack.main_checkout` and `pack.pack_config`, which don't change, so
   lookups from a linked worktree behave as before. Review should still confirm that.
2. Nothing operator-facing changes: no command, tab, config key or prompt. So `docs/feature-map.md`, playbook §14,
   `config_edit.py` and `pack_fix.py` don't change.
3. `graph_mcp.py` uses only `flow.cmd_graph`, `flow.GraphAt`, `flow._graph_number` and `flow._graph_path`. None of them
   moves, so it doesn't change.

## Design

### 1. What moves

Exactly these nine definitions, in this order, and nothing else:

| Name | Today | Role |
|---|---|---|
| `repo_root(start)` | `flow.py:33` | the main checkout containing `start` |
| `_find_repo()` | `flow.py:40` | the main checkout holding the working directory |
| `_pack_config()` | `flow.py:50` | the repository's `.agentflow/config.yaml` |
| `_load_cfg(args)` | `flow.py:199` | `load_config` from `--config` or the pack |
| `_by(args)` | `flow.py:251` | who is acting: `--by` or the login name |
| `_human_errors()` | `flow.py:255` | the exceptions `main` prints as an `error:` line |
| `_workspace_or_error()` | `flow.py:1726` | the user's `RepoSet`, or None after printing why |
| `_host_line(path)` | `flow.py:1737` | a repository's `host:` header line for `--all` |
| `_run_all(args)` | `flow.py:1751` | the `--all` fan-out over the workspace's repositories |

`_print_validation`, `_money`, `_spend`, `_graph_all`, the graph helpers and every `cmd_*` stay in `flow.py`. Moving a
command is #225–#227.

### 2. The new module

`agentflow/cli_context.py` gets a module docstring that says what it is for: the context every CLI command needs (the
repository, its pack and config, the actor, the refusals printed as errors, the `--all` fan-out), shared by `flow.py`
and the command modules so none of them imports `flow`.

- **Top-level imports:** the stdlib only (`argparse`, `getpass`, `os`, `shlex`, `subprocess`, `pathlib.Path`, and
  `from __future__ import annotations`), as the moved bodies need.
- **`agentflow` imports stay lazy,** inside the function bodies, exactly as they are today. This keeps import cost and
  timing as they are, and keeps the rule that a switched-off host's modules are never imported.
- It never imports `agentflow.flow`, at the top or inside a function.
- Internal calls keep resolving inside `cli_context`: `_find_repo` calls `repo_root`, `_pack_config` calls `_find_repo`,
  `_load_cfg` calls `_pack_config`, and `_run_all` calls `_workspace_or_error` and `_host_line`.

### 3. How `flow.py` uses it (D3)

`flow.py` imports the nine names at module level:

```python
from agentflow.cli_context import (_by, _find_repo, _host_line, _human_errors, _load_cfg, _pack_config,
                                   _run_all, _workspace_or_error, repo_root)
```

Every call site in `flow.py` stays unchanged, and `flow.<name>` is the same object as `cli_context.<name>`. A test's
`from agentflow.flow import repo_root` or `_human_errors` keeps working. Stdlib imports that only the moved code used
(`getpass` at least) are removed from `flow.py`, so ruff's F401 stays clean.

### 4. The `sys.path` bootstrap (D4)

`flow.py` puts the repository root on `sys.path` (`:27`–`:30`) so `agentflow.*` imports work when the file runs as a
script (`bin/agentflow`, and `test_portability.py` runs it that way). Today no `agentflow` import is at module level.
A module-level import after the current bootstrap trips ruff's E402, because the assignment `_ROOT = ...` ends the
import block. This was checked with `uvx ruff@0.17.4 check --select E4,E7,E9,F` on a stdin copy of the pattern. A guard
with no separate assignment passes, for example:

```python
# The repo root goes on sys.path so `agentflow.*` imports work when this file runs as a script.
if (_ROOT := str(Path(__file__).resolve().parents[1])) not in sys.path:
    sys.path.insert(0, _ROOT)

from agentflow.cli_context import (...)
```

The effect must stay identical: the same path, inserted at position 0, and only when it isn't already there. No
`# noqa` is added. Nothing in the engine or the tests reads `flow._ROOT` (checked with grep), so its type may become
`str`. The plan may pick another form with the same effect if it passes ruff.

### 5. Existing tests

A patch on `flow.<name>` still reaches every caller that stays in `flow.py`. It no longer reaches a call made inside
`cli_context` (for example `_pack_config`'s call to `_find_repo`). So a test changes only where the caller it means to
reach has moved:

| Test | Today | Change |
|---|---|---|
| `test_guards.py:364` | patches `flow._find_repo`; `validate --config` calls `_find_repo()` from `cmd_validate` in `flow.py` | none needed: the caller stays in `flow.py` |
| `test_ask_cli.py:215` | patches `"agentflow.flow._load_cfg"`; `cmd_ask` calls it in `flow.py` | none needed: the caller stays in `flow.py` |
| `test_graph_cli.py:1677` | patches `flow._find_repo` and `flow._load_cfg` to prove a graph read with `GraphAt` looks nothing up | add `(cli_context, "_find_repo")` and `(cli_context, "_load_cfg")` to the patched pairs, so a lookup that now runs inside `cli_context` is still caught; no assertion changes |
| `test_state.py:17`, `test_config.py:17` | import `_human_errors` and `repo_root` from `flow` | none needed |

If a test fails after the move only because its patch no longer reaches a moved caller, its target moves to
`cli_context` (or the `cli_context` target is added beside it). No assertion, fixture or expected output changes.

### 6. Docs, changelog, version

- `ARCHITECTURES.md` §5.1 "Module reference" gets a **CLI** row for `cli_context.py`, under `flow.py`: the shared
  context of the CLI commands (repository and pack discovery, config loading, the actor, the refusals printed as errors,
  the `--all` fan-out), imported by `flow.py` and the command modules, never importing `flow`.
- `docs/large-files.md` shows `flow.py`'s new line count, with the date and commit it was counted at.
- `CHANGELOG.md` gets one `Changed` line under `## [Unreleased]`. Then the version goes to the next minor (`3.86` →
  `3.87`, or past whatever `main` holds then) in `pyproject.toml` and `pack.ENGINE_VERSION`, per CLAUDE.md "Changelog
  and versions". No `pack_fix.py` `Retired` entry, since no prompt changes.

## Contracts

### Contracts this module provides

The module has no route, message or stored data model. Its contracts are between Python modules.

- **C1: `agentflow.cli_context`** defines these nine names, each with today's signature, return value, printed output
  and exceptions:

  | Name | Signature | Returns, prints, raises |
  |---|---|---|
  | `repo_root` | `(start: Path) -> Path` | `pack.main_checkout(start)` |
  | `_find_repo` | `() -> Path` | `repo_root(Path.cwd())`; `ConfigError("", "not inside a git checkout")` on `CalledProcessError` or `OSError` |
  | `_pack_config` | `() -> Path` | `pack.pack_config(_find_repo())`; `PackError` when there is no pack |
  | `_load_cfg` | `(args: argparse.Namespace)` (return unannotated, as today) | a `Config`: `load_config(Path(args.config))` when `getattr(args, "config", None)` is truthy (a namespace with no `config` attribute is allowed), else `load_config(_pack_config())`; `ConfigError` and `PackError` propagate |
  | `_by` | `(args: argparse.Namespace) -> str` | `args.by or getpass.getuser()`; `args` must have a `by` attribute |
  | `_human_errors` | `() -> tuple[type[Exception], ...]` | exactly `(RunNotFound, NotWaiting, EventError, ConfigError, PackError, ValueError, GitError, HostError, RunLocked, ControlError, SlotsFull)`, in that order, each imported lazily from its module as today |
  | `_workspace_or_error` | `()` (return unannotated, as today) | the user's `RepoSet` from `repo_set.from_user_config()`; None after printing `error: <exc>` on `repo_set.NoWorkspace` or `layers.LayerError`; any other exception propagates |
  | `_host_line` | `(path: Path) -> str \| None` | `host_line(cfg.hosts, parked_line(cfg, path))` for `cfg = load_config(pack_config(path))`; None on any `Exception` |
  | `_run_all` | `(args: argparse.Namespace) -> int` | reads `args.chdir` and `args.func` (required) and `config`, `watch`, `run` (through `getattr`); prints the same refusals, `== name (-C path) ==` headers, `host:` lines, `not set up` lines, per-repository `error:` lines and `skipped` lines as today; calls `args.func` once per live repository with a copy of `args` whose `all_repos` is False, with the working directory set to that repository and restored after; returns 1 on a refusal, no workspace or any failed repository, else 0 |

  Signatures, annotations, docstrings and comments are copied as they are; the move adds no annotation, default or
  keyword-only marker. The names keep their leading underscore (D2).

- **C2: the import direction.** `cli_context` never imports `agentflow.flow`. Any module may import `cli_context`.
  #225–#227 rely on this.
- **C3: `flow`'s names.** `flow.<name>` is the same object as `cli_context.<name>` for all nine, so existing imports
  from `flow` keep working. A monkeypatch on `flow.<name>` reaches only callers that stay in `flow.py`; a call made
  inside `cli_context` (such as `_pack_config` → `_find_repo`, `_run_all` → `_workspace_or_error`) is reached only by
  patching `cli_context.<name>` (D3, section 5).

### Contracts this module needs

- `pack.main_checkout`, `pack.pack_config`, `config.load_config`, `config.ConfigError`, `repo_set.from_user_config`,
  `repo_set.NoWorkspace`, `layers.LayerError`, `repo_context.host_line` and `parked_line`, `doctor.printable`, and the
  exception classes `_human_errors` lists, as they are on `main`, each imported lazily inside the function that uses
  it. No new dependency.
- No other spec lists a contract it needs from `issue-224` yet (checked with grep over `docs/specs/`); #225–#227 will
  rely on C1–C3.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_guards.py agentflow/tests/test_ask_cli.py agentflow/tests/test_graph_cli.py agentflow/tests/test_state.py agentflow/tests/test_config.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_workspace_cli.py agentflow/tests/test_mixed_workspace.py agentflow/tests/test_graph_workspace.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
git diff --exit-code -- agentflow/tests/fixtures/
```

## Project structure

```
agentflow/cli_context.py                 → new: the nine helpers
agentflow/flow.py                        → loses the nine; imports them; bootstrap reshaped (section 4)
agentflow/tests/test_graph_cli.py        → two more patch targets (section 5)
ARCHITECTURES.md, docs/large-files.md    → module row, line count
CHANGELOG.md, pyproject.toml, agentflow/pack.py → changelog line and version
```

## Code style

Move each definition with its docstring and comments, unedited. The new module's top looks like:

```python
"""The context every CLI command needs: the repository and its pack, the config, who is acting, the refusals printed
as errors, and the `--all` fan-out over the workspace. `flow.py` and the command modules import it; it never imports
`flow`."""

from __future__ import annotations

import argparse
import getpass
import os
import shlex
import subprocess
from pathlib import Path
```

## Testing strategy

- **The existing CLI tests** prove the behaviour. They pass with only the edits of section 5, and
  `agentflow/tests/fixtures/` (`explain/*.txt` included) doesn't change.
- **The move is checked once, during the build.** Parse `flow.py` at the fork commit and `cli_context.py` after the
  move, and compare: each of the nine definitions appears exactly once, with identical source text. This is a check to
  run and report, not a test to keep.
- **`test_portability.py`** runs `flow.py` as a script, which proves the bootstrap and the module-level import work.
- **`test_invariants.py`** shows that `cli_context.py` is reached from `flow.py`, imports only the stdlib and `yaml`,
  and adds no suppression marker.
- No new test file: the issue asks only for the move, and C2 is checked by review and by the one-time comparison.

## Boundaries

- **Always:** move a definition with its docstring and comments, unedited. Keep the `agentflow` imports lazy. Run the
  touched tests and `uvx ruff@0.17.4 check .`. Bump the version with a changelog line.
- **Ask first:** moving any name not in section 1's table. Any edit to a moved body. Any change to a test beyond an
  import or a patch target.
- **Never:** rename a helper (D2). Move a command (#225–#227). Change what `--all` does, or merge `_graph_all` with
  `_run_all`. Import `flow` from `cli_context`. Change a fixture or the `explain` golden files. Add a third-party import,
  a project string, a `noqa`, a `type: ignore` or a `pragma: no cover`.

## Success criteria

- [ ] The nine helpers live in `agentflow/cli_context.py`, which imports nothing from `flow.py` at any level.
- [ ] The one-time comparison finds each of the nine exactly once, with its source text unchanged, and none of them is
      still defined in `flow.py`.
- [ ] `flow.py` imports the nine at module level, and its call sites are unchanged.
- [ ] `flow.py` is about 120 lines shorter than 2,505.
- [ ] The tests in "Commands" pass, and the test diff has only imports and monkeypatch targets.
- [ ] `test_invariants.py`, `test_portability.py` and `test_feature_map.py` pass, with no new `# noqa`.
- [ ] `agentflow/tests/fixtures/explain/*.txt` are unchanged.
- [ ] `ARCHITECTURES.md` §5.1 has a row for `cli_context.py`.
- [ ] `docs/large-files.md` shows `flow.py`'s new line count.
- [ ] The version is bumped in both places with a `CHANGELOG.md` entry, and `test_packaging.py` passes.
- [ ] `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Out of scope (deferred)

- Moving any command family: #225, #226 and #227.
- Changing `--all`, or merging `_graph_all` with `_run_all` (the graph one also covers repositories with no pack).
- Public names (no leading underscore) for the moved helpers (D2): a later change, once #225–#227 have settled who
  imports them.
- Qualified calls (`cli_context._find_repo()`) so one patch target reaches every caller (D3).

## Decisions

| # | Decision |
|---|---|
| D1 | The module is `agentflow/cli_context.py`, one module for all nine helpers. (idea q1, answer A) |
| D2 | Every helper keeps its name exactly, leading underscore included, so the diff is a pure move. (idea q2, answer A) |
| D3 | `flow.py` imports the bare names (`from agentflow.cli_context import ...`), so its call sites don't change. A test patches `flow.X` when the caller stays in `flow.py` and `cli_context.X` when the caller moved. (idea q3, answer A) |
| D4 | The import is at module level, and the `sys.path` bootstrap is reshaped with the same effect so ruff's E402 passes without a `noqa`. Derived from D3 (`flow.<name>` must resolve) and CLAUDE.md "Commands" (no new `noqa`); section 4 records the ruff check. |
| D5 | `test_graph_cli.py:1677` also patches the two `cli_context` names, so it guards what it guarded before. Derived from the issue's "the only test changes are imports and monkeypatch targets". |

## Open Questions

None. The run's idea questions q1–q3 were answered before this draft (D1–D3), and D4 and D5 follow from them and from
CLAUDE.md.

**Resolved (2026-12-17, API review)**

1. The module has no route, message or stored model; its contracts are the nine Python helpers (C1), the import
   direction (C2) and `flow`'s re-exported names (C3). Checked each C1 row against `flow.py` at `810c5740` and made
   the vague rows exact (`_load_cfg`'s `getattr` on `config`, `_human_errors`' order, the exceptions
   `_workspace_or_error` and `_host_line` catch, the `args` fields `_run_all` reads and its exit code), stated that
   the move adds no annotation, and listed the patch-reach rule under C3 and the missing exception classes under
   "Contracts this module needs". No other spec needs a contract from this one yet. These are clarifications of
   today's behaviour, not decisions; nothing needed a new question or changes a decision record.

## Next step

A human approves this spec (`Status: proposed` → `approved`), then `writing-plans`.
