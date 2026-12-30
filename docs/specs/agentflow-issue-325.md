# Spec: `backlog.py` moves the card log and the form-card rules into `backlog_cards.py` — V1

Status: proposed

**Depends on:** issue-324

Module `issue-325`, from GitHub issue #325 (part 2 of 4 of splitting `agentflow/backlog.py`, issues #324–#327). It is a
**pure move**: no behaviour, command, flag, config key, route, event or message changes. The answers to the four idea
questions (q1–q4) are settled and recorded as D1–D4. D5–D10 are derived from the issue, the specs of #256, #257 and
#324, and the code. Line numbers are from `d959e9a3`; the issue cites those of `80f14be4`.

In short:

- Today `agentflow/backlog.py` (1,765 lines) holds the card log (`backlog.jsonl`), the rules for cards added on the page,
  and the `Invalid` (400) and `Refused` (409) errors, beside the Board, the starts and the refresh. Using a card or
  raising `Refused` means importing the whole file.
- After this change that code lives in `agentflow/backlog_cards.py` (about 350 lines), which never imports `backlog`.
- `backlog.py`, `dashboard.py`, `flow.py` and `backlog_import.py` use the new module. `backlog.py` is about 320 lines
  shorter.

## Objective

**Who benefits:** contributors, and the agents of later runs, who change how cards are stored, added or refused. That
code gets a module of its own that others can import without the Board. #326 builds on it, because its code raises
`Invalid` and `Refused`.

**What "done" means:** every name in §Design 1 is defined once, in `backlog_cards.py`; the module does not import
`backlog`; the existing tests pass with only the changes in §Design 4.

## Assumptions

1. #324 has merged (`d959e9a3`). #327 has not, and it also edits `backlog.py`, so it may merge first. The build reads the
   line numbers again before it edits.
2. No pack, prompt or skill names a moved name: a pack is config only (CLAUDE.md, "What this repository is").

## Design

### 1. The new module: `agentflow/backlog_cards.py`

The module docstring says that the module owns `backlog.jsonl` (an append-only `EventLog` replayed into `Backlog`), the
rules for adding and removing a form card, and the two errors the dashboard answers with 400 and 409. It also says that
the module never imports `backlog`, which records the starts in the same log.

**Constants**, moved word for word (D2): `TEXT_MAX`, `BY`, `LOG_NAME`, `INPUT_FIELDS`, `FIELDS`, `LIVE`,
`NEW_MODULE_IN_FILE`.

**Classes**, moved word for word: `Invalid` (`:84`), `Refused` (`:88`), `Item` (`:96`), `Backlog` (`:133`).

**Functions other modules call:**

| Today in `backlog.py` | In `backlog_cards.py` |
|---|---|
| `_log` (`:186`) | `card_log(repo) -> EventLog` (D3) |
| `new_task` (`:193`) | unchanged |
| `_map_nodes` (`:210`) | `map_nodes(cfg, repo) -> list[sources.ModuleNode]` |
| `_live_runs` (`:232`) | `live_runs(runs) -> list[Run]` |
| `unremovable` (`:267`), `add` (`:321`), `remove` (`:395`) | unchanged |
| `_refuse_starting_issue` (`:519`) | `refuse_starting_issue(number, ref, book) -> None` |

**Functions used only inside the module** keep their names: `_text`, `_check_after`, `_reopen_hint`,
`_new_module_fields`, `_refuse_duplicate_issue`.

No local variable in the moved code has the name of a renamed function, so no local is renamed.

**Imports:** only what the moved code uses, at the top of the file. The exception is
`from agentflow.pipeline import RunOptions, _check_range`, which stays inside `add` as today, so importing the module does
not load the pipeline.

### 2. `agentflow/backlog.py`

- Delete the moved constants, classes and functions.
- Import the four classes by name: `from agentflow.backlog_cards import Backlog, Invalid, Item, Refused` (D1). The
  `raise` lines that stay do not change.
