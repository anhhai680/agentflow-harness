# Worktree cleanup after merge (issue #109) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remove a `done` run's git worktree once its pull request is `MERGED` and nothing in the tree is still needed, from the run's own merge, the dashboard refresh, each `queue` tick and `archive`.

**Architecture:** A pure rule module (`worktree_cleanup.py`: the throttle, the merge the log already proves, the verdict) paired with an actor (`worktree_cleanup_run.py`: `clean`, `after_turn`, `sweep`), as `auto_merge.py`/`ci_lane.py` and `pr_sync.py`/`pr_sync_run.py` are. Three small `gitops` reads feed the facts; `state.py` reduces two new events; `pipeline.advance`, `run_control.archive`, `dashboard._refresh` and the `queue` tick call the actor, which never raises.

**Tech Stack:** Python 3.12+, stdlib + `pyyaml>=6`, `git` and the `gh` CLI through `gitops`; pytest with `fake_agent.py` and the fake `tests/bin/gh`; node for the dashboard's pure JS helpers.

**Spec:** `docs/agentflow-issue-109-proposal.md`

## Global Constraints

- No new dependency: stdlib + `pyyaml>=6` only.
- No project strings in engine files (`test_portability.py`).
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical (`explain` prints no `project.*` key: checked, so no fixture pack edit).
- The key is `project.cleanup_worktree_on_merge`, a bool, default `true`; a non-bool is an error; it is protected through the existing `project` entry of `_PROTECTED_KEYS`, never a `USER_KEYS` entry.
- `false`: no path removes a tree, calls `gh` for this feature, or records a cleanup event; `archive` leaves a lane run's tree as today.
- `CHECK_EVERY_S = 600`; `SWEEP_GH_MAX = 5`; pass lock `runs/worktree_cleanup.lock` (`flock`, non-blocking).
- Reasons, exactly: removed `merged`, `missing`; kept `runner_live`, `path_mismatch`, `pr_open`, `pr_closed`, `gh_failed`, `dirty`, `git_failed`, `unpushed`, `head_unknown`, `remove_failed`, `error`.
- Only the run's own recorded `state["worktree"]` is used, never a path from a browser, an argument or an event payload; it must equal `str((worktrees_root(cfg, repo) / run.id).resolve())`.
- Never fetch to make a check pass; never delete a branch, `events.jsonl`, `state.json` or shelf refs; `state["worktree"]` is never cleared.
- A cleanup never changes a run's status and never makes `advance`, `archive`, a refresh or a `queue` tick raise.
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!` after every task (no `noqa`, no assigned `lambda`).
- Every PR bumps the version (3.53 → 3.54 unless `main` moved past it) in `pyproject.toml` and `pack.ENGINE_VERSION`, and renames `## [Unreleased]`.

Test command prefix used below (call it `PYT`): `uv run --no-project --with pyyaml --with pytest pytest --import-mode=prepend -q`

## Review Focus

- A recorded `worktree` that is a symlink, or whose path now resolves elsewhere (someone replaced the directory with a link to the main checkout): kept as `path_mismatch`, the link's target untouched (Task 4 test).
- `project.worktrees_dir` changed after the run started: the recorded path no longer equals the expected one, so the tree is kept as `path_mismatch`, never removed from the old place (Task 4 test).
- A tree a person already deleted by hand (`rm -rf`): recorded as `worktree_removed(reason="missing", freed_bytes=0)` and `git worktree list` no longer shows it (Task 4 test).
- A repository with many done runs on open PRs: one sweep makes at most 5 `gh` reads, so the dashboard's refresh stays short, and the rest are read on later passes (Task 5 test).
- The dashboard and `agentflow queue` sweeping at once: the second pass sees the held pass lock and returns at once with no `gh` call (Task 5 test).

---

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/worktree_cleanup.py` (new) | Pure rules: reads no file, no clock, no `gh`. | `CHECK_EVERY_S`, the reason constants and `REASONS`, `Facts`, `Verdict`, `due`, `known_merge`, `verdict` | `worktree_cleanup_run.py`, tests |
| `agentflow/worktree_cleanup_run.py` (new) | Acts on the rules: gathers facts in check order, removes the tree, emits the event; the three triggers. Never raises. | `SWEEP_GH_MAX`, `LOCK_NAME`, `clean`, `after_turn`, `sweep` | `pipeline.py`, `run_control.py`, `dashboard.py`, `module_queue.py` |
| `agentflow/gitops.py` | Three new reads. | `is_ancestor`, `worktree_paths`, `tree_bytes` | `worktree_cleanup_run.py` |
| `agentflow/state.py` | Two reducers, two initial fields. | `state["worktree_removed"]`, `state["worktree_kept"]` | everything that reads state |
| `agentflow/config.py`, `agentflow/defaults/config.yaml` | The key. | `Project.cleanup_worktree_on_merge: bool = True` | `worktree_cleanup_run.py` |
| `agentflow/run_control.py` | `archive` trigger; `attach` refusal; `_drop_record_tree` docstring. | — | CLI, dashboard |
| `agentflow/flow.py`, `agentflow/views.py`, `agentflow/dashboard_ui/run.js`, `agentflow/dashboard_ui/board.js` | "worktree removed" in `status`, the card and the run page; the last kept reason on the run page. | `worktreeNote(removed, kept)` (run.js) | — |

The commands that open a finished run's tree were checked: `mark_done`, `retry` and `resume` already refuse a terminal run, `available_actions` lists nothing for one, and `artifacts.py`/`plan_view.py` read git objects only. `attach` is the only command that needs a refusal. The `pipeline.py` readers of `state["worktree"]` (`_artifacts`, `_diff_since`, the precedent and approval-note lines) run only inside a live run's turn.

The spec names `test_run_control.py`; that file does not exist. The `archive` and `attach` cases go into `test_worktree_cleanup.py`.

---

### Task 1: The config key

**Depends on:** none

**Files:**
- Modify: `agentflow/config.py` (`Project` at :307, its build at :1785-1800)
- Modify: `agentflow/defaults/config.yaml` (`project:` block)
- Modify: `docs/agentflow-playbook.md` §14 (one line)
- Test: `agentflow/tests/test_config.py`, `agentflow/tests/test_config_edit.py`

**Interfaces:**
- Produces: `cfg.project.cleanup_worktree_on_merge: bool` (default `True`).

- [x] **Step 1: Write the failing tests**

In `test_config.py`, using the `tmp_cfg` fixture's patch style:

```python
def test_cleanup_worktree_on_merge_defaults_on(tmp_cfg):
    assert load_config(tmp_cfg()).project.cleanup_worktree_on_merge is True

