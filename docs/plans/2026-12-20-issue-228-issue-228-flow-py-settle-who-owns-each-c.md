# issue-228: each command module declares its own flags — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the argparse declarations of the 14 commands whose handlers live in `views_cli.py`, `run_cli.py` and
`graph_cli.py` out of `flow.build_parser` into one `add_<command>(sub)` per command beside its handler, with every
`--help` byte-identical.

**Architecture:** A pure move. Each moved block (`flow.py` line ranges of spec §2, at `d4f673b7`) is wrapped unedited
in a module-level `add_<command>(sub: argparse._SubParsersAction) -> argparse.ArgumentParser` that returns the
command's own parser. `flow.build_parser` keeps the top-level parser, `-C`, the order of the 30 commands (spec §3), its
own commands' inline declarations, and declares the workspace fan-out `--all` once through a new `_all_flag` helper.
`flow.py` imports back only the names its remaining code uses (spec §4) and re-exports nothing new.

**Tech Stack:** Python 3.12+, stdlib `argparse`, pytest, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-issue-228.md` (sections 1–6, Contracts C1–C5, Boundaries).

## Global Constraints

- Pure move: no command, flag, default, `dest`, `metavar`, choice or help string changes; `--help` text and command
  order stay byte-identical (spec Boundaries "Never").
- A moved block keeps its local names (`ans`, `app`, `rej`, `run`, `res`, `ret`, `status`, `agents`, `inbox`, `met`,
  `shape`, `sco`, `les`, `das`, `gph`, `gph_sub`, …), comments and lazy imports; only the indentation, the `return`
  line and the dropped `--all` lines differ.
- C1 signature, exactly: `def add_<command>(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:` with a
  one-line docstring `"""Declare `<command>` (flow.py's build_parser calls this in --help order)."""`, placed just after
  its handler (`add_graph` after `cmd_graph_mcp`). No `__all__` is added to any module.
- C3: `dest="all_repos"` appears only in `flow._all_flag`, applied last to exactly `doctor`, `status`, `agents`,
  `inbox`, `next`. `metrics --all` (dest `all`), `graph build|status --all` (dest `graph_all`) and `backlog list --all`
  (dest `all`) are their commands' own flags.
- C4: `graph_cli.py`, `run_cli.py`, `views_cli.py` never import `agentflow.flow`.
- C5: no alias or re-export of a name that leaves `flow`; `__all__` stays `["_host_line", "repo_root"]`.
- `build_parser` and `main` stay in `flow.py`; no handler moves; `_graph_number` and `_graph_path` are not edited.
- Engine imports stay stdlib + `yaml`; no `# noqa`, `# type: ignore`, `# pragma: no cover`; every file under 1,000 lines.
- `agentflow/tests/fixtures/` (the `explain/*.txt` goldens included) does not change. The only test edit is
  `test_graph_cli.py:1684` and `:1703` (`flow.cmd_graph` → `graph_cli.cmd_graph`).
- Agents in a run never commit; the runner commits after each task's gates.

## Review Focus

1. **`--all` placement** — `agentflow status --help` (and `agents`, `inbox`, `doctor`, `next`) still lists `--all`
   last with the same text, and `status --all` still sets `all_repos=True` so `main` fans out. Pinned by the help dump
   and the parse samples of Task 1.
2. **`run`'s `--issue` / `--work-item` exclusive group** — giving both still exits with argparse's error (code 2), and
   `--work-item 7` still sets `issue="7"`. Pinned by the parse samples (Task 2).
3. **Continue flags on the four HITL commands** — `approve r1 plan --no-continue --detach` still parses to the same
   namespace once `_continue_flags` lives in `run_cli.py`. Pinned by the parse samples (Task 2).
4. **`graph` leaves keep their handler** — every `graph` leaf's `func` stays `agentflow.graph_cli.cmd_graph`
   (`graph mcp` → `cmd_graph_mcp`), and `graph build --all` keeps dest `graph_all`, not `all_repos`. Pinned by the
   help dump's `func:` lines and the parse samples (Task 3).
5. **Running `flow.py` as a script** (`bin/agentflow`) — module-level imports of `graph_cli`, `run_cli`, `views_cli`
   resolve without a cycle. Pinned by `test_portability.py` (Tasks 1–3).

## The one-off help check (used by Tasks 1–3, spec D7)

Not a repository file: the script lives outside the repo, at `/tmp/issue-228-help/dump_help.py`, and is never
committed. Create it once with the Write tool (Task 1, Step 1); a later session re-creates it from this block if `/tmp`
was cleared. It takes the root of an `agentflow` tree and an output path, walks `build_parser()` recursively, and
writes each parser's path, `format_help()`, the leaf's `func` (`__module__.__qualname__`), then the result of parsing a
fixed list of sample argvs.

```python
"""Dump agentflow's --help for every parser, each leaf's func and sample parses: dump_help.py <root> <out>."""
import os
import sys

os.environ["COLUMNS"] = "100"
os.environ["NO_COLOR"] = "1"
sys.path.insert(0, sys.argv[1])
import argparse

from agentflow import flow

SAMPLES = [
    ["status", "--all"], ["-C", "/x", "status", "r1"], ["agents", "--watch", "--all"], ["inbox", "--all"],
    ["doctor", "--all"], ["next", "--all"], ["metrics", "--all"], ["dashboard", "--port", "0"],
    ["run", "feature", "--issue", "1", "--work-item", "2"], ["run", "feature", "--work-item", "7", "--model", "plan=x"],
    ["approve", "r1", "plan", "--no-continue", "--detach"], ["retry", "r1", "step", "--reason", "why", "--config", "c"],
    ["answer", "r1", "--set", "q1=A"], ["resume", "r1", "--mark-done"],
    ["graph", "build", "--all"], ["graph", "status", "--all", "--json"],
]


def name(func):
    return f"{func.__module__}.{func.__qualname__}" if func else "-"


def walk(parser, path, out):
    out.append(f"=== {' '.join(path)}\n{parser.format_help()}func: {name(parser.get_default('func'))}\n")
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for sub_name, child in action.choices.items():
                walk(child, [*path, sub_name], out)


out = []
parser = flow.build_parser()
walk(parser, ["agentflow"], out)
for argv in SAMPLES:
    try:
        ns = vars(parser.parse_args(argv))
        ns["func"] = name(ns.get("func"))
        out.append(f"--- {argv}: {sorted(ns.items())}\n")
    except SystemExit as exc:
        out.append(f"--- {argv}: exit {exc.code}\n")
with open(sys.argv[2], "w") as fh:
    fh.write("".join(out))
```

The baseline is always rebuilt from the fork commit, so it never depends on which task ran first. Run each command
separately (one command per Bash call):

```
mkdir -p /tmp/issue-228-help/base
git archive --format=tar --output=/tmp/issue-228-help/base.tar d4f673b7 agentflow
tar -xf /tmp/issue-228-help/base.tar -C /tmp/issue-228-help/base
uv run --no-project --with pyyaml python /tmp/issue-228-help/dump_help.py /tmp/issue-228-help/base /tmp/issue-228-help/before.txt
uv run --no-project --with pyyaml python /tmp/issue-228-help/dump_help.py <absolute worktree path> /tmp/issue-228-help/after.txt
cmp /tmp/issue-228-help/before.txt /tmp/issue-228-help/after.txt
```

**Pass:** `cmp` prints nothing and exits 0. `before.txt` must contain a `=== agentflow graph mcp` block and the
`--- ['run', 'feature', '--issue', '1', '--work-item', '2']: exit 2` line (a sanity check that the dump is complete).
argparse's error messages for the failing sample go to stderr and are not compared.

## File Structure

No new package and no new repository file. Responsibilities after the change:

| File | Responsibility after the change | New interface | Imported by |
|---|---|---|---|
| `agentflow/flow.py` | Top-level parser, `-C`, `--all` (`_all_flag`), command order, inline declarations of its own 16 commands, `main` and dispatch | `_all_flag(parser: argparse.ArgumentParser) -> None` (private) | `bin/agentflow`, tests |
| `agentflow/views_cli.py` | Read-only commands' handlers **and** their flags | `add_status`, `add_agents`, `add_inbox`, `add_metrics`, `add_scorecard`, `add_lessons`, `add_dashboard` | `flow.py` |
| `agentflow/run_cli.py` | Run lifecycle commands' handlers **and** their flags; `_continue_flags` | `add_answer`, `add_approve`, `add_reject`, `add_run`, `add_resume`, `add_retry`; `_continue_flags` (moved) | `flow.py` |
| `agentflow/graph_cli.py` | `graph` commands' handlers, validators **and** flags | `add_graph` | `flow.py`, `graph_mcp.py` (unchanged use) |

All four tasks edit `flow.py`, so they run in sequence; none is in a parallel group.

---

### Task 1: `views_cli.py` declares its seven commands; `flow._all_flag` owns `--all`

**Depends on:** none

**Files:**
- Modify: `agentflow/views_cli.py` (add seven `add_*` functions, each just after its handler: `cmd_status` :113,
  `cmd_inbox` :145, `cmd_agents` :209, `cmd_metrics` :222, `cmd_scorecard` :250, `cmd_lessons` :286, `cmd_dashboard` :344)
- Modify: `agentflow/flow.py` (imports :30–:31; `build_parser` blocks :505–:510, :528–:546, :626 (`next`'s `--all`),
  :689–:714, :766–:769; new `_all_flag` beside `_since_date`)
- Modify: `ARCHITECTURES.md:269` (the `views_cli.py` row)
- Test: none new (existing tests plus the one-off help check)

**Interfaces:**
- Consumes: nothing from other tasks.
- Produces: `views_cli.add_status|add_agents|add_inbox|add_metrics|add_scorecard|add_lessons|add_dashboard(sub:
  argparse._SubParsersAction) -> argparse.ArgumentParser` (C1); `flow._all_flag(parser: argparse.ArgumentParser) ->
  None`, which Tasks 2–3 leave as is.

- [x] **Step 1: Write the check and record the baseline.** Create `/tmp/issue-228-help/dump_help.py` from the block
  above, build `before.txt` from `d4f673b7`, and confirm the new names don't exist yet:
  `uv run --no-project --with pyyaml python -c "from agentflow.views_cli import add_status"`
  Expected: `ImportError: cannot import name 'add_status'`.
- [x] **Step 2: Add `_all_flag` to `flow.py`** with the exact body and docstring of spec §3 (help text
  `"run once for every repository of your workspace (`workspace.roots` in your user config)"`). In `build_parser`,
  replace the inline `--all` of `doctor` (:508–:509) and `next` (:626) with `_all_flag(doc)` / `_all_flag(nxt)` at the
  same position (each is already the command's last flag, before `set_defaults`; keep the existing local name of
  `next`'s parser).
- [x] **Step 3: Move the seven blocks** of spec §2's `views_cli.py` rows into `add_status`, `add_agents`, `add_inbox`
  (each without its `--all` lines), `add_metrics` (keeps its own `--all`, dest `all`), `add_scorecard`, `add_lessons`,
  `add_dashboard`. Each ends with `return <its parser variable>`. In `build_parser`, at the same positions, call
  `_all_flag(views_cli.add_status(sub))`, `_all_flag(views_cli.add_agents(sub))`, `_all_flag(views_cli.add_inbox(sub))`,
  `views_cli.add_metrics(sub)`, `views_cli.add_scorecard(sub)`, `views_cli.add_lessons(sub)`,
  `views_cli.add_dashboard(sub)`.
- [x] **Step 4: Trim `flow.py`'s imports.** Add `from agentflow import views_cli` (spec §3 names the module import;
  Tasks 2–3 extend it to `graph_cli, run_cli, views_cli`), and reduce the `views_cli` name import to
  `_print_retro_due, _print_usage_wait, _table` (spec §4).
- [x] **Step 5: Help check.** Build `after.txt` from the worktree and `cmp` (see the check section). Expected: no output.
- [x] **Step 6: Grep checks.** `grep -n 'dest="all_repos"' agentflow/flow.py agentflow/views_cli.py` → one line, in
  `_all_flag`. `grep -n 'agentflow.flow\|import flow' agentflow/views_cli.py` → nothing.
- [x] **Step 7: Update the `views_cli.py` row** of `ARCHITECTURES.md` §5.1: replace "Dispatched by `flow.py`'s parser"
  with "Declares its commands' flags (`add_status`, `add_agents`, `add_inbox`, `add_metrics`, `add_scorecard`,
  `add_lessons`, `add_dashboard`), which `flow.py`'s `build_parser` calls in `--help` order (`flow.py` adds `--all`)";
  keep the rest of the row.
- [x] **Step 8: Run tests and lint.**
  `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map.py agentflow/tests/test_metrics.py agentflow/tests/test_scorecard.py agentflow/tests/test_lessons.py agentflow/tests/test_next_queue.py agentflow/tests/test_workspace_cli.py agentflow/tests/test_doctor.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
  Expected: all pass. `uvx ruff@0.17.4 check .` → `All checks passed!`. `git diff --exit-code -- agentflow/tests/` → exit 0.

### Task 2: `run_cli.py` declares the run lifecycle commands and owns `_continue_flags`

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/run_cli.py` (move `_continue_flags` here unedited; add six `add_*` functions, each just after its
  handler: `cmd_answer` :76, `cmd_approve` :148, `cmd_reject` :174, `cmd_run` :328, `cmd_resume` :371, `cmd_retry` :399;
  `_continue_flags` goes before `add_answer`, its first caller)
- Modify: `agentflow/flow.py` (delete `_continue_flags` :472–:476; `build_parser` blocks :548–:609 and :753–:759;
  imports :28–:29)
- Modify: `ARCHITECTURES.md:268` (the `run_cli.py` row)

**Interfaces:**
- Consumes: `flow.build_parser`'s order and the `from agentflow import …` line from Task 1.
- Produces: `run_cli.add_answer|add_approve|add_reject|add_run|add_resume|add_retry(sub: argparse._SubParsersAction)
  -> argparse.ArgumentParser` (C1); `run_cli._continue_flags(parser: argparse.ArgumentParser) -> None` (moved, body
  unchanged).

- [x] **Step 1: Confirm the starting point.** Re-create the check script if `/tmp/issue-228-help/dump_help.py` is
  missing, rebuild `before.txt` if missing, and run
  `uv run --no-project --with pyyaml python -c "from agentflow.run_cli import add_run"`.
  Expected: `ImportError: cannot import name 'add_run'`.
- [x] **Step 2: Move `_continue_flags`** unedited from `flow.py` to `run_cli.py`.
- [x] **Step 3: Move the six blocks** of spec §2's `run_cli.py` rows into `add_answer`, `add_approve`, `add_reject`,
  `add_run` (with its local `flag_help` dict, the `PARAM_FLAGS` loop and the `--issue`/`--work-item` exclusive group,
  unedited), `add_resume`, `add_retry`, each returning its parser. In `build_parser`, at the same positions, call
  `run_cli.add_answer(sub)`, `run_cli.add_approve(sub)`, `run_cli.add_reject(sub)`, `run_cli.add_run(sub)`,
  `run_cli.add_resume(sub)` and, after `archive`, `run_cli.add_retry(sub)`.
- [x] **Step 4: Trim `flow.py`'s imports**: module import becomes `from agentflow import run_cli, views_cli`; the
  `run_cli` name import becomes `_parse_models, _preflight, _run_cfg` only (drops `PARAM_FLAGS` and the six `cmd_*`).
- [x] **Step 5: Help check** (`after.txt`, `cmp`). Expected: no output; the `--issue`/`--work-item` sample still reads `exit 2`.
- [x] **Step 6: Grep checks.** `grep -n '_continue_flags\|PARAM_FLAGS' agentflow/flow.py` → nothing.
  `grep -n 'agentflow.flow\|import flow' agentflow/run_cli.py` → nothing.
- [x] **Step 7: Update the `run_cli.py` row** of `ARCHITECTURES.md` §5.1: "Dispatched by `flow.py`'s parser" becomes
  "Declares its commands' flags (`add_answer`, `add_approve`, `add_reject`, `add_run`, `add_resume`, `add_retry`, with
  `_continue_flags`), which `flow.py`'s `build_parser` calls in `--help` order"; keep the rest.
