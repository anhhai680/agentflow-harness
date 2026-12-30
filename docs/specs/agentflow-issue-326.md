# Spec: `backlog.py` moves the hand edits of `backlog.yml` into `backlog_edits.py` — V1

Status: proposed

**Depends on:** issue-325

Module `issue-326`, from GitHub issue #326 (part 3 of 4 of splitting `agentflow/backlog.py`, issues #324–#327). It is a
**pure move**: no behaviour, command, flag, config key, route or message changes. The answers to the three idea
questions (q1–q3) are settled and recorded as D1–D3. D4–D10 are derived from the issue, the specs of #324, #325 and
#327, and the code. Line numbers are from `dc8b5403`; the issue cites those of `80f14be4`.

In short:

- Today `agentflow/backlog.py` (1,341 lines) holds a person's edits of `backlog.yml` beside the Board, the starts and the
  refresh: the `agentflow backlog` commands, the page's add, edit and move, and freeing a claim.
- After this change that code lives in `agentflow/backlog_edits.py` (450 to 480 lines), which never imports `backlog`.
- `add_issue_item` and `backlog_view` stay in `backlog.py`, because they read the whole Board. `add_issue_item` takes the
  same file lock from the new module.
- `backlog.py` ends near 920 lines, under the 1,000-line limit. The other three parts have merged, so this is the last.

## Objective

**Who benefits:** contributors, and the agents of later runs, who change how a person edits `backlog.yml`. That code gets
a module of its own, and `backlog.py` gets under the size limit.

**What "done" means:** every name in §Design 1 is defined once, in `backlog_edits.py`; the module does not import
`backlog`; one lock object guards all four page edits; the existing tests pass with only the changes in §Design 4.

## Assumptions

1. #324, #325 and #327 have merged. The build reads the line numbers again before it edits.
2. No pack, prompt or skill names a moved name: a pack is config only (CLAUDE.md, "What this repository is").

## Design

### 1. The new module: `agentflow/backlog_edits.py`

A short module docstring says that the module holds a person's edits of `backlog.yml` in the working tree (from the
command line and from the page) and the freeing of a claim by hand, that nothing here commits, and that it never imports
`backlog`, which takes `FILE_LOCK` from here.

**Names other modules use:**

| Today in `backlog.py` | In `backlog_edits.py` |
|---|---|
| `_FILE_LOCK` (`:74`) | `FILE_LOCK` |
| `NEEDS_BACKLOG` (`:542`) | unchanged |
| `_backlog_path` (`:592`) | `file_path(cfg, repo) -> Path` (D1) |
| `set_item` (`:613`), `set_status` (`:645`) | unchanged |
| `release_item` (`:728`), `release_on_reopen` (`:758`) | unchanged |
| `add_item` (`:830`), `fix_done` (`:859`) | unchanged |
| `_sha_arg` (`:890`) | `sha_arg(sha) -> str` |
| `add_file_item` (`:942`), `edit_item` (`:1026`), `move` (`:1046`) | unchanged |

**Names used only inside the module** keep their names: `SET_KEYS`, `REOPENED`, `EDIT_KEYS`, `_comma_list`, `_positive`,
`_status_of`, `_by`, `_local_runs`, `_boards_number`, `_release_work_item`, `_spec_file`, `_spec_id`, `_spec_title`,
`_refuse_live`, `_edit_value`, `_edit_fields`, `_refuse_closing_live`.

Code, comments, docstrings and messages move word for word, apart from the three renames. The section banners move with
their code.

**Imports:** only what the moved code uses. `Invalid` and `Refused` come by name from `backlog_cards`, as in #325 D1.
`fetch_remote_branch` comes by name from `gitops`, so a test can patch it on this module.

**The lock:** `add_file_item`, `edit_item` and `move` hold `FILE_LOCK` around the sha check, the read and the write, as
today. `edit_item` still calls `release_on_reopen` after it lets go of the lock, because that call waits on the network.

### 2. `agentflow/backlog.py`

- Delete the moved constants, functions and lock.
- **These stay:** `backlog_view`, `add_issue_item`, `mark_done`, `mark_not_done`, `_known_module`, `_reassess`,
  `QUEUE_RUNNING`, `_SPAWN_LOCK` and `_STATE_LOCK` (D5).
