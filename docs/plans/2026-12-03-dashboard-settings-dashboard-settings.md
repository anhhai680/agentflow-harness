# Dashboard Settings SU1: the catalog Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give the Settings API what the new page needs, following the approved contracts (spec §4.13). That means:
- the response's `groups`;
- each section's `id`, `group` and `layout`, in display order;
- the Phases table's `row` and `column`;
- each pack field's `inherited`, `inherited_source` and `pack_value`;
- a `null` change that removes a pack line, so the value below the pack applies again.

The page itself does not change in this slice, except that a new **Backlog** section is split out of **Dashboard**.

**Architecture:** Everything lives in `agentflow/config_edit.py`.
- The section catalogs (`_SECTIONS`, `_catalog`, `_USER_SECTIONS`, `_user_catalog`) gain groups and ids as plain data.
- `form_fields` and `user_form_fields` arrange their returned sections into display order and stamp `id` and `group`.
- `_Layers` keeps the origins of the layers below the pack, and the merged config without the user file.
- `_apply_changes` applies the spec's four-row `null` rule.
- The dashboard routes already return `form_fields` and `user_form_fields` unchanged, so the new keys reach `/api/config` and `/api/user-config` with no change to the routes. The current page ignores the keys it doesn't know.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, pytest (`uv run --no-project --with pyyaml --with pytest`).

**Spec:** `docs/specs/agentflow-dashboard-settings-proposal.md` (approved): §4.2 groups, §4.6 table layout, §4.11 API changes, §4.13 Contracts (the binding shapes), §7 SU1 tests, §8 slice SU1, Decisions D1, D2, D9, D11, D14, and Verification SU1.

**Supersedes** `docs/plans/2026-12-03-agentflow-harness-settings-su1-catalog.md`, which was written before §4.13. That plan uses private `GROUPS`/`_section_id`, takes the pack's own value as `pack_value`, uses one refusal message and has no `row`/`column`. This plan follows §4.13 wherever the two differ.

## Global Constraints

- **Dependencies:** engine dependencies stay stdlib + `pyyaml>=6`. Add no new import.
- **No new keys:** no new config key, and no change to `_PROTECTED_KEYS`, `PROTECTED`, `AGENT_FREE_KEYS` or `USER_FIELD_KEYS`. So the four companions of a config key (Settings field, `validate`, `test_config_edit.py`, playbook §14) do not apply.
- **No project strings in the engine:** group and section titles are generic (`test_portability.py`).
- **Golden files:** `agentflow/tests/fixtures/explain/*.txt` stay byte-identical.
- **The spec's routes, models and interfaces are approved.** If a step seems to need a route, a response key or a public name the spec does not have, stop and report it; don't add one.
- **Group ids and titles, exactly** (§4.13):
  - Repository: `runs` "Runs", `agents` "Agents and models", `approvals` "Approvals and autonomy", `throughput` "Throughput", `memory` "Memory and graph", `github` "GitHub", `dashboard` "Dashboard and backlog".
  - Your settings: `workspace` "Workspace", `runs` "Runs", `models` "Models", `dashboard` "Dashboard".
- **The table columns, exactly:** `"A human approves"`, `"Resolver first"`, `"Model (by role)"`.
- **The two refusal texts, exactly** (each a 400 through `EditError`):
  - `nothing below the pack sets <dotted key>; give it a value`
  - `<dotted key> is not in the pack; there is no line to remove`
- **In a run, the runner commits.** No step creates a branch, commits or pushes. Each task ends with the tests and the lint; the runner commits the task.
- **Lint:** `uvx ruff@0.17.4 check .` prints `All checks passed!` at the end of every task.

## File Structure

