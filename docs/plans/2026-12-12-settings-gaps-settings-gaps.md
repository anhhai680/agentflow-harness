# Settings gaps (the four B2 keys) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give `ci.sync_rounds`, `checkpoints` and `agents.claude.prices` a Settings form field and make `lanes` protected, so B2 (`test_invariants._settings_gaps`) finds no gap.

**Architecture:** Everything lives in the Settings page's two existing halves: `agentflow/config_edit.py` (the field catalog, the server's value check `_check_value`, the write path `_apply_changes`, `_PROTECTED_KEYS`) and `agentflow/dashboard_ui/settings.js` (the page's mirror check `problemOf` and the inputs). The map kind learns an enum value kind; a new `table` field kind (row name → fixed number columns) reuses the map write path unchanged.

**Tech Stack:** Python 3.12 stdlib + PyYAML; browser JS tested through `conftest.js` (Node); pytest.

**Spec:** `docs/specs/agentflow-settings-gaps.md`

## Global Constraints

- No change to `config.py`, `autonomy.py`, `layers.py`, the runner, or any module of the security overlay (spec "Project structure").
- Never edit `agentflow/tests/fixtures/invariants/baseline.json` or `agentflow/tests/fixtures/explain/*.txt` (forbidden paths).
- No new `validate` check for any of the four keys; `config._build_prices` and the existing `ci.*` and `checkpoints` checks stay as they are.
- No prices field for an agent other than `claude`; no other key becomes protected or editable.
- Every label, name and value on the page is set as text (`el(..., {text: ...})` or a value attribute), never markup.
- The column list of the prices field is `list(config.PRICE_KEYS)` itself, never a copy of the five names.
- No third-party import. No new `# noqa`, `# type: ignore` or `# pragma: no cover`.
- `uvx ruff@0.17.4 check .` prints `All checks passed!`; `bin/agentflow validate` prints `0 warnings`.
- Version `3.73` in `pyproject.toml` and `pack.ENGINE_VERSION` (main is at `3.72`), or past whatever `main` holds at ship time.

## Decisions this plan adds (internal, no public interface changes)

- **D1. Which table rows are inherited (page).** A row is inherited when its name is set by a layer below the pack: the names of `field.inherited` when `field.present`, else the names of `field.value`. Such a row gets no remove button; its last cell holds a muted `inherited` text whose `title` is ``write `<name>: null` in the YAML tab to drop it``. This needs no new server key.
- **D2. A blank table cell** is collected as `null` (not left out), so the row still names every column and `problemOf`/the server say which cell is wrong.
- **D3. An enum map value outside the options** gets `aria-invalid="true"` on its `<select>` when rendered; `problemOf` marks it once the field is edited, so a preview with it is blocked (`invalidEdits`). The unedited field is never sent.
- **D4. Messages.** Server (`label` = the field's label):
  - table not a mapping, or a blank or multi-line name → `"{label} must map names to rows"`
  - a row that is not a mapping, or whose keys are not exactly `columns` → `"{label}: {name} must hold exactly {', '.join(columns)}"`
  - a cell → the existing number check with label `"{label}: {name} {column}"`, e.g. `"Prices (USD per 1M tokens): m input must be a number (>= 0)"`
  - enum map value → `"each value of Who answers each inner checkpoint must be one of human, runner"` (the existing enum branch with the map's inner label).

  Page (`problemOf`, appended after the field's own label by the row): table → `"must map names to rows"`, `"{name} must hold exactly {columns}"`, `"{name} has an unknown column {k}"`, `"{name} {column} needs a value"` (null/undefined cell), else `"{name} {column} " + problemOf({kind: value_kind, min}, cell)` (so `"… must be at least 0"`); enum map → `"each value must be one of human, runner"`.
- **D5. Table DOM.** `tableInput` keeps its rows in a JS array of `{name, cells: {column: input}, tr}` and collects from that array (not `querySelectorAll`), so the tests' element stub works. The name input's and cells' `aria-label`s are `"{label}: model"` and `"{label}: {name or 'new model'} {column}"`, renewed when the name changes.

## Review Focus

1. **A pack whose `checkpoints` holds `ask`** (or any non-`human`/`runner` value): the page must show it, not silently turn it into `human` on an unrelated edit. Pinned in Task 2 (`mapInput` keeps the value as the first option and `problemOf` blocks the edit).
2. **An inherited price row edited once and then put back to the engine's numbers:** the pack must not keep a stray copy. `_own_entries` already drops an entry equal to the layer below; pinned in Task 3 (`test_a_price_row_back_to_its_default_writes_nothing`).
3. **A cell written as `4` where the file says `4.00`:** no spurious diff line for an unchanged cell. Pinned in Task 3 (editing one cell changes one line only).
4. **A YAML-tab edit to `lanes` that only touches its comment** must still save (the protected view compares values). Already pinned by `test_yaml_text_may_change_anything_but_the_protected_settings`; Task 1 keeps it passing.
5. **A model name with `:` or spaces** (`claude-opus-5-5[1m]`): written quoted and read back equal. Pinned in Task 3 (`_apply_changes`' parse-back rule raises otherwise; the test adds such a name).

## File Structure

| File | Change |
|---|---|
| `agentflow/config_edit.py` | `_SECTIONS` CI += `sync_rounds`; Autonomy += `checkpoints`; `_catalog` claude += prices `table`; `_check_value` map branch passes `options`, new `table` branch; `form_fields` adds `_INHERITED_ENTRY` help for `table` too; `_apply_changes` treats `table` like `map` (`_own_entries`); `_PROTECTED_KEYS` += `"lanes"` |
| `agentflow/dashboard_ui/settings.js` | `problemOf`: enum map values, `table` branch; `mapInput`: `<select>` for `value_kind: "enum"`; new `tableInput(field, id, scope)`; `fieldInput` dispatches `table`; `fieldRow` gives a `table` field a label with no `for` (like `map`) |
| `agentflow/dashboard.html` | only if needed: a CSS rule for `.map-table` beside the `.map-row` rules |
| `agentflow/tests/test_config_edit.py` | one case per key, plus the four-keys B2 case |
| `agentflow/tests/test_dashboard_js.py` | the page's checks and the two new inputs |
| `docs/agentflow-playbook.md` §14 | the four lines (`:834` prices, `:953` lanes, `:972` ci, `:992` checkpoints) |
| `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | the entry and the bump |

Test commands (each must pass before the task is done):

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
```

---

### Task 1: `ci.sync_rounds` field and `lanes` protected

Spec: Behaviour §1, §4, §5 (the `ci` and `lanes` lines).

**Files:**
- Modify: `agentflow/config_edit.py:263` (after `fix_rounds`: `(("ci", "sync_rounds"), "Sync rounds", _INT),`)
- Modify: `agentflow/config_edit.py:72-83` (`_PROTECTED_KEYS` += `"lanes"`)
- Modify: `docs/agentflow-playbook.md:972` (`ci`: the closing "Not protected." becomes "Not protected; the Settings page may change it, `sync_rounds` included.") and `:953` (`lanes`: "Not protected." → "Protected: only git changes it.")
- Test: `agentflow/tests/test_config_edit.py`

**Interfaces:**
- Consumes: `form(path, *changes)`, `SHIPPED`, `_fields(path)` (test helpers already in the file).
- Produces: field key `("ci", "sync_rounds")`; `"lanes"` in `config_edit._PROTECTED_KEYS` and `PROTECTED`.

- [x] **Step 1: Write the failing tests**
  - `test_the_form_sets_ci_sync_rounds(shipped)`: `_fields(shipped)[("ci", "sync_rounds")]` has `kind == "int"`, `min == 0`, `label == "Sync rounds"`, `value == 2`; the CI section's field keys have `["ci", "sync_rounds"]` right after `["ci", "fix_rounds"]`; `form(shipped, (["ci", "sync_rounds"], 3))` has no errors and `changed_lines(diff)` is one `-`/`+` pair on the `sync_rounds:` line keeping its comment; after `config_edit.save`, `load_config(shipped).ci["sync_rounds"] == 3` (`Config.ci` is a dict); `-1` and `1.5` each raise `EditError` matching `"Sync rounds must be a whole number"`.
  - `test_lanes_is_protected(shipped)`: `"lanes" in config_edit._PROTECTED_KEYS` and `in config_edit.form_fields(shipped)["protected"]`; `config_edit.propose(shipped, sha, text=SHIPPED.replace("lanes: [feature, bug, eval, design]", "lanes: [feature, bug]", 1), repo=REPO)` raises `Refused` matching `"protected"`; `("lanes",) not in _fields(shipped)`.

- [x] **Step 2: Run to see them fail**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py -k "sync_rounds or lanes_is_protected" --import-mode=prepend -q`
  Expected: FAIL (`KeyError ('ci', 'sync_rounds')`, `"lanes" not in`).

- [x] **Step 3: Implement** the two one-line changes above and the two §14 edits.

- [x] **Step 4: Run to see them pass**

  Run: the `test_config_edit.py` command, then the portability gate command (B1 still passes for `ci` and `lanes`), then `uvx ruff@0.17.4 check .`.
  Expected: PASS; `All checks passed!`.

- [x] **Step 5: Hand to the runner**: "Add the Sync rounds field and protect lanes on the Settings page".

**Depends on:** none

---

### Task 2: `checkpoints` — a map field with an enum value kind (server and page)

Spec: Behaviour §2, §5 (the `checkpoints` line); D3, D4.

**Files:**
- Modify: `agentflow/config_edit.py:244-255` (Autonomy section, last row: `(("checkpoints",), "Who answers each inner checkpoint", {"kind": "map", "value_kind": "enum", "options": ["human", "runner"]})`)
- Modify: `agentflow/config_edit.py:615-625` (`_check_value` map branch: `inner` also carries `"options": fdef["options"]` when the field has `options`)
- Modify: `agentflow/dashboard_ui/settings.js:143-150` (`problemOf` map branch) and `:211-246` (`mapInput`)
- Modify: `docs/agentflow-playbook.md:992` (`checkpoints`: add "The Settings page edits it in the Autonomy section, `human` or `runner` per name." before "Not protected.")
- Test: `agentflow/tests/test_config_edit.py`, `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: `form`, `_fields`, `_sparse_form`, `sparse_repo`, `SHIPPED` (test_config_edit); `js`, `DOM_STUB`, `TREE_EL` (test_dashboard_js).
- Produces: field key `("checkpoints",)` with `value_kind: "enum"`, `options: ["human", "runner"]`; `_check_value`'s map branch honours `options`; `mapInput` renders `<select>` for `value_kind === "enum"`.

- [x] **Step 1: Write the failing tests**
  - `test_config_edit.py::test_the_form_sets_checkpoints(shipped)`: `_fields(shipped)[("checkpoints",)]` is in the Autonomy section with the options above and `value["idea_answers"] == "human"`; sending `{**value, "idea_answers": "runner"}` has no errors, changes only the `idea_answers` line (its comment kept), and after `save` `load_config(shipped).checkpoints["idea_answers"] == "runner"` (`Config.checkpoints: dict[str, str]`); adding `"my_gate": "human"` (a pack's own name) writes a new line; `{**value, "idea_answers": "ask"}` raises `EditError` with the message `"each value of Who answers each inner checkpoint must be one of human, runner"`.
  - `test_config_edit.py::test_an_approved_checkpoint_name_is_a_validate_error(shipped)`: `form(shipped, (["checkpoints"], {**value, "plan_approved": "human"}))` returns a proposal (no raise) whose `errors` has one issue with `path == "checkpoints.plan_approved"`.
  - `test_config_edit.py::test_checkpoints_on_a_sparse_pack(sparse_repo)`: the sparse pack states no `checkpoints`; `_sparse_form(path, (["checkpoints"], {"idea_answers": "runner"}))` has no errors and its diff adds one line `+checkpoints: {idea_answers: runner}`.
  - `test_config_edit.py::test_other_maps_check_as_before(shipped)`: `form(shipped, (["autonomy", "resolve_kinds"], {"blocked": 0}))` still raises `EditError`, and `(["agents", "claude", "models"], {"plan": "anything"})` still passes (no options on those fields).
  - `test_dashboard_js.py::test_an_enum_map_value_outside_its_options_is_a_problem`: with `field = {"kind": "map", "value_kind": "enum", "options": ["human", "runner"], "label": "L", "key": ["checkpoints"]}`, `problemOf(field, {a: "runner"})` is `null`; `problemOf(field, {a: "ask"})` is `"each value must be one of human, runner"`; a text map (`value_kind: "text"`, no options) with `{a: "ask"}` is `null`.
  - `test_dashboard_js.py::test_an_enum_map_renders_a_select_and_keeps_an_unknown_value`: with a `TREE_EL` variant whose `querySelectorAll` returns `input` and `select` children, `mapInput({...field, value: {idea_answers: "ask", plan_review: "runner"}, target: "project", present: true}, "id", scope)`: each row's value control has `tag == "select"`; the `ask` row's select lists options `["ask", "human", "runner"]` (texts in order) and has `aria-invalid == "true"`, the `runner` row's lists `["human", "runner"]` and no `aria-invalid`; setting the `ask` select's `value` to `"human"` and firing its `change` handler puts `{idea_answers: "human", plan_review: "runner"}` in `scope.edits`.

- [x] **Step 2: Run to see them fail**

  Run: the `test_config_edit.py` and `test_dashboard_js.py` commands with `-k "checkpoint or enum_map or other_maps"`.
  Expected: FAIL (`KeyError ('checkpoints',)`; `problemOf` returns null for `ask`; value control is an `input`).

- [x] **Step 3: Implement**
  - `config_edit.py`: the Autonomy row and the `options` pass-through (D4).
  - `settings.js` `problemOf` map branch: `inner = {kind: field.value_kind || "text", min: field.min, options: field.options}`; for `value_kind === "enum"`, a value not in `field.options` returns `"each value must be one of " + field.options.join(", ")` (scoped to the map branch; the plain `enum` field is unchanged).
  - `settings.js` `mapInput`: for `field.value_kind === "enum"`, the value control is `el("select", {"aria-label": field.label + ": value", disabled}, options.map(o => el("option", {value: o, text: o})))`, where `options` is `field.options` with a current value outside them put first (as `fieldInput`'s `enum` branch); `aria-invalid: "true"` on that select (D3); it fires `collect` on `change`; a new row's select starts at `field.options[0]`. `collect` reads each row's value control whether it is an `input` or a `select` (query `"input, select"`). Text set only as `text:`/`value`.
  - §14 line.

- [x] **Step 4: Run to see them pass**

  Run: both test commands, the portability gate command, `uvx ruff@0.17.4 check .`.
  Expected: PASS; `All checks passed!`.

- [x] **Step 5: Hand to the runner**: "Edit checkpoints on the Settings page as human or runner per name".

**Depends on:** Task 1

---

### Task 3: `agents.claude.prices` — the `table` field kind on the server

Spec: Behaviour §3 (field, server check, writing, inherited rows); D4.

**Files:**
- Modify: `agentflow/config_edit.py:462-475` (`_catalog`'s `name == "claude"` branch, after "Spend cap per session by role": `{"key": ["agents", name, "prices"], "label": "Prices (USD per 1M tokens)", "kind": "table", "columns": list(PRICE_KEYS), "value_kind": "number", "min": 0}`; import `PRICE_KEYS` from `.config` with the file's other `config` imports)
- Modify: `agentflow/config_edit.py:581-626` (`_check_value`: a `table` branch before the final `return`)
- Modify: `agentflow/config_edit.py:534` (`form_fields`: `item["kind"] in ("map", "table")`)
- Modify: `agentflow/config_edit.py:832` (`_apply_changes`: `fdef["kind"] in ("map", "table")` → `_own_entries`)
- Test: `agentflow/tests/test_config_edit.py`

**Interfaces:**
- Consumes: `config.PRICE_KEYS` (`agentflow/config.py:367`), `_number_ok`/the `number` branch of `_check_value`, `_own_entries`, `_set_deep`.
- Produces: field key `("agents", "claude", "prices")` with `kind: "table"`, `columns` (the five price names in `PRICE_KEYS` order), `value_kind: "number"`, `min: 0`; value is `{model: {column: number}}`.

- [ ] **Step 1: Write the failing tests** (in `test_config_edit.py`; `ROW = dict.fromkeys(PRICE_KEYS, 1.0)`)
  - `test_the_prices_table_lists_the_effective_rows(shipped)`: the field is in the `Agent: claude` section right after `session_budget_usd`; `kind == "table"`, `columns == list(config.PRICE_KEYS)`, `value == yaml.safe_load(SHIPPED)["agents"]["claude"]["prices"]`; its `help` contains `"null"` and `"YAML"` (`_INHERITED_ENTRY`); `("agents", "codex", "prices")` is not a field.
  - `test_a_new_price_row_is_written_whole(shipped)`: sending the current rows plus `"claude-test-6[1m]": {**ROW, "input": 3}` has no errors; the diff adds one line under `prices:` holding all five columns; after `save`, `load_config(shipped)`'s claude prices hold the new row with `input == 3`; every `#` comment of `SHIPPED` is still in the file (count of `#` lines grows by none lost).
  - `test_editing_one_cell_of_a_row_changes_one_line(shipped)`: changing only `claude-haiku-5-5.output` to `0.6` gives exactly one `-`/`+` pair on the haiku line; the other rows' lines (written `4.00`) are untouched.
  - `test_an_inherited_price_row_edited_becomes_the_packs(sparse_repo)`: the sparse pack states no prices; sending the effective rows with one cell of `claude-sonnet-5-5` changed writes only that row (all five cells) into the pack (`changed_lines` has no other model); the field's `help` contains `_INHERITED_ENTRY`.
  - `test_a_price_row_back_to_its_default_writes_nothing(sparse_repo)`: sending the effective rows unchanged raises nothing and `proposal.changed` is false (or the diff is empty).
  - `test_removing_a_pack_price_row_deletes_it(shipped)`: with `SHIPPED` plus a `claude-test-6: {input: 1, output: 1, cache_read: 1, cache_write_5m: 1, cache_write_1h: 1}` line under `prices:`, sending the rows without it removes that line only.
  - `test_bad_price_rows_are_refused` (parametrized on the row for model `m`): missing `cache_write_1h`; an extra `"batch": 1`; `"input": -1`; `"input": float("inf")`; `"input": True`; `"input": "1"`; the row `5` (not a mapping); and the whole value `{" ": ROW}` and `[]`: each raises `EditError` whose message starts with `"Prices (USD per 1M tokens)"` and, for a row problem, contains `"m"`. The negative cell's message is `"Prices (USD per 1M tokens): m input must be a number (>= 0)"`.

- [ ] **Step 2: Run to see them fail**

  Run: the `test_config_edit.py` command with `-k "price"`.
  Expected: FAIL (`KeyError ('agents', 'claude', 'prices')`).

- [ ] **Step 3: Implement**
  - The `_catalog` entry (above).
  - `_check_value` `table` branch, in this order (D4): a dict whose names are non-blank one-line strings, else `"{label} must map names to rows"`; each row a dict with `set(row) == set(columns)`, else `"{label}: {name} must hold exactly …"`; each cell `_check_value({"kind": fdef["value_kind"], "label": f"{label}: {name} {column}", "min": fdef["min"]}, cell)`, first problem returned.
  - The two `"map"` → `in ("map", "table")` changes.

- [ ] **Step 4: Run to see them pass**

  Run: the `test_config_edit.py` command, the portability gate command, `uvx ruff@0.17.4 check .`.
  Expected: PASS; `All checks passed!`.

- [ ] **Step 5: Hand to the runner**: "Add the claude prices table field to the Settings server".

**Depends on:** Task 2

---

### Task 4: The prices table on the page

Spec: Behaviour §3 ("Page"); §5 (the prices line); D1, D2, D4, D5.

**Files:**
- Modify: `agentflow/dashboard_ui/settings.js` (`problemOf`: a `table` branch; new `tableInput(field, id, scope)` after `mapInput`; `fieldInput:311` dispatches `kind === "table"`; `fieldRow:384` treats `table` like `map` for the label)
- Modify: `agentflow/dashboard.html` (only if the table needs it: a `.map-table` rule beside `.map-row`)
- Modify: `docs/agentflow-playbook.md:834` (replace "The Settings page has no field for it: edit it in YAML." with "The Settings page edits it as a table on the claude agent's section: add a model, or remove a row the pack states; a row from a lower layer needs `<model>: null` in the YAML tab.")
- Test: `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: the field shape from Task 3 (`kind: "table"`, `columns`, `value_kind: "number"`, `min: 0`, `value`, `present`, `inherited`); `numberOf(input, "number")`, `setEdit`, `valueOf`, `el`.
- Produces: `tableInput(field, id, scope)` returning `el("div", {class: "full", id}, table, el("div", {class: "opts"}, addButton))`; the add button's text is `"+ Add a model"`; edits of shape `{model: {column: number | null | text}}`.

- [ ] **Step 1: Write the failing tests** (`FIELD = {"key": ["agents", "claude", "prices"], "label": "Prices (USD per 1M tokens)", "kind": "table", "columns": [the five PRICE_KEYS], "value_kind": "number", "min": 0, "target": "project"}`)
  - `test_a_price_table_problem_mirrors_the_server`: `problemOf(FIELD, rows)` is `null` for a full row of numbers ≥ 0; `"m input needs a value"` for `input: null`; `"m input must be at least 0"` for `-1`; `"m input must be a number"` for `"abc"`; `"m has an unknown column batch"` for an extra key; `"m must hold exactly input, output, cache_read, cache_write_5m, cache_write_1h"` for a row missing a column; `"must map names to rows"` for `[]`.
  - `test_the_price_table_collects_every_cell_it_shows` (a `TREE_EL` variant): with `FIELD` + `value: {a: ROW}`, `present: false`: the header texts are `["model", *columns, ""]`; row `a` has no remove button and an `inherited` text (D1); clicking `+ Add a model`, typing `m` in the new name input and `1`..`5` in its cells (setting `.value`, firing `input`) puts `{a: ROW, m: {input: 1, output: 2, cache_read: 3, cache_write_5m: 4, cache_write_1h: 5}}` in `scope.edits`; leaving one cell blank gives `null` for it (D2); a row with a blank name is left out.
  - `test_a_pack_price_row_can_be_removed`: with `present: true`, `value: {a: ROW, b: ROW}`, `inherited: {a: ROW}`: row `b` has a remove button and `a` none; clicking it leaves `{a: ROW}` in `scope.edits`.
  - `test_price_table_labels_are_text`: a model named `<img src=x>` shows as the name input's `value` and inside an `aria-label` (`"Prices (USD per 1M tokens): <img src=x> input"`), never through `innerHTML` (the existing scan test for `innerHTML` in `dashboard_ui` keeps passing).

- [ ] **Step 2: Run to see them fail**

  Run: the `test_dashboard_js.py` command with `-k "price"`.
  Expected: FAIL (`tableInput is not defined`; `problemOf` returns null).

- [ ] **Step 3: Implement** `problemOf`'s `table` branch (D4, using `problemOf({kind: field.value_kind, min: field.min}, cell)` for a cell), `tableInput` (D1, D2, D5; inputs `type: "number"`, `step: "any"`, `min: field.min`, `disabled: !!field.readonly`; header cells `el("th", {text: column})`), the `fieldInput` dispatch, the `fieldRow` label change, the §14 line.

- [ ] **Step 4: Run to see them pass**

  Run: the `test_dashboard_js.py` command, the portability gate command, `uvx ruff@0.17.4 check .`.
  Expected: PASS; `All checks passed!`.

- [ ] **Step 5: Hand to the runner**: "Show the claude prices as an editable table on the Settings page".

**Depends on:** Task 3

---

### Task 5: The four keys together, the changelog and the version

Spec: Testing strategy (the four keys together), Success criteria 1 and 7, Behaviour §5.

**Files:**
- Test: `agentflow/tests/test_config_edit.py`
- Modify: `CHANGELOG.md` (the two entries in Step 3, then the release heading)
- Modify: `pyproject.toml` (`version = "3.73"`), `agentflow/pack.py:27` (`ENGINE_VERSION = "3.73"`) — past `main`'s version if it moved

**Interfaces:**
- Consumes: Tasks 1–4's fields and `"lanes"` protection; `config_edit._protected_changes(old, new)`.
- Produces: nothing new.

- [ ] **Step 1: Write the test** `test_the_four_b2_keys_have_a_field_or_protection(shipped)`: `form_keys = {tuple(f["key"]) for s in config_edit.form_fields(shipped)["sections"] for f in s["fields"]}`; for each of `("agents", "claude", "prices")`, `("ci", "sync_rounds")`, `("checkpoints",)`: some prefix `key[:n]` (n ≥ 1) is in `form_keys`; for `lanes`: with `raw = yaml.safe_load(SHIPPED)` and a deep copy whose `lanes` is `["feature"]`, `"lanes" in config_edit._protected_changes(raw, changed)`. It does not read `baseline.json`.

- [ ] **Step 2: Run it** — the `test_config_edit.py` command with `-k four_b2_keys`. Expected: PASS (Tasks 1–4 are in).

- [ ] **Step 3: Changelog and bump**: in `CHANGELOG.md` under `## [Unreleased]`, add `Added`: "The Settings page edits `ci.sync_rounds` (CI), `checkpoints` (Autonomy, `human` or `runner` per name) and `agents.claude.prices` (a table on the claude agent's section)." and `Changed`: "`lanes` is protected: a person who changed it in the Settings page's YAML tab now edits `.agentflow/config.yaml` in git." (only the changelog text names that file; this task does not edit it). Then rename `[Unreleased]` to `## [3.73] - 2026-12-12`, open a fresh empty `## [Unreleased]` above it, and set the two versions listed above.

- [ ] **Step 4: Verify**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_explain_golden.py --import-mode=prepend -q`, the portability gate command, `bin/agentflow validate`, `uvx ruff@0.17.4 check .`.
  Expected: PASS; `0 warnings`; `All checks passed!`.

- [ ] **Step 5: Hand to the runner**: "Record the settings-gaps change in the changelog and bump the version to 3.73". The PR description says the four keys are closed and asks the reviewer to empty `settings_gaps` in `agentflow/tests/fixtures/invariants/baseline.json` (a forbidden path the run can't edit).

**Depends on:** Task 1, Task 2, Task 3, Task 4

## Spec coverage

| Spec | Task |
|---|---|
| §1 `ci.sync_rounds` int field | 1 |
| §2 checkpoints map, server check, page, validate unchanged | 2 |
| §3 prices `table`: field, server check, writing, inherited rows | 3 |
| §3 prices page (`tableInput`, `problemOf`, aria-labels, text only) | 4 |
| §4 `lanes` protected | 1 |
| §5 playbook §14 lines | 1 (ci, lanes), 2 (checkpoints), 4 (prices) |
| §5 changelog, version, PR note | 5 |
| Success criteria 1, 7 | 5 (and the gate) |
| Success criteria 2, 3, 4, 5, 6 | 1, 2, 3–4, 1, 1–4 |
