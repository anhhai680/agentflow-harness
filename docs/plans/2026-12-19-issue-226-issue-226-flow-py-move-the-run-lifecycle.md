# Issue 226: move flow.py's run lifecycle commands into `run_cli.py`: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the 21 run lifecycle definitions (`run`, `answer`, `approve`, `reject`, `resume`, `retry`, their shared tail `_continue` and their helpers) out of `agentflow/flow.py` into a new `agentflow/run_cli.py`, unedited, so `flow.py` shrinks by about 390 lines.

**Architecture:** A pure move. `run_cli.py` takes the definitions in the spec's §1 order and imports four `cli_context` names at the top; every other `agentflow` import stays lazy inside the bodies. `flow.py` keeps `build_parser`, `main` and the other commands, and imports back the ten names its remaining code uses. Tests change only references and monkeypatch targets.

**Tech Stack:** Python 3.12 stdlib + `pyyaml`; pytest via `uv`; ruff 0.17.4.

**Spec:** `docs/specs/agentflow-issue-226.md` (decisions D1–D5, contracts C1–C3). Line numbers below are the ones at the fork commit `1dc9fb8e`; they equal the spec's `867fbc0c` numbers, since the branch's later commits touch only docs and `backlog.yml`.

## Global Constraints

- A pure move: each moved definition keeps its name (leading underscore included), signature, body, docstring and comments, byte for byte, in the spec's §1 order (Boundaries "Always", "Never: rename").
- `run_cli.py` never imports `agentflow.flow`, at the top or in a function (C2).
- `run_cli.py`'s top-level imports are exactly the spec's "Code style" block: `argparse`, `json`, `os`, `shutil`, `signal`, `sys` and `from agentflow.cli_context import _by, _find_repo, _human_errors, _load_cfg`. Every other `agentflow` import stays lazy, inside the function that uses it (spec §2).
- `flow.py` imports exactly `from agentflow.run_cli import (PARAM_FLAGS, _parse_models, _preflight, _run_cfg, cmd_answer, cmd_approve, cmd_reject, cmd_resume, cmd_retry, cmd_run)`, at module level after the `graph_cli` import and before `__all__`, with no `__all__` entry, and re-exports nothing else (D2, C3).
- `build_parser`, `_continue_flags`, `_print_usage_wait`, `_print_retro_due`, `cmd_queue`, `cmd_retro`, `cmd_next`, `cmd_explain`, `cmd_attach` and the control commands stay in `flow.py` unchanged. `cmd_run`'s hand-written tail is **not** merged into `_continue` (out of scope).
- Tests change only an import, a reference or a monkeypatch target; no assertion, fixture or expected output changes. `agentflow/tests/fixtures/` (the `explain/*.txt` goldens included) doesn't change.
- `test_next_queue.py:563,573,894,985` keep `"agentflow.flow._preflight"` (D5).
- No new `# noqa`, `# type: ignore` or `# pragma: no cover`; no third-party import; no project string.
- Completed plans, approved specs and proposals are records: never edit `flow.*` names in them (D4).
- Version: next minor, `3.89` → `3.90` (or past whatever `main` holds when Task 2 runs), in `pyproject.toml` and `agentflow/pack.py` `ENGINE_VERSION`. No `pack_fix.py` `Retired` entry (no prompt changes); no feature-map, playbook §14 or `config_edit.py` change (spec Assumption 2).
- Every Python file stays under 1,000 lines (`run_cli.py` ≈ 420, `flow.py` ≈ 1,300).
- `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Review Focus

1. **A patch that silently stops reaching the code and the test still passes:** `test_hitl.py:864` expects `resume` to exit 1; if its `flow._preflight` patch no longer reaches `_continue`, a machine without the agent CLI on `PATH` makes `_preflight` refuse with exit 1, so the test passes for the wrong reason. Task 1 Step 1 retargets all six sites to `run_cli`, and Step 7's leftover grep proves none points at a moved caller through `flow`.
2. **`flow.py` run as a script** (`bin/agentflow`): the `run_cli` import must sit after the `sys.path` insert (beside the `cli_context` and `graph_cli` imports, before `__all__`), or the CLI fails to start. Pinned by `test_portability.py` and `test_layout.py` (Task 1 Step 6).
3. **An import cycle or `run_cli` loading `flow`** (C2): `import agentflow.run_cli` must not put `agentflow.flow` in `sys.modules`. Pinned by the grep and the `sys.modules` check in Task 1 Step 7.
4. **`queue` and `retro` keep their own preflight seam:** they look up `flow._preflight`, the imported-back object, so the four `test_next_queue.py` `"agentflow.flow._preflight"` patches must stay (D5); retargeting them would make the queue tests reach the real `which` lookup. Task 1 Step 1 lists them as unchanged, and Step 6 runs `test_next_queue.py`.
5. **Unused or missing imports after the move:** `flow.py` must drop `import shutil` (`:17`) and `import signal` (`:18`) and keep `json`, `os`, `re`, `subprocess`, `sys`, `traceback` and all nine `cli_context` names (each is still used outside the moved code); `run_cli.py` must import exactly what its bodies use (the research grep found no `Path`, `re`, `subprocess` or `traceback` in them). Pinned by ruff (Task 1 Step 8).

## File Structure

| File | Change | Responsibility / interface | Imported by |
|---|---|---|---|
| `agentflow/run_cli.py` | **Create** | The commands that start a run or continue one after a human acts, with their shared tail: the 21 names of spec §1 (C1), notably `cmd_run`, `cmd_answer`, `cmd_approve`, `cmd_reject`, `cmd_resume`, `cmd_retry` (each `(args: argparse.Namespace) -> int`), `_continue(run, args: argparse.Namespace, cfg=None, recorded: bool = True) -> int`, `_preflight(cfg) -> str \| None`, `_run_cfg(run, args: argparse.Namespace)`, `_parse_models(pairs: list[str], phases: dict) -> dict[str, str]`, `PARAM_FLAGS` (the ten-name tuple). Top-level imports: stdlib + `agentflow.cli_context` only. | `flow.py` (module level), tests |
| `agentflow/flow.py` | Modify | Loses `:195-220` (`_print_usage_note`), `:376-731` (`_parse_sets` … `_parse_models`, the `# ---- running` comment included) and `:1124-1137` (`cmd_retry`); gains the `run_cli` import; drops `import shutil` and `import signal`. | unchanged (tests only) |
| `agentflow/tests/test_hitl.py`, `test_pr_sync.py`, `test_vuln.py` | Modify | monkeypatch targets (spec §4) | — |
| `agentflow/tests/test_control_cmds.py`, `test_next_queue.py`, `test_pipeline.py` | Modify | references (spec §4) | — |
| `ARCHITECTURES.md`, `docs/large-files.md`, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | Modify | docs and version (Task 2) | — |