| File | Responsibility | Interface added or changed | Imported by |
|---|---|---|---|
| `agentflow/config_edit.py` | The Settings page's model: catalogs, the form's answers, previews and saves for the pack and the user file | `_GROUPS`, `_USER_GROUPS`, `section_id`, `_RESERVED_IDS`, `_group_of`, `_arrange`, `_Layers.below_origins`, `_Layers.without_user`, `_below_source`, `_null_removal`, `_drop_emptied`. Changes to `_SECTIONS` (the Backlog split), `_catalog`, `form_fields`, `user_form_fields` and `_apply_changes` | `dashboard.py` (the `/api/config*` and `/api/user-config*` routes), `tests/test_config_edit.py`, `tests/test_dashboard.py` |
| `agentflow/tests/test_config_edit.py` | Unit tests of the catalog, the layers and the edits | New tests (below) | pytest |
| `agentflow/tests/test_dashboard.py` | Route tests | New route assertions for `groups`/`id`/`group` and a `null` preview | pytest |
| `docs/agentflow-playbook.md` | Operator docs | The Settings paragraph (line ~646, §14 intro) gains two sentences | readers |
| `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | The release | One `Added` line, and the version bumped one past `main` | `test_packaging.py` |
| `docs/plans/2026-12-03-agentflow-harness-settings-su1-catalog.md` | The superseded plan | A one-line "superseded by" note under its title | readers |

No new module or package. `dashboard.py` needs no change: the GET handlers serialise `form_fields(...)` and `user_form_fields(...)` whole. Task 1 Step 4 checks that.

## Review Focus

1. **Display order vs ids.** Ids are given *after* the sections are arranged and the empty ones dropped, so a duplicate's `-2` follows display order (§4.13). `protected` and `yaml` are never ids. Pinned in Task 1.
2. **Agent names that slug alike** (`my_agent` and `my-agent`) get `agent-my-agent` and `agent-my-agent-2`. Pinned in Task 1.
3. **`inherited` is present iff** the pack states the key **and** a layer below has it. It is reported even when it is `0`, `False`, `[]` or `null`, and it is raw (an `@` reference unresolved, a map whole). A pack that owns the workflow has nothing below for its phase keys. Pinned in Task 2.
4. **`pack_value` (D14)** is the engine + starter + pack value without the user file. It is set only for a field the user file overrides, and it is `null` only when no layer but the user's sets the key. Pinned in Task 2.
5. **The `null` rule keeps the check order** unknown → readonly → reference → value:
   - A protected key (`version`) is refused as not a setting.
   - A user-overridden field is refused as read-only.
   - An optional field keeps today's delete.
   - Removing the last key of a block removes the emptied block, in both the text and the expected data.
   - A value under an anchor another key aliases is refused and the file is untouched.

   Pinned in Task 3.
6. **The final parse-back check stays** (`yaml.safe_load(text) == expected`): a removal is never trusted without it.

---

### Task 1: Groups, section ids, display order, the Phases table and the Backlog section

**Depends on:** none

**Files:**
- Modify: `agentflow/config_edit.py`:
  - the `_SECTIONS` Dashboard entry (lines ~268-285);
  - `_catalog` (~359), `form_fields` (~421), `_USER_SECTIONS` (~984), `_user_catalog` (~1033) and `user_form_fields` (~1132).
- Test: `agentflow/tests/test_config_edit.py`, `agentflow/tests/test_dashboard.py`

**Interfaces:**
- Produces:
  - `_GROUPS: tuple[tuple[str, str, tuple[str, ...]], ...]`: `(group id, title, section titles)` in display order.
    - `("runs", "Runs", ("Run defaults", "Recovery", "Environment"))`
    - `("agents", "Agents and models", ("Effort", "Context"))`: every `Agent: <name>` section goes here by rule, before Effort.
    - `("approvals", "Approvals and autonomy", ("Autonomy", "Human in the loop", "Route"))`: Phases goes here by rule, first.
    - `("throughput", "Throughput", ("Parallel build", "Several runs at once", "Usage window"))`
    - `("memory", "Memory and graph", ("Memory", "Knowledge graph"))`
    - `("github", "GitHub", ("Issues", "CI", "Vulnerabilities"))`
    - `("dashboard", "Dashboard and backlog", ("Dashboard", "Backlog"))`
  - `_USER_GROUPS`, the same shape:
    - `("workspace", "Workspace", ("Workspace", "Across repositories"))`
    - `("runs", "Runs", ("Budgets", "Usage window", "Reminders"))`
    - `("models", "Models", ("Models",))`
    - `("dashboard", "Dashboard", ("Dashboard",))`
  - `section_id(title: str) -> str` (public, pure). It lowercases the title, turns each run of characters outside `[a-z0-9]` into `-`, and strips `-` at both ends. A title starting `Agent: ` gives `agent-` plus the slug of the name. Uniqueness is not its job.
  - `_RESERVED_IDS = frozenset({"protected", "yaml"})`.
  - `_group_of(title: str, groups) -> tuple[str, int]`: the group id and the section's rank for sorting.
    - In `_GROUPS`, `Agent: …` gives `("agents", -1)`, so agents come first and keep their catalog order (a stable sort), and `Phases` gives `("approvals", -1)`.
    - Otherwise it gives the group holding the title and the title's index there.
    - A title in no group raises `KeyError`. That is a bug, and the tests catch it.
  - `_arrange(sections: list[dict], groups) -> tuple[list[dict], list[dict]]`. It sorts `sections` stably by (the group's index in `groups`, rank), then stamps each one with `"group"` and an `"id"`.
    - The id is `section_id(title)`. If it is taken, or in `_RESERVED_IDS`, it gets `-2`, `-3`, … in display order.
    - It returns `(sections, [{"id", "title"} for each group that holds a section, in display order])`.
    - One call is one namespace, so the two scopes never share ids.
  - In `_catalog`, the Phases section gains `"layout": "table"`. Each phase field gains `"row": <phase name>` and a `"column"`: `"A human approves"` (needs_approval), `"Resolver first"` (resolve) or `"Model (by role)"` (model, map or text). `label` is unchanged.
  - `form_fields(path)` and `user_form_fields(...)` return `"groups"` and their `sections` through `_arrange`, after the field-less sections are dropped.
  - `/api/user-config` gains only `groups`, `id` and `group`: never `layout`, `row`, `column`, `inherited` or `pack_value`.

- [x] **Step 1: Write the failing tests** (in `test_config_edit.py`, beside the sparse-pack helpers `_sparse`, `_fields` and `_user_file`)

```python
def _group_titles(groups) -> dict[str, tuple[str, ...]]:
    return {gid: titles for gid, _, titles in groups}


