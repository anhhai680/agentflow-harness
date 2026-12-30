# Move the card log and the form-card rules out of `backlog.py`: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** the card log, the rules for adding and removing a form card, and the `Invalid` and `Refused` errors live in `agentflow/backlog_cards.py`, and nothing a user sees changes.

**Architecture:** a pure move. Task 1 moves the code and switches every caller and test in one step, because no alias of an old name is kept. Task 2 updates the docs, which need the final line count.

**Tech Stack:** Python 3.12 stdlib, pytest.

**Spec:** `docs/specs/agentflow-issue-325.md`. Read §Design 1–4 before Task 1 and §Design 5 before Task 2.

## Global Constraints

- Move code, comments and texts word for word. The only changes are the four renames: `_log` → `card_log`, `_map_nodes` → `map_nodes`, `_live_runs` → `live_runs`, `_refuse_starting_issue` → `refuse_starting_issue`.
- No message, command, flag, config key, route or event of `backlog.jsonl` changes, nor how the log is replayed.
- `backlog_cards.py` never imports `backlog`, imports `pipeline` only inside `add`, and stays under 500 lines.
- `backlog.py` imports only `Backlog`, `Invalid`, `Item` and `Refused` by name. It reaches every other moved name as `backlog_cards.<name>` and keeps no alias. Every other module and test takes the classes from `backlog_cards`.
- Moving code that §Design 1 does not name is "ask first": stop with `needs_human`.
- These files are over 1,000 lines and may not grow (`wc -l` today): `backlog.py` 1765, `dashboard.py` 1837, `tests/test_backlog.py` 2747, `tests/test_dashboard.py` 5428. The `check-loc` hook checks each edit, not only the end result, so delete before you add, and add an import to an existing line.
- Existing tests change only in the module, the name and the patch target. What they check stays the same, and no test moves.
- Add no `# noqa`, `# type: ignore` or `# pragma: no cover`. Never change `agentflow/tests/fixtures/explain/**`, `agentflow/tests/fixtures/invariants/**`, the version or `CHANGELOG.md`.
- Line numbers are from `d959e9a3`. Find each place again by name before editing.
- In an agentflow run the runner commits each task: leave the changes in the work tree.
- After a task's last edit, run its checks again.

## Review Focus

The spec allows one new test (D4), and the move adds no new input. These are the ways a move like this can go wrong without a failing test. Each has a check in Task 1.

