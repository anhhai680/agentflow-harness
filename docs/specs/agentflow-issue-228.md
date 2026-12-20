# Spec: flow.py: each command module declares its own flags, and `build_parser` assembles them — V1

Status: proposed

**Depends on:** issue-225, issue-226, issue-227

Module `issue-228`, from GitHub issue #228 ("flow.py: settle who owns each command's flags, then move build_parser
out"). It is candidate 2 of 5 from an architecture review of `agentflow/flow.py`, and is related to #224. #225
(`graph_cli.py`, CHANGELOG 3.89), #226 (`run_cli.py`, 3.90) and #227 (`views_cli.py`, 3.91) have all landed, so the
parser is written once against the handlers' final homes, as the issue asks. This spec is built on the issue and on the
six answers to the run's idea questions (D1–D6). Line numbers are those at `d4f673b7`; the issue's line numbers
(`:1335`–`:1725`, 2,505 lines) predate #225–#227 and are stale.

In short:

- It is a **pure move with no behaviour change**. Each command whose handler lives in `graph_cli.py`, `run_cli.py` or
  `views_cli.py` gets one small `add_<command>(sub)` function in that module, holding its argparse declaration unedited,
  beside its handler. `flow.py`'s `build_parser` calls them in today's order, so every `--help` prints the same text.
- `flow.py` keeps the top-level parser and `-C`, the `--all` flag that `main` fans out, `main`, the dispatch, and the
  declarations of the commands whose handlers it still holds.
- `flow.build_parser` stays where the tests import it. The command modules still import nothing from `flow.py`.

## Objective

`build_parser` (`agentflow/flow.py:491`–`:879`, 389 lines) names all 33 handlers through `set_defaults(func=…)`. Since
#225–#227, 14 of the 30 commands it declares have their handler in another module, so a flag and the code that reads it
sit in different files: `graph`'s 100 lines of flags are in `flow.py` while `cmd_graph` is in `graph_cli.py`. The issue
asks to decide who owns a command's argparse declaration, write the decision down, and move the declarations.

