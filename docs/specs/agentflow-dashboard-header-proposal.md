# Proposal: the dashboard header, take two: the version beside the brand, the run counts in full

Status: approved (2026-12-08; open questions 1 and 2 settled with the recommendations)

Prototype: [agentflow-dashboard-header-prototype.html](agentflow-dashboard-header-prototype.html). Open it in a browser. It shows the proposed header above today's, with the same mock data (taken from the screenshot of 2026-12-08). The top bar switches the width (1440, 1280, 1024, 760, 420), the view (Board or another tab), one or several repositories, 0 or 3 agents running, and the states: normal, busy, a soft or hard usage window with its note, and the two notices. The orange tags give the section of this document that each piece comes from. Its tokens and controls are the ones in [agentflow-dashboard-ux-prototype.html](agentflow-dashboard-ux-prototype.html).

Related: `docs/agentflow-issue-133-proposal.md` (the two-row header that shipped). This proposal revises that one's q1 ("only the Board's counts line is cut to one line") and the layout of its row 2. It also builds on `docs/specs/agentflow-dashboard-ux-proposal.md` §4.1.

## Context

Issue-133 split the header into two rows. At 1280 px, its row 2 still tries to hold four things side by side: the repository switcher, the Board filters, a status group (version, usage and counts) and the counts line. The screenshot of 2026-12-08 shows what happens:

| # | What the reader sees | Why (code at `2f6d9e4`) |
|---|---|---|
| 1 | `v3.54` floats in the middle of row 2, between the filters and the usage pill. Nothing marks it as the engine's version. | `#version` sits in `.hstatus` (`dashboard.html:575`), next to the counts, and `test_dashboard.py:513` pins that order. |
| 2 | The counts line ends in `…(budget per run: s…`. The budget, which is the part you check, is never readable without hovering. | `renderBoard` builds one string (`board.js:714`), and `#summary.cut` is `nowrap` + `ellipsis` (`dashboard.html:64`), as issue-133's q1 chose. |
| 3 | The usage pill breaks onto two lines: `5h 34% · 7d 30%` / `(observe)`. | `.hstatus` is `flex: 1 1 0` and squeezes the pill, which has no `white-space: nowrap`. |
| 4 | The search box wraps under the selects, so row 2 is two lines tall, and the repository switcher sits off-centre beside it. | `.board-filters` wraps (`dashboard.html:82`) inside the space `.hstatus` leaves. |
| 5 | The counts, the agents, the spend and the budget run together in one line split by `|`. | One string, not data. |

The cause is the same for all five: row 2 holds more than fits, and the counts line was made to give way.

## Goals

1. The version is part of the brand: `agentflow v3.54`, top left, on every view.
2. The status line is never cut. Each fact keeps its whole text at every width, and the line wraps between facts, never inside one.
3. Each fact is scannable: the run counts by status (coloured as on the Board), the agents running, today's spend with the per-run budget, and the usage window, as separate segments.
4. The Board filters sit on one line at 1280 px.
5. The same ids, the same data and the same endpoints. No new config key, no API change, no new dependency.

Non-goals: new header content, a new tab order, a change to the Inbox, Settings, New task or live controls, and light/dark tokens (unchanged).

## Design

```
1280 px, Board, several repositories
┌───────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ agentflow (v3.54)  [Board] Workflow Agents Metrics Lessons Graph            [+ New task] [▭²] [⚙] ● live │  row 1  §1
│ [agentflow-harness ▾][☆]  (● 1 running ● 30 done ● 1 cancelled) (0 agents running)                     │  row 2  §2
│                           ($60.84 today · per run: soft $8.00 · hard $12.00) (5h 34% · 7d 30% · observe) │
│ [Any lane ▾] [Any status ▾] ☐ needs me  [Search module, issue, branch                    ]              │  row 3  §3
└───────────────────────────────────────────────────────────────────────────────────────────────────────┘
  (a soft or hard usage window adds one full-width note line under row 3: §4)
```

At 1280 px, row 2 fits on one line (see the prototype). The drawing above shows it wrapped, which is what happens when 3 agents are running or many statuses are present.

### 1. Row 1: the brand carries the version

- `<h1>agentflow</h1>` and `#version` move into one `.brand` group at the start of row 1: `<div class="brand"><h1>agentflow</h1><span id="version" class="ver" hidden></span></div>`.
- `.ver` is a small outlined monospace pill (11 px, `--muted` text, `--line` border), aligned to the wordmark's baseline. Its tooltip stays `agentflow 3.54` (`main.js:232`).
- The tabs, New task, Inbox, Settings and live are unchanged. Below 600 px, New task shows only `+` and keeps the full label as its accessible name.

### 2. Row 2: the repository and its status strip

Row 2 holds the repository switcher (on a page of several) and the **status strip** `#summary`, and nothing else. The filters move to row 3 (§3) and the usage pill moves into the strip.

The strip is a wrapping flex row of segments. Each segment is a rounded `--chip` capsule with `white-space: nowrap`, so the line breaks between segments and never inside one, and nothing is cut. Numbers are `--ink` and tabular; labels are `--muted`.

| Segment (`data-key`) | Content | Notes |
|---|---|---|
| `runs` | `● N <status>` per status, with a dot coloured by status (`running` accent, `waiting` purple, `held`/`stalled` amber, `failed`/`stopped` red, `done` green, `cancelled` muted) | A fixed order: `running, refining, held, stalled, waiting, paused, failed, stopped, done, cancelled`, then any other status in the Board's order. With no runs it says `no runs`. |
| `agents` | `N agents running`, plus `(opus-5-5 2 · sonnet-5-5 1)` when any are running | Singular for 1. The `claude-` prefix is dropped in the label only; the full id stays in the tooltip. |
| `spend` | `$60.84 today · per run: soft $8.00 · hard $12.00` | `money()` already prints `-` for an unset budget. |
| `usage` | `5h 34% · 7d 30% · observe` (the old `#usage` pill, same id) | `soft` turns the segment amber and `hard` red, as `.pill.soft`/`.pill.hard` do today. The tooltip (`resets HH:MM · N runs wait`) is unchanged. |