- A caller still says `backlog.Refused` or `backlog.Backlog`: it works through the by-name import, so no test fails (Step 6, the first search).
- A moved text or check changes by accident. No test pins the words of `unremovable` or of "no such card" (Step 6, the word-for-word check).
- `backlog_cards` loads `backlog` or the pipeline when it is imported first: an import cycle, or a slow import (Step 1, the new test).
- The `load` patch in `test_dashboard.py` hits another class than the one `settle_interrupted` uses, so the test proves nothing: both must be `backlog_cards.Backlog` (Step 5, `test_prepare_settles_every_repository_that_is_live_at_start`).
- A log written before the change reads differently: `backlog.jsonl` keeps its name, its events and its replay (Step 5, `test_backlog.py`; Step 6, the word-for-word check of `Backlog.load`).

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/backlog_cards.py` (new) | Owns `backlog.jsonl` and its replay, the rules for adding and removing a form card, and the two errors | the constants, classes and functions listed in Task 1 | `backlog`, `dashboard`, `flow` (inside `cmd_backlog`), `backlog_import` |
| `agentflow/backlog.py` | The Board, the starts, the refresh and the page edits of the backlog file. Appends its own start events to the log `card_log` opens | unchanged for what stays | unchanged |
| `agentflow/tests/test_backlog_cards.py` (new) | The import rule, which no other test can show | | |

The seam is the card log. A caller adds, removes or reads cards and gets `Invalid` or `Refused`, and needs neither the Board nor the state file. The helpers `_text`, `_check_after`, `_reopen_hint`, `_new_module_fields` and `_refuse_duplicate_issue` stay private.

---

### Task 1: The new module and its callers

**Depends on:** none

**Files:**
- Create: `agentflow/backlog_cards.py`, `agentflow/tests/test_backlog_cards.py`
- Modify: `agentflow/backlog.py` (`:1-5`, `:45-75`, `:84-200`, `:210-233`, `:247-413`, `:519-523` and the callers in Step 3), `agentflow/dashboard.py` (`:165`, `:234`, `:1385-1422`), `agentflow/flow.py` (`:349`, `:364`, `:391`), `agentflow/backlog_import.py` (`:22`, `:187`, `:291`)
- Test: `agentflow/tests/test_backlog.py`, `agentflow/tests/test_dashboard.py`, `agentflow/tests/test_alert_cards.py`, `agentflow/tests/test_backlog_import.py`, `agentflow/tests/test_work_source.py`, `agentflow/tests/test_azure_boards_run.py`, `agentflow/tests/test_backlog_boards.py`, `agentflow/tests/test_backlog_cli.py`, `agentflow/tests/test_gitlab_cards.py`

**Interfaces:**
- Consumes: `synced_issues.ref_text(cfg: Config, number: str) -> str` (exists since #324).
- Produces, in `agentflow/backlog_cards.py`:
  - constants `TEXT_MAX`, `BY`, `LOG_NAME`, `INPUT_FIELDS`, `FIELDS`, `LIVE`, `NEW_MODULE_IN_FILE`
  - classes `Invalid(ValueError)`, `Refused(Exception)`, `Item` (dataclass), `Backlog`
  - `card_log(repo: Path) -> EventLog`
  - `new_task(cfg: Config) -> dict[str, list[str]]`
  - `map_nodes(cfg: Config, repo: Path) -> list[sources.ModuleNode]`
  - `live_runs(runs: list[Run]) -> list[Run]`
  - `unremovable(cfg: Config) -> str`
  - `add(cfg: Config, repo: Path, lane: str, fields: dict, after: Any = (), to_phase: str | None = None) -> Item`
  - `remove(cfg: Config, repo: Path, item_id: str) -> None`
  - `refuse_starting_issue(number: str, ref: str, book: Backlog) -> None`

- [x] **Step 1: Write the failing test** in `agentflow/tests/test_backlog_cards.py`, after the pattern of `test_synced_issues.py:46`. It is the file's only test:

```python
def test_the_module_loads_neither_the_backlog_nor_the_pipeline():
    probe = (
        "import sys, agentflow.backlog_cards; "
        "bad = [m for m in ('agentflow.backlog', 'agentflow.pipeline') if m in sys.modules]; "
        "print(bad); sys.exit(1 if bad else 0)"
    )
    root = Path(__file__).resolve().parents[2]
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=False, cwd=root)
    assert done.returncode == 0, done.stdout + done.stderr
```

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_backlog_cards.py --import-mode=prepend -q`
Expected: FAIL with `No module named 'agentflow.backlog_cards'`

- [x] **Step 2: Create `agentflow/backlog_cards.py`** with the names above and the five private helpers, in their order in `backlog.py` (`refuse_starting_issue` goes before `_refuse_duplicate_issue`, which calls it). The banners "the card log", "settings" and "validation" come along.
  - The module docstring says what §Design 1 asks: the module owns `backlog.jsonl`, the rules for adding and removing a form card, and the errors the dashboard answers with 400 and 409; it never imports `backlog`, which records the starts in the same log.
  - Top-level imports: `uuid`, `dataclass`, `Path`, `TYPE_CHECKING`, `Any`; `finished`, `intake`, `module_queue`, `sources`, `synced_issues`, `work_source`; `check_lane` from `config`; `EventLog`, `nfc` from `events`; `_one_line` from `issue_cards`; `TERMINAL`, `Run`, `list_runs`, `runs_root` from `state`; `Config` under `TYPE_CHECKING`.

- [x] **Step 3: Edit `agentflow/backlog.py`**, deletions first.
  - Delete the moved constants, classes and functions, and the "the card log" banner. Keep `STATE_NAME`, `INTERRUPTED`, the three locks, `lane_labels` (under "settings") and `_label_of_run` (under "validation").
  - Replace the line `from agentflow.events import EventLog, nfc` with `from agentflow.backlog_cards import Backlog, Invalid, Item, Refused`, placed after the `alert_cards` import, and add `backlog_cards` to an existing line of the `from agentflow import (...)` block.
  - Switch the callers that stay:

| Now | Lines |
|---|---|
| `backlog_cards.LIVE` | `:493` |
| `backlog_cards.live_runs` | `:531`, `:826`, `:883`, `:1635` |
| `backlog_cards.map_nodes` | `:671`, `:916`, `:925`, `:1708` |
| `backlog_cards.new_task` | `:888` (the key `"new_task"` below it stays) |
| `backlog_cards.refuse_starting_issue` | `:1438`, `:1599` |
| `backlog_cards.card_log` | `:1527`, `:1651`, `:1674` |
| `backlog_cards.BY` | `:1620`, `:1623`, `:1626`, `:1630`, `:1655`, `:1662`, `:1665`, `:1667`, `:1679` |

  - In the module docstring's first paragraph, say that `backlog_cards` keeps the cards added on the page, in `runs/backlog.jsonl`. The rest of the docstring stays.