- Reach every other moved name through the module: `backlog_cards.card_log`, `.new_task`, `.map_nodes`, `.live_runs`,
  `.refuse_starting_issue`, `.BY` and `.LIVE`. No alias of an old name is kept (D5).
- **These stay:** `STATE_NAME`, `INTERRUPTED`, the three locks, `lane_labels`, `_label_of_run`, `_issue_blocker`,
  `_refuse_taken`, `begin_start`, `run_start` and `settle_interrupted`. The last three still append their own events
  (`item_added`, `item_starting`, `item_started`, `item_failed`) to the log that `card_log` opens.
- Remove the imports the move leaves unused; `ruff` names them. By reading, that is only the line
  `from agentflow.events import EventLog, nfc`.
- The module docstring's first paragraph names `backlog_cards` where it describes the card log. A section banner left
  with no code under it goes.

### 3. The other callers

- **`dashboard.py`:** `TEXT_MAX` (`:234`), `add` (`:1385`), `Refused` (`:1403`, `:1412`, `:1414`, `:1417`, `:1420`),
  `unremovable` (`:1417`), `remove` (`:1418`) and `Invalid` (`:1422`) come from `backlog_cards`. The file is over 1,000
  lines and may not grow, so the import joins an existing line of the `from agentflow import (...)` block, and every edit
  keeps its line count.
- **`flow.py`:** `cmd_backlog` raises `backlog_cards.Invalid` (`:364`) and catches `backlog_cards.Refused` (`:391`). The
  import joins the one inside the function (`:349`). `backlog.NEEDS_BACKLOG` stays where it is.
- **`backlog_import.py`:** `:187` and `:291` use `backlog_cards.Backlog`. The `backlog` import stays, for
  `backlog.NEEDS_BACKLOG` (`:429`).

### 4. Tests

**Existing tests** change only in the module, the name and the patch target. What each test checks does not change, and
no test moves to another file.

| File | Names now read from `backlog_cards` |
|---|---|
| `test_backlog.py` | `add`, `remove`, `Backlog`, `Invalid`, `Refused` (also the import at `:15`), `TEXT_MAX`, `LOG_NAME`, `_log` → `card_log`, `_reopen_hint` |
| `test_dashboard.py` | `Backlog` (also the `load` patch at `:4239`), `_log` → `card_log` |
| `test_alert_cards.py` | `Backlog`, `Invalid`, `Refused` (the import at `:13`) |
| `test_backlog_import.py` | `LOG_NAME`; its `backlog` import is then unused and goes |
| `test_work_source.py` | `add` |
| `test_azure_boards_run.py`, `test_backlog_boards.py`, `test_backlog_cli.py`, `test_gitlab_cards.py` | `Refused` |

The strings `dashboard.backlog.new_task` in `test_config.py`, `test_work_source.py` and `test_issue_status.py` are config
keys, so they do not change.

**New file `test_backlog_cards.py`** (D4), with one test: in a fresh Python process, importing `agentflow.backlog_cards`
does not load `agentflow.backlog`. It follows `test_synced_issues.py:46`.

### 5. Docs and changelog

- `docs/large-files.md`: the `backlog.py` row shows the real `wc -l` count and moves to its place in the order, with the
  `#` column renumbered. The header sentence records the recount after issue 325. The row stays, because the file is
  still over 1,000 lines. The other rows do not change.
- `ARCHITECTURES.md` §5: a row before `alert_cards.py` (`:351`) for `backlog_cards.py`: "The Backlog's card log and form
  cards, moved out of `backlog.py`: `backlog.jsonl` and its replay, the checks for adding and removing a card, and the
  `Invalid` (400) and `Refused` (409) errors." The "Work intake" row (`:384`) and the diagram node (`:211`) name the
  module too.
- `docs/feature-map.md`: the **Code** line of `board` links `backlog_cards.py` beside `backlog.py` (D8).
- `changelog.d/issue-325.md`: one bullet under `### Changed`: the Backlog's card log and form-card rules moved from
  `backlog.py` into `backlog_cards.py`, with no change to commands or messages.
