# Issue 133: the dashboard header in two rows — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Split the dashboard header into two sticky rows (navigation; then switcher, Board filters and status), with Inbox and Settings as icon buttons, a numeric Inbox badge with a tooltip, and a summary line that is cut only when it is the Board's counts.

**Architecture:** Page-only change: `dashboard.html` (markup + CSS) and five `dashboard_ui/*.js` files. One new shared helper, `setSummary(text, cut)` in `core.js`, becomes the only writer of `#summary`; `setInboxBadge` writes a bare number and the tab's tooltip; `show()` hides `#board-filters` off the Board; a `ResizeObserver` in `main.js` publishes the header's height as `--header-h` for the sticky panels.

**Tech Stack:** Plain browser JS (no build), HTML/CSS in one page; tests are pytest — static source checks in `test_dashboard.py`, node-run checks over stubs in `test_dashboard_js.py` (`js`/`js_async` from `conftest.py`).

**Spec:** `docs/agentflow-issue-133-proposal.md` (approved). Read § Design 1–3, § Contracts, § Testing strategy and § Success criteria; this plan does not repeat the markup sketch in § Design 1.

## Global Constraints

- Every id in spec § Contracts stays, with the same element type: `tab-inbox`, `inbox-count`, `tab-settings`, every other `tab-*`, `new-task`, `repos`, `repo-button`, `repo-default`, `repo-pop`, `repo-filter`, `repo-list`, `repo-none`, `board-filters`, `bf-lane`, `bf-status`, `bf-needs`, `bf-q`, `summary`, `usage`, `usage-note`, `version`, `live`.
- New names, exactly: classes `hrow`, `hrow-nav`, `hrow-ctx`, `htabs`, `hactions`, `hstatus`, `hicon`, `icon`, `hbadge`, `vh`, `cut`; CSS property `--header-h`; function `setSummary(text, cut)` in `core.js`. No other new public name.
- The page source keeps `<h1>agentflow</h1>` < `id="repos"` < `id="version"` (`test_the_page_loads_repos_js_after_core_js`).
- Never: `innerHTML` or any other DOM sink, a ` style="` attribute, an `http(s)://` string (so no `xmlns` on the inline SVGs), an external asset, a new dependency, a change to `agentflow/tests/fixtures/explain/*.txt`.
- Text only through `textContent`; attributes through properties or `setAttribute`; CSSOM writes (`el.style.setProperty`) are allowed.
- Copy, verbatim: tooltips `Inbox`, `Inbox: nothing waiting on you`, `Inbox: N waiting on you`, `Settings`; visually-hidden labels `Inbox`, `Settings`.
- Not in scope (ask first): what the summary says, what the badge counts, the repository popup's behaviour, an icon for any other tab.
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!` before the work is done.
- Engine version 3.52 → 3.53 (or past whatever `main` holds), in `pyproject.toml` and `agentflow/pack.py` together, with the changelog section.

## Review Focus

1. **A `#summary` writer that bypasses `setSummary`** (today's five, or one added later): its text would keep the previous counts line's tooltip and `cut` class, so a notice is cut and a switched repository shows the old repository's summary on hover. Pinned by Task 1's "no direct writer" source test.
2. **The badge after a count drops to 0** (N, then 0): it must be emptied *and* hidden, and the tooltip must say "nothing waiting", not keep "N waiting". Pinned in Task 2's test (3 then 0 on the same nodes).
3. **The Board filters on the Run page**: `show("run")` returns early, so a hide placed after the return leaves the filters showing over a run. Pinned in Task 3's `show` test (`run` is in the hidden list).
4. **The sticky panels when the header grows** (row 2 wraps under 900px, or `#usage-note` appears): a fixed offset would slide the Settings nav and the Graph panel under the header. Pinned in Task 3 by the CSS test (both offsets read `var(--header-h, 96px)`, no `top: 64px` / `top: 112px` left) and the source test that `main.js` guards `typeof ResizeObserver` and sets `--header-h`.
5. **A browser with no `ResizeObserver`, or the node test context**: `main.js` must not throw at load; the CSS default (96px) stands. Same Task 3 source test.

---

## File Structure

No new file. Each modified file keeps its current responsibility:

| File | Change | Used by |
|---|---|---|
| `agentflow/dashboard_ui/core.js` | adds `setSummary(text, cut)` after `$` | `board.js`, `repos.js`, `main.js` (all load after `core.js`) |
| `agentflow/dashboard_ui/board.js` | `renderBoard` (line 714) calls `setSummary(…, true)` | — |
| `agentflow/dashboard_ui/repos.js` | the switch notice (line 383) calls `setSummary(…, false)` | — |
| `agentflow/dashboard_ui/main.js` | three notices (lines 11, 39, 256) call `setSummary(…, false)`; `show()` hides `#board-filters`; the `--header-h` observer | — |
| `agentflow/dashboard_ui/inbox.js` | `setInboxBadge(count)` (line 539) | `main.js:31`, `repos.js:174`, `inbox.js:644` (unchanged callers) |
| `agentflow/dashboard.html` | header markup (lines 521–545), `#board-filters` moved out of `#board-view` (line 564), CSS (lines 26–27, 52, 54, 69, 190, 465) | — |
| `agentflow/tests/test_dashboard_js.py`, `agentflow/tests/test_dashboard.py` | new tests; `APPLY_STUBS`'s `summary` node gains a `classList` | — |
| `docs/agentflow-playbook.md` (line 404), `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | wording, release | — |

Test commands used below:

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py --import-mode=prepend -q
```

---

### Task 1: `setSummary`, the one writer of `#summary`

**Depends on:** none

**Files:**
- Modify: `agentflow/dashboard_ui/core.js` (after line 30, `const $ = …`)
- Modify: `agentflow/dashboard_ui/board.js:714`, `agentflow/dashboard_ui/repos.js:383`, `agentflow/dashboard_ui/main.js:11`, `:39`, `:256`
- Test: `agentflow/tests/test_dashboard_js.py` (new tests next to `test_a_repository_switch_closes_an_open_dialog`, line ~1324; update `APPLY_STUBS`, line 1317)

**Interfaces:**
- Produces: `setSummary(text: string, cut: boolean): void` in `core.js`. Sets `#summary`'s `textContent = text`, `title = cut ? text : ""`, and `classList.toggle("cut", !!cut)`. Returns quietly when `$("summary")` is null.
- The CSS for `#summary.cut` is Task 3's.

- [x] **Step 1: Write the failing tests** in `test_dashboard_js.py`:

```python
SUMMARY_NODE = """var made = {summary: {textContent: "", title: "", cls: new Set(),
    classList: {toggle(c, on) { on ? made.summary.cls.add(c) : made.summary.cls.delete(c); }}}};
  document.getElementById = (id) => made[id] || null;
  const seen = () => [made.summary.textContent, made.summary.title, [...made.summary.cls]];"""


def test_set_summary_cuts_only_the_counts_line():
    got = js([PAGE_STUB, "core.js"], SUMMARY_NODE + """
      setSummary("done 27 · running 2", true); const counts = seen();
      setSummary("Could not load: HTTP 500", false); [counts, seen()]""", None)
    assert got == [["done 27 · running 2", "done 27 · running 2", ["cut"]], ["Could not load: HTTP 500", "", []]]


def test_a_repository_switch_leaves_no_summary_tooltip():
    got = js([PAGE_STUB, "core.js", "repos.js"], APPLY_STUBS + """
      els.summary = {textContent: "", title: "", c: new Set(), classList: {toggle(k, on) { on ? els.summary.c.add(k) : els.summary.c.delete(k); }}};
      ui.repo = "a"; setSummary("done 3 · running 1", true); applyRepo("b");
      [els.summary.textContent.startsWith("loading"), els.summary.title, [...els.summary.c]]""", None)
    assert got == [True, "", []]


def test_no_ui_script_writes_the_summary_but_set_summary():
    for name in ("core.js", "board.js", "repos.js", "main.js"):
        source = (ENGINE / "dashboard_ui" / name).read_text(encoding="utf-8")
        assert '$("summary").textContent' not in source, name
    assert "setSummary(" in (ENGINE / "dashboard_ui" / "board.js").read_text(encoding="utf-8")
```

  Also change `APPLY_STUBS`'s `summary: {}` to `summary: {classList: {toggle() {}}}` so `test_a_repository_switch_closes_an_open_dialog` keeps passing once `applyRepo` calls `setSummary`.

