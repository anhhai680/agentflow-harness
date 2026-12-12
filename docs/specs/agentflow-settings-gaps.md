# Spec: settings gaps — a Settings field or protection for the four B2 keys — V1

Status: proposed

**Depends on:** invariant-checks

Backlog item `settings-gaps`. `docs/specs/agentflow-invariant-checks.md` §B (B2) found four config keys that have no
Settings form field and that `config_edit._protected_changes` does not report: `agents.claude.prices`,
`ci.sync_rounds`, `checkpoints` and `lanes`. It recorded them in
`agentflow/tests/fixtures/invariants/baseline.json` (`settings_gaps`) and left closing them to this item.

## Objective

CLAUDE.md's invariant says every config key ships with a Settings form field or a `_PROTECTED_KEYS` entry. Four keys
break it today, so an operator either cannot change them from the Settings page (prices, sync rounds, checkpoints) or
can change one there that should change only through git (`lanes`, through the YAML tab). This change closes all
four, so that B2 finds no gap on the change's tree:

| Key | Today | After |
|---|---|---|
| `agents.claude.prices` | editable on purpose (`AGENT_FREE_KEYS`), no field; playbook §14 says "edit it in YAML" | a **table field** on the `Agent: claude` section: one row per model, five number columns |
| `ci.sync_rounds` | no field; its sibling `ci.fix_rounds` has one | an **int field** "Sync rounds" in the CI section, beside "Fix rounds" |
| `checkpoints` | not protected, no field | a **map field** in the Autonomy section: checkpoint name → `human` or `runner` |
| `lanes` | not protected, no field | **protected**: added to `_PROTECTED_KEYS` |

The user: an operator on the dashboard's Settings page. Success: each of the four keys is either a field the page
writes, with the page's own value checks, or a protected key the page refuses to change; and the baseline's
`settings_gaps` can be emptied by a human with every gate still passing.

## Decided (the human's answers to the idea questions, 2026-12-12)

- **q1, prices — A.** A new form field at `agents.claude.prices` itself (B2 counts a field only at the key or an
  ancestor, so one field per cell would not close the gap): a table with one row per model and the five price
  columns, numbers of 0 or more. A row can be added (a new model) and removed (a row the pack itself states). A row
  that comes from a lower layer can't be removed on the form; the field shows the `<name>: null` hint other map fields
  show (`_INHERITED_ENTRY`).
- **q2, checkpoints — A.** A map field in the Autonomy section, checkpoint name → `human` | `runner` (an enum value
  kind). Names stay free text, so a pack's own checkpoint names work. `validate`'s existing refusal of a `*_approved`
  name still applies.
- **q3, lanes — A.** Protect it: add `lanes` to `_PROTECTED_KEYS`, and §14 says "Protected." Which kinds of work exist
  changes only through git, like the phases' steps.
- **q4, sync rounds — A.** "Sync rounds" in the CI section, the same kind as "Fix rounds" (int, min 0). `validate`'s
  existing `ci.*` check (a finite number, 0 or more; required when a `ci` step exists) is kept as it is.
- **q5, baseline — A.** The run leaves `baseline.json` alone (it is a forbidden path). The PR asks the human reviewer
  to empty `settings_gaps` before merging or right after. No new stale-entry check in this change.

## Behaviour

### 1. `ci.sync_rounds`: an int field

- `_SECTIONS`' CI section gains `(("ci", "sync_rounds"), "Sync rounds", _INT)`, right after `fix_rounds`.
- Nothing else changes: the form's int check (`_check_value`: a whole number, 0 or more) and `validate`'s check run as
  they do for `fix_rounds`.

### 2. `checkpoints`: a map field with an enum value kind

