# Move the hand edits of `backlog.yml` out of `backlog.py`: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a person's edits of `backlog.yml`, from the command line and from the page, live in `agentflow/backlog_edits.py`, and nothing a user sees changes.

**Architecture:** a pure move. Task 1 moves the code and switches every caller and test in one step, because no alias of an old name is kept. Task 2 updates the docs, which need the final line count.

**Tech Stack:** Python 3.12 stdlib, pytest.

**Spec:** `docs/specs/agentflow-issue-326.md`. Read §Design 1–4 before Task 1 and §Design 5 before Task 2.

## Global Constraints

- Move code, comments, docstrings and messages word for word. The only changes are three renames: `_FILE_LOCK` → `FILE_LOCK`, `_backlog_path` → `file_path`, `_sha_arg` → `sha_arg`.
- No message, command, flag, config key or route changes. Do not merge the repeated steps of the commands and the page.
- `backlog_edits.py` never imports `backlog` and stays under 500 lines, so keep its docstring short.
- There is one lock for the file, `backlog_edits.FILE_LOCK`. `backlog.py` reads every moved name as `backlog_edits.<name>`, imports none by name and keeps no alias.
- `edit_item` calls `release_on_reopen` after it lets go of the lock.
- Moving code that §Design 1 does not name is "ask first": stop with `needs_human`.
- These files are over 1,000 lines and may not grow (`wc -l` today): `backlog.py` 1341, `dashboard.py` 1837, `tests/test_backlog.py` 2747. The `check-loc` hook checks each edit, so delete before you add, and add an import to an existing line.
- Existing tests change only in the import, the name and the patch target. No test and no fixture moves.
- Add no `# noqa`, `# type: ignore` or `# pragma: no cover`. Never change `agentflow/tests/fixtures/explain/**`, `agentflow/tests/fixtures/invariants/**`, the version or `CHANGELOG.md`.
- Line numbers are from `dc8b5403`. Find each place again by name before editing.
- In an agentflow run the runner commits each task: leave the changes in the work tree.
- After a task's last edit, run its checks again.

## Review Focus

The move adds no new input. These are the ways it can go wrong without an existing test failing. Each has a check in Task 1.

