# Move the synced issues out of `backlog.py`: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** the code that reads, checks and words the Backlog's synced issues lives in `agentflow/synced_issues.py`, and nothing a user sees changes.

**Architecture:** a move in two steps. Task 1 moves the code that only looks at `cfg` and the saved state. Task 2 moves the code that asks a host, which gets the saved state as an argument and returns what to save. `backlog.py` stays the only reader and writer of `backlog_state.json`. Task 3 updates the docs.

**Tech Stack:** Python 3.12 stdlib, pytest.

**Spec:** `docs/specs/agentflow-issue-324.md`. Read §Design 1 and 2 before Tasks 1 and 2, §Design 4 for the tests, §Design 5 before Task 3.

## Global Constraints

- Move code, comments and texts word for word. The only changes are the renames, the `state` argument and the returned changes of §Design 1, plus docstrings that name a renamed function.
- No message, command, flag, config key or key of `backlog_state.json` changes.
- `synced_issues.py` never imports `backlog`, writes no file, imports `tracker_azure` only inside `_sync_boards` and `_taken_now_boards`, and stays under 500 lines.
- Callers use `synced_issues.<name>`. `backlog.py` keeps no alias of a moved name. Its existing `X as X` aliases of `issue_cards` stay.
- Moving code that §Design 1 does not name is "ask first": stop with `needs_human`.
- These files are over 1,000 lines and may not grow (`wc -l` today): `backlog.py` 2020, `dashboard.py` 1837, `module_queue.py` 1310, `tests/test_backlog.py` 2747, `tests/test_config.py` 5111. Add an import to an existing line.
- Existing tests change only in the module, the name, the patch target and the `state` argument. What they check stays the same.
- Add no `# noqa`, `# type: ignore` or `# pragma: no cover`. Never change `agentflow/tests/fixtures/explain/**`, `agentflow/tests/fixtures/invariants/**`, the version or `CHANGELOG.md`.
- Line numbers below are from `80f14be4`. Find each place again by name before editing, because #327 may merge first.
- In an agentflow run the runner commits each task: leave the changes in the work tree.
- After a task's last edit, run its test commands again, then `uvx ruff@0.17.4 check .` (expected: `All checks passed!`).

## Review Focus

No existing test covers these. Each has a test in the task named.