@pytest.mark.parametrize("value", ["yes", 1, [True]])
def test_cleanup_worktree_on_merge_must_be_a_bool(tmp_cfg, value):
    def patch(data):
        data["project"]["cleanup_worktree_on_merge"] = value
    with pytest.raises(ConfigError) as e:
        load_config(tmp_cfg(patch))
    assert e.value.path == "project.cleanup_worktree_on_merge"
```

In `test_config_edit.py`, add `(["project", "cleanup_worktree_on_merge"], False)` to the parametrize list of `test_the_form_refuses_the_paths_the_runner_reads`, and add:

```python
def test_cleanup_worktree_on_merge_is_refused_by_the_page(shipped):
    _, sha = config_edit.read(shipped)
    text = SHIPPED.replace("  branch:", "  cleanup_worktree_on_merge: false\n  branch:", 1)
    assert "cleanup_worktree_on_merge: false" in text
    with pytest.raises(Refused, match="protected"):
        config_edit.propose(shipped, sha, text=text, repo=REPO)
```

- [x] **Step 2: Run them to see them fail**

Run: `PYT agentflow/tests/test_config.py -k cleanup_worktree agentflow/tests/test_config_edit.py -k cleanup_worktree`
Expected: FAIL (`AttributeError: 'Project' object has no attribute 'cleanup_worktree_on_merge'`; the config_edit cases may already pass, since `project` is protected whole — that is the intended proof).

- [x] **Step 3: Implement**

Add `cleanup_worktree_on_merge: bool = True` to `Project` (after `agent_rules`), built with `_optional(project, "cleanup_worktree_on_merge", "project", bool, True)` (`_require` refuses a non-bool, so `validate` reports it as an error). In `defaults/config.yaml`, under `project:`: `cleanup_worktree_on_merge: true   # remove a done run's worktree once its PR merged, if clean and pushed (playbook §8)`. Playbook §14: one line for the key in the `project` group: what it does, the default, that `false` turns off every trigger, and that Settings shows it read-only.

- [x] **Step 4: Run the tests and the checks**

