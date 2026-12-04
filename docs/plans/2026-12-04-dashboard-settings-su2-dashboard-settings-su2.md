# Dashboard Settings SU2: the layout Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the Settings tab's two long forms with the prototype's page: a scope switch, one scope line, a nav of collapsible groups with counts and dots, one group rendered at a time, the three-column field row with its layer chip and its one action, a sticky footer that saves the current scope's file, an address for every section and field, the Protected page and a YAML entry that can't drop form edits.

**Architecture:** The page reads what SU1's API already returns (`groups`, each section's `id`/`group`, `inherited`, `inherited_source`, `pack_value`) and needs no server change. The work happens in four places:
- `run.js` gains a `settings` route branch.
- `settings.js` keeps the field widgets and the edits, and rebuilds the row.
- `user_settings.js` keeps Your settings' load and save and loses its own rendering.
- A new `settings_page.js` owns the layout: scope, nav, body, footer, YAML guard and Protected page.

The pure helpers come first in each file, so `test_dashboard_js.py` tests them with node and no DOM. Every save still goes through `/api/config/preview|save` and `/api/user-config/preview|save`, unchanged.

**Tech Stack:** Plain JS (no framework, no build), the page's CSP nonce, `el()`/`textContent` from `core.js`; pytest + node (`agentflow/tests/conftest.py`'s `js`/`js_async`).

**Spec:** `docs/specs/agentflow-dashboard-settings-proposal.md` (approved): §3, §4.1–§4.4, §4.7–§4.10, §4.13 (the chip table and the field shapes), §5, §7 (`test_dashboard_js.py`), §8 slice SU2, D3–D6, D8, D10, D12, Verification SU2. Prototype: `docs/specs/agentflow-dashboard-settings-prototype.html` (its CSS lines 74–148 and its `layer`, `fieldRow`, `renderNav`, `renderFoot`, `protectedView`, `yamlView`). SU1's plan: `docs/plans/2026-12-03-dashboard-settings-dashboard-settings.md`.

## Global Constraints

- **No server change.** No route, response key or Python behaviour changes. The only Python edits are `UI_SCRIPTS` in `dashboard.py` and tests. If a step seems to need a new API field, stop and report it.
- **Engine dependencies** stay stdlib + `pyyaml>=6`. No framework, bundler, CDN or inline script. Every new script is a file in `dashboard_ui/`, listed in `UI_SCRIPTS`.
- **`textContent` for every string** from a config file or the server (labels, help, keys, values, paths, notes). No `innerHTML`.
- **No project strings** in the engine (`test_portability.py`). Group and section titles come from the server.
- **Golden files** `agentflow/tests/fixtures/explain/*.txt` stay byte-identical.
- **The chip and action come only from the field's own keys** (§4.13 table), never from the key's text. Where §6's `layerOf` sketch (`field.hint === "user"`) differs, §4.13 wins: the server's `hint` is the sentence "change it under Your settings".
- **Exact texts** (§4.3, §4.4, §4.8):
  - The chips are `this pack`, `this pack = default`, `engine default`, `starter <name>`, `built-in default`, `your config`, `set by you` and `not set`.
  - The actions are `Use default (<inherited>)`, `Remove the line`, `Clear mine` and `↺ Undo`. A changed row shows `was <old>` or `line removed: uses <inherited>`.
  - The override line reads `Your user config sets <v> over this pack's <p>. Change it in Your settings ▸`.
  - The YAML waiting panel reads `<n> form change(s) is/are waiting. The text editor saves the whole file, so it would drop them. Save or discard them first.`, with the buttons `Review and save the form's changes` and `Discard them`.
  - The empty start's Repository button is disabled, with the title `no repository yet`.
- **Addresses** (§4.9): `#/[repo/<id>/]settings[/<you|repo>[/<section>]][?key=<dotted key>]`. `protected` and `yaml` are Repository entries. `q` and `show` belong to SU3 and are dropped here.
- **Remembered places** go in one `localStorage` entry `agentflow-settings`, shaped `{"you": {"section", "open": []}, "repo": {…}}`. Every repository shares it.
- **In a run, the runner commits.** No step creates a branch, commits or pushes. Each task ends with its tests and the lint, and its last step is a commit point that an interactive executor commits and a run leaves to the runner.
- **Lint:** `uvx ruff@0.17.4 check .` prints `All checks passed!` at the end of every task. No `noqa`: a test helper is a `def`, never an assigned `lambda` (E731).
- **Security:** no task touches a file on the security overlay's list (`overlays.security.when_paths`). The page's security checks are the `textContent` rule above, an `href` built only by `routeHash` (never from a config string), a remembered place read through `readPlaces` (which survives any storage text) and `settle` (which drops a section or group id the pack lacks), and a `?key=` that is only compared with field keys, never put into a selector or markup.

## File Structure

| File | Responsibility | Interface added or changed |
|---|---|---|
| `agentflow/dashboard_ui/run.js` | Routes | `parseRoute`/`viewHash` gain the `settings` branch (`scope`, `section`, `key`) |
| `agentflow/dashboard_ui/settings_page.js` (new) | The page: scope, nav, body, footer, Protected, YAML guard, keys | Pure: `readPlaces`, `pickScope`, `pickSection`, `settle`, `toggleOpen`, `dotOf`, `sectionMarks`, `pendingOf`, `needsLoad`, `footLine`, `otherLine`, `sectionNote`, `protectedRows`, `guardOf`, `isSaveKey`, `anyUnsaved`. DOM: `settingsPage`, `openSettings`, `renderSettingsPage`, `renderSettingsNav`, `renderSettingsBody`, `renderSettingsFoot`, `settingsEdited` |
| `agentflow/dashboard_ui/settings.js` | Field widgets, the row, the repository scope's load and save | Pure: `sameValue`, `shown`, `sourceText`, `baseOf`, `layerOf`, `editNote`, `placeholderOf`, `userSectionOf`. DOM: `fieldRow`, `fieldInput`, `mapInput`, `setEdit`, `undoEdit`, `refreshRow`. Removes `saveBadge`, `same`, `renderSettings`, `settingsMode`, `updateSettingsBar` |
| `agentflow/dashboard_ui/user_settings.js` | Your settings' load, save and after-save | Removes `renderUserSettings`, `updateUserBar` and the three bar listeners |
| `agentflow/dashboard_ui/main.js` | View switching | `show(view, where)` passes the settings route on, and loads only on entering Settings or with no data. The empty start routes to `you/workspace` |
| `agentflow/dashboard.html` | Shell and CSS | `#settings-view` rebuilt (ids below). New CSS is scoped under `#settings-view` and the old `.set-*` rules are removed |
| `agentflow/dashboard.py` | Script list | `UI_SCRIPTS` gains `settings_page.js` after `user_settings.js` |
| `agentflow/tests/fixtures/js/_settings_stub.js` (new) | A node page for the DOM tests | `$`, `el`, `walkAll`, `texts`, `document`, `window`, `history`, `location`, `localStorage`, `requestAnimationFrame`, `matchMedia`, `navigator.clipboard` |
| `agentflow/tests/test_dashboard_js.py`, `agentflow/tests/test_dashboard.py` | Tests | Below, per task |
| `docs/agentflow-playbook.md`, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | Docs and release | Task 5 (the backlog file too, only when run interactively) |

The shell's ids, which Tasks 3 and 4 and their tests use:
- Header: `set-scope-you`, `set-scope-repo`, `set-count-you`, `set-count-repo`, `set-repo-name`.
- Scope lines: `scope-you` (holds `user-path`) and `scope-repo` (holds `settings-path`), plus `user-prompt`.
- Columns: `set-nav` and `set-body`.
- The text editor: `settings-text`, holding `settings-yaml`.
- Footer: `set-foot`, `set-foot-status`, `set-foot-other`, `set-discard`, `set-review`.

## Review Focus