- The user turns the sync off after cards were cached: the cached cards and the note are cleared once, and later refreshes save nothing (Task 2, `test_a_sync_that_is_off_clears_the_cache_once`).
- `taken_now` ignores the state it is given or reads the file itself: a blocker in this repository would be named as one of another repository (Task 2, `test_the_start_check_uses_the_state_it_is_given`).
- A failed Azure Boards sync returns more than the note, or a reply's text: the last cards would be lost, or untrusted text shown (Task 2, `test_a_failed_sync_returns_the_note_alone`, case `boards`).
- `synced_issues` is imported before `backlog`: it loads, with no import cycle and no Azure client (Task 1, `test_the_module_loads_neither_the_backlog_nor_an_azure_client`).

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/synced_issues.py` (new) | The synced issues of GitHub, GitLab and Azure Boards: reading them, checking the cached ones, the check at the moment of starting, each host's wording | the constants and functions of §Design 1, listed in Tasks 1 and 2 | `backlog`, `dashboard` |
| `agentflow/backlog.py` | The Backlog's cards, rules and starts. Owns `backlog_state.json` | unchanged: `sync_issues(cfg, repo) -> str`, `refresh`, `snapshot`, `run_start` | unchanged |
| `agentflow/tests/test_synced_issues.py` (new) | What the other tests can't show: the module writes nothing, loads alone and uses the state it is given | | |

The seam is the saved state: a dict goes in, the keys to save come out. The module has no lock and no path to the state file, so its tests need neither.

---

### Task 1: The wording, the cached issues and the taken card

**Depends on:** none

**Files:**
- Create: `agentflow/synced_issues.py`, `agentflow/tests/test_synced_issues.py`
- Modify: `agentflow/backlog.py` (constants `:80-92`; functions `:465-514`, `:586-612`, `:888-906`; their callers; module docstring `:16-23`), `agentflow/dashboard.py` (`:183`, `:833`, `:1412`), `agentflow/module_queue.py:152`, `agentflow/gitlab_issues.py:91`
- Test: `agentflow/tests/test_backlog.py`, `agentflow/tests/test_backlog_boards.py`, `agentflow/tests/test_gitlab_cards.py`, `agentflow/tests/test_issue_cards.py`, `agentflow/tests/test_config.py`

**Interfaces:**
- Consumes: nothing.
- Produces, in `agentflow/synced_issues.py`:
  - constants `ISSUE_MODULE`, `ISSUE_RESPONSIBILITY`, `ALL_ISSUES`, `TAKEN`, `TAKEN_GITLAB`, `ISSUE_RESPONSIBILITY_GITLAB`, `TAKEN_BOARDS`, `ISSUE_RESPONSIBILITY_BOARDS`, `BOARDS`, `ISSUE_MODULE_BOARDS`, `BOARDS_SYNC_OFF`
  - `boards(cfg: Any) -> bool`, `sync_on(cfg: Config) -> bool`, `issues_note(cfg: Config, state: dict) -> str`
  - `ref(number: str, pic: dict) -> str`, `module_of(number: str, pic: dict) -> str`
  - `ref_text(cfg: Config, number: str) -> str`, `issue_module(cfg: Config, number: str) -> str`, `leaves_text(cfg: Config, number: str) -> str`
  - `synced(cfg: Config, state: dict, host: IssueHost = GITHUB_HOST) -> list[dict]`
  - `taken_card(cfg: Config, entry: dict | None, now: datetime) -> tuple[str, dict]`

- [ ] **Step 1: Write the failing test** in `agentflow/tests/test_synced_issues.py`, after the pattern of `test_backlog_boards.py:259` (that test stays):

```python
def test_the_module_loads_neither_the_backlog_nor_an_azure_client():
    probe = (
        "import sys, agentflow.synced_issues; "
        "bad = [m for m in ('agentflow.backlog', 'agentflow.tracker_azure', 'agentflow.ado_http', 'agentflow.ado_auth') "
        "if m in sys.modules]; "
        "print(bad); sys.exit(1 if bad else 0)"
    )
    root = Path(__file__).resolve().parents[2]
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=False, cwd=root)
    assert done.returncode == 0, done.stdout + done.stderr
```

- [ ] **Step 2: Point the existing tests at the new module.** Add `synced_issues` to an existing `from agentflow import ...` line in each file.

| File | Names that become `synced_issues.<name>` |
|---|---|
| `test_backlog.py` | `_synced` → `synced`, `TAKEN` |
| `test_backlog_boards.py` | `_synced` → `synced`, `sync_on` (also inside the lambda at `:294`), `ref_text`, `issue_module`, `leaves_text`, `BOARDS`, `TAKEN_BOARDS`, `BOARDS_SYNC_OFF` |
| `test_gitlab_cards.py` | `_synced` → `synced`, `leaves_text`, `TAKEN_GITLAB` |
| `test_issue_cards.py` | `_synced` → `synced` (`:177`) |
| `test_config.py` | `sync_on` (`:4708`); the local import at `:4704` becomes `from agentflow import synced_issues` |

`_taken_now`, `ISSUES_MAX`, `_parse_issues` and the `datetime` patch change in Task 2. `backlog._synced_alerts` never changes.

- [ ] **Step 3: Run the new test and see it fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_synced_issues.py --import-mode=prepend -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'agentflow.synced_issues'`

- [ ] **Step 4: Create `agentflow/synced_issues.py`** with the names under Produces, cut from `backlog.py` with their comments.
  - The module docstring says what the module does and, as `alert_cards.py`'s does, that `backlog` owns `backlog_state.json`, that nothing here writes, and that this module never imports `backlog`.
  - In `synced`, rename the local `boards` to `on_boards`. Without that, `boards(cfg)` raises `UnboundLocalError`.
  - Docstrings name the new names (`ref`, `module_of`). `sync_on`'s says that the Azure switch is `refreshed`'s check.
  - Imports are at the top and only what this code uses.

