# Issue 225: move flow.py's graph commands into `graph_cli.py`: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the 24 graph definitions out of `agentflow/flow.py` into a new `agentflow/graph_cli.py`, unedited, so `graph_mcp.py` stops importing `flow`.

**Architecture:** A pure move. `graph_cli.py` takes the definitions in the spec's §1 order and imports four `cli_context` names at the top. `flow.py` keeps `build_parser` (graph section included) and imports the four names its parser needs from `graph_cli`. `graph_mcp.py`'s lazy `flow` imports become lazy `graph_cli` imports. Tests change only references and monkeypatch targets.

**Tech Stack:** Python 3.12 stdlib + `pyyaml`; pytest via `uv`; ruff 0.17.4.

**Spec:** `docs/specs/agentflow-issue-225.md` (decisions D1–D6, contracts C1–C3). Line numbers below are the ones at the fork commit `f15efeff` (the branch's later commits touch only docs and `backlog.yml`).

## Global Constraints

- A pure move: each moved definition keeps its name, signature, body, docstring and comments, byte for byte, in the §1 order (D2, Boundaries "Always").
- `graph_cli.py` never imports `agentflow.flow`, at the top or in a function; `graph_mcp.py` imports `graph_cli`, never `flow` (C2).
- The other `agentflow` imports in the moved bodies stay lazy, inside the functions (spec §2).
- `flow.py` imports exactly `from agentflow.graph_cli import _graph_number, _graph_path, cmd_graph, cmd_graph_mcp`, with no `__all__` entry, and re-exports nothing else (D3, C3).
- `build_parser`, `_since_date`, `_continue_flags` and `_graph_arg` stay in `flow.py` unchanged (#228 is out of scope).
- Tests change only an import, a reference or a monkeypatch target; no assertion, fixture or expected output changes. `agentflow/tests/fixtures/` (the `explain/*.txt` goldens included) doesn't change.
- No new `# noqa`, `# type: ignore` or `# pragma: no cover`; no third-party import; no project string.
- Completed plans, approved specs and proposals are records: never edit `flow.*` names in them (D5).
- Version: next minor, `3.88` → `3.89` (or past whatever `main` holds when Task 2 runs), in `pyproject.toml` and `agentflow/pack.py` `ENGINE_VERSION`. No `pack_fix.py` `Retired` entry.
- Every Python file stays under 1,000 lines (`graph_cli.py` ≈ 710).
- `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Review Focus

1. **`flow.py` run as a script** (`bin/agentflow`, `graph mcp` launched as `python flow.py graph mcp`): the new `from agentflow.graph_cli import ...` must sit after the `sys.path` insert (beside the `cli_context` import, before `__all__`), or the script fails to start. Pinned by `test_layout.py`, `test_portability.py` and `test_graph_mcp.py`'s `FLOW` subprocess tests (Task 1 Step 6).
2. **Importing `graph_mcp` must not load `flow`** (C2): a stray `from agentflow import flow` left in one of the five lazy spots, or an import cycle at load time. Pinned by the grep and the `sys.modules` check in Task 1 Step 7.
3. **A monkeypatch that silently stops reaching the code:** a test still patching `flow.cmd_graph` or `flow._impact_links` would pass vacuously or fail confusingly. The research grep found exactly the spec §5 table; Task 1 Step 1 retargets all of them and Step 7 greps for leftovers.
4. **Refusals inside a run** (`AGENTFLOW_GRAPH_SNAPSHOT` / `AGENTFLOW_RUN`) and `printable` output unchanged: guarded by leaving bodies unedited (the one-time comparison in Task 1 Step 5) and by `test_graph_pin.py` / `test_graph_context.py`.
5. **Unused imports after the move:** `flow.py` must drop `shlex` and `from dataclasses import dataclass` (used only by the moved code) and keep every `cli_context` name (all nine are still used in `flow.py`); `graph_cli.py` must import exactly what its bodies use. Pinned by ruff (Task 1 Step 8).

## File Structure

| File | Change | Responsibility / interface | Imported by |
|---|---|---|---|
| `agentflow/graph_cli.py` | **Create** | The `agentflow graph` commands and helpers: the 24 names of spec §1 (C1), notably `cmd_graph(args: argparse.Namespace, at: GraphAt \| None = None) -> int`, `cmd_graph_mcp(args: argparse.Namespace) -> int`, `GraphAt(repo: Path, store: Path, member: str, label: str, base_branch: str)` (frozen dataclass), `_graph_path(text: str) -> str`, `_graph_number(low: int, high: int)` → `parse(text: str) -> int`. Top-level imports: stdlib + `agentflow.cli_context` only. | `flow.py` (module level), `graph_mcp.py` (lazy), tests |
| `agentflow/flow.py` | Modify | Loses `:1245-1272` (`_graph_path`, `_graph_number`) and `:1677-2338` (`_graph_json` … `cmd_graph_mcp`); gains the `graph_cli` import; drops `import shlex` (`:17`) and `from dataclasses import dataclass` (`:23`). | unchanged |
| `agentflow/graph_mcp.py` | Modify | `:5` docstring and the five lazy imports (`:29`, `:147`, `:187`, `:322`, `:364`) and their qualifiers (`:155`, `:236`, `:290`, `:316`, `:355`, `:379`) say `graph_cli` instead of `flow`. | unchanged |
| `agentflow/tests/test_graph_mcp.py` | Modify | references and patch targets (spec §5) | — |
| `agentflow/tests/test_graph_cli.py` | Modify | references and two extra patch pairs (spec §5, D6) | — |
| `ARCHITECTURES.md`, `docs/large-files.md`, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | Modify | docs and version (Task 2) | — |

---

### Task 1: Move the graph block into `agentflow/graph_cli.py`

**Depends on:** none

This task is atomic: the tests, `flow.py`, `graph_mcp.py` and the new module break each other if split.

**Files:**
- Create: `agentflow/graph_cli.py`
- Modify: `agentflow/flow.py:17,23,29-31,1245-1272,1677-2338`
- Modify: `agentflow/graph_mcp.py:5,29,147,155,187,236,290,316,322,355,364,379`
- Test: `agentflow/tests/test_graph_mcp.py`, `agentflow/tests/test_graph_cli.py`

**Interfaces:**
- Consumes: `agentflow.cli_context._find_repo`, `_human_errors`, `_load_cfg`, `_workspace_or_error` (issue-224 C1; `cli_context.py:22,39,49,65`).
- Produces: `agentflow.graph_cli` with the 24 names of spec §1 (C1); `flow._graph_path`, `flow._graph_number`, `flow.cmd_graph`, `flow.cmd_graph_mcp` are the same objects as the `graph_cli` names (C3).

- [x] **Step 1: Retarget the tests (the failing test)**

Exactly these edits, nothing else (spec §5):

| File:line | Today | After |
|---|---|---|
| `test_graph_mcp.py:19` | `from agentflow import flow, graph_build, graph_mcp, ...` | add `graph_cli` (alphabetical: after `graph_build`); keep `flow`, which `:236,243,708,729` still use (`flow.main`, `flow.build_parser`) |
| `test_graph_mcp.py:290,291,784` | `flow._graph_number(...)` | `graph_cli._graph_number(...)` |
| `test_graph_mcp.py:426,437,448,745,754` | `monkeypatch.setattr(flow, "cmd_graph", ...)` | `monkeypatch.setattr(graph_cli, "cmd_graph", ...)` |
| `test_graph_mcp.py:649,650` | `setattr(flow, "_diagram_links" / "_impact_links", ...)` | `setattr(graph_cli, ...)` |
| `test_graph_mcp.py:951,959,963` | `flow.GraphAt` | `graph_cli.GraphAt` |
| `test_graph_cli.py:18` | `from agentflow import (...)` | add `graph_cli` |
| `test_graph_cli.py:1667,1668` | `flow._card_label` | `graph_cli._card_label` |
| `test_graph_cli.py:1677-1678` | patched pairs `(flow, "_find_repo"), (flow, "_load_cfg"), (cli_context, ...)` | add `(graph_cli, "_find_repo"), (graph_cli, "_load_cfg")` to the tuple (D6) |
| `test_graph_cli.py:1681,1702` | `flow.GraphAt(...)` | `graph_cli.GraphAt(...)` |

`test_graph_cli.py:1684,1703` (`flow.cmd_graph(...)`) stay: `flow.cmd_graph is graph_cli.cmd_graph` after Step 4.

- [x] **Step 2: Run the retargeted tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_mcp.py agentflow/tests/test_graph_cli.py --import-mode=prepend -q -x`
Expected: FAIL at collection with `ImportError: cannot import name 'graph_cli' from 'agentflow'`.

- [x] **Step 3: Create `agentflow/graph_cli.py`**

Header exactly as the spec's "Code style" block (module docstring, `from __future__ import annotations`, `argparse`, `json`, `os`, `re`, `shlex`, `sys`, `from dataclasses import dataclass`, `from pathlib import Path`, `from agentflow.cli_context import _find_repo, _human_errors, _load_cfg, _workspace_or_error`). No uv script header and no `sys.path` code: only `flow.py` is run as a script. Then copy, unedited and in this order, `flow.py:1245-1271` (`_graph_path`, `_graph_number`) and `flow.py:1677-2336` (`_graph_json` through `cmd_graph_mcp`, `@dataclass(frozen=True)` on `GraphAt` and `PROPOSAL_ID` included), with two blank lines between top-level definitions. The research grep confirmed these imports are exactly what the bodies use; ruff in Step 8 is the final word.

- [x] **Step 4: Cut the block from `flow.py` and import the four names**

Delete `flow.py:1245-1272` and `:1677-2338` (keep two blank lines between `_continue_flags` and `_since_date`, and between `build_parser` and `cmd_workspace_list`). Delete `import shlex` (`:17`) and `from dataclasses import dataclass` (`:23`). After the `cli_context` import (`:29-30`) and before `__all__` (`:31`), add:

```python
from agentflow.graph_cli import _graph_number, _graph_path, cmd_graph, cmd_graph_mcp
```

Leave the `cli_context` import and `__all__` unchanged (all nine names are still used in `flow.py`). `build_parser` is not touched.

- [x] **Step 5: Retarget `graph_mcp.py` and run the one-time move comparison**

In `graph_mcp.py`: `:29` (under `TYPE_CHECKING`), `:147`, `:187`, `:364` become `from agentflow import graph_cli`; at `:322` replace `flow` with `graph_cli` in the multi-name import (keep it alphabetical: `graph_cli, graph_impact, graph_links, graph_pin, graph_workspace, pack`). Each `flow.` qualifier at `:155`, `:236`, `:290`, `:316`, `:355`, `:379` becomes `graph_cli.`; `:379` stays a qualified call (`graph_cli.cmd_graph(checked)` / `graph_cli.cmd_graph(checked, at)`). The docstring at `:5` says `graph_cli.cmd_graph`. Nothing else changes.

Then the one-time comparison (spec "Testing strategy"; report its output in the task summary, don't commit it): write a throwaway script under `/tmp` (not in the repo) that parses `git show f15efeff:agentflow/flow.py` and the new `agentflow/graph_cli.py` with `ast`, and for each of the 24 names takes the source segment (from the first decorator's line for `GraphAt`, `ast.get_source_segment` otherwise) and checks: it appears exactly once in `graph_cli.py`, its text equals the fork commit's, and the name is no longer defined at top level in the new `flow.py`. Run it with `uv run --no-project python /tmp/<script>.py`. Expected: 24 matches, 0 differences, 0 left in `flow.py`.

- [x] **Step 6: Run the graph tests and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_mcp.py agentflow/tests/test_graph_cli.py --import-mode=prepend -q`
Expected: all pass.

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_workspace.py agentflow/tests/test_graph_impact.py agentflow/tests/test_graph_context.py agentflow/tests/test_graph_gateway.py agentflow/tests/test_graph_pin.py agentflow/tests/test_graph_flow_k9b.py agentflow/tests/test_graph_k9d.py agentflow/tests/test_graph_resolve_k9c.py agentflow/tests/test_graph_issue145.py --import-mode=prepend -q`
Expected: all pass, with no test file edited.

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py agentflow/tests/test_layout.py --import-mode=prepend -q`
Expected: all pass (`graph_cli.py` reached from `flow.py`, stdlib + `yaml` only, no new suppression marker, `flow.py --help` still runs as a script).

- [x] **Step 7: Check the import direction and leftovers (C2, C3)**

Run: `grep -n -E 'from agentflow import .*\bflow\b|agentflow\.flow' agentflow/graph_cli.py agentflow/graph_mcp.py`
Expected: no output.

Run: `grep -rn -E 'flow\.(_graph_json|GraphAt|_card_label|_graph_base_branch|_graph_behind|_target_error_lines|_graph_read|_impact_links|_diagram_links|_siblings_unless|_graph_flow|_graph_diagram|_graph_impact|_why_nodes|_graph_member|_graph_relink|_graph_build_here|_graph_all|PROPOSAL_ID|_graph_links)\b|setattr\(flow, "(cmd_graph|_graph)' agentflow`
Expected: no output.

Run: `uv run --no-project --with pyyaml python -c "import sys, agentflow.graph_cli, agentflow.graph_mcp; assert 'agentflow.flow' not in sys.modules, 'flow was imported'"`
Expected: exits 0 with no output.

Run: `git diff --exit-code -- agentflow/tests/fixtures/`
Expected: exits 0.

Run: `wc -l agentflow/flow.py agentflow/graph_cli.py`
Expected: `flow.py` near 1,695 (about 690 shorter than 2,387); `graph_cli.py` under 1,000 (≈ 710). Note both numbers for Task 2.

- [x] **Step 8: Lint**

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!` (fix any F401/F821/I001 by adjusting imports only, never a moved body).

- [x] **Step 9: Commit** (the runner commits in an agentflow run)

```bash
git add agentflow/graph_cli.py agentflow/flow.py agentflow/graph_mcp.py agentflow/tests/test_graph_mcp.py agentflow/tests/test_graph_cli.py
git commit -m "Move flow.py's graph commands into graph_cli.py"
```

---

### Task 2: Docs, changelog and version bump

**Depends on:** Task 1

**Files:**
- Modify: `ARCHITECTURES.md:265-266,403`
- Modify: `docs/large-files.md:3,7` (and the table order)
- Modify: `CHANGELOG.md:8`
- Modify: `pyproject.toml:7`, `agentflow/pack.py:27`
- Test: `agentflow/tests/test_packaging.py`

**Interfaces:**
- Consumes: Task 1's `agentflow/graph_cli.py` and the new `wc -l agentflow/flow.py` count.
- Produces: nothing code uses.

- [ ] **Step 1: `ARCHITECTURES.md` §5.1**

Under the `cli_context.py` row (`:266`), add a row `| | \`graph_cli.py\` | ... |` saying: the `agentflow graph` commands (`cmd_graph`, `cmd_graph_mcp`) and their helpers, `GraphAt` and the parser validators `_graph_path` / `_graph_number`; dispatched by `flow.py`'s parser and reused by `graph_mcp.py`; imports `cli_context`, never `flow`. In the `graph_mcp.py` row (`:403`), `flow.cmd_graph` → `graph_cli.cmd_graph` and `flow.GraphAt` → `graph_cli.GraphAt`. Leave the `flow.py` row (`:265`) as is: `graph` is still one of its commands.

- [ ] **Step 2: `docs/large-files.md`**

Set `flow.py`'s LOC to the `wc -l agentflow/flow.py` count from Task 1. Extend the line-3 note: `flow.py` recounted on 2026-12-18 at commit `<sha of Task 1's commit>`, after issue 225 moved its graph commands into `graph_cli.py`. Re-sort the table by LOC (largest first) and renumber `#`: at ≈ 1,695 `flow.py` falls below `gitops.py` (1801) and near `config_edit.py` (1699), so place it by the real count. No row for `graph_cli.py` (under 1,000).

- [ ] **Step 3: Changelog and version**

Add under `## [Unreleased]` a `### Changed` line: `` `agentflow graph` commands moved from `flow.py` into `graph_cli.py`; `graph_mcp.py` no longer imports `flow`. No change to any command, flag or output (#225). `` Then bump per CLAUDE.md "Changelog and versions": `pyproject.toml` `version` and `agentflow/pack.py` `ENGINE_VERSION` both to `3.89` (check `git show origin/main:pyproject.toml` first and go past `main` if it moved), rename `## [Unreleased]` to `## [3.89] - 2026-12-18` and add a fresh empty `## [Unreleased]` above it. Don't touch `.agentflow/config.yaml`'s `version:` or `engine:`.

- [ ] **Step 4: Verify**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_feature_map.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: all pass.

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

- [ ] **Step 5: Commit** (the runner commits in an agentflow run)

```bash
git add ARCHITECTURES.md docs/large-files.md CHANGELOG.md pyproject.toml agentflow/pack.py
git commit -m "Document graph_cli.py and bump the version to 3.89"
```

---

## Spec coverage

| Spec item | Task |
|---|---|
| §1 what moves (24 names, order) | Task 1 Steps 3–5 |
| §2 new module, top-level vs lazy imports, never imports `flow` | Task 1 Steps 3, 7 |
| §3 `flow.py` import, dropped `shlex` / `dataclass` | Task 1 Step 4 |
| §4 `graph_mcp.py` retargeted, docstring | Task 1 Step 5 |
| §5 test edits, D6 patch pairs | Task 1 Step 1 |
| §6 ARCHITECTURES, large-files, changelog, version | Task 2 |
| C1–C3 | Task 1 Steps 5–7 |
| Testing strategy: one-time comparison, fixtures unchanged | Task 1 Steps 5, 7 |
| Success criteria: lint, packaging, invariants, portability, feature map | Task 1 Steps 6, 8; Task 2 Step 4 |