- [x] **Step 4: Edit the other callers** (§Design 3), keeping the line count of `dashboard.py`.
  - `dashboard.py`: line `:165` becomes `backlog, backlog_cards,`. `TEXT_MAX` (`:234`), `add` (`:1385`), `Refused` (`:1403`, `:1412`, `:1414`, `:1417`, `:1420`), `unremovable` (`:1417`), `remove` (`:1418`) and `Invalid` (`:1422`) come from `backlog_cards`. Indent the second line of the call at `:1414` to match. `backlog.begin_start` and `backlog.parse_key` stay.
  - `flow.py`: `backlog_cards` joins the import inside `cmd_backlog` (`:349`). `:364` becomes `raise backlog_cards.Invalid(backlog.NEEDS_BACKLOG.format(...))`, and `:391` catches `backlog_cards.Refused`.
  - `backlog_import.py`: import `backlog_cards`, and use `backlog_cards.Backlog` at `:187` and `:291`. The `backlog` import stays for `backlog.NEEDS_BACKLOG`.

- [x] **Step 5: Switch the tests, then run them.** Only these names change. Add `backlog_cards` to each file's existing import line, and drop a `backlog` import that `ruff` calls unused.

| File | Names now read from `backlog_cards` |
|---|---|
| `test_backlog.py` | `add`, `remove`, `Backlog`, `Invalid`, `Refused` (also the import at `:15`), `TEXT_MAX`, `LOG_NAME`, `_log` → `card_log`, `_reopen_hint` |
| `test_dashboard.py` | `Backlog` (`:3850`, `:4232` and the `load` patch at `:4239`), `_log` → `card_log` (`:3842`, `:4257`) |
| `test_alert_cards.py` | `Backlog` (`:158`), `Invalid` (`:168`), `Refused` (the import at `:13`) |
| `test_backlog_import.py` | `LOG_NAME` (`:236`); its `backlog` import goes |
| `test_work_source.py` | `add` (`:230`) |
| `test_azure_boards_run.py` | `Refused` (`:597`, `:600`); the import is inside the test, at `:588` |
| `test_backlog_boards.py` | `Refused` (`:379`, `:390`, `:400`, `:466`) |
| `test_backlog_cli.py` | `Refused` (`:503`) |
| `test_gitlab_cards.py` | `Refused` (`:179`, `:301`) |

Leave the strings `dashboard.backlog.new_task` alone: they are config keys. Run, one command at a time:

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_backlog_cards.py agentflow/tests/test_alert_cards.py agentflow/tests/test_backlog_import.py agentflow/tests/test_backlog_cli.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_backlog.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_work_source.py agentflow/tests/test_backlog_boards.py agentflow/tests/test_gitlab_cards.py agentflow/tests/test_azure_boards_run.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py -k "backlog or board or card or issue or prepare or refused or start" --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
```

Expected: all pass.

- [x] **Step 6: Check the move**

The word-for-word check compares each moved definition with `d959e9a3`, after the four renames:

```bash
python3 -c "
import ast, re, subprocess
from pathlib import Path
old = subprocess.run(['git', 'show', 'd959e9a3:agentflow/backlog.py'], capture_output=True, text=True, check=True).stdout
for a in ('_map_nodes', '_live_runs', '_refuse_starting_issue'):
    old = re.sub(rf'\b{a}\b', a[1:], old)
old = re.sub(r'\b_log\b', 'card_log', old)
def defs(src):
    return {getattr(n, 'name', '') or n.targets[0].id: ast.get_source_segment(src, n) for n in ast.parse(src).body if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.Assign))}