- Import the module, and read every moved name through it: `add_issue_item` uses `backlog_edits.sha_arg`,
  `backlog_edits.NEEDS_BACKLOG`, `backlog_edits.file_path` and `with backlog_edits.FILE_LOCK:`. No alias of a moved name
  is kept, so there is one lock object (D4).
- The docstrings of `_item_fields` (`:347`) and `snapshot` (`:363`) name `backlog_edits.EDIT_KEYS`.
- Remove the imports the move leaves unused; `ruff` names them. By reading, they are `re`, `PurePosixPath`, `Literal`,
  `check_lane` and `HostError`. `fetch_remote_branch` stays, for `refresh`.
- The module docstring says in one sentence that hand edits of `backlog.yml` are in `backlog_edits`. A section banner
  that still has code under it stays, reworded if it no longer describes that code; one left with no code goes.

### 3. The other callers

- **`dashboard.py`:** `_file_edit` calls `backlog_edits.add_file_item` (`:309`), `.edit_item` (`:314`) and `.move`
  (`:318`). `backlog.add_issue_item` (`:311`) does not change. Its docstring says the rest is `backlog`'s to check; it
  names `backlog_edits` too. The file is over 1,000 lines and may not grow, so the import joins the existing line
  `backlog, backlog_cards,` (`:165`), and every edit keeps its line count.
- **`flow.py`:** `fix_done` (`:67`, and the docstring at `:54`), `set_status` (`:357`), `NEEDS_BACKLOG` (`:364`),
  `release_item` (`:381`), `add_item` (`:383`) and `set_item` (`:387`) come from `backlog_edits`. The imports stay inside
  the functions (`:55`, `:349`); the one at `:55` no longer needs `backlog`. `mark_done`, `mark_not_done` and
  `backlog_view` are still read from `backlog`.
- **`backlog_import.py`:** `NEEDS_BACKLOG` (`:430`). The issue does not name this caller. That is its only use of
  `backlog`, so `backlog_edits` replaces the `backlog` import.
- **`config_validate_steps.py`:** the comment at `:546` names `backlog_edits.fix_done`.

### 4. Tests

**Existing tests** change only in the import, the name and the patch target. What each test checks does not change, and
no test moves to another file.

| File | Names now read from `backlog_edits` |
|---|---|
| `test_backlog.py` | `add_file_item`, `edit_item`, `move` |
| `test_backlog_runs.py` | `add_file_item` (`:779`) |
| `test_backlog_cli.py` | `fix_done`, `release_item`, `release_on_reopen`, and the `fetch_remote_branch` patch (`:471`) |
| `test_azure_boards_run.py` | `release_item` |

The patch at `test_backlog_cli.py:471` proves that origin is not asked. `backlog` still has a `fetch_remote_branch`, so a
patch left there raises no error and proves nothing. It must target `backlog_edits`.

**New file `test_backlog_edits.py`** (D2), with three tests:

1. **Import rule.** In a fresh Python process, importing `agentflow.backlog_edits` loads neither `agentflow.backlog` nor
   `agentflow.pipeline`. It follows `test_backlog_cards.py:10`.
2. **One lock.** With `backlog_edits.FILE_LOCK` replaced by a lock that records when it is held, each of `add_file_item`,
   `backlog.add_issue_item`, `edit_item` and `move` writes the file while that lock is held. The test checks this at the
   `backlog_file` write (`append_item`, `set_fields`, `move_item`), so a second lock in `backlog.py` fails it.
3. **The claim is freed outside the lock.** `edit_item` reopens a `done` item with `release_on_reopen` replaced by a
   recorder. The recorder is called once, `FILE_LOCK` is not held at that moment, and its lines are returned.

`bbk`, the fixture with a synced issue, is local to `test_backlog.py`. The new file builds its own repository from the
shared fixtures of `conftest.py`, and no fixture moves.

### 5. Docs and changelog

- `docs/large-files.md`: the `backlog.py` row goes, and the rows below it are renumbered. The header sentence records the
  recount after issue 326, with the real `wc -l` count and "under 1,000, so it has no row". The other counts do not
  change. If the count is still over 1,000, the row stays with that count.