- `_SECTIONS`' Autonomy section gains `(("checkpoints",), "Who answers each inner checkpoint", {"kind": "map",
  "value_kind": "enum", "options": ["human", "runner"]})`. It is the first one-segment form key; `form_fields` shows it
  because the root always exists (`_get(merged, ())` is `(True, merged)`).
- **Server check.** `_check_value`'s `map` branch passes the field's `options` to the inner check, so with
  `value_kind: "enum"` each value must be `human` or `runner` ("each value of Who answers each inner checkpoint must
  be one of human, runner"). The other map fields have no `options`, and their check is unchanged.
- **Page.** `settings.js`' `problemOf` checks a map's values the same way (an enum value outside `options` is a row
  problem), and `mapInput` renders an enum map's value as a `<select>` of the options. A current value outside the
  options (a pack's `idea_answers: ask`, which the runner reads as a human's) is shown as it is, first in the select,
  as the plain `enum` field does today, and is marked as a row problem; the page saves the field only once it is
  `human` or `runner`. A name and the value stay text set as text, never markup.
- **Group size.** The new field puts the "Approvals and autonomy" group at 31 fields, over the dashboard-settings
  proposal's 30-a-group rule ("Past that, split the group"). The group is split: the "Human in the loop" section (4
  fields) moves into its own `_GROUPS` entry after `approvals` (id `hitl`, title "Human in the loop"), leaving Phases
  and Autonomy at 28 fields. The 30-field test stays as it is.
- **Validate.** Unchanged: a `*_approved` name is an error at `checkpoints.<name>`, and the Review dialog marks it on
  this field (`issueKeys` gives `checkpoints.<name>` to the `checkpoints` field).
- The runner's reading is unchanged: any value but `runner` keeps the checkpoint a human's (`autonomy.human_checkpoint`,
  fail-closed).

### 3. `agents.claude.prices`: a table field

- A new field kind, `table`: a map from a row name to a mapping of fixed columns, each a number. Field definition:
  `{"key": ["agents", "claude", "prices"], "label": "Prices (USD per 1M tokens)", "kind": "table",
  "columns": list(config.PRICE_KEYS), "value_kind": "number", "min": 0}`. It goes in `_catalog`'s `name == "claude"`
  branch, after "Spend cap per session by role". The column list is `config.PRICE_KEYS` itself, never a copy.
- **Server check** (`_check_value`, a new `table` branch): the value is a mapping; each name is one line of non-blank
  text; each row is a mapping whose keys are all in `columns`, and holds **every** column; each cell passes the
  `value_kind` check (`_number_ok`: finite, not a bool, at least `min`). A row with a missing or extra column, a blank,
  negative or non-finite cell, or a non-mapping row is refused with a message that names the field (and the model for a
  row problem).
- **Writing.** Like a map field: the pack states the rows that differ from the layers below it or that the file
  already states, a removed pack row is deleted from the file, and the new text must parse back to exactly the
  intended data (`_apply_changes`' existing rule). A row the pack states is written whole (all five cells).
- **Inherited rows.** The `_INHERITED_ENTRY` help is added to a `table` field as to a `map` field when a lower layer
  sets an entry; an inherited row has no remove control (it shows the hint instead), and its cells can be edited, which
  makes the pack state that row.
- **Page** (`settings.js`, a new `tableInput`, dispatched from `fieldInput`): a table with a name column, one number
  column per `columns` entry (header text from `columns`), and a remove button per removable row; "+ Add a model" adds
  an empty row. `problemOf` gets a `table` branch that mirrors the server's (a blank cell "needs a value", a negative
  one "must be at least 0"). In the field's `aria-label`s each input names its model and column. Every label and value
  is set as text.
- **Validate.** Unchanged: `config._build_prices` refuses an unknown price name or a number below 0 when the config
  loads, and the Review dialog shows that error on the field.
- Prices for another agent (`agents.codex.prices`) get no field: no default sets it, B2 does not ask for one, and only
  Claude's sessions are priced.

### 4. `lanes`: protected

- `_PROTECTED_KEYS` gains `"lanes"`, so `PROTECTED` lists it, the Settings page's Protected page shows it with its
  layer, and any save (form or YAML tab) that changes `lanes` is refused as every protected change is.
- Fields that read their options from it (`"@lanes"`: `issues.sync_lane`, `dashboard.backlog.module_lane`) are
  unchanged.
- Upgrade impact (in the changelog line): a person who changed `lanes` in the Settings page's YAML tab now edits
  `.agentflow/config.yaml` in git.

### 5. Docs and the record

- Playbook §14:
  - `agents.claude.prices`: replace "The Settings page has no field for it: edit it in YAML." with a sentence saying
    the Settings page edits it as a table on the claude agent's section (add a model, remove a row the pack states; an
    inherited row needs `<model>: null` in the YAML tab).
  - `ci`: say "The Settings page may change it" holds for `sync_rounds` too (the bullet's "Not protected." stays true).
  - `checkpoints`: add that the Settings page edits it in the Autonomy section, with `human` or `runner` per name.
  - `lanes`: "Not protected." becomes "Protected: only git changes it."
- `CHANGELOG.md` under `## [Unreleased]`: one `Added` line (the three fields) and one `Changed` line (`lanes` is
  protected, with the upgrade impact).
- `docs/feature-map.md`: no new entry. The `settings` entry already covers fields and protected keys; no command or tab
  is added.