Run: `PYT agentflow/tests/test_config.py agentflow/tests/test_config_edit.py` → PASS.
Run: `bin/agentflow validate` → `0 warnings`. Run: `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 5: Commit** (the runner commits: "Add the project.cleanup_worktree_on_merge key")

---

### Task 2: The pure rules and the two reducers

**Depends on:** none

**Files:**
- Create: `agentflow/worktree_cleanup.py`
- Modify: `agentflow/state.py` (`initial_state` at :46, the handler table near :1018, a reducer beside `_on_run_archived` at :822)
- Test: `agentflow/tests/test_worktree_cleanup.py` (new)

**Interfaces:**
- Produces, in `agentflow/worktree_cleanup.py`:
  - `CHECK_EVERY_S = 600`
  - `MERGED_REASON = "merged"`, `MISSING = "missing"`, `RUNNER_LIVE = "runner_live"`, `PATH_MISMATCH = "path_mismatch"`, `PR_OPEN = "pr_open"`, `PR_CLOSED = "pr_closed"`, `GH_FAILED = "gh_failed"`, `DIRTY = "dirty"`, `GIT_FAILED = "git_failed"`, `UNPUSHED = "unpushed"`, `HEAD_UNKNOWN = "head_unknown"`, `REMOVE_FAILED = "remove_failed"`, `ERROR = "error"`; `REMOVED_REASONS = (MERGED_REASON, MISSING)`, `REASONS` = all thirteen.
  - `@dataclass(frozen=True) class Facts`: `lock_held: bool`, `recorded: str`, `expected: str`, `main_checkout: bool`, `symlink: bool`, `exists: bool`, and, each defaulting to `None` (= not reached): `registered: bool | None`, `pr_state: str | None` (`"OPEN" | "MERGED" | "CLOSED"`), `pr_head: str | None`, `dirty: tuple[str, ...] | None` (None: git failed), `tree_head: str | None` (None: git failed), `ancestor: bool | None`.
  - `@dataclass(frozen=True) class Verdict`: `action: Literal["remove", "keep"]`, `reason: str`.
  - `due(events: list[dict], now: datetime) -> bool`
  - `known_merge(events: list[dict]) -> tuple[str, str] | None` — `("MERGED", head)`.
  - `verdict(facts: Facts) -> Verdict`
- Produces, in `state.py`: `state["worktree_removed"]: {"at", "reason", "trigger", "freed_bytes"} | None` and `state["worktree_kept"]: {"at", "reason", "trigger"} | None` (the latest), from events `worktree_removed` and `worktree_kept` (`at` is the event's `ts`).

`verdict` reads the fields in the spec's check order and returns at the first that keeps the tree; a field it reaches that is `None` keeps the tree (fail closed):
1. `not lock_held` → keep `runner_live`
2. `recorded != expected or symlink or main_checkout` → keep `path_mismatch`
3. `not exists` → remove `missing`
4. `registered is None` → keep `git_failed`; `registered is False` → keep `path_mismatch`
5. `pr_state`: `None` → keep `gh_failed`; `"OPEN"` → `pr_open`; `"CLOSED"` → `pr_closed`; anything but `"MERGED"` → `gh_failed`
6. `dirty is None` → `git_failed`; non-empty → `dirty`
7. `tree_head is None` → `git_failed`; `pr_head` falsy → `head_unknown`; `tree_head == pr_head` or `ancestor is True` → step 8; `ancestor is False` → `unpushed`; else `head_unknown`
8. remove `merged`

`due`: True when the events hold no `worktree_kept`, or the last one's `ts` (`events.parse_iso`) is at least `CHECK_EVERY_S` before `now`; an unreadable `ts` counts as due. `known_merge`: the last `pr_merged` event with a 40-hex `sha` gives `("MERGED", sha)`; else the last `worktree_kept` whose `pr_state == "MERGED"` and whose `head` is 40-hex; else `None`.

- [x] **Step 1: Write the failing tests** in `test_worktree_cleanup.py`

```python
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
SHA, OTHER = "a" * 40, "b" * 40
def kept(ts, **kw): return {"type": "worktree_kept", "ts": ts, "reason": "pr_open", **kw}
def facts(**kw):  # every check passes unless overridden
    base = dict(lock_held=True, recorded="/w/r1", expected="/w/r1", main_checkout=False, symlink=False, exists=True,
                registered=True, pr_state="MERGED", pr_head=SHA, dirty=(), tree_head=SHA, ancestor=None)
    return wc.Facts(**{**base, **kw})

def test_due_at_the_boundary():
    assert wc.due([], NOW)
    assert not wc.due([kept("2026-12-08T11:50:01Z")], NOW)   # 9:59 old
    assert wc.due([kept("2026-12-08T11:50:00Z")], NOW)       # 10:00 old
    assert wc.due([kept("2026-12-08T11:00:00Z"), kept("2026-12-08T11:55:00Z")], NOW) is False  # the last one counts

def test_known_merge():
    assert wc.known_merge([{"type": "pr_merged", "sha": SHA}]) == ("MERGED", SHA)
    assert wc.known_merge([kept("t", pr_state="MERGED", head=OTHER)]) == ("MERGED", OTHER)
    assert wc.known_merge([kept("t", pr_state="OPEN", head=OTHER)]) is None
    assert wc.known_merge([{"type": "pr_merged", "sha": "not-a-sha"}]) is None
    assert wc.known_merge([]) is None

@pytest.mark.parametrize("override, action, reason", [
    ({}, "remove", "merged"),
    ({"ancestor": True, "tree_head": OTHER}, "remove", "merged"),
    ({"lock_held": False, "pr_state": "OPEN"}, "keep", "runner_live"),
    ({"recorded": "/elsewhere"}, "keep", "path_mismatch"),
    ({"symlink": True}, "keep", "path_mismatch"),
    ({"main_checkout": True}, "keep", "path_mismatch"),
    ({"exists": False, "registered": None, "pr_state": None}, "remove", "missing"),
    ({"registered": False}, "keep", "path_mismatch"),
    ({"registered": None}, "keep", "git_failed"),
    ({"pr_state": "OPEN", "dirty": ("x",)}, "keep", "pr_open"),   # check order: open before dirty
    ({"pr_state": "CLOSED"}, "keep", "pr_closed"),
    ({"pr_state": None}, "keep", "gh_failed"),
    ({"dirty": ("a.txt",)}, "keep", "dirty"),
    ({"dirty": None}, "keep", "git_failed"),
    ({"tree_head": None}, "keep", "git_failed"),
    ({"tree_head": OTHER, "ancestor": False}, "keep", "unpushed"),
    ({"tree_head": OTHER, "ancestor": None}, "keep", "head_unknown"),
    ({"pr_head": None, "tree_head": OTHER}, "keep", "head_unknown"),
])
def test_verdict(override, action, reason):
    assert wc.verdict(facts(**override)) == wc.Verdict(action, reason)

