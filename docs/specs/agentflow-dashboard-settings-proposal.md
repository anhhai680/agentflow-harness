# Proposal: agentflow dashboard Settings — from one long form to a settings page you can find your way around

Status: approved (2026-12-03; open questions settled by grilling the same day, see "Decisions")

Prototype: [agentflow-dashboard-settings-prototype.html](agentflow-dashboard-settings-prototype.html). Open it in a browser. It is a clickable mock built from this repository's real Settings form (`config_edit.form_fields` on `.agentflow/config.yaml`: 117 fields) and the 21 fields of Your settings. Its look comes from [agentflow-dashboard-ux-prototype.html](agentflow-dashboard-ux-prototype.html), which uses the same tokens, panels, segmented buttons, chips, file-list navigation and sticky footer. The orange tags name this document's sections; you can turn them off in the top bar.

Related: `docs/specs/agentflow-dashboard-ux-proposal.md` (approved 2026-11-15; its §5 left the Settings tab "unchanged by this proposal", and this proposal is that follow-up), `docs/agentflow-harness-proposal.md` §3.9 (a config key ships with its Form field), `docs/specs/agentflow-workspace-proposal.md` (Your settings and the user file).

## Objective

A developer opens Settings for one of four jobs:

1. **Change one value** they already have in mind: "raise the gate timeout", "turn on auto-merge's method", "lower my soft budget".
2. **See what this pack changes** compared with the engine's defaults, and why.
3. **Decide where a value belongs**: in this repository's pack, which is committed and shared, or in their own user file, which is personal and covers every repository.
4. **Change something the form can't change**: a protected key, a reference, a removed map entry. That means the YAML text, or git.

Today's page makes every one of these hard (§1). This proposal keeps every rule of the current page (what is editable, what is protected, validate before save, comments kept, one file per save). It changes **how the page is laid out and navigated**, and adds one small capability: **removing a pack line** so the value below the pack applies again.

Success means that a developer who knows which setting they want reaches it in one keystroke and a few letters. They can tell at a glance which file a change goes to and where the current value comes from, and they can't lose an edit without being told.

---

## 1. Evidence

Method: I read `agentflow/dashboard.html` (`#settings-view`), `agentflow/dashboard_ui/settings.js`, `agentflow/dashboard_ui/user_settings.js` and `agentflow/config_edit.py` at `64a4111`, and ran `form_fields` / `user_form_fields` on this repository's pack.

### 1.1 Everything on one scroll

| What | Today |
|---|---|
| Fields on the page at once | **138**: 21 under Your settings, then 117 under This repository |
| Sections on the page at once | **26**: 7 + 19 (17 fixed, one per agent, and Phases), in a grid of cards with no navigation |
| Per row | a label, a `key.path · from <layer>` line, a **"saves to: …" badge**, and the help text. That is 138 identical-looking badges, and the information in them repeats the heading |
| Find a setting | the browser's Find, over 138 rows and two forms |
| Address of a section or a field | none. A reload puts you back at the top of the scroll |
| Section order | the order of `_SECTIONS`, which grew one slice at a time: "Dashboard" holds 15 fields, 4 of them `backlog.*` and 3 of them `dashboard.backlog.*` |

### 1.2 Saving is split and easy to miss

- There are **two save bars** (Your settings and This repository), each with Reload, Discard and Review and save, and the repository's also has Form/YAML. They sit at the top of their own section and **don't stick**. After scrolling to a field in the middle of the repository's form, neither bar is on screen, and the only sign of an unsaved edit is the field's own "(changed)" suffix.
- **A YAML save silently drops the form's edits.** `reviewSettings()` sends `settings.edits` in Form mode and the YAML text in YAML mode. A user who changes three fields, switches to YAML to fix a comment and saves gets the text saved. The three form edits are then cleared by the reload, and no message ever says so.
- **Edit errors show up only in the dialog.** A value outside a field's `min`/`max` is accepted by the input. The error appears after Review and save, as an `issues` list item that names a dotted path, not the field the user is looking at.

### 1.3 Where a value comes from, and what it would be without the pack

- **The source is shown as text** (`· from engine`, `· from starter:python-uv`), and only when it isn't the pack. There's no visual difference between "this pack sets it" and "the engine's default".
- **Of the 24 pack lines that have a value below the pack, 19 just repeat that value** (`defaults.step_timeout_min: 45`, `context.rollover_pct`, `recovery.give_up_h`, …). Nothing on the page shows it. Even if you saw it, the form has no way to remove the line: a non-optional field refuses `null`.
- **A pack field your user file overrides** is read-only, with the text "set in your user config (…), which overrides the pack" and the hint "change it under Your settings". The hint is not a link, and that field is somewhere in the other form, 100 rows up.
- **14 keys appear in both forms** (`dashboard.port`, `board_refresh_s`, `done_shown`, the three budgets, the five usage marks, `hitl.remind_after_h`, and both `models` maps), and nothing connects the two rows.

### 1.4 Protected settings

The protected keys appear as one sentence inside the repository's note: "Protected, so only the file can change them: version; engine; gates; …". That is **38 entries** run together, two of which are long parenthesised rules (`agents.<name> (all but …)`). The text doesn't say how to change them, and search can't find them.

### 1.5 Repeating fields as a flat list

Phases are 18 rows (`define: a human approves`, `define: resolver first`, `define: model`, `plan: a human approves`, …). They are a 6 × 3 table read as a list.

---

## 2. Goals and non-goals

| KPI | Today | Target |
|---|---|---|
| Fields rendered at once | 138 | at most one group: **≤ 30** (the largest group in this pack, Approvals and autonomy, renders 6 phase rows + 12 field rows) |
| Reach a known setting | scroll, or browser Find over two forms | **`/` + a few letters**: search across both files, protected keys included |
| Save controls visible when a field is edited | 0 after scrolling | **always 1 sticky footer** naming the file it writes |
| "Saves to" text | 138 badges | **2 places**: the scope line under the header and the footer |
| Form edits lost to a YAML save | possible, silent | **impossible**: the YAML editor is blocked while form edits wait (§4.8) |
| Out-of-range values found | after Review, as a dotted path | **while typing**, on the row; Review is disabled until fixed |
| Pack lines that repeat the default | invisible (19 of 24 here) | **marked**, with one click to remove the line |
| Address of a section or field | none | **`#/settings/repo/ci?key=ci.poll_s`**, which survives a reload and works with back/forward |