Code:
- `board.js` gains a pure `statsParts(board)`, which returns the segments as data (`{key, level, title, items: [{dot, value, label}]}`), so `test_dashboard_js.py` can pin it like `usageLabel`. `renderBoard` renders the parts into `#summary` with `el()` and `patchChildren` (keyed by segment), so a refresh doesn't flicker and an open tooltip stays put.
- `usageLabel` is unchanged. Its `text` replaces ` (observe)` with ` · observe`, so the segment reads as one run of `·` facts. This is the one text change, and its tests change with it.

### 3. Row 3: the Board's filters

`#board-filters` becomes its own row (`class="hrow hrow-tools board-filters"`), after row 2, and keeps `role="search"`. `main.js:145` already hides it off the Board, so the row disappears on the other views and the header shrinks. With row 2 no longer sharing its width, the selects, `needs me` and the search fit on one line at ≥ 1024 px. The search grows to 420 px (`flex: 1 1 240px; max-width: 420px`).

### 4. Notices and the usage note

- A notice (`loading <repo>…`, `Could not load: …`, the no-token line, no repository) takes the strip's place, as a plain line that wraps in full, as today. `setSummary(text)` loses its `cut` argument: no caller cuts any more, and the `title` copy of the text goes too.
- `#usage-note` stays the header's last child, a full-width line under row 3. It is unchanged except that it takes the segment's `soft`/`hard` colour.

### 5. Narrow screens (≤ 900 px; the real page keeps `@media`)

- Row 1: the brand and version never shrink, the tabs scroll sideways (as today) and the actions stay pinned right.
- Row 2: the switcher takes its own line, and the strip's segments wrap under it, each one whole.
- Row 3: the selects and `needs me` stay on one line, and the search takes a full line below them.
- ≤ 600 px: New task shrinks to `+`.

### 6. Height

The page already follows the header's height through `--header-h` and `ResizeObserver` (`main.js:205`), so the sticky offsets of Settings and Graph need no change.

| View, 1280 px | Today | Proposed |
|---|---|---|
| Board | about 104 px (row 2 is two lines tall) | about 120 px (three rows of one line) |
| Any other tab | about 104 px (row 2 holds the status group) | about 84 px (row 3 is hidden) |

On the Board the header gains about 16 px; that is the cost of never cutting the counts. The alternative, keeping the filters beside the strip, is the layout that fails today.

## Changes by file

| File | Change |
|---|---|
| `agentflow/dashboard.html` | Markup: `.brand` around `h1` + `#version`; row 2's `.hstats` strip holds `#summary` (`display: contents`) and `#usage` (a segment); `#board-filters` becomes row 3. CSS: `.brand`, `.ver`, `.hstats`/`.hseg`/`.hdot` + `.st-warn`/`.st-muted`, `.hrow-tools`; remove `.hstatus`, `#summary.cut` and the `#summary.cut` rule in the 900 px block; add the narrow rules of §5. |
| `agentflow/dashboard_ui/board.js` | `statsParts` (pure) + rendering the strip in `renderBoard`; `usageLabel` text ` · observe`. |
| `agentflow/dashboard_ui/core.js` | `setSummary(text)`: no `cut`, no `title`. |
| `agentflow/dashboard_ui/main.js`, `repos.js` | Callers of `setSummary` drop the second argument. |
| `agentflow/tests/test_dashboard.py` | `test_the_header_is_two_rows_with_icon_buttons` → three rows: `h1` < `#version` < tabs < actions < `#repos` < `#summary` < `#board-filters` < `#usage-note`; `test_the_page_loads_repos_js_after_core_js`'s order (`h1` < `version` < `repos`); `test_the_header_css_cuts_only_the_counts…` → asserts that no header rule has `text-overflow: ellipsis` and that `.seg` has `white-space: nowrap`. |
| `agentflow/tests/test_dashboard_js.py` | `statsParts` cases: status order, unknown status last, `no runs`, singular agent, the model list, an unset budget, the usage level; the `usageLabel` text cases. |
| `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | `Changed` line and the version bump (each PR is a release). |

No engine Python, no prompt, no config key and no API route changes, so nothing goes in playbook §14 or `pack_fix.py`. No file on the security overlay's path changes.

## Testing

- The affected files: `test_dashboard.py`, `test_dashboard_js.py`, `test_packaging.py`, then `uvx ruff@0.17.4 check .`. CI runs the full suite.
- By eye, in `agentflow dashboard` at 1440, 1280, 1024, 760 and 420 px, in light and dark, on the Board and on another tab, with one and several repositories, and with a soft usage window: no ellipsis in the header, and the version beside the brand.

## Out of scope

- Making a segment clickable (for example, `waiting 3` opening the Inbox, or a status filtering the Board). It's cheap once the segments are data, but it's a separate change.
- A daily spend budget (only the per-run budget exists).

## Open questions

1. **Settled: row 3.** Row 3 or the Board's own toolbar? The filters could leave the sticky header and sit above the columns, scrolling away with them. That would save about 34 px on the Board, but issue-133 moved them into the header on purpose (they stay in reach while you scroll a long Done column). Recommendation: keep them as header row 3.
2. **Settled: short.** Model names in the `agents` segment: short (`opus-5-5 2`) with the full id in the tooltip, or the full id? Recommendation: short.

## Next step

The plan is `docs/plans/2026-12-08-agentflow-dashboard-header.md`.