- `add_issue_item` takes a second lock, so two page edits can overwrite each other (Step 1, the lock test).
- The claim is freed while the lock is held, so one slow `origin` blocks every page edit (Step 1, the reopen test).
- The `fetch_remote_branch` patch stays on `backlog`, which still has that name, so the test passes and proves nothing (Step 6, the patch search).
- A moved check or message changes by accident (Step 6, the word-for-word check).
- `backlog_edits` loads `backlog` or the pipeline when it is imported first: an import cycle, or a slow import (Step 1, the import test).

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/backlog_edits.py` (new) | A person's edits of `backlog.yml` in the working tree, the lock that guards the page's edits, and freeing a claim by hand. It commits nothing | the names listed under Task 1's Interfaces | `backlog`, `dashboard`, `backlog_import`, `flow` (inside `_fix_pack` and `cmd_backlog`) |
| `agentflow/backlog.py` | The Board, the starts, the refresh, the hand marks, `backlog_view` and `add_issue_item` (both read the whole Board) | unchanged for what stays | unchanged |
| `agentflow/tests/test_backlog_edits.py` (new) | The import rule and the two lock rules, which no other test shows | | |

The seam is the edit of the file. A caller gives an item, fields or a direction (and, from the page, the sha-256 it read), gets the new sha-256 or the lines to print, and gets `Invalid`, `Refused`, `backlog_file.Stale` or `backlog_file.EditRefused` when it fails. It does not need to know about specs, claims or the lock. `add_issue_item` is the one caller outside the module that takes the lock, because it builds its item from the whole Board.

---

### Task 1: The new module and its callers

**Depends on:** none

**Files:**
- Create: `agentflow/backlog_edits.py`, `agentflow/tests/test_backlog_edits.py`
- Modify: `agentflow/backlog.py` (`:1-5`, `:35-74`, `:347`, `:363`, `:542-543`, `:592-1058`), `agentflow/dashboard.py` (`:165`, `:296`, `:309-318`), `agentflow/flow.py` (`:54-67`, `:349-387`), `agentflow/backlog_import.py` (`:22`, `:430`), `agentflow/config_validate_steps.py:546`
- Test: `agentflow/tests/test_backlog.py`, `agentflow/tests/test_backlog_cli.py`, `agentflow/tests/test_backlog_runs.py`, `agentflow/tests/test_azure_boards_run.py`

**Interfaces:**
- Consumes: `Invalid`, `Refused` from `agentflow.backlog_cards` (exist since #325).
- Produces, in `agentflow/backlog_edits.py`:
  - `FILE_LOCK` (a `threading.Lock`), `NEEDS_BACKLOG: str`
  - `file_path(cfg: Config, repo: Path) -> Path`
  - `sha_arg(sha: Any) -> str`
  - `set_item(cfg, repo, item_id: str, pairs: list[str]) -> list[str]`
  - `set_status(cfg, repo, item_id: str, status: str) -> list[str]`
  - `add_item(cfg, repo, item_id: str | None, *, spec=None, title=None, lane="", status="backlog", depends_on="", issue=None, notes="") -> list[str]`
  - `release_item(cfg, repo, item_id: str | None, *, work_item: str | None = None) -> list[str]`
  - `release_on_reopen(cfg, repo, item_id: str, was: str) -> list[str]`
  - `fix_done(cfg, repo, dry_run: bool) -> list[str]`
  - `add_file_item(cfg, repo, item: dict, sha: str) -> str`
  - `edit_item(cfg, repo, item_id: str, fields: dict, sha: str) -> tuple[str, list[str]]`
  - `move(cfg, repo, item_id: str, direction: Literal["up", "down"], sha: str) -> str`

- [x] **Step 1: Write the failing tests** in `agentflow/tests/test_backlog_edits.py`, three test functions.

The import rule, after the pattern of `test_backlog_cards.py:10`: `test_the_module_loads_neither_the_backlog_nor_the_pipeline`, with `agentflow.backlog_edits` as the module the probe imports.

The two lock rules share this setup. The items must be in block style, because `edit_item` and `move` refuse an item written as `{id: ...}`:

```python
YML = """version: 1
items:
  - id: a
    title: Alpha
    status: done
  - id: b
    title: Bee
    status: ready
  - id: c
    title: Cee
    status: ready
"""
ISSUE = {"number": 7, "title": "Login breaks", "labels": [{"name": "agentflow"}],
         "url": "https://github.com/example/repo/issues/7",
         "blockedBy": {"nodes": [], "totalCount": 0}, "blocking": {"nodes": [], "totalCount": 0}}


@pytest.fixture
def edits(flow_repo, gh, monkeypatch):
    """A `backlog` pack with one synced issue, and a fresh file lock: a lock kept anywhere else is another object."""
    flow_repo.configure({"work_source": {"kind": "backlog", "path": None}, "issues": {"sync_label": "agentflow"}})
    (flow_repo.root / "backlog.yml").write_text(YML, encoding="utf-8")
    monkeypatch.setenv("FAKE_GH_ISSUE_LIST", json.dumps([ISSUE]))
    assert backlog.sync_issues(flow_repo.cfg, flow_repo.root) == ""
    monkeypatch.setattr(backlog_edits, "FILE_LOCK", threading.Lock())
    return flow_repo


def sha(repo) -> str:
    return hashlib.sha256((repo.root / "backlog.yml").read_bytes()).hexdigest()


CALLS = {
    "add_file_item": lambda r: backlog_edits.add_file_item(r.cfg, r.root, {"id": "n", "title": "En"}, sha(r)),
    "add_issue_item": lambda r: backlog.add_issue_item(r.cfg, r.root, "7", sha(r)),
    "edit_item": lambda r: backlog_edits.edit_item(r.cfg, r.root, "b", {"title": "Renamed"}, sha(r)),
    "move": lambda r: backlog_edits.move(r.cfg, r.root, "c", "up", sha(r)),
}
```

`test_every_page_edit_writes_under_the_one_file_lock(edits, monkeypatch, name)`, parametrized over `CALLS`: wrap `backlog_file.append_item`, `set_fields` and `move_item` so that each appends `backlog_edits.FILE_LOCK.locked()` to `held` and then calls the real function. After `CALLS[name](edits)`:

```python
    assert held == [True]                          # one write, made while the lock is held
    assert sha(edits) != before                    # and it changed the file
    assert not backlog_edits.FILE_LOCK.locked()
