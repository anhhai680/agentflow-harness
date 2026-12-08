# Spec: the dashboard header in two rows — Inbox and Settings icons, the switcher beside the Board filters

Status: proposed

**Depends on:** none

From GitHub issue #133 ("Dashboard header: split it into two rows, make Inbox and Settings icons, and move the repository
switcher down beside the Board filters"). The issue is the design. This spec writes down what it settles, the human
answers to the five idea questions (2026-12-08, every one answered A), and the few implementation choices those answers
leave, so the plan does not have to make them.

- **q1 (A).** Only the Board's counts line is cut to one line with an ellipsis (full text in `title`). A notice in
  `#summary` (no token, "Could not load: …", no repository, "loading <repo>…") wraps in full.
- **q2 (A).** Under 900px only the six view tabs scroll sideways. `agentflow` stays left; `+ New task`, the Inbox icon,
  the Settings icon and `live` stay visible on the right.
- **q3 (A).** The whole two-row header stays sticky, and the Settings nav's and the Graph side panel's sticky offsets move
  below the taller header.
- **q4 (A).** The Inbox tooltip is "Inbox" before the first count arrives, "Inbox: nothing waiting on you" at 0 and
  "Inbox: N waiting on you" for N of 1 or more.
- **q5 (A).** No cap: the badge shows the exact number and grows into a pill at 3 digits or more.

## Objective

At a normal laptop width (1280px) the header breaks: it is one wrapping flex row, `#summary` (`flex: 1 1 260px`) grows
to fill the middle, Settings and `live` drop to a line of their own and the summary wraps over three lines between the
pills and the tabs. The repository switcher sits by the name, far from the Board filters that act on the same data.

After this change, **a person using the dashboard** sees a header of two rows with fixed contents:

```
row 1  agentflow   [Board] Workflow Agents Metrics Lessons Graph            [+ New task] [📥 3] [⚙] ● live
row 2  [agentflow-harness ▼][☆] [Any lane ▾][Any status ▾] ☐ needs me [Search…]     v3.53 · 5h 5% · 7d 23% · done 27 · …
       (#usage-note, when shown, on its own full-width line)
```

Row 1 is for getting around and never wraps; row 2 says what you are looking at, with the switcher next to the filters
that act on the repository it names. Success is the issue's acceptance criteria (§ Success criteria below).

## Assumptions

Read from the code on 2026-12-08 (`main` at 95f4425).

1. The header is `agentflow/dashboard.html:521-545`, one flat list of children, styled by `header { display: flex;
   flex-wrap: wrap; … position: sticky; top: 0 }` (`dashboard.html:26`). `#summary` is `dashboard.html:52`,
   `#usage-note` (`order: 1; flex: 1 1 100%`) is `:54`.
2. `#board-filters` (`dashboard.html:564`) is inside `#board-view`. `board.js:620-656` reaches it and its `bf-*` controls
   only by id, so moving the element in the page changes nothing in `board.js`; the URL's filter query keeps driving it.
3. `#summary` has five writers: `renderBoard` (`board.js:714`, the counts line), `refreshBoardNow` (`main.js:11`,
   `NO_REPO_TEXT`), `roundDraw.fail` (`main.js:39`, "Could not load: …"), the no-token notice (`main.js:256`) and the
   repository switch (`repos.js:383`, "loading <repo>…"). Each writes `textContent` only.