No security overlay path is touched (spec Assumption 1): the lazy `config_trust` and `safeio` imports move unedited, so no trust decision changes, and the one-time comparison (Task 1 Step 5) is the check that they did.

---

### Task 1: Move the run lifecycle block into `agentflow/run_cli.py`

**Depends on:** none

This task is atomic: the retargeted tests, `flow.py` and the new module break each other if split.

**Files:**
- Create: `agentflow/run_cli.py`
- Modify: `agentflow/flow.py:17-18,29-30,195-220,376-731,1124-1137`
- Test: `agentflow/tests/test_hitl.py:861,864`, `test_pr_sync.py:756,766`, `test_vuln.py:10,332`, `test_control_cmds.py:630,635`, `test_next_queue.py:1784,1790,1794`, `test_pipeline.py:113,119`

**Interfaces:**
- Consumes: `agentflow.cli_context._find_repo() -> Path`, `_load_cfg(args)`, `_by(args) -> str`, `_human_errors()` (issue-224 C1; `cli_context.py:22,39,45,49`).
- Produces: `agentflow.run_cli` with the 21 names of spec §1 (C1); `flow.PARAM_FLAGS`, `flow._parse_models`, `flow._preflight`, `flow._run_cfg` and the six `flow.cmd_*` are the same objects as the `run_cli` names, and the other eleven moved names are no longer attributes of `flow` (C3).

