# Issue 224: move flow.py's shared repository helpers into `cli_context.py`: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move nine shared helpers from `agentflow/flow.py` into a new `agentflow/cli_context.py`, with no change in behaviour, so later command modules (#225–#227) can use them without importing `flow`.

**Architecture:** The move is pure: every definition keeps its name, signature, body, docstring and comments. `flow.py` imports the nine bare names at module level, so its call sites stay as they are and `flow.<name> is cli_context.<name>`. The `sys.path` bootstrap at the top of `flow.py` is reshaped (walrus guard) so the module-level import passes ruff E402 with no `noqa`.

**Tech Stack:** Python 3.12, stdlib only in the new module (lazy `agentflow.*` imports inside function bodies), pytest, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-issue-224.md` (§1 what moves, §2 new module, §3 import, §4 bootstrap, §5 tests, §6 docs; contracts C1–C3; decisions D1–D5).

## Global Constraints

- Exactly nine names move, in this order: `repo_root`, `_find_repo`, `_pack_config`, `_load_cfg`, `_by`, `_human_errors`, `_workspace_or_error`, `_host_line`, `_run_all`. Nothing else moves (spec §1). Moving any other name, or editing a moved body, means stopping to ask.
- Names keep their leading underscore (D2). The move adds no annotation, default or keyword-only marker (C1).
- `cli_context.py` never imports `agentflow.flow`, at the top or inside a function (C2). Its top-level imports are the stdlib only, and its `agentflow` imports stay lazy inside the function bodies, as they are today (spec §2).
- Engine dependencies stay stdlib + `pyyaml>=6`. No project string, no `# noqa`, no `# type: ignore`, no `# pragma: no cover` (CLAUDE.md invariants; `test_invariants.py` baseline).
- `agentflow/tests/fixtures/` (the `explain/*.txt` golden files included) stays byte-identical.
- The test diff has only imports and monkeypatch targets: no assertion, fixture or expected output changes (spec §5).
- `uvx ruff@0.17.4 check .` prints `All checks passed!` before a task counts as done.
- Version: the next minor after what `main` holds (`3.86` → `3.87` today), in `pyproject.toml` `[project] version` and `agentflow/pack.py` `ENGINE_VERSION`. No `pack_fix.py` `Retired` entry: no prompt changes.

## Review Focus