def test_every_catalog_section_maps_to_exactly_one_group():
    for groups, sections in ((config_edit._GROUPS, config_edit._SECTIONS),
                             (config_edit._USER_GROUPS, config_edit._USER_SECTIONS)):
        listed = [t for _, _, titles in groups for t in titles]
        assert len(listed) == len(set(listed))                            # no title in two groups
        assert {title for title, _, _ in sections} == set(listed)         # every section, and nothing else
    assert config_edit._group_of("Agent: anything", config_edit._GROUPS)[0] == "agents"
    assert config_edit._group_of("Phases", config_edit._GROUPS)[0] == "approvals"


def test_sections_come_in_display_order_with_groups_and_unique_ids(shipped, sparse_repo):
    for path in (shipped, _sparse(sparse_repo)):
        data = config_edit.form_fields(path)
        ids = [s["id"] for s in data["sections"]]
        assert len(ids) == len(set(ids)) and not set(ids) & {"protected", "yaml"}
        order = [g for g, _, _ in config_edit._GROUPS]
        group_ids = [g["id"] for g in data["groups"]]
        assert group_ids == [g for g in order if g in group_ids]                    # display order, empty left out
        assert [s["group"] for s in data["sections"]] == sorted((s["group"] for s in data["sections"]), key=order.index)
        assert {s["group"] for s in data["sections"]} == set(group_ids)
        assert {g["title"] for g in data["groups"]} <= {t for _, t, _ in config_edit._GROUPS}
        for group in group_ids:                                                      # §10: at most 30 fields a group
            assert sum(len(s["fields"]) for s in data["sections"] if s["group"] == group) <= 30
    titles = [s["title"] for s in config_edit.form_fields(shipped)["sections"]]
    agents = [t for t in titles if t.startswith("Agent: ")]
    assert titles.index(agents[-1]) < titles.index("Effort") < titles.index("Context")
    assert titles.index("Phases") < titles.index("Autonomy") < titles.index("Human in the loop")


def test_section_ids_are_stable_slugs(shipped):
    ids = {s["title"]: s["id"] for s in config_edit.form_fields(shipped)["sections"]}
    assert ids["Run defaults"] == "run-defaults" and ids["Agent: claude"] == "agent-claude" and ids["CI"] == "ci"
    assert ids["Several runs at once"] == "several-runs-at-once" and ids["Human in the loop"] == "human-in-the-loop"
    assert config_edit.section_id("  Odd -- Title!  ") == "odd-title"
    assert config_edit.section_id("Agent: My_Agent") == "agent-my-agent"


def test_agent_names_that_slug_alike_and_reserved_ids_get_suffixes():
    sections = [{"title": "Agent: my_agent", "fields": [1]}, {"title": "Agent: my-agent", "fields": [1]}]
    arranged, _ = config_edit._arrange(sections, config_edit._GROUPS)
    assert [s["id"] for s in arranged] == ["agent-my-agent", "agent-my-agent-2"]
    groups = (("g", "G", ("Protected", "YAML")),)
    arranged, _ = config_edit._arrange([{"title": "Protected", "fields": [1]}, {"title": "YAML", "fields": [1]}], groups)
    assert [s["id"] for s in arranged] == ["protected-2", "yaml-2"]


def test_the_groups_hold_the_sections_the_spec_names(shipped):
    by = {s["title"]: s["group"] for s in config_edit.form_fields(shipped)["sections"]}
    assert by["Run defaults"] == by["Recovery"] == by["Environment"] == "runs"
    assert by["Agent: claude"] == by["Effort"] == by["Context"] == "agents"
    assert by["Phases"] == by["Autonomy"] == by["Human in the loop"] == "approvals"
    assert by["Parallel build"] == by["Several runs at once"] == by["Usage window"] == "throughput"
    assert by["Memory"] == by["Knowledge graph"] == "memory"
    assert by["Issues"] == by["CI"] == by["Vulnerabilities"] == "github"
    assert by["Dashboard"] == by["Backlog"] == "dashboard"