- Unchanged: the version, `CHANGELOG.md`, the playbook and `pack_fix.py`.

## Settings page

No config key is added, renamed or removed, so the page does not change.

## Contracts

- **Provided:** `agentflow.backlog_cards`, with the constants, classes and public functions of §Design 1. #326 raises
  `Invalid` and `Refused` from it.
- **Needed:** `synced_issues.ref_text(cfg, number)` from #324. No module that `backlog_cards` imports loads `backlog`
  (checked by importing them in a fresh process), so there is no import cycle.
- **Kept:** the events in `backlog.jsonl`, their fields and how they are replayed, so a log written before the change is
  read as before. `backlog.begin_start`, `run_start`, `settle_interrupted`, `snapshot` and `refresh` keep their
  signatures and results.
- **Errors:** `Invalid` is still a `ValueError` and `Refused` still a plain `Exception`. The dashboard still answers 400
  and 409 for them, and `agentflow backlog` still prints `error: ...`.
- **Trust:** the checks on the fields a browser sends (text type, length, NUL bytes, module id, item keys) move
  unchanged.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_backlog_cards.py agentflow/tests/test_alert_cards.py agentflow/tests/test_backlog_import.py agentflow/tests/test_backlog_cli.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_backlog.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_work_source.py agentflow/tests/test_backlog_boards.py agentflow/tests/test_gitlab_cards.py agentflow/tests/test_azure_boards_run.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py -k "backlog or board or card or issue or prepare or refused or start" --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py --import-mode=prepend -q
python3 .github/scripts/policy_checks.py --base origin/main --worktree --changelog
uvx ruff@0.17.4 check .
wc -l agentflow/backlog.py agentflow/backlog_cards.py agentflow/dashboard.py
```

The search for a missed caller. It may print only the config key `dashboard.backlog.new_task`, in strings, comments and
docstrings:

```bash
grep -rnwE "backlog\.(Invalid|Refused|Item|Backlog|TEXT_MAX|BY|LOG_NAME|INPUT_FIELDS|FIELDS|LIVE|NEW_MODULE_IN_FILE|_log|new_task|_map_nodes|_text|_live_runs|_check_after|unremovable|_reopen_hint|_new_module_fields|add|_refuse_duplicate_issue|remove|_refuse_starting_issue)" agentflow --include=*.py
```

`grep -rn "from agentflow.backlog import" agentflow --include=*.py` may print only `views.py:526` (`snapshot`).

The full suite runs in CI only.

## Project structure

- New: `agentflow/backlog_cards.py`, `agentflow/tests/test_backlog_cards.py`, `changelog.d/issue-325.md`.
- Edited, code: `agentflow/backlog.py`, `agentflow/dashboard.py`, `agentflow/flow.py`, `agentflow/backlog_import.py`.
- Edited, tests: the nine files of §Design 4.
- Edited, docs: `docs/large-files.md`, `ARCHITECTURES.md`, `docs/feature-map.md`.

No file on CLAUDE.md's security overlay list changes.

## Testing strategy

- The existing tests are the check that behaviour did not change: they add, refuse, start and remove cards, read the log,
  and compare the exact texts and the HTTP status codes.
- The new test covers the one rule they cannot: the module does not load `backlog`.
- A test or caller that still reads a moved function or constant through `backlog` fails with `AttributeError`. The four
  classes are the exception: `backlog.Refused` still resolves because of the by-name import (D1), and no test fails. The
  search in §Commands is the check for those.

## Boundaries

- **Always:** move code, comments and texts word for word, apart from the renames of §Design 1; call moved functions and
  constants through the module; read the current line numbers before editing; run the search in §Commands after the last
  edit.
- **Ask first:** moving any code that §Design 1 does not name.
- **Never:** import `backlog` from `backlog_cards.py`; import `pipeline` at its top level; change an event, a message or
  how the log is replayed; keep an alias of a renamed name in `backlog.py`; let `dashboard.py` grow; add a `# noqa`,
  `# type: ignore` or `# pragma: no cover`; edit the `explain` goldens or the invariants baseline.