- The version bump and the `[Unreleased]` rename follow CLAUDE.md "Changelog" before the PR's last commit.
- The PR description says that the four keys are closed and asks the reviewer to empty `settings_gaps` in
  `agentflow/tests/fixtures/invariants/baseline.json` (a forbidden path the run can't edit).

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q   # the portability gate
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .                        # must print "All checks passed!"
bin/agentflow validate                         # must print "0 warnings"
```

The full suite (`engine_tests`) runs in the verify gate and in CI.

## Project structure

```
agentflow/config_edit.py               the three fields, the `table` kind (_check_value, inherited-entry help),
                                       the map branch's enum options, `lanes` in _PROTECTED_KEYS
agentflow/dashboard_ui/settings.js     problemOf: enum map values and the table kind; mapInput: a select for an
                                       enum map; tableInput (new)
agentflow/tests/test_config_edit.py    one case per key (below)
agentflow/tests/test_dashboard_js.py   the page's checks and rendering of the two new shapes
docs/agentflow-playbook.md             §14: the four lines
CHANGELOG.md, pyproject.toml, agentflow/pack.py   the entry and the version bump
```

No change to `config.py`, `autonomy.py`, `layers.py`, the runner, or any guarded module of the security overlay.

## Code style

Field definitions follow `_SECTIONS`' tuples and `_catalog`'s dicts as they are:

```python
(("ci", "fix_rounds"), "Fix rounds", _INT),
(("ci", "sync_rounds"), "Sync rounds", _INT),
```

The new `_check_value` branch returns one sentence naming the field, as the other branches do; `settings.js` mirrors
it with the same rule, and builds the table with `el(...)` and `text:` only.

## Testing strategy

`test_config_edit.py` (the invariant's "a `tests/test_config_edit.py` case" per key):

- `ci.sync_rounds`: the form writes `3` into the pack's `ci` block; `-1` and `1.5` are refused.
- `checkpoints`: the form writes `{idea_answers: runner}` (and a pack's own name); `ask` is refused with the
  "one of human, runner" message; a `plan_approved` entry is a `validate` error on the proposal at
  `checkpoints.plan_approved`.
- `agents.claude.prices`: `form_fields` lists the field with the effective rows and the `_INHERITED_ENTRY` help;
  adding a model row with five numbers writes it; editing one cell of an inherited row makes the pack state that row;
  removing a pack row deletes it; a row missing a column, with an unknown column, a negative or a non-finite cell is
  refused; comments in the file survive the save.
- `lanes`: `form_fields`' `protected` lists `lanes`; a YAML-tab proposal that changes `lanes` is refused like other
  protected keys.
- The four keys together: none is a B2 gap — each lies at or under a `form_fields` key or `_protected_changes` reports
  a change to it (built from `test_invariants.py`'s rule, without reading the baseline).

`test_dashboard_js.py`: `problemOf` for an enum map value and for each table cell rule; `mapInput` renders a select
for an enum map; `tableInput` collects rows to the value the server expects and omits nothing set.

No test calls a model, `gh` or the network.

## Boundaries

- **Always:** keep the server's check and the page's `problemOf` in step for both new shapes. Run
  `uvx ruff@0.17.4 check .`, the portability gate and the touched test files before calling a task done. Bump the
  version and add the changelog entry as CLAUDE.md says.
- **Ask first:** a new `validate` check for any of the four keys (q4 settled that the existing ones stay); a field for
  any agent's prices other than `claude`; making any other key protected or editable.
- **Never:** edit `agentflow/tests/fixtures/invariants/baseline.json` or `agentflow/tests/fixtures/explain/*.txt`;
  change what the runner does with these keys; add a third-party import; set a label or value as HTML.

## Success criteria

1. `_settings_gaps` on the change's tree, with `config_edit.form_fields` and `USER_FIELD_KEYS` as the B2 test reads
   them, returns no key: none of `agents.claude.prices`, `checkpoints`, `ci.sync_rounds`, `lanes` is a gap.
   `test_invariants.py` passes with the baseline unchanged.
2. The CI section shows "Sync rounds" beside "Fix rounds"; saving `3` writes `ci.sync_rounds: 3` to the pack, and a
   negative or fractional value is refused by the server and marked by the page.
3. The Autonomy section shows the checkpoints map; each value is `human` or `runner`; any other value is refused by
   the server and marked by the page; a `*_approved` name is still a `validate` error.
4. The claude agent's section shows the prices table with the effective rows; a new model row with five numbers of 0
   or more saves; a missing, extra, negative or non-finite cell is refused; a pack row can be removed and an inherited
   one cannot (it shows the `<name>: null` hint).
5. `lanes` is in `PROTECTED`, and a Settings save that changes it is refused.
6. Playbook §14's four lines say what the page does with each key; `test_invariants.py`'s B1 still passes.
7. `uvx ruff@0.17.4 check .` passes, `bin/agentflow validate` prints `0 warnings`, `test_explain_golden.py` passes
   (the `explain` output is byte-identical), and `test_packaging.py` passes after the bump.

## Out of scope (deferred)

- **Emptying `settings_gaps` in the baseline.** A human's edit on a forbidden path (q5).
- **A test that fails on a stale `settings_gaps` entry.** Not wanted now (q5).
- **Making `validate` refuse a fractional `ci.sync_rounds`, or warn on a `checkpoints` value other than `human` or
  `runner`.** The existing checks stay (q2, q4); a fail-closed value already keeps a checkpoint a human's.
- **A prices field for agents other than `claude`.** No default sets one and nothing prices their sessions.
- **A generic nested-map editor.** The `table` kind serves fixed columns only.

## Open Questions

None. The five product questions were answered on 2026-12-12 (see "Decided").

**Resolved (2026-12-12, a human's answer during the build)**

- **Q1 — Group size after `checkpoints`.** Split the group: "Human in the loop" becomes its own `_GROUPS` entry (id `hitl`) after `approvals`; the 30-field limit is kept (see Behaviour §2, "Group size").