1. **Pending edits survive navigation.** An edit made in one group is still in its control after the reader moves to another group, the other scope, and back. The control reads `valueOf`, not `field.value`. Moving between sections never reloads the data: Settings loads on entering the tab or when it has no data, and never on a section click (`needsLoad`). Pinned in Task 3.
2. **A Your settings field your file doesn't set** compares edits against `null`, not against the value the repositories use. Typing that same value is an edit, and clearing the field is none. Its `bool` is a three-way select. Pinned in Task 2.
3. **Collapse, then reload, stays collapsed.** A route only opens its section's group when it moves to another section (or names a `key`), or when nothing is remembered for the scope. A remembered group or section id that the pack lacks is dropped. Pinned in Task 1.
4. **YAML and form edits block each other** (D6). Review sends `{changes}` while form edits exist and `{text}` only with none. With form edits waiting, the YAML entry shows the waiting panel and no textarea. With text edits waiting, a form section renders its controls read-only under a banner. Pinned in Task 4.
5. **A repository switch keeps the section** (CI stays CI), and an `agent-<name>` section that the new pack lacks falls back to the scope's first section, with the address rewritten. The old address's `?key=` is focused once, never again on a later render. Pinned in Task 3.

---

### Task 1: Settings addresses and remembered places

**Depends on:** none

**Files:**
- Modify: `agentflow/dashboard_ui/run.js` (`parseRoute`, `viewHash`)
- Create: `agentflow/dashboard_ui/settings_page.js` (the pure helpers only)
- Modify: `agentflow/dashboard.py:185` (`UI_SCRIPTS`)
- Test: `agentflow/tests/test_dashboard_js.py`, `agentflow/tests/test_dashboard.py::test_the_page_shell_loads_user_settings_after_settings` (the script order line only)

**Interfaces:**
- Produces:
  - A settings route is `{view: "settings", run: null, tab: null, sub: null, repo, scope: "you"|"repo"|null, section: string|null, key: string|null}`.
  - `routeHash({view: "settings", scope, section, key})` is its inverse.
  - In `settings_page.js`:
    - `Place = {section: string|null, open: string[]|null}`.
    - `readPlaces(text: string|null) -> {you: Place, repo: Place}`.
    - `pickScope(wanted, haveRepo: boolean) -> "you"|"repo"`.
    - `pickSection(scope, sections: {id}[], wanted, remembered) -> string|null`.
    - `settle(place: Place, scope, route: {section, key}, sections: {id, group}[], groupIds: string[], narrow: boolean) -> {section, group, open: string[], rewrite: boolean}`.
    - `toggleOpen(open: string[], id: string, groupIds: string[]) -> string[]`.
    - `dotOf(marks: ("bad"|"pend"|null)[]) -> "bad"|"pend"|null`.
    - `SETTINGS_PLACES_KEY = "agentflow-settings"`.

- [x] **Step 1: Write the failing tests** (in `test_dashboard_js.py`, loading `[VIEWS_STUB, "run.js"]` for routes and `SP` for the helpers). Add `import json` at the top. Define `SP = ["settings_page.js"]` near the Settings tests. Task 3 changes it to `[SETTINGS_STUB, "settings_page.js"]` once the file has top-level wiring.

```python
def test_a_settings_route_parses_and_formats_both_ways():
    def parse(h):
        return js([VIEWS_STUB, "run.js"], "parseRoute(args)", h)

    def back(h):
        return js([VIEWS_STUB, "run.js"], "routeHash(parseRoute(args))", h)

    for h in ("#/settings", "#/settings/you", "#/settings/repo/run-defaults", "#/settings/repo/protected",
              "#/settings/repo/yaml", "#/settings/repo/ci?key=ci.poll_s", "#/settings/you/agent-my-agent-2",
              "#/repo/api-1a2b3c4d/settings/repo/ci?key=ci.poll_s"):
        assert back(h) == h, h
    got = parse("#/repo/api-1a2b3c4d/settings/repo/ci?key=ci.poll_s&q=x&show=set")
    assert {k: got[k] for k in ("view", "repo", "scope", "section", "key")} == \
        {"view": "settings", "repo": "api-1a2b3c4d", "scope": "repo", "section": "ci", "key": "ci.poll_s"}
    assert back("#/settings/repo/ci?q=x&show=set") == "#/settings/repo/ci"  # q and show are SU3's
    def pick(h):
        return [parse(h)[k] for k in ("scope", "section", "key")]

    assert pick("#/settings/them/ci") == [None, None, None]  # an unknown scope: the page decides
    assert pick("#/settings/repo/ci/extra") == ["repo", "ci", None]
    assert pick("#/settings/repo/ci?key=") == ["repo", "ci", None]
    assert pick("#/settings/repo?key=a.b") == ["repo", None, None]  # a key needs a section
    assert parse("#/settings/you/%zz")["view"] == "board"  # a malformed %, as for every route
```

```python
PLACES = "readPlaces(args)"

def test_remembered_places_read_whatever_the_storage_holds():
    empty = {"you": {"section": None, "open": None}, "repo": {"section": None, "open": None}}
    for bad in (None, "", "nope", "[]", '{"you": 3}', '{"repo": {"section": 7, "open": "x"}}'):
        assert js(SP, PLACES, bad) == empty, bad
    good = '{"you": {"section": "budgets", "open": ["runs", "runs", 4]}, "repo": {"section": "ci", "open": []}}'
    assert js(SP, PLACES, good) == {"you": {"section": "budgets", "open": ["runs"]},
                                                      "repo": {"section": "ci", "open": []}}


SECS = [{"id": "run-defaults", "group": "runs"}, {"id": "recovery", "group": "runs"}, {"id": "agent-claude", "group": "agents"},
        {"id": "ci", "group": "github"}]
GIDS = ["runs", "agents", "github"]
SETTLE = "settle(args.place, args.scope, args.route, args.secs, args.gids, args.narrow)"

def _settle(place, route, scope="repo", narrow=False):
    return js(SP, SETTLE, {"place": place, "scope": scope, "route": route, "secs": SECS, "gids": GIDS,
                                             "narrow": narrow})

def test_the_open_groups_follow_the_route_and_the_remembered_set():
    nothing = {"section": None, "open": None}
    first = _settle(nothing, {"section": None, "key": None})
    assert first == {"section": "run-defaults", "group": "runs", "open": ["runs"], "rewrite": True}  # only the current group
    ci = _settle({"section": "run-defaults", "open": ["runs"]}, {"section": "ci", "key": None})
    assert ci["open"] == ["runs", "github"] and ci["rewrite"] is False  # a route opens its group, the rest stay
    reload = _settle({"section": "ci", "open": []}, {"section": "ci", "key": None})
    assert reload["open"] == []  # collapsed, then reloaded: stays collapsed
    keyed = _settle({"section": "ci", "open": []}, {"section": "ci", "key": "ci.poll_s"})
    assert keyed["open"] == ["github"]  # a key to focus opens its group
    gone = _settle({"section": "agent-codex", "open": ["nope", "agents"]}, {"section": None, "key": None})
    assert gone["section"] == "run-defaults" and gone["open"] == ["runs", "agents"] and gone["rewrite"] is True
    unknown = _settle({"section": "ci", "open": ["github"]}, {"section": "agent-codex", "key": None})
    assert unknown["section"] == "run-defaults" and unknown["rewrite"] is True  # an unknown section: the first, not the remembered
    assert _settle({"section": "ci", "open": []}, {"section": "yaml", "key": None})["group"] is None
    assert _settle(nothing, {"section": "yaml", "key": None}, scope="you")["section"] == "run-defaults"  # no yaml in Your settings
    narrow = _settle({"section": "run-defaults", "open": ["runs", "agents"]}, {"section": "ci", "key": None}, narrow=True)
    assert narrow["open"] == ["github"]  # a narrow screen keeps only the current group open after a move

def test_the_scope_the_page_opens_on():
    pick = "[pickScope(null, true), pickScope('you', true), pickScope('repo', false), pickScope('them', true)]"
    assert js(SP, pick, None) == ["repo", "you", "you", "repo"]

def test_a_heading_toggles_its_group_and_a_dot_carries_the_strongest_mark():
    assert js(SP, "toggleOpen(['github'], 'runs', ['runs', 'agents', 'github'])", None) == ["runs", "github"]
    assert js(SP, "toggleOpen(['runs', 'github'], 'runs', ['runs', 'agents', 'github'])", None) == ["github"]
    assert js(SP, "[dotOf([]), dotOf([null, 'pend']), dotOf(['pend', 'bad', null])]", None) == [None, "pend", "bad"]
```

