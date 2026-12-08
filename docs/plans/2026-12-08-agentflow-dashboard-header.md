# Plan: the dashboard header, take two

Spec: `docs/specs/agentflow-dashboard-header-proposal.md` (approved 2026-12-08). Prototype: `docs/specs/agentflow-dashboard-header-prototype.html`.

Goal: the version sits beside the brand, the run counts are never cut (they become wrapping segments), the usage pill keeps to one line, and the Board filters get their own header row.

## Task 1: markup and CSS (`agentflow/dashboard.html`)

- [ ] Put `<h1>agentflow</h1>` and `#version` (class `ver`) in a `.brand` group at the start of row 1.
- [ ] Row 2 (`.hrow-ctx`): `#repos`, then `.hstats` holding `#summary` (`display: contents`, so its segments and a notice are items of the strip) and `#usage` (class `pill hseg`).
- [ ] Row 3: `#board-filters` gets the classes `hrow hrow-tools board-filters`, after row 2 and before `#usage-note`.
- [ ] CSS: add `.brand`, `.ver`, `.hstats`, `.hseg` (nowrap), `.hdot`, `.st-warn`, `.st-muted`, `.hrow-tools`, and `.pill.usage-note.hard`. Remove `.hstatus`, `#summary.cut` and its 900 px rule. Add the narrow rules (switcher on its own line, search on a full line) and the ≤ 600 px `+` for New task.

## Task 2: JS

- [ ] `core.js`: `setSummary(content)`. A string is a notice (set as text, class `notice`). An array is the strip's segments, rendered with `patchChildren` keyed by segment. There is no `cut` and no `title` copy.
- [ ] `board.js`: a pure `statsParts(board)` (runs by status in a fixed order with a status class, agents with short model names and the full ids as the title, spend with the per-run budget). `renderBoard` calls `setSummary(statsParts(data))`. `usageLabel` reads ` · observe`, and the usage note gets `hard` on a hard window.
- [ ] `main.js`, `repos.js`: drop `setSummary`'s second argument.

## Task 3: tests

- [ ] `test_dashboard.py`: the three-row order test, `h1 < version < repos`, and the CSS test (no `text-overflow` in the header's strip rules, `.hseg` nowrap).
- [ ] `test_dashboard_js.py`: `setSummary` notice and segments, `statsParts` cases, and the `usageLabel` text.

## Task 4: release

- [ ] Bump to 3.55 (`pyproject.toml`, `pack.ENGINE_VERSION`), add a `CHANGELOG.md` entry, run `test_packaging.py` and `uvx ruff@0.17.4 check .`.