1. **A command module imports `cli_context` before `flow` has loaded** (the #225–#227 case). A fresh interpreter should import `agentflow.cli_context` alone, with no cycle and no `agentflow` module loaded at import time. Task 1, Step 6 checks this.
2. **`bin/agentflow` runs `flow.py` as a script.** The reshaped bootstrap must put the same repository root at `sys.path[0]` before the module-level import runs. `test_portability.py` runs the script (Task 1, Step 7).
3. **A test or tool patches `flow._find_repo` to steer a lookup that now happens inside `cli_context`.** The patch silently stops reaching it (C3). Only `test_graph_cli.py:1677` depends on that today, and Task 1 adds the `cli_context` targets. The runner's full-suite gate catches any other case. A failure found there gets only a retargeted patch (spec §5).
4. **`--all` across the workspace** (`status|inbox|agents|next|doctor --all`). `_run_all` must still restore the working directory after each repository and print the same headers and errors. It also calls `_workspace_or_error` and `_host_line`, which now resolve inside `cli_context`. Task 1, Step 7 runs the workspace CLI tests.
5. **A lookup from a linked worktree** still finds the main checkout's pack (spec Assumption 1). The bodies of `repo_root`, `_find_repo` and `_pack_config` must be unchanged. Task 1's one-time source comparison (Step 5) proves that.

---

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/cli_context.py` (new, ~130 lines) | The context every CLI command needs: the repository and its pack, the config, who is acting, the refusals printed as errors, and the `--all` fan-out | The nine C1 names, with today's signatures | `agentflow/flow.py` now; the command modules of #225–#227 later |
| `agentflow/flow.py` (modified, about 120 lines shorter) | The CLI: `main`, `build_parser`, the commands, dispatch | Unchanged; also re-exports the nine names (C3) | `bin/agentflow`, `graph_mcp.py`, tests |
| `agentflow/tests/test_graph_cli.py` (modified) | Adds two patch pairs at `:1677` (D5) | n/a | n/a |
| `ARCHITECTURES.md`, `docs/large-files.md`, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | Module row, line count, changelog line, version | n/a | n/a |

---

### Task 1: Move the nine helpers into `agentflow/cli_context.py`

**Depends on:** none

**Files:**
- Create: `agentflow/cli_context.py`
- Modify: `agentflow/flow.py`. Change lines 14 (`import getpass`), 27–30 (the bootstrap), 33–55 (`repo_root`, `_find_repo`, `_pack_config`), 199–203 (`_load_cfg`), 251–268 (`_by`, `_human_errors`) and 1726–1792 (`_workspace_or_error`, `_host_line`, `_run_all`).
- Test: `agentflow/tests/test_graph_cli.py:18` (the `from agentflow import (...)` block) and `:1677`

**Interfaces:**
- Consumes: nothing from another task. Lazily, as today: `pack.main_checkout`, `pack.pack_config`, `config.load_config`, `config.ConfigError`, `repo_set.from_user_config`, `repo_set.NoWorkspace`, `layers.LayerError`, `repo_context.host_line`, `repo_context.parked_line`, `doctor.printable`, and the 11 exception classes `_human_errors` returns.
- Produces: `agentflow.cli_context` with exactly these nine top-level functions, in this order:
  `repo_root(start: Path) -> Path`, `_find_repo() -> Path`, `_pack_config() -> Path`, `_load_cfg(args: argparse.Namespace)`, `_by(args: argparse.Namespace) -> str`, `_human_errors() -> tuple[type[Exception], ...]`, `_workspace_or_error()`, `_host_line(path: Path) -> str | None`, `_run_all(args: argparse.Namespace) -> int`. `flow.<name>` is the same object for all nine.

- [ ] **Step 1: Write the failing test change (D5)**

In `agentflow/tests/test_graph_cli.py`, add `cli_context` to the `from agentflow import (...)` block at line 18, in its alphabetical place. Then extend the patched pairs at `:1677` so the loop reads:

```python
    for owner, name in ((flow, "_find_repo"), (flow, "_load_cfg"), (cli_context, "_find_repo"),
                        (cli_context, "_load_cfg"), (config, "load_config"), (graph_workspace, "settings_for")):
        monkeypatch.setattr(owner, name, boom)
```

No assertion changes.

- [ ] **Step 2: Run it and watch it fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest "agentflow/tests/test_graph_cli.py::test_cmd_graph_with_at_loads_no_pack" --import-mode=prepend -q`
Expected: a collection error, `ImportError: cannot import name 'cli_context' from 'agentflow'`.

- [ ] **Step 3: Create `agentflow/cli_context.py`**

The module's top is the exact block in the spec's "Code style" section: the docstring, `from __future__ import annotations`, then `argparse`, `getpass`, `os`, `shlex`, `subprocess`, `from pathlib import Path`. Below it, cut and paste the nine definitions from `flow.py` in the order of the Interfaces block above, byte for byte, with two blank lines between them. Their lazy `from agentflow... import` lines stay inside the bodies. Don't add any other code. Don't add `from agentflow import flow`.

- [ ] **Step 4: Change `agentflow/flow.py`**

1. Delete the nine definitions (and the blank lines around each one, so ruff's E30x-style spacing stays two blank lines; E30x isn't selected, but keep the file tidy).
2. Delete `import getpass` (line 14), which only `_by` used. `os`, `shlex` and `subprocess` stay because other code in `flow.py` still uses them. Run ruff to confirm.
3. Replace the bootstrap at lines 27–30 with the spec §4 form, then add the import right under it:

```python
# The repo root goes on sys.path so `agentflow.*` imports work when this file runs as a script.
if (_ROOT := str(Path(__file__).resolve().parents[1])) not in sys.path:
    sys.path.insert(0, _ROOT)

from agentflow.cli_context import (_by, _find_repo, _host_line, _human_errors, _load_cfg, _pack_config,
                                   _run_all, _workspace_or_error, repo_root)
```

No call site in `flow.py` changes.

- [ ] **Step 5: Run the one-time checks (report the output; keep no test)**

Lint first, because E402 is the risk (spec §4):
Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`. If E402 shows, fix the bootstrap's form with the same effect. Never add a `noqa`.

Source comparison (spec "Testing strategy"):
Run: `uv run --no-project python -c "import ast,subprocess;N=['repo_root','_find_repo','_pack_config','_load_cfg','_by','_human_errors','_workspace_or_error','_host_line','_run_all'];old=subprocess.run(['git','show','810c5740:agentflow/flow.py'],capture_output=True,text=True,check=True).stdout;defs=lambda s:[(d.name,ast.get_source_segment(s,d)) for d in ast.parse(s).body if isinstance(d,ast.FunctionDef)];o=dict(defs(old));c=defs(open('agentflow/cli_context.py').read());f=[n for n,_ in defs(open('agentflow/flow.py').read())];print('order',[n for n,_ in c]==N,'bad',[n for n in N if [s for m,s in c if m==n]!=[o[n]] or n in f])"`
Expected: `order True bad []`. That means `cli_context` defines exactly the nine, in order, each with source identical to the fork commit's, and `flow.py` defines none of them.

Import direction (C2):
Run: `grep -nE 'agentflow\.flow|import flow|from agentflow import .*\bflow\b|^from agentflow|^import agentflow' agentflow/cli_context.py`
Expected: no output. That means no import of `flow` and no top-level `agentflow` import.

- [ ] **Step 6: Check the import order and object identity (Review Focus 1, C3)**

Run: `uv run --no-project --with pyyaml python -c "import sys;import agentflow.cli_context as c;print(sorted(m for m in sys.modules if m.startswith('agentflow.')));import agentflow.flow as f;print(all(getattr(f,n) is getattr(c,n) for n in 'repo_root _find_repo _pack_config _load_cfg _by _human_errors _workspace_or_error _host_line _run_all'.split()))"`
Expected: `['agentflow.cli_context']`, then `True`.

- [ ] **Step 7: Run the touched and covering tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_guards.py agentflow/tests/test_ask_cli.py agentflow/tests/test_graph_cli.py agentflow/tests/test_state.py agentflow/tests/test_config.py --import-mode=prepend -q`
Expected: all pass.

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_workspace_cli.py agentflow/tests/test_mixed_workspace.py agentflow/tests/test_graph_workspace.py --import-mode=prepend -q`
Expected: all pass.

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: all pass. `test_invariants.py` shows that `cli_context.py` is reached from `flow.py`, imports only the stdlib and `yaml`, and adds no suppression marker. If a test fails only because its patch no longer reaches a moved caller, retarget the patch to `cli_context` (or add the `cli_context` target beside it). Change nothing else. Any other failure means stopping to ask.

Run: `git diff --exit-code -- agentflow/tests/fixtures/`
Expected: exit 0, no output.

- [ ] **Step 8: Commit** (the runner commits in an agentflow run; an interactive session commits only when asked)

```bash
git add agentflow/cli_context.py agentflow/flow.py agentflow/tests/test_graph_cli.py
git commit -m "Move flow.py's shared repository helpers into cli_context.py"
```

---

### Task 2: Docs, changelog and version bump

**Depends on:** Task 1

**Files:**
- Modify: `ARCHITECTURES.md:265` (§5.1 Module reference: add a row under `flow.py`)
- Modify: `docs/large-files.md:3,7`
- Modify: `CHANGELOG.md:8`
- Modify: `pyproject.toml:7`, `agentflow/pack.py:27`
- Test: `agentflow/tests/test_packaging.py`, `agentflow/tests/test_feature_map.py` (run only, unchanged)

**Interfaces:**
- Consumes: Task 1's commit (its short sha, for the line count) and `flow.py`'s new line count.
- Produces: nothing code uses.

- [ ] **Step 1: Add the `ARCHITECTURES.md` row**

Directly under the `| **CLI** | \`flow.py\` | ... |` row (line 265), add:

```markdown
| | `cli_context.py` | The shared context of the CLI commands: repository and pack discovery (`repo_root`, `_find_repo`, `_pack_config`), config loading (`_load_cfg`), the actor (`_by`), the refusals printed as errors (`_human_errors`), and the `--all` fan-out (`_run_all`, `_workspace_or_error`, `_host_line`). Imported by `flow.py` and the command modules; never imports `flow`. |
```

- [ ] **Step 2: Update `docs/large-files.md`**

Run: `wc -l agentflow/flow.py` and `git rev-parse --short=8 HEAD` (Task 1's commit).
Set the `flow.py` row's LOC (line 7) to the new count. At the end of the paragraph on line 3, append: `` `flow.py` recounted on 2026-12-17 at commit `<sha>`, after issue 224 moved its shared helpers into `cli_context.py`. `` The table stays largest-first: if `flow.py` falls below `lanes.py` (2370), move its row and renumber.

- [ ] **Step 3: Write the changelog line and bump the version**

Check what `main` holds: `git grep -n ENGINE_VERSION origin/main -- agentflow/pack.py`. The new version is the next minor past it (`3.87` if `main` holds `3.86`).

In `CHANGELOG.md`, add a `### Changed` subsection under `## [Unreleased]`, above the existing `### Fixed`, with:

```markdown
- `flow.py`'s shared repository helpers (`repo_root`, `_find_repo`, `_pack_config`, `_load_cfg`, `_by`, `_human_errors`, `_workspace_or_error`, `_host_line`, `_run_all`) move into the new `agentflow/cli_context.py`, so a command module can use them without importing `flow` (issue 224). No command, flag, message or exit code changes.
```

Then rename `## [Unreleased]` to `## [3.87] - 2026-12-17` (it keeps the existing `Fixed` entries), and add a fresh, empty `## [Unreleased]` above it. Set `version = "3.87"` in `pyproject.toml` (keep the trailing comment) and `ENGINE_VERSION = "3.87"` in `agentflow/pack.py` (keep the comment). Leave the pack's `version:` in `.agentflow/config.yaml` alone.

- [ ] **Step 4: Run the checks**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_feature_map.py --import-mode=prepend -q`
Expected: all pass.

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

- [ ] **Step 5: Commit** (the runner commits in an agentflow run)

```bash
git add ARCHITECTURES.md docs/large-files.md CHANGELOG.md pyproject.toml agentflow/pack.py
git commit -m "Record cli_context.py in the docs and bump the version to 3.87"
```

---

## Spec coverage

| Spec item | Task |
|---|---|
| §1 what moves, §2 the new module, C1 | Task 1, Steps 3, 5 |
| §3 the module-level import, C3 | Task 1, Steps 4, 6 |
| §4 the bootstrap, D4 | Task 1, Steps 4, 5, 7 (`test_portability.py`) |
| §5 tests, D5 | Task 1, Steps 1, 2, 7 |
| C2 import direction | Task 1, Steps 5, 6 |
| §6 docs, changelog, version | Task 2 |
| Success criteria: fixtures unchanged, ruff, invariants | Task 1, Steps 5, 7; Task 2, Step 4 |