```

`test_edit_item_frees_the_claim_outside_the_lock(edits, monkeypatch)`: replace `backlog_edits.release_on_reopen` with a recorder that appends `(item_id, was, backlog_edits.FILE_LOCK.locked())` to `calls` and returns `["a: freed"]`. Then:

```python
    new_sha, lines = backlog_edits.edit_item(edits.cfg, edits.root, "a", {"status": "ready"}, sha(edits))
    assert calls == [("a", "done", False)]
    assert (new_sha, lines) == (sha(edits), ["a: freed"])
```

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_backlog_edits.py --import-mode=prepend -q`
Expected: a collection error, `cannot import name 'backlog_edits' from 'agentflow'`

- [x] **Step 2: Create `agentflow/backlog_edits.py`** with these 30 definitions, in their order in `backlog.py`: `FILE_LOCK` (`:74`), `NEEDS_BACKLOG` and `SET_KEYS` (`:542-543`), then everything from `file_path` (`:592`) to `move` (`:1046`) except `add_issue_item`. Their comments come along, and so do the three banners "the backlog file from the command line", "claims: a person frees one" and "the backlog file from the page".
  - The module docstring says, in a few lines, what §Design 1 asks: a person's edits of `backlog.yml` in the working tree, from the command line and from the page, and freeing a claim by hand; nothing here commits; it never imports `backlog`, which takes `FILE_LOCK` from here.
  - Top-level imports: `re`, `threading`, `Path`, `PurePosixPath`, `TYPE_CHECKING`, `Any`, `Literal`; `backlog_file`, `claim_sync`, `claims`, `claims_boards`, `finished`, `intake`, `module_queue`, `sources`, `work_source`; `Invalid`, `Refused` from `backlog_cards`; `BacklogItem` from `backlog_file`; `check_lane` from `config`; `HostError` from `forge`; `fetch_remote_branch` from `gitops`; `TERMINAL`, `list_runs` from `state`; `Config` under `TYPE_CHECKING`.

- [x] **Step 3: Edit `agentflow/backlog.py`**, deletions first.
  - Delete the 30 definitions and the banner "claims: a person frees one". The other two banners stay: `backlog_view` is under the first and `add_issue_item` under the second. `QUEUE_RUNNING`, `_known_module`, `_reassess`, `mark_done`, `mark_not_done`, `_SPAWN_LOCK` and `_STATE_LOCK` stay too.
  - Delete the imports `re`, `PurePosixPath`, `Literal`, `check_lane` and `HostError`. `fetch_remote_branch` stays, for `refresh`.
  - Add `backlog_edits` to the `from agentflow import (...)` block.
  - In `add_issue_item`, use `backlog_edits.sha_arg`, `backlog_edits.NEEDS_BACKLOG`, `backlog_edits.file_path` and `with backlog_edits.FILE_LOCK:`.
  - The docstrings of `_item_fields` and `snapshot` name `backlog_edits.EDIT_KEYS`.
  - The module docstring's first paragraph gets one sentence: a person's edits of `backlog.yml` are in `backlog_edits`.

- [x] **Step 4: Edit the other callers** (§Design 3). `dashboard.py` keeps its 1,837 lines.
  - `dashboard.py`: line `:165` becomes `backlog, backlog_cards, backlog_edits,`. In `_file_edit`, `add_file_item`, `edit_item` and `move` come from `backlog_edits`; `backlog.add_issue_item` stays. In its docstring, "the rest is `backlog`'s to check" becomes "`backlog_edits` and `backlog` check the rest".
  - `flow.py`, `_fix_pack`: the import becomes `from agentflow import backlog_edits, pack_fix`, and `fix_done` comes from `backlog_edits`, in the docstring too.
  - `flow.py`, `cmd_backlog`: add `backlog_edits` to the import at `:349`. `set_status`, `NEEDS_BACKLOG`, `release_item`, `add_item` and `set_item` come from it. `mark_done`, `mark_not_done` and `backlog_view` stay on `backlog`.
  - `backlog_import.py`: `backlog_edits` replaces `backlog` in the import block (after `backlog_cards`), and `:430` uses `backlog_edits.NEEDS_BACKLOG`.
  - `config_validate_steps.py:546`: the comment becomes `# backlog_edits.fix_done`.