- [ ] **Step 5: Update `backlog.py`.** Delete what moved and import `synced_issues` in the `from agentflow import (...)` block. Reach every moved name through the module, in the code that stays and in the code that Task 2 moves (`_synced_words`, `_sync_boards`, `sync_issues`, `_taken_now`, `_taken_now_boards`).
  - `_picture` keeps its choice of the `taken` and `responsibility` texts (D2).
  - The docstrings of the module, `_module_issue` and `add_issue_item` name `synced_issues` where they name moved code.
  - Remove the imports `ruff` reports as unused.

- [ ] **Step 6: Update the other engine files.**
  - `dashboard.py`: the import line becomes `synced_issues, untrusted, worktree_cleanup_run,`. `:833` calls `synced_issues.sync_on(cfg)`, and `:1412` raises `backlog.Refused(synced_issues.leaves_text(ctx.cfg, name))`. `:834` still calls `backlog.sync_issues`.
  - `module_queue.py:152`, comment only: `synced_issues.ISSUE_MODULE_BOARDS`.
  - `gitlab_issues.py:91`, docstring only: `issue_cards._fold`.

- [ ] **Step 7: Run the tests**

Run each; expected: all pass.

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_synced_issues.py agentflow/tests/test_backlog_boards.py agentflow/tests/test_gitlab_cards.py agentflow/tests/test_issue_cards.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_backlog.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py -k "backlog or board or issue or sync" --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py -k "sync" --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
```

- [ ] **Step 8: Check the move**

Run: `grep -nE "^(ISSUE_|ALL_ISSUES|TAKEN|BOARDS)|^def (_boards|sync_on|_issues_note|_ref|_module_of|ref_text|issue_module|leaves_text|_synced|_taken_card)\(" agentflow/backlog.py`
Expected: no output.

Run: `wc -l agentflow/dashboard.py agentflow/module_queue.py agentflow/tests/test_backlog.py agentflow/tests/test_config.py`
Expected: none above its number in Global Constraints.

- [ ] **Step 9: Lint, then commit** (`Move the synced issues' wording and cache checks into synced_issues.py`)

**Failure modes and their tests.** The cached issues are untrusted input, so every field check in `synced` moves unchanged. These existing tests must pass with only the new name:
- a damaged or hostile cache: `test_a_tampered_cached_ref_reads_as_unknown`, `test_a_cached_unknown_reason_is_kept_only_when_it_is_one_of_ours`, `test_a_cached_url_is_checked_again_before_the_board_shows_it` (`test_backlog.py`), `test_synced_boards_hostile_cache` (`test_backlog_boards.py`);
- a list cached for another label: `test_a_changed_sync_label_ignores_the_list_read_for_the_old_one` (`test_backlog.py`);
- a local variable that hides `boards`: any test that reads a cached card raises `UnboundLocalError`.

---

### Task 2: The sync and the check at the moment of starting

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/synced_issues.py`, `agentflow/backlog.py` (`_synced_words` `:460`, `_boards_reason` to `sync_issues` `:517-583`, `_waiting_on` to `_taken_now` `:685-757`, `run_start` `:1908`, the import block)
- Test: `agentflow/tests/test_synced_issues.py`, `agentflow/tests/test_backlog.py`, `agentflow/tests/test_backlog_boards.py`, `agentflow/tests/test_gitlab_cards.py`, `agentflow/tests/test_issue_cards.py`, `agentflow/tests/test_boards_sync.py`

**Interfaces:**
- Consumes from Task 1: `synced_issues.boards`, `synced`, `ALL_ISSUES`, `TAKEN`, `TAKEN_GITLAB`, `TAKEN_BOARDS`.
- Produces, in `agentflow/synced_issues.py`:
  - `refreshed(cfg: Config, repo: Path, state: dict) -> dict`: the keys of `backlog_state.json` to save
  - `taken_now(cfg: Config, repo: Path, number: str, state: dict) -> str | None`
  - module-private: `_synced_words(label: str) -> str`, `_boards_reason(exc: BaseException) -> str`, `_sync_boards(cfg, repo, state) -> dict`, `_waiting_on(repo, refs, state) -> list[dict]`, `_taken_now_boards(cfg, repo, number, state) -> str | None`
- Kept: `backlog.sync_issues(cfg: Config, repo: Path) -> str`

- [ ] **Step 1: Write the failing tests** in `agentflow/tests/test_synced_issues.py`:

```python
NONE = {"nodes": [], "totalCount": 0}
URL = "https://github.com/acme/api/issues/{}"
ROW = {"number": 7, "title": "t", "url": URL.format(7), "labels": [], "blockedBy": NONE, "blocking": NONE}
CARD = {"number": "7", "title": "t", "lane": "feature", "in_progress": False, "url": URL.format(7), "blocked_by": [],
        "blocks": [], "deps_complete": True, "deps_note": ""}