def test_backlog_keys_live_in_their_own_section(shipped):
    sections = {s["title"]: [tuple(f["key"]) for f in s["fields"]] for s in config_edit.form_fields(shipped)["sections"]}
    assert not [k for k in sections["Dashboard"] if k[0] == "backlog" or k[:2] == ("dashboard", "backlog")]
    assert {("dashboard", "backlog", "sync_base"), ("dashboard", "backlog", "module_lane"),
            ("dashboard", "backlog", "lane_labels"), ("backlog", "ignore_specs"), ("backlog", "claims"),
            ("backlog", "claim_ref"), ("backlog", "claim_stale_h")} <= set(sections["Backlog"])


def test_phases_are_a_table_with_rows_and_columns(shipped):
    sections = config_edit.form_fields(shipped)["sections"]
    layouts = {s["title"]: s.get("layout") for s in sections}
    assert layouts.pop("Phases") == "table" and set(layouts.values()) == {None}
    phases = next(s for s in sections if s["title"] == "Phases")["fields"]
    for f in phases:
        assert f["row"] == f["key"][1] and f["label"].startswith(f"{f['key'][1]}: ")      # label unchanged
        assert f["column"] == {"needs_approval": "A human approves", "resolve": "Resolver first",
                               "model": "Model (by role)"}[f["key"][2]]
    assert not [f for s in sections if s["title"] != "Phases" for f in s["fields"] if "row" in f or "column" in f]


def test_the_user_form_has_groups_ids_and_no_pack_only_keys():
    data = config_edit.user_form_fields()
    assert [g["id"] for g in data["groups"]] == [g for g, _, _ in config_edit._USER_GROUPS if g in
                                                 {s["group"] for s in data["sections"]}]
    by = {s["title"]: (s["id"], s["group"]) for s in data["sections"]}
    assert by["Across repositories"] == ("across-repositories", "workspace")
    assert by["Budgets"] == ("budgets", "runs") and by["Reminders"] == ("reminders", "runs")
    assert [s["title"] for s in data["sections"]][-1] == "Dashboard"                      # display order
    for s in data["sections"]:
        assert "layout" not in s
        assert not [f for f in s["fields"] if {"row", "column", "inherited", "inherited_source", "pack_value"} & set(f)]
```

And in `test_dashboard.py`, next to the other `/api/config` tests (or in `test_config_edit.py`, which already imports the `dash` fixture):

```python
def test_the_settings_routes_carry_groups_and_ids(dash):
    for route in ("/api/config", "/api/user-config"):
        status, _, body = dash.get(route)
        data = payload(body)
        assert status == 200 and data["groups"]
        assert all(s["id"] and s["group"] for s in data["sections"])
```

- [x] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py agentflow/tests/test_dashboard.py -k "group or ids or backlog_keys or table or slug" --import-mode=prepend -q`
Expected: FAIL (`AttributeError: module 'agentflow.config_edit' has no attribute '_GROUPS'`, `KeyError: 'id'`).

- [x] **Step 3: Implement**
  1. **Split the Dashboard entry of `_SECTIONS`.**
     - Dashboard keeps `dashboard.port`, `show_done_days`, `done_shown`, `board_refresh_s`, `artifact_max_kb`, `inbox_legacy`, `agents.show_exited_min` and `agents.idle_warn_min`, with its note unchanged.
     - A new entry, `("Backlog", "Where Backlog cards come from, and claims on origin.", [...])`, goes right after it. It takes the three `dashboard.backlog.*` rows and the four `backlog.*` rows, in their current order and with their current labels and extras.
  2. **Reorder `_USER_SECTIONS` only if a test needs it.** `_arrange` already gives the display order, so the tuple itself may stay as it is.
  3. **Add the new names.** Add `_GROUPS`, `_USER_GROUPS`, `_RESERVED_IDS`, `section_id`, `_group_of` and `_arrange` as in Interfaces. Use one compiled `re` pattern, `[^a-z0-9]+`; `re` is stdlib.
  4. **Stamp the Phases table in `_catalog`.** Add `layout`, `row` and `column`, keeping today's labels. Because `_field_index` copies each `_catalog` field, `row` and `column` reach each field's answer through `**index[key]` with no further change.
  5. **Return arranged sections and groups.** In `form_fields` and `user_form_fields`, build the sections as today, drop the empty ones, then `sections, groups = _arrange(sections, _GROUPS)` (or `_USER_GROUPS`) and return both.