- [x] **Step 5: Switch the tests, then run them.** Add `backlog_edits` to each file's existing import line, drop a `backlog` import that `ruff` calls unused, and indent the continuation lines of a changed call to match.

| File | Names now read from `backlog_edits` |
|---|---|
| `test_backlog.py` | `add_file_item`, `edit_item`, `move` (`:2245`, `:2336-2433`) |
| `test_backlog_runs.py` | `add_file_item` (`:779`) |
| `test_backlog_cli.py` | `fix_done` (`:326`), `release_item` (`:374`, `:504`), `release_on_reopen` (`:476`, `:495`), and the target of the `fetch_remote_branch` patch (`:471`) |
| `test_azure_boards_run.py` | `release_item` (`:580-636`); the imports are inside the five tests |

Run, one command at a time:

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_backlog_edits.py agentflow/tests/test_backlog_cards.py agentflow/tests/test_backlog_cli.py agentflow/tests/test_backlog_import.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_backlog.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_backlog_runs.py agentflow/tests/test_azure_boards_run.py agentflow/tests/test_backlog_boards.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py -k "backlog or file_endpoint or add_from_a_spec or add_issue or reopening" --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
```

Expected: all pass. The filter for `test_dashboard.py` is not the spec's `-k "backlog or board"`: `board` also matches the file's own name, so that one selects all 535 tests.

- [x] **Step 6: Check the move**

The word-for-word check compares every definition with `dc8b5403`, after the three renames:

```bash
python3 -c "
import ast, re, subprocess
from pathlib import Path
old = subprocess.run(['git', 'show', 'dc8b5403:agentflow/backlog.py'], capture_output=True, text=True, check=True).stdout
for a, b in (('_FILE_LOCK', 'FILE_LOCK'), ('_backlog_path', 'file_path'), ('_sha_arg', 'sha_arg')):
    old = re.sub(rf'\b{a}\b', b, old)
def defs(src):
    return {getattr(n, 'name', '') or n.targets[0].id: ast.get_source_segment(src, n) for n in ast.parse(src).body if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.Assign))}