def _cfg(tracker_kind="github", *, on=True):
    """A repository whose issues come from `tracker_kind`, with its sync `on` or off."""
    return SimpleNamespace(
        hosts=Hosts("github", tracker_kind), switches=Switches(github=True, azure_devops=True),
        lanes={"feature": {}}, backlog=SimpleNamespace(claims=False),
        issues=SimpleNamespace(sync_label="agentflow" if on else "", lane_labels={}, sync_lane="feature",
                               in_progress_label=""),
        azure_boards=SimpleNamespace(sync_tag="*" if on else ""))


def _host(monkeypatch, **calls):
    monkeypatch.setattr(tracker, "for_repo", lambda repo, cfg: SimpleNamespace(**calls))


def _fail(*args):
    raise HostError("SECRET reply")


def _saved(repo) -> bool:
    return (runs_root(repo) / backlog.STATE_NAME).exists()


def test_a_working_sync_returns_what_to_save_and_writes_nothing(monkeypatch, tmp_path):
    _host(monkeypatch, open_issues=lambda repo, label, limit: ([ROW], False))
    changes = synced_issues.refreshed(_cfg(), tmp_path, {})
    assert set(changes) == {"issues", "issues_label", "issues_note", "issues_at"}
    assert (changes["issues"], changes["issues_label"], changes["issues_note"]) == ([CARD], "agentflow", "")
    assert not _saved(tmp_path)


@pytest.mark.parametrize("kind, note", [
    ("github", "GitHub issues not updated: SECRET reply"),  # `gh`'s own first line, as today
    ("azure_boards", "Azure Boards not updated: refused"),  # never a reply's text
], ids=["github", "boards"])
def test_a_failed_sync_returns_the_note_alone(monkeypatch, tmp_path, kind, note):
    _host(monkeypatch, open_issues=_fail)
    monkeypatch.setattr(tracker_azure, "sync", _fail)
    state = {"issues_label": "agentflow", "issues": [CARD]}
    assert synced_issues.refreshed(_cfg(kind), tmp_path, state) == {"issues_note": note}
    assert not _saved(tmp_path)


@pytest.mark.parametrize("kind", ["github", "azure_boards"])
def test_a_sync_that_is_off_clears_the_cache_once(monkeypatch, tmp_path, kind):
    _host(monkeypatch, open_issues=_fail)
    monkeypatch.setattr(tracker_azure, "sync", _fail)
    cfg = _cfg(kind, on=False)
    cleared = {"issues": [], "issues_label": "", "issues_note": ""}
    assert synced_issues.refreshed(cfg, tmp_path, {}) == {}
    assert synced_issues.refreshed(cfg, tmp_path, {"issues_label": "x", "issues": [CARD]}) == cleared
    assert backlog.sync_issues(cfg, tmp_path) == "" and not _saved(tmp_path)  # nothing cached: no file is written
    backlog._save_state(tmp_path, issues_label="x", issues=[CARD], issues_note="old", merged={"r": True})
    assert backlog.sync_issues(cfg, tmp_path) == ""
    assert backlog._load_state(tmp_path) == {**cleared, "merged": {"r": True}}  # the other keys stay


