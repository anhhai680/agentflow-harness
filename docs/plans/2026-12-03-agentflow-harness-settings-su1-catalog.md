# Settings SU1: the catalog Implementation Plan

> **Superseded** by docs/plans/2026-12-03-dashboard-settings-dashboard-settings.md, which follows the spec's §4.13 Contracts.

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give the Settings API what the new page needs: each section's `id`, `group` and `layout`, the response's `groups`, each pack field's `inherited` value and `pack_value`, and a `null` change that removes a pack line so the value below the pack applies again.

**Architecture:** All of it lives in `agentflow/config_edit.py`. The section catalog (`_SECTIONS`, `_catalog`, `_USER_SECTIONS`, `_user_catalog`) gains groups and ids as plain data. `_Layers` keeps the origins of the layers below the pack, so a field can report what it would be without the pack line. `_apply_changes` accepts `null` on a pack field the pack states and a lower layer defines. The dashboard routes return `form_fields`/`user_form_fields` unchanged, so the new keys reach `/api/config` and `/api/user-config` with no route change. The current page ignores them, so nothing visible changes except a new **Backlog** section split out of **Dashboard**.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, pytest (`uv run --no-project --with pyyaml --with pytest`).

**Spec:** `docs/specs/agentflow-dashboard-settings-proposal.md` (approved 2026-12-03): §4.2 groups, §4.6 table layout, §4.11 API changes, Decisions D1, D2, D9, D11. The prototype `docs/specs/agentflow-dashboard-settings-prototype.html` shows how the page will use these fields.

## Global Constraints

- Engine dependencies stay stdlib + `pyyaml>=6`; no new import.
- No new config key, and no change to `_PROTECTED_KEYS`, `PROTECTED`, `AGENT_FREE_KEYS` or `USER_FIELD_KEYS`.
- No project strings in the engine: group and section titles are generic (`test_portability.py`).
- The golden files `agentflow/tests/fixtures/explain/*.txt` stay byte-identical.
- Group ids and titles, exactly: repository `runs` "Runs", `agents` "Agents and models", `approvals` "Approvals and autonomy", `throughput` "Throughput", `memory` "Memory and graph", `github` "GitHub", `dashboard` "Dashboard and backlog"; Your settings `workspace` "Workspace", `runs` "Runs", `models` "Models", `dashboard` "Dashboard".
- The refusal text for a `null` that can't remove a line is exactly: `nothing below the pack sets <dotted key>; give it a value`.
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!` before every commit.
- Work on a branch, `feat/settings-su1-catalog`, never on `main`. Each commit message is one imperative sentence and ends with the `Co-Authored-By` trailer.

## Review Focus

1. **Removing the last key of a block** (a pack whose `defaults:` holds only `step_timeout_min`) must remove the emptied `defaults:` too, and the file must still load. Pinned in Task 3.
2. **Removing a value under a YAML anchor that another key aliases** must be refused, as other edits to shared nodes already are, and never silently break the alias. Pinned in Task 3.
3. **A pack that writes its own `phases:`** (owns the workflow) has nothing below it for workflow keys. Its phase fields get no `inherited`, and `null` on them is refused. Pinned in Tasks 2 and 3.
4. **Agent names that slug alike** (`my_agent` and `my-agent`) must still give unique section ids. Pinned in Task 1.
5. **A field your user file overrides**: `pack_value` is the pack's own value, or `null` when the pack doesn't state it, and a `null` change on it is still refused as read-only. Pinned in Tasks 2 and 3.

---

### Task 1: Section groups, ids and the Backlog section

**Files:**
- Modify: `agentflow/config_edit.py`: `_SECTIONS` (the Dashboard entry, about lines 260-276), `_catalog`, `form_fields`, `_user_catalog`, `user_form_fields`
- Add (docs travel with the first commit): `docs/specs/agentflow-dashboard-settings-proposal.md`, `docs/specs/agentflow-dashboard-settings-prototype.html`, this plan
- Test: `agentflow/tests/test_config_edit.py`

**Interfaces:**
- Produces:
  - `GROUPS: tuple[tuple[str, str], ...]` and `USER_GROUPS: tuple[tuple[str, str], ...]`, each `(id, title)` in display order.
  - `_GROUP_OF: dict[str, str]` and `_USER_GROUP_OF: dict[str, str]`, each mapping a section title to a group id.
  - `_group_for(title: str) -> str`: pack sections only; `"agents"` for a title starting `Agent: `, otherwise `_GROUP_OF[title]` (a `KeyError` is a bug the tests catch).
  - `_section_id(title: str, taken: set[str]) -> str`: lowercase, each run of characters outside `[a-z0-9]` becomes `-`, and leading and trailing `-` are stripped. A `title` starting `Agent: ` becomes `agent-<rest>`. If the result is in `taken`, `-2`, `-3`, … is appended until it isn't. Adds the result to `taken`.
  - Every section dict in `form_fields(...)["sections"]` and `user_form_fields(...)["sections"]` gains `"id"` and `"group"`, and `"layout": "table"` for the pack's `Phases` only.
  - Both responses gain `"groups": [{"id": ..., "title": ...}]`, listing only groups that hold at least one returned section, in display order.

- [ ] **Step 1: Write the failing tests**

```python
def test_every_section_has_one_group_and_a_unique_id(shipped, sparse_repo):
    for path in (shipped, _sparse(sparse_repo)):
        data = config_edit.form_fields(path)
        ids = [s["id"] for s in data["sections"]]
        assert len(ids) == len(set(ids))
        groups = [g["id"] for g in data["groups"]]
        assert {s["group"] for s in data["sections"]} == set(groups)
        assert groups == [g for g, _ in config_edit.GROUPS if g in groups]  # display order, empty groups left out
    ids = {s["title"]: s["id"] for s in config_edit.form_fields(shipped)["sections"]}
    assert ids["Run defaults"] == "run-defaults" and ids["Agent: claude"] == "agent-claude" and ids["CI"] == "ci"
    assert ids["Several runs at once"] == "several-runs-at-once"