4. `setInboxBadge(count)` (`inbox.js:539`) writes `"(N)"` into `#inbox-count`; it is called from `roundDraw.board` on a
   page of one repository (`main.js:31`), from `repos.js:174` on a page of several (every repository's count) and from
   `inbox.js:644`.
5. `show(view, where)` (`main.js:136`) sets each view's `hidden` and each `tab-<name>`'s `aria-pressed` from `VIEWS`
   (`main.js:132`), and returns early for the Run page (`view === "run"`).
6. Sticky offsets that assume the one-row header: `#settings-view .snav { top: 64px }` (`dashboard.html:190`, static
   under 900px at `:287`) and `.graph-side { top: 112px }` (`dashboard.html:465`, static under 1100px at `:466`).
7. The page's CSP is `img-src data:` with nonce-only scripts and styles; `test_page_is_served_with_a_nonce_and_no_unsafe_dom_sinks`
   (`test_dashboard.py:446`) bans `innerHTML`, ` style="`, `http(s)://` and the other sinks in the page source. Inline
   `<svg>` elements are not images and need no `img-src`. CSSOM writes (`el.style.x = …`) are allowed and already used
   (`metrics.js:30`).
8. There is no visually-hidden class and no inline SVG in the page today.
9. `test_the_page_loads_repos_js_after_core_js` (`test_dashboard.py:501`) asserts `<h1>agentflow</h1>` < `id="repos"` <
   `id="version"` in the page source. Engine version is 3.52.

## Design

### 1. The markup (`dashboard.html`)

`<header>` holds three children, in this order:

```html
<header>
  <div class="hrow hrow-nav">
    <h1>agentflow</h1>
    <nav class="htabs" aria-label="Views">  <!-- Board, Workflow, Agents, Metrics, Lessons, Graph (tab-graph stays hidden until /api/info says so) -->
      <button id="tab-board" …>Board</button> … <button id="tab-graph" … hidden>Graph</button>
    </nav>
    <div class="hactions">
      <button id="new-task" type="button" class="primary" hidden>+ New task</button>
      <button id="tab-inbox" type="button" class="hicon" aria-pressed="false" title="Inbox">
        <svg class="icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">…tray…</svg>
        <span class="vh">Inbox</span><span id="inbox-count" class="hbadge" hidden></span>
      </button>
      <button id="tab-settings" type="button" class="hicon" aria-pressed="false" title="Settings">
        <svg class="icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">…gear…</svg>
        <span class="vh">Settings</span>
      </button>
      <span id="live" class="pill">connecting…</span>
    </div>
  </div>
  <div class="hrow hrow-ctx">
    <nav id="repos" hidden aria-label="Repositories">…unchanged…</nav>
    <div id="board-filters" class="board-filters" role="search">…unchanged bf-* controls…</div>
    <div class="hstatus">
      <span id="version" class="pill" hidden></span>
      <span id="usage" class="pill" hidden></span>
      <div id="summary">loading…</div>
    </div>
  </div>
  <span id="usage-note" class="pill usage-note" hidden></span>
</header>
```

- Every existing id stays, with the same element type. `#board-filters` leaves `#board-view` and is no longer there.
- The order `<h1>` < `#repos` < `#version` holds.
- The icons are drawn with `stroke="currentColor"`/`fill="none"` presentation attributes (never a `style` attribute),
  so they take the button's colour: muted text normally, white on the accent background when `aria-pressed="true"`
  (the existing `button[aria-pressed="true"]` rule), in both themes.
- The accessible names are "Inbox" (plus the badge's number when it is drawn: "Inbox 3") and "Settings"; the `title`
  is the tooltip.

### 2. The CSS (`dashboard.html`'s `<style>`)

- `header` becomes a column (`display: flex; flex-direction: column; gap: 6px`), still `position: sticky; top: 0`.
- `.hrow` is a flex row, `align-items: center; gap: 12px`. `.hrow-nav` has `flex-wrap: nowrap`; `.htabs` is
  `flex: 1 1 auto; min-width: 0; display: flex; gap: 6px`; `.hactions` is `flex: 0 0 auto; margin-left: auto`.
- `.hrow-ctx` has `flex-wrap: nowrap` at 900px and up; `.hstatus` is `flex: 1 1 0; min-width: 0; justify-content:
  flex-end`, so it is the part that gives up space.
- `#summary` loses `flex: 1 1 260px`. Its default is a wrapping notice (`white-space: normal`). With the class `cut`
  (the counts line, § 3) it is `white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0`.
- `.board-filters` keeps its rules; its `margin-bottom: 10px` is dropped inside the header.
- `.vh` is the standard visually-hidden rule (1px clip, `position: absolute`, no layout).
- `.hicon` is a square icon button the height of the other buttons; `.icon` is 18px. `.hbadge` is the count: positioned
  at the icon's top-right, `min-width` of one digit, `border-radius: 999px`, `padding: 0 5px`, so 3 digits or more make
  a pill (q5); `background: var(--wait); color: var(--bg)`.
- `#usage-note` drops `order: 1` and keeps `flex: 1 1 100%` as the header's last child: its own full-width line.
- Under 900px (`@media (max-width: 900px)`): `.htabs` gets `overflow-x: auto; flex-wrap: nowrap` (only the tabs scroll,
  q2); `.hrow-ctx` gets `flex-wrap: wrap`, the filters wrap under the switcher, and `#summary.cut` wraps
  (`white-space: normal`) instead of being cut.
- Sticky offsets (q3): `#settings-view .snav { top: calc(var(--header-h, 96px) + 12px) }` and `.graph-side { top:
  calc(var(--header-h, 96px) + 60px) }`, keeping today's gaps below the header (64 − 52 and 112 − 52). Their
  `max-height`s subtract the same amount.

### 3. The JS

- **`--header-h`** (`main.js`): at start, a `ResizeObserver` on `<header>` sets
  `document.documentElement.style.setProperty("--header-h", <height> + "px")` whenever the header's height changes
  (row 2 wrapping, `#usage-note` shown). With no `ResizeObserver`, the CSS default stands.
- **`setSummary(text, cut)`** (`core.js`, so every later script has it): sets `#summary`'s `textContent` to `text`, its
  `title` to `text` when `cut` is true and to `""` otherwise, and toggles the `cut` class. `renderBoard` calls it with
  `cut = true`; the four notice writers (`main.js:11`, `:39`, `:256`, `repos.js:383`) call it with `cut = false`. So a
  notice wraps in full (q1), and a repository switch clears the previous repository's tooltip together with its text.
- **`setInboxBadge(count)`** (`inbox.js`): writes `String(count)` into `#inbox-count` and shows it for a count of 1 or
  more; hides it and empties it at 0. It sets `#tab-inbox`'s `title` to "Inbox: N waiting on you" (N ≥ 1) or "Inbox:
  nothing waiting on you" (0). The markup's `title="Inbox"` stands until the first call (q4). What is counted does not
  change.
- **`show(view, where)`** (`main.js`): sets `$("board-filters").hidden = view !== "board"` before its early return for
  the Run page, so the filters show on the Board view only. `VIEWS` and the `aria-pressed` loop are unchanged.

## Commands

```bash
# While working (the files a task touched)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py --import-mode=prepend -q

# Before the PR
uvx ruff@0.17.4 check .
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q
bin/agentflow validate                     # 0 warnings
bin/agentflow dashboard                    # look at 1280px and at 800px, light and dark, one and several repositories
```

## Contracts

No CLI flag, JSON key, HTTP route, config key, prompt or pack change. The page-level contract the JS and the tests rely
on:

- Ids kept: `tab-inbox`, `inbox-count`, `tab-settings`, every other `tab-*`, `new-task`, `repos`, `repo-button`,
  `repo-default`, `repo-pop`, `repo-filter`, `repo-list`, `repo-none`, `board-filters`, `bf-lane`, `bf-status`,
  `bf-needs`, `bf-q`, `summary`, `usage`, `usage-note`, `version`, `live`.
- New: the classes `hrow`, `hrow-nav`, `hrow-ctx`, `htabs`, `hactions`, `hstatus`, `hicon`, `icon`, `hbadge`, `vh`,
  `cut`; the CSS custom property `--header-h`; the function `setSummary(text, cut)` in `core.js`.

## Project structure

- `agentflow/dashboard.html`: the header markup, the two inline SVGs, the CSS above.
- `agentflow/dashboard_ui/core.js`: `setSummary`.
- `agentflow/dashboard_ui/main.js`: `show()` hides the filters, the `--header-h` observer, the three notice writers.
- `agentflow/dashboard_ui/board.js`: `renderBoard` calls `setSummary(…, true)`.
- `agentflow/dashboard_ui/repos.js`: the "loading <repo>…" writer calls `setSummary(…, false)`.
- `agentflow/dashboard_ui/inbox.js`: `setInboxBadge`.
- `agentflow/tests/test_dashboard.py`, `agentflow/tests/test_dashboard_js.py`: the tests below.
- `docs/agentflow-playbook.md`: the one sentence that calls the Inbox a tab "with a count in the header" (around line
  404) says it is the Inbox icon in the header's first row, with its count.
- `CHANGELOG.md` (`Changed`), `pyproject.toml` and `agentflow/pack.py` (3.52 → 3.53, or past whatever `main` holds).

No engine Python module, prompt or skill changes, so no `pack_fix.py` entry and no security-overlay path.

## Code style

The page's existing style: text only through `textContent`/`el()`, attributes through `setAttribute` or properties,
no `innerHTML` and no `style="…"`. For example:

```js
function setInboxBadge(count) {
  const badge = $("inbox-count");
  const tab = $("tab-inbox");
  if (!badge || !tab) return;
  badge.textContent = count > 0 ? String(count) : "";
  badge.hidden = !(count > 0);
  tab.title = count > 0 ? "Inbox: " + count + " waiting on you" : "Inbox: nothing waiting on you";
}
```

## Testing strategy

`test_dashboard.py` (the page source, static):
- The header has `hrow-nav` before `hrow-ctx`; the six view tabs are inside `.htabs`; `#new-task`, `#tab-inbox`,
  `#tab-settings` and `#live` come after them, in that order; `#repos`, `#board-filters`, `#version`, `#usage` and
  `#summary` are in row 2; `#board-filters` appears before `</header>` and not inside `#board-view`.
- `#tab-inbox` and `#tab-settings` each hold one `<svg … aria-hidden="true">` and a `.vh` span with "Inbox" /
  "Settings", and carry `title="Inbox"` / `title="Settings"`.
- `test_the_page_loads_repos_js_after_core_js`'s order assertion still passes unchanged; the no-unsafe-sinks test still
  passes (no `style="`, no URL — the SVGs carry no `xmlns` URL, which inline SVG in HTML does not need).

`test_dashboard_js.py` (node over the DOM stub, as the file's other tests):
- `setInboxBadge`: 3 → text `"3"`, shown, title "Inbox: 3 waiting on you"; 0 → empty, hidden, title "Inbox: nothing
  waiting on you"; 1234 → `"1234"`.
- `setSummary`: `cut = true` sets the title to the text and adds `cut`; `cut = false` empties the title and removes
  `cut`; a counts line followed by a "loading <repo>…" leaves no title (the switch case).
- `show`: `#board-filters` is shown for `board` and hidden for `inbox`, `settings`, `graph` and `run`; `aria-pressed`
  of `tab-inbox` and `tab-settings` follows the view.

Manual, before the PR (recorded in the verify step's evidence): 1280px row 1 on one line; 800px the tabs scroll and
row 2 wraps; light and dark; a page of several repositories (the popup opens below the switcher and filters); the
Settings nav and the Graph panel stay below the sticky header when scrolled.

## Boundaries

- Always: keep every id in § Contracts; keep `<h1>` < `#repos` < `#version`; run `uvx ruff@0.17.4 check .`; bump the
  version and add the changelog line on the PR's branch.
- Ask first: changing what the summary says, what the Inbox badge counts, or the repository popup's behaviour; an icon
  for any other tab.
- Never: `innerHTML` or another DOM sink, a `style="…"` attribute, an external URL or asset, a new dependency, a change
  to `agentflow/tests/fixtures/explain/*.txt`.

## Success criteria

The issue's acceptance criteria, with the answers folded in:

1. At 1280px wide, row 1 is one line: no tab, `+ New task`, Inbox, Settings or `live` wraps.
2. Inbox and Settings are icon buttons with accessible names "Inbox" and "Settings" and matching tooltips; clicking them
   opens their views, and `aria-pressed` follows the open view (accent colour on the open one).
3. The Inbox badge shows the exact number waiting (`3`, not `(3)`), with no cap, and is not drawn at 0; the tooltip is
   "Inbox" before the first count, "Inbox: nothing waiting on you" at 0 and "Inbox: N waiting on you" otherwise.
4. On a page of several repositories the switcher sits at the start of row 2 and its popup still opens below it and
   filters; with one repository `#repos` stays hidden and row 2 starts with the filters.
5. The Board's filters show in row 2 on the Board view only (hidden on every other view and on the Run page), and the
   URL's filter query still drives them.
6. The Board's counts line stays on one line with an ellipsis and its tooltip is the full text; a notice wraps in full
   with no tooltip; after a repository switch the tooltip never shows the previous repository's summary.
7. Under 900px only row 1's tabs scroll sideways, the right-hand group stays visible, and row 2 wraps cleanly (the
   summary wraps instead of being cut).
8. The whole header stays sticky, and the Settings nav and the Graph side panel stick below it, never under it.
9. Light and dark themes both look right.
10. `test_dashboard.py`, `test_dashboard_js.py`, `test_packaging.py` and `uvx ruff@0.17.4 check .` pass.

## Out of scope (deferred)

- Icons for the other tabs (Board, Workflow, Agents, …): the issue keeps them text.
- Changing what the summary says, or the repository popup's behaviour.
- A collapsible or hamburger menu for small screens.
- Moving the Inbox's or the Agents' own bars into the header.
- A keyboard shortcut for the Inbox or Settings icons.

## Open Questions

None. The five idea questions were answered (2026-12-08, each A) and are folded in above. The three choices this spec
makes inside those answers are implementation, not product: `setSummary` with a `cut` flag (for q1), the measured
`--header-h` property (for q3, so a wrapping row 2 or a shown `#usage-note` never hides the sticky panels), and the
playbook's one-sentence wording fix.

## Next step

Approve this spec by changing its status line to `Status: approved`. Then plan it in
`docs/plans/2026-12-08-agentflow-issue-133.md` with `writing-plans` (no security path is touched).
