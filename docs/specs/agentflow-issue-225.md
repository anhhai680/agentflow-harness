# Spec: flow.py: move the graph commands into `graph_cli.py` — V1

Status: proposed

**Depends on:** issue-224

Module `issue-225`, from GitHub issue #225 ("flow.py: move the graph commands into their own module"). It is candidate 1
of 5 from an architecture review of `agentflow/flow.py`. It needs #224 (`cli_context.py`, merged in `71e03610`) and is
related to #226, #227 and #228. This spec is built on the issue and on the five answers to the run's idea questions
(D1–D5). Line numbers are those at `8c38e1b7`.

In short:

- It is a **pure move with no behaviour change**. The graph commands and their helpers leave `flow.py` for a new
  `agentflow/graph_cli.py`. Each one keeps its name, signature, body, docstring and comments.
- `flow.py` keeps `build_parser` (its graph section included, which is #228), `main` and the other commands. It imports
  the four names its parser needs from `graph_cli`.
- `graph_mcp.py` no longer imports `flow`. It reaches the same code through `graph_cli`.
- `graph_cli.py` imports nothing from `flow.py`. Existing tests change only in an import, a reference or a monkeypatch
  target.

## Objective

`flow.py` is 2,387 lines (`docs/large-files.md`), and CLAUDE.md limits a source file to 1,000. The graph commands are
about 690 of those lines. `graph_mcp.py` is a module of its own, but it imports the CLI entry file to reach them
(`flow.cmd_graph`, `flow.GraphAt`, `flow._graph_number`, `flow._graph_path`). So the graph's MCP adapter depends on
`flow.py`, and every graph change edits the file that holds every other command.

**Who uses it:** contributors. Operators see no change: every `graph` subcommand, flag, message, refusal and exit code
stays the same, and so do the MCP tools.

**What success looks like:** `graph_mcp.py` imports `graph_cli` and never `flow`. `flow.py` is about 690 lines shorter
(near 1,700). `graph_cli.py` is about 710 lines, under the 1,000 limit, so the issue's optional second module for
`--all` and `links` isn't needed (D1).

## Assumptions

1. Neither `graph_cli.py` nor `flow.py` nor `graph_mcp.py` is a security overlay path (CLAUDE.md "Invariants"). The
   moved code keeps its refusals inside a run (`AGENTFLOW_GRAPH_SNAPSHOT` / `AGENTFLOW_RUN`) and its `printable` output
   unchanged, because the bodies are not edited.
2. Nothing operator-facing changes: no command, tab, config key or prompt. So `docs/feature-map.md`, playbook §14,
   `config_edit.py` and `pack_fix.py` don't change. `test_feature_map.py` reads the commands from `build_parser`, which
   stays in `flow.py`.
3. `flow.py` and the graph block have no `# noqa`, `# type: ignore` or `# pragma: no cover` (checked with grep), so the
   `test_invariants.py` baseline doesn't change.

## Design

### 1. What moves

These definitions, in this order, and nothing else:

| Name | Today (`flow.py`) | Role |
|---|---|---|
| `_graph_path(text)` | `:1245` | argparse `type=` for `graph impact --path` and `diagram --expand` |
| `_graph_number(low, high)` | `:1259` | argparse `type=` factory for a bounded whole number |
| `_graph_json(data)` | `:1677` | one JSON line, `allow_nan=False` |
| `GraphAt` | `:1683` | frozen dataclass: a workspace member read with no pack (built by `graph_mcp`) |
| `_card_label` | `:1694` | the card's `repo` label |
| `_graph_base_branch` | `:1708` | the pack's base branch for `status` |
| `_graph_behind` | `:1723` | commits the index is behind |
| `_target_error_lines` | `:1731` | error lines for an unresolved target |
| `_graph_read` | `:1744` | the read subcommands |
| `_impact_links` | `:1821` | the links `impact` uses |
| `_diagram_links` | `:1853` | the links `diagram repos` uses |
| `_siblings_unless` | `:1874` | the sibling stores, unless in a run |
| `_graph_flow` | `:1885` | `graph flow` |
| `_graph_diagram` | `:1911` | `graph diagram` |
| `_graph_impact` | `:1987` | `graph impact` |
| `_why_nodes` | `:2021` | `graph why` nodes |
| `_graph_member` | `:2032` | this repository as a workspace member |
| `_graph_relink` | `:2044` | relink after a build |
| `_graph_build_here` | `:2060` | `graph build` in one repository |
| `_graph_all` | `:2096` | `graph build --all` / `status --all` |
| `PROPOSAL_ID` | `:2178` | the `links confirm` id pattern |
| `_graph_links` | `:2181` | `graph links ...` |
| `cmd_graph` | `:2246` | the `graph` subcommands' entry |
| `cmd_graph_mcp` | `:2319` | `graph mcp` |

The block ends before `cmd_workspace_list` (`:2339`). `_since_date` (`:1274`), `_continue_flags`, `build_parser` and its
graph section (the `_graph_arg` helper inside it included) stay in `flow.py`.

### 2. The new module (D1, D2)

`agentflow/graph_cli.py` gets a module docstring that says what it is: the `agentflow graph` commands and their helpers,
which `flow.py`'s parser dispatches to and `graph_mcp.py` reuses; it never imports `flow`.

- **Top-level imports:** `from __future__ import annotations`, then the stdlib the moved bodies use at module level
  (`argparse`, `json`, `os`, `re`, `shlex`, `sys`, `dataclasses.dataclass`, `pathlib.Path`), and
  `from agentflow.cli_context import _find_repo, _human_errors, _load_cfg, _workspace_or_error` (the four
  `cli_context` names the block calls, checked with grep). The plan confirms the exact list against the bodies so
  ruff's F401 and F821 stay clean.
- **The other `agentflow` imports stay lazy,** inside the function bodies, as they are today (including
  `cmd_graph_mcp`'s `from agentflow import graph_mcp`). This keeps import cost and the rule that a switched-off host's
  modules are never imported.
- It never imports `agentflow.flow`, at the top or inside a function.
- Every name keeps its spelling, leading underscore included (D2). Internal calls (`cmd_graph` → `_graph_read`,
  `_graph_links`, `_graph_all`, ...) resolve inside `graph_cli`.

### 3. How `flow.py` uses it (D3)

`flow.py` imports, at module level, beside the `cli_context` import and before `__all__`:

```python
from agentflow.graph_cli import _graph_number, _graph_path, cmd_graph, cmd_graph_mcp
```

`build_parser` uses all four, so the import needs no `__all__` entry. `flow.py` re-exports nothing else from
`graph_cli`. Stdlib imports that only the moved code used are removed from `flow.py` (at least `shlex` and
`dataclasses.dataclass`; `json`, `re`, `os`, `sys` and `traceback` are still used), so F401 stays clean. If a
`cli_context` name is no longer used in `flow.py` after the move, it leaves `flow.py`'s import too, unless `__all__`
lists it.

### 4. How `graph_mcp.py` uses it (D4)

The five lazy imports (`:29` under `TYPE_CHECKING`, `:147`, `:187`, `:322`, `:364`) become `from agentflow import
graph_cli` (at `:322`, `graph_cli` replaces `flow` in the existing multi-name import). Each `flow.` qualifier becomes
`graph_cli.`:

- `flow._graph_number` (`:155`) → `graph_cli._graph_number`
- `flow._graph_path` (`:236`, `:290`) → `graph_cli._graph_path`
- the return annotation `flow.GraphAt | None | str` (`:316`) and `flow.GraphAt(...)` (`:355`) → `graph_cli.GraphAt`
- `flow.cmd_graph` (`:379`) → `graph_cli.cmd_graph`, still a qualified call so a patch on `graph_cli.cmd_graph` reaches
  it

The module docstring (`:5`) says `graph_cli.cmd_graph`. Nothing else in `graph_mcp.py` changes. `graph_cli` and
`graph_mcp` import each other only lazily, as `flow` and `graph_mcp` do today, so there is no import cycle at load time.

### 5. Existing tests

A patch on `flow.<name>` no longer reaches the moved code, which now looks names up in `graph_cli`. The tests change as
follows, and in no other way:

| Test | Today | Change |
|---|---|---|
| `test_graph_mcp.py:426,437,448,745,754` | patch `flow.cmd_graph` | patch `graph_cli.cmd_graph` |
| `test_graph_mcp.py:649-650` | patch `flow._diagram_links`, `flow._impact_links` | patch the `graph_cli` names |
| `test_graph_mcp.py:290-291,784` | call `flow._graph_number` | `graph_cli._graph_number` |
| `test_graph_mcp.py:951,959,963` | `flow.GraphAt` | `graph_cli.GraphAt` |
| `test_graph_cli.py:1667-1668` | `flow._card_label` | `graph_cli._card_label` |
| `test_graph_cli.py:1681,1702` | `flow.GraphAt` | `graph_cli.GraphAt` |
| `test_graph_cli.py:1677` | patches `_find_repo` and `_load_cfg` on `flow` and `cli_context` to prove a read with `GraphAt` looks nothing up | also patch `(graph_cli, "_find_repo")` and `(graph_cli, "_load_cfg")`, so a lookup from the moved code is still caught (D6); no assertion changes |

Each file adds `graph_cli` to its `from agentflow import ...` line, and drops `flow` only if nothing else in it uses
`flow`. `test_graph_cli.py:1684,1703` call `flow.cmd_graph(...)`, which is the same object as `graph_cli.cmd_graph`
after section 3, so they need no change. Tests that drive graph commands through `flow.main([...])` don't change. If a
test fails after the move only because its patch no longer reaches a moved caller, its target moves to `graph_cli`. No
assertion, fixture or expected output changes.

### 6. Docs, changelog, version (D5)

Only living docs change. Completed plans, approved specs and proposals stay as records.

- `ARCHITECTURES.md` §5.1 "Module reference" gets a **CLI** row for `graph_cli.py`, under `cli_context.py`: the
  `agentflow graph` commands (`cmd_graph`, `cmd_graph_mcp`) and their helpers, `GraphAt` and the parser validators
  `_graph_path` / `_graph_number`; dispatched by `flow.py`'s parser and reused by `graph_mcp.py`; imports
  `cli_context`, never `flow`. The `graph_mcp.py` row (`:403`) says `graph_cli.cmd_graph` and `graph_cli.GraphAt`.
- `graph_mcp.py`'s docstring, as in section 4.
- `docs/large-files.md` shows `flow.py`'s new line count, with the date and commit it was counted at, and re-sorts the
  table if `flow.py`'s rank changes. `graph_cli.py` is under 1,000 lines, so it gets no row.
- `CHANGELOG.md` gets one `Changed` line under `## [Unreleased]`. The version goes to the next minor (`3.88` → `3.89`,
  or past whatever `main` holds then) in `pyproject.toml` and `pack.ENGINE_VERSION`, per CLAUDE.md "Changelog and
  versions". No `pack_fix.py` `Retired` entry, since no prompt changes.

## Contracts

### Contracts this module provides

The module has no route, message or stored data model. Its contracts are between Python modules.

- **C1: `agentflow.graph_cli`** defines the 24 names of section 1, each with today's signature, annotations, return
  value, printed output, exit code and exceptions, copied unedited. In particular:
  - `cmd_graph(args: argparse.Namespace, at: GraphAt | None = None) -> int` and
    `cmd_graph_mcp(args: argparse.Namespace) -> int`, the parser's `func` for every `graph` subcommand.
  - `GraphAt(repo: Path, store: Path, member: str, label: str, base_branch: str)`, a frozen dataclass.
  - `_graph_path(text: str) -> str` and `_graph_number(low: int, high: int)` (returns a `parse(text: str) -> int`),
    each raising `argparse.ArgumentTypeError` with today's messages.
- **C2: the import direction.** `graph_cli` never imports `agentflow.flow`. `graph_mcp` imports `graph_cli`, never
  `flow`. #226–#228 rely on this.
- **C3: `flow`'s names.** `flow._graph_path`, `flow._graph_number`, `flow.cmd_graph` and `flow.cmd_graph_mcp` are the
  same objects as the `graph_cli` names. The other moved names are no longer attributes of `flow`. A monkeypatch on
  `flow.<name>` reaches none of the moved code; patch `graph_cli.<name>` (section 5).

### Contracts this module needs

- `cli_context`'s C1–C2 (from `docs/specs/agentflow-issue-224.md`): `_find_repo`, `_human_errors`, `_load_cfg` and
  `_workspace_or_error` with their signatures, and `cli_context` never importing `flow`.
- The `graph_*` modules, `pack`, `config`, `config_edit` and `doctor.printable` as they are on `main`, each imported
  lazily inside the function that uses it. No new dependency.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_mcp.py agentflow/tests/test_graph_cli.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_workspace.py agentflow/tests/test_graph_impact.py agentflow/tests/test_graph_context.py agentflow/tests/test_graph_gateway.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
git diff --exit-code -- agentflow/tests/fixtures/
```

## Project structure

```
agentflow/graph_cli.py                      → new: the 24 names of section 1
agentflow/flow.py                           → loses them; imports four from graph_cli; drops unused stdlib imports
agentflow/graph_mcp.py                      → imports graph_cli instead of flow; docstring
agentflow/tests/test_graph_mcp.py           → references and patch targets (section 5)
agentflow/tests/test_graph_cli.py           → references, two more patch targets (section 5)
ARCHITECTURES.md, docs/large-files.md       → module row, graph_mcp row, line count
CHANGELOG.md, pyproject.toml, agentflow/pack.py → changelog line and version
```

## Code style

Move each definition with its docstring and comments, unedited, keeping section 1's order. The new module's top looks
like:

```python
"""The `agentflow graph` commands: `cmd_graph` (build, status, query, show, why, impact, flow, card, diagram, links)
and `cmd_graph_mcp`, with their helpers and the parser's validators. `flow.py`'s parser dispatches here and
`graph_mcp.py` reuses `cmd_graph`; this module never imports `flow`."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path

from agentflow.cli_context import _find_repo, _human_errors, _load_cfg, _workspace_or_error
```

## Testing strategy

- **The existing graph tests** prove the behaviour. They pass with only the edits of section 5, and
  `agentflow/tests/fixtures/` (`explain/*.txt` included) doesn't change.
- **The move is checked once, during the build.** Parse `flow.py` at the fork commit and `graph_cli.py` after the move,
  and compare: each of the 24 definitions appears exactly once in `graph_cli.py` with identical source text, and none
  is still defined in `flow.py`. This is a check to run and report, not a test to keep.
- **`test_portability.py`** runs `flow.py` as a script, which proves the module-level import works.
- **`test_invariants.py`** shows that `graph_cli.py` is reached from `flow.py`, imports only the stdlib and `yaml`, and
  adds no suppression marker.
- C2 is checked by grep (`from agentflow import flow` / `agentflow.flow` absent from `graph_cli.py` and
  `graph_mcp.py`) and by review. No new test file: the issue asks only for the move.

## Boundaries

- **Always:** move a definition with its docstring and comments, unedited. Keep the lazy `agentflow` imports lazy. Run
  the touched tests and `uvx ruff@0.17.4 check .`. Bump the version with a changelog line.
- **Ask first:** moving any name not in section 1's table. Any edit to a moved body. Any test change beyond an import,
  a reference or a patch target. Splitting `graph_cli.py` into two modules.
- **Never:** rename a moved name (D2). Move `build_parser`'s graph section (#228). Change what a `graph` subcommand or
  MCP tool prints, or its refusals inside a run. Import `flow` from `graph_cli` or `graph_mcp`. Re-export more names
  from `flow` (D3). Edit a completed plan, an approved spec or a proposal (D5). Change a fixture or the `explain` golden
  files. Add a third-party import, a project string, a `noqa`, a `type: ignore` or a `pragma: no cover`.

## Success criteria

- [ ] The 24 names of section 1 live in `agentflow/graph_cli.py`, which is under 1,000 lines and imports nothing from
      `flow.py` at any level.
- [ ] The one-time comparison finds each of the 24 exactly once, with its source text unchanged, and none of them is
      still defined in `flow.py`.
- [ ] `flow.py` imports `_graph_number`, `_graph_path`, `cmd_graph` and `cmd_graph_mcp` from `graph_cli` at module
      level, and `build_parser` is unchanged.
- [ ] `flow.py` is about 690 lines shorter than 2,387.
- [ ] `graph_mcp.py` no longer imports `flow`, and its docstring names `graph_cli.cmd_graph`.
- [ ] The tests in "Commands" pass, and the test diff has only imports, references and monkeypatch targets.
- [ ] `test_invariants.py`, `test_portability.py` and `test_feature_map.py` pass, with no new `# noqa`.
- [ ] `agentflow/tests/fixtures/explain/*.txt` are unchanged.
- [ ] `ARCHITECTURES.md` §5.1 has a row for `graph_cli.py`, and its `graph_mcp.py` row names `graph_cli`.
- [ ] `docs/large-files.md` shows `flow.py`'s new line count.
- [ ] The version is bumped in both places with a `CHANGELOG.md` entry, and `test_packaging.py` passes.
- [ ] `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Out of scope (deferred)

- Moving `build_parser`'s graph section: #228.
- Moving the other command families: #226, #227.
- Splitting the other large `graph_*` files.
- Public names (no leading underscore) for `_graph_path`, `_graph_number` and the other names used across modules (D2).
- Updating `flow.*` names in completed plans, approved specs and proposals (D5): they are records.

## Decisions

| # | Decision |
|---|---|
| D1 | The module is `agentflow/graph_cli.py`, one module: the block is about 690 lines, so the issue's second module for `--all` and `links` isn't needed. (idea q1, answer A) |
| D2 | Every moved name keeps its spelling exactly, leading underscore included, so the diff is a pure move. (idea q2, answer A) |
| D3 | `flow.py` imports `cmd_graph`, `cmd_graph_mcp`, `_graph_path` and `_graph_number` at module level with `from agentflow.graph_cli import ...` and re-exports nothing else. A test patches `graph_cli.X`, since every caller moved. (idea q3, answer A) |
| D4 | `graph_mcp.py` keeps its lazy imports where they are, retargeted to `from agentflow import graph_cli`, with qualified calls such as `graph_cli.cmd_graph`, so a patch on `graph_cli.cmd_graph` still reaches them. (idea q4, answer A) |
| D5 | Only living docs change: `graph_mcp.py`'s docstring, `ARCHITECTURES.md` (the `graph_mcp` row and a new `graph_cli` row) and `docs/large-files.md`. `docs/feature-map.md` names none of the moved names, so it doesn't change. Plans, specs and proposals stay as records. (idea q5, answer A) |
| D6 | `test_graph_cli.py:1677` also patches `graph_cli._find_repo` and `graph_cli._load_cfg`, so it guards what it guarded before. Derived from the issue's "the only test changes are imports and monkeypatch targets", as issue-224 D5 did. |

## Open Questions

None. The run's idea questions q1–q5 were answered before this draft (D1–D5), and D6 follows from them and from the
issue.

**Resolved (2026-12-18, API review)**

1. Checked C1–C3 against `flow.py` at the fork commit: `cmd_graph(args: argparse.Namespace, at: GraphAt | None = None)
   -> int` (`:2246`), `cmd_graph_mcp(args: argparse.Namespace) -> int` (`:2319`), `GraphAt`'s five fields as a frozen
   dataclass (`:1682`), `_graph_path(text: str) -> str` and `_graph_number(low: int, high: int)` with its inner
   `parse(text: str) -> int` and their `ArgumentTypeError` messages (`:1245`, `:1259`) all match. The four
   `cli_context` names the module needs exist with the signatures issue-224's C1 fixes (`cli_context.py:22,39,49,65`).
   No other spec's "Contracts this module needs" names issue-225 yet, and the module has no route, message or stored
   model, so no error body, envelope or compatibility convention applies. Nothing needed changing.

## Next step

A human approves this spec (`Status: proposed` → `approved`), then `writing-plans`.