was, now = defs(old), defs(Path('agentflow/backlog_edits.py').read_text(encoding='utf-8'))
left = defs(Path('agentflow/backlog.py').read_text(encoding='utf-8'))
print(len(now), [k for k in now if was.get(k) != now[k]], sorted(set(now) & set(left)), sorted(set(was) - set(now) - set(left)))
print([k for k in left if was.get(k) != left[k]])
"
```

Expected: `30 [] [] []` (30 definitions, none changed, none in both files, none lost), then `['_item_fields', 'snapshot', 'add_issue_item']`, the three that §Design 2 changes.

The searches for a missed caller and for the patch:

```bash
grep -rnwE "backlog\.(_FILE_LOCK|FILE_LOCK|NEEDS_BACKLOG|SET_KEYS|EDIT_KEYS|REOPENED|_backlog_path|file_path|_comma_list|_positive|set_item|set_status|_status_of|_by|_local_runs|_boards_number|_release_work_item|release_item|release_on_reopen|_spec_file|_spec_id|_spec_title|add_item|_refuse_live|fix_done|_sha_arg|sha_arg|_edit_value|_edit_fields|_refuse_closing_live|add_file_item|edit_item|move)" agentflow --include="*.py"
grep -rn '"fetch_remote_branch"' agentflow/tests/test_backlog_cli.py
```

Expected: the first prints nothing. The second prints one line, `monkeypatch.setattr(backlog_edits, "fetch_remote_branch", ...)`.

```bash
uvx ruff@0.17.4 check .
wc -l agentflow/backlog.py agentflow/backlog_edits.py agentflow/dashboard.py agentflow/tests/test_backlog.py
```

Expected: `All checks passed!`; `backlog.py` about 920 lines (an estimate, D7), `backlog_edits.py` under 500, and the other two no longer than in Global Constraints.

- [x] **Step 7: Commit** (`Move the hand edits of backlog.yml into backlog_edits.py`)

**Security checks** (the page's input and the `--spec` path are untrusted; the checks move unchanged, and Step 6 shows it): the keys, types, lane, spec path and sha-256 of a page edit are still checked before the file is touched, and a `--spec` path still may not leave the repository or pass through a symlink.

**Failure modes** (all but the last two have an existing test, which runs in Step 5):
- Malformed or out-of-range values from the page: `test_an_edit_with_a_bad_key_or_value_is_invalid`, `test_a_move_direction_is_up_or_down`, `test_the_file_endpoint_answers_409_on_a_stale_sha_and_400_on_a_bad_key`.
- Malformed `key=value` pairs on the command line: `test_set_refuses_a_bad_pair_and_writes_nothing`.
- An unusual spec path (absolute, `..`, a symlink, a missing file): `test_add_spec_refuses_an_absolute_path_dotdot_symlink_or_missing_file`.
- The file changed since the page read it: `test_a_stale_sha_is_refused_by_each_page_edit`.
- `origin` can't be reached while a claim is freed, and the failure must be reported: `test_reopen_with_origin_down_still_edits_the_file`, `test_release_work_item_failure_is_refused_with_the_kind`.
- `done` is recorded on an item with a live run: `test_set_and_add_refuse_to_close_an_item_with_a_live_run`, `test_done_or_dropped_is_refused_on_an_item_with_a_live_run`.
- Two page edits write at once: `test_every_page_edit_writes_under_the_one_file_lock` (new).
- A slow `origin` blocks every page edit: `test_edit_item_frees_the_claim_outside_the_lock` (new).

---

### Task 2: Docs and changelog

**Depends on:** Task 1

**Files:**
- Create: `changelog.d/issue-326.md`
- Modify: `docs/large-files.md`, `ARCHITECTURES.md` (`:211`, `:351`, `:387`), `docs/feature-map.md` (`:79`, `:105`, `:112`)
- Test: `agentflow/tests/test_feature_map.py` (runs unchanged)

**Interfaces:**
- Consumes: the final `wc -l agentflow/backlog.py` from Task 1.
- Produces: nothing for later tasks.

- [x] **Step 1: `docs/large-files.md`.** Delete the `backlog.py` row (12) and renumber the rows below it from 12. Append to the header paragraph, with the real count and the date of the change: `` `backlog.py` recounted again on <date>, after issue 326 moved the hand edits of `backlog.yml` into `backlog_edits.py` (`backlog.py` <count> lines, under 1,000, so it has no row). `` Change no other count. If the count is still over 1,000, keep the row in its place by size with that count, and leave out the words after it.

- [x] **Step 2: `ARCHITECTURES.md`.** Three edits:
  - after the `backlog_cards.py` row (`:351`), add:

```markdown
| | `backlog_edits.py` | A person's edits of `backlog.yml`, moved out of `backlog.py`: the `agentflow backlog` commands `add`, `set`, `done`, `undone` and `release`, the page's add, edit and move behind one file lock, and `validate --fix`'s done items. It commits nothing. |
```

  - in the **Work intake** row, name `backlog_edits.py` after `backlog_cards.py`;
  - in the `work[...]` diagram node, add `backlog_edits.py` after `backlog_cards.py`.

- [x] **Step 3: `docs/feature-map.md`.** Add `[backlog_edits.py](../agentflow/backlog_edits.py)` to three **Code** lines: `board` (after `backlog_cards.py`), `backlog` (after `backlog_file.py`) and `backlog-marks` (after `finished.py`).

- [x] **Step 4: Create `changelog.d/issue-326.md`:**

```markdown
### Changed
- The code for hand edits of `backlog.yml` moved from `backlog.py` into `backlog_edits.py`. Commands and messages do
  not change.
```

- [x] **Step 5: Run the checks**

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
python3 .github/scripts/policy_checks.py --base origin/main --worktree --changelog
uvx ruff@0.17.4 check .
wc -l agentflow/backlog.py
git diff --stat origin/main -- agentflow/tests/fixtures CHANGELOG.md pyproject.toml agentflow/pack.py
```

Expected: the tests pass, the policy check reports no failure, `All checks passed!`, the count equals the one in `docs/large-files.md`, and the last command prints nothing.

- [x] **Step 6: Commit** (`Document backlog_edits.py`)

**Failure modes:** none in code. A wrong link in the feature map fails `test_feature_map.py`, and a malformed changelog file fails the policy check.