In `test_dashboard.py::test_the_page_shell_loads_user_settings_after_settings`, add `assert tags[tags.index("user_settings.js") + 1] == "settings_page.js"`. Task 3 rewrites the rest of that test.

- [x] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py -k "settings_route or remembered_places or open_groups or scope_the_page or heading_toggles" agentflow/tests/test_dashboard.py::test_the_page_shell_loads_user_settings_after_settings --import-mode=prepend -q`
Expected: FAIL. The settings route has no `scope`, and `settings_page.js` doesn't exist.

- [x] **Step 3: Implement the routes in `run.js`**

`parseRoute` checks `parts[0] === "settings"` before the one-part view rule:
- `parts[1]` in `["you", "repo"]` is the scope, and anything else leaves the scope and the section `null`.
- `parts[2]` (non-empty) is the section. Further parts are ignored.
- `key` comes from the query (`URLSearchParams`). It is `null` when it is empty or there is no section.

`viewHash` for `view === "settings"` writes `#/settings`, then `/<scope>` if there is one, then `/<encodeURIComponent(section)>` if there is one, then `?key=<URLSearchParams-encoded>` only when both a section and a key are set. Update the header comment's list of route shapes.

- [x] **Step 4: Create `settings_page.js` with the helpers above**

`pickSection` decides the section:
- The ids are the sections' ids, plus `protected` and `yaml` in the `repo` scope.
- A `wanted` that is a known id wins.
- A `wanted` of `null` takes `remembered` if that is a known id.
- Otherwise the answer is the first section's id. An unknown `wanted` falls to the first section, not to the remembered one (§4.9).
- With no sections, the answer is `null`.

`settle` combines the pieces:
- `section = pickSection(...)`, and `group` is that section's group, or `null` for `protected`/`yaml`.
- `moved` is true when `section !== place.section` or when `route.key` is set.
- `open` starts as `place.open` filtered to `groupIds`, or `[]` when `place.open` is `null`.
- `group` is added when `place.open === null` or `moved`.
- With `narrow && moved`, `open` is exactly `[group]`, or `[]` without a group.
- `open` is returned in `groupIds` order.
- `rewrite` is `section !== route.section`.

`readPlaces` uses `JSON.parse` inside `try`. It keeps only a string `section` and an array of distinct strings `open`, and sets anything else to `null`. Add `"settings_page.js"` to `UI_SCRIPTS` right after `"user_settings.js"`.

- [x] **Step 5: Run the tests to verify they pass**

Run: the Step 2 command, then the whole `agentflow/tests/test_dashboard_js.py` (the existing route tests must still pass).
Expected: PASS

- [x] **Step 6: Lint, then the commit point**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Commit (interactive only): `git add agentflow/dashboard_ui/run.js agentflow/dashboard_ui/settings_page.js agentflow/dashboard.py agentflow/tests/test_dashboard_js.py agentflow/tests/test_dashboard.py && git commit -m "Give each Settings section and field an address, and remember the section and open groups per scope"`

---

### Task 2: The field row and its layer chip