def test_reducers_keep_the_worktree_path():
    state = replay([{"type": "run_updated", "ts": "t0", "worktree": "/w/r1"},
                    {"type": "worktree_kept", "ts": "t1", "reason": "dirty", "trigger": "sweep", "count": 2},
                    {"type": "worktree_kept", "ts": "t2", "reason": "pr_open", "trigger": "sweep"},
                    {"type": "worktree_removed", "ts": "t3", "path": "/w/r1", "reason": "merged",
                     "trigger": "merge", "freed_bytes": 123}])
    assert state["worktree"] == "/w/r1"
    assert state["worktree_kept"] == {"at": "t2", "reason": "pr_open", "trigger": "sweep"}
    assert state["worktree_removed"] == {"at": "t3", "reason": "merged", "trigger": "merge", "freed_bytes": 123}
    assert initial_state()["worktree_removed"] is None and initial_state()["worktree_kept"] is None
```

(Imports: `from agentflow import worktree_cleanup as wc`, `from agentflow.state import replay, initial_state`.)

- [x] **Step 2: Run them to see them fail**

Run: `PYT agentflow/tests/test_worktree_cleanup.py` → FAIL (`ModuleNotFoundError: agentflow.worktree_cleanup`).

- [x] **Step 3: Implement** `worktree_cleanup.py` (module docstring: pure, reads no file/clock/`gh`; the check order) and the two reducers plus the two `initial_state` fields.

- [x] **Step 4: Run the tests** — same command → PASS. Ruff → `All checks passed!`

- [x] **Step 5: Measure the reduce cost** (the spec's q3 risk). Add `test_reduce_of_many_kept_events`: `replay` of 1 `run_updated` plus 3,000 `worktree_kept` events ends with the last one in `state["worktree_kept"]`, and `due(events, NOW)` over them answers from the last one (no timing assertion). Time it once by hand: `uv run --no-project --with pyyaml python -c "import time; from agentflow.state import replay; ev=[{'type':'worktree_kept','ts':'2026-12-08T00:00:00Z','reason':'pr_open','trigger':'sweep'}]*3000; t=time.perf_counter(); replay(ev); print(round(time.perf_counter()-t,3))"` and record the seconds in the progress file and the task's summary (expected well under 1 s).

- [x] **Step 6: Commit** (runner: "Add the worktree cleanup rules and their events")

---

### Task 3: Three `gitops` reads

**Depends on:** none

**Files:**
- Modify: `agentflow/gitops.py` (beside `remove_worktree` at :986)
- Test: `agentflow/tests/test_gitops.py`

**Interfaces:**
- Produces:
  - `is_ancestor(repo: Path, a: str, b: str) -> bool | None` — `git merge-base --is-ancestor a b` in `repo`: exit 0 → `True`, 1 → `False`, anything else (an unknown object) → `None`. An argument that is not 40-hex returns `None` without running git (no option injection). Never raises.
  - `worktree_paths(repo: Path) -> set[str]` — each `worktree <path>` line of `git worktree list --porcelain`, as `str(Path(p).resolve())`, the main checkout included. Raises `GitError` when git fails.
  - `tree_bytes(path: Path, max_entries: int) -> int | None` — total `st_size` of regular files under `path`, by an `os.scandir` walk that never follows a symlink (`is_dir(follow_symlinks=False)`, `stat(follow_symlinks=False)`); an entry that raises `OSError` is skipped; `None` once more than `max_entries` entries were seen. Never raises.

- [x] **Step 1: Write the failing tests** (using the `tmp_git` fixture)

```python
def test_is_ancestor(tmp_git):
    first = head(tmp_git); commit_file(tmp_git, "b.txt"); second = head(tmp_git)
    assert gitops.is_ancestor(tmp_git, first, second) is True
    assert gitops.is_ancestor(tmp_git, second, first) is False
    assert gitops.is_ancestor(tmp_git, "c" * 40, second) is None
    assert gitops.is_ancestor(tmp_git, "--help", second) is None

def test_worktree_paths_lists_linked_trees(tmp_git, tmp_path):
    wt = tmp_path / "wt"; gitops.add_worktree(tmp_git, wt, head(tmp_git))
    paths = gitops.worktree_paths(tmp_git)
    assert str(wt.resolve()) in paths and str(tmp_git.resolve()) in paths

def test_tree_bytes_sums_files_and_never_follows_links(tmp_path):
    (tmp_path / "d").mkdir(); (tmp_path / "d" / "f").write_bytes(b"x" * 10); (tmp_path / "g").write_bytes(b"y" * 5)
    big = tmp_path.parent / "outside"; big.mkdir(exist_ok=True); (big / "huge").write_bytes(b"z" * 1000)
    (tmp_path / "link").symlink_to(big, target_is_directory=True)
    assert gitops.tree_bytes(tmp_path, 100) == 15
    assert gitops.tree_bytes(tmp_path, 1) is None