- [ ] **Step 1: Retarget the tests (the failing test)**

Exactly these edits, nothing else (spec §4). In each local import below, `flow` has no other use in that function, so it is replaced, not kept:

| File:line | Today | After |
|---|---|---|
| `test_hitl.py:861` | `from agentflow import flow` | `from agentflow import run_cli` |
| `test_hitl.py:864` | `monkeypatch.setattr(flow, "_preflight", ...)` | `monkeypatch.setattr(run_cli, "_preflight", ...)` |
| `test_pr_sync.py:756` | `from agentflow import flow` | `from agentflow import run_cli` |
| `test_pr_sync.py:766` | `monkeypatch.setattr(flow, "_preflight", ...)` | `monkeypatch.setattr(run_cli, "_preflight", ...)` |
| `test_vuln.py:10` | `from agentflow import flow, intake, pack, vuln` | `from agentflow import flow, intake, pack, run_cli, vuln` (`flow` stays: `:333,340` call `flow.main`) |
| `test_vuln.py:332` | `monkeypatch.setattr(flow, "_survive_hangup", ...)` | `monkeypatch.setattr(run_cli, "_survive_hangup", ...)` |
| `test_control_cmds.py:630` | `from agentflow import flow, platform_compat` | `from agentflow import platform_compat, run_cli` |
| `test_control_cmds.py:635` | `flow._survive_hangup(...)` | `run_cli._survive_hangup(...)` |
| `test_next_queue.py:1784` | `from agentflow import flow` | `from agentflow import run_cli` |
| `test_next_queue.py:1790,1794` | `flow._print_usage_note(qrepo.cfg)` | `run_cli._print_usage_note(qrepo.cfg)` |
| `test_pipeline.py:113` | `from agentflow import flow` | `from agentflow import run_cli` |
| `test_pipeline.py:119` | `flow._run_cfg(...)` | `run_cli._run_cfg(...)` (D2) |

Unchanged on purpose: `test_next_queue.py:563,573,894,985` (`"agentflow.flow._preflight"`, they drive only `queue`, D5), `test_ask_cli.py:215` (`flow._load_cfg`, drives `ask`) and `test_guards.py:364` (`flow._find_repo`, drives `validate`). Tests that drive commands through `main([...])` don't change.

- [ ] **Step 2: Run the retargeted tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_hitl.py agentflow/tests/test_pr_sync.py agentflow/tests/test_vuln.py agentflow/tests/test_control_cmds.py agentflow/tests/test_next_queue.py agentflow/tests/test_pipeline.py --import-mode=prepend -q -x`
Expected: FAIL with `ImportError: cannot import name 'run_cli' from 'agentflow'` (at collection for `test_vuln.py`, inside the test for the others).

- [ ] **Step 3: Create `agentflow/run_cli.py`**

Header exactly as the spec's "Code style" block (module docstring, `from __future__ import annotations`, `argparse`, `json`, `os`, `shutil`, `signal`, `sys`, `from agentflow.cli_context import _by, _find_repo, _human_errors, _load_cfg`). No uv script header and no `sys.path` code: only `flow.py` is run as a script. Then copy, unedited and in this order, with two blank lines between top-level definitions:
1. `flow.py:195-218` (`_print_usage_note`);
2. `flow.py:376-729` (`_parse_sets` through `_parse_models`, with the `# ---- running` comment at `:525` before `PARAM_FLAGS`, and its blank lines as they are);
3. `flow.py:1124-1135` (`cmd_retry`).

The research grep confirmed these top-level imports are exactly what the bodies use; ruff in Step 8 is the final word.

- [ ] **Step 4: Cut the block from `flow.py` and import the ten names**

Delete `flow.py:195-220`, `:376-731` and `:1124-1137`, leaving two blank lines between `_print_usage_wait` and `_money`, between `cmd_inbox` and `_VERDICT_MARK`, and between `cmd_archive` and `cmd_attach`. Delete `import shutil` (`:17`) and `import signal` (`:18`). After the `graph_cli` import (`:29`) and before `__all__` (`:30`), add:

```python
from agentflow.run_cli import (PARAM_FLAGS, _parse_models, _preflight, _run_cfg, cmd_answer, cmd_approve, cmd_reject,
                               cmd_resume, cmd_retry, cmd_run)
```

Leave the `cli_context` import and `__all__` unchanged (all nine `cli_context` names are still used in `flow.py`). `build_parser` is not touched.

- [ ] **Step 5: Run the one-time move comparison**

Spec "Testing strategy"; report its output in the task summary, don't commit it. Write a throwaway script under `/tmp` (not in the repo) that parses `git show 1dc9fb8e:agentflow/flow.py` and the new `agentflow/run_cli.py` with `ast`, and for each of the 21 names takes the source segment (`ast.get_source_segment` of the `FunctionDef`, or of the `Assign` for `PARAM_FLAGS`) and checks: it appears exactly once at top level in `run_cli.py`, its text equals the fork commit's, and the name is no longer defined at top level in the new `flow.py` (an imported-back name is an `ImportFrom`, not a definition). Run it with `uv run --no-project python /tmp/<script>.py`.
Expected: 21 matches, 0 differences, 0 left defined in `flow.py`.

- [ ] **Step 6: Run the tests and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_hitl.py agentflow/tests/test_pr_sync.py agentflow/tests/test_vuln.py agentflow/tests/test_control_cmds.py agentflow/tests/test_next_queue.py agentflow/tests/test_pipeline.py --import-mode=prepend -q`
Expected: all pass.

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_new_module.py agentflow/tests/test_refine.py agentflow/tests/test_design_lane.py agentflow/tests/test_control.py agentflow/tests/test_governor_flow.py --import-mode=prepend -q`
Expected: all pass, with no test file edited.

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py agentflow/tests/test_layout.py agentflow/tests/test_explain_golden.py --import-mode=prepend -q`
Expected: all pass (`run_cli.py` reached from `flow.py`, stdlib + `yaml` only, no new suppression marker, `flow.py` still runs as a script, `explain` output byte-identical).

- [ ] **Step 7: Check the import direction and leftovers (C2, C3)**

Run: `grep -n -E 'from agentflow import .*\bflow\b|agentflow\.flow' agentflow/run_cli.py`
Expected: no output.

Run: `grep -rn -E 'flow\.(_print_usage_note|_parse_sets|_ask_interactively|_after_answer|_approval_offer|_report|_spawn_resume|_survive_hangup|_continue|_note_changed_layers|_parse_new_module)\b|setattr\(flow, "(_preflight|_run_cfg|_survive_hangup|_continue|_report|_spawn_resume)"' agentflow`
Expected: no output.

Run: `uv run --no-project --with pyyaml python -c "import sys, agentflow.run_cli; assert 'agentflow.flow' not in sys.modules, 'flow was imported'"`
Expected: exits 0 with no output.

Run: `git diff --exit-code -- agentflow/tests/fixtures/`
Expected: exits 0.

Run: `wc -l agentflow/flow.py agentflow/run_cli.py`
Expected: `flow.py` about 390 lines shorter than 1,695 (≈ 1,300); `run_cli.py` under 1,000 (≈ 420). Note both numbers for Task 2.

- [ ] **Step 8: Lint**

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!` (fix any F401/F821/I001 by adjusting imports only, never a moved body).

- [ ] **Step 9: Commit** (the runner commits in an agentflow run)

```bash
git add agentflow/run_cli.py agentflow/flow.py agentflow/tests/test_hitl.py agentflow/tests/test_pr_sync.py agentflow/tests/test_vuln.py agentflow/tests/test_control_cmds.py agentflow/tests/test_next_queue.py agentflow/tests/test_pipeline.py
git commit -m "Move flow.py's run lifecycle commands into run_cli.py"
```

---

### Task 2: Docs, changelog and version bump

**Depends on:** Task 1

