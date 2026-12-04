# Dashboard Settings SU3: find and fix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make any setting reachable with `/` and a few letters, and show every error on the row that can fix it. This slice adds:
- search across both files and the protected keys;
- the `All | Set in this pack | Unsaved` filters;
- bounds checks while typing;
- Review's validate errors marked on their rows;
- the Phases table;
- a 409 conflict that reloads and keeps the edits.

**Architecture:** This slice changes only the page. SU2 gave the page its shell, its nav, its row and its footer. SU3 adds the following on top:
- In `settings.js`: pure checks (`problemOf`, `issueKeys`, `invalidEdits`, `keptEdits`, `tableOf`) and an error line on each row.
- In `settings_page.js`: the search and filter helpers (`matchWords`, `fieldMatches`, `hitParts`, `filterOpen`, `isFindKey`), a results body, the table, the footer's Fix link and the conflict dialog.
- In `run.js`: `q` and `show` in the address.

The server already returns everything this needs: field bounds, `row`/`column`/`layout`, validate `issues` with dotted paths, and `err.status === 409`.

**Tech Stack:** Plain JS (no framework, no build), `el()`/`textContent` from `core.js`; pytest + node (`conftest.py`'s `js`/`js_async`).

**Spec:** `docs/specs/agentflow-dashboard-settings-proposal.md` (approved): §4.3 (the invalid row), §4.4 (the Fix link, issue-to-row marking, Reload keeping edits), §4.5, §4.6, §4.9 (`q`, `show`), §4.11 "Conflict", §7 `test_dashboard_js.py`, §8 slice SU3, Verification SU3. Prototype: `docs/specs/agentflow-dashboard-settings-prototype.html` (`problem`, `visible`, `openGroups`, `hl`, `phasesTable`, `searchResults`, and CSS lines 76–78, 139–143, 171–172). SU2's plan: `docs/plans/2026-12-04-agentflow-harness-settings-su2-layout.md`. This run's plan is the reviewed SU3 plan `docs/plans/2026-12-04-agentflow-harness-settings-su3-find-and-fix.md`, checked against SU2's merged code (PR #105) and given its task dependencies.

## Global Constraints

- **Base: SU2, on `main`.** SU2 is merged (PR #105). Every function and id named here as existing is SU2's, and each was checked in this branch's code:
  - `settings.js`: `keyId`, `sameValue`, `baseOf`, `valueOf`, `shown`, `setEdit`, `undoEdit`, `fieldInput`, `refreshRow`, `fieldRow`, `loadSettings`, `reviewSettings`.
  - `settings_page.js`: `readPlaces`, `settle`, `sectionMarks(section, edits)`, `protectedRows`, `settingsPage`, `settingsScopeObject`, `settingsLink(scope, section)` (a `const`), `settingsModel`, `renderSettingsNav`, `sectionNode(model, section)`, `placeView`, `renderSettingsChrome`, `renderSettingsPage`, `openSettings`.
  - `user_settings.js`: `loadUserSettings`, `reviewUserSettings`. `run.js`: `settingsRoute`, `routeHash`, `viewHash`.
  - Tests: `_settings_stub.js` (`walkAll`, `texts`, `replaced`, `toasts`, `asked`), and in `test_dashboard_js.py` `DOM_STUB`, `SP`, `PAGE`, `_repo_data`, `ROWS`, `HEADS`.
  - `dialog(title, body, onOk, okText)` lives in `dialogs.js`, which `PAGE` doesn't load, so Task 1 adds a recorder to the stub.
- **No server change.** No route, response key or Python behaviour changes. Only tests import Python. If a step seems to need a new API field, stop and report it.
- **The server stays the authority** (§9): the page's checks only hold Review back for edits it can prove are out of bounds. Every save still goes through `/api/config/preview|save` and `/api/user-config/preview|save`, unchanged.
- **`textContent` for every string**: labels, help, keys, values, issue messages, the query. Highlights are `mark` elements with `text`, never markup. A query is matched as plain text, never as a `RegExp`.
- **No project strings** in the engine (`test_portability.py`). Engine dependencies stay stdlib + `pyyaml>=6`.
- **Golden files** `agentflow/tests/fixtures/explain/*.txt` stay byte-identical.
- **Exact texts:**
  - Bounds: `must be at least <min>`, `must be more than <min>` (`exclusive_min`), `must be at most <max>`, `must be a whole number`, `must be a number`, `needs a value`, `must be one line of text, at most 500 characters`. A map's value problem is prefixed `each value `.
  - Footer: `Fix <n> field first ▸` / `Fix <n> fields first ▸`.
  - Search: the input has the placeholder `Find a setting: a word, or a key like ci.poll_s` and the `aria-label` `Find a setting`. The filters read `All`, `Set in this pack` (Your settings: `Set by you`), and `Unsaved`, or `Unsaved (<n>)` when n > 0.
  - Results: `<n> field(s) match “<q>” across both files. Edits here count toward the file each one saves to.`, the empty state `No setting matches “<q>”.`, and the headings `Your settings`, `Repository · <name>` and `Protected (read-only here)`.
  - Filter empty states: `Nothing is set in this pack.`, `Nothing is set by you.` and `No unsaved change.`, each followed by a link `Show all`.
  - Conflict: the dialog's title is `The file changed on disk` and its body is the server's message. Its button reads `Reload, keeping my edits`. When the pending change is text, the button reads `Reload the file` and the body adds `Your edits in the text can't be kept: copy them first if you need them.` The toast afterwards reads `the file changed on disk; <n> of your edits still apply`.
- **Addresses** (§4.9): `#/[repo/<id>/]settings[/<you|repo>[/<section>]][?key=…&q=…&show=set|changed]`. The parameters are written in that order. `key` needs a section, and `q` and `show` need a scope. While a search or filter is on, a nav link, a scope button and the address rewrite keep `q` and `show`. The Protected and YAML entries, the Fix link and the override link drop them.
- **In a run, the runner commits.** No step creates a branch, commits or pushes. Each task ends with its tests and the lint, and its last step is a commit point that an interactive executor commits and a run leaves to the runner.
- **Lint:** `uvx ruff@0.17.4 check .` prints `All checks passed!` at the end of every task. No `noqa`: a test helper is a `def`, never an assigned `lambda` (E731).
- **Security:** no task touches a file on the security overlay's list (`overlays.security.when_paths`). Three inputs here are untrusted, and these are the checks:
  - **The query** comes from the address or the input. It is only lowercased and compared with `indexOf`, never built into a `RegExp`, a selector or markup. It reaches the page only as `textContent` (the input's value, `mark` text, the summary line).
  - **Issue messages and the 409 message** are server text that can quote config values. Each is a `p`'s or `div.err`'s text, never markup.
  - **Every `href`** (the Fix link, `Show all`, the filters, the nav) is built by `routeHash`, never from a config string. An issue's `path` is only compared with field keys, and a path that names no field marks nothing.

## File Structure

| File | Responsibility | Interface added or changed |
|---|---|---|
| `agentflow/dashboard_ui/settings.js` | Checks, the row, review and load | Pure: `problemOf`, `issueKeys`, `invalidEdits`, `keptEdits`, `tableOf`. DOM: `rowProblem`, and `fieldRow(field, scope, words?)` registers `{row, side, err, ctl}`. `refreshRow` updates the error line in place. `settings.issues` is a new Map |
| `agentflow/dashboard_ui/user_settings.js` | Your settings' review and load | `userSettings.issues`, issue marking, the 409 path |
| `agentflow/dashboard_ui/settings_page.js` | The page | Pure: `matchWords`, `fieldMatches`, `hitParts`, `filterOpen`, `isFindKey`, `useTable`. `sectionMarks(section, edits, bad?)`. DOM: `problemFields`, `setSearch`, `resultsNode`, `tableNode`, `conflictDialog`, `reloadKeeping`. `settingsPage` gains `q`, `show` and `temp`. `settingsLink(scope, section, extra?)` |
| `agentflow/dashboard_ui/run.js` | Routes | The settings route gains `q` and `show` |
| `agentflow/dashboard.html` | Shell and CSS | `.sethead` gains the search input and the filter group. The footer gains `#set-foot-fix`. CSS for `.search`, `mark.hit`, `.resgrp`, `.dim`, `.matrix` and `.empty` |
| `agentflow/tests/fixtures/js/_settings_stub.js` | The node page | `classList.toggle` edits `p.class`. `$` nodes get `close`, `blur` and `select`. New `dialogs`/`dialog` and `diffNode` recorders |
| `agentflow/tests/test_dashboard_js.py`, `agentflow/tests/test_dashboard.py` | Tests | Below, per task |
| `docs/agentflow-playbook.md`, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`, `backlog.yml` | Docs and release | Task 5 |

New shell ids:
- In the header: `set-q`, `set-show-all`, `set-show-set` and `set-show-changed`.
- In the footer: `set-foot-fix`, an `a.bad` placed after `span.grow` and before Discard.

## Review Focus

1. **Typing keeps the row.** An out-of-range keystroke updates the row's error line and its `invalid` class in place. A rebuild would take the caret away mid-number. Pinned in Task 1, which checks that the row node is the same after two inputs.
2. **An edit in a search result counts toward its own file.** A Your settings row edited while the Repository scope is shown raises the `you` count and the footer's "1 unsaved in Your settings ▸", not the repository's. Pinned in Task 2.
3. **A query is text, not a pattern.** `(min)`, `a.b` and `*` match literally, and case is ignored. Pinned in Task 2 (`hitParts`, `fieldMatches`).
4. **A conflict reload resends nothing stale.** After the reload, these edits are dropped: one equal to the new file's value, one on a field that is now read-only, a "remove the line" on a line that is gone, and one on a key that left the form. Pinned in Task 4 (`keptEdits`).
5. **A search can't slip a form edit past unsaved text (D6).** With text edits waiting, a Repository result row is read-only, and a Your settings row stays editable. Pinned in Task 2.

---

### Task 1: Inline bounds checks, Review's issues on their rows and the Fix link

**Depends on:** none

**Files:**
- Modify: `agentflow/dashboard_ui/settings.js` (helpers, `fieldRow`, `refreshRow`, `setEdit`, `undoEdit`, `loadSettings`, `reviewSettings`)
- Modify: `agentflow/dashboard_ui/user_settings.js` (`userSettings`, `loadUserSettings`, `reviewUserSettings`)
- Modify: `agentflow/dashboard_ui/settings_page.js` (`sectionMarks`, `renderSettingsNav`, `renderSettingsChrome`)
- Modify: `agentflow/dashboard.html` (`#set-foot-fix`)
- Modify: `agentflow/tests/fixtures/js/_settings_stub.js`
- Test: `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Produces (in `settings.js`):
  - `problemOf(field, value) -> string|null`. A `null` value is fine when `field.optional`, when `field.target === "user"` or when `field.inherited_source` is set, and `needs a value` otherwise.
  - `rowProblem(field, scope) -> string|null`: `problemOf` of the field's edit when it has one, else `scope.issues.get(keyId(field.key))`, else `null`.
  - `issueKeys(issues: {level, path, message}[], sections) -> Map<keyId, string>`. Only `error` issues count. A path names the field whose dotted key equals it, or else the field with the longest dotted key that the path starts with, followed by `.`. Several messages for one field are joined with `"; "`, and a path that names no field is left out.
  - `invalidEdits(sections, edits: Map) -> {section: string, key: string}[]`: the edits `problemOf` refuses, in display order, with `key` dotted.
  - `settings.issues` and `userSettings.issues`, each a `Map<keyId, string>`.
- Produces (in `settings_page.js`):
  - `sectionMarks(section, edits, bad?: (field) => boolean)`: its `dot` is `"bad"` when `bad` holds for any field, then `"pend"` as before.
  - `problemFields(model) -> {section, key}[]`: every field where `rowProblem` holds, in display order.

- [ ] **Step 1: Extend the stub, then write the failing tests**

In `_settings_stub.js`:
- `el`'s `classList.toggle(cls, on)` adds or removes `cls` among `p.class`'s space-separated words. With no `on`, it flips the word.
- `$` nodes gain `close() {}`, `blur() {}` and `select() {}`.
- Add `var dialogs = []; var dialog = (title, body, onOk, okText) => { dialogs.push({ title, body, onOk, okText }); };` and `var diffNode = () => null;`.

Add `from agentflow import config_edit` to the imports of `test_dashboard_js.py` (or the style the file's other Python imports use).

```python
BOUNDS = [  # (field definition, value): the page and _check_value must agree on accept or refuse
    ({"kind": "int", "min": 1}, 1), ({"kind": "int", "min": 1}, 0), ({"kind": "int", "min": 1}, 1.5), ({"kind": "int", "min": 1}, "x"),
    ({"kind": "int", "min": 0, "max": 1000000}, 1000000), ({"kind": "int", "min": 0, "max": 1000000}, 1000001),
    ({"kind": "number", "min": 0, "exclusive_min": True}, 0), ({"kind": "number", "min": 0, "exclusive_min": True}, 0.01),
    ({"kind": "number"}, "abc"), ({"kind": "text"}, ""), ({"kind": "text", "allow_empty": True}, ""), ({"kind": "text"}, "x" * 501),
    ({"kind": "map", "value_kind": "int", "min": 0}, {"a": -1}), ({"kind": "map", "value_kind": "number", "min": 0}, {"a": 0.5}),
    ({"kind": "enum", "options": ["a", "b"]}, "a"), ({"kind": "bool"}, True),
]

def test_the_page_and_the_server_agree_on_a_value_out_of_bounds():
    def check(f, v):
        return js([DOM_STUB, "settings.js"], "problemOf(args.f, args.v)", {"f": {"key": ["a"], "target": "project", **f}, "v": v})
    for fdef, value in BOUNDS:
        assert (check(fdef, value) is None) == (config_edit._check_value({"label": "X", **fdef}, value) is None), (fdef, value)
    assert check({"kind": "int", "min": 1}, 0) == "must be at least 1"
    assert check({"kind": "number", "min": 0, "exclusive_min": True}, 0) == "must be more than 0"
    assert check({"kind": "int", "max": 10}, 11) == "must be at most 10"
    assert check({"kind": "int"}, "1.5") == "must be a whole number"
    assert check({"kind": "map", "value_kind": "int", "min": 0}, {"a": -1}) == "each value must be at least 0"
    assert [check({"kind": "int"}, None), check({"kind": "int", "optional": True}, None),
            check({"kind": "int", "inherited_source": "engine"}, None), check({"kind": "int", "target": "user"}, None)] == \
        ["needs a value", None, None, None]

def test_an_issue_finds_the_field_it_names():
    secs = [{"fields": [{"key": ["ci", "poll_s"]}, {"key": ["agents", "claude", "models"]}]}]
    issues = [{"level": "error", "path": "ci.poll_s", "message": "a"}, {"level": "error", "path": "ci.poll_s", "message": "b"},
              {"level": "error", "path": "agents.claude.models.build", "message": "c"}, {"level": "error", "path": "agents.claude", "message": "d"},
              {"level": "warning", "path": "ci.poll_s", "message": "w"}, {"level": "error", "path": "", "message": "e"},
              {"level": "error", "path": "ci.poll", "message": "f"}]
    got = js([DOM_STUB, "settings.js"], "[...issueKeys(args.i, args.s)]", {"i": issues, "s": secs})
    assert got == [['["ci","poll_s"]', "a; b"], ['["agents","claude","models"]', "c"]]

def test_an_out_of_range_edit_is_marked_on_its_row_and_holds_review_back():
    data = _repo_data()
    data["sections"][0]["fields"][0].update({"label": "Step timeout", "min": 1})
    got = js(PAGE, """settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      openSettings({scope: 'repo', section: 'run-defaults', key: null});
      const entry = settings.rows.get(keyId(['defaults', 'a'])); const ctl = entry.row.c[1].c[0];
      ctl.value = '0'; ctl.on.input();
      const bad = [entry.row.p.class, texts(entry.err), nodes['set-review'].disabled, nodes['set-foot-fix'].hidden,
                   nodes['set-foot-fix'].textContent, nodes['set-foot-fix'].href,
                   walkAll(nodes['set-nav']).some((n) => n.p && n.p.class === 'bad-dot')];
      ctl.value = '5'; ctl.on.input();
      [settings.rows.get(keyId(['defaults', 'a'])).row === entry.row, bad, entry.row.p.class, entry.err.hidden,
       nodes['set-review'].disabled, nodes['set-foot-fix'].hidden]""", data)
    assert got[0] is True  # typed twice, never rebuilt
    assert got[1] == ["frow changed invalid", ["must be at least 1"], True, False, "Fix 1 field first ▸",
                      "#/settings/repo/run-defaults?key=defaults.a", True]
    assert got[2:] == ["frow changed", True, False, True]

def test_a_review_issue_marks_its_row_until_the_field_is_edited():
    got = js_async(PAGE, """settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      openSettings({scope: 'repo', section: 'ci', key: null});
      const e = settings.rows.get(keyId(['ci', 'e'])).row.c[1].c[0]; e.value = '3'; e.on.input();
      api = async () => ({changed: true, ok: false, diff: '', issues: [{level: 'error', path: 'ci.poll_s', message: 'must be a finite number, 0 or more'},
        {level: 'warning', path: 'ci.e', message: 'w'}, {level: 'error', path: 'gates', message: 'g'}]});
      await reviewSettings();
      const row = () => settings.rows.get(keyId(['ci', 'poll_s'])).row;
      const marked = [row().p.class, texts(row()).includes('must be a finite number, 0 or more'),
                      settings.rows.get(keyId(['ci', 'e'])).row.p.class, nodes['set-foot-fix'].textContent, nodes['set-review'].disabled, dialogs.length];
      const c = row().c[1].c[0]; c.value = '9'; c.on.input();
      [marked, row().p.class, nodes['set-foot-fix'].hidden]""", _repo_data())
    assert got == [["frow invalid", True, "frow changed", "Fix 1 field first ▸", False, 1], "frow changed", True]
```

In `test_the_marks_of_a_section_and_the_pending_count`, add the case `sectionMarks(sec, new Map(), (f) => f.key[1] === 'c')` → `{"set": 1, "total": 2, "dot": "bad"}`.

In the same file, add a Your settings case to the issue test or to a new two-line test. `reviewUserSettings` with an answer whose issue path is `defaults.run_budget_usd` sets `userSettings.issues` to that one key.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py -k "out_of_bounds or issue_finds or out_of_range or review_issue or marks_of_a_section" --import-mode=prepend -q`
Expected: FAIL. `problemOf` and `issueKeys` aren't defined, and there is no `set-foot-fix`.

- [ ] **Step 3: Implement the checks and the row's error line in `settings.js`**

- `problemOf` mirrors `_check_value`/`_number_ok`:
  - `int` and `number`: a boolean, a non-number or a non-finite number is refused, and so is a non-integer for `int`. Then `min` is checked (strictly with `exclusive_min`), then `max`.
  - `text`: an empty or blank value is refused unless `allow_empty` allows `""`. A value longer than 500 characters, or holding `\n`, is refused.
  - `map`: each value is checked as `{kind: value_kind || "text", min}`, and the first problem gets the `each value ` prefix.
  - Every other kind gives `null`.
- `fieldRow(field, scope)`:
  - It adds an `err` node, a `div.err` with `aria-live="polite"`, as the `ctl` column's last child. The node holds `rowProblem`'s text and is `hidden` when there is none.
  - The row's class gains ` invalid` when there is a problem.
  - It registers `{row, side, err, ctl}`.
- `refreshRow(field, scope, false)` toggles `changed` and `invalid` and refreshes the side, as before. It also sets the error with `err.replaceChildren(...(p ? [p] : []))` and `err.hidden = !p`.
- `setEdit` and `undoEdit` delete `scope.issues`' entry for the key before they refresh the row.
- `loadSettings`/`loadUserSettings` clear `issues` on success.
- After a preview answers, `reviewSettings`/`reviewUserSettings` replace the scope's `issues` with `issueKeys(result.issues || [], data.sections)` and call `renderSettingsPage()` before opening the dialog.
- `reviewSettings` returns early with `toast("Fix the marked fields first")` while `invalidEdits(settings.data.sections, settings.edits)` isn't empty. The YAML waiting panel's button calls it directly. `reviewUserSettings` does the same with its own edits.

- [ ] **Step 4: Implement the marks and the Fix link in `settings_page.js` and the shell**

- `renderSettingsNav` passes `(f) => !!rowProblem(f, model.obj)` to `sectionMarks`, so a section and a collapsed group carry `bad-dot`.
- `renderSettingsChrome`:
  - It computes `problemFields(settingsModel(scope))`. `#set-foot-fix` is hidden with none. Otherwise its text is the Fix text and its `href` is `routeHash({view: "settings", scope, section: first.section, key: first.key})`.
  - `set-review` is also disabled while `invalidEdits(data.sections, obj.edits)` isn't empty.
- `dashboard.html` gets `<a id="set-foot-fix" class="bad" hidden></a>` after `span.grow`.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py --import-mode=prepend -q`
Expected: PASS (the SU2 tests too).

- [ ] **Step 6: Lint, then the commit point**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Commit (interactive only): `git add agentflow/dashboard_ui/ agentflow/dashboard.html agentflow/tests/ && git commit -m "Check Settings values against their bounds while typing and mark Review's errors on the rows they name"`

---

### Task 2: Search across both files, the filters, and `q`/`show` in the address

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/dashboard_ui/run.js` (`settingsRoute`, `viewHash`)
- Modify: `agentflow/dashboard_ui/settings_page.js` (helpers, `settingsPage`, `settingsLink`, `openSettings`, nav, body, chrome, listeners)
- Modify: `agentflow/dashboard_ui/settings.js` (`fieldRow`'s `words`)
- Modify: `agentflow/dashboard.html` (`.sethead`, CSS)
- Test: `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: Task 1's `rowProblem` and `sectionMarks(…, bad)`.
- Produces:
  - The settings route gains `q: string|null` (trimmed, `null` when empty) and `show: "set"|"changed"|null`, and `routeHash` writes both.
  - `matchWords(q) -> string[]`: lowercased words split on whitespace, with empty ones dropped.
  - `fieldMatches(field, section: {title}, group: {title}, words) -> boolean`: every word occurs in the label, the dotted key, the help, the section title or the group title (lowercased substring). With no words, it is true.
  - `hitParts(text, words) -> [string, boolean][]`: the text cut into pieces, with `true` on each occurrence of any word. The scan runs left to right and takes the longest word at each position. Case is ignored, and the original letters are kept.
  - `filterOpen(groupIds, counts: {[id]: number}, temp: [string, boolean][]) -> string[]`: the groups whose count is above 0, with `temp`'s clicks applied, in nav order.
  - `isFindKey(ev) -> boolean`: `ev.key === "/"` with no Meta, Ctrl or Alt, and a target that isn't an `INPUT`, `TEXTAREA` or `SELECT` and isn't `isContentEditable`.
  - `settingsPage.q`, `settingsPage.show` and `settingsPage.temp`.
  - `settingsLink(scope, section, extra?)` writes the current `q` and `show` unless `extra` overrides them.
  - `setSearch(text)`.
  - `fieldRow(field, scope, words?)`.

- [ ] **Step 1: Write the failing tests**

In `test_a_settings_route_parses_and_formats_both_ways`:
- Replace the `q and show are SU3's` line with `assert back("#/settings/repo/ci?q=x&show=set") == "#/settings/repo/ci?q=x&show=set"`.
- Add `"#/settings/repo?q=budget"` and `"#/settings/you/budgets?key=defaults.run_budget_usd&q=budget&show=changed"` to the round trips.
- Extend the parsed dict check with `"q": "x", "show": "set"`.
- Add these parse cases:
  - `pick("#/settings/repo?show=other")` gives `show` `null`.
  - `?q=%20%20` gives `q` `null`.
  - `#/settings?q=x` gives `q` `null`, because there is no scope.

```python
def test_search_matches_label_key_help_and_titles_as_plain_text():
    f = {"key": ["defaults", "run_budget_usd"], "label": "Run budget (USD)", "help": "soft cap per run"}
    cases = [("budget", True), ("RUN_BUDGET", True), ("soft cap", True), ("run defaults", True), ("runs", True),
             ("budget poll", False), ("(usd)", True), ("*", False), ("", True)]
    got = js(SP, "args.cases.map(([q]) => fieldMatches(args.f, {title: 'Run defaults'}, {title: 'Runs'}, matchWords(q)))", {"f": f, "cases": cases})
    assert got == [want for _, want in cases]
    assert js(SP, "hitParts(args, matchWords('(min) a.b'))", "Step timeout (min) for a.b and A.B") == \
        [["Step timeout ", False], ["(min)", True], [" for ", False], ["a.b", True], [" and ", False], ["A.B", True]]

def test_a_search_opens_exactly_the_groups_with_a_match_until_it_is_cleared():
    ids = ["runs", "agents", "github"]
    got = js(SP, "[filterOpen(args.ids, args.n, []), filterOpen(args.ids, args.n, [['runs', false], ['github', true]])]",
             {"ids": ids, "n": {"runs": 2, "agents": 1, "github": 0}})
    assert got == [["runs", "agents"], ["agents", "github"]]

def test_slash_finds_a_setting_unless_the_reader_is_typing():
    evs = [{"key": "/", "target": {"tagName": "BODY"}}, {"key": "/", "target": {"tagName": "INPUT"}},
           {"key": "/", "ctrlKey": True, "target": {"tagName": "BODY"}}, {"key": "/", "target": {"tagName": "DIV", "isContentEditable": True}},
           {"key": "?", "target": {"tagName": "BODY"}}]
    assert js(SP, "args.map(isFindKey)", evs) == [True, False, False, False, False]

KEYS = "walkAll(nodes['set-body']).filter((n) => /^frow/.test(n.p && n.p.class || '')).map((n) => texts(n.c[0].c.find((k) => k.p.class === 'key')).join(''))"
GHEADS = "walkAll(nodes['set-nav']).filter((n) => n.p && /^gh\\b/.test(n.p.class || '')).map((n) => [n.p['aria-expanded'], n.p.class, n.c[n.c.length - 1].p.text])"

def _budget_data():
    repo = _repo_data()
    repo["sections"][0]["fields"].append({"key": ["defaults", "run_budget_usd"], "label": "Run budget (USD)", "kind": "number", "value": 25,
                                          "present": False, "source": "engine", "target": "project", "help": ""})
    repo["protected"] = ["version", "agents.<name> (all but session_budget_usd)"]
    user = {"path": "/u/c.yaml", "sha256": "b" * 64, "exists": True, "editable": True, "groups": [{"id": "runs", "title": "Runs"}],
            "sections": [{"id": "budgets", "group": "runs", "title": "Budgets", "note": "", "fields": [
                {"key": ["defaults", "run_budget_usd"], "label": "Run budget (USD)", "kind": "number", "value": 25, "present": False,
                 "source": "engine", "target": "user", "optional": True}]}]}
    return {"repo": repo, "user": user}

def test_a_search_lists_both_files_and_an_edit_counts_toward_its_own_file():
    got = js(PAGE, """settings.data = args.repo; userSettings.data = args.user;
      openSettings({scope: 'repo', section: 'ci', key: null, q: 'budget', show: null});
      const heads = walkAll(nodes['set-body']).filter((n) => n.p && n.p.class === 'resgrp').map((n) => n.p.text);
      const keys = KEYS_; const prot = texts(nodes['set-body']).filter((t) => t.startsWith('agents.<name>')).length;
      const marks = walkAll(nodes['set-body']).filter((n) => n.tag === 'mark').length > 0; const nav = GHEADS_;
      const ctl = userSettings.rows.get(keyId(['defaults', 'run_budget_usd'])).row.c[1].c[0]; ctl.value = '30'; ctl.on.input();
      [heads, keys, prot, marks, nav, nodes['set-count-you'].textContent, nodes['set-count-repo'].hidden, nodes['set-foot-other'].textContent]"""
             .replace("KEYS_", KEYS).replace("GHEADS_", GHEADS), _budget_data())
    heads, keys, prot, marks, nav, you, repo_hidden, other = got
    assert heads == ["Your settings", "Repository · a", "Protected (read-only here)"]
    assert keys == ["defaults.run_budget_usd", "defaults.run_budget_usd"] and prot >= 1 and marks
    assert [n[0] for n in nav] == ["true", "false", "false"] and [n[2] for n in nav] == ["1", "0", "0"]
    assert "dim" in nav[1][1] and "dim" not in nav[0][1]  # groups with no match are collapsed and dimmed
    assert you == "1" and repo_hidden is True and other == "1 unsaved in Your settings ▸"

def test_the_set_filter_lists_what_the_file_states_in_every_group():
    got = js(PAGE, """settings.data = args.repo; userSettings.data = args.user;
      openSettings({scope: 'repo', section: 'run-defaults', key: null, q: null, show: 'set'});
      const c = settings.rows.get(keyId(['ci', 'poll_s'])).row.c[1].c[0]; c.value = '7'; c.on.input();
      [KEYS_, GHEADS_.map((n) => n[2]), nodes['set-show-set'].textContent, nodes['set-show-set']['aria-pressed'],
       nodes['set-show-changed'].textContent, nodes['set-foot-other'].href]""".replace("KEYS_", KEYS).replace("GHEADS_", GHEADS), _budget_data())
    assert got[0] == ["defaults.a", "ci.poll_s"] and got[1] == ["1", "0", "1"]  # the counts are the fields the file states
    assert got[2:5] == ["Set in this pack", "true", "Unsaved (1)"]
    assert got[5] == "#/settings/you?show=changed"  # the other scope's link opens its Unsaved filter (§4.4)

def test_a_search_while_the_text_holds_edits_leaves_repository_rows_read_only():
    got = js(PAGE, """settings.data = args.repo; userSettings.data = args.user; settings.yamlDirty = true;
      openSettings({scope: 'repo', section: 'ci', key: null, q: 'budget', show: null});
      [settings.rows.get(keyId(['defaults', 'run_budget_usd'])).row.c[1].c[0].p.disabled,
       userSettings.rows.get(keyId(['defaults', 'run_budget_usd'])).row.c[1].c[0].p.disabled]""", _budget_data())
    assert got == [True, False]

def test_clearing_the_search_restores_the_address_and_the_remembered_groups():
    got = js(PAGE, """settings.data = args.repo; userSettings.data = args.user;
      openSettings({scope: 'repo', section: 'ci', key: null}); setSearch('budget'); const during = replaced[replaced.length - 1];
      setSearch('  '); [during, replaced[replaced.length - 1], GHEADS_.map((n) => n[0]), settingsPage.q]"""
             .replace("GHEADS_", GHEADS), _budget_data())
    assert got == ["#/settings/repo/ci?q=budget", "#/settings/repo/ci", ["false", "false", "true"], None]
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py -k "settings_route or plain_text or exactly_the_groups or slash_finds or both_files or set_filter or text_holds or clearing_the_search" --import-mode=prepend -q`
Expected: FAIL. The route has no `q`, and `matchWords` isn't defined.

- [ ] **Step 3: Implement the route in `run.js`**

- `settingsRoute` reads `q` and `show` from the same `URLSearchParams`, only when there is a scope.
- `viewHash` builds one `URLSearchParams` from `key` (with a section), `q` and `show` (with a scope), in that order, and appends it when it isn't empty.
- Update the header comment's settings shape.

- [ ] **Step 4: Implement search and the filters in `settings_page.js`, `settings.js` and the shell**

- **The state.** `openSettings(route)` sets `q` and `show` from the route. When either differs from before, it also resets `temp` to `[]`.
- **Filtering.** `filtering()` is `!!(q || show)`. A field is visible when its own scope passes `show` (`set`: `present`; `changed`: its scope's `edits` has it) and `fieldMatches` passes with `matchWords(q)`.
- **The nav while filtering:**
  - A section's count is its visible fields, and a group's count is the sum.
  - The open groups are `filterOpen(...)`.
  - A head or link with a count of 0 gets ` dim`.
  - A heading click updates `temp` (`[id, !isOpen]`, which replaces any earlier entry for `id`) and isn't saved to the places.
  - Outside a filter, the nav is SU2's.
- **The body while filtering** is `resultsNode(model)`, whatever the section is, and the text editor stays hidden:
  - With a query, both scopes are drawn: Your settings first, then the Repository when it has a model. Each scope has a `div.resgrp` heading. A filter with no query draws only the current scope, with no heading.
  - Each section with visible fields is `sectionNode(model, section, words, visibleFields)` and always holds plain rows.
  - With a query: after both scopes come the protected keys whose text `fieldMatches` with that query. They appear under `Protected (read-only here)` as a table of `protectedRows` (Key | Comes from | How to change it), with the key highlighted. Then the summary line, as the results' first child.
  - The empty states are in Global Constraints. `Show all` links to `settingsLink(scope, section, {show: null})`.
  - Clear both scopes' `rows` before drawing. Return the current scope's drawn sections as panels, so `placeView` scrolls to the routed section.
- **`fieldRow(field, scope, words)`.** With words, the label and the `button.key` hold `hitParts` pieces (`mark.hit` with `text` for a hit, plain strings otherwise). Without words, both stay exactly as SU2 built them.
- **The links.**
  - `settingsLink(scope, section, extra)` passes `{view: "settings", scope, section, key: null, q: settingsPage.q, show: settingsPage.show, ...extra}` to `routeHash`.
  - The Protected and YAML entries pass `{q: null, show: null}`.
  - The Fix link and the override link stay without `q` or `show`.
  - `set-foot-other` passes `{show: "changed", q: null}` (§4.4).
- **The shell** (`.sethead`, after the scope group):
  - `span.grow`.
  - `span.search` holding `input#set-q[type=search]` and `<kbd>/</kbd>`.
  - `span.seg[role=group][aria-label=Show]` with `set-show-all`, `set-show-set` and `set-show-changed`. A click sets `location.hash = settingsLink(scope, settingsPage.section, {show: v})`.
  - `renderSettingsChrome` sets the filters' text and `aria-pressed`. `Unsaved (n)` counts the current scope's `edits.size`. It sets `set-q`'s value only when its trimmed text differs from `q`, so typing keeps trailing spaces.
- **The CSS**: the prototype's `.sethead .search …` (lines 76–78), `.resgrp`, `.empty`, `mark.hit { background: var(--hl); color: inherit; }` and `.snav .dim { opacity: .45; }`, each under `#settings-view`.
- **`setSearch(text)`**:
  - `q` is the trimmed text, or `null`.
  - If it changed: reset `temp`, call `history.replaceState(null, "", settingsLink(scope, settingsPage.section))`, then `renderSettingsPage()`.
- **The listeners:**
  - `set-q` `input` calls `setSearch(value)`.
  - `set-q` `keydown` Escape sets the value to `""`, calls `setSearch("")` and blurs the input.
  - A `document` keydown with `ui.view === "settings" && isFindKey(ev)` calls `preventDefault()`, then focuses and selects `set-q`.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py agentflow/tests/test_dashboard.py agentflow/tests/test_portability.py --import-mode=prepend -q`
Expected: PASS

- [ ] **Step 6: Look at it in a browser**

In `bin/agentflow dashboard`, open Settings and check these:
- `/` then `budget` lists the three user budgets, the three pack budgets and `agents.claude.session_budget_usd`, plus the protected `agents.<name>` rule (Verification SU3).
- The nav opens exactly Runs and Agents and models.
- Reloading keeps `?q=budget`.
- Esc clears the search.
- `Set in this pack` reads as a diff.

Note anything that differs from the prototype in the task's report.

- [ ] **Step 7: Lint, then the commit point**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Commit (interactive only): `git add agentflow/dashboard_ui/ agentflow/dashboard.html agentflow/tests/ && git commit -m "Find any Settings field from both files with a search, and filter the page to what the file sets or what is unsaved"`

---

### Task 3: The Phases table

**Depends on:** Task 1, Task 2

**Files:**
- Modify: `agentflow/dashboard_ui/settings.js` (`tableOf`, `refreshRow`)
- Modify: `agentflow/dashboard_ui/settings_page.js` (`settingsModel` keeps `layout`, `useTable`, `tableNode`, `sectionNode`, `placeView`)
- Modify: `agentflow/dashboard.html` (CSS `.matrix`)
- Test: `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: Task 1's `rowProblem` and the `{row, side, err, ctl}` entry. Task 2's `filtering()`.
- Produces:
  - `tableOf(fields) -> {columns: string[], rows: {name: string, cells: (field|null)[]}[]}|null`. Columns and rows come in order of first appearance, and a missing cell is `null`. The answer is `null` when any field lacks a string `row` or `column`.
  - `useTable(section, filtering: boolean, hasProblem: boolean) -> boolean`: `section.layout === "table" && !filtering && !hasProblem && tableOf(section.fields) !== null`.
  - A table cell's entry is `{row: tr, side: null, err: null, ctl: td, group: <the row's fields>}`. `refreshRow` on an entry with no `side` sets `changed` on the `tr` when any field of `group` has an edit. `placeView` focuses through `entry.ctl`.

- [ ] **Step 1: Write the failing tests**

```python
def _phase(row, col, leaf, **kw):
    base = {"key": ["phases", row, leaf], "label": f"{row}: {col}", "kind": "bool", "value": True, "present": True,
            "source": "project", "target": "project", "row": row, "column": col}
    return {**base, **kw}

PHASES = {"id": "phases", "group": "approvals", "title": "Phases", "note": "", "layout": "table", "fields": [
    _phase("define", "A human approves", "needs_approval"), _phase("define", "Resolver first", "resolve"),
    _phase("define", "Model (by role)", "model", kind="text", optional=True, value=None, present=False),
    _phase("build", "A human approves", "needs_approval"),
    _phase("build", "Model (by role)", "model", kind="map", value_kind="text", value={"default": "opus", "build": "sonnet"})]}

def test_table_of_builds_rows_and_columns_from_the_fields_alone():
    got = js([DOM_STUB, "settings.js"], "(({columns, rows}) => [columns, rows.map((r) => [r.name, r.cells.map((f) => f && f.key.join('.'))])])(tableOf(args))", PHASES["fields"])
    assert got == [["A human approves", "Resolver first", "Model (by role)"],
                   [["define", ["phases.define.needs_approval", "phases.define.resolve", "phases.define.model"]],
                    ["build", ["phases.build.needs_approval", None, "phases.build.model"]]]]
    assert js([DOM_STUB, "settings.js"], "tableOf(args)", [{"key": ["a"], "row": "x"}]) is None

def test_phases_are_one_table_and_plain_rows_under_a_search_or_a_mark():
    data = _repo_data()
    data["groups"].append({"id": "approvals", "title": "Approvals and autonomy"})
    data["sections"].append(PHASES)
    got = js(PAGE, """settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      openSettings({scope: 'repo', section: 'phases', key: null});
      const table = () => walkAll(nodes['set-body']).find((n) => n.tag === 'table');
      const t = table(); const head = texts(t.c[0]); const trs = walkAll(t).filter((n) => n.tag === 'tr').length;
      const entry = settings.rows.get(keyId(['phases', 'define', 'resolve']));
      const box = walkAll(entry.ctl).find((n) => n.tag === 'input'); box.checked = false; box.on.change();
      const summary = texts(walkAll(t).find((n) => n.tag === 'summary'));
      openSettings({scope: 'repo', section: 'phases', key: null, q: 'define', show: null}); const searched = !!table();
      settings.issues.set(keyId(['phases', 'build', 'model']), 'm'); openSettings({scope: 'repo', section: 'phases', key: null, q: null, show: null});
      [head, trs, entry.row.p.class, summary, searched, !!table()]""", data)
    assert got == [["A human approves", "Resolver first", "Model (by role)"], 3, "changed", ["default: opus, build: sonnet"], False, False]
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py -k "table_of or one_table" --import-mode=prepend -q`
Expected: FAIL. `tableOf` isn't defined, and `settingsModel` drops `layout`.

- [ ] **Step 3: Implement**

- `settingsModel` keeps `layout: s.layout === "table" ? "table" : null` on each section.
- `sectionNode` draws `tableNode(model, section)` in place of the rows when `useTable(section, filtering(), section.fields.some((f) => !!rowProblem(f, model.obj)))`.
- `tableNode` builds `table.matrix`:
  - The `thead` has one empty `th` (the row names' column), then one `th` per column, with the `c` class on every column but the last.
  - Each row is a `tr` (class `changed` when a field of the row has an edit). It starts with `td` > `b` with the row's name. Then comes one `td` per cell (`td.c` except in the last column), empty for `null`.
  - A cell holds `fieldInput(field, id, model.obj)`, with the ids as `fieldRow` makes them. A `map` cell holds `details` > `summary` (`shown(valueOf(field, scope))`), then the map editor.
  - Every cell's `input` or `select` (for a switch, its checkbox) gets `aria-label` = `field.label`.
  - Each cell registers its entry (Interfaces). The rows are built from `row` and `column` alone, never from `key` or the title (§4.13).
- `refreshRow` handles an entry with no `side` as in Interfaces. A table cell has no action, so it is never rebuilt.
- `placeView` reads `entry.ctl` where SU2 read `entry.row.c[1]`.
- CSS: the prototype's `.matrix` rules (lines 139–143) under `#settings-view`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py --import-mode=prepend -q`
Expected: PASS

- [ ] **Step 5: Look at it in a browser**

Open Approvals and autonomy:
- Phases is a 6 × 3 table.
- Toggling a switch tints its row and counts in the footer.
- A map model opens from its summary.
- `#/settings/repo/phases?key=phases.plan.needs_approval` focuses that switch.

- [ ] **Step 6: Lint, then the commit point**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Commit (interactive only): `git add agentflow/dashboard_ui/ agentflow/dashboard.html agentflow/tests/ && git commit -m "Show the Phases settings as one table of phases by column"`

---

### Task 4: A conflict reloads and keeps the edits that still apply

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/dashboard_ui/settings.js` (`keptEdits`, the 409 paths of `reviewSettings`)
- Modify: `agentflow/dashboard_ui/user_settings.js` (the 409 paths of `reviewUserSettings`)
- Modify: `agentflow/dashboard_ui/settings_page.js` (`conflictDialog`, `reloadKeeping`)
- Test: `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: SU2's `loadSettings`, `loadUserSettings`, `settingsScopeObject` and `renderSettingsPage`. Task 1's `issues`.
- Produces:
  - `keptEdits(edits: Map, data) -> Map`. It drops these edits:
    - one whose key no field of `data.sections` has;
    - one whose field is `readonly`;
    - one whose value `sameValue`s `baseOf(field)`;
    - a `null` edit on a pack field (`target !== "user"`) that is no longer `present`.

    Every other edit is kept, as `{key, value}`, in its original order.
  - `conflictDialog(scope: "you"|"repo", message: string)`.
  - `reloadKeeping(scope, text: boolean) -> Promise<number>`, which resolves to how many edits it kept.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_reload_keeps_only_the_edits_that_still_apply():
    data = {"sections": [{"fields": [
        {"key": ["a"], "value": 5, "present": True, "target": "project"},
        {"key": ["b"], "value": 3, "present": True, "target": "project"},
        {"key": ["c"], "value": 1, "present": True, "target": "project", "readonly": "set in your user config"},
        {"key": ["d"], "value": 4, "present": False, "source": "engine", "target": "project"},
        {"key": ["e"], "value": 4, "present": True, "inherited": 2, "inherited_source": "engine", "target": "project"},
        {"key": ["u"], "value": 25, "present": False, "target": "user"}]}]}
    edits = [("a", 7), ("b", 3), ("c", 9), ("d", None), ("e", None), ("gone", 1), ("u", 30)]
    got = js([DOM_STUB, "settings.js"], "[...keptEdits(new Map(args.e.map(([k, v]) => [JSON.stringify([k]), {key: [k], value: v}])), args.d).values()]",
             {"e": edits, "d": data})
    assert got == [{"key": ["a"], "value": 7}, {"key": ["e"], "value": None}, {"key": ["u"], "value": 30}]

STALE = "config.yaml changed since the page loaded it; reload the Settings page and redo the change"

def test_a_conflict_reloads_and_keeps_the_edits_that_still_differ():
    fresh = _repo_data()
    fresh["sha256"] = "c" * 64
    fresh["sections"][3]["fields"][1]["value"] = 2  # ci.e now holds what was typed
    got = js_async(PAGE, """settings.data = args.old; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      openSettings({scope: 'repo', section: 'ci', key: null});
      for (const [k, v] of [[['ci', 'poll_s'], '7'], [['ci', 'e'], '2']]) { const c = settings.rows.get(keyId(k)).row.c[1].c[0]; c.value = v; c.on.input(); }
      api = async (path) => { asked.push(path); if (path === '/api/config/preview') { const e = new Error(args.stale); e.status = 409; throw e; } return args.fresh; };
      await reviewSettings(); const d = dialogs[dialogs.length - 1]; const said = d.body.flatMap(texts);
      const closed = await d.onOk();
      [d.title, d.okText, said.includes(args.stale), closed, [...settings.edits.values()], toasts[toasts.length - 1], settings.data.sha256,
       String(settings.rows.get(keyId(['ci', 'poll_s'])).row.c[1].c[0].p.value)]""", {"old": _repo_data(), "fresh": fresh, "stale": STALE})
    assert got == ["The file changed on disk", "Reload, keeping my edits", True, True, [{"key": ["ci", "poll_s"], "value": 7}],
                   "the file changed on disk; 1 of your edits still apply", "c" * 64, "7"]

def test_a_conflict_on_unsaved_text_says_it_cannot_keep_it():
    got = js_async(PAGE, """settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      openSettings({scope: 'repo', section: 'yaml', key: null}); settings.yamlDirty = true; nodes['settings-yaml'].value = 'x: 1\\n';
      api = async (path) => { if (path === '/api/config/preview') { const e = new Error('stale'); e.status = 409; throw e; } return args; };
      await reviewSettings(); const d = dialogs[dialogs.length - 1]; const said = d.body.flatMap(texts); await d.onOk();
      [d.okText, said.includes("Your edits in the text can't be kept: copy them first if you need them."), settings.yamlDirty]""", _repo_data())
    assert got == ["Reload the file", True, False]
```

Add a third test. `reviewUserSettings` with one edit, against an `api` that answers 409 to `/api/user-config/preview` and returns a fresh `/api/user-config`, gives the `Reload, keeping my edits` dialog. Its `onOk` keeps the edit in `userSettings.edits`. The save path is covered by one more case in the repository test or its own test: a preview that answers `ok: true`, then a save that answers 409, calls `$("dlg").close()` and opens the conflict dialog.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py -k "keeps_only or conflict" --import-mode=prepend -q`
Expected: FAIL. `keptEdits` isn't defined, and a 409 only toasts.

- [ ] **Step 3: Implement**

- **On a 409:**
  - When the preview fails with `err.status === 409`, `reviewSettings`/`reviewUserSettings` call `conflictDialog(scope, err.message)` and return.
  - When the save fails with 409, inside the dialog's `onOk`, they call `$("dlg").close()`, then `conflictDialog(...)`, and return `false`.
  - Any other error still toasts, as today.
- **`conflictDialog(scope, message)`**:
  - `text` is `scope === "repo" && !settings.edits.size && settings.yamlDirty`.
  - It calls `dialog("The file changed on disk", [p(message), text ? p(the text note) : null], async () => { await reloadKeeping(scope, text); return true; }, text ? "Reload the file" : "Reload, keeping my edits")`.
- **`reloadKeeping(scope, text)`**:
  1. Copy the scope's `edits`.
  2. Await `loadSettings()` or `loadUserSettings()`.
  3. If the scope has `failed` set, return 0. A failed load leaves the edits in place.
  4. With `text`, return 0 (the load reset the text).
  5. Otherwise fill `edits` with `keptEdits(copy, data)`, call `renderSettingsPage()`, and toast the conflict text with the count. Return the count.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py agentflow/tests/test_dashboard.py --import-mode=prepend -q`
Expected: PASS

- [ ] **Step 5: Look at it in a browser**

Edit a field in Settings, then change `.agentflow/config.yaml` on disk. Review and save gives the conflict dialog. Reload, keeping my edits shows the edit still in its row and the toast.

- [ ] **Step 6: Lint, then the commit point**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Commit (interactive only): `git add agentflow/dashboard_ui/ agentflow/tests/ && git commit -m "Reload Settings after a conflict and keep the edits that still apply"`

---

### Task 5: Docs, changelog, backlog and the release

**Depends on:** Task 1, Task 2, Task 3, Task 4

**Files:**
- Modify: `docs/agentflow-playbook.md` (the Settings paragraph SU2 wrote, which starts "`agentflow config show --effective [PREFIX]`…"), `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`, `backlog.yml`
- Test: `agentflow/tests/test_packaging.py` (existing)

- [ ] **Step 1: The playbook.** After the sentence that ends "…which waits while form changes are unsaved, and the other way round.", add:

  "`/` finds a setting in both files and among the protected keys, and `Set in this pack` (`Set by you`) and `Unsaved` narrow the page to what the file states or what waits to be saved; both are in the address (`?q=budget&show=set`). A value outside a field's bounds is marked on its row as you type and holds Review and save back, a validate error from Review marks the row it names, Phases is one table, and a save that finds the file changed on disk offers **Reload, keeping my edits**."
- [ ] **Step 2: Version and changelog.**
  - This branch starts at `3.40` (`pyproject.toml` and `pack.ENGINE_VERSION`), so the release is `3.41`. First read `main`'s version with `git show origin/main:pyproject.toml`: if `main` has moved past `3.40`, bump one minor past `main`'s instead. Never reuse a version that's on `main`.
  - In `CHANGELOG.md` under `## [Unreleased]`, add `### Added` with one line: "Settings search with `/` across Your settings, the repository's pack and the protected keys; `All | Set in this pack | Unsaved` filters in the address; out-of-range values marked on their row while typing; Review's validate errors marked on the rows they name, with a Fix link in the save bar; Phases as one table; and Reload, keeping my edits after a conflict (dashboard settings SU3)."
  - Rename `[Unreleased]` to `## [<new version>] - <today>` and add a fresh, empty `## [Unreleased]` above it.
  - Set the same version in `pyproject.toml` and `agentflow/pack.py`.
- [ ] **Step 3: The backlog.** `backlog.yml` has the item `dashboard-settings-su3` (`status: ready`). This plan runs in the agentflow run started from it, and the runner marks it `done` itself, so leave `backlog.yml` alone. Only an interactive executor sets its `status: done`.
- [ ] **Step 4: Run the touched tests and the gates**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_config_edit.py agentflow/tests/test_dashboard.py agentflow/tests/test_dashboard_js.py agentflow/tests/test_portability.py --import-mode=prepend -q`
Expected: PASS
Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Run: `bin/agentflow validate` → `0 warnings`
The full suite is the verify gate (`engine_tests`). Interactively, run it once before the PR.
- [ ] **Step 5: The commit point**

Commit (interactive only; in a run the runner commits, without `backlog.yml`): `git add docs/agentflow-playbook.md CHANGELOG.md pyproject.toml agentflow/pack.py backlog.yml && git commit -m "Document Settings search, filters and inline errors, and release them"`

---

## Not in this plan

- **SU4, the workspace picker** (§4.12): path lists, the folder browser, the default select and `repos_added`/`repos_dropped`. Plan it with `security-and-hardening`.
- **A link from a dialog's issue to its row.** The row is marked behind the dialog, and the footer's Fix link leads to it. The spec asks for nothing more.
- **Keeping unsaved text across a conflict.** The text editor saves the whole file, so reapplying it would silently undo the change made on disk. The dialog says so instead (Task 4).