## Success criteria

- [ ] `backlog_cards.py` defines every constant, class and function of §Design 1, is under 500 lines, and does not import
      `backlog`.
- [ ] `backlog.py` defines none of them, imports only the four classes by name, and is about 320 lines shorter (D7).
- [ ] The two searches of §Commands print only what §Commands allows.
- [ ] The dashboard answers 400 for `Invalid` and 409 for `Refused`, and `dashboard.py` has no more lines than before.
- [ ] No message, command, flag, config key or event of `backlog.jsonl` changes.
- [ ] Existing tests change only as §Design 4 says, and the test files of §Commands pass, with the new test.
- [ ] `agentflow/tests/fixtures/explain/*.txt` and `agentflow/tests/fixtures/invariants/baseline.json` are unchanged, and
      the `portability` gate passes.
- [ ] `docs/large-files.md` shows the real `backlog.py` count; `ARCHITECTURES.md` §5 names the new module;
      `docs/feature-map.md` links it under `board`.
- [ ] `changelog.d/issue-325.md` exists; the version and `CHANGELOG.md` are not edited.
- [ ] `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Out of scope (deferred)

- Deleting `FIELDS`, which nothing uses (D2).
- Moving the existing card tests into `test_backlog_cards.py` (D4).
- Moving `begin_start`, `run_start` and `settle_interrupted`, which the issue keeps in `backlog.py`.
- The other parts: hand edits of `backlog.yml` (#326) and other machines' claims (#327).
- Bringing `backlog.py` under 1,000 lines: that needs all four parts.

## Decisions

- **D1 (q1, answer A).** `backlog.py` imports `Invalid`, `Refused`, `Item` and `Backlog` by name, as #256 did with its
  types, and calls the moved functions and constants through the module. Every other module and test takes the classes
  from `backlog_cards`. A search checks that no `backlog.Refused` or similar is left.
- **D2 (q2, answer A).** `STATE_NAME` stays with the state-file code that uses it, although the issue's line range covers
  it. `FIELDS` moves unchanged, so this stays a pure move.
- **D3 (q3, answer A).** `_log` becomes `card_log`, not `log`: `add` and `remove` each have a local called `log`, which
  would hide a function of that name.
- **D4 (q4, answer A).** A small `test_backlog_cards.py` checks the import rule. Existing tests stay where they are.
- **D5 (derived from #256 D3, #257 D1 and D5).** Names other modules use lose the underscore, helpers keep theirs, and
  `backlog.py` keeps no alias. `_reopen_hint` keeps its underscore, because only a test reads it from outside.
- **D6 (derived from the issue's line ranges).** `_text`, `_live_runs`, `_check_after`, `unremovable`, `_reopen_hint` and
  `_new_module_fields` are not named in the issue, but its ranges cover them, and `add` or `remove` calls each one.
- **D7 (derived from #257 D8).** "About 320 fewer lines" (the issue says 330) is an estimate, not a target. "Under 500
  lines" for the new module is a limit.
- **D8 (derived).** In the feature map, only `board` links the new module: adding and removing cards is the Board's. The
  `issue-cards` entry links `backlog.py` for the sync and the start of a synced issue, which stay there.
- **D9 (derived).** The issue's proposed name, `backlog_cards.py`, is kept: no module uses it.
- **D10 (derived).** The issue says the `backlog.py` row of `docs/large-files.md` still reads 2170. #324 has already
  corrected it to 1765, so this change only records its own recount.

## Open Questions

None. The four idea questions are answered (D1–D4), and the rest is settled by the issue or derived above.

## Next step

A human approves this spec (edit `Status: proposed` to `approved`), then `writing-plans` writes
`docs/plans/YYYY-MM-DD-issue-325.md`.