def test_the_groups_hold_the_sections_the_spec_names(shipped):
    by = {s["title"]: s["group"] for s in config_edit.form_fields(shipped)["sections"]}
    assert by["Run defaults"] == by["Recovery"] == by["Environment"] == "runs"
    assert by["Agent: claude"] == by["Effort"] == by["Context"] == "agents"
    assert by["Phases"] == by["Autonomy"] == by["Human in the loop"] == "approvals"
    assert by["Parallel build"] == by["Several runs at once"] == by["Usage window"] == "throughput"
    assert by["Memory"] == by["Knowledge graph"] == "memory"
    assert by["Issues"] == by["CI"] == by["Vulnerabilities"] == "github"
    assert by["Dashboard"] == by["Backlog"] == "dashboard"


def test_every_catalog_section_maps_to_a_group():
    for title, _, _ in config_edit._SECTIONS:
        assert title in config_edit._GROUP_OF
    for title, _, _ in config_edit._USER_SECTIONS:
        assert title in config_edit._USER_GROUP_OF


def test_backlog_keys_live_in_their_own_section(shipped):
    sections = {s["title"]: [tuple(f["key"]) for f in s["fields"]] for s in config_edit.form_fields(shipped)["sections"]}
    assert not [k for k in sections["Dashboard"] if k[0] == "backlog" or k[:2] == ("dashboard", "backlog")]
    assert ("dashboard", "backlog", "sync_base") in sections["Backlog"] and ("backlog", "claims") in sections["Backlog"]


def test_phases_render_as_a_table_and_nothing_else_does(shipped):
    layouts = {s["title"]: s.get("layout") for s in config_edit.form_fields(shipped)["sections"]}
    assert layouts.pop("Phases") == "table" and set(layouts.values()) == {None}


def test_agent_names_that_slug_alike_get_distinct_ids():
    taken: set[str] = set()
    assert config_edit._section_id("Agent: my_agent", taken) == "agent-my-agent"
    assert config_edit._section_id("Agent: my-agent", taken) == "agent-my-agent-2"


def test_the_user_form_has_groups_and_ids():
    data = config_edit.user_form_fields()
    assert [g["id"] for g in data["groups"]] == ["workspace", "runs", "models", "dashboard"]
    by = {s["title"]: (s["id"], s["group"]) for s in data["sections"]}
    assert by["Across repositories"] == ("across-repositories", "workspace")
    assert by["Budgets"] == ("budgets", "runs") and by["Reminders"] == ("reminders", "runs")