```

(`commit_file` is a local helper: write, `git add`, `git commit -qm`; `head` is `gitops.head`.)

- [x] **Step 2: Run** `PYT agentflow/tests/test_gitops.py -k "is_ancestor or worktree_paths or tree_bytes"` → FAIL (`AttributeError`).
- [x] **Step 3: Implement** the three functions in `gitops.py`.
- [x] **Step 4: Run** the same command → PASS; ruff → `All checks passed!`
- [x] **Step 5: Commit** (runner: "Add the git reads the worktree cleanup checks use")

---

### Task 4: `clean`, the one check

**Depends on:** Task 1, Task 2, Task 3

**Files:**
- Create: `agentflow/worktree_cleanup_run.py`
- Test: `agentflow/tests/test_worktree_cleanup.py`

**Interfaces:**
- Consumes: Task 1's key; Task 2's `Facts`, `Verdict`, `verdict`, `known_merge`, reason constants; Task 3's `is_ancestor`, `worktree_paths`, `tree_bytes`; existing `gitops.pr_merge_state(cwd, url) -> MergeState` (`.state`, `.head`; raises `GhError`), `gitops.dirty_paths`, `gitops.head`, `gitops.remove_worktree`, `config.worktrees_root`, `Run.lock() -> RunLock`, `state.ENGINE_PIPELINES`, `claims.one_line(text, limit=300)`.
- Produces: `clean(cfg: Config, repo: Path, run: Run, trigger: str, read_gh: bool) -> str` — returns the reason of the event it recorded, or `""` when it recorded none. `trigger` is one of `"merge"`, `"sweep"`, `"archived"`. `SIZE_MAX_ENTRIES = 200_000` (the `tree_bytes` bound). Never raises.

Steps of `clean`, in order (the spec's "One check"):
1. No event, return `""`: key off; `state["pipeline"] in ENGINE_PIPELINES`; status not `done`; no `pr_url`; no `worktree`; `worktree_removed` set.
2. `lock = run.lock()`; `lock.acquire()`. Held: `run.refresh()` and re-check step 1 (another trigger may have removed it meanwhile). Not held: `Facts(lock_held=False, …)`; emit `worktree_kept(reason="runner_live", trigger)` only when the last `worktree_kept` event's reason is not `runner_live`; return `"runner_live"`. Release the lock in a `finally`.
3. Path facts, with no git run inside the tree: `recorded = state["worktree"]`, `expected = str((worktrees_root(cfg, repo) / run.id).resolve())`, `main_checkout = Path(recorded).resolve() == Path(repo).resolve()`, `symlink = Path(recorded).is_symlink() or str(Path(recorded).resolve()) != recorded`, `exists = Path(recorded).is_dir()`; `registered` from `worktree_paths(repo)` only when the path checks pass and it exists (`GitError` → `None`). If `verdict` already keeps or says `missing`, act on it.
4. Merge state: `known_merge(events)`; else, with `read_gh`, `pr_merge_state(repo, pr_url)` with the repository as cwd (`GhError` → `pr_state=None`, the error's `one_line` kept as `detail`); else return `""` with no event.
5. Only when `pr_state == "MERGED"`: `dirty = tuple(dirty_paths(tree))`, `tree_head = head(tree)` (each `GitError` → `None`), `ancestor = is_ancestor(repo, tree_head, pr_head)` when the two differ. Never fetch.
6. `verdict(facts)`. Keep → `worktree_kept(reason, trigger, pr_state?, head?, count? (dirty only, no names), detail? (gh_failed))`. Remove → `freed = tree_bytes(tree, SIZE_MAX_ENTRIES)` (0 for `missing`), `remove_worktree(repo, Path(recorded))`, then confirm `not Path(recorded).exists()` and `recorded not in worktree_paths(repo)`: confirmed → `worktree_removed(path=recorded, reason, trigger, freed_bytes=freed)`; not → `worktree_kept(reason="remove_failed", …, pr_state, head)`.
7. The whole body is in `try/except Exception`: an escaping error emits `worktree_kept(reason="error", trigger, detail=one_line(f"{type(exc).__name__}: {exc}"))` inside its own `try`, and returns `"error"`.

`pr_state` and `head` go on every kept event of steps 4–6 when known. Events are emitted with `run.emit`.

Test helpers (in the test file): a `gh` fixture like `test_pr_sync.py`'s (`PATH` with `tests/bin`, `FAKE_GH_LOG`), and `done_run(flow_repo, *, state="MERGED", head=None) -> Run`: `flow_repo.new_run()`, `gitops.add_worktree(root, worktrees_root(cfg, root) / run.id, flow_repo.head())`, `run.emit("run_updated", branch=..., worktree=str(path.resolve()), pr_url=URL)`, `run.emit("run_finished")`, and `monkeypatch.setenv("FAKE_GH_STATE", state)`, `monkeypatch.setenv("FAKE_GH_HEAD", head or the tree's HEAD)` (set `FAKE_GH_HEAD` always: the fake's default is the main checkout's branch). `gh_views(log)` counts the logged `["pr", "view", …]` calls.

- [x] **Step 1: Write the failing tests** — each asserts the returned reason, the last event's `reason`, and that the directory still exists (kept) or is gone and absent from `git worktree list` (removed):
  - `test_clean_removes_a_merged_clean_tree`: returns `"merged"`; `worktree_removed` has `path == recorded`, `trigger == "sweep"`, `freed_bytes > 0`; `run.state["worktree"]` unchanged; the run's branch and `refs/agentflow/shelf/<id>/` refs (create one with `git update-ref` before) still exist; status still `done`.
  - `test_clean_removes_a_tree_whose_only_extras_are_ignored`: `.gitignore` with `node_modules/` committed in the tree, `node_modules/x.js` written → `"merged"`.
  - kept, one test each: a modified tracked file → `dirty` (event `count == 1`, no path names in the event); an untracked file → `dirty`; a local commit past the PR head (`FAKE_GH_HEAD` = the old head) → `unpushed`; `FAKE_GH_HEAD="c"*40` (unknown locally) → `head_unknown`; `FAKE_GH_STATE=OPEN` → `pr_open`; `CLOSED` → `pr_closed`; `FAKE_GH_FAIL=1` → `gh_failed` with a `detail`; `run.dir / events.LOCK_NAME` holding the PID of a live `subprocess.Popen(["sleep", "30"])` (killed in a `finally`) → `runner_live`, and a second `clean` adds no second `runner_live` event.
  - `test_clean_refuses_a_recorded_path_that_differs`: `run_updated(worktree=<another linked tree>)` → `path_mismatch`; both trees still exist.
  - `test_clean_refuses_a_symlinked_tree`: replace the tree directory with a symlink to the main checkout → `path_mismatch`; the main checkout's files untouched.
  - `test_clean_refuses_after_worktrees_dir_changed`: reconfigure with `project.worktrees_dir: wt` → `path_mismatch`.
  - `test_clean_records_a_tree_removed_by_hand`: `shutil.rmtree(tree)` → `"missing"`, `freed_bytes == 0`, absent from `git worktree list`.
  - `test_clean_uses_the_runs_own_merge_without_gh`: emit `pr_merged(sha=<tree HEAD>)`; `clean(..., read_gh=False)` → `"merged"`, `gh_views == 0`.
  - `test_clean_without_gh_and_no_known_merge_records_nothing`: `read_gh=False` → `""`, no event.
  - `test_clean_skips_non_candidates`: key off (`project.cleanup_worktree_on_merge: false`), status `failed`, no `pr_url`, a `pr_sync` record, a run already `worktree_removed` → each `""`, no event, no `gh` call, tree still there.
  - `test_clean_never_raises`: monkeypatch `worktree_cleanup_run.remove_worktree` to raise `RuntimeError` → returns `"error"`, a `worktree_kept(reason="error")` event, status still `done`.
  - `test_clean_keeps_when_remove_does_not_take`: monkeypatch `remove_worktree` to do nothing → `"remove_failed"`.
- [x] **Step 2: Run** `PYT agentflow/tests/test_worktree_cleanup.py` → the new tests FAIL (`ModuleNotFoundError`).
- [x] **Step 3: Implement** `worktree_cleanup_run.clean` (module docstring: what it never does — fetch, delete a branch, use a path other than the recorded one, raise).
- [x] **Step 4: Run** the same command → PASS; ruff → `All checks passed!`
- [x] **Step 5: Commit** (runner: "Add the worktree cleanup check")

---

### Task 5: The triggers: the run's merge, the sweep, archive

**Depends on:** Task 4

**Files:**
- Modify: `agentflow/worktree_cleanup_run.py` (add `after_turn`, `sweep`)
- Modify: `agentflow/pipeline.py:355-362` (`advance`'s `finally`)
- Modify: `agentflow/run_control.py:151-177` (`archive`, `_drop_record_tree` docstring)
- Modify: `agentflow/dashboard.py:751` (`_refresh`), `agentflow/module_queue.py` (`run_queue` tick, after `_graph_refresh_if_due`)
- Test: `agentflow/tests/test_worktree_cleanup.py`, `agentflow/tests/test_auto_merge.py`; existing tests listed in Step 5

**Interfaces:**
- Consumes: Task 4's `clean`; `auto_merge.merged_here(events) -> bool`; `state.list_runs(repo)`; `state.runs_root(repo)`; `run_control.run_config(run)`.
- Produces:
  - `after_turn(cfg: Config, run: Run) -> None` — when status is `done` and `merged_here(events)`: `clean(cfg, Path(run.repo), run, "merge", read_gh=False)`. Never throttled. Never raises.
  - `sweep(cfg: Config, repo: Path, now: datetime | None = None) -> list[str]` — the ids of the runs whose tree it removed. Key off → `[]` before anything. Takes `runs_root(repo) / LOCK_NAME` (`LOCK_NAME = "worktree_cleanup.lock"`) with `fcntl.flock(LOCK_EX | LOCK_NB)`; held elsewhere → `[]`. Candidates: `list_runs(repo)` that are lane runs (`pipeline not in ENGINE_PIPELINES`), `done`, with `pr_url` and `worktree`, no `worktree_removed`, and `due(events, now)`; never-checked runs first (by run id), then by the last `worktree_kept` `ts`, oldest first. A candidate with `known_merge` is checked with `read_gh=False`; the others with `read_gh=True` while fewer than `SWEEP_GH_MAX = 5` have read `gh` this pass, and are left for a later pass after that. Trigger `"sweep"`. Never raises.

- [x] **Step 1: Write the failing tests**
  - In `test_auto_merge.py` (it has the fixtures), on the template of `test_eligible_bug_run_merges` (`gh.play(PASS)`, `run = to_ship(flow_repo, merging("bug"))`, `go(flow_repo, run) == "done"`):
    - `test_a_merged_run_loses_its_worktree`: the tree directory is gone, `git worktree list` in `flow_repo.root` doesn't show it, one `worktree_removed` event has `trigger == "merge"` and `reason == "merged"`, `run.state["worktree"]` still holds the path, and the local branch `run.state["branch"]` still exists in `flow_repo.root`.
    - `test_a_failing_cleanup_never_stops_the_run`: monkeypatch `worktree_cleanup_run.clean` to raise `RuntimeError` → `go(...)` still returns `"done"`.
    - `test_no_cleanup_with_the_key_off`: `merging("bug")` plus `"project": {"cleanup_worktree_on_merge": False}` → `"done"`, the tree still exists, no `worktree_*` event.
  - `test_sweep_removes_a_hand_merged_run_and_throttles`: `done_run(state="MERGED")` → `sweep` returns `[run.id]`. A second `done_run(state="OPEN")`: the first `sweep` records `pr_open`; a second `sweep(now=+9 min)` makes no new `pr view` call; `sweep(now=+10 min)` makes one.
  - `test_sweep_reads_a_closed_pr_again`: `CLOSED` → kept `pr_closed`; switch `FAKE_GH_STATE` to `MERGED`; `sweep(now=+10 min)` removes it.
  - `test_sweep_caps_gh_reads`: seven `done_run(state="OPEN")` → one `sweep` makes exactly 5 `pr view` calls; the next due pass reads the other 2 first.
  - `test_sweep_returns_at_once_when_another_pass_holds_the_lock`: hold the `flock` on `runs/worktree_cleanup.lock` from the test → `sweep` returns `[]`, no `gh` call, no event.
  - `test_archive_removes_a_merged_done_run` (`run_control.archive(run, by="me", cfg=cfg)`, merged) → tree gone, `trigger == "archived"`; `test_archive_leaves_a_failed_runs_tree` (status `failed`, PR `MERGED`) → tree stays, no cleanup event.
  - `test_key_off_stops_all_three_triggers`: with the key `false`: `after_turn` on a run with `pr_merged`, `sweep`, and `archive` → tree stays, no `gh` call, no `worktree_*` event.
  - `test_triggers_never_raise`: monkeypatch `worktree_cleanup_run.clean` to raise → `after_turn` and `sweep` return normally; monkeypatch `worktree_cleanup_run.sweep` to raise → `dashboard._refresh` and one `run_queue(..., once=True)` tick don't raise.
  - `test_queue_tick_and_dashboard_refresh_sweep`: monkeypatch `worktree_cleanup_run.sweep` to record calls → one `dashboard._refresh(snap, ctx)` (both the backlog and the no-backlog branch) and one queue tick each call it once with the repository.
- [x] **Step 2: Run** `PYT agentflow/tests/test_worktree_cleanup.py agentflow/tests/test_auto_merge.py -k "worktree or sweep or archive or trigger or cleanup"` → the new tests FAIL.
- [x] **Step 3: Implement**
  - `after_turn` and `sweep` in `worktree_cleanup_run.py`.
  - `pipeline.advance`: in the inner `finally`, after `release(run)`, call `worktree_cleanup_run.after_turn(cfg, run)` (last, so `claim_sync`, `_release_after_merge` and the issue release still have the tree and the run lock is free).
  - `run_control.archive`: last, after `release(run)`, when the run is a `done` lane run: `worktree_cleanup_run.clean(cfg or run_config(run), Path(run.repo), run, "archived", read_gh=True)` inside `try/except Exception` (a config that can't load skips the cleanup). Import inside the function if a cycle appears. `_drop_record_tree` docstring: "a lane run's tree is removed once its PR merged (`worktree_cleanup_run`)" — no `gc`.
  - `dashboard._refresh`: after the backlog `try` block, its own `try: worktree_cleanup_run.sweep(ctx.cfg, ctx.repo)` with an `except Exception` that `_say`s one line (so both branches sweep, and a backlog failure doesn't skip it).
  - `module_queue.run_queue`: after `_graph_refresh_if_due(cfg, repo, say)`, `for run_id in worktree_cleanup_run.sweep(cfg, repo): say(f"{run_id}: worktree removed after its pull request merged")`.
- [x] **Step 4: Run** the Step 2 command → PASS.
- [x] **Step 5: Fix the existing tests the default-on key changes.** Run `PYT agentflow/tests/test_auto_merge.py agentflow/tests/test_claim_runs.py agentflow/tests/test_ci_evidence_lane.py agentflow/tests/test_backlog_runs.py agentflow/tests/test_pr_sync.py agentflow/tests/test_dashboard.py agentflow/tests/test_module_queue.py agentflow/tests/test_next_queue.py agentflow/tests/test_issue_status.py agentflow/tests/test_signals.py`. Two kinds of failure are expected: a test that reads the run's tree after its merge (auto-merge runs), and a test that pins the exact `gh` call log or the exact event list of a refresh or tick where a `done` run with a PR now gets a `pr view` (the fake's default state is `OPEN`). For each, add `"project": {"cleanup_worktree_on_merge": False}` to that test's config patch (or `configure(...)` call); change no other assertion. List every changed test in the progress file and the result summary. Any other failure is a bug in Tasks 4–5: fix the code, not the test.
- [x] **Step 6: Run** the files of Step 5 again → PASS; ruff → `All checks passed!`; `git diff --exit-code agentflow/tests/fixtures/explain/` → no output.
- [x] **Step 7: Commit** (runner: "Remove a merged run's worktree from its merge, the sweep and archive")

---

### Task 6: After removal: `attach`, `status`, the card and the run page

**Depends on:** Task 2

**Files:**
- Modify: `agentflow/run_control.py:445` (`attach`)
- Modify: `agentflow/flow.py:288` (`_print_run_detail`)
- Modify: `agentflow/views.py:427` (`_card`), `:870` (`run_detail` facts)
- Modify: `agentflow/dashboard_ui/run.js` (run facts line, near :236), `agentflow/dashboard_ui/board.js` (card, near :194)
- Test: `agentflow/tests/test_worktree_cleanup.py`, `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: Task 2's `state["worktree_removed"]` and `state["worktree_kept"]`.
- Produces: card key `"worktree_removed": bool`; `run_detail` facts keys `"worktree_removed": dict | None`, `"worktree_kept": dict | None`; JS `worktreeNote(removed, kept) -> string` in `run.js`.

Exact copy:
- `attach` refusal (before any other check): `f"{run.id}'s worktree was removed after its pull request merged ({at}); its branch {branch} is kept"`, a `ControlError`.
- `status` detail: the `worktree:` line becomes `worktree: <path> (worktree removed <at>, <N.N> MB freed)`, without the size part when `freed_bytes` is `None`.
- `worktreeNote`: removed → `"worktree removed"` plus `" (" + (bytes / 1048576).toFixed(1) + " MB freed)"` when `freed_bytes` is a number > 0; else kept → `"worktree kept: " + reason`; else `""`. The card shows `"worktree removed"` as a `sub` line; the run page appends `worktreeNote(...)` to its facts line. Text only, set with `el(..., { text })` (no `innerHTML`).

- [x] **Step 1: Write the failing tests**
  - `test_attach_refuses_a_removed_tree`: emit `worktree_removed` on a `done` run with a session row → `pytest.raises(ControlError, match="worktree was removed after its pull request merged")`, and the message names the branch.
  - `test_status_shows_worktree_removed` (capsys on `flow._print_run_detail(run)`): contains `"worktree removed"` and `"MB freed"` for `freed_bytes=27 * 1048576`, and no `"MB freed"` for `None`.
  - `test_views_mark_a_removed_tree`: `views.board(...)`'s card for the run has `worktree_removed is True`; `views.run_detail(run, cfg)["facts"]["worktree_kept"]["reason"] == "dirty"` after a kept event.
  - In `test_dashboard_js.py`:
    ```python
    def test_the_worktree_note():
        assert js([VIEWS_STUB, "run.js"], "worktreeNote(args.r, null)", {"r": {"freed_bytes": 28311552}}) == "worktree removed (27.0 MB freed)"
        assert js([VIEWS_STUB, "run.js"], "worktreeNote(args.r, null)", {"r": {"freed_bytes": None}}) == "worktree removed"
        assert js([VIEWS_STUB, "run.js"], "worktreeNote(null, args.k)", {"k": {"reason": "dirty"}}) == "worktree kept: dirty"
        assert js([VIEWS_STUB, "run.js"], "worktreeNote(null, null)", None) == ""
    ```
- [x] **Step 2: Run** `PYT agentflow/tests/test_worktree_cleanup.py -k "attach or status or views" agentflow/tests/test_dashboard_js.py -k worktree` → FAIL.
- [x] **Step 3: Implement** the refusal, the status line, the two view keys, `worktreeNote` and its two uses.
- [x] **Step 4: Run** the same command, plus `PYT agentflow/tests/test_views.py agentflow/tests/test_dashboard_js.py` → PASS; ruff → `All checks passed!`
- [x] **Step 5: Commit** (runner: "Show a removed worktree and refuse to attach to it")

---

### Task 7: Docs, changelog and the version

**Depends on:** Task 1, Task 2, Task 3, Task 4, Task 5, Task 6

**Files:**
- Modify: `CLAUDE.md` (engine architecture: one paragraph naming `worktree_cleanup.py` (pure) and `worktree_cleanup_run.py` (the actor, its three triggers, the pass lock, `SWEEP_GH_MAX`); the `run_control.py` line on `archive`)
- Modify: `ARCHITECTURES.md` §5.1 (two module rows), §6.5 Ship (the cleanup after the merge, at the end of the turn), §8.2 (`runs/worktree_cleanup.lock`; `worktrees/<run id>` removed after merge)
- Modify: `docs/agentflow-playbook.md` §8 (a "Worktree cleanup after merge" subsection after "Keeping ready PRs mergeable": the triggers, the checks, what is kept, the 10-minute interval, turning it off), §12 (one entry for "my run's worktree is gone" and one for "a merged run's worktree stays", with each kept reason and what a person does: commit or discard, push or drop the commit, fetch the head, wait, or fix the path)
- Modify: `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` (`ENGINE_VERSION`)
- Test: `agentflow/tests/test_packaging.py`, `agentflow/tests/test_portability.py`

- [x] **Step 1:** Write the doc changes above. In `CHANGELOG.md` add under `## [Unreleased]` → `### Added`: one line for the cleanup and the `project.cleanup_worktree_on_merge` key.
- [x] **Step 2:** Bump: `git fetch origin main` and read `origin/main`'s `ENGINE_VERSION`; set both `pyproject.toml` `version` and `pack.ENGINE_VERSION` to the next minor past the larger of it and 3.53 (3.54 if `main` is still at 3.53). Rename `## [Unreleased]` to `## [<version>] - 2026-12-08` and add a fresh empty `## [Unreleased]` above it.
- [x] **Step 3: Run** `PYT agentflow/tests/test_packaging.py agentflow/tests/test_portability.py` → PASS; `bin/agentflow validate` → `0 warnings`; `uvx ruff@0.17.4 check .` → `All checks passed!`; `git diff --exit-code agentflow/tests/fixtures/explain/` → no output.
- [x] **Step 4: Commit** (runner: "Document the worktree cleanup and release it")