**Files:**
- Modify: `ARCHITECTURES.md:267` (new row under it), `ARCHITECTURES.md:477` (§6.2's first paragraph)
- Modify: `docs/large-files.md:3,15` (and the table order)
- Modify: `CHANGELOG.md:8`
- Modify: `pyproject.toml:7`, `agentflow/pack.py:27`
- Test: `agentflow/tests/test_packaging.py`

**Interfaces:**
- Consumes: Task 1's `agentflow/run_cli.py` and the new `wc -l agentflow/flow.py` count.
- Produces: nothing code uses.

- [ ] **Step 1: `ARCHITECTURES.md` §5.1 and §6.2**

Under the `graph_cli.py` row (`:267`), add a row `| | \`run_cli.py\` | ... |` saying: the run lifecycle commands (`cmd_run`, `cmd_answer`, `cmd_approve`, `cmd_reject`, `cmd_resume`, `cmd_retry`) and their shared tail `_continue` (`_run_cfg`, `_preflight`, `_report`, `_spawn_resume`, `_survive_hangup`); dispatched by `flow.py`'s parser, with `_preflight` and `_run_cfg` reused by `queue`, `retro` and `attach`; imports `cli_context`, never `flow`. Leave the `flow.py` row as is.

In §6.2 "The phase loop", insert one sentence before the paragraph at `:477` ("Host switches bracket the loop. …"), as its own paragraph: `run_cli`'s `cmd_run` starts a run with `pipeline.start` and `advance`, and every command that continues one after a human acts (`answer`, `approve`, `reject`, `resume`, `retry`) goes through `run_cli._continue`, which ends in `advance` (or, for a `pr_sync` record, `pr_sync_run.resume_record`).

- [ ] **Step 2: `docs/large-files.md`**

Set `flow.py`'s LOC to Task 1's `wc -l agentflow/flow.py` count. Extend the line-3 note: `flow.py` recounted on 2026-12-19 at commit `<sha of Task 1's commit>`, after issue 226 moved its run lifecycle commands into `run_cli.py`. Re-sort the table by LOC (largest first) and renumber `#`: at ≈ 1,300 `flow.py` falls from row 9 to near `module_queue.py` (1311) and `agents.py` (1273), so place it by the real count. No row for `run_cli.py` (under 1,000).

- [ ] **Step 3: Changelog and version**

Add under `## [Unreleased]` a `### Changed` line: `` The run lifecycle commands (`run`, `answer`, `approve`, `reject`, `resume`, `retry`) and their shared tail moved from `flow.py` into `run_cli.py`. No change to any command, flag, output or event (#226). `` Then bump per CLAUDE.md "Changelog and versions": `pyproject.toml` `version` and `agentflow/pack.py` `ENGINE_VERSION` both to `3.90` (check `git show origin/main:pyproject.toml` first and go past `main` if it moved), rename `## [Unreleased]` to `## [3.90] - 2026-12-19` and add a fresh empty `## [Unreleased]` above it. Don't touch `.agentflow/config.yaml`'s `version:` or `engine:`.

- [ ] **Step 4: Verify**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_feature_map.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: all pass.

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

- [ ] **Step 5: Commit** (the runner commits in an agentflow run)

```bash
git add ARCHITECTURES.md docs/large-files.md CHANGELOG.md pyproject.toml agentflow/pack.py
git commit -m "Document run_cli.py and bump the version to 3.90"
```

---

## Spec coverage

| Spec item | Task |
|---|---|
| §1 what moves (21 names, order, section comment) | Task 1 Steps 3–5 |
| §2 new module, top-level vs lazy imports, never imports `flow` | Task 1 Steps 3, 7 |
| §3 `flow.py` import of ten names, dropped `shutil` / `signal` | Task 1 Step 4, 8 |
| §4 test edits, D5 unchanged sites | Task 1 Step 1 |
| §5 ARCHITECTURES §5.1 / §6.2, large-files, changelog, version | Task 2 |
| C1–C3 | Task 1 Steps 5–7 |
| Testing strategy: one-time comparison, fixtures unchanged, portability, invariants | Task 1 Steps 5–7 |
| Success criteria: lint, packaging, invariants, portability, feature map, line counts | Task 1 Steps 6–8; Task 2 Step 4 |