**Non-goals:**
- **No new config key**, and no change to which keys are editable or protected. `_PROTECTED_KEYS`, `PROTECTED`, `AGENT_FREE_KEYS` and `USER_FIELD_KEYS` stay as they are. The four-companion rule for a new key (CLAUDE.md) is unaffected, though a new key's Form field must now also name its group (§4.11).
- **Not the config schema migration** from `agentflow-harness-proposal.md` §3.9 (sections generated from an engine schema). The groups added here are plain data next to `_SECTIONS`, so that migration can carry them later.
- **No `validate` note or `validate --fix` rule for pack lines that repeat a default.** The Settings chip makes them visible, and they are removed one row at a time. Some packs repeat a default on purpose, to pin it against a future engine change. If people want repeated lines removed in bulk, that becomes its own `validate --fix` proposal (`docs/specs/agentflow-validate-fix-proposal.md`'s mechanism).
- **No atomic save across both files.** The pack and the user file have their own hashes, checks and dialogs, and a save writes one of them (D3).
- No framework, bundler or CDN. The page stays plain JS under the same CSP nonce, and the engine stays stdlib + `pyyaml`.
- No change to the security model: `127.0.0.1` only, the token, Host/Origin checks and `textContent` for every string. The one new route is the read-only folder listing of §4.12, confined to your home folder (D13).

---

## 3. Design principles

These are the UX proposal's principles (its §3), applied to Settings:

1. **One file at a time, always named.** The page edits either Your settings (your user file) or the repository's pack, never both in one view. The file is named once, in the scope line and the footer, and never on each row.
2. **Every section and field has an address.** Reload, back/forward and links work, including the link from a pack field to the Your settings field that overrides it.
3. **Humans read labels, not keys.** Labels lead. The dotted key is a small, copyable detail under the label, and search finds both.
4. **Show where a value comes from, visually.** A layer chip on every row says `this pack`, `engine default`, `starter …`, `your config`, `built-in default`, or `this pack = default`.
5. **Show only the actions that apply.** Undo appears only on a changed row, Use default only where a lower layer has a value, and Review and save only when the scope has a valid change.
6. **Same rules as the CLI.** Every save still goes through `config_edit.propose`/`save` (or `propose_user`/`save_user`), with validate before the write.

---

## 4. Design

### 4.1 Page layout and the two scopes

```
┌ Settings  [ Your settings ② | Repository · agentflow-harness ]  [ Find a setting…  / ]  [ All | Set in this pack | Unsaved (3) ] ┐
│ This repository's pack. Saving writes .agentflow/config.yaml after agentflow validate's checks pass; a running run …              │
├──────────────────────┬────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ ▾ RUNS ●        8/12 │ ┌ Run defaults ───────────────────────────────────────────────────────────────────────────────────────────┐│
│   ● Run defaults 6/7 │ │ Step timeout (min)                         [ 45        ]                      (this pack = default)     ││
│     Recovery     2/2 │ │ defaults.step_timeout_min                                                         Remove the line       ││
│     Environment  0/3 │ │ Gate timeout (min)                         [ 90        ]                      (this pack)               ││
│ ▸ AGENTS & MODELS    │ │ each gate command; the engine's full …                                            Use default (30)      ││
│              14/25   │ │ defaults.gate_timeout_min                                                                                ││
│ ▸ APPROVALS    26/30 │ └─────────────────────────────────────────────────────────────────────────────────────────────────────────┘│
│ ▸ …                  │ ┌ Recovery ┐ …                                                                                           │
│ 🔒 Protected      38  │                                                                                                            │
│ config.yaml as text  │                                                                                                            │
└──────────────────────┴────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
 3 unsaved changes → .agentflow/config.yaml   [1 unsaved in Your settings ▸]            Fix 1 field first ▸  [Discard] [Review and save] ⌘S
```

- **Scope switch** (a `.seg` control): **Your settings** | **Repository · `<name>`**. Each button carries a count of its unsaved edits. Switching scope keeps both scopes' edits, as the page already does (`settings.edits`, `userSettings.edits`). Opening the page lands on the Repository scope, except in the empty-start case (§4.10).
- **Scope line**: one sentence naming the file and when a change takes effect. It replaces both of today's `.set-note` blocks and all 138 badges.
- **Two columns** (`.layout`: a 230 px nav, then the content): the section nav (§4.2) on the left, sticky, and on the right the panels of the **group** the selected section belongs to.
- **Sticky footer** (§4.4).

### 4.2 Section navigation and groups

The 19 repository sections and 7 user sections are put into **groups by job**:

| Scope | Group (`id`) | Sections |
|---|---|---|
| Repository | Runs (`runs`) | Run defaults, Recovery, Environment |
| | Agents and models (`agents`) | Agent: `<name>` (one per agent), Effort, Context |
| | Approvals and autonomy (`approvals`) | Phases, Autonomy, Human in the loop |
| | Throughput (`throughput`) | Route, Parallel build, Several runs at once, Usage window |
| | Memory and graph (`memory`) | Memory, Knowledge graph |
| | GitHub (`github`) | Issues, CI, Vulnerabilities |
| | Dashboard and backlog (`dashboard`) | Dashboard, **Backlog** (new: the 7 `dashboard.backlog.*` and `backlog.*` fields move out of Dashboard) |
| Your settings | Workspace (`workspace`) | Workspace, Across repositories |
| | Runs (`runs`) | Budgets, Usage window, Reminders |
| | Models (`models`) | Models |
| | Dashboard (`dashboard`) | Dashboard |

- **Each group in the nav is a collapsible category.** Its heading is a `<button aria-expanded aria-controls>` showing a chevron (▸ collapsed, ▾ expanded), the group title and the group's **`set/total`**. Expanding shows its sections, each with its own `set/total`: how many of its fields this file states (`present`), out of how many it has. The counts answer job 2 ("what does this pack change?") before anything is opened.
- **What is expanded**:
  - By default, only the group holding the current section; the rest are collapsed, so the nav starts as 7 lines in the Repository scope (4 in Your settings).
  - A click on a heading only expands or collapses it. It never changes what the content shows, and several groups can be open at once.
  - Going to a section by any route (a nav link, an address, a search result, the footer's "Fix 1 field first ▸", the "Change it in Your settings ▸" link) expands its group.
  - The set of expanded groups is remembered per scope, next to the remembered section (§4.9).
- **While a search or filter is on**, every group with a match is expanded and every group without one is collapsed and dimmed. A heading clicked during a search changes the view only until the search is cleared, which restores the remembered set.
- **Dots** carry up: a **warn dot** marks a section with unsaved edits and a **red dot** a section with an invalid edit, and a collapsed group's heading shows the strongest dot of its sections, so a pending or invalid edit is never hidden by a collapse.
- Under a rule at the bottom of the Repository nav: **🔒 Protected (38)** (§4.7) and **config.yaml as text** (§4.8).
- Clicking a section renders its whole group and scrolls to the section. A group is small (2–4 sections, ≤ 30 rows), so related settings are seen together, and the page never renders 138 rows.

### 4.3 The field row

```
┌──────────────────────────────────────────────┬──────────────────────────┬──────────────────────┐
│ Gate timeout (min)                            │ [ 90                   ] │          (this pack) │
│ each gate command; the engine's full suite …  │                          │      Use default (30)│
│ defaults.gate_timeout_min        ← copy       │                          │                      │
└──────────────────────────────────────────────┴──────────────────────────┴──────────────────────┘
```

Three columns, label | control | provenance:

- **Left**: the label in bold, the help (the YAML line comment, as today), and the dotted key in small mono. A click on the key copies it, which helps someone moving on to the YAML or the CLI (`agentflow config show --effective <key>`).
- **Middle**: the control.
  - `bool` is a switch in the pack. In Your settings it is a three-way select (not set / on / off), because a checkbox can't say "not set".
  - `int`/`number`/`text`/`enum`/`list` keep today's widgets.
  - `list` with `options` keeps the checkboxes, and `lines` keeps the textarea.
  - A `map` keeps its rows, with the button labelled "+ Add an entry".
  - In Your settings, a field your file doesn't set shows the value the repositories use as a **placeholder** ("not set · repos use 25"), never as your value.
- **Right**: the **layer chip** and the row's one action.

| Chip | When | Action |
|---|---|---|
| `this pack` | the pack states it, and a lower layer has a different value | **Use default (`<inherited>`)** removes the line (§4.11) |
| `this pack = default` (warn colour) | the pack states it and repeats the lower layer's value | **Remove the line**: the effective value doesn't change |
| `engine default` / `starter <name>` | a lower layer gives the value | none |
| `built-in default` | no layer gives a value; the runtime default applies | none |
| `not set` | no layer sets the field's parent block (source `unset`) | none |
| `your config` (wait colour) | your user file sets it over the pack: the control is read-only | a full-width line under the row: "Your user config sets **2** over this pack's **4**. **Change it in Your settings ▸**", a link that switches scope and focuses that field |
| `set by you` / `not set` | Your settings scope | **Clear mine**, which deletes your value (today's `null`) |

- **Removal is one row at a time.** There is no bulk "remove every repeated line" action: a large diff to the shared pack deserves its own change (see the non-goals).
- **A changed row** gets a warn bar on the left and a tinted background. Its right column shows "was `<old>`", or "line removed: uses `<inherited>`", and an **↺ Undo**. This replaces today's "(changed)" suffix.
- **An invalid row** gets a red bar and a message under the control, worked out from the field's own `min`/`max`/`exclusive_min`/kind. These are the bounds `_check_value` applies, so the page and the server agree. The server still checks everything again.

### 4.4 One save bar

The footer is fixed to the bottom of the viewport and always visible on Settings:

- **Left**: "No unsaved changes · `<file>` · sha256 `<12>`", or "**3 unsaved changes** → `<file>`".
- If the *other* scope has edits: a chip "**1 unsaved in Your settings ▸**", which jumps there with the Unsaved filter on.
- **Right**:
  - "Fix 1 field first ▸", only when an edit is invalid; it links to the first invalid field.
  - **Discard**, which confirms first.
  - **Review and save**, disabled with no change or an invalid one, and bound to ⌘S / Ctrl+S.
- The footer acts on **the current scope's file only**, so switching scope switches what it saves.
- **Reload** moves out of the bar. A stale page already fails with a hash conflict at Review, and the dialog for that conflict gains a **Reload, keeping my edits** button (§4.11) instead of the old toolbar button.
- **Review and save** opens today's dialog: the server's diff, the validate verdict and the issues. An issue whose `path` matches a field's key also marks that row red, so an error is shown where it can be fixed.
- `beforeunload` warns about unsaved edits in either scope. Today only a repository switch asks.

### 4.5 Search and filters

- **Search** (`/` focuses it, Esc clears it) matches each field's label, dotted key, help, section title and group title, **across both scopes**, plus the protected keys. Results are grouped "Your settings › Runs › Budgets" and "Repository › Runs › Run defaults", with the matched text highlighted. Every result row is a full, working row, and its edit counts toward the file that row saves to.
  - This is how job 3 ("where does this belong?") gets answered: searching "budget" shows the user file's three budgets (not set, "repos use 25") next to the pack's (`this pack = default`) and the claude agent's per-session caps.
- **Filter** `All | Set in this pack | Unsaved (n)` (in Your settings: `Set by you`). "Set in this pack" shows only rows the file states, which turns the page into a readable diff against the defaults. "Unsaved" lists every pending edit of the scope before Review.
- While a search or filter is on, each nav count turns into a match count, and sections with no match are dimmed.
- Search and filter are part of the address (`?q=budget&show=set`).

### 4.6 Repeating fields become tables

**Phases** renders as one table: rows are the phases, and the columns are **A human approves** (switch), **Resolver first** (switch) and **Model (by role)**. The model column is a text input, or for a map a fold showing `default: opus, build: sonnet` that opens the map editor. That is 6 rows instead of 18. Under a search or filter, Phases falls back to plain rows, so each match stays its own row.

The same pattern is open to any future section whose rows are `<name>: <same fields>`. The rule: the server marks such a section `layout: "table"` and the page renders it generically, never by section title.

### 4.7 Protected settings

**Replaced on 2026-12-26 by `agentflow-settings-coverage.md`.** The Protected page is gone, and `protected` and `protected_sources` left the API. Every key with no form field is a read-only row in its own section, with its value, the layer it comes from, why the form can't change it and how to. A **Read-only** filter lists the rows alone, and `#/settings/repo/protected` opens it. Search covers rows. The same change gave each code host its own menu group. Where this document mentions the Protected page or `protected` / `protected_sources` (§4.1, §4.2, §4.5, §4.9, §4.13, §6 to §8), read it as history.

### 4.8 YAML mode

"config.yaml as text" is the last entry in the nav, not a mode toggle in a toolbar:

- **With form edits pending**, the editor isn't shown. Instead: "**3 form changes are waiting.** The text editor saves the whole file, so it would drop them. Save or discard them first." with **Review and save the form's changes** and **Discard them**. This closes the silent loss described in §1.2.
- **Otherwise** it is today's textarea (two-space Tab and Shift+Tab to leave). The footer counts "Unsaved edits in the text", and Review sends `{text}` as today.
- Moving back to a form section with unsaved text edits keeps them (a warn dot on the nav entry), and the footer of a form section counts them separately. A form edit is then refused in the same way, until the text is saved or discarded. Only one of the two can be pending at a time.

### 4.9 Addresses

```
#/[repo/<id>/]settings/<scope>/<section>[?q=…&show=set|changed&key=<dotted key>]
    scope:   you | repo
    section: a section id (run-defaults, agent-claude, ci, …), or protected | yaml
    key:     scrolls to the row, flashes it and focuses its control
```

`run.js`'s `parseRoute`/`viewHash` get a `settings` branch. `main.js` keeps `settingsMayLeave()` for repository switches. An unknown section falls back to the scope's first.

**Remembered per scope, across repositories**: the last section visited and the set of expanded nav groups (§4.2) are kept in `localStorage`, as the repository selection already is. There is one entry for Your settings and one for Repository, shared by every repository, so switching repositories keeps you on the same section (CI stays CI). `#/settings` with no section reopens the remembered one. A remembered id the current pack doesn't have (an `agent-<name>` another pack names) falls back to the scope's first section, and an unknown group id is ignored.

### 4.10 Empty start and narrow screens

- **Empty workspace** (today's `emptyStart`): Settings opens on `#/settings/you/workspace` with the roots field's **Choose a folder…** button focused, the existing prompt shown above it, and the Repository scope button disabled with the title "no repository yet". Nothing else changes.
- **Narrow screens** (< 900 px): the nav stops being sticky and sits above the content, with the same collapsible groups, all collapsed except the current one, so it takes a few lines instead of a screen. The field row collapses to label above control, with the chip and action on one line under it. The footer stays.

### 4.11 API changes

All of these are additive, to existing routes. The one new route is the folder listing of §4.12.

**`POST /api/user-config/preview`** gains `repos_added` and `repos_dropped`: the repositories `repo_set.resolve` finds with the proposed file and not with the current one, and the reverse, as `~`-relative paths. Its 21 user fields and its check are unchanged.

**`GET /api/config`** and **`GET /api/user-config`**:
- Each section gains `id` (a stable slug: `run-defaults`, `agent-claude`, …), `group` (a group id) and an optional `layout: "table"`.
- The response gains `groups: [{id, title}]` in display order.
- A pack field the pack states and a lower layer defines gains `inherited` (the value from `_Layers.below`) and `inherited_source`.
- A pack field your user file overrides gains `pack_value` next to today's `readonly`/`hint`: the value the engine, starter and pack layers give together, without the user file, or `null` when none of them sets the key (`present` says whether the pack itself states it).

**`POST /api/config/preview|save`**: a change `{key, value: null}` on a pack field is now accepted when **the pack states the key and `_Layers.below` defines it**. It removes the line through the existing `_DELETE` path. Otherwise it is still refused, with "nothing below the pack sets `<key>`; give it a value". A protected key is still refused before this point, because it isn't in `_field_index`. The resulting file still goes through `_check`, so validate runs as before.
- **Maps follow the same rule for the whole key**: `null` on `agents.codex.models`, which the pack sets and the engine defines, removes the key. Removing *one entry* is unchanged: the map editor sends the whole map, `_own_entries` writes only the entries that differ from below, and an entry that comes from a lower layer is still removed only with `<name>: null` in the YAML (`_INHERITED_ENTRY`).

**Conflict**: the 409 for a stale `base_sha256` already exists. The page answers it by reloading and **reapplying the pending edits whose value still differs** from the reloaded field, then saying "the file changed on disk; N of your edits still apply". This is page-side only.

**Where groups live**: `config_edit.py` gains `_GROUPS` and `_USER_GROUPS`, tuples of `(id, title, section titles)`, with a rule that agent sections go to `agents` and Phases to `approvals`. `_catalog`/`_user_catalog` stamp `id` and `group` on each section. A test fails if a section maps to no group or to two, which keeps "a new section must pick a group" enforced the same way the four companions are.

### 4.12 Picking workspace folders

**Why not a browser picker.** `<input type="file" webkitdirectory>` and `showDirectoryPicker()` give the page a folder's *name* and its files, never its absolute path. `workspace.roots` and `workspace.repos` need a path the server can find again (`~/code`), so a native picker can't fill them. The dashboard runs on this machine, so the server lists the folders instead, with the rules `repo_set` already uses to find repositories.

**The fields** (Your settings › Workspace):

| Field | Today | New |
|---|---|---|
| Folders that hold repositories (`workspace.roots`) | a textarea, one path per line | a **path list**: one row per folder, with "finds N repositories (3 levels)", "not a folder on this machine" (red) or "a repository, not a folder of them: add it under Single repositories" (red), and **×** to remove it. Under the list: **📁 Choose a folder…**, plus a small "or type a path" input with **Add** for a folder outside your home folder or a pasted path |
| Single repositories (`workspace.repos`) | a textarea | the same path list, with "repository · agentflow pack", or "not a repository (no .git)"; **⎇ Choose a repository…** |
| Leave out (`workspace.exclude`) | a textarea | the same path list; **📁 Choose a folder…** picks a path, and the typed input still takes a bare folder name ("a folder name: left out wherever it appears") |
| Repository the dashboard opens on (`workspace.default`) | a text input for a path | a **select** of the workspace's repositories (name, then path), plus "the one you start it in" (empty); a value that is no longer in the workspace stays as "… (not in the workspace)" |

**The folder browser** is a dialog:

```
┌ Choose a folder that holds repositories ──────────────────────────────┐
│ ~ / Projects                                        [Filter this folder]│
│ Folder names under your home folder only, as the workspace sees them:   │
│ hidden folders and symlinks are left out, nothing in a folder is read.  │
├─────────────────────────────────────────────────────────────────────────┤
│ ⎇  agentflow-harness  (repository) (agentflow pack)                     │
│ ⎇  dotfiles           (repository)                                      │
│ 📁 clients            (2 repositories inside)                         › │
├─────────────────────────────────────────────────────────────────────────┤
│ finds 4 repositories                         [Cancel] [Add ~/Projects]  │
└─────────────────────────────────────────────────────────────────────────┘
```

- **Navigation**: a breadcrumb from `~`, a filter over the current folder's names, and one row per subfolder. A click (or Enter) opens a folder, and selects a repository.
- **Starting point**: the browser opens at the parent of the list's last path that exists under your home folder, or at `~`.
- **Marks** on each row: **repository** (it holds `.git`, `repo_set._is_checkout`), **agentflow pack** (it holds `.agentflow/config.yaml`), and for a plain folder **N repositories inside**, counted with the workspace's own depth (`workspace.depth`, the edited value if there is one).
- **The primary button** depends on the field: **Add `<folder>`** with "finds N repositories" for roots (disabled on a repository, which belongs under Single repositories), **Add `<repository>`** for repos (enabled once a repository is selected), and **Leave out `<folder>`** for exclude. A folder already in the list is marked "added" and can't be added twice.
- **Adding** a path is an ordinary unsaved edit of the field: the row gets its warn bar, the footer counts it, and nothing is written until Review and save.
- **Keyboard**: the rows are focusable buttons, Enter opens or selects, and Esc closes the dialog.

**Which repositories the default lists**: those of the workspace as saved, from `/api/user-config`'s `repos` (D17; `/api/repos` carries no checkout path). The Review dialog of a Your settings save gains two lines, **Repositories this adds** and **Repositories this drops**, from `repo_set.resolve` on the proposed file. The new folders' repositories are therefore known before the save, and they can be picked as the default right after it. The prototype previews the select from unsaved folders; the real page doesn't, so that the select never offers a path the server hasn't resolved.

**The route**: `GET /api/user-config/folders?path=<~/…>`, a user-config route (no repository), token-gated like the rest.
- **Request**: `path` is `~` or `~/` followed by folder names. The server never takes an absolute path, so the client can only name a folder under the server's own `Path.home()`.
- **Walking**: the server walks the request one name at a time from `Path.home()`. It refuses (404, without saying which part failed) a part that is empty, `.` or `..`, starts with `.` (hidden), holds `/` or `\0`, isn't UTF-8 (`repo_set._is_utf8`), or isn't a real folder by `lstat` (a symlink or a file). Length limits: 255 bytes a name and 32 names.
- **Listing**: one `os.scandir` of the folder, sorted, at most `repo_set.MAX_CHILDREN` names. Entries are folders only: not hidden, not symlinks, UTF-8 names.
  - Per entry, `repo` and `pack` come from two `lstat`s.
  - `inside` is `repo_set`'s walk with `workspace.depth`, the counts of all entries together within one budget of `repo_set.MAX_FOLDERS` folders. An entry past the budget gets `inside: null`, shown as "not counted".
  - Nothing is opened or read, and no file name is returned.
- **Answer**: `{path, parent, found, entries: [{name, repo, pack, inside}], truncated}`. `path` and `parent` are `~`-relative. `found` is the count for the folder itself, so the dialog's footer needs no second call. Every name is set with `textContent`.
- **The other fields' rows** ("finds N", "not a folder") get their statuses from the same route, one call per `~`-relative listed path (`?path=…&stat=1`, which answers `{found, repo, pack}` with no `entries`). An entry that isn't written `~`-relative is never sent: its row says "an absolute path: not checked", and the save's own `_is_folder` check still applies to it.

This is the dashboard's first route that lists a filesystem path the client names. §5's security model is amended for it, and its slice is planned and reviewed with `security-and-hardening` and the `security-auditor` agent (§8).

### 4.13 Contracts (API review, 2026-12-03)

This section is the exact form of §4.11 and §4.12. Where the two differ, this section wins. It reuses the dashboard's conventions and decides none of its own:
- **Errors**: every refusal is `{"error": "<sentence>"}` (`Handler._error`). The codes are 400 for a bad body, query or value, 404 for something the server doesn't hold, and 409 for a stale hash.
- **Auth**: token, Host and Origin checks, as on every `/api/` route.
- **Retries**: there are no idempotency keys. A save is guarded by `base_sha256` (409 when it is stale), and a preview writes nothing.
- **Lists**: the lists are short and bounded, so they come in one piece, with no envelope and no cursor.
- **Compatibility**: every change is additive. Today's fields keep their names, types and meaning.

The pack form (`/api/config`) and Your settings (`/api/user-config`) stay **separate response models**: the fields added to one are never added to the other.

#### `GET /api/config` (pack form; `config_edit.form_fields`)

```
{path, sha256, text, protected, protected_sources,          # unchanged
 groups:   [{id: str, title: str}],                         # NEW: display order; only groups that hold a section below
 sections: [Section]}                                       # now in display order: by group, then by the group's section order
Section = {title, note, fields,                             # unchanged
           id: str,                                         # NEW: see "Section ids"
           group: str,                                      # NEW: one of groups[].id
           layout?: "table"}                                # NEW: absent unless the section is a table
PackField = {key, label, kind, value, present, source, help, target: "project",  # unchanged, as are min/max/
                                                                                 # exclusive_min/options/value_kind/
                                                                                 # optional/allow_empty/readonly/hint
             inherited?: any,                               # NEW: present iff present == true and _Layers.below has the key;
                                                            #      the raw value below (a map whole; a "@…" reference unresolved; may be null)
             inherited_source?: "engine" | "starter:<name>",# NEW: present exactly when inherited is; the highest layer below that sets it
             pack_value?: any,                              # NEW: present iff the user file sets the key or an entry of it
                                                            #      (the field's readonly names the user config). Its value is the
                                                            #      engine + starter + pack layers' merged value without the user
                                                            #      file (a map whole, a "@…" reference unresolved), null only when
                                                            #      none sets the key; D14
             row?: str, column?: str}                       # NEW: only in a layout "table" section
```

- **Section ids**: the title lowercased, with each run of characters outside `[a-z0-9]` turned into one `-` and any `-` at either end cut off (`Run defaults` → `run-defaults`, `Several runs at once` → `several-runs-at-once`). An agent section's id is `agent-` plus its name, slugged the same way (`agent-claude`). Ids are unique within a response. A later section whose id is already taken gets `-2`, `-3`, … added, in display order. No id is ever `protected` or `yaml`, which are the address's own entries (§4.9). Your settings' ids follow the same rule (`workspace`, `across-repositories`, `budgets`, `usage-window`, `reminders`, `models`, `dashboard`). The two scopes are separate namespaces, so the same id may appear in both.
- **Order**: the groups follow §4.2's table. Within a group, the sections follow the table too. Agent sections come first in `agents`, in the pack's order of `agents:`, and Phases comes first in `approvals`. A section with no field for this pack is left out, as it is today. A group left with no section is left out of `groups`.
- **Table sections**: only Phases, today. Every field of a `layout: "table"` section carries `row` and `column`:
  - `row` is the phase name.
  - `column` is `"A human approves"`, `"Resolver first"` or `"Model (by role)"`, and the columns appear in that order.
  - `label` is unchanged, because a search falls back to plain rows (§4.6).
  - The page builds the table from `row` and `column` alone, never from `key` or the title.
- **The chip and action of §4.3** come only from these fields, never from the field's key:

  | Field state | Chip | Action |
  |---|---|---|
  | `readonly` is set | `your config` when `source == "user"`, else today's read-only note | none (the action needs `!readonly`) |
  | `present` and `inherited_source` set, and `value` equals `inherited` (JSON deep equality, map key order ignored) | `this pack = default` | Remove the line |
  | `present` and `inherited_source` set, and the values differ | `this pack` | Use default (`inherited`) |
  | `present`, but no `inherited_source` | `this pack` | none |
  | not `present`, and `source` is `engine` or `starter:<name>` | that layer | none |
  | not `present`, and `source` is `project` (no layer sets it) | `built-in default` | none |
  | not `present`, and `source` is `unset` (no layer sets the field's parent block) | `not set` | none |

#### `GET /api/user-config` (Your settings; `config_edit.user_form_fields`)

```
{path, sha256, exists, editable, error, rescans,            # unchanged
 groups:   [{id, title}],                                   # NEW, as above (_USER_GROUPS)
 sections: [{title, note, fields, id, group}]}              # NEW id and group; never layout
UserField = today's field (target: "user", optional: true, source: "user" | "engine")   # unchanged; no inherited, pack_value, row or column
```

- **`repos`** (NEW, SU4, D17): `[{id: str, name: str, path: str, saved: bool}]`, the repositories of the server's current snapshot in its order, whatever their state. `path` is the main checkout as `dashboard.home_path` writes it (`~/…` under the home folder, else absolute), and `saved` is true for the one `repo_context.saved_default` matches with the saved `workspace.default` (at most one). It is what the `workspace.default` select lists; `/api/repos` stays without paths. It is added by the route, not by `config_edit.user_form_fields`.

When `present` is false, the placeholder "not set · repos use `<v>`" shows the field's `value`, which is today's engine default under your file.

#### `POST /api/config/preview` and `POST /api/config/save`: the `null` rule

The request and response bodies are unchanged. The order of the checks is unchanged too: an unknown key, then `readonly`, then a reference, then the value. A change `{key, value: null}` that reaches the value check is decided as follows:

| Field | Result |
|---|---|
| `optional` (today: a phase's text `model`) | as today: the line is deleted |
| the pack states the key, and `_Layers.below` has it | the line (a map: the whole key) is deleted through `_DELETE`, and the file is checked as usual |
| the pack states the key, but `_Layers.below` doesn't have it | 400: `nothing below the pack sets <dotted key>; give it a value` |
| the pack doesn't state the key | 400: `<dotted key> is not in the pack; there is no line to remove` |

A protected key is still refused (400) before any of these checks, because it isn't in `_field_index`.

#### `POST /api/user-config/preview` (the save answer is unchanged)

```
{base_sha256, sha256, diff, changed, ok, issues,            # unchanged (Proposal.as_dict)
 repos_added: [str], repos_dropped: [str]}                  # NEW, preview only
```

- **How they're worked out**: `repo_set.resolve` runs on the proposed file's workspace settings and on the current file's, and these are the checkouts found by one and not the other. Each is written as `dashboard.home_path` writes it: `~/…` under the home folder, else the absolute path the user's own settings lead to. Each list is sorted, with no duplicates.
- **When they're empty**: both lists are `[]` unless a change touches a key of `layers.WORKSPACE_SCAN` (`roots`, `repos`, `exclude`, `depth`) and the proposal has no error-level issue. A current file that doesn't load counts as finding no repositories.
- **What they leave out**: `resolve`'s skipped entries.
- **Where they appear**: in the preview's answer only. `/api/user-config/save` and `/api/user-config/default` still answer `{ok, sha256, restart, rescanned}`.

#### `GET /api/user-config/folders` (§4.12)

- It is a member of `USER_ROUTES`. It answers 404 under `/api/repos/<id>/` and 404 for a POST, like the other user routes, and it reads no repository.
- **Query parameters**:
  - `path`, exactly once.
  - `stat`, absent or `1`.
  - `depth`, absent or a whole number from 1 to `layers.MAX_WORKSPACE_DEPTH`. When it is absent, the saved file's `workspace.depth` applies, and failing that `layers.DEFAULT_WORKSPACE_DEPTH`.
  - Other parameters (the `token`, for one) are ignored.
  - A missing or repeated `path`, or a bad `stat` or `depth`, is 400.
- **`path`'s form**: `~`, or `~/` followed by 1 to 32 names separated by `/`, after the query is percent-decoded. Anything that doesn't begin with `~` is 400 `path must be ~ or start with ~/`. That covers an absolute path, a relative one and `~user`.
- **The walk**: from `Path.home()`. The home folder itself is taken as it is, without the `lstat` check. A part that fails any rule of §4.12 (it is empty, which covers a trailing or doubled `/`, or it is `.` or `..`, hidden, longer than 255 bytes, or holds `\0`, a part that isn't UTF-8, a symlink, a file, or a part that doesn't exist) answers 404 `no such folder`. The answer is the same whatever failed and wherever.
- **Repository marks**:
  - `repo` is true when `lstat(<folder>/.git)` succeeds and gives a folder or a regular file. A symlink isn't followed.
  - `pack` is true when `lstat(<folder>/.agentflow)` gives a real folder and `lstat(<folder>/.agentflow/config.yaml)` gives a regular file. So `.agentflow` is never followed as a link.
- **The answer** with no `stat`: 200 `{path: str, parent: str | null, found: int | null, entries: [{name: str, repo: bool, pack: bool, inside: int | null}], truncated: bool}`.
  - `path` is the canonical form (`~` or `~/a/b`), and `parent` is that of its parent, or null at `~`.
  - The listing examines at most `repo_set.MAX_CHILDREN` names of the folder, in name order, files included, as `repo_set._children` does. `truncated` is true when the folder had more.
  - `entries` holds only those of the examined names that are real, non-hidden folders with UTF-8 names, in name order.
- **The counts**:
  - `found` counts the repositories `repo_set._children(<folder>, depth=…)` finds below the folder (the folder itself isn't counted).
  - Each `inside` is the same count with the entry as the root. An entry that is a repository (`repo` true) gets `inside: null` and spends no budget, as the scan never searches inside a repository; so does `found` when the requested folder is itself a repository, with or without `stat` (D18).
  - Each count applies the saved file's `workspace.exclude`, as the scan does, so a count matches what saving that root finds. The route's input stays `path`, `stat` and `depth`; the edited, unsaved `exclude` is never passed (D15). The Review's `repos_added`/`repos_dropped` is exact whatever the counts say.
  - All of a request's counts share one budget of `repo_set.MAX_FOLDERS` listed folders. `found` is counted first, then the entries in order. A count that runs out of the budget is `null`, and so is every count after it.
- **The answer** with `stat=1`: 200 `{found: int | null, repo: bool, pack: bool}`, the same values for the folder itself. There is no `entries` and no listing.
- **Paths the route never sees**: the page never calls the route for a list entry that isn't written `~`-relative. It shows that entry's status itself, "an absolute path: not checked" (D16). It never calls it for a bare folder name in `workspace.exclude` either, and shows "a folder name: left out wherever it appears" for one.

#### Python interfaces other modules call

- `config_edit._GROUPS` and `config_edit._USER_GROUPS`: `tuple[tuple[str, str, tuple[str, ...]], ...]`, as `(group id, title, section titles)` in display order. An `Agent: <name>` section belongs to `agents` and Phases to `approvals`, by rule rather than by title. A test checks that every section of `_SECTIONS` and `_USER_SECTIONS` maps to exactly one group (§4.11).
- `config_edit.section_id(title: str) -> str`: the slug rule above. Uniqueness is applied where the sections are listed.
- `config_edit.Proposal`: gains `repos: tuple[list[str], list[str]] | None = None`. Only `propose_user` sets it, and `as_dict` writes `repos_added`/`repos_dropped` only when it isn't `None`, so `/api/config/*` answers are unchanged.
- `repo_set.Budget`: a small mutable class holding `left: int`. `_children(root, skipped, entry, depth, exclude, budget: Budget | None = None)` spends one unit per folder listed below the root and stops when `left` is 0. With `None` it makes a fresh `Budget(MAX_FOLDERS)`, so `resolve`'s behaviour doesn't change. A walk stopped by the budget is reported to its caller as `Budget.left == 0` after the call.
- `folders.py` (new; pure apart from the `lstat`s and `scandir` it names):
  - `parse(text: str) -> tuple[str, ...]`: the names after `~`. It raises `folders.BadPath` (400) when the form is wrong and `folders.NotFound` (404) when a name fails a §4.12 rule.
  - `listing(home: Path, names: tuple[str, ...], depth: int, exclude: tuple[str, ...]) -> dict` and `stat(home, names, depth, exclude) -> dict` return the two answers above. They raise `folders.NotFound` when the walk refuses a part.
  - `dashboard.py` maps `BadPath` to 400 and `NotFound` to 404, and takes `home` from `Path.home()`, never from the request.

---

## 5. What stays exactly as it is

- **What can be edited**: `_PROTECTED_KEYS`, `PROTECTED`, `AGENT_FREE_KEYS`, `USER_FIELD_KEYS`, `_check_value`, `_apply_changes` (apart from the `null` rule above), `propose`/`save`/`propose_user`/`save_user`, comment-preserving edits, validate before write, `base_sha256` conflicts, the restart note after a user save, and the rescan after one.
- **Repository switches**: a switch still asks about the repository form's unsaved edits (`settingsMayLeave`), and your user edits never hold up a switch.
- **The security model** of `dashboard.py` and the dashboard UX proposal §5, amended by one rule for §4.12's folder listing: a route may list folder names under the server's own home folder, by `repo_set`'s rules (no hidden folder, no symlink, no `..`, no absolute path from the client), and never opens or reads a file, returns a file name, or follows a link.
- **Project-agnostic engine**: group and section titles are generic, and `test_portability.py` covers the new JS as it does today.

---

## 6. Where the code lives, and the commands

| Change | Files |
|---|---|
| Groups, ids, `inherited`, `pack_value`, the `null`-removes-a-line rule, Dashboard/Backlog split | `agentflow/config_edit.py` |
| The page shell (header, nav, body, footer containers) replaces `#settings-view`'s two scopes; CSS from the prototype's `.layout`, `.snav`, `.frow`, `.layer`, `.switch`, `.matrix`, `.foot` | `agentflow/dashboard.html` |
| Field widgets, the row, edits per scope (kept, reshaped) | `agentflow/dashboard_ui/settings.js` |
| Your settings' load/save/after-save (kept); its own form rendering removed | `agentflow/dashboard_ui/user_settings.js` |
| New: layout, nav, search/filter, footer, YAML guard, protected table, routes glue | `agentflow/dashboard_ui/settings_page.js` |
| The `settings` route branch | `agentflow/dashboard_ui/run.js`, `agentflow/dashboard_ui/main.js` |
| The folder listing: pure path checks plus one listing function, over `repo_set`'s walk and limits; the route; `repos_added`/`repos_dropped` in the user preview | new `agentflow/folders.py`, `agentflow/repo_set.py` (the walk takes a shared budget), `agentflow/dashboard.py`, `agentflow/config_edit.py` |
| The path-list widget, the folder browser dialog, the default select | new `agentflow/dashboard_ui/folder_picker.js` |
| `agentflow/folders.py` joins the pack's security overlay | `.agentflow/config.yaml` (`overlays.security.when_paths`) |
| Playbook: the Settings page paragraph (where to find what; Use default) | `docs/agentflow-playbook.md` |

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py agentflow/tests/test_dashboard.py agentflow/tests/test_dashboard_js.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate          # 0 warnings
open docs/specs/agentflow-dashboard-settings-prototype.html
```

The style is that of the existing modules: `el()` from `core.js`, `textContent` only, pure helpers first (search matching, route parse/format, layer-chip choice, footer text) so `test_dashboard_js.py` can test them without a DOM, and DOM code after.

```js
// pure, tested: which chip a field gets
function layerOf(field) {
  if (field.hint === "user") return "user";
  if (field.target === "user") return field.present ? "mine" : "unset";
  if (field.present && "inherited" in field) return same(field.value, field.inherited) ? "same" : "pack";
  if (field.present) return "pack";
  return field.value === null || field.value === undefined ? "builtin" : (field.source || "engine");
}
```

---

## 7. Testing

- **`test_config_edit.py`**:
  - every `_catalog`/`_user_catalog` section has exactly one group, its id is unique, and its id is stable for a fixed title;
  - Dashboard has no `backlog` keys and Backlog has all of them;
  - `inherited` is present exactly when the pack states the key and a lower layer defines it;
  - `{key, value: null}` removes the line, keeps the comments, and leaves the effective value equal to `inherited`;
  - `null` on a key nothing below defines is refused;
  - `null` on a protected key is refused;
  - `pack_value` is set for a user-overridden field.
- **`test_dashboard_js.py`**:
  - route parse/format round-trips (every section id, `protected`, `yaml`, `q`, `show`, `key`, the repo prefix, and an unknown section falling back);
  - search matches label, key, help and title across both scopes, plus protected keys;
  - the "set" filter counts equal `present`;
  - `layerOf` gives the table in §4.3;
  - the client-side bounds message agrees with `_check_value` on a shared table of cases;
  - the footer text for each of: no edits, edits here, edits there, invalid, text edits;
  - which nav groups are expanded: the current section's group by default; the remembered set; every group a route names a section in; during a search, exactly the groups with a match; and a collapsed group's dot is the strongest of its sections';
  - the remembered section and groups per scope: written on navigation, shared across repositories, and an id the pack lacks falls back;
  - YAML is blocked while form edits wait, and vice versa;
  - the user-override link names the user field's section.
- **`test_dashboard.py`**: `/api/config` and `/api/user-config` carry `groups`, `id` and `group` with the existing refusal matrix unchanged.
- **`test_folders.py`** (new, SU4):
  - `~`, `~/a/b` list; an absolute path, `..`, `.`, an empty part, a hidden part, a NUL, a non-UTF-8 name, 33 parts and a 256-byte name are refused with the same 404;
  - a symlink to a folder (inside or outside home) is neither listed nor entered, and a symlink part in the request is refused;
  - a file is never listed, opened or named;
  - `repo` and `pack` marks match `repo_set._is_checkout` and the file's presence;
  - `inside` equals the number of repositories `repo_set.resolve` finds for that folder as a root at the same depth;
  - the shared budget turns the counts past it into `null`;
  - more than `MAX_CHILDREN` entries sets `truncated`.
- **`test_dashboard.py`** (SU4): the folders route gets the existing refusal matrix (no token, wrong Host, wrong Origin), and `HOME` set to a temp tree so no test lists the real home folder. The user preview lists `repos_added`/`repos_dropped` for a root added and a root removed.
- **`test_dashboard_js.py`** (SU4):
  - the path list's statuses for each answer;
  - the primary button per field (roots refuses a repository, repos needs a selection, a path already added is disabled);
  - the typed input adds a path and a bare name for exclude;
  - the default select keeps a value no longer in the workspace.
- **Replaced tests**: `test_each_settings_field_says_where_it_saves` and `test_a_field_row_names_where_it_saves_and_points_a_user_set_field_to_your_settings` assert the per-row badge, which this proposal removes. They become "the scope line and the footer name the file" and "an overridden pack field links to its Your settings field". `test_a_user_config_that_cannot_be_edited_renders_every_field_disabled` and the empty-start tests keep their meaning, and only their selectors change.

---

## 8. Rollout

Each slice is one PR on the feature lane, with a plan in `docs/plans/` and the version bump CLAUDE.md requires. No slice changes runner behaviour.

| Slice | Content | Risk | What the user gets |
|---|---|---|---|
| **SU1 Catalog** | `_GROUPS`/`_USER_GROUPS`, section `id`/`group`/`layout`, `groups`, `inherited`, `pack_value`, the `null`-removes-a-line rule, Dashboard/Backlog split. The current page ignores the new fields | low (additive JSON; one new write rule, covered by validate) | nothing visible yet, but the API is ready |
| **SU2 Layout** | scope switch, scope line, the section nav as collapsible groups with counts and dots, remembered section and groups, group rendering, the new field row and layer chips, Use default / Remove the line, the user-override link, sticky footer, ⌘S, `beforeunload`, routes, the protected table, YAML guard, narrow layout | medium (the whole tab's DOM changes; the save paths don't) | the page of the prototype |
| **SU3 Find and fix** | search across scopes, the filters, inline bounds checks, issue-to-row marking after Review, the Phases table, conflict reload that keeps edits | low | reach any setting in a keystroke; errors where they can be fixed |

| **SU4 Workspace picker** | §4.12: `folders.py` and the folders route, `repos_added`/`repos_dropped` in the user preview, the path-list widget for roots, repos and exclude, the folder browser dialog, the default select; `folders.py` added to the security overlay | medium (the first route that lists a client-named path; confined to home, read-only, planned with `security-and-hardening` and reviewed by `security-auditor`) | choose the workspace's folders and repositories by browsing, and see what each one finds |

SU2 depends on SU1. SU3 can follow straight after, or in the same release. SU4 depends on SU2 (it lives in the new field row) and not on SU3.

---

## 9. Boundaries

- **Always**: keep every save going through `config_edit` with validate before the write; keep `textContent` for every string from a config file (labels, help, keys and values are file content); run the touched tests and ruff; update playbook §14 if a section's place changes how a key is described.
- **Ask first**: moving a key between the pack form and Your settings, or making a protected key editable. Both are policy, not layout.
- **Never**: list a folder outside the server's home folder, follow a symlink, take an absolute path from the client, or read or name a file in the folder listing; write two files in one save; let the page decide a value's validity on its own (the server's check stays the authority); add a dependency or build step.

---

## 10. Risks

| Risk | Mitigation |
|---|---|
| People used to the long scroll can't find a field | search across both scopes with `/`; the nav's counts; "Set in this pack" as a quick overview |
| "Use default" lets future engine default changes reach this repository | that is what the user asks for when removing the line. The dialog's verdict line says it: "`defaults.gate_timeout_min` will follow the engine default (30 today)" |
| A group grows past the ≤ 30 rows target as keys are added | the group test (§7) also asserts a group of at most 30 fields for the fixture packs. Past that, split the group |
| The folder listing leaks what is on the machine | home folder only, folder names only (no file names, no contents), hidden folders and symlinks left out, the same token, Host and Origin checks as every route, `127.0.0.1` only. The names it shows are the ones the workspace scan already shows as repositories |
| A large home folder makes the counts slow | one shared `MAX_FOLDERS` budget per request, the counts past it are `null` ("not counted"), and only the opened folder is listed |
| Repositories on another disk (`/Volumes/…`) can't be browsed | the typed path stays next to the button, and its row says "an absolute path: not checked". Browsing more places is a later decision, not a default |
| Two scopes confuse which file a change goes to | the scope is in the header, the scope line and the footer; the other scope's edits show as a chip; search results are grouped by file |
| Test churn in `test_dashboard_js.py` | the pure helpers come first, so most new tests need no DOM; two existing tests are replaced, as listed in §7 |

---

## 11. Decisions

Settled by grilling on 2026-12-03 (D14–D16 in the API review of the same day; D17–D18 while planning SU4 on 2026-12-04). Each decision is written into the section it names.

| # | Decision | Where |
|---|---|---|
| D1 | The groups are as in the table: Runs first, Context under Agents and models, Usage window under Throughput | §4.2 |
| D2 | Removing a pack line ("Use default" / "Remove the line") ships in SU1 | §4.3, §4.11 |
| D3 | A save writes one file, the current scope's; the other scope's edits show as a chip. No combined Review | §4.4, non-goals |
| D4 | `#/settings` reopens the section last visited in each scope; an empty workspace always opens Your settings › Workspace | §4.9, §4.10 |
| D5 | The per-row "saves to:" badge (`09c5350`) is dropped; the scope line and the footer name the file, and its two tests are replaced | §4.1, §7 |
| D6 | The YAML editor and pending form edits block each other, both ways; no warning-only mode and no server-side merge | §4.8 |
| D7 | Pack lines that repeat a default get no `validate` note and no `validate --fix` rule here; that would be its own proposal | non-goals |
| D8 | Lines are removed one row at a time; no bulk action | §4.3 |
| D9 | Maps follow the same removal rule for the whole key; removing a single entry is unchanged | §4.11 |
| D10 | The remembered section (and the expanded nav groups) is one entry per scope, shared across repositories; an id the pack lacks falls back to the first section | §4.9 |
| D11 | Three PRs, in order: SU1 catalog, SU2 layout, SU3 find and fix; D13 adds SU4, the workspace picker, after SU2 | §8 |
| D12 | Each category in the left nav collapses and expands. Only the current section's group is open by default, the open set is remembered per scope, a route to a section opens its group, a search opens exactly the groups with matches, and a collapsed heading carries its sections' strongest dot | §4.2 |
| D13 | Workspace folders are chosen in a folder browser the server serves, never a native browser picker, which can't give a path. Roots, repos and exclude become path lists with **Choose a folder… / Choose a repository…** and a typed path kept next to them. The default becomes a select of the workspace's repositories. Browsing is confined to your home folder, and a path elsewhere is still typed. It ships as SU4 | §4.12, §8 |
| D14 | `pack_value` is the engine, starter and pack layers' merged value without the user file (`null` only when none sets the key); `present` says whether the pack states it. The row's "over this pack's N" always has an N | §4.3, §4.11, §4.13 |
| D15 | Folder counts (`found`, `inside`) apply the saved `workspace.exclude`, as the scan does; the route takes no `exclude` parameter | §4.12, §4.13 |
| D16 | An entry that isn't `~`-relative shows "an absolute path: not checked" and is never sent to the folders route; no route sends the home folder's path | §4.12, §4.13, §10 |
| D17 | The default select's repositories and their paths come from a new `repos` list on `GET /api/user-config` (`{id, name, path, saved}`); `/api/repos` keeps carrying no checkout path (SU4 planning, 2026-12-04) | §4.12, §4.13 |
| D18 | A repository is never walked by the folder listing: a repository entry gets `inside: null`, and a requested folder that is a repository gets `found: null`, spending none of the shared budget (SU4 planning, 2026-12-04) | §4.13 |

## Open Questions

None.

**Resolved (2026-12-03, API review, each as recommended)**
- **Q1 — What `pack_value` holds when the pack doesn't state the key.** The value the engine, starter and pack layers give together, without the user file, or `null` when none of them sets it; `present` says whether the pack itself states it (D14; §4.11, §4.13 `PackField`).
- **Q2 — Whether a folder's counts apply `workspace.exclude`.** Yes, the saved file's, as the scan does; the route's input stays `path`, `stat` and `depth` (D15; §4.13 "The counts").
- **Q3 — The status line of an entry that isn't `~`-relative.** "an absolute path: not checked", with no API change and no home path sent to the page (D16; §4.12, §4.13, §10).

**Resolved (2026-12-04, build question, answered by a human)**
- **Q4 — Where Route sits, so a sparse pack's largest group stays within 30 fields.** On a sparse pack Approvals and autonomy held 31 fields (Phases 18, Autonomy 8, Human in the loop 4, Route 1). The Route section moves to Throughput (route triage is part of the throughput design): Approvals and autonomy has 30 fields and Throughput 10 (§4.2 group table, §10 group cap).

## Verification

- **SU1**:
  - `/api/config` for the `python` fixture pack: every section has an `id` and a `group` from `groups`.
  - `dashboard.backlog.*` and `backlog.*` are under Backlog.
  - On a pack that writes `defaults.step_timeout_min: 45` over an engine 45, the field has `inherited: 45`, and preview of `{key, value: null}` returns a diff removing exactly that line with `ok: true`.
  - The same change on `version` is refused.
- **SU2**:
  - Opening Settings renders ≤ 30 field rows.
  - The nav opens with only the current section's group expanded; collapsing it and reloading keeps it collapsed; `#/settings/repo/ci` expands GitHub; a pending edit in a collapsed group shows its dot on the heading; searching `budget` expands exactly Runs and Agents and models (and Runs in Your settings).
  - `#/settings/repo/ci?key=ci.poll_s` survives a reload and focuses the field.
  - With 2 form edits, the YAML entry shows the waiting panel and no textarea.
  - The footer names `.agentflow/config.yaml` in the Repository scope and the user file in Your settings.
  - An overridden pack field links to its field under Your settings.
  - The empty-start path opens on Your settings › Workspace with the roots focused.
- **SU3**:
  - `/` then `budget` lists the three user budgets, the three pack budgets and `agents.claude.session_budget_usd`.
  - Typing `0` in Step timeout shows "must be at least 1" and disables Review and save.
  - A validate issue on `ci.poll_s` from Review marks that row.
  - A 409 conflict reloads and keeps the edits that still differ.
- **SU4**:
  - With `HOME` a temp tree of `code/{a,b}/.git`, `code/c/d/.git`, `.hidden/e/.git`, a symlink `link -> code` and a file `notes.txt`, `GET /api/user-config/folders?path=~` lists `code` only.
  - `?path=~/code` lists `a` and `b` as repositories and `c` with `inside: 1`.
  - `~/link`, `~/.hidden`, `~/../etc`, `/etc` and `~/notes.txt` are each 404.
  - In the page, Choose a folder… → `code` → Add adds `~/code` as an unsaved edit with "finds 3 repositories", and Review lists the three under "Repositories this adds".
