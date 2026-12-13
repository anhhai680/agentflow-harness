# Azure Boards sync on by default, config reload, and Boards fields in Settings Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Boards repository syncs its current sprint by default. A dashboard loads a hand-edited pack file or user file again on the next refresh. The Board and `doctor` say when the sync is off or found nothing. Settings can change 11 `azure_boards.*` keys.

**Architecture:** The new defaults go in the engine layer (`defaults/config.yaml` and `AzureBoardsPolicy`), and `validate` skips the warnings that only the engine's own values would raise. The reload is a stamp (the SHA-256 of the pack file and the user file) on each `RepoContext`. Its rule lives in `repo_context.py`, and `dashboard.py` only calls it, through `DashboardServer.fresh`, before a request's route and before each background `_refresh`. The Settings section is a keyword-only `boards=` flag through `config_edit`'s catalog. The dashboard sets it from the context's loaded `Config`.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, pytest via `uv`, dashboard JS (no change expected).

**Spec:** `docs/specs/agentflow-issue-190.md` (contracts C1–C9, decisions D1–D9). Read the section a task names. Don't read the spec whole.

## Global Constraints

- Engine dependencies stay stdlib + `pyyaml>=6`. No new import outside the stdlib, `yaml` and `agentflow`.
- No `# noqa`, `# type: ignore` or `# pragma: no cover` (`test_invariants.py` baseline).
- Never change `agentflow/tests/fixtures/explain/*.txt`, `.claude/**` or `.agentflow/**`.
- A GitHub repository is byte-for-byte unaffected. A pack's own `sync_tag` and `iteration` win over the new defaults.
- Load a config only through `load_config`, and in the dashboard only under `_scan_lock`. Compute the stamp **before** its `load_config` call.
- Set Board text as text, never `innerHTML`.
- No new route, response field or status code (C4). No new Azure call (Boundaries "Ask first").
- `dashboard.py` (1828 lines), `backlog.py`, `config_edit.py`, `doctor.py` and `config.py` are already over 1,000 lines. Add only calls and constants to them, and put new logic in `repo_context.py` (419 lines) or `boards_sync.py`. A new group of tests goes in a new test file when the existing file is over 1,000 lines. Tasks 1 and 3 add only a few cases next to the tests they extend.
- Test command form: `uv run --no-project --with pyyaml --with pytest pytest <files> --import-mode=prepend -q`.
- Before a task is done, `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Review Focus

1. **A hand edit that lands while `load_config` runs.** The stamp is taken before the load, so the next check sees a different stamp and loads again. Pinned by `test_an_edit_during_the_load_is_loaded_on_the_next_check` (Task 4).
2. **A pack file that is deleted, unreadable or over `MAX_CONFIG_BYTES` while the dashboard serves.** `config_stamp` gives `""` for that file, and the load fails. The context keeps its `cfg`, stays `live`, and logs once. Pinned by `test_a_deleted_pack_keeps_the_old_cfg_and_logs_once` (Task 4).
3. **Two requests race on one changed file.** The stamp is compared again under the lock, so `load_config` runs once. Pinned by `test_a_stamp_is_loaded_once_when_another_thread_loaded_it_first` (Task 4).
4. **A user-file edit that breaks every repository of a workspace.** Each context keeps its config and logs one line, and a later good edit loads in all of them. Pinned by `test_workspace_user_file_breakage_logs_once_per_repository` (Task 5).
5. **A `type_lanes` / `tag_lanes` entry whose name holds a `.`.** `layers.origin_of` splits on dots, so the engine-layer lookup misses it and the warning is kept, which is the safe side. Pinned by `test_a_dotted_lane_map_entry_keeps_its_warning` (Task 1).

---

## File Structure

| File | Change | Responsibility / interface | Imported by |
|---|---|---|---|
| `agentflow/defaults/config.yaml` | modify (`azure_boards` block, ~:170-176) | `sync_tag: "*"`, `iteration: "@CurrentIteration"` and their comments | `layers` |
| `agentflow/config.py` | modify `AzureBoardsPolicy` (:508, :510) | `iteration = boards_sync.CURRENT_ITERATION`, `sync_tag = boards_sync.ALL_ITEMS` (it already imports `boards_sync`) | everyone |
| `agentflow/config_validate_hosts.py` | modify `boards_sync_lanes` (:600-626) | the engine-layer skips (C8) | `config_validate` |
| `agentflow/boards_sync.py` | add `empty_note` | `empty_note(policy: AzureBoardsPolicy) -> str` (C6), pure | `backlog` |
| `agentflow/backlog.py` | add `BOARDS_SYNC_OFF`, `_issues_note`; edit `_sync_boards` (:666-687) and `snapshot`'s `issues_note` (:1402) | C5, C6 | `dashboard`, views |
| `agentflow/doctor.py` | edit `_ado_boards_row` (:751-765) | C9 detail suffix | `doctor` CLI, dashboard |
| `agentflow/repo_context.py` | add `Stamp`, `config_stamp`, `load_stamped`, `reload_changed`; `RepoContext.stamp` / `failed_stamp`; `load_context` stamps | C2, C3, C4's rule | `dashboard` |
| `agentflow/dashboard.py` | add `DashboardServer.fresh`; call it in `do_*` dispatch (:1093), `refresh_once`, `refresh_round`; stamp in `user_saved` (:652) and the Settings save (:1441-1452); pass `boards=` (:1170, :1425) | C4, C7 wiring | `flow.py` |
| `agentflow/config_edit.py` | trim `_PROTECTED_KEYS` (:79-83); add `_BOARDS_SECTION`, `boards_section_on`; `boards=` on `_catalog`, `_field_index`, `_apply_form`, `form_fields`, `propose`; `_LITERAL_AT` skip at :542, :842 | C7 | `dashboard`, `flow.py` |
| `agentflow/tests/test_config_reload.py` | create | unit tests for the stamp and `reload_changed` | — |
| `agentflow/tests/test_dashboard_reload.py` | create | server-level reload tests (imports `dash`, `workspace_server`, `ws_repo`, `ws_root` from `test_dashboard`) | — |
| `agentflow/tests/test_config_edit_boards.py` | create | the Azure Boards Settings section | — |
| docs, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | modify | Design §7 | — |

`agentflow/dashboard_ui/board.js` needs no change. `board.js:820-821` shows `issues_note` whatever the cards, through `textContent`.

---

### Task 1: The new defaults and `validate`'s engine-layer skips

**Spec:** Design §1, §2; C1, C8; D1, D2, D9.

**Files:**
- Modify: `agentflow/defaults/config.yaml` (the `azure_boards` block), `agentflow/config.py:508,510`, `agentflow/config_validate_hosts.py:600-626`
- Test: `agentflow/tests/test_config.py` (beside `test_sync_tag_set_checks_lanes_and_module_lane`, ~:4657)
- Modify (fallout): every existing test that builds an Azure Boards config and means "sync off". Give it `sync_tag: ""` explicitly, in its pack patch or its `AzureBoardsPolicy(...)`, and change nothing else in it. Known so far: `test_config.py` `test_boards_new_defaults_load` and `test_boards_wrong_types_load_as_defaults` (both now expect `("", "", "@CurrentIteration", "*")`), the `quiet` case of `test_sync_tag_set_checks_lanes_and_module_lane`, and `test_doctor.py` `test_boards_row_without_a_sync_tag_runs_no_query`. Find the rest by running the Step 5 list.

**Interfaces:**
- Consumes: `layers.origin_of(origins, dotted) -> str | None`, `Config.layer_origins`, `boards_sync.CURRENT_ITERATION`, `boards_sync.ALL_ITEMS`.
- Produces: `AzureBoardsPolicy().sync_tag == "*"` and `AzureBoardsPolicy().iteration == "@CurrentIteration"`. Tasks 2, 3 and 6 rely on these.

- [x] **Step 1: Write the failing tests** (in `test_config.py`, using its `_boards_on`, `_integration_issues` and `tmp_cfg`)

```python
def test_boards_sync_defaults_are_every_item_in_the_current_iteration(tmp_cfg):
    assert (AzureBoardsPolicy().sync_tag, AzureBoardsPolicy().iteration) == ("*", "@CurrentIteration")
    cfg = load_config(tmp_cfg(_BOARDS))
    assert (cfg.azure_boards.sync_tag, cfg.azure_boards.iteration) == ("*", "@CurrentIteration")
    assert layers.origin_of(cfg.layer_origins, "azure_boards.sync_tag") == "engine"
    assert layers.origin_of(cfg.layer_origins, "azure_boards.iteration") == "engine"