def test_the_config_route_carries_the_groups(dash):
    data = payload(dash.get("/api/config")[2])
    assert data["groups"] and all("id" in s and "group" in s for s in data["sections"])
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py -k "group or ids or backlog_keys or table" --import-mode=prepend -q`
Expected: FAIL (`KeyError: 'id'` / `AttributeError: ... GROUPS`)

- [ ] **Step 3: Implement**

1. Split the Dashboard entry of `_SECTIONS`. Dashboard keeps `dashboard.port`, `show_done_days`, `done_shown`, `board_refresh_s`, `artifact_max_kb`, `inbox_legacy`, `agents.show_exited_min` and `agents.idle_warn_min`, with its note unchanged. A new `("Backlog", "Where Backlog cards come from, and claims on origin.", [...])` entry right after it takes the three `dashboard.backlog.*` rows and the four `backlog.*` rows, in their current order.
2. Add `GROUPS`, `USER_GROUPS`, `_GROUP_OF` (every `_SECTIONS` title plus `"Phases"` and `"Route"`), `_USER_GROUP_OF` (every `_USER_SECTIONS` title), `_group_for` and `_section_id`, as in Interfaces.
3. Stamp the sections: `_catalog` gives each `id`, `group` (via `_group_for`) and Phases `layout: "table"`; `_user_catalog` gives each `id` and `group` from `_USER_GROUP_OF`. Each catalog call uses one fresh `taken` set.
4. Add `groups` to both answers: `form_fields` and `user_form_fields` build it from their returned sections.

- [ ] **Step 4: Run the tests and the existing suite of the file**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py agentflow/tests/test_dashboard_js.py --import-mode=prepend -q`
Expected: PASS. `test_form_offers_agents_and_lanes_on_a_sparse_pack` still passes, since titles are unchanged.

- [ ] **Step 5: Lint and commit**

```bash
uvx ruff@0.17.4 check .
git add agentflow/config_edit.py agentflow/tests/test_config_edit.py docs/specs/agentflow-dashboard-settings-proposal.md docs/specs/agentflow-dashboard-settings-prototype.html docs/plans/2026-12-03-agentflow-harness-settings-su1-catalog.md
git commit -m "Give each Settings section a group and an id, and split Backlog out of Dashboard." -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Inherited values and the pack's own value

**Files:**
- Modify: `agentflow/config_edit.py`: `_Layers` (add a field), `_layers` (keep the second value of `layers.merge(stack)`), `form_fields`
- Test: `agentflow/tests/test_config_edit.py`

**Interfaces:**
- Consumes: Task 1's sections (unchanged shape otherwise).
- Produces:
  - `_Layers.below_origins: dict[tuple[str, ...], str]`, default empty: the origins `layers.merge(stack)` returns for the layers below the pack. When the pack owns the workflow, drop each `layers.WORKFLOW_KEYS` key from it the same way `below` drops it.
  - `_below_source(lay: _Layers, key: tuple[str, ...]) -> str`: the highest-ranked origin (`_RANK`, a starter between engine and project) among `_under(lay.below_origins, key)`.
  - A field from `form_fields` gains:
    - `"inherited"` and `"inherited_source"`, only when the pack states the key (`present`) **and** `_get(lay.below, key)` finds it. `inherited` is that value, which may be `0`, `False` or `[]`.
    - `"pack_value"`, only when the field is read-only because your user file sets it: `_get(lay.project, key)[1]` if the pack states it, else `None`.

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


def test_a_falsy_inherited_value_is_still_reported(sparse_repo):
    path = _sparse(sparse_repo)
    path.write_text(path.read_text(encoding="utf-8") + "preflight:\n  enabled: true\n", encoding="utf-8")
    assert _fields(path)[("preflight", "enabled")]["inherited"] is False


def test_a_map_reports_the_whole_inherited_map(sparse_repo):
    path = _sparse(sparse_repo)
    models = _fields(path)[("agents", "codex", "models")]["value"]
    path.write_text(path.read_text(encoding="utf-8").replace(
        "permission_mode: bypassPermissions", "permission_mode: bypassPermissions\n  codex:\n    models: "
        + json.dumps(models)), encoding="utf-8")
    assert _fields(path)[("agents", "codex", "models")]["inherited"] == models


def test_a_pack_that_owns_the_workflow_inherits_no_phase_knob(shipped):
    phase = _fields(shipped)[("phases", "build", "resolve")]
    assert phase["present"] and "inherited" not in phase


def test_a_user_overridden_field_carries_the_packs_own_value(sparse_repo):
    path = _sparse(sparse_repo)
    _user_file({"defaults": {"run_budget_usd": 9}, "hitl": {"remind_after_h": 2}})
    path.write_text(path.read_text(encoding="utf-8") + "hitl:\n  remind_after_h: 4\n", encoding="utf-8")
    fields = _fields(path)
    assert fields[("hitl", "remind_after_h")]["pack_value"] == 4
    assert fields[("defaults", "run_budget_usd")]["pack_value"] is None      # the pack does not state it
    assert "pack_value" not in fields[("defaults", "step_timeout_min")]
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py -k "inherit or pack_value or owns_the_workflow" --import-mode=prepend -q`
Expected: FAIL (`KeyError: 'inherited'`)