def test_the_start_check_uses_the_state_it_is_given(monkeypatch, tmp_path):
    blocker = {"nodes": [{"number": 3, "url": URL.format(3), "state": "OPEN"}], "totalCount": 1}
    _host(monkeypatch, issue_status_facts=lambda repo, number: (
        {"state": "OPEN", "labels": [], "blockedBy": blocker}, False))
    state = {"issues_label": "agentflow", "issues": [CARD]}  # the cached url says which repository is this one
    says = "issue #7 is blocked: runs after "
    assert synced_issues.taken_now(_cfg(), tmp_path, "7", state) == says + "issue #3 (open)"
    assert synced_issues.taken_now(_cfg(), tmp_path, "7", {}) == says + "acme/api#3 (open)"
```

Imports this needs: `subprocess`, `sys`, `Path`, `SimpleNamespace`, `pytest`; `backlog`, `synced_issues`, `tracker`, `tracker_azure` from `agentflow`; `HostError` from `agentflow.forge`; `Hosts`, `Switches` from `agentflow.integrations`; `runs_root` from `agentflow.state`.

- [ ] **Step 2: Point the existing tests at the new names**

| File | Change |
|---|---|
| `test_backlog.py` | `backlog.ISSUES_MAX`, `backlog._parse_issues` → `issue_cards.<name>`; add `issue_cards` to the import on line 13 |
| `test_backlog_boards.py` | `backlog._taken_now(cfg, root, n)` → `synced_issues.taken_now(cfg, root, n, backlog._load_state(root))` |
| `test_gitlab_cards.py` | the same at `:274`, with the state loaded on every call; in `later` (`:94-101`) the patch target and the docstring's name → `synced_issues` |
| `test_issue_cards.py` | `_taken_now` (`:166`) → `taken_now`, with `backlog._load_state(tmp_path)` |
| `test_boards_sync.py` | `:454` reads `issue_cards.ISSUES_MAX`; its other names stay on `backlog` |

- [ ] **Step 3: Run the new tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_synced_issues.py --import-mode=prepend -q`
Expected: the new tests FAIL with `AttributeError: module 'agentflow.synced_issues' has no attribute 'refreshed'` or `'taken_now'`; Task 1's test passes.

- [ ] **Step 4: Move the functions into `synced_issues.py`** with the signatures under Produces.
  - `refreshed` is today's `sync_issues` body. Each `_save_state(repo, **x)` followed by a return becomes `return x`, and each bare `return ""` becomes `return {}`. `_sync_boards` changes the same way. The table in §Design 1 gives the keys of every case.
  - Every `_load_state(repo)` becomes the `state` argument. `_waiting_on` still calls `list_runs(repo)`.
  - The `except` tuples stay as they are, so a failed host call still never raises.
  - In `taken_now`, rename the local `synced` to `issues`. Without that, `synced(cfg, ...)` raises `UnboundLocalError`.
  - `from agentflow import tracker_azure` stays inside `_sync_boards` and `_taken_now_boards`, with its comment. `reason_of` comes from `alert_cards`. `datetime` is imported at module level.
  - Docstrings say what is returned, not what is written.

- [ ] **Step 5: Update `backlog.py`.**
  - `sync_issues` gets exactly the body in §Design 2.
  - In `run_start`, inside `_SPAWN_LOCK`: call `synced_issues.taken_now(cfg, repo, str(job.params["issue"]), _load_state(repo))`, still only when `job.params.get("issue")`.
  - Remove the imports `ruff` reports as unused. §Design 2 lists the ones to expect. `HostError`, `boards_sync`, `claims_boards`, `list_runs`, `_reason`, `UNKNOWN_CACHE`, `host_for` and `host_name` are still used.

- [ ] **Step 6: Run the tests**