def test_a_pack_that_turns_the_sync_off_keeps_it_off(tmp_cfg):
    cfg = load_config(tmp_cfg({**_BOARDS, "azure_boards": {"project": "Fabrikam", "sync_tag": "", "iteration": ""}}))
    assert (cfg.azure_boards.sync_tag, cfg.azure_boards.iteration) == ("", "")
    assert backlog.sync_on(cfg) is False

def test_engine_sync_tag_skips_the_module_lane_warning(tmp_cfg):
    patch = {"dashboard": {"backlog": {"module_lane": None}}}
    assert _integration_issues(_boards_on(tmp_cfg, patch), "azure_boards.sync_tag", "warning") == []
    assert len(_integration_issues(_boards_on(tmp_cfg, patch, sync_tag="*"), "azure_boards.sync_tag", "warning")) == 1

def test_engine_lane_map_entries_are_not_checked_with_the_engine_sync_tag(tmp_cfg):
    no_bug = {"lanes": <the fixture pack's lanes minus "bug">}  # build from load_config(tmp_cfg()).lanes
    quiet = _boards_on(tmp_cfg, no_bug)
    assert [i for i in quiet if i.path.startswith(("azure_boards.type_lanes", "azure_boards.tag_lanes"))] == []
    loud = _boards_on(tmp_cfg, no_bug, sync_tag="*")
    assert {i.path for i in loud if i.level == "warning"} >= {"azure_boards.type_lanes.Bug",
                                                              "azure_boards.tag_lanes.agentflow:review-finding"}
    own = _boards_on(tmp_cfg, no_bug, type_lanes={"Bug": "bug"})
    assert [i.path for i in own if i.level == "warning" and i.path.startswith("azure_boards.type_lanes")] == [
        "azure_boards.type_lanes.Bug"]

def test_a_pack_without_the_feature_lane_gets_the_sync_lane_error(tmp_cfg):
    found = _boards_on(tmp_cfg, {"lanes": <the fixture pack's lanes minus "feature">})
    assert len(_integration_issues(found, "issues.sync_lane", "error")) == 1

def test_a_dotted_lane_map_entry_keeps_its_warning(tmp_cfg):  # Review Focus 5
    found = _boards_on(tmp_cfg, tag_lanes={"a.b": "nowhere"})
    assert [i.path for i in found if i.level == "warning" and i.path.startswith("azure_boards.tag_lanes")] == [
        "azure_boards.tag_lanes.a.b"]
```

The `<...>` lane lists are the only placeholders. Derive them in the test from the fixture pack (`load_config(tmp_cfg()).lanes`), and keep whatever form the `lanes:` key takes in that pack. If removing `bug` or `feature` from the lanes makes some other check fail (a phase or `route` that names the lane), filter the assertions to the `azure_boards.*` / `issues.sync_lane` paths. Don't patch more of the pack.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py -k "boards_sync_defaults or turns_the_sync_off or engine_sync_tag or engine_lane_map or feature_lane_gets or dotted_lane_map" --import-mode=prepend -q`
Expected: FAIL. The defaults are `""`, and the module_lane / lane-map warnings fire.

- [x] **Step 3: Implement**

- `defaults/config.yaml`: `sync_tag: "*"` (comment: `"*"`, the default: every item of these types; `""` turns the sync off; a tag syncs the items with it) and `iteration: "@CurrentIteration"` (comment: the team's current sprint; `""` for every iteration; or an iteration path).
- `config.py` `AzureBoardsPolicy`: `iteration: str = boards_sync.CURRENT_ITERATION` and `sync_tag: str = boards_sync.ALL_ITEMS`, with the comments updated.
- `config_validate_hosts.boards_sync_lanes`: compute `engine_tag = layers.origin_of(cfg.layer_origins, "azure_boards.sync_tag") == "engine"` once. Skip the per-entry warning when `engine_tag and layers.origin_of(cfg.layer_origins, f"azure_boards.{key}.{name}") == "engine"`. A skipped entry adds nothing to `targets`. When `module_lane` is not set, skip only the `add("warning", ...)` when `engine_tag`, and keep the `return`. The `issues.sync_lane` error is unchanged.

- [x] **Step 4: Run the new tests and see them pass** (the Step 2 command). Expected: PASS.

- [x] **Step 5: Fix the fallout in the Boards test files, then run them**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py agentflow/tests/test_doctor.py agentflow/tests/test_backlog_boards.py agentflow/tests/test_boards_sync.py agentflow/tests/test_azure_boards_run.py agentflow/tests/test_claims_boards.py agentflow/tests/test_tracker_azure.py agentflow/tests/test_finding_boards_run.py agentflow/tests/test_mixed_workspace.py agentflow/tests/test_azure_lane.py agentflow/tests/test_backlog_import.py agentflow/tests/test_integrations.py agentflow/tests/test_integrations_run.py agentflow/tests/test_switches.py agentflow/tests/test_explain_golden.py agentflow/tests/test_plug_and_play.py --import-mode=prepend -q`
Expected: PASS. A test that fails because the sync is now on gets `sync_tag: ""`. A test that fails for any other reason is a real regression: stop and debug it.

- [x] **Step 6: Check the CLI**

Run: `bin/agentflow validate`. Expected: `0 warnings`.
Run: `bin/agentflow config show --effective azure_boards`. Expected: `sync_tag` `"*"` and `iteration` `"@CurrentIteration"`, layer `engine`.

- [x] **Step 7: Lint**, `uvx ruff@0.17.4 check .`, then commit ("Default the Azure Boards sync to every item in the current iteration").

**Depends on:** none

---

### Task 2: The Board's "sync is off" and empty-sync notes

**Spec:** Design §4; C5, C6; D4, D7.

**Files:**
- Modify: `agentflow/boards_sync.py` (add `empty_note` after `cache_key`), `agentflow/backlog.py` (`BOARDS_SYNC_OFF` beside the other module constants; `_issues_note`; `_sync_boards` :679-687; `snapshot` :1402)
- Test: `agentflow/tests/test_boards_sync.py`, `agentflow/tests/test_backlog_boards.py` (its `ado`, `rig`, `flow_repo` fixtures)

**Interfaces:**
- Consumes: `AzureBoardsPolicy` (Task 1 defaults), `integrations_run.azure_off(cfg)`, `backlog._boards(cfg)`.
- Produces: `boards_sync.empty_note(policy: AzureBoardsPolicy) -> str`. `backlog.BOARDS_SYNC_OFF: str`. `backlog._issues_note(cfg: Config, state: dict) -> str`, the payload's `issues_note` rule.

- [x] **Step 1: Write the failing tests**

In `test_boards_sync.py`:

```python
@pytest.mark.parametrize("iteration, team, tag, note", [
    ("@CurrentIteration", "Core", "*", "no work items in the current iteration of team 'Core'"),
    ("@CurrentIteration", "", "*", "no work items in the current iteration of the project's default team"),
    ("Fab\\Sprint 1", "", "*", "no work items in iteration 'Fab\\\\Sprint 1'"),
    ("", "", "*", "no work items in any iteration"),
    ("", "", "ready", "no work items tagged 'ready' in any iteration"),
])
def test_empty_note_follows_the_settings(iteration, team, tag, note):
    assert boards_sync.empty_note(policy(iteration=iteration, team=team, sync_tag=tag)) == note
```

The `'...'` quoting is Python's `repr` (`{!r}`), so a backslash in a path is doubled, as in the third row.

In `test_backlog_boards.py`:

```python
def test_sync_off_note_on_boards_with_azure_on(flow_repo, ado, monkeypatch):
    # rig with sync_tag "" -> backlog.snapshot(cfg, repo)["issues_note"] == backlog.BOARDS_SYNC_OFF
def test_no_sync_off_note_with_azure_off_or_on_github(flow_repo, ado, monkeypatch):
    # same pack with Azure DevOps off -> ""; the plain GitHub flow_repo.cfg with issues.sync_label "" -> ""
def test_an_empty_sync_stores_the_empty_note(flow_repo, ado, monkeypatch):
    # ado serves no items; backlog.sync_issues(cfg, repo) returns and stores
    # "no work items in the current iteration of the project's default team"
    # (the defaults); snapshot()["issues_note"] equals it; backlog_state.json holds it, never BOARDS_SYNC_OFF
def test_a_failed_sync_gets_no_empty_note(flow_repo, ado, monkeypatch):
    # ado refuses the WIQL -> the note starts with "Azure Boards not updated: " and has no "no work items"
def test_refresh_reply_is_unchanged_while_the_sync_is_off(...):
    # sync_tag "" -> backlog.sync_issues(cfg, repo) == ""
```

`BOARDS_SYNC_OFF` is exactly `'Azure Boards sync is off: set azure_boards.sync_tag in Settings ("*" for every work item).'`.

- [x] **Step 2: Run and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_boards_sync.py agentflow/tests/test_backlog_boards.py --import-mode=prepend -q`
Expected: FAIL (`empty_note` / `BOARDS_SYNC_OFF` not defined).

- [x] **Step 3: Implement**

- `empty_note`: `what = "work items" if policy.sync_tag == ALL_ITEMS else f"work items tagged {policy.sync_tag!r}"`. The `where` part follows the table in Design §4, chosen by `iteration == CURRENT_ITERATION`, then `== ""`, else a path. Return `f"no {what} in {where}"`.
- `_sync_boards`: after a successful `tracker_azure.sync`, when `entries == []`, set `note = "; ".join(p for p in (boards_sync.empty_note(cfg.azure_boards), note) if p)` before `_save_state` and the return.
- `_issues_note(cfg, state)`: return `BOARDS_SYNC_OFF` when `_boards(cfg) and not integrations_run.azure_off(cfg) and cfg.azure_boards.sync_tag == ""`. Otherwise return `state.get("issues_note") or "" if sync_on(cfg) else ""`, today's expression. `snapshot` uses it at :1402.

- [x] **Step 4: Run the Step 2 command.** Expected: PASS.
- [x] **Step 5: Lint**, then commit ("Say on the Board when the Azure Boards sync is off or found nothing").

**Depends on:** Task 1

---

### Task 3: `doctor`'s `ado boards` row says when the sync is off

**Spec:** Design §5; C9; D6.

**Files:**
- Modify: `agentflow/doctor.py:751-765` (`_ado_boards_row`)
- Test: `agentflow/tests/test_doctor.py` (`_boards_row` helper, :1511)

**Interfaces:**
- Consumes: Task 1's defaults.
- Produces: none.

- [ ] **Step 1: Write the failing tests**

```python
def test_boards_row_without_a_sync_tag_runs_no_query(tmp_cfg, repo, ado):  # existing test, now with sync_tag=""
    row = _boards_row(tmp_cfg, repo, ado, sync_tag="")
    assert row == Check("ado boards", "ok",
                        '4 work item types read; the Backlog sync is off (azure_boards.sync_tag is "")')
    # its two existing request assertions stay

def test_boards_row_with_the_default_sync_runs_the_query(tmp_cfg, repo, ado):
    row = _boards_row(tmp_cfg, repo, ado)
    assert row == Check("ado boards", "ok", "4 work item types read; the sync query runs")
    assert ado.board.queries[-1] == boards_sync.wiql(AzureBoardsPolicy(), "Fabrikam", ["Closed"])
```

- [ ] **Step 2: Run them**, `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor.py -k boards_row --import-mode=prepend -q`. Expected: the first FAILS (no suffix).
- [ ] **Step 3: Implement.** In `_ado_boards_row`, add `else: detail += '; the Backlog sync is off (azure_boards.sync_tag is "")'` to the final `if policy.sync_tag:` block. Leave the status and the cases that write the row unchanged. Update the docstring and the module docstring (:6) where they say the query runs "with `azure_boards.sync_tag`".
- [ ] **Step 4: Run the whole file**, `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor.py --import-mode=prepend -q`. Expected: PASS.
- [ ] **Step 5: Lint**, then commit ("Say in doctor's ado boards row when the Backlog sync is off").

**Depends on:** Task 1

---

### Task 4: The config stamp and the reload rule in `repo_context`

**Spec:** Design §3 (Stamp, State on the context, The check); C2, C3, C4; D5.

**Files:**
- Modify: `agentflow/repo_context.py` (`RepoContext` :34-45, `load_context` :64-81, new functions after `single_context`)
- Create: `agentflow/tests/test_config_reload.py`

**Interfaces:**
- Consumes: `layers.user_config_path()`, `layers.MAX_CONFIG_BYTES`, `load_config`, `pack.PACK_DIR`, `pack.pack_config`.
- Produces (Task 5 uses these):
  - `Stamp = tuple[str, str]` (module-level alias).
  - `RepoContext.stamp: Stamp | None = None` and `RepoContext.failed_stamp: Stamp | None = None`, added after `runs`.
  - `config_stamp(config: Path) -> Stamp` (C2). Never raises.
  - `load_stamped(config: Path) -> tuple[Config, Stamp]`. It takes `config_stamp(config)` first, then calls `load_config(config)`. It raises what `load_config` raises.
  - `reload_changed(ctx: RepoContext, lock: threading.Lock, current: Callable[[], RepoContext | None]) -> str | None`. This is the whole check of Design §3. It returns the one-line failure reason when a **new** stamp failed to load, so the caller logs it, and `None` otherwise. `current` is called under `lock` and returns the snapshot's context for `ctx.id` now. The function never raises and never changes `state`, `error` or `runs`.
  - `load_context` stores `stamp` on the live context it returns. The symlink reason text moves into a helper `_symlink_reason(repo: Path) -> str | None` that both `load_context` and `reload_changed` use.

`reload_changed`'s rule:

```
if ctx.state != "live" or ctx.cfg is None: return None
path = Path(ctx.cfg.path); seen = config_stamp(path)
if seen in (ctx.stamp, ctx.failed_stamp): return None
with lock:
    if seen in (ctx.stamp, ctx.failed_stamp): return None    # another thread got here first
    try:
        if ctx.runs is not None and (why := _symlink_reason(ctx.repo)): raise ConfigError(why)
        cfg, stamp = load_stamped(path)
    except Exception as exc:
        ctx.failed_stamp = seen; return _one_line(exc)
    for target in {id(c): c for c in (ctx, current()) if c is not None and c.state == "live"}.values():
        target.cfg, target.stamp, target.failed_stamp = cfg, stamp, None
    return None
```

The symlink refusal raises inside the `try` so that it goes through the same `except` and is logged once per stamp. Wrap the whole function so that nothing escapes, not even from `config_stamp`. Don't use `replace` here: set the fields on the live objects, as the Settings save does.

- [ ] **Step 1: Write the failing tests** in `test_config_reload.py`. Reuse `write_pack` and `ref_of` from `test_repo_context`. Each test sets `XDG_CONFIG_HOME` to a tmp dir with `monkeypatch`.

```python
def test_config_stamp_hashes_both_files_and_is_empty_for_a_missing_one(tmp_path, monkeypatch):
    # pack bytes b"a" -> stamp[0] == sha256(b"a").hexdigest(); no user file -> stamp[1] == ""
    # a pack path that is a directory -> stamp[0] == ""  (OSError); never raises
def test_config_stamp_reads_at_most_max_config_bytes_plus_one(tmp_path, monkeypatch):
    # two files that share the first MAX_CONFIG_BYTES + 1 bytes and differ after -> equal stamps
def test_load_context_records_the_stamp(tmp_path):
    ctx = load_context(ref_of(repo)); assert ctx.stamp == config_stamp(pack.pack_config(repo)) and ctx.failed_stamp is None
def test_single_context_has_no_stamp(...):  # stamp is None; the first reload_changed loads once
def test_unchanged_files_keep_the_same_cfg_object(...):  # reload_changed(...) is None and ctx.cfg is the same object
def test_a_pack_edit_loads_the_new_cfg_and_stamp(...):   # edit a value -> ctx.cfg has it, ctx.stamp == config_stamp(...)
def test_a_user_file_edit_loads_the_new_cfg(...):        # write a user key the pack reads -> new cfg
def test_a_broken_edit_keeps_the_cfg_and_reports_once(...):
    # first call returns a reason; second call returns None; ctx.cfg unchanged; ctx.state == "live"
    # a second, different broken edit returns a reason again; a fixed edit loads and clears failed_stamp
def test_a_deleted_pack_keeps_the_old_cfg_and_logs_once(...):        # Review Focus 2
def test_an_edit_during_the_load_is_loaded_on_the_next_check(...):   # Review Focus 1
    # monkeypatch repo_context.load_config to write the file again before delegating to the real one;
    # the next reload_changed loads again and ends with the final text's value
def test_a_stamp_is_loaded_once_when_another_thread_loaded_it_first(...):  # Review Focus 3
    # count load_config calls; call reload_changed on the same ctx twice after one edit -> 1 call
    # and with `current` returning a different live object: both objects get the new cfg
def test_a_symlinked_agentflow_is_refused_on_reload_for_a_workspace_context(...):  # security
    # workspace ctx (runs set); replace .agentflow with a symlink to another pack -> a reason naming "is a symlink";
    # ctx.cfg unchanged; the other pack's config.yaml is never opened (monkeypatch load_config to fail the test)
def test_reload_changed_never_touches_state_error_or_runs(...): # also: non-live ctx or cfg None -> None, no load
```

- [ ] **Step 2: Run and see them fail**, `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_reload.py --import-mode=prepend -q`. Expected: FAIL (import error).
- [ ] **Step 3: Implement** the Interfaces above in `repo_context.py`. Read with `path.open("rb")` and `read(layers.MAX_CONFIG_BYTES + 1)`, as `layers.read_config_text` does, and catch `OSError` per file. Update the module docstring with one sentence on the stamp.
- [ ] **Step 4: Run the new file and `test_repo_context.py`.** Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_reload.py agentflow/tests/test_repo_context.py --import-mode=prepend -q`. Expected: PASS.
- [ ] **Step 5: Lint**, then commit ("Stamp a repository context's config so a changed file can be loaded again").

**Depends on:** none

---

### Task 5: The dashboard checks the stamp before each request and background round

**Spec:** Design §3 (Callers, Single-repository servers too, What is not reloaded); C3, C4.

**Files:**
- Modify: `agentflow/dashboard.py`: add `DashboardServer.fresh` after `live_contexts` (:585). Call it in the dispatch (:1083-1093), in `refresh_once` (:836) and in `refresh_round` (:847). In `user_saved` (:648-652) and the Settings save (:1441-1452), use `repo_context.load_stamped` and store `stamp` with `failed_stamp = None`.
- Create: `agentflow/tests/test_dashboard_reload.py`

**Interfaces:**
- Consumes: `repo_context.reload_changed`, `repo_context.load_stamped` (Task 4).
- Produces: `DashboardServer.fresh(self, ctx: RepoContext) -> None`. It calls `repo_context.reload_changed(ctx, self._scan_lock, lambda: self.snap.repos.get(ctx.id))`. When that returns a reason, it writes `f"dashboard: {doctor.printable(ctx.name)}: could not reload its config: {doctor.printable(reason)}\n"` to stderr. It never raises (`except Exception` around the call).

Call sites:
- Dispatch: right before `self._ctx = ctx`. When `ctx is not None`, call `self.server.fresh(ctx)`. When `ctx` is `None` (a workspace route), call it for each context in `self.server.live_contexts(snap)`. A refused request returns before this point, and `USER_ROUTES` return earlier, so neither loads. `/api/info` with a default context is included.
- `refresh_once`: `server.fresh(ctx)` inside the `usable(ctx)` branch, before `_refresh(snap, ctx)`. Do the same in `refresh_round`. `_refresh` keeps its signature.

- [ ] **Step 1: Write the failing tests** in `test_dashboard_reload.py`. Import the `dash` fixture, `workspace_server`, `ws_repo`, `ws_root` and the request helpers from `test_dashboard`, as `test_config_edit.py` does.

```python
def test_single_repo_request_keeps_cfg_while_unchanged(dash):     # GET /api/info twice -> same cfg object
def test_single_repo_hand_edit_is_used_by_the_next_request(dash):  # edit config.yaml (a value /api/config shows) -> next GET shows it
def test_single_repo_hand_edit_is_used_by_the_next_round(dash, monkeypatch):
    # edit; refresh_once(dash.server) with dashboard._refresh monkeypatched to record ctx.cfg -> the new value
def test_user_file_edit_is_used_by_the_next_request(dash):
def test_broken_edit_logs_one_line_over_requests_and_rounds(dash, capsys):
    # 3 requests + 2 refresh_once -> exactly one stderr line "dashboard: <name>: could not reload its config: ..."
    # every reply has its usual status; a second, different broken edit -> a second line; a fixed edit loads
def test_settings_save_sets_the_stamp_so_the_next_request_loads_nothing(dash, monkeypatch):
    # POST /api/config/save; then count repo_context.load_config calls over one GET -> 0
def test_refused_and_user_routes_load_nothing(dash, monkeypatch):
    # after an edit: a 404 /api/repos/<unknown id>/info and GET dashboard.USER_ROUTES[0] -> 0 load_config calls
def test_workspace_route_and_rounds_reload_each_repository(ws_root, ...):
    # two repos; edit both packs; GET /api/inbox (several repos -> workspace route) -> both contexts hold new cfgs;
    # edit again; refresh_round(server) -> both reloaded before _refresh
def test_workspace_user_file_breakage_logs_once_per_repository(ws_root, capsys):  # Review Focus 4
    # break the user file's YAML; two requests -> one line per repository; both keep cfg and stay live;
    # mend it -> both load
```

Write the bodies with the existing helpers (`dash.get`, `dash.post`, `payload`, the token header). Each edit changes a key whose effect shows in a response or on `ctx.cfg`, such as `defaults.step_timeout_min`.

- [ ] **Step 2: Run and see them fail**, `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_reload.py --import-mode=prepend -q`. Expected: FAIL (the edit is not seen, and `fresh` is missing).
- [ ] **Step 3: Implement** the method and the call sites above. In `user_saved` and the Settings save, swap `load_config(path)` for `cfg, stamp = repo_context.load_stamped(path)` and store `stamp`, with `failed_stamp = None`, wherever `cfg` is stored. Keep the existing exception handling.
- [ ] **Step 4: Run the new file and the dashboard regressions.** Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_reload.py agentflow/tests/test_dashboard.py agentflow/tests/test_config_edit.py agentflow/tests/test_workspace_view.py agentflow/tests/test_mixed_workspace.py --import-mode=prepend -q`. Expected: PASS.
- [ ] **Step 5: Lint**, then commit ("Load a repository's config again in the dashboard when its file or the user file changed").

**Depends on:** Task 4

---

### Task 6: The Azure Boards section in Settings

**Spec:** Design §6; C7; D3, D8. Boundaries (the save path of `state_on_start` and `complete_on_merge`).

**Files:**
- Modify: `agentflow/config_edit.py`. Change `_PROTECTED_KEYS` at :79-83 to keep only `azure_boards.project` and `azure_boards.in_progress_tag`. Add `_BOARDS_SECTION` next to `_SECTIONS` and `boards_section_on` next to `form_fields`. Thread `boards` through `_catalog` (:452), `form_fields` (:517), `_field_index` (:555), `propose` (:653) and `_apply_form` (:816). Add the `_LITERAL_AT` skip at :542 and :842.
- Modify: `agentflow/dashboard.py:1170` and `:1425`: pass `boards=config_edit.boards_section_on(self._ctx.cfg)` and `boards=config_edit.boards_section_on(ctx.cfg)`.
- Modify: `agentflow/tests/test_config_edit.py`. Set `AZURE_BOARDS_KEYS` to `("project", "in_progress_tag")` (the `x` value and the protected assertions still hold), and delete `test_finding_type_is_protected`. `test_playbook_lists_the_azure_boards_keys` then needs its own 13-key tuple, so move the full list into it.
- Modify: `agentflow/tests/test_invariants.py:602`: `config_edit.form_fields(tmp_cfg(), boards=True)`.
- Modify: `docs/agentflow-playbook.md` §14 (:886-898). Drop "Protected: edit it in YAML." from the 11 keys' lines and keep it on `project` and `in_progress_tag`. Change the `sync_tag` and `iteration` lines' defaults to `"*"` and `"@CurrentIteration"`. `test_invariants.py` reads §14 together with the protection, so those docs change in this task.
- Create: `agentflow/tests/test_config_edit_boards.py`

**Interfaces:**
- Consumes: Task 1's `iteration` default (`@CurrentIteration`), `config._LITERAL_AT`, Task 5's `fresh` (it runs before the route, so `ctx.cfg` is current).
- Produces:
  - `config_edit.boards_section_on(cfg: Config) -> bool`, which is `bool(cfg.switches.azure_devops and cfg.hosts.tracker == "azure_boards")`. Export it in `__all__`.
  - `form_fields(path: Path, *, boards: bool = False) -> dict`
  - `propose(path, base_sha256, *, changes=None, text=None, repo=None, boards: bool = False) -> Proposal`
  - `_catalog(raw: dict, *, boards: bool = False)`, `_field_index(lay, *, boards: bool = False)`, `_apply_form(text, changes, path, *, boards: bool = False)`
  - `_BOARDS_SECTION`: `("Azure Boards", "Which Azure Boards work items the Backlog shows, and what a run does to its work item.", rows)`, with the 11 rows of the Design §6 table in that order, keys `("azure_boards", <key>)`, labels and kinds exactly as in the table (`text` rows that say `allow_empty` get `"allow_empty": True`, and the `map` rows get `"value_kind": "text"`). `_catalog` yields it right after the "Issues" section when `boards` is true. It is not in `_SECTIONS`, so `_PACK_FIELDS` and Your settings don't change.
  - The `@` checks: a value `v` at `key` is a reference unless `v in config._LITERAL_AT.get(".".join(key), ())`.

- [ ] **Step 1: Write the failing tests** in `test_config_edit_boards.py`. Build a Boards pack with the shipped config's text plus `tracker: {kind: azure_boards}` and `azure_boards: {project: Fabrikam}`, and a user file with Azure DevOps on, as `test_config.py`'s `_user(azure=True)` does. Copy that helper, or import it.

```python
BOARDS_FIELDS = ("sync_tag", "iteration", "team", "area_path", "types", "type_lanes", "tag_lanes", "epic_types",
                 "state_on_start", "complete_on_merge", "finding_type")

def test_only_project_and_in_progress_tag_stay_protected():
    assert [k for k in config_edit._PROTECTED_KEYS if k.startswith("azure_boards.")] == [
        "azure_boards.project", "azure_boards.in_progress_tag"]

def test_boards_section_follows_the_flag(boards_pack):
    titles = lambda f: [s["title"] for s in f["sections"]]
    on, off = config_edit.form_fields(boards_pack, boards=True), config_edit.form_fields(boards_pack)
    assert "Azure Boards" in titles(on) and "Azure Boards" not in titles(off)
    keys = [f["key"][1] for s in on["sections"] if s["title"] == "Azure Boards" for f in s["fields"]]
    assert keys == list(BOARDS_FIELDS)
    assert titles(on).index("Azure Boards") == titles(on).index("Issues") + 1   # within its group, if _arrange regroups

def test_iteration_default_is_shown_and_editable(boards_pack):
    field = <the azure_boards.iteration field of form_fields(boards_pack, boards=True)>
    assert field["value"] == "@CurrentIteration" and not field.get("readonly")
    for value in ("Fabrikam\\Sprint 1", "", "@CurrentIteration"):
        assert not _form(boards_pack, (["azure_boards", "iteration"], value), boards=True).errors

def test_another_at_value_stays_a_reference(...):  # a pack key holding "@lanes"-style text is still readonly / Refused

@pytest.mark.parametrize("key, good, bad", [
    ("sync_tag", "ready", "a;b"), ("iteration", "Fabrikam\\Sprint 2", "a\nb"), ("team", "Core", "a--b"),
    ("area_path", "Fabrikam\\Web", "a\nb"), ("types", ["Bug"], []), ("type_lanes", {"Task": "feature"}, {"Bug": 3}),
    ("tag_lanes", {"urgent": "bug"}, {"a;b": "bug"}), ("epic_types", ["Epic"], ["a\nb"]),
    ("state_on_start", "Active", "a\nb"), ("complete_on_merge", False, "yes"), ("finding_type", "Task", "a\nb"),
])
def test_each_boards_field_saves_and_a_bad_value_is_refused(boards_pack, key, good, bad):
    good_p = _form(boards_pack, (["azure_boards", key], good), boards=True)
    assert not good_p.errors
    config_edit.save(boards_pack, good_p)
    assert getattr(load_config(boards_pack).azure_boards, key) == <good as the policy stores it (tuple for a list)>
    assert _refused_or_invalid(boards_pack, (["azure_boards", key], bad))
    # helper: True when _form(..., boards=True) raises Refused/EditError (the field's kind check) or has .errors (validate)

def test_the_section_is_absent_and_refused_for_a_github_tracker_and_with_azure_off(...):
    # GitHub tracker pack: boards_section_on(load_config(p)) is False; Azure off: False;
    # form change to azure_boards.sync_tag with boards=False -> Refused("... is not a setting this page can change; use the YAML tab")

def test_yaml_tab_can_change_an_unprotected_boards_key(boards_pack):   # text=... + "azure_boards: {sync_tag: ready}" previews with no Refused

def test_dashboard_settings_shows_the_section_only_on_a_boards_repository(dash, ...):
    # GET /api/config on the GitHub dash -> no "Azure Boards" section;
    # write the Boards pack + Azure user file, GET again (fresh reloads) -> the section is there
def test_dashboard_save_takes_the_flag_from_the_loaded_config_not_the_text(dash, ...):  # security
    # on the GitHub dash, POST /api/config/preview with changes [{key: [azure_boards, sync_tag], value: "x"}] -> 400 Refused;
    # a valid save of azure_boards.state_on_start on a Boards dash (token + CSRF as every save) -> 200, the pack
    # holds it, and the next request's ctx.cfg.azure_boards.state_on_start has it
```

The `<...>` spots tell the implementer which value to assert. They are the only open shapes. The bad values are examples: pick ones that `validate` (`boards_sync_keys`, `boards_keys`, `boards_finding_type`) or the field's kind check refuses, and assert whichever of the two the code gives.

- [ ] **Step 2: Run and see them fail**, `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit_boards.py --import-mode=prepend -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the Interfaces above and the playbook §14 edit.
- [ ] **Step 4: Run the Settings, invariant and dashboard tests.** Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit_boards.py agentflow/tests/test_config_edit.py agentflow/tests/test_invariants.py agentflow/tests/test_dashboard_reload.py agentflow/tests/test_dashboard_js.py --import-mode=prepend -q`. Expected: PASS.
- [ ] **Step 5: Lint**, then commit ("Add an Azure Boards section to Settings on Boards repositories").

**Depends on:** Task 1, Task 5

---

### Task 7: Docs, changelog and version

**Spec:** Design §7; Success criteria.

**Files:**
- Modify: `docs/feature-map.md`. In the `settings` entry, name the Azure Boards section, and say a hand edit to the pack or user file takes effect on the next refresh. In the entry for synced work items (`issue-cards`, or `board` if that is the one), say a Boards repository syncs the current iteration by default, and name the "sync is off" and empty-iteration notes. Feature ids stay.
- Modify: `docs/agentflow-playbook.md`. §8 (~:302): the Boards sync is on by default, plus the two notes. §13 (~:776): the `ado boards` row runs the query unless `sync_tag` is `""`, and says when the sync is off. ~:2239: only `project` and `in_progress_tag` stay protected. §12: a troubleshooting entry for an empty Board on Azure Boards (check the note, then `sync_tag`, `iteration`, `team`). Also remove every place that says a dashboard needs a restart after a hand edit (`grep -n -i restart docs/agentflow-playbook.md`). §14 was done in Task 6.
- Modify: `ARCHITECTURES.md` §5: the `dashboard.py` and `repo_context.py` rows say a context's config is loaded again when its stamp (the pack file's and the user file's SHA-256) changes.
- Modify: `CHANGELOG.md` under `## [Unreleased]`. `Changed`: the Boards sync defaults to `sync_tag: "*"` and `iteration: "@CurrentIteration"`, which changes behaviour for Boards packs that never set them; a Boards pack whose `lanes` lack `feature` now gets the `issues.sync_lane` error from `validate`. `Changed`: a dashboard loads a hand-edited pack or user file again on the next refresh. `Added`: the Azure Boards Settings section (11 fields), and the Board's "sync is off" and empty-sync notes.
- Version: `pyproject.toml` `version` and `agentflow/pack.py` `ENGINE_VERSION` both go to `3.78`, or to the next minor past `main`'s if `main` has moved on (`git show origin/main:pyproject.toml | grep '^version'`). Rename `## [Unreleased]` to `## [3.78] - <today>` and add an empty `## [Unreleased]` above it. Editing `pack.py` puts this change on the security overlay's path. Touch only the version line.

**Interfaces:** none.

- [ ] **Step 1: Make the doc edits above.**
- [ ] **Step 2: Run the doc and packaging checks.** Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_feature_map.py agentflow/tests/test_invariants.py agentflow/tests/test_portability.py agentflow/tests/test_explain_golden.py --import-mode=prepend -q`. Expected: PASS.
- [ ] **Step 3: Run the CLI and lint checks.** `bin/agentflow validate` prints `0 warnings`, and `uvx ruff@0.17.4 check .` prints `All checks passed!`.
- [ ] **Step 4: Commit** ("Document the Azure Boards defaults, the config reload and the Boards settings, and bump the version to 3.78").

**Depends on:** Task 1, Task 2, Task 3, Task 4, Task 5, Task 6