- [ ] **Step 3: Implement `_Layers.below_origins`, `_below_source` and the three field keys in `form_fields`**, as in Interfaces. The fallback branches of `_layers` (a pack that doesn't load) leave `below_origins` empty, so those fields carry no `inherited`.

- [ ] **Step 4: Run the file's tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py --import-mode=prepend -q`
Expected: PASS

- [ ] **Step 5: Lint and commit**

```bash
uvx ruff@0.17.4 check .
git add agentflow/config_edit.py agentflow/tests/test_config_edit.py
git commit -m "Report each pack field's value from below the pack and, when the user file overrides it, the pack's own value." -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: A `null` change removes a pack line

**Files:**
- Modify: `agentflow/config_edit.py`: `_apply_changes` (about lines 699-735)
- Test: `agentflow/tests/test_config_edit.py`

**Interfaces:**
- Consumes: `_Layers.below` and `lay.project` (existing), and `_prune_empty(text, key)` (existing, used by the user file).
- Produces: `propose(..., changes=[{"key": k, "value": None}])` for a non-optional pack field:
  - **removes the line** when `_get(lay.project, k)[0]` and `_get(lay.below, k)[0]`, then removes each parent the removal left an empty mapping, in the text (`_prune_empty`) and in `expected` (the same walk over the dict);
  - otherwise raises `EditError("nothing below the pack sets <dotted key>; give it a value")`.

  The read-only, reference and unknown-key refusals run first, exactly as today. Optional fields keep today's `null` behaviour. A map follows the same rule for the whole key, and `_own_entries` is not called for `null`.

- [ ] **Step 1: Write the failing tests**

```python
def test_null_removes_a_line_that_repeats_the_default(sparse_repo):
    path = _sparse(sparse_repo)
    path.write_text(path.read_text(encoding="utf-8") + "defaults:\n  step_timeout_min: 45  # pinned\n  fix_attempts: 5\n",
                    encoding="utf-8")
    proposal = _sparse_form(path, (["defaults", "step_timeout_min"], None))
    assert not proposal.errors, proposal.errors
    assert changed_lines(proposal.diff) == ["-  step_timeout_min: 45  # pinned"]
    config_edit.save(path, proposal)
    assert load_config(path).defaults.step_timeout_min == 45 and load_config(path).defaults.fix_attempts == 5


def test_null_on_a_changed_value_brings_the_default_back(sparse_repo):
    path = _sparse(sparse_repo)
    path.write_text(path.read_text(encoding="utf-8") + "defaults:\n  gate_timeout_min: 90\n", encoding="utf-8")
    proposal = _sparse_form(path, (["defaults", "gate_timeout_min"], None))
    config_edit.save(path, proposal)
    assert "defaults" not in yaml.safe_load(path.read_text(encoding="utf-8"))   # the emptied block goes too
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


def test_null_with_nothing_below_is_refused(sparse_repo, shipped):
    path = _sparse(sparse_repo)
    with pytest.raises(EditError, match="nothing below the pack sets defaults.step_timeout_min; give it a value"):
        _sparse_form(path, (["defaults", "step_timeout_min"], None))      # the pack does not state it
    with pytest.raises(EditError, match="nothing below the pack sets phases.build.resolve"):
        form(shipped, (["phases", "build", "resolve"], None))             # the pack owns the workflow


def test_null_on_a_user_overridden_field_is_still_read_only(sparse_repo):
    path = _sparse(sparse_repo)
    _user_file({"hitl": {"remind_after_h": 2}})
    path.write_text(path.read_text(encoding="utf-8") + "hitl:\n  remind_after_h: 4\n", encoding="utf-8")
    with pytest.raises(Refused, match="user config"):
        _sparse_form(path, (["hitl", "remind_after_h"], None))


def test_null_on_an_aliased_value_is_refused(sparse_repo):
    path = _sparse(sparse_repo)
    path.write_text(path.read_text(encoding="utf-8")
                    + "defaults:\n  step_timeout_min: &t 45\nrecovery:\n  failed_attempts: *t\n", encoding="utf-8")
    text = path.read_text(encoding="utf-8")
    with pytest.raises(EditError):
        _sparse_form(path, (["defaults", "step_timeout_min"], None))
    assert path.read_text(encoding="utf-8") == text
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py -k "null" --import-mode=prepend -q`
Expected: the new tests FAIL (today `_check_value` refuses `null` with "… must be …"). `test_an_optional_text_field_set_to_null_removes_the_key` still PASSES.

- [ ] **Step 3: Implement the rule in `_apply_changes`**, as in Interfaces. Check it before `_check_value`, so `_check_value` keeps refusing a `null` on a field that isn't optional. If `test_null_on_an_aliased_value_is_refused` passes without new code (the existing shared-node guard in `_edit`), keep it as a pin; if not, refuse a removal whose node `_shared_nodes` marks.

- [ ] **Step 4: Run the file's tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py --import-mode=prepend -q`
Expected: PASS

- [ ] **Step 5: Lint and commit**

```bash
uvx ruff@0.17.4 check .
git add agentflow/config_edit.py agentflow/tests/test_config_edit.py
git commit -m "Let a null form change remove a pack line when a layer below the pack sets the key." -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Docs, changelog and the release

**Files:**
- Modify: `docs/agentflow-playbook.md` (the Settings paragraph at about line 646, starting "`agentflow config show --effective [PREFIX]` prints every value…")
- Modify: `CHANGELOG.md`, `pyproject.toml` (`version`), `agentflow/pack.py` (`ENGINE_VERSION`)
- Test: `agentflow/tests/test_packaging.py` (existing)

**Interfaces:**
- Consumes: Tasks 1-3.
- Produces: release `3.34` (one past `main`'s `3.33`; if `main` has moved on, one past it).

- [ ] **Step 1: Playbook.** Append two sentences to the paragraph:
  1. "A field the pack states and a layer below defines can be cleared: the Settings API takes `null` for it and removes the pack's line, so the engine's or the starter's value applies again (`nothing below the pack sets <key>` otherwise)."
  2. "The API groups the sections (Runs, Agents and models, Approvals and autonomy, Throughput, Memory and graph, GitHub, Dashboard and backlog) for the page's navigation."

- [ ] **Step 2: Changelog and version.** Under `## [Unreleased]` add `### Added`, with one line: "Settings API: each section carries a group and an id, Backlog settings get their own section, each pack field reports its value from below the pack, and a `null` change removes a pack line so that value applies again (dashboard settings SU1)." Then rename `[Unreleased]` to `## [3.34] - <today>` with a fresh empty `## [Unreleased]` above it, and set `version = "3.34"` and `ENGINE_VERSION = "3.34"`.

- [ ] **Step 3: Run the packaging test, the touched files and the portability gate**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_config_edit.py agentflow/tests/test_dashboard.py agentflow/tests/test_dashboard_js.py agentflow/tests/test_portability.py --import-mode=prepend -q`
Expected: PASS

- [ ] **Step 4: Full suite, lint, validate**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q` (25-60 min), then `uvx ruff@0.17.4 check .` and `bin/agentflow validate`
Expected: suite PASS, `All checks passed!`, `0 warnings`

- [ ] **Step 5: Commit**

```bash
git add docs/agentflow-playbook.md CHANGELOG.md pyproject.toml agentflow/pack.py
git commit -m "Release 3.34: the Settings catalog for the new Settings page." -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

## Not in this plan

- SU2 (layout), SU3 (find and fix) and SU4 (the workspace picker) get their own plans. SU4's plan is written with the `security-and-hardening` skill, because it adds the dashboard's first route that lists a filesystem path the client names (spec §4.12, D13).
- `repos_added`/`repos_dropped` in the user preview belong to SU4.