- [x] **Step 8: Run tests and lint.**
  `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map.py agentflow/tests/test_hitl.py agentflow/tests/test_control_cmds.py agentflow/tests/test_new_module.py agentflow/tests/test_retro.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
  Expected: all pass. `uvx ruff@0.17.4 check .` → `All checks passed!`. `git diff --exit-code -- agentflow/tests/` → exit 0.

### Task 3: `graph_cli.py` declares `graph`; the ownership rule is written down

**Depends on:** Task 2

**Files:**
- Modify: `agentflow/graph_cli.py` (add `add_graph` after `cmd_graph_mcp` :692, at the end of the module)
- Modify: `agentflow/flow.py` (`build_parser` block :777–:878; import :27; module import line)
- Modify: `agentflow/tests/test_graph_cli.py:1684`, `:1703` (`flow.cmd_graph(` → `graph_cli.cmd_graph(`; the file
  already imports `graph_cli`; `flow.build_parser()` on those lines stays)
- Modify: `ARCHITECTURES.md` §5.1 (:261–:269: ownership paragraph, `flow.py` and `graph_cli.py` rows)
- Modify: `docs/large-files.md:3` (recount sentence)

**Interfaces:**
- Consumes: Tasks 1–2's `build_parser` and module import line.
- Produces: `graph_cli.add_graph(sub: argparse._SubParsersAction) -> argparse.ArgumentParser`, returning the `graph`
  parser (not a leaf); lazily imports `NODE_KINDS` from `agentflow.graph_model` and `DIRECTIONS` from
  `agentflow.graph_walk` inside its body, as today.

- [x] **Step 1: Confirm the starting point.** Re-create the script / `before.txt` if missing, then run
  `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_cli.py --import-mode=prepend -q`
  after editing only the two test lines to `graph_cli.cmd_graph(...)`: they pass already (the handler is the same
  object); this edit must not depend on the move. Then
  `uv run --no-project --with pyyaml python -c "from agentflow.graph_cli import add_graph"` → `ImportError`.
- [x] **Step 2: Move the graph block** (:777–:878, the two lazy imports, `gph`, `gph_sub`, the nested `_graph_arg`
  and every subcommand, `graph mcp` → `cmd_graph_mcp`) unedited into `add_graph`, ending `return gph`. In
  `build_parser`, the last command becomes `graph_cli.add_graph(sub)`.
- [x] **Step 3: Trim `flow.py`'s imports**: delete the `from agentflow.graph_cli import …` line; the module import
  becomes `from agentflow import graph_cli, run_cli, views_cli`. Check that `build_parser`'s remaining lazy import is
  only `ROUTE_PROFILES`.
- [x] **Step 4: Help check** (`after.txt`, `cmp`). Expected: no output; every `=== agentflow graph …` leaf still shows
  `func: agentflow.graph_cli.cmd_graph` (`graph mcp`: `cmd_graph_mcp`).
- [x] **Step 5: Whole-change grep checks.**
  `grep -n 'dest="all_repos"' agentflow/flow.py agentflow/graph_cli.py agentflow/run_cli.py agentflow/views_cli.py` →
  exactly one line (`_all_flag`).
  `grep -n 'agentflow.flow\|import flow' agentflow/graph_cli.py agentflow/run_cli.py agentflow/views_cli.py` → nothing.
  `grep -c '= sub.add_parser(' agentflow/flow.py` → 16 (30 at `d4f673b7`; its own commands only).
  `grep -n '^__all__' agentflow/flow.py` → `["_host_line", "repo_root"]`.
  `wc -l agentflow/flow.py agentflow/graph_cli.py agentflow/run_cli.py agentflow/views_cli.py` → each under 1,000
  (about 710, 815, 490, 445).
- [x] **Step 6: Write the rule down.** In `ARCHITECTURES.md` §5.1, above the module table, add one paragraph stating
  spec §1: a command's argparse declaration lives in the module that holds its handler, as one `add_<command>(sub)` per
  command; `flow.py`'s `build_parser` creates the top-level parser and the subparsers action and calls them and its
  own declarations in `--help` order; `flow.py` owns the top-level parser, `-C`, `--all` (dest `all_repos`, read by
  `main` for `cli_context._run_all`), `main`, the dispatch through `args.func` and the order. Update the `flow.py` row
  (:265) to say it owns `-C`, `--all`, `main` and the command order and declares only the commands whose handlers it
  holds, and the `graph_cli.py` row (:267): "Dispatched by `flow.py`'s parser" becomes "Declares the `graph` commands'
  flags (`add_graph`), which `flow.py`'s `build_parser` calls last".
- [x] **Step 7: Recount.** Append to `docs/large-files.md`'s recount sentence: ", and again on 2026-12-20, after issue
  228 moved the flags of the commands it no longer handles into their command modules (`flow.py` <N> lines)", with `<N>`
  from `wc -l`. `flow.py` gets no row.
- [x] **Step 8: Run tests and lint.**
  `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map.py agentflow/tests/test_graph_cli.py agentflow/tests/test_graph_mcp.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
  Expected: all pass. `uvx ruff@0.17.4 check .` → `All checks passed!`. `git diff --stat -- agentflow/tests/` → only
  `test_graph_cli.py`, 2 lines changed; `git diff --exit-code -- agentflow/tests/fixtures/` → exit 0.

### Task 4: Changelog and version bump

**Depends on:** Task 3

**Files:**
- Modify: `CHANGELOG.md:8` (`## [Unreleased]`)
- Modify: `pyproject.toml:7` (`[project] version`)
- Modify: `agentflow/pack.py` (`ENGINE_VERSION`)

**Interfaces:**
- Consumes: nothing.
- Produces: version `3.94` (or the next minor past `main`'s if `main` moved beyond 3.93: check
  `git show origin/main:pyproject.toml` first and never reuse a version on `main`).

- [ ] **Step 1: Changelog line.** Under `## [Unreleased]`, add `### Changed` with one line: the argparse declarations
  of the `status`, `agents`, `inbox`, `metrics`, `scorecard`, `lessons`, `dashboard`, `answer`, `approve`, `reject`,
  `run`, `resume`, `retry` and `graph` commands moved from `flow.py` into their handlers' modules (`add_<command>` in
  `views_cli.py`, `run_cli.py`, `graph_cli.py`), with the ownership rule in `ARCHITECTURES.md` §5.1; `--help` and every
  flag are unchanged.
- [ ] **Step 2: Bump.** Set `pyproject.toml` `version = "3.94"` (keep its trailing comment) and `ENGINE_VERSION =
  "3.94"` in `agentflow/pack.py`; rename `## [Unreleased]` to `## [3.94] - 2026-12-20` and add a fresh empty
  `## [Unreleased]` above it. Do not touch `.agentflow/config.yaml`'s `version:`.
- [ ] **Step 3: Verify.**
  `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q`
  → pass. `uvx ruff@0.17.4 check .` → `All checks passed!`. Re-run the help `cmp` once more → no output (record the
  result for the PR body: "help and every subcommand's help, with each leaf's func and 16 sample parses, are
  byte-identical to `d4f673b7`").