- [x] **Step 4: Check that the routes pass the answer through whole.** Read the GET handlers for `/api/config` and `/api/user-config` in `agentflow/dashboard.py` (about lines 960-975). If either one copies selected keys instead of returning the dict, stop and report it as a spec gap, since §4.13 needs no route change.
- [x] **Step 5: Run the tests, the file's existing suite and the page's JS tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py agentflow/tests/test_dashboard.py agentflow/tests/test_dashboard_js.py --import-mode=prepend -q`
Expected: PASS.
- `test_form_offers_agents_and_lanes_on_a_sparse_pack` still passes, because no title changed.
- If a JS test depends on the old order of the user sections (Dashboard third), it is reading the order, not the contract. Change the test's fixture order only, never the page script; this slice leaves the page alone.
- If the 30-fields check fails for a group, stop and report it (§10 sets the cap). Don't move sections between groups.

- [x] **Step 6: Lint** — `uvx ruff@0.17.4 check .` prints `All checks passed!`.

---

### Task 2: Inherited values and `pack_value`

**Depends on:** Task 1 (the arranged `form_fields` answer these keys are added to)

**Files:**
- Modify: `agentflow/config_edit.py`: `_Layers` (two fields), `_layers` (keep the second value of `layers.merge(stack)`, and load without the user file when one sets something), a new `_below_source`, and `form_fields`.
- Test: `agentflow/tests/test_config_edit.py`

**Interfaces:**
- Consumes: Task 1's `form_fields` answer.
- Produces:
  - `_Layers.below_origins: dict[tuple[str, ...], str]`, empty by default. It holds the origins that `layers.merge(stack)` returns for the layers below the pack. When `layers.owns_workflow(project)`, drop every leaf whose first part is in `layers.WORKFLOW_KEYS`, the same way `below` drops those keys.
  - `_Layers.without_user: dict | None`, `None` by default. It holds the engine + starter + pack merged config without the user file (D14). It is set only when `user_path` is set:
    - from `load_config(path, user=False).merged`;
    - or from `cfg.merged` when `cfg` already came from the `user=False` fallback.

    The fallback branch for a pack that doesn't load leaves it `None` and `below_origins` empty.
  - `_below_source(lay: _Layers, key: tuple[str, ...]) -> str`: the highest-ranked origin (`_RANK`, where a starter ranks between the engine and the pack) among `_under(lay.below_origins, key)`. It returns `"engine"` or `"starter:<name>"`.
  - Each field in `form_fields` gains:
    - `"inherited"` and `"inherited_source"`, present exactly when `item["present"]` and `_get(lay.below, key)[0]`. `inherited` is `_get(lay.below, key)[1]` as it is: raw, possibly falsy or `None`, and a map whole.
    - `"pack_value"`, present exactly when `"user" in _under(lay.origins, key)` (the same test `_field_index` uses to mark the field read-only). Its value is `_get(lay.without_user, key)[1]` when that is present, else `None`.
  - `user_form_fields` is unchanged: it never carries these keys.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_pack_line_reports_what_it_overrides(sparse_repo):
    path = _sparse(sparse_repo)
    path.write_text(path.read_text(encoding="utf-8") + "defaults:\n  step_timeout_min: 45\n  gate_timeout_min: 90\n",
                    encoding="utf-8")
    fields = _fields(path)
    same, other = fields[("defaults", "step_timeout_min")], fields[("defaults", "gate_timeout_min")]
    assert (same["inherited"], same["inherited_source"]) == (45, "engine")   # the pack repeats the default
    assert (other["value"], other["inherited"]) == (90, 30)
    assert "inherited" not in fields[("defaults", "fix_attempts")]            # the pack does not state it
    assert "inherited_source" not in fields[("defaults", "fix_attempts")]


def test_the_fixture_pack_reports_the_engine_timeout(shipped):
    field = _fields(shipped)[("defaults", "step_timeout_min")]               # Verification SU1
    assert (field["value"], field["inherited"], field["inherited_source"]) == (45, 45, "engine")


def test_a_falsy_inherited_value_is_still_reported(sparse_repo):
    path = _sparse(sparse_repo)
    path.write_text(path.read_text(encoding="utf-8") + "preflight:\n  enabled: true\n", encoding="utf-8")
    field = _fields(path)[("preflight", "enabled")]
    assert field["inherited"] is False and field["inherited_source"] == "engine"


def test_a_map_reports_the_whole_inherited_map(sparse_repo):
    path = _sparse(sparse_repo)
    models = _fields(path)[("agents", "codex", "models")]["value"]
    path.write_text(path.read_text(encoding="utf-8").replace(
        "permission_mode: bypassPermissions", "permission_mode: bypassPermissions\n  codex:\n    models: "
        + json.dumps(models)), encoding="utf-8")
    assert _fields(path)[("agents", "codex", "models")]["inherited"] == models


def test_a_starter_is_named_as_the_inherited_source(sparse_repo, monkeypatch, tmp_path):
    # Reuse the setup of test_a_starter_is_a_layer_below_the_pack_on_the_page (_custom_starter): a starter that sets
    # a key the pack also states gives inherited_source == "starter:<name>" and the starter's value.
    ...


def test_a_pack_that_owns_the_workflow_inherits_no_phase_knob(shipped):
    phase = _fields(shipped)[("phases", "build", "resolve")]
    assert phase["present"] and "inherited" not in phase and "inherited_source" not in phase


def test_a_user_overridden_field_carries_the_pack_value_without_the_user_file(sparse_repo):
    path = _sparse(sparse_repo)
    _user_file({"defaults": {"run_budget_usd": 9}, "hitl": {"remind_after_h": 2}})
    path.write_text(path.read_text(encoding="utf-8") + "hitl:\n  remind_after_h: 4\n", encoding="utf-8")
    fields = _fields(path)
    assert fields[("hitl", "remind_after_h")]["pack_value"] == 4            # the pack's line
    assert fields[("defaults", "run_budget_usd")]["pack_value"] == 25       # D14: the engine's, the pack is silent
    assert "pack_value" not in fields[("defaults", "step_timeout_min")]     # the user file does not set it
```