was, now = defs(old), defs(Path('agentflow/backlog_cards.py').read_text(encoding='utf-8'))
left = defs(Path('agentflow/backlog.py').read_text(encoding='utf-8'))
print(len(now), [k for k in now if was.get(k) != now[k]], sorted(set(now) & set(left)))
"
```

Expected: `24 [] []` (24 definitions, none changed, none left in `backlog.py`).

The searches for a missed caller:

```bash
grep -rnwE "backlog\.(Invalid|Refused|Item|Backlog|TEXT_MAX|BY|LOG_NAME|INPUT_FIELDS|FIELDS|LIVE|NEW_MODULE_IN_FILE|_log|new_task|_map_nodes|_text|_live_runs|_check_after|unremovable|_reopen_hint|_new_module_fields|add|_refuse_duplicate_issue|remove|_refuse_starting_issue)" agentflow --include="*.py"
grep -rn "from agentflow.backlog import" agentflow --include="*.py"
```

Expected: the first prints only `dashboard.backlog.new_task`, in strings, comments and docstrings. The second prints only `views.py:526`.

```bash
uvx ruff@0.17.4 check .
wc -l agentflow/backlog.py agentflow/backlog_cards.py agentflow/dashboard.py agentflow/tests/test_backlog.py agentflow/tests/test_dashboard.py
```

Expected: `All checks passed!`; `backlog.py` about 1,445 lines (an estimate, D7), `backlog_cards.py` under 500, and the other three no longer than in Global Constraints.

- [x] **Step 7: Commit** (`Move the card log and the form-card rules into backlog_cards.py`)

**Failure modes** (each check moves unchanged, and its existing test runs in Step 5):
- Bad fields from a browser (empty, NUL bytes, over `TEXT_MAX`, wrong lane, bad phase): `test_the_form_fields_decide_what_a_lane_accepts`.
- A bad module id, or an unknown item in `after`: `test_a_new_module_needs_a_fresh_id_and_dependencies_already_in_the_map`, `test_after_must_name_an_existing_item`.
- An error reported as a success, or with the wrong status: `test_a_bad_card_is_a_400_and_a_duplicate_a_409`.
- A log that can't be read hides a repository's failed start: `test_prepare_settles_every_repository_that_is_live_at_start`.

---

### Task 2: Docs and changelog

**Depends on:** Task 1

**Files:**
- Create: `changelog.d/issue-325.md`
- Modify: `docs/large-files.md`, `ARCHITECTURES.md` (`:211`, `:351`, `:384`), `docs/feature-map.md:79`
- Test: `agentflow/tests/test_feature_map.py` (runs unchanged)

**Interfaces:**
- Consumes: the final `wc -l agentflow/backlog.py` from Task 1.
- Produces: nothing for later tasks.

- [ ] **Step 1: `docs/large-files.md`.** Put the real count in the `backlog.py` row, move the row to its place by size (between `config_edit.py` 1540 and `retro.py` 1423, if the count is between them) and renumber the `#` column. Append to the header paragraph, with the real count and the date of the change: `` `backlog.py` recounted on <date>, after issue 325 moved the card log and the form-card rules into `backlog_cards.py` (<count> lines). `` Change no other count.

- [ ] **Step 2: `ARCHITECTURES.md`.** Three edits:
  - before the `alert_cards.py` row (`:351`), add:

```markdown
| | `backlog_cards.py` | The Backlog's card log and form cards, moved out of `backlog.py`: `backlog.jsonl` and its replay, the checks for adding and removing a card, and the `Invalid` (400) and `Refused` (409) errors. |
```

  - in the **Work intake** row, name `backlog_cards.py` after `backlog.py`;
  - in the `work[...]` diagram node, add `backlog_cards.py` after `backlog.py`.

- [ ] **Step 3: `docs/feature-map.md`.** On the **Code** line of `board`, add `[backlog_cards.py](../agentflow/backlog_cards.py)` after `backlog.py`. The `issue-cards` entry does not change (D8).

- [ ] **Step 4: Create `changelog.d/issue-325.md`:**

```markdown
### Changed
- The code for the Backlog's card log and form cards moved from `backlog.py` into `backlog_cards.py`. Commands and
  messages do not change.
```

- [ ] **Step 5: Run the checks**

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
python3 .github/scripts/policy_checks.py --base origin/main --worktree --changelog
uvx ruff@0.17.4 check .
wc -l agentflow/backlog.py
git diff --stat origin/main -- agentflow/tests/fixtures CHANGELOG.md pyproject.toml agentflow/pack.py
```

Expected: the tests pass, the policy check reports no failure, `All checks passed!`, the count equals the one in `docs/large-files.md`, and the last command prints nothing.

- [ ] **Step 6: Commit** (`Document backlog_cards.py`)

**Failure modes:** none in code. A wrong link in the feature map fails `test_feature_map.py`, and a malformed changelog file fails the policy check.