- [x] **Step 2: Run them and see them fail**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py --import-mode=prepend -q -k "summary"`
  Expected: FAIL — `setSummary is not defined` and the direct-writer assertion.

- [x] **Step 3: Implement** `setSummary` in `core.js`, then replace the five writes: `board.js:714` → `setSummary(<the same string>, true)`; `repos.js:383`, `main.js:11` (`NO_REPO_TEXT`), `main.js:39` (`text`), `main.js:256` (the no-token text) → `setSummary(…, false)`. The strings themselves do not change.

- [x] **Step 4: Run the file**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py --import-mode=prepend -q`
  Expected: PASS (all, including `test_a_repository_switch_closes_an_open_dialog`).

- [x] **Step 5: Lint and commit** — `uvx ruff@0.17.4 check .` prints `All checks passed!`; the runner commits ("Route every dashboard summary write through setSummary").

---

### Task 2: the Inbox badge as a number with a tooltip

**Depends on:** none

**Files:**
- Modify: `agentflow/dashboard_ui/inbox.js:539-542`
- Test: `agentflow/tests/test_dashboard_js.py` (next to `inboxBadgeCount`'s test, line ~1258)

**Interfaces:**
- Produces: `setInboxBadge(count: number): void` (same name and callers). For `count >= 1`: `#inbox-count` `textContent = String(count)`, `hidden = false`, `#tab-inbox` `title = "Inbox: " + count + " waiting on you"`. For `count <= 0`: `textContent = ""`, `hidden = true`, `title = "Inbox: nothing waiting on you"`. Returns quietly if either node is missing. No cap. Spec § Code style has the body.

- [x] **Step 1: Write the failing test**

```python
def test_the_inbox_badge_is_the_bare_number_and_the_tab_says_it():
    got = js(["inbox.js"], """var made = {"inbox-count": {textContent: "", hidden: true}, "tab-inbox": {title: "Inbox"}};
      $ = (id) => made[id] || null;
      const seen = () => [made["inbox-count"].textContent, made["inbox-count"].hidden, made["tab-inbox"].title];
      setInboxBadge(3); const three = seen(); setInboxBadge(0); const zero = seen(); setInboxBadge(1234);
      [three, zero, seen()]""", None)
    assert got == [["3", False, "Inbox: 3 waiting on you"], ["", True, "Inbox: nothing waiting on you"],
                   ["1234", False, "Inbox: 1234 waiting on you"]]
    assert js(["inbox.js"], "$ = () => null; setInboxBadge(2); 'ok'", None) == "ok"  # no header: no throw
```

- [x] **Step 2: Run it and see it fail**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py --import-mode=prepend -q -k inbox_badge`
  Expected: FAIL — the text is `"(3)"` and the title is unchanged.

- [x] **Step 3: Implement** `setInboxBadge` as in the Interfaces line.

- [x] **Step 4: Run the file** (command from Task 1 Step 4). Expected: PASS.

- [x] **Step 5: Lint and commit** — `uvx ruff@0.17.4 check .`; the runner commits ("Show the Inbox count as a bare number with a tooltip").

---

### Task 3: the two-row header, its CSS, the filters per view, and the release

**Depends on:** Task 1, Task 2

**Files:**
- Modify: `agentflow/dashboard.html` — markup lines 521–545 and 564–569; CSS lines 26–27, 52, 54, 69, 190, 287 (unchanged rule, check it still applies), 465, plus new rules
- Modify: `agentflow/dashboard_ui/main.js` — `show()` (line 136), the `--header-h` observer (top-level, before `restoreMetricsChoice()` at line 199)
- Modify: `docs/agentflow-playbook.md:404`, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py:27`
- Test: `agentflow/tests/test_dashboard.py` (near `test_the_page_loads_repos_js_after_core_js`, line 501), `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: the class `cut` that Task 1's `setSummary` toggles; `#inbox-count`'s `hidden` that Task 2 sets (so the markup's `hbadge` span starts `hidden`).
- Produces: the markup of spec § Design 1 exactly (three header children: `.hrow.hrow-nav`, `.hrow.hrow-ctx`, `#usage-note`); `--header-h` on `document.documentElement`.

- [ ] **Step 1: Write the failing static test** in `test_dashboard.py`:

```python
def test_the_header_is_two_rows_with_icon_buttons():  # spec issue-133 § Testing strategy
    page = (AGENTFLOW / "dashboard.html").read_text(encoding="utf-8")
    head = page[page.index("<header>"):page.index("</header>")]
    nav, ctx = head.index('class="hrow hrow-nav"'), head.index('class="hrow hrow-ctx"')
    tabs = head.index('class="htabs"')
    assert nav < tabs < ctx < head.index('id="usage-note"')
    order = [head.index(f'id="tab-{n}"') for n in ("board", "workflow", "agents", "metrics", "lessons", "graph")]
    assert tabs < order[0] and order == sorted(order)
    right = [head.index(f'id="{i}"') for i in ("new-task", "tab-inbox", "tab-settings", "live")]
    assert order[-1] < right[0] and right == sorted(right) and right[-1] < ctx
    assert ctx < head.index('id="repos"') < head.index('id="board-filters"') < head.index('id="version"') \
        < head.index('id="usage"') < head.index('id="summary"')
    board = page[page.index('<section id="board-view">'):page.index('<section id="workflow-view"')]
    assert 'id="board-filters"' not in board and page.count('id="board-filters"') == 1
    for tab, name in (("tab-inbox", "Inbox"), ("tab-settings", "Settings")):
        button = head[head.index(f'id="{tab}"'):head.index("</button>", head.index(f'id="{tab}"'))]
        assert f'title="{name}"' in button and button.count("<svg") == 1 and 'aria-hidden="true"' in button
        assert f'<span class="vh">{name}</span>' in button and "xmlns" not in button
    assert '<span id="inbox-count" class="hbadge" hidden></span>' in head


def test_the_header_css_cuts_only_the_counts_and_follows_the_header_height():
    page = (AGENTFLOW / "dashboard.html").read_text(encoding="utf-8")
    css = page[:page.index("</style>")]
    cut = css[css.index("#summary.cut"):css.index("}", css.index("#summary.cut"))]
    assert "text-overflow: ellipsis" in cut and "white-space: nowrap" in cut
    note = css[css.index("#usage-note {"):css.index("}", css.index("#usage-note {"))]
    assert "flex: 1 1 260px" not in css and not re.search(r"[{;\s]order:", note) and "flex: 1 1 100%" in note
    assert "top: 64px" not in css and "top: 112px" not in css
    assert css.count("var(--header-h, 96px)") >= 4  # both tops and both max-heights
    badge = css[css.index(".hbadge {"):css.index("}", css.index(".hbadge {"))]
    assert ".vh {" in css and "background: var(--wait)" in badge and "border-radius: 999px" in badge
    main = (UI_DIR / "main.js").read_text(encoding="utf-8")
    assert "typeof ResizeObserver" in main and '"--header-h"' in main
```

  The existing `test_page_is_served_with_a_nonce_and_no_unsafe_dom_sinks` and `test_the_page_loads_repos_js_after_core_js` must keep passing unchanged.

- [ ] **Step 2: Write the failing `show` test** in `test_dashboard_js.py` (`main.js` runs its start-up at load, so the test runs only `VIEWS` and `show`, sliced from the source):

```python
def test_the_board_filters_show_on_the_board_only():
    src = (ENGINE / "dashboard_ui" / "main.js").read_text(encoding="utf-8")
    part = src[src.index("const VIEWS"):src.index("\n}\n", src.index("function show(")) + 2]
    got = js([PAGE_STUB, "core.js"], """var nodes = {};
      document.getElementById = (id) => (nodes[id] = nodes[id] || {hidden: false, a: {}, setAttribute(k, v) { this.a[k] = v; }});
      var setInboxKeys = () => {};
      """ + part + """
      ["board", "inbox", "settings", "graph", "run"].map((v) => { show(v);
        return [v, nodes["board-filters"].hidden, nodes["tab-inbox"].a["aria-pressed"], nodes["tab-settings"].a["aria-pressed"]]; })""", None)
    assert got == [["board", False, "false", "false"], ["inbox", True, "true", "false"],
                   ["settings", True, "false", "true"], ["graph", True, "false", "false"],
                   ["run", True, "false", "false"]]
```

  (`TOKEN` is `""` under `PAGE_STUB`, so `show` loads nothing.)

- [ ] **Step 3: Run both and see them fail**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py agentflow/tests/test_dashboard_js.py --import-mode=prepend -q -k "two_rows or header_css or board_filters_show"`
  Expected: FAIL (no `hrow-nav`; `board-filters` never hidden).

- [ ] **Step 4: Markup.** Rewrite `<header>` as spec § Design 1: tab buttons keep their ids, attributes and `hidden` on `tab-graph`; `#tab-inbox`/`#tab-settings` get `class="hicon"`, `title`, an inline `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">` drawn with `fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"` attributes (a tray for Inbox, a gear for Settings; simple `<path>`/`<circle>` elements, no `xmlns`, no `style`), then the `.vh` label; `#inbox-count` becomes `<span id="inbox-count" class="hbadge" hidden></span>`. Move the `#board-filters` block unchanged (its children and attributes byte for byte) from `#board-view` into `.hrow-ctx` after `#repos`.

- [ ] **Step 5: CSS** — the values of spec § Design 2, in place of the old rules:
  - line 26: `header` → `display: flex; flex-direction: column; gap: 6px;` (keep padding, background, border, `position: sticky; top: 0; z-index: 2`).
  - new: `.hrow`, `.hrow-nav`, `.htabs`, `.hactions`, `.hrow-ctx`, `.hstatus` (`display: flex; align-items: center; gap: 8px; flex: 1 1 0; min-width: 0; justify-content: flex-end`), `header .board-filters { margin-bottom: 0 }`.
  - line 52: `#summary { min-width: 0; color: var(--muted); white-space: normal; }` and `#summary.cut { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }`.
  - line 54: `#usage-note { flex: 1 1 100%; border-radius: 6px; }` (no `order`).
  - `.vh` (`position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0`), `.hicon` (`position: relative; display: inline-flex; align-items: center; justify-content: center; padding: 4px 6px`), `.icon` (`width: 18px; height: 18px`), `.hbadge` (`position: absolute; top: -6px; right: -6px; min-width: 16px; padding: 0 5px; border-radius: 999px; font-size: 11px; line-height: 16px; text-align: center; box-sizing: border-box; background: var(--wait); color: var(--bg)`).
  - `@media (max-width: 900px)`: `.htabs { overflow-x: auto; flex-wrap: nowrap; } .hrow-ctx { flex-wrap: wrap; } #summary.cut { white-space: normal; }`.
  - line 190: `#settings-view .snav { … top: calc(var(--header-h, 96px) + 12px); max-height: calc(100vh - var(--header-h, 96px) - 98px); … }`; line 465: `.graph-side { … top: calc(var(--header-h, 96px) + 60px); max-height: calc(100vh - var(--header-h, 96px) - 72px); … }` (today's gaps below a 52px header).

- [ ] **Step 6: JS in `main.js`.** In `show`, before `if (view === "run") return;`: `$("board-filters").hidden = view !== "board";`. At top level before `restoreMetricsChoice();`: if `typeof ResizeObserver === "function"`, observe `document.querySelector("header")` and on each callback set `document.documentElement.style.setProperty("--header-h", Math.ceil(<header>.getBoundingClientRect().height) + "px")`.

- [ ] **Step 7: Run the dashboard tests**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py agentflow/tests/test_dashboard_js.py --import-mode=prepend -q`
  Expected: PASS (all; the unsafe-sinks and `<h1>` < `#repos` < `#version` tests unchanged).

- [ ] **Step 8: Docs and release.**
  - `docs/agentflow-playbook.md:404`: "The dashboard's Inbox tab, with a count in the header on every view," → "The dashboard's Inbox (the tray icon in the header's first row, with its count, on every view)".
  - `CHANGELOG.md` under `## [Unreleased]` → `### Changed`: one line: the dashboard header is two rows (tabs with `+ New task`, Inbox and Settings icons and `live`; then the repository switcher, the Board filters, version, usage and summary), the Inbox count is a bare number with a tooltip, and the Board's counts line is cut to one line with its full text on hover.
  - Bump `pyproject.toml` `[project] version` and `agentflow/pack.py` `ENGINE_VERSION` to `3.53` (past `main` if it moved); rename `## [Unreleased]` to `## [3.53] - 2026-12-08` and add a fresh empty `## [Unreleased]` above it.
  - Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_portability.py --import-mode=prepend -q` — Expected: PASS.

- [ ] **Step 9: Lint and the manual check.** `uvx ruff@0.17.4 check .` prints `All checks passed!`; `bin/agentflow validate` prints `0 warnings`. Manual (recorded by verify, not here): 1280px row 1 on one line; 800px the tabs scroll and row 2 wraps; light and dark; a page of several repositories (the popup opens below the switcher); the Settings nav and the Graph panel stay below the sticky header when scrolled. The runner commits ("Split the dashboard header into two rows with Inbox and Settings icons").