Fill in the body of `test_a_starter_is_named_as_the_inherited_source` from the existing `_custom_starter` helper and `test_a_starter_is_a_layer_below_the_pack_on_the_page` (about line 1152). Copy that test's starter body and pack line, then assert `inherited_source == "starter:<that name>"`. Also add one case for D14's `null`: a key that only the user file sets, which the catalog lists and no engine default carries, gives `"pack_value": None`. If no catalog key lacks an engine default, leave that case out and say so in the task's summary.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py -k "inherit or pack_value or owns_the_workflow or fixture_pack_reports" --import-mode=prepend -q`
Expected: FAIL (`KeyError: 'inherited'`, `KeyError: 'pack_value'`).

- [ ] **Step 3: Implement** `_Layers.below_origins`, `_Layers.without_user`, `_below_source` and the three field keys, as in Interfaces. In `_layers`, replace `below, _ = layers.merge(stack)` with `below, below_origins = layers.merge(stack)`, then filter `below_origins` alongside the `WORKFLOW_KEYS` pop. If `load_config(path, user=False)` raises `ConfigError` while `load_config(path)` loaded, the pack loads only with the user file, which the page already reports as an error elsewhere. Leave `without_user` as `None` and still emit `pack_value: None`, so the "present iff" rule holds.

- [ ] **Step 4: Run the file's tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py --import-mode=prepend -q`
Expected: PASS

- [ ] **Step 5: Lint** — `uvx ruff@0.17.4 check .` prints `All checks passed!`.

---

### Task 3: The `null` rule: a `null` change removes a pack line

**Depends on:** Task 2 (it reads `_Layers.below`, as Task 2 leaves it, to decide what a removal falls back to)

**Files:**
- Modify: `agentflow/config_edit.py`: `_apply_changes` (~699), plus two small helpers next to it.
- Test: `agentflow/tests/test_config_edit.py`, `agentflow/tests/test_dashboard.py`

**Security:** this step writes to the pack file, so it needs these checks; the tests below pin each one.
- The rule runs **after** the unknown-key, read-only and reference refusals. A protected key (`version`, `gate_sets`, `guardrails.forbidden_paths`) is never in `_field_index`, so it is still refused first.
- A user-overridden field is still refused as read-only, so a personal value is never touched through the pack.
- A removal goes only through `_edit(text, key, _DELETE)`, so the anchored-node guard applies. The final parse-back check (`yaml.safe_load(text) == expected`) still runs.
- `save`'s existing checks still apply to the result: `validate`, the protected-settings hold, and the symlink and mode handling.

**Interfaces:**
- Consumes: `lay.project`, `lay.below` (Task 2), and the existing `_get`, `_edit`, `_DELETE`, `_drop` and `_prune_empty(text, key)`.
- Produces:
  - `_null_removal(lay: _Layers, key: tuple[str, ...]) -> None`. It raises `EditError` with one of the two exact texts:
    - `f"{dotted} is not in the pack; there is no line to remove"` when `not _get(lay.project, key)[0]`;
    - otherwise `f"nothing below the pack sets {dotted}; give it a value"` when `not _get(lay.below, key)[0]`.
  - `_drop_emptied(data: dict, key: tuple[str, ...]) -> None`: drops `key` from `data`, then each parent the drop left `{}`, deepest first. It mirrors `_prune_empty` on the dict.
  - In `_apply_changes`, after the reference refusal and before `_check_value`:
    ```python
    if change["value"] is None and not fdef.get("optional"):
        _null_removal(lay, tuple(key))
        text = _prune_empty(_edit(text, tuple(key), _DELETE), tuple(key))
        _drop_emptied(expected, tuple(key))
        continue
    ```
    - An optional field (`fdef["optional"]`) keeps today's path (`_check_value` accepts it; `_edit` + `_drop`).
    - A map is removed whole and `_own_entries` is not called.
    - `_check_value` is unchanged.

- [ ] **Step 1: Write the failing tests**