**Depends on:** Task 1 (the override link's `routeHash` settings branch)

**Files:**
- Modify: `agentflow/dashboard_ui/settings.js` (helpers, `setEdit`, `fieldInput`, `mapInput`, `fieldRow`. Remove `saveBadge` and `same`)
- Test: `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: `routeHash` (run.js, Task 1's settings branch).
- Produces (all in `settings.js`):
  - `sameValue(a, b) -> boolean`.
  - `shown(v) -> string`.
  - `sourceText(source: string|undefined) -> string`.
  - `baseOf(field) -> any`.
  - `valueOf(field, scope) -> any`.
  - `layerOf(field) -> {chip, text, action, actionText}`, where `chip` is one of `"user"|"note"|"mine"|"unset"|"same"|"pack"|"layer"|"builtin"` and `action` one of `"remove"|"default"|"clear"|null`.
  - `editNote(field, edit) -> string`.
  - `placeholderOf(field, scope) -> string`.
  - `userSectionOf(userData, key: string[]) -> string|null`.
  - `fieldRow(field, scope) -> Element`. It registers `scope.rows.set(keyId(field.key), {row, side})`.
  - `refreshRow(field, scope, rebuild: boolean)`.
  - `undoEdit(field, scope)`.
  - `setEdit(field, value, scope)` calls `refreshRow(field, scope, false)` and then `scope.update(field)`.

- [x] **Step 1: Write the failing tests**

```python
def test_layer_of_gives_the_chip_table():
    cases = [  # field -> [chip, text, action, actionText]
        ({"present": True, "inherited": 45, "inherited_source": "engine", "value": 45}, ["same", "this pack = default", "remove", "Remove the line"]),
        ({"present": True, "inherited": {"a": 1, "b": 2}, "inherited_source": "engine", "value": {"b": 2, "a": 1}}, ["same", "this pack = default", "remove", "Remove the line"]),
        ({"present": True, "inherited": 30, "inherited_source": "starter:python-uv", "value": 90}, ["pack", "this pack", "default", "Use default (30)"]),
        ({"present": True, "inherited": False, "inherited_source": "engine", "value": True}, ["pack", "this pack", "default", "Use default (off)"]),
        ({"present": True, "value": "x"}, ["pack", "this pack", None, None]),
        ({"present": False, "source": "engine", "value": 3}, ["layer", "engine default", None, None]),
        ({"present": False, "source": "starter:python-uv", "value": 3}, ["layer", "starter python-uv", None, None]),
        ({"present": False, "source": "project", "value": None}, ["builtin", "built-in default", None, None]),
        ({"present": False, "source": "user", "value": 2, "readonly": "set in your user config (/u), which overrides the pack"}, ["user", "your config", None, None]),
        ({"present": True, "inherited": 1, "inherited_source": "engine", "source": "project", "value": "@a.b", "readonly": "a reference"}, ["note", "read only", None, None]),
        ({"target": "user", "present": True, "value": 5}, ["mine", "set by you", "clear", "Clear mine"]),
        ({"target": "user", "present": True, "value": 5, "readonly": "locked"}, ["mine", "set by you", None, None]),
        ({"target": "user", "present": False, "value": 25}, ["unset", "not set", None, None]),
    ]
    for field, want in cases:
        got = js([DOM_STUB, "settings.js"], "(({chip, text, action, actionText}) => [chip, text, action, actionText || null])(layerOf(args))", field)
        assert got == want, field

def test_values_read_as_people_write_them():
    got = js([DOM_STUB, "settings.js"], "args.map(shown)", [None, [], ["a", "b"], {"build": "opus", "plan": "x"}, True, False, 0, "s"])
    assert got == ["not set", "none", "a, b", "build: opus, plan: x", "on", "off", "0", "s"]
    assert js([DOM_STUB, "settings.js"], "[sameValue({a: [1, {b: 2, c: 3}]}, {a: [1, {c: 3, b: 2}]}), sameValue(undefined, null), sameValue([1, 2], [2, 1])]", None) == [True, True, False]

def test_a_user_field_your_file_does_not_set_edits_against_nothing():
    field = {"key": ["dashboard", "port"], "label": "Port", "kind": "int", "value": 8765, "present": False, "source": "engine",
             "optional": True, "target": "user"}
    got = js(USER_UI, REC_EL + """const ctl = fieldRow(args, scope).c[1].c[0];
      const ph = ctl.p.placeholder, shownValue = String(ctl.p.value);
      ctl.value = "8765"; ctl.on.input(); const sent = [...scope.edits.values()];
      ctl.value = ""; ctl.on.input(); [ph, shownValue, sent, scope.edits.size]""", field)
    assert got == ["not set · repos use 8765", "", [{"key": ["dashboard", "port"], "value": 8765}], 0]
    flag = {**field, "key": ["workspace", "graph"], "kind": "bool", "value": False}
    sel = js(USER_UI, REC_EL + "const s = fieldRow(args, scope).c[1].c[0]; [s.tag, s.c.map((o) => [o.p.value, o.p.text])]", flag)
    assert sel == ["select", [["", "not set · repos use off"], ["true", "on"], ["false", "off"]]]

def test_use_default_removes_the_line_and_undo_brings_it_back():
    field = {"key": ["defaults", "gate_timeout_min"], "label": "Gate timeout", "kind": "int", "value": 90, "present": True,
             "source": "project", "inherited": 30, "inherited_source": "engine", "target": "project", "help": "h"}
    got = js(USER_UI, REC_EL + """const row = fieldRow(args, scope); const side = scope.rows.get(keyId(args.key)).side;
      const before = side.c.map((n) => n.p.text); side.c[1].p.onclick();
      const after = scope.rows.get(keyId(args.key)); const sent = [...scope.edits.values()];
      const notes = after.side.c.map((n) => n.p.text); const ph = after.row.c[1].c[0].p.placeholder;
      after.side.c[2].p.onclick(); [before, sent, notes, ph, scope.edits.size, row.p.class]""", field)
    assert got[0] == ["this pack", "Use default (30)"]
    assert got[1] == [{"key": ["defaults", "gate_timeout_min"], "value": None}]
    assert got[2] == ["this pack", "line removed: uses 30", "↺ Undo"] and got[3] == "line removed · uses 30"
    assert got[4] == 0 and got[5] == "frow"

def test_an_overridden_pack_field_links_to_its_your_settings_field():
    ro = "set in your user config (/home/u/.config/agentflow/config.yaml), which overrides the pack"
    field = {"key": ["hitl", "remind_after_h"], "label": "Remind after", "kind": "int", "value": 2, "present": True, "source": "user",
             "target": "project", "readonly": ro, "hint": "change it under Your settings", "pack_value": 4}
    user = {"sections": [{"id": "budgets", "fields": [{"key": ["defaults", "run_budget_usd"]}]},
                         {"id": "reminders", "fields": [{"key": ["hitl", "remind_after_h"]}]}]}
    got = js(ROW_UI, REC_EL + """ui = {repo: null}; userSettings.data = args.user; const row = fieldRow(args.field, scope);
      const over = row.c[3]; const all = []; const walk = (n) => { if (n && n.p && n.p.text !== undefined) all.push(n.p.text);
      ((n && n.c) || []).forEach((k) => typeof k === "string" ? all.push(k) : walk(k)); }; walk(over);
      [all.join(""), over.c.find((n) => n.tag === "a").p.href, row.c[1].c[0].p.disabled]""", {"field": field, "user": user})
    assert got[0] == "Your user config sets 2 over this pack's 4. Change it in Your settings ▸"
    assert got[1] == "#/settings/you/reminders?key=hitl.remind_after_h" and got[2] is True
```

These existing tests are updated in place:
- `test_a_lines_field_is_a_textarea_that_sends_its_lines_to_its_own_scope` and `test_a_cleared_user_field_the_file_does_not_set_is_not_sent` read the control as `row.c[1].c[0]` instead of `row.c[1]`.
- `test_removing_every_row_of_a_user_models_map_deletes_your_key` is unchanged (`mapInput`'s signature stays).
- `REC_EL` gains `replaceChildren(...k)` (sets `c`) and `replaceWith(n)` (no-op).
- A new list `ROW_UI = [VIEWS_STUB, DOM_STUB, "run.js", "repos.js", "settings.js", "user_settings.js"]` serves the override test, because its link comes from `routeHash`.

These are deleted:
- `test_each_settings_field_says_where_it_saves` (D5). Task 3's footer test replaces it.
- `test_a_field_row_names_where_it_saves_and_points_a_user_set_field_to_your_settings`, replaced by `test_an_overridden_pack_field_links_to_its_your_settings_field`.

- [x] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py -k "layer_of or read_as_people or edits_against_nothing or use_default or overridden_pack or lines_field or cleared_user" --import-mode=prepend -q`
Expected: FAIL. `layerOf` and `sameValue` aren't defined, and the row is still the old two-column one.

- [x] **Step 3: Implement the helpers in `settings.js`**

- `sameValue` compares canonical JSON: object keys sorted recursively, `undefined` read as `null`.
- `shown` renders a boolean as `on`/`off` and a map as `k: v` in its own key order.
- `sourceText` maps `"engine"` → `engine default`, `"starter:<n>"` → `starter <n>`, `"user"` → `your config`, and anything else → `this pack`.
- `baseOf` is `null` for a user field with `present` false, and `field.value` otherwise.
- `valueOf` is the edit's `value` if `scope.edits` holds one, and `baseOf(field)` otherwise.
- `layerOf` follows the test's table, in this order: a user field, then `readonly` (`user` when `source === "user"`, else `note`), then `present` with `inherited_source`, then `present`, then `source`. A `readonly` field never gets an action.
- `editNote`:
  - A `null` edit gives `line removed: uses <shown(inherited)>` when the field has `inherited_source`, `cleared: each repository's own value applies` for a user field, and `line removed` otherwise.
  - Any other edit gives `was <shown(baseOf)>`.
- `placeholderOf`:
  - A user field that isn't present, has no edit and has a non-null `value` gives `not set · repos use <shown(value)>`.
  - A `null` edit on a field with `inherited_source` gives `line removed · uses <shown(inherited)>`.
  - An `optional` field, or a user field, gives `not set`.
  - Anything else gives `""`.
- `userSectionOf` gives the id of the section whose `fields` hold the same key.

- [x] **Step 4: Rebuild `setEdit`, the controls and the row**

- `setEdit` deletes the edit when `sameValue(value, baseOf(field))` and sets it otherwise. The old `unset` special case is subsumed.
- Every control reads `valueOf` and `placeholderOf`:
  - A user `bool` is a `<select>` with the options `""` (its placeholder, or `not set`), `true` (`on`) and `false` (`off`).
  - A pack `bool` is `label.switch` holding the checkbox and a `span`. It sends `box.checked || baseOf(field) !== null ? box.checked : null`.
  - A map's add button reads `+ Add an entry`. A user map that isn't set shows its placeholder as a `div.muted` above the rows.
- `fieldRow` returns `div.frow` (plus ` changed` when it has an edit) with the children `[left, ctl, side, over?]`:
  - **left**: `div.lbl` (holding the `label for=id` as today), `div.help` when there is help, and `button.key` with the dotted key. Its click copies the key: `navigator.clipboard.writeText(k).then(() => toast("Copied " + k), () => toast("Press Ctrl-C / ⌘C to copy " + k))`.
  - **ctl**: the control, then `div.sub` with `field.readonly` when the chip is `note`, or when it is `user` with no `hint`.
  - **side** (`div.side`): `span.layer.<chip>` with its text, then either `span.was` (the `editNote`) and `button` `↺ Undo` (which calls `undoEdit`), or, with no edit and an action, `button` with `actionText`, which calls `setEdit(field, null, scope)` and then `refreshRow(field, scope, true)`.
  - **over**: only when the field has a `hint` and a `pack_value` key. It is `div.over`: `Your user config sets `, `b(shown(value))`, ` over this pack's `, `b(shown(pack_value))`, `. `, then an `a` reading `Change it in Your settings ▸` whose `href` is `routeHash({view: "settings", scope: "you", section: userSectionOf(userSettings.data, field.key), key: field.key.join(".")})`.
- `refreshRow(rebuild=false)` toggles `changed` on the row and `replaceChildren`s the side. With `rebuild=true` it `replaceWith`s a fresh `fieldRow`.
- `undoEdit` deletes the edit, then calls `refreshRow(..., true)` and `scope.update(field)`.
- Delete `saveBadge` and `same`.

- [x] **Step 5: Run the tests to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py --import-mode=prepend -q`
Expected: PASS

- [x] **Step 6: Lint, then the commit point**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Commit (interactive only): `git add agentflow/dashboard_ui/settings.js agentflow/tests/test_dashboard_js.py && git commit -m "Give each Settings field a layer chip and its one action, and link an overridden pack field to Your settings"`

---

### Task 3: The page: scope switch, nav, one group at a time and the sticky footer

**Depends on:** Task 1, Task 2

**Files:**
- Modify: `agentflow/dashboard.html` (`#settings-view` markup; CSS)
- Modify: `agentflow/dashboard_ui/settings_page.js` (pure counts and footer text, then the DOM)
- Modify: `agentflow/dashboard_ui/settings.js` (`loadSettings`, `showRepoSettings`, `reviewSettings`, `discardSettings`, listeners), `agentflow/dashboard_ui/user_settings.js`, `agentflow/dashboard_ui/main.js` (`show`, `route`, the empty start)
- Create: `agentflow/tests/fixtures/js/_settings_stub.js` (a new file: the existing `_page_stub.js`, `PAGE_STUB` in `test_dashboard_js.py:936`, is the repository switcher's five-line stub and stays as it is)
- Test: `agentflow/tests/test_dashboard_js.py`, `agentflow/tests/test_dashboard.py::test_the_page_shell_loads_user_settings_after_settings`

**Interfaces:**
- Consumes: Task 1's route and `settle`/`pickScope`/`readPlaces`/`toggleOpen`/`dotOf`. Task 2's `fieldRow`, `layerOf`, `valueOf` and `scope.rows`.
- Produces (in `settings_page.js`):
  - `sectionMarks(section, edits: Map) -> {set: number, total: number, dot: "pend"|null}`, where `set` counts `present` fields.
  - `pendingOf(edits: Map, yamlDirty: boolean) -> number`.
  - `needsLoad(entering: boolean, scope: {data, edits, yamlDirty?}) -> boolean`, which is `(entering || !scope.data) && !scope.edits.size && !scope.yamlDirty`.
  - `footLine({pending, text: boolean, file, sha: string|null, problem: string|null}) -> string`.
  - `otherLine(scope, n) -> string|null`.
  - `sectionNote(section, rescans) -> string`.
  - `settingsPage = {scope, section, key, want, places}`.
  - `openSettings(route)` and `renderSettingsPage()`.
  - `settingsEdited(field)`, which is both scopes' `update`.

- [x] **Step 1: Write `_settings_stub.js` and the failing tests**

The stub defines:
- `nodes`/`$` as `_form_stub.js` does, with `append`, `focus()`, `scrollIntoView()` (sets `scrolled`) and `classList.add`.
- An `el` that records `{tag, p, c, on, classList, addEventListener, replaceChildren, replaceWith, focus, scrollIntoView, querySelector}`:
  - `focus` sets `focused` and `scrollIntoView` sets `scrolled`.
  - `querySelector` returns the first descendant whose tag is in the comma-separated list.
  - A `p.onclick` is also stored as `on.click`.
- `walkAll(node)`, which lists a node and every descendant, and `texts(node)`, which lists every `p.text` and string child under a node.
- `document` and `window`, each with `addEventListener() {}`, and `window.scrollTo() {}`.
- `location = {hash: ""}`, and `history.replaceState(_, __, h)`, which pushes `h` onto `replaced` and sets `location.hash`.
- A `Map`-backed `localStorage`, `requestAnimationFrame = (f) => f()` and `matchMedia = () => ({matches: false})`.
- `toast`, `confirm`, `api` and `loadRepos` recorders.
- `ui = {repos: {repos: [{id: "a", name: "a", state: "live"}]}, repo: null, multi: false, view: "settings"}`.

`PAGE = [VIEWS_STUB, SETTINGS_STUB, "repos.js", "run.js", "settings.js", "user_settings.js", "settings_page.js"]`. Change `SP` to `[SETTINGS_STUB, "settings_page.js"]`.

```python
def _repo_data():  # three groups; the page must render one
    def f(k, present=False, **kw):
        return {"key": k, "label": ".".join(k), "kind": "int", "value": 1, "present": present,
                "source": "project" if present else "engine", "target": "project", "help": "", **kw}

    return {"path": "/r/.agentflow/config.yaml", "sha256": "a" * 64, "text": "version: 1\n", "protected": ["version"],
            "protected_sources": {}, "groups": [{"id": "runs", "title": "Runs"}, {"id": "agents", "title": "Agents and models"},
                                               {"id": "github", "title": "GitHub"}],
            "sections": [{"id": "run-defaults", "group": "runs", "title": "Run defaults", "note": "", "fields": [f(["defaults", "a"], True), f(["defaults", "b"])]},
                         {"id": "recovery", "group": "runs", "title": "Recovery", "note": "", "fields": [f(["recovery", "c"])]},
                         {"id": "agent-claude", "group": "agents", "title": "Agent: claude", "note": "", "fields": [f(["agents", "claude", "d"])]},
                         {"id": "ci", "group": "github", "title": "CI", "note": "", "fields": [f(["ci", "poll_s"], True), f(["ci", "e"])]}]}

ROWS = "walkAll(nodes['set-body']).filter((n) => /^frow/.test(n.p && n.p.class || '')).map((n) => n.c[0].c.find((k) => k.p.class === 'key').p.text)"
HEADS = "walkAll(nodes['set-nav']).filter((n) => n.p && n.p.class === 'gh').map((n) => [n.p['aria-expanded'], n.c.map((k) => k.p ? k.p.text : k)])"

def test_the_page_renders_one_group_and_the_nav_opens_only_its_group():
    got = js(PAGE, """settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      openSettings({scope: null, section: null, key: null}); [ROWS_, HEADS_, replaced, localStorage.getItem('agentflow-settings')]"""
             .replace("ROWS_", ROWS).replace("HEADS_", HEADS), _repo_data())
    rows, heads, replaced, stored = got
    assert rows == ["defaults.a", "defaults.b", "recovery.c"]  # the Runs group only
    assert [h[0] for h in heads] == ["true", "false", "false"] and heads[0][1][-1] == "1/3" and heads[2][1][-1] == "1/2"
    assert replaced == ["#/settings/repo/run-defaults"]  # #/settings reopened on the first section, the address rewritten
    assert json.loads(stored)["repo"] == {"section": "run-defaults", "open": ["runs"]}

def test_an_edit_survives_navigation_and_dots_a_collapsed_group():
    got = js(PAGE, """settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      openSettings({scope: 'repo', section: 'ci', key: null});
      const ctl = settings.rows.get(keyId(['ci', 'poll_s'])).row.c[1].c[0]; ctl.value = '7'; ctl.on.input();
      openSettings({scope: 'repo', section: 'run-defaults', key: null});
      const toggle = walkAll(nodes['set-nav']).find((n) => n.p && n.p.class === 'gh' && n.c.includes('GitHub')); toggle.p.onclick();
      const dots = walkAll(nodes['set-nav']).filter((n) => n.p && n.p.class === 'gh').map((n) => walkAll(n).some((k) => k.p && k.p.class === 'pend'));
      openSettings({scope: 'repo', section: 'ci', key: null});
      [String(settings.rows.get(keyId(['ci', 'poll_s'])).row.c[1].c[0].p.value), dots, nodes['set-count-repo'].textContent]""",
             _repo_data())
    assert got == ["7", [False, False, True], "1"]  # kept in its control; GitHub collapsed shows the dot

def test_settings_loads_on_entering_or_with_no_data_never_on_a_section_click():
    got = js(SP, """const s = (data, n, dirty) => ({data, edits: new Map(Array.from({length: n}, (_, i) => [i, 1])), yamlDirty: dirty});
      [needsLoad(true, s({}, 0, false)), needsLoad(false, s({}, 0, false)), needsLoad(false, s(null, 0, false)),
       needsLoad(true, s({}, 1, false)), needsLoad(true, s({}, 0, true))]""", None)
    assert got == [True, False, True, False, False]

def test_a_key_in_the_address_focuses_its_field_once():
    got = js(PAGE, """settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      openSettings({scope: 'repo', section: 'ci', key: 'ci.poll_s'});
      const entry = settings.rows.get(keyId(['ci', 'poll_s'])); const first = [entry.row.scrolled, entry.row.c[1].c[0].focused, replaced.length];
      renderSettingsPage(); [first, !!settings.rows.get(keyId(['ci', 'poll_s'])).row.scrolled]""", _repo_data())
    assert got == [[True, True, 0], False]  # focused, the address kept as is; a later render does not focus it again

def test_a_section_the_new_pack_lacks_falls_back_and_rewrites_the_address():
    got = js(PAGE, """settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      openSettings({scope: 'repo', section: 'agent-codex', key: null}); [settingsPage.section, replaced]""", _repo_data())
    assert got == ["run-defaults", ["#/settings/repo/run-defaults"]]

def test_the_footer_names_the_file_and_the_other_scope():
    line = "footLine(args)"
    assert js(SP, line, {"pending": 0, "text": False, "file": "/r/c.yaml", "sha": "a" * 64, "problem": None}) == \
        "No unsaved changes · /r/c.yaml · sha256 aaaaaaaaaaaa"
    assert js(SP, line, {"pending": 3, "text": False, "file": "/r/c.yaml", "sha": "a" * 64, "problem": None}) == \
        "3 unsaved changes → /r/c.yaml"
    assert js(SP, line, {"pending": 1, "text": True, "file": "/r/c.yaml", "sha": "a" * 64, "problem": None}) == \
        "Unsaved edits in the text → /r/c.yaml"
    assert js(SP, line, {"pending": 0, "text": False, "file": "/u/c.yaml", "sha": None, "problem": "it is a symlink"}) == \
        "it is a symlink · No unsaved changes · /u/c.yaml · the file does not exist yet"
    assert js(SP, "[otherLine('repo', 1), otherLine('you', 2), otherLine('repo', 0)]", None) == \
        ["1 unsaved in Your settings ▸", "2 unsaved in the repository ▸", None]
```

These existing tests are updated in place:
- `test_a_user_config_that_cannot_be_edited_renders_every_field_disabled`: open the `you` scope with `openSettings`, then read the inputs from `set-body`'s rows and the error from `set-foot-status`. `set-review` is still disabled.
- `test_only_the_workspace_folders_section_carries_the_restart_note`: now asserts `sectionNote` (pure) on its two sections.
- `test_an_empty_start_asks_for_a_folder_and_hides_the_repository_form`, renamed `…disables_the_repository_scope`:
  - With no repository: the scope is `you`, `user-prompt` is shown, `ucfg-workspace-roots` is focused, `set-scope-repo` is disabled with the title `no repository yet`, and no `/api/config` request is made.
  - After a repository appears: the button is enabled and `set-repo-name` reads `Repository · billing`.
- `test_the_folder_prompt_goes_once_a_save_lists_a_repository` and `test_a_user_save_reloads…`: `renderUserSettings` becomes `renderSettingsPage`.
- The `loadSettings` request-order test (about line 1149): its stub `renderSettings` becomes `renderSettingsPage`.
- `test_dashboard.py::test_the_page_shell_loads_user_settings_after_settings` asserts the shell's ids (File Structure list) and the order `set-scope-you` < `set-nav` < `set-body` < `set-review`. It no longer looks for `user-reload`, `user-review`, `settings-repo` or `set-mode-*`.

- [x] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py agentflow/tests/test_dashboard.py::test_the_page_shell_loads_user_settings_after_settings --import-mode=prepend -q`
Expected: FAIL. `openSettings` isn't defined and the shell ids are missing.

- [x] **Step 3: Rebuild `#settings-view` in `dashboard.html`**

The shell holds, in order:
- `div.sethead`: an `h2` "Settings", then `span.seg[role=group][aria-label="Which file"]` with the two scope buttons, each holding its `span.chip.warn` count (hidden at 0).
- The two scope lines, which keep today's two `.set-note` sentences:
  - `#scope-you`: "Your own settings, for every repository and over each one's pack. Saving writes `<code id=user-path>` once it loads with every repository; comments and layout stay as they are. Only these fields are written: edit anything else in the file by hand."
  - `#scope-repo`: "Saving writes `<code id=settings-path>` after `agentflow validate`'s checks pass. Comments and layout stay as they are. The dashboard uses the new config at once. A running run picks it up when its next phase starts, and new runs start with it. Commit the change like any other edit."
- `#user-prompt`, unchanged.
- `div.set-layout`, holding `nav#set-nav.snav[aria-label="Settings sections"]` and a `div` with `#set-body` and the existing `#settings-text`.
- `div#set-foot.foot`, holding the status, the other-scope link, a `span.grow`, Discard, Review and save, and `<kbd>⌘S</kbd>`.

The CSS:
- Copy the prototype's rules (lines 74–148: `.sethead`, `.scopeline`, `.layout` as `.set-layout`, `.snav`, `.sec`, `.frow`, `.layer`, `.switch`, `.mrow`, `.checks`, `.foot`) and its `.seg` and `kbd`, each prefixed with `#settings-view `.
- Add the `--hl` and `--soft` tokens to `:root` and the dark block, with the prototype's values.
- Add `#settings-view { padding-bottom: 72px; }` so the footer covers no row.
- In `@media (max-width: 900px)`, the layout is one column and the nav is static. `.frow` becomes one column, with `.side` as a row of chip and action.
- Delete the `.set-bar`, `.set-note`, `.set-grid`, `.set-section`, `.set-field*`, `.save-badge`, `.set-scope` and `.set-title` rules.

- [x] **Step 4: Implement the page in `settings_page.js`**

- **Pure helpers:**
  - `pendingOf` is `edits.size + (yamlDirty ? 1 : 0)`.
  - `footLine` prefixes `problem · ` when there is a problem.
  - `sectionNote` appends " This dashboard serves one repository, so it takes a workspace change only after a restart." to a section holding a `workspace.*` `list` field when `rescans === false`.
- **`openSettings(route)`** sets `settingsPage.want = route` and calls `renderSettingsPage()`.
- **`renderSettingsPage()`**:
  - Draw the header for the current scope:
    - The scope is `pickScope(want.scope, !nothingToShow(ui.repos, ui.multi, ui.repo))`, or the current one when there is no `want`.
    - `set-repo-name` reads `Repository · ` + `settingsRepoName()`, or `Repository` with no name.
    - `set-scope-repo` is disabled, with the title `no repository yet`, when there is nothing to show.
    - Each count is `pendingOf` of its scope.
    - The current scope's line is shown and the other hidden.
    - `user-prompt` is shown only for the `you` scope with `emptyStart(ui.repos)`.
  - If the scope's data hasn't loaded, draw the footer ("loading…") and stop. The load calls this again.
  - If there is a `want`:
    - `settle` it against `settingsPage.places[scope]`, using `matchMedia("(max-width: 900px)").matches` as `narrow`.
    - Store `{section, open}` and write `localStorage[SETTINGS_PLACES_KEY]` inside `try`.
    - When `rewrite` is true, `history.replaceState(null, "", routeHash({view: "settings", scope, section, key: want.key}))`.
    - Set `settingsPage.key = want.key`, then clear `want`.
  - Draw the nav, the body and the footer.
- **`renderSettingsNav()`**: for each of `data.groups` that holds a section:
  - A `button.gh` with `data-g`, `aria-expanded`, `aria-controls="set-ng-<scope>-<group>"`, `span.chev` "▸", the group title, and, when it is collapsed, a dot: `span.pend` from `dotOf` of its sections' `sectionMarks(...).dot`. It ends with `span.n` `set/total`.
  - Its click calls `toggleOpen`, stores and writes the places, redraws the nav, and refocuses the same heading.
  - Under it, `div.gl#set-ng-…`, hidden when collapsed, with one `a` per section: `href` is `routeHash({view: "settings", scope, section: id})`, `aria-current="page"` on the current one, then its dot, title and `span.n` `set/total`.
- **`renderSettingsBody()`**:
  - Clear the scope's `rows`. For each section of the current section's group, draw `section.panel.sec#set-sec-<scope>-<id>`: its `div.sh` (`h3` title and `p` note; a `you` section gets `sectionNote`), then `fieldRow` for each field. A `you` field is passed as a read-only copy when `!data.editable`, using the error text, as today.
  - Then, in `requestAnimationFrame`:
    - If `settingsPage.key` names a drawn row: `scrollIntoView({block: "center"})`, add `flash`, focus its first enabled `input, select, textarea`, then set `settingsPage.key = null`.
    - Otherwise scroll the section into view, or the window to the top for the group's first section.
    - If `userSettings.focusRoots` is set: focus `ucfg-workspace-roots` and clear the flag, as today.
- **`renderSettingsFoot()`**:
  - The file is the `you` scope's `userSettings.data.path` (with `sha` `null` when `!exists`) or `settings.data.path`.
  - `problem` is the scope's load error, or for `you`, `data.error` (prefixed "Your user config does not load: " when it is editable, as today).
  - `set-foot-other` shows `otherLine`, with `href` `routeHash({view: "settings", scope: other})`.
  - Discard is disabled at 0 pending. Review and save is disabled at 0 pending, or for `you` when `!editable`.
- **`settingsEdited(field)`** redraws the counts, the nav and the footer. Set `settings.update = settingsEdited` (with `rows`, `settings` is the repository scope object itself) and `userSettings.update = settingsEdited`.
- **The buttons:**
  - The scope buttons set `location.hash = routeHash({view: "settings", scope})`.
  - `set-review` calls `reviewUserSettings` or `reviewSettings`, by scope.
  - `set-discard` calls `discardUserSettings` or `discardSettings`.

- [x] **Step 5: Trim the old renderers and hook up the route**

- **`settings.js`:**
  - `loadSettings` success sets `$("settings-yaml").value = data.text`, clears `settings.failed`, edits and `yamlDirty`, then calls `renderSettingsPage()`. An error sets `settings.failed = "Could not load the config: " + message` and calls `renderSettingsPage()`.
  - `showRepoSettings` drops the `settings-repo` and title code and calls `renderSettingsPage()` when there is nothing to show.
  - `discardSettings` confirms, then calls `loadSettings()`. With Reload gone from the bar (§4.4), Discard is how to re-read the file. SU3 adds "Reload, keeping my edits".
  - Delete `renderSettings`, `settingsMode`, `updateSettingsBar`, `repoScope`, `pendingCount`, and the `set-mode-*` and `set-reload` listeners.
- **`user_settings.js`:**
  - Its load success and error call `renderSettingsPage()`, the error going through `userSettings.failed`.
  - `discardUserSettings` confirms, then calls `loadUserSettings()`.
  - Delete `renderUserSettings`, `updateUserBar` and the three listeners.
- **`main.js`:**
  - `route()` calls `show(where.view, where)`.
  - `show(view, where)` records `entering = ui.view !== view` before it sets `ui.view`. On Settings it calls `loadUserSettings()` when `needsLoad(entering, userSettings)` and `showRepoSettings()` when `needsLoad(entering, settings)`, then `openSettings(where || {scope: null, section: null, key: null})`.
  - The empty start's `history.replaceState` uses `routeHash({view: "settings", scope: "you", section: "workspace", repo: null})`.

- [x] **Step 6: Run the tests to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py agentflow/tests/test_dashboard.py agentflow/tests/test_portability.py --import-mode=prepend -q`
Expected: PASS

- [x] **Step 7: Look at it in a browser**

Run `bin/agentflow dashboard` and open Settings. Check against the prototype:
- The scope switch, the scope line and the nav, with only Runs open.
- A field row's chip and action.
- The footer, sticky while you scroll.
- A window under 900 px wide: the nav sits above the content and the rows stack.

Note anything that differs from the prototype in the task's report.

- [x] **Step 8: Lint, then the commit point**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Commit (interactive only): `git add agentflow/dashboard.html agentflow/dashboard_ui/ agentflow/tests/ && git commit -m "Lay out Settings as a scope switch, a nav of collapsible groups and one sticky save bar"`

---

### Task 4: The Protected page, the YAML entry and its guard, ⌘S and `beforeunload`

**Depends on:** Task 3

**Files:**
- Modify: `agentflow/dashboard_ui/settings_page.js`, `agentflow/dashboard_ui/settings.js` (`reviewSettings`, the textarea listener)
- Test: `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: Task 3's `renderSettingsPage`, `renderSettingsNav`, `renderSettingsBody` and `settingsPage`. Task 2's `sourceText`.
- Produces:
  - `protectedRows(data) -> {key, from, chip, how}[]`. `chip` is `"user"`, `"pack"` or `"layer"`, and `how` is `edit your user config by hand` when the source is `user`, else `edit .agentflow/config.yaml, commit, push`.
  - `guardOf(section, formEdits: number, yamlDirty: boolean) -> "form-waits"|"text-waits"|null`.
  - `isSaveKey(ev) -> boolean`.
  - `anyUnsaved(repoEdits: number, yamlDirty: boolean, userEdits: number) -> boolean`.
  - `settingsBody() -> {changes}|{text}|null`, the preview and save body for the repository scope.

- [x] **Step 1: Write the failing tests**

```python
def test_protected_rows_say_where_each_comes_from_and_how_to_change_it():
    data = {"protected": ["version", "workspace", "agents.<name> (all but models)"],
            "protected_sources": {"version": "engine", "workspace": "user"}}
    got = js([SETTINGS_STUB, "settings.js", "settings_page.js"], "protectedRows(args).map((r) => [r.key, r.from, r.how])", data)
    assert got == [["version", "engine default", "edit .agentflow/config.yaml, commit, push"],
                   ["workspace", "your config", "edit your user config by hand"],
                   ["agents.<name> (all but models)", "this pack", "edit .agentflow/config.yaml, commit, push"]]

def test_yaml_and_form_edits_block_each_other():
    got = js(SP, "[guardOf('yaml', 2, false), guardOf('yaml', 0, true), guardOf('ci', 0, true), guardOf('protected', 0, true), guardOf('ci', 1, false)]", None)
    assert got == ["form-waits", None, "text-waits", None, None]
    body = """settings.data = {sha256: 's'}; nodes['settings-yaml'].value = 'new: 1\\n';
      const a = settingsBody(); settings.yamlDirty = true; const b = settingsBody();
      settings.edits.set('k', {key: ['ci', 'poll_s'], value: 7}); [a, b, settingsBody()]"""
    assert js(PAGE, body, None) == [None, {"base_sha256": "s", "text": "new: 1\n"},
                                    {"base_sha256": "s", "changes": [{"key": ["ci", "poll_s"], "value": 7}]}]

def test_the_yaml_entry_waits_while_form_edits_do_and_a_form_section_locks_while_text_does():
    got = js(PAGE, """settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      settings.edits.set(keyId(['ci', 'poll_s']), {key: ['ci', 'poll_s'], value: 7}); settings.edits.set('x', {key: ['ci', 'e'], value: 2});
      openSettings({scope: 'repo', section: 'yaml', key: null});
      const waiting = [nodes['settings-text'].hidden, texts(nodes['set-body']).some((t) => t.startsWith('2 form changes are waiting.'))];
      settings.edits.clear(); settings.yamlDirty = true; openSettings({scope: 'repo', section: 'ci', key: null});
      [waiting, nodes['settings-text'].hidden, settings.rows.get(keyId(['ci', 'poll_s'])).row.c[1].c[0].p.disabled,
       walkAll(nodes['set-nav']).some((n) => n.p && n.p.class === 'pend')]""", _repo_data())
    assert got == [[True, True], True, True, True]  # the YAML entry carries the dot

def test_save_key_and_unsaved_warning():
    keys = [{"key": "s", "metaKey": True}, {"key": "S", "ctrlKey": True}, {"key": "s"}, {"key": "s", "metaKey": True, "shiftKey": True},
            {"key": "s", "ctrlKey": True, "altKey": True}]
    assert js(SP, "args.map(isSaveKey)", keys) == [True, True, False, False, False]
    assert js(SP, "[anyUnsaved(0, false, 0), anyUnsaved(1, false, 0), anyUnsaved(0, true, 0), anyUnsaved(0, false, 2)]", None) == \
        [False, True, True, True]
```

`texts` is a helper in `_settings_stub.js` that lists every `p.text` and string child under a node.

- [x] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py -k "protected_rows or block_each_other or entry_waits or save_key" --import-mode=prepend -q`
Expected: FAIL. `protectedRows`, `guardOf` and `settingsBody` aren't defined.

- [x] **Step 3: Implement**

- **The nav**, in the `repo` scope only, under an `hr`:
  - `a` "🔒 Protected" with `span.n` holding `data.protected.length`.
  - `a` "config.yaml as text", with `span.pend` while `settings.yamlDirty`.
  - Both link with `routeHash({view: "settings", scope: "repo", section: "protected"|"yaml"})`.
- **The body:** `#settings-text` is shown only for `section === "yaml"` with `guardOf(...) === null`, and hidden otherwise.
  - **`protected`**: `section.panel.sec` with the heading "Protected settings" and the note "Commands, fences and paths the runner reads or writes. The dashboard token must not be able to weaken them, so only config.yaml changes them, through git." Under it, a table (Key | Comes from | How to change it) with the key as `code`, `span.layer.<chip>` and the `how` text.
  - **`form-waits`**: the waiting panel (Global Constraints text). Its two buttons call `reviewSettings()` and, after confirming, clear `settings.edits` and redraw.
  - **`text-waits`**: a banner above the group's sections: "Unsaved edits in the text are waiting. The form can't change the file until they are saved or discarded." Its buttons are `Review and save the text` (`reviewSettings()`) and `Discard the text` (confirm, then set the textarea to `settings.data.text`, clear `yamlDirty` and redraw). Every row renders from a read-only copy (`readonly: "the text editor holds unsaved edits"`).
- **`settingsBody()`** returns `{base_sha256, changes}` while `settings.edits.size`, `{base_sha256, text}` while `yamlDirty`, and `null` otherwise. `reviewSettings` uses it and returns with none.
- **The footer** in the `repo` scope uses `footLine({pending: pendingOf(...), text: !settings.edits.size && settings.yamlDirty, ...})`.
- **The textarea's input listener** sets `yamlDirty` and then calls `settingsEdited()`. The Tab handler stays.
- **⌘S:** one `document` keydown listener. With `ui.view === "settings"` and `isSaveKey(ev)`: call `ev.preventDefault()`, then click `set-review` unless it is disabled. `isSaveKey` is `(metaKey || ctrlKey) && !altKey && !shiftKey && key.toLowerCase() === "s"`.
- **`beforeunload`:** `if (anyUnsaved(settings.edits.size, settings.yamlDirty, userSettings.edits.size)) { ev.preventDefault(); ev.returnValue = ""; }`.

- [x] **Step 4: Run the tests to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py agentflow/tests/test_dashboard.py agentflow/tests/test_portability.py --import-mode=prepend -q`
Expected: PASS

- [x] **Step 5: Look at it in a browser**

In `bin/agentflow dashboard`:
- Edit two fields, open "config.yaml as text": the waiting panel shows.
- Discard them, then type in the text: the nav dot shows and a form section is locked.
- ⌘S opens Review.
- Reloading the tab with an edit asks first.
- `#/settings/repo/ci?key=ci.poll_s` focuses Poll after a reload.

- [x] **Step 6: Lint, then the commit point**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Commit (interactive only): `git add agentflow/dashboard_ui/ agentflow/tests/ && git commit -m "Add the Protected page and a YAML entry that never drops form edits, with Cmd-S and an unsaved-edits warning"`

---

### Task 5: Docs, changelog, backlog and the release

**Depends on:** Task 4

**Files:**
- Modify: `docs/agentflow-playbook.md:660`, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`
- Test: `agentflow/tests/test_packaging.py` (existing)

- [x] **Step 1: The playbook.** In the paragraph starting "`agentflow config show --effective [PREFIX]`…", replace the two sentences from "The Settings page shows the same values, marks one that is not the pack's with `from engine`…" and from "Every field on the page has a badge…" with these:
  - "The Settings page edits one file at a time: Your settings (your user file) or the repository's pack, named in the line under the header and in the save bar at the bottom, which saves that file only (⌘S / Ctrl+S)."
  - "Its left column groups the sections by job, each with how many of its fields the file states; each field shows where its value comes from (`this pack`, `this pack = default`, `engine default`, `starter <name>`, `built-in default`, `your config`), and a pack line over a lower layer has **Use default** (or **Remove the line** when it repeats that value), which removes the line."
  - "Every section and field has an address (`#/settings/repo/ci?key=ci.poll_s`); the protected keys have a page of their own, and `config.yaml as text` is the YAML editor, which waits while form changes are unsaved, and the other way round."

  Keep the sentences about read-only user-set values, but replace "on a line of its own, \"change it under Your settings\"" with "a link to that field under Your settings".
- [x] **Step 2: Version and changelog.** Read `main`'s version with `git show origin/main:pyproject.toml` (both `pyproject.toml` and `pack.ENGINE_VERSION` were 3.36 on this branch's fork, so the default is 3.37; if `main` has moved past that, bump one minor past `main`) and bump one minor past it:
  - In `CHANGELOG.md` under `## [Unreleased]`, add `### Changed` with one line: "Settings is one page per file: a Your settings / Repository switch, a nav of collapsible groups with counts and unsaved-edit dots, one group shown at a time, a layer chip and Use default / Remove the line on each pack field, a link from an overridden pack field to Your settings, one sticky save bar (⌘S), an address for every section and field, a Protected page, and a YAML editor that never drops form edits (dashboard settings SU2)."
  - Rename `[Unreleased]` to `## [<new version>] - <today>` and add a fresh, empty `## [Unreleased]` above it.
  - Set the same version in `pyproject.toml` and `agentflow/pack.py`.
- [x] **Step 3: The backlog.** The backlog file already has the item `dashboard-settings-su2` (`status: ready`). An agentflow run started from it marks it `done` itself, and the backlog file is forbidden to agents in a run, so do not touch it. When you carry this plan out interactively, set its `status: done` in that file and add it to the commit.
- [x] **Step 4: Run the touched tests and the gates**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_config_edit.py agentflow/tests/test_dashboard.py agentflow/tests/test_dashboard_js.py agentflow/tests/test_portability.py --import-mode=prepend -q`
Expected: PASS
Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Run: `bin/agentflow validate` → `0 warnings`
The full suite is the verify gate (`engine_tests`). Interactively, run it once before the PR.
- [x] **Step 5: The commit point**

Commit (interactive only): `git add docs/agentflow-playbook.md CHANGELOG.md pyproject.toml agentflow/pack.py && git commit -m "Document the Settings layout and release it"`

---

## Not in this plan

- **SU3, find and fix** (spec §8):
  - Search across both scopes with `/`, and the `All | Set in this pack | Unsaved` filters, with `q`/`show` in the address and nav counts that turn into match counts. A search opening exactly the groups with matches (Verification SU2's "searching `budget`…" line) ships with it.
  - Inline bounds checks, the red row and red dots, and the footer's "Fix N fields first ▸".
  - Marking a row from a Review issue.
  - The Phases table (§4.6). Until then Phases renders as 18 plain rows, and Approvals and autonomy (30 rows) stays within the cap.
  - The 409 reload that keeps edits ("Reload, keeping my edits").
- **SU4, the workspace picker:** path lists, the folder browser, the default select and `repos_added`/`repos_dropped`. Plan it with `security-and-hardening`.