`flow.py` is already 930 lines (`docs/large-files.md`, after #227), under CLAUDE.md's limit of 1,000, so the gain now is
**co-location** (a flag beside its handler), not size (D1). About 220 lines still leave `flow.py`, which ends near 710.

**Who uses it:** contributors. A contributor who adds a flag to `agentflow run` edits `run_cli.py` only. Operators see no
change: every command, flag, default, choice, help text, exit code and the order of commands in `--help` stay the same.

**What success looks like:** the ownership rule is one paragraph in `ARCHITECTURES.md` §5.1; each of the 14 commands
below is declared in its handler's module; `agentflow --help` and every subcommand's `--help` print byte-identical text
before and after; the existing tests pass with only reference changes.

## Assumptions

1. None of the touched modules (`flow.py`, `graph_cli.py`, `run_cli.py`, `views_cli.py`) is a security overlay path
   (CLAUDE.md "Invariants"), and no parser validator changes: `_graph_number` and `_graph_path`, which `graph_mcp.py`
   reuses to check an MCP call's arguments, stay in `graph_cli.py` unedited.
2. Nothing operator-facing changes: no command, flag, tab, config key or prompt. So `docs/feature-map.md`, playbook §14,
   `config_edit.py` and `pack_fix.py` don't change. `test_feature_map.py` walks `flow.build_parser()`, which stays.
3. No engine module imports `flow` (checked with grep); only tests do. The tests that reach a name this change removes
   from `flow`'s namespace are listed in section 5 (checked with grep at `d4f673b7`).
4. The moved lines carry no `# noqa`, `# type: ignore` or `# pragma: no cover`, so the `test_invariants.py` baseline
   doesn't change.
5. argparse's help output depends only on the order in which parsers and arguments are added and on their arguments,
   not on which module's code adds them. So calling the same declarations, in the same order, from three modules prints
   the same text.
6. `--all` (dest `all_repos`) is the last argument declared on each of the five commands that take it (`doctor`,
   `status`, `agents`, `inbox`, `next`), with the same help text on each (`flow.py:508`, `:532`, `:539`, `:544`,
   `:626`). So adding it after the rest of a command's flags, from one helper, keeps every `--help` the same.

## Design

### 1. The ownership rule (D2)

**A command's argparse declaration lives in the module that holds its handler.** A command module exposes one
`add_<command>(sub)` per command it owns; `flow.py`'s `build_parser` creates the top-level parser and the subparsers
action, and calls the `add_<command>` functions and its own declarations in the order `--help` lists the commands.

`flow.py` owns, besides its own commands' declarations:

- the top-level parser (`prog`, `description`) and `-C`;
- `--all` (dest `all_repos`), because `main` reads it to fan a command out over the workspace (`cli_context._run_all`),
  not the command's handler (D4);
- `main`, the dispatch through `args.func`, and the order of the commands.

This rule goes into `ARCHITECTURES.md` §5.1 (section 6), and the PR points to it (D6).

### 2. What moves

From `build_parser`, each block below moves unedited (the `sub.add_parser(...)` call, its `add_argument` and group
calls, its nested helper, its lazy imports and its `set_defaults(func=…)`) into a new `add_<command>` function in the
handler's module. Only the `--all` lines stay behind (section 3).

| Module | Function | Command | From `flow.py` |
|---|---|---|---|
| `views_cli.py` | `add_status` | `status` | `:528`–`:534` (less `--all`, `:532`–`:533`) |
| | `add_agents` | `agents` | `:536`–`:541` (less `--all`, `:539`–`:540`) |
| | `add_inbox` | `inbox` | `:543`–`:546` (less `--all`, `:544`–`:545`) |
| | `add_metrics` | `metrics` | `:689`–`:699` |
| | `add_scorecard` | `scorecard` | `:701`–`:709` |
| | `add_lessons` | `lessons` | `:711`–`:714` |
| | `add_dashboard` | `dashboard` | `:766`–`:769` |
| `run_cli.py` | `add_answer` | `answer` | `:548`–`:556` |
| | `add_approve` | `approve` | `:558`–`:569` |
| | `add_reject` | `reject` | `:571`–`:577` |
| | `add_run` | `run` | `:579`–`:600` (with the local `flag_help` and the `PARAM_FLAGS` loop) |
| | `add_resume` | `resume` | `:602`–`:609` |
| | `add_retry` | `retry` | `:753`–`:759` |
| `graph_cli.py` | `add_graph` | `graph` and every `graph` subcommand | `:777`–`:878` (with the lazy imports of `NODE_KINDS` and `DIRECTIONS` and the nested `_graph_arg`) |

`_continue_flags` (`flow.py:472`–`:476`) moves unedited to `run_cli.py`: only `answer`, `approve`, `reject` and `retry`
use it, and they all move there (D3).

Local variable names inside a moved block (`ans`, `app`, `rej`, `run`, `res`, `ret`, `status`, `agents`, `inbox`,
`met`, `shape`, `sco`, `les`, `das`, `gph`, `gph_sub`, …) stay as they are, so each block's text is unchanged apart from
the indentation of the new function body, the `return` line, and the dropped `--all` lines.

**What stays in `flow.py`:** the declarations of `init`, `doctor`, `validate`, `config`, `explain`, `next`, `backlog`
(with its nested `_config_arg`), `queue`, `retro` (with `_since_date`), `ask`, `sync-prs`, `pause`, `cancel`,
`archive`, `attach` and `workspace`, inline in `build_parser` as today, since their handlers stay in `flow.py` (D5); the
`ROUTE_PROFILES` lazy import, which `explain` uses.

### 3. `build_parser` after the move

`build_parser` keeps its signature, `() -> argparse.ArgumentParser`, and adds the commands in exactly today's order:

```
init, doctor, validate, config,                        (flow)
status, agents, inbox,                                 (views_cli)
answer, approve, reject, run, resume,                  (run_cli)
explain, next, backlog, queue,                         (flow)
metrics, scorecard, lessons,                           (views_cli)
retro, ask, sync-prs, pause, cancel, archive,          (flow)
retry,                                                 (run_cli)
attach,                                                (flow)
dashboard,                                             (views_cli)
workspace,                                             (flow)
graph                                                  (graph_cli)
```

A new private helper in `flow.py` declares the fan-out flag once, with today's text:

```python
def _all_flag(parser: argparse.ArgumentParser) -> None:
    """`--all`: `main` runs the command once for every repository of the workspace (`cli_context._run_all`)."""
    parser.add_argument("--all", dest="all_repos", action="store_true",
                        help="run once for every repository of your workspace (`workspace.roots` in your user config)")
```

`build_parser` calls it last on each command that takes it: `_all_flag(doc)` and `_all_flag(nxt)` replace the two
inline declarations, and `_all_flag(views_cli.add_status(sub))`, `_all_flag(views_cli.add_agents(sub))` and
`_all_flag(views_cli.add_inbox(sub))` add it to the three moved ones. No other command gets `--all`. `graph build`'s and
`graph status`'s `--all` (dest `graph_all`) are `graph`'s own flags and move with `add_graph`.

The call sites name the owning module (`views_cli.add_status(sub)`, `run_cli.add_run(sub)`, `graph_cli.add_graph(sub)`),
so `build_parser` reads as a table of who owns what: `flow.py` adds `from agentflow import graph_cli, run_cli, views_cli`.

### 4. `flow.py`'s imports

After the move, `flow.py` imports from each command module only the names its remaining code uses:

- `run_cli`: `_parse_models` (`cmd_explain`), `_preflight` (`cmd_queue`, `cmd_retro`), `_run_cfg` (`cmd_attach`). It
  stops importing `PARAM_FLAGS`, `cmd_answer`, `cmd_approve`, `cmd_reject`, `cmd_resume`, `cmd_retry` and `cmd_run`.
- `views_cli`: `_print_retro_due`, `_print_usage_wait` (`cmd_next`) and `_table` (`cmd_workspace_list`). It stops
  importing the seven `cmd_*`.
- `graph_cli`: nothing by name. It stops importing `_graph_number`, `_graph_path`, `cmd_graph` and `cmd_graph_mcp`.

`__all__` stays `["_host_line", "repo_root"]`: `flow.py` re-exports nothing new (as issue-227's D2).

### 5. Existing tests

The behaviour is proven by the existing tests, which change only where a name leaves `flow`'s namespace:

- `agentflow/tests/test_graph_cli.py:1684` and `:1703` call `flow.cmd_graph(...)`; they become `graph_cli.cmd_graph(...)`
  (the file already imports `graph_cli`). `flow.build_parser()` in the same lines stays.
- `test_feature_map.py` (`from agentflow.flow import build_parser`, `:13`, `:740`, `:747`) and `test_graph_mcp.py`
  (`flow.build_parser()`, `:243`, `:729`) don't change.
- The messages at `test_feature_map.py:177`, `:198` and `:426` say "flow.py's build_parser", which stays true; they
  don't change.

No other test reaches a moved or dropped name through `flow` (grep for `flow.cmd_`, `flow.PARAM_FLAGS`,
`flow._graph_`, `flow._continue_flags`, `setattr(flow, …)` and `from agentflow.flow import` at `d4f673b7`).

### 6. Docs, changelog, version

- `ARCHITECTURES.md` §5.1: a short paragraph above the module table states the ownership rule of section 1. The rows of
  `flow.py`, `graph_cli.py`, `run_cli.py` and `views_cli.py` change from "Dispatched by `flow.py`'s parser" to say the
  module declares its commands' flags (`add_<command>`) and `flow.py`'s `build_parser` calls them in `--help` order;
  `flow.py`'s row says it owns `-C`, `--all`, `main` and the order.
- `docs/large-files.md`: the recount sentence adds `flow.py`'s new count after issue 228. `flow.py` has no row (it was
  already under 1,000).
- `CHANGELOG.md`: one `Changed` line under `## [Unreleased]`, then the version bump of CLAUDE.md (3.93 → 3.94, or past
  `main` if it moved on).

## Contracts

### Contracts this module provides

The module has no route, message or stored data model. Its contracts are between Python modules.

- **C1: `add_<command>(sub)`.** Each of the 14 functions of section 2 is a module-level function with exactly this
  signature (the three modules already have `from __future__ import annotations` and `import argparse`; argparse has no
  public name for the action's type, and `test_feature_map.py:91` already annotates it this way):

  ```python
  def add_<command>(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:
  ```

  `sub` is the action that `ArgumentParser.add_subparsers` returns. Each function:
  - adds exactly one subparser to `sub`, with today's name, help, arguments, groups, nested subparsers and defaults, in
    today's order, and with `func` set to the handler in the same module (`add_graph`'s `graph mcp` to `cmd_graph_mcp`,
    every other `graph` leaf, `graph links propose` and `graph links confirm` included, to `cmd_graph`);
  - returns that subparser: the command's own parser (for `add_graph`, the `graph` parser, not a leaf), so `flow.py` can
    add `--all` after it. `build_parser` uses the return value only for `status`, `agents` and `inbox`;
  - adds nothing else to `sub` and has no other effect, except the lazy imports its moved block already does today
    (`add_graph` imports `agentflow.graph_model` and `agentflow.graph_walk`). Calling one twice on the same `sub` is a
    caller error (argparse's own conflict error), as adding a command twice is today.

  The names are new in their modules and clash with nothing there (no `add_*` exists in `run_cli.py`, `views_cli.py` or
  `graph_cli.py` at `d4f673b7`). None of the three modules has an `__all__`, and none is added. No other module calls
  an `add_<command>`; `flow.build_parser` is their only caller.
- **C2: `flow.build_parser() -> argparse.ArgumentParser`** stays in `flow.py`, with today's signature, and returns a
  parser whose `format_help()`, and every subparser's, is byte-identical to today's at the same terminal width, and
  whose leaves have the same `func` objects as today.
- **C3: `--all`.** Exactly `doctor`, `status`, `agents`, `inbox` and `next` declare `--all` with dest `all_repos`, and
  only `flow.py` declares it (`_all_flag`). `main` reads `all_repos` as today. A command module never declares a flag
  with dest `all_repos`. The other flags spelled `--all` are their command's own and keep their dest: `metrics --all`
  (dest `all`, moves with `add_metrics`), `graph build --all` and `graph status --all` (dest `graph_all`, move with
  `add_graph`), and `backlog list --all` (dest `all`, stays in `flow.py`).
- **C4: the import direction.** `graph_cli`, `run_cli` and `views_cli` never import `agentflow.flow` (as issue-225's,
  issue-226's and issue-227's specs already require). `flow.py` imports them.
- **C5: `flow`'s names.** `flow` stops holding exactly these 19 names; a reader reaches each in the module named:
  - `run_cli`: `PARAM_FLAGS`, `_continue_flags` (now defined there), `cmd_answer`, `cmd_approve`, `cmd_reject`,
    `cmd_resume`, `cmd_retry`, `cmd_run`;
  - `views_cli`: `cmd_status`, `cmd_agents`, `cmd_inbox`, `cmd_metrics`, `cmd_scorecard`, `cmd_lessons`,
    `cmd_dashboard`;
  - `graph_cli`: `cmd_graph`, `cmd_graph_mcp`, `_graph_number`, `_graph_path` — 19 entries in all, of which `_continue_flags`
    is a definition that moves and the other 18 are imports that `flow.py` drops.

  No alias or re-export is left behind for them (D8, as issue-227's D2): the only callers through `flow` are the two
  `test_graph_cli.py` lines of section 5, and a pack is config only, so no code outside the repository imports `flow`.
  `flow._preflight`, `flow._run_cfg`, `flow._parse_models`, `flow._print_retro_due`, `flow._print_usage_wait`,
  `flow._table`, `flow._since_date`, `flow.build_parser`, `flow.main` and the `cli_context` names stay. `flow` gains
  `_all_flag`, plus the module names `graph_cli`, `run_cli` and `views_cli`.

### Contracts this module needs

- `graph_cli`'s, `run_cli`'s and `views_cli`'s handlers and validators as they are on `main` (issue-225, issue-226,
  issue-227 specs): `cmd_graph`, `cmd_graph_mcp`, `_graph_number`, `_graph_path`; `cmd_run`, `cmd_answer`,
  `cmd_approve`, `cmd_reject`, `cmd_resume`, `cmd_retry`, `PARAM_FLAGS`; the seven read-only `cmd_*`.
- `cli_context._run_all` reading `args.all_repos` (issue-224 spec), unchanged.
- No new dependency: all three command modules already import `argparse` at module level.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map.py agentflow/tests/test_graph_cli.py agentflow/tests/test_graph_mcp.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_hitl.py agentflow/tests/test_control_cmds.py agentflow/tests/test_new_module.py agentflow/tests/test_next_queue.py agentflow/tests/test_retro.py agentflow/tests/test_scorecard.py agentflow/tests/test_workspace_cli.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
git diff --exit-code -- agentflow/tests/fixtures/
```

## Project structure

```
agentflow/flow.py                 → build_parser calls the add_<command> functions; gains _all_flag; loses
                                    _continue_flags and the moved blocks; imports trimmed (section 4)
agentflow/views_cli.py            → add_status, add_agents, add_inbox, add_metrics, add_scorecard, add_lessons, add_dashboard
agentflow/run_cli.py              → _continue_flags, add_answer, add_approve, add_reject, add_run, add_resume, add_retry
agentflow/graph_cli.py            → add_graph
agentflow/tests/test_graph_cli.py → two flow.cmd_graph references (section 5)
ARCHITECTURES.md, docs/large-files.md → §5.1 ownership paragraph and rows; flow.py's recount
CHANGELOG.md, pyproject.toml, agentflow/pack.py → changelog line and version
```

Expected sizes: `flow.py` about 710 lines, `graph_cli.py` about 815, `run_cli.py` about 490, `views_cli.py` about 445;
all under 1,000.

## Code style

Each `add_<command>` sits just after its handler (or, for `add_graph`, after `cmd_graph_mcp`), has a one-line
docstring, and wraps the moved block unedited:

```python
def add_answer(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:
    """Declare `answer` (flow.py's build_parser calls this in --help order)."""
    ans = sub.add_parser("answer", help="answer the questions a run is waiting on")
    ans.add_argument("run")
    ...
    _continue_flags(ans)
    ans.set_defaults(func=cmd_answer)
    return ans
```

and `build_parser` reads:

```python
    _all_flag(views_cli.add_status(sub))
    _all_flag(views_cli.add_agents(sub))
    _all_flag(views_cli.add_inbox(sub))
    run_cli.add_answer(sub)
    run_cli.add_approve(sub)
    ...
```

Lazy imports inside a moved block stay lazy and inside the new function (`NODE_KINDS`, `DIRECTIONS` in `add_graph`).
Lines stay within the repository's ruff line length.

## Testing strategy

- **The existing tests** prove the behaviour: `test_feature_map.py` walks `flow.build_parser()` and must still find
  every leaf command, `test_graph_mcp.py` compares its checked arguments with `flow.build_parser().parse_args(...)`, and
  the CLI tests that call `flow.main` parse real argv. They pass with only the edits of section 5, and
  `agentflow/tests/fixtures/` (`explain/*.txt` included) doesn't change.
- **The help text is checked once, during the build and verify (D7).** A throwaway script outside the repository walks
  `flow.build_parser()` (every subparser, recursively), and for each path writes the path, `format_help()` and the
  leaf's `func` (`__module__` and `__qualname__`), with `COLUMNS` fixed. It runs at the fork commit before any edit and
  again after the move, on the same Python; the two outputs must be byte-identical, each leaf's `func` included (no
  handler moves). The result is reported in the PR.
  No golden file is added.
- **`test_portability.py`** runs `flow.py` as a script, which proves the module-level imports work.
- **`test_invariants.py`** shows the three command modules stay reached from `flow.py`, import only the stdlib and
  `yaml`, and add no suppression marker.
- C3 and C4 are checked by grep over the engine, tests excluded (`dest="all_repos"` only in `flow.py`; no
  `agentflow.flow` import in the three command modules) and by review. No new test file: the issue asks only for the move, and its to-do allows only
  test changes of where a name is reached.

## Boundaries

- **Always:** move a declaration block unedited, keeping its local names, comments and lazy imports. Keep the command
  order of section 3. Run the touched tests, the one-off help comparison and `uvx ruff@0.17.4 check .`. Bump the version
  with a changelog line.
- **Ask first:** moving a handler (D5). Any change to a help string, a flag, a default, a `dest`, a `metavar` or a
  choice. Any test change beyond section 5. A shared helper for the repeated `--config` flag, or any other
  deduplication beyond `_all_flag`. One `add_parsers` per module instead of one function per command (idea q3, option B:
  it would reorder `--help`).
- **Never:** add, rename or remove a command or flag; change the `--help` text; change `docs/feature-map.md`; move
  `build_parser` or `main` out of `flow.py`; import `flow` from a command module; declare `all_repos` outside `flow.py`;
  change `_graph_number` or `_graph_path`; edit a completed plan, an approved spec or a proposal; change a fixture or the
  `explain` golden files; add a third-party import, a project string, a `noqa`, a `type: ignore` or a
  `pragma: no cover`.

## Success criteria

- [ ] `ARCHITECTURES.md` §5.1 states the ownership rule of section 1, and the four CLI rows say who declares what.
- [ ] The 14 `add_<command>` functions of section 2 exist in their modules, each beside its handler, and `_continue_flags`
      lives in `run_cli.py`. `build_parser` declares none of those 14 commands itself.
- [ ] `build_parser` stays in `flow.py`, adds the 30 commands in section 3's order, and `--all` is declared only by
      `flow._all_flag`, on exactly `doctor`, `status`, `agents`, `inbox` and `next`.
- [ ] The one-off comparison of `agentflow --help` and every subcommand's `--help` (and each leaf's `func`) finds no
      difference between the fork commit and the change; the PR reports it.
- [ ] `flow.py` imports from the command modules only the names of section 4, and the three command modules import
      nothing from `flow.py`.
- [ ] `flow.py` is under 1,000 lines (about 710); the three command modules are each under 1,000.
- [ ] The tests in "Commands" pass, and the test diff is only the two references of section 5.
- [ ] `test_invariants.py`, `test_portability.py` and `test_feature_map.py` pass, with no new `# noqa`.
- [ ] `agentflow/tests/fixtures/explain/*.txt` are unchanged.
- [ ] `docs/large-files.md` shows `flow.py`'s new line count in its recount sentence, and `flow.py` has no row.
- [ ] The version is bumped in both places with a `CHANGELOG.md` entry, and `test_packaging.py` passes.
- [ ] `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Out of scope (deferred)

- Any new, renamed or removed flag or command, and any `--help` change (the issue's own out-of-scope).
- Moving the handlers still in `flow.py` (`init`, `doctor`, `validate`, `config`, `explain`, `next`, `backlog`, `queue`,
  `retro`, `ask`, `sync-prs`, `pause`, `cancel`, `archive`, `attach`, `workspace list`) into new command modules, with
  their flags (D5). That would take `flow.py` further down; a later issue can do it under the same rule.
- Moving `flow.py`'s own declarations into `add_<command>` functions inside `flow.py` (D5).
- A shared `--config` helper, or public names for the `_`-prefixed helpers used across modules.
- A permanent golden-file test of the `--help` output (D7).
- Updating `flow.*` names in completed plans, approved specs and proposals: they are records.

## Decisions

| # | Decision |
|---|---|
| D1 | The move happens now, for co-location, although `flow.py` is already under 1,000 lines. (idea q1, answer A) |
| D2 | Each command module declares its own commands' flags next to their handlers, and `flow.py`'s `build_parser` assembles them; `build_parser` stays in `flow.py`, so there is no import cycle and the tests keep importing it from there. (idea q2, answer A) |
| D3 | One small `add_<command>(sub)` per command, called by `flow.py` in today's exact order, so `--help` lists the commands as today. `_continue_flags` moves to `run_cli.py` with its four callers. (idea q3, answer A; the helper's move derived from it) |
| D4 | `flow.py` keeps `-C` and `--all`, as the issue's "Change" says ("flow.py keeps the common flags (-C, --all)"). `--all` is declared once, by `flow._all_flag`, which `build_parser` calls last on the five commands that take it; each `add_<command>` returns its parser for that. The help text is unchanged because `--all` is already each command's last flag, with the same text (assumption 6). Derived from the issue. |
| D5 | The commands whose handlers stay in `flow.py` keep their declarations inline in `build_parser`; no handler moves. The issue's estimate of about 440 lines predates #225–#227; about 220 leave, and the PR states the new count. (idea q4, answer A) |
| D6 | The ownership decision is written in `ARCHITECTURES.md` §5.1, with the PR pointing to it. (idea q6, answer A) |
| D7 | `--help` sameness is proven by a one-off before/after comparison run during build and verify and reported in the PR, not by a golden file: the issue allows only import-level test changes. (idea q5, answer A) |
| D8 | `test_graph_cli.py`'s two `flow.cmd_graph` calls become `graph_cli.cmd_graph`, and `flow.py` stops importing handlers it no longer uses, rather than re-exporting `cmd_graph` for the tests. This follows issue-227's D2 ("`flow.py` imports back only the names its remaining code uses and re-exports nothing else") and keeps ruff's unused-import check meaningful. Derived from the issue's "the only test changes are imports" and that precedent. |

## Open Questions

None blocking. The run's six idea questions were answered before this draft (D1–D3, D5–D7), and D4 and D8 follow from
the issue and from issue-227's precedent. A reviewer who would rather leave each `--all` declaration inline with its
command (moving it into `add_status`, `add_agents` and `add_inbox` and keeping `doctor`'s and `next`'s inline, with no
`_all_flag`), or keep `flow.cmd_graph` as a re-export so `test_graph_cli.py` doesn't change, should say so before
approval.

**Resolved (2026-12-20, API review)**

1. The module has no route, message or stored model; its contracts are Python interfaces (C1–C5). Checked against
   `d4f673b7`: every line range of section 2, the `--all` declarations, `flow.py`'s import list (section 4), the only
   references to departing names through `flow` (`test_graph_cli.py:1684`, `:1703`), that none of the three command
   modules imports `agentflow.flow` or already defines an `add_*`, and that no other spec's "Contracts this module
   needs" names issue-228. Made exact without changing a decision: C1's signature (`sub: argparse._SubParsersAction`,
   following `test_feature_map.py:91`) and return value (`add_graph` returns the `graph` parser), C3's list of the
   other `--all` flags and their dests, and C5's list of the 19 names that leave `flow`, with no re-export (D8). No
   decision record is affected, and nothing was left open.

## Next step

A human approves this spec (`Status: proposed` → `approved`), then `writing-plans`.