- `ARCHITECTURES.md` §5: a row after `backlog_cards.py` (`:351`) for `backlog_edits.py`: "A person's edits of
  `backlog.yml`, moved out of `backlog.py`: the `agentflow backlog` commands `add`, `set`, `done`, `undone` and
  `release`, the page's add, edit and move behind one file lock, and `validate --fix`'s done items. It commits nothing."
  The "Work intake" row (`:387`) and the diagram node (`:211`) name the module too.
- `docs/feature-map.md`: the **Code** lines of `board`, `backlog` and `backlog-marks` link `backlog_edits.py` (D3).
- `changelog.d/issue-326.md`: one bullet under `### Changed`: the code for hand edits of `backlog.yml` moved from
  `backlog.py` into `backlog_edits.py`, with no change to commands or messages.
- Unchanged: the version, `CHANGELOG.md`, the playbook and `pack_fix.py`.

## Settings page

No config key is added, renamed or removed, so the page does not change.

## Contracts

- **Provided:** `agentflow.backlog_edits`, with the public names of §Design 1.
- **Needed:** `Invalid` and `Refused` from `backlog_cards` (#325). No module that the moved code uses loads `backlog` or
  `pipeline` (checked by importing them in a fresh process), so there is no import cycle.
- **Kept:** the parameters and results of every moved function, and `backlog.add_issue_item` and
  `backlog.backlog_view`.
- **Errors:** the same types with the same texts: `Invalid`, `Refused`, `backlog_file.Stale` and
  `backlog_file.EditRefused`. The dashboard still answers 400 and 409, and `agentflow backlog` still prints `error: ...`.
- **Trust:** the checks on what a browser sends (keys, types, lane, spec path, sha-256) and on a `--spec` path move
  unchanged.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_backlog_edits.py agentflow/tests/test_backlog_cards.py agentflow/tests/test_backlog_cli.py agentflow/tests/test_backlog_import.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_backlog.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_backlog_runs.py agentflow/tests/test_azure_boards_run.py agentflow/tests/test_backlog_boards.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py -k "backlog or board" --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py --import-mode=prepend -q
python3 .github/scripts/policy_checks.py --base origin/main --worktree --changelog
uvx ruff@0.17.4 check .
wc -l agentflow/backlog.py agentflow/backlog_edits.py agentflow/dashboard.py
```

The search for a missed caller, which must print nothing:

```bash
grep -rnwE "backlog\.(_FILE_LOCK|FILE_LOCK|NEEDS_BACKLOG|SET_KEYS|EDIT_KEYS|REOPENED|_backlog_path|file_path|_comma_list|_positive|set_item|set_status|_status_of|_by|_local_runs|_boards_number|_release_work_item|release_item|release_on_reopen|_spec_file|_spec_id|_spec_title|add_item|_refuse_live|fix_done|_sha_arg|sha_arg|_edit_value|_edit_fields|_refuse_closing_live|add_file_item|edit_item|move)" agentflow --include=*.py
```

`grep -rn '"fetch_remote_branch"' agentflow/tests/test_backlog_cli.py` must show the patch on `backlog_edits`.

The full suite runs in CI only.

## Project structure

- New: `agentflow/backlog_edits.py`, `agentflow/tests/test_backlog_edits.py`, `changelog.d/issue-326.md`.
- Edited, code: `agentflow/backlog.py`, `agentflow/dashboard.py`, `agentflow/flow.py`, `agentflow/backlog_import.py`,
  `agentflow/config_validate_steps.py` (one comment).
- Edited, tests: the four files of §Design 4.
- Edited, docs: `docs/large-files.md`, `ARCHITECTURES.md`, `docs/feature-map.md`.

No file on CLAUDE.md's security overlay list changes.

## Testing strategy

- The existing tests are the check that behaviour did not change: they edit the file from the command line and the page,
  free claims, and compare the exact texts.
- The new tests cover what they cannot: the import rule and the two lock rules.
- A caller or test that still reads a moved name through `backlog` fails with `AttributeError`. The `fetch_remote_branch`
  patch is the exception, so §Commands checks it by a search.

## Boundaries

- **Always:** move code, comments and texts word for word, apart from the renames of §Design 1; reach moved names through
  the module; read the current line numbers before editing; run the searches in §Commands after the last edit.
- **Ask first:** moving any code that §Design 1 does not name, including to get the new module under 500 lines.
- **Never:** import `backlog` from `backlog_edits.py`; create a second lock for the file; call `release_on_reopen` while
  holding the lock; merge the repeated steps of the commands and the page; change a message; keep an alias of a moved
  name in `backlog.py`; let `dashboard.py` grow; add a `# noqa`, `# type: ignore` or `# pragma: no cover`; edit the
  `explain` goldens or the invariants baseline.

## Success criteria

- [ ] `backlog_edits.py` defines every name of §Design 1, is under 500 lines, and does not import `backlog`.
- [ ] `backlog.py` defines none of them, keeps no alias, and is about 420 lines shorter (D7).
- [ ] One `FILE_LOCK` object guards `add_file_item`, `add_issue_item`, `edit_item` and `move`, and a test shows it.
- [ ] `edit_item` frees a claim outside the lock, and a test shows it.
- [ ] The searches of §Commands print only what §Commands allows.
- [ ] No message, command, flag or config key changes, and `dashboard.py` has no more lines than before.
- [ ] Existing tests change only as §Design 4 says, and the test files of §Commands pass, with the three new tests.
- [ ] `agentflow/tests/fixtures/explain/*.txt` and `agentflow/tests/fixtures/invariants/baseline.json` are unchanged, and
      the `portability` gate passes.
- [ ] `docs/large-files.md` has no `backlog.py` row (or the real count, if it is still over 1,000); `ARCHITECTURES.md` §5
      names the new module; `docs/feature-map.md` links it under `board`, `backlog` and `backlog-marks`.
- [ ] `changelog.d/issue-326.md` exists; the version and `CHANGELOG.md` are not edited.
- [ ] `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Out of scope (deferred)

- Merging the repeated steps of the commands and the page: taking an id and title from a spec, and freeing a claim on
  reopen. A later change can join them.
- Any change to the live-run check. The gap the issue describes was fixed by #328 (D8), and the fixed code moves as it is.
- Moving the existing edit tests into `test_backlog_edits.py`.
- `backlog_file.py`, and the runner's own writes in `backlog_writes.py`.

## Decisions

- **D1 (q1, answer A).** `_backlog_path` becomes `file_path`. `config.backlog_path` already exists and does something
  else: it returns the configured path or None, while this one returns the file's full path or raises `Invalid`.
- **D2 (q2, answer A).** A small `test_backlog_edits.py` checks the import rule and the two lock rules. Existing tests
  stay where they are.
- **D3 (q3, answer A).** In the feature map, `board`, `backlog` and `backlog-marks` link the new module: it holds code of
  all three.
- **D4 (derived from #256 D3, #257 D1 and D5, #325 D5).** Names other modules use lose the underscore, so the issue's
  `_FILE_LOCK` is `FILE_LOCK` in the new module. Helpers keep theirs. `backlog.py` keeps no alias.
- **D5 (derived from the issue's line range).** `REOPENED` is inside the range, so it moves. `mark_done`, `mark_not_done`
  and their helpers are outside it, and write the hand marks rather than `backlog.yml`, so they stay.
- **D6 (derived).** The issue's proposed name, `backlog_edits.py`, is kept: no module uses it.
- **D7 (derived from #325 D7).** "About 420 fewer lines" (the issue says 430) is an estimate, not a target. "Under 500
  lines" for the new module is a limit.
- **D8 (derived from the code).** The issue's note on the live-run check is out of date: since #328 (`1f5a2993`),
  `set_item` (`:636`) and `add_item` (`:847`) call `_refuse_closing_live`, which refuses `done` and `dropped` on an item with a live run.
  Those calls move unchanged.
- **D9 (derived).** The issue says the `backlog.py` row of `docs/large-files.md` still reads 2170. It reads 1341 now, and
  the row goes because the file ends under 1,000 lines.
- **D10 (derived).** The issue names `flow.py` and `dashboard.py` as callers. `backlog_import.py` also reads
  `NEEDS_BACKLOG`, so it changes too.

## Open Questions

None. The three idea questions are answered (D1–D3), and the rest is settled by the issue or derived above.

## Next step

A human approves this spec (edit `Status: proposed` to `approved`), then `writing-plans` writes
`docs/plans/YYYY-MM-DD-issue-326.md`.