```python
def test_null_removes_a_line_that_repeats_the_default_and_keeps_comments(sparse_repo):
    path = _sparse(sparse_repo)
    path.write_text(path.read_text(encoding="utf-8") + "# run limits\ndefaults:\n  step_timeout_min: 45  # pinned\n"
                    "  fix_attempts: 5  # we retry more\n", encoding="utf-8")
    proposal = _sparse_form(path, (["defaults", "step_timeout_min"], None))
    assert not proposal.errors, proposal.errors
    assert changed_lines(proposal.diff) == ["-  step_timeout_min: 45  # pinned"]
    config_edit.save(path, proposal)
    text = path.read_text(encoding="utf-8")
    assert "# run limits" in text and "# we retry more" in text
    cfg = load_config(path)
    assert cfg.defaults.step_timeout_min == 45 and cfg.defaults.fix_attempts == 5   # the effective value is `inherited`


def test_null_on_a_changed_value_brings_the_default_back_and_drops_the_empty_block(sparse_repo):
    path = _sparse(sparse_repo)
    path.write_text(path.read_text(encoding="utf-8") + "defaults:\n  gate_timeout_min: 90\n", encoding="utf-8")
    config_edit.save(path, _sparse_form(path, (["defaults", "gate_timeout_min"], None)))
    assert "defaults" not in yaml.safe_load(path.read_text(encoding="utf-8"))
    assert load_config(path).defaults.gate_timeout_min == 30


def test_null_removes_a_whole_map(sparse_repo):
    path = _sparse(sparse_repo)
    models = _fields(path)[("agents", "codex", "models")]["value"]
    path.write_text(path.read_text(encoding="utf-8").replace(
        "permission_mode: bypassPermissions", "permission_mode: bypassPermissions\n  codex:\n    models: "
        + json.dumps(models)), encoding="utf-8")
    config_edit.save(path, _sparse_form(path, (["agents", "codex", "models"], None)))
    assert "codex" not in yaml.safe_load(path.read_text(encoding="utf-8"))["agents"]
    assert load_config(path).agents["codex"].models == models


def test_null_on_a_key_the_pack_does_not_state_is_refused(sparse_repo):
    path = _sparse(sparse_repo)
    with pytest.raises(EditError, match="^defaults.step_timeout_min is not in the pack; there is no line to remove$"):
        _sparse_form(path, (["defaults", "step_timeout_min"], None))


def test_null_with_nothing_below_is_refused(shipped):
    text = shipped.read_text(encoding="utf-8")
    with pytest.raises(EditError, match="^nothing below the pack sets phases.build.resolve; give it a value$"):
        form(shipped, (["phases", "build", "resolve"], None))             # the pack owns the workflow
    assert shipped.read_text(encoding="utf-8") == text


@pytest.mark.parametrize("key", [["version"], ["gate_sets", "verify"], ["guardrails", "forbidden_paths"]])
def test_null_on_a_protected_key_is_refused_first(shipped, key):
    text = shipped.read_text(encoding="utf-8")
    with pytest.raises(Refused, match="is not a setting this page can change"):
        form(shipped, (key, None))
    assert shipped.read_text(encoding="utf-8") == text


def test_null_on_a_user_overridden_field_is_still_read_only(sparse_repo):
    path = _sparse(sparse_repo)
    _user_file({"hitl": {"remind_after_h": 2}})
    path.write_text(path.read_text(encoding="utf-8") + "hitl:\n  remind_after_h: 4\n", encoding="utf-8")
    with pytest.raises(Refused, match="user config"):
        _sparse_form(path, (["hitl", "remind_after_h"], None))


def test_null_on_an_aliased_value_is_refused_and_writes_nothing(sparse_repo):
    path = _sparse(sparse_repo)
    path.write_text(path.read_text(encoding="utf-8")
                    + "defaults:\n  step_timeout_min: &t 45\n  gate_timeout_min: *t\n", encoding="utf-8")
    text = path.read_text(encoding="utf-8")
    with pytest.raises(EditError, match="anchored"):
        _sparse_form(path, (["defaults", "step_timeout_min"], None))
    assert path.read_text(encoding="utf-8") == text


def test_an_optional_field_keeps_todays_null(shipped):
    # test_an_optional_text_field_set_to_null_removes_the_key must still pass unchanged; this pins that a null on an
    # optional key the pack does not state is a no-op, not the new 400.
    proposal = form(shipped, (["phases", "build", "model"], None))
    assert not proposal.errors
```

Check the existing `test_an_optional_text_field_set_to_null_removes_the_key` (about line 200) and reuse its key in `test_an_optional_field_keeps_todays_null` if `phases.build.model` isn't an optional text field in the fixture pack.

In `test_dashboard.py` (or beside the other route tests in `test_config_edit.py`), pin the route and Verification SU1:

```python
def test_a_null_preview_removes_exactly_the_pack_line(dash):
    data = payload(dash.get("/api/config")[2])
    change = {"base_sha256": data["sha256"], "changes": [{"key": ["defaults", "step_timeout_min"], "value": None}]}
    status, _, body = dash.post("/api/config/preview", change)
    preview = payload(body)
    assert status == 200 and preview["ok"]
    assert [ln for ln in preview["diff"].splitlines() if ln[:1] in "+-" and ln[:3] not in ("+++", "---")] \
        == ["-  step_timeout_min: 45"]                                   # match the fixture line exactly, comment included
    change["changes"] = [{"key": ["version"], "value": None}]
    status, _, body = dash.post("/api/config/preview", change)
    assert status == 400 and "not a setting" in payload(body)["error"]
```