Run each; expected: all pass. `test_gitlab_cards.py` must include the two tests that use `later`: a patch left on `backlog` raises nothing and only stops moving the clock.

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_synced_issues.py agentflow/tests/test_backlog_boards.py agentflow/tests/test_gitlab_cards.py agentflow/tests/test_issue_cards.py agentflow/tests/test_boards_sync.py agentflow/tests/test_ghe_issues.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_backlog.py agentflow/tests/test_alert_cards.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py -k "backlog or board or issue or sync" --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
```

- [ ] **Step 7: Check the move**

Run: `grep -nE "^def (_synced_words|_boards_reason|_sync_boards|_waiting_on|_taken_now_boards|_taken_now)\(" agentflow/backlog.py`
Expected: no output.

Run: `grep -nE "tracker_azure|import .*backlog\b|_save_state|_load_state|write_text" agentflow/synced_issues.py`
Expected: only the two indented `from agentflow import tracker_azure` lines, the calls on `tracker_azure` below them, and docstrings.

Run: `wc -l agentflow/backlog.py agentflow/synced_issues.py`
Expected: `backlog.py` about 250 lines shorter than 2020 (an estimate, D7), `synced_issues.py` under 500 (a limit).

- [ ] **Step 8: Lint, then commit** (`Move the issue sync and the start check into synced_issues.py`)

**Failure modes and their tests:**
- a sync that fails is saved as a good one, or clears the cards: `test_a_failed_sync_returns_the_note_alone`;
- the host can't answer at the moment of starting, so the cached decision stands: `test_a_start_goes_on_when_github_cannot_be_asked` (`test_backlog.py`), `test_taken_now_failed_read_is_none` (`test_backlog_boards.py`);
- a truncated or unreadable blocker list must stop the start: `test_a_truncated_live_list_stops_the_start` (`test_backlog.py`), `test_a_start_asks_gitlab_now` (`test_gitlab_cards.py`);
- an issue title reaches a refusal text: `test_a_blocker_added_since_the_last_refresh_stops_the_start` (`test_backlog.py`);
- the Azure client loads with Azure DevOps off: `test_azure_off_no_request_no_module` (`test_backlog_boards.py`).

---

### Task 3: Docs and changelog

**Depends on:** Task 2

**Files:**
- Create: `changelog.d/issue-324.md`
- Modify: `docs/large-files.md`, `ARCHITECTURES.md` (`:211`, after `:351`, `:383`), `docs/feature-map.md:127`
- Test: `agentflow/tests/test_feature_map.py` (not edited)

**Interfaces:**
- Consumes: the final `wc -l agentflow/backlog.py` from Task 2.
- Produces: nothing for later tasks.

- [ ] **Step 1: `docs/large-files.md`.** Put the real count in the `backlog.py` row, move the row to its place by size (after `gitops.py` 1801 and before `graph_store.py` 1626, if the count is between them) and renumber the `#` column. Append to the header paragraph, with the real count: `` `backlog.py` recounted on 2026-12-29, after issue 324 moved the synced issues into `synced_issues.py` (<count> lines). `` Change no other count.

- [ ] **Step 2: `ARCHITECTURES.md`.** Three edits:
  - after the `alert_cards.py` row, add:

```markdown
| | `synced_issues.py` | The Backlog's synced issue cards, moved out of `backlog.py`: reading the open issues of GitHub, GitLab or Azure Boards, checking the cached ones, the check at the moment of starting and each host's wording. It writes nothing. |
```

  - in the **Work intake** row, name `synced_issues.py` after `backlog.py`;
  - in the `work[...]` diagram node, add `synced_issues.py` after `backlog.py`.

- [ ] **Step 3: `docs/feature-map.md`.** On the **Code** line of `issue-cards`, add `[synced_issues.py](../agentflow/synced_issues.py)` after `backlog.py`. The `board` entry does not change (D8).

- [ ] **Step 4: Create `changelog.d/issue-324.md`:**

```markdown
### Changed
- The code for the Backlog's synced issues moved from `backlog.py` into `synced_issues.py`. Commands and messages do
  not change.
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

- [ ] **Step 6: Commit** (`Document synced_issues.py`)

**Failure modes:** none in code. A wrong link in the feature map fails `test_feature_map.py`, and a malformed changelog file fails the policy check.