Match the expected `-` line to the fixture's actual text (`agentflow/tests/fixtures/packs/python/.agentflow/config.yaml` line 65, plus any trailing comment on it). The fixture itself is not edited.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py agentflow/tests/test_dashboard.py -k "null" --import-mode=prepend -q`
Expected: the new removal tests FAIL, because today `_check_value` refuses `null` with "… must be …". The protected, read-only and optional tests may already pass; keep them as pins. `test_an_optional_text_field_set_to_null_removes_the_key` still PASSES.

- [ ] **Step 3: Implement** `_null_removal`, `_drop_emptied` and the branch in `_apply_changes`, as in Interfaces. Update the `_apply_changes` docstring with one sentence on the rule. If `test_null_on_an_aliased_value_is_refused_and_writes_nothing` passes with no new code (the shared-node guard in `_edit`), keep it as a pin.

- [ ] **Step 4: Run the touched files' tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py agentflow/tests/test_dashboard.py --import-mode=prepend -q`
Expected: PASS, with the existing refusal matrix (`test_settings_save_refuses_protected_and_invalid_changes`, the `_PROTECTED_KEYS` tests) unchanged.

- [ ] **Step 5: Lint** — `uvx ruff@0.17.4 check .` prints `All checks passed!`.

---

### Task 4: Docs, changelog and the release

**Depends on:** Task 1, Task 2, Task 3

**Files:**
- Modify: `docs/agentflow-playbook.md` (§14's Settings paragraph, about line 646), `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`, `docs/plans/2026-12-03-agentflow-harness-settings-su1-catalog.md` (one note line)
- Test: `agentflow/tests/test_packaging.py` (existing)

- [ ] **Step 1: Playbook.** Append two sentences to the paragraph that starts "`agentflow config show --effective [PREFIX]` prints every value…":
  - "The page's API groups the sections (Runs, Agents and models, Approvals and autonomy, Throughput, Memory and graph, GitHub, Dashboard and backlog; Backlog settings have their own section) and gives each section a stable id."
  - "A pack field that the pack states and a lower layer also sets reports the value from below (`inherited`), and saving `null` for it removes the pack's line, so that value applies again; with nothing below, or no line in the pack, the change is refused."

  No §14 key line changes, because there is no new key.
- [ ] **Step 2: Version and changelog.** Run `git show origin/main:pyproject.toml` to read `main`'s version (3.33 when this plan was written), and bump one minor past it (3.34 then):
  - In `CHANGELOG.md` under `## [Unreleased]`, add `### Added` with one line: "Settings API: sections come grouped and in display order, each with a stable id; Backlog settings get their own section; each pack field reports the value from below the pack and, when your user file overrides it, the pack's value without it; and a `null` change removes a pack line so the value below applies again (dashboard settings SU1)."
  - Rename `[Unreleased]` to `## [<new version>] - <today>`, and add a fresh, empty `## [Unreleased]` above it.
  - Set `version = "<new version>"` in `pyproject.toml` and `ENGINE_VERSION = "<new version>"` in `agentflow/pack.py`.
  - Leave the pack's `version:` key alone.
- [ ] **Step 3: Mark the old plan superseded.** Under the title of `docs/plans/2026-12-03-agentflow-harness-settings-su1-catalog.md`, add one line: `> **Superseded** by docs/plans/2026-12-03-dashboard-settings-dashboard-settings.md, which follows the spec's §4.13 Contracts.` That plan was never carried out, so this is not an edit to a completed record.
- [ ] **Step 4: Run the packaging test, the touched files and the portability gate**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_config_edit.py agentflow/tests/test_dashboard.py agentflow/tests/test_dashboard_js.py agentflow/tests/test_portability.py --import-mode=prepend -q`
Expected: PASS
- [ ] **Step 5: Lint and validate**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Run: `bin/agentflow validate` → `0 warnings`
The full suite is the verify gate (`engine_tests`), and the runner runs it.

---

## Not in this plan

Each of these is its own later plan and PR (spec §8, D11):

- **SU2, the layout:** the page's left rail by group, a card per section, the Phases table, the chips (`from engine`, `overrides …`), the Reset button that sends `null`, and the sticky save bar (`dashboard.html`, `dashboard_ui/*.js`, `test_dashboard_js.py`). It consumes everything this plan adds.
- **SU3, find and fix:** search over labels, keys and help; `#<section id>` deep links; jumping from a `validate` error to its field.
- **SU4, the workspace picker:** `folders.py`, the folders route, `Proposal.repos`, `repos_added`/`repos_dropped` on the user preview, `repo_set.Budget`, and D15 and D16. It touches paths the security overlay covers, so plan it with `security-and-hardening` and review it with the `security-auditor` agent.
