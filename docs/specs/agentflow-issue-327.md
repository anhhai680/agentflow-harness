# Spec: `backlog.py` moves the display of other machines' claims into `claim_cards.py` — V1

Status: proposed

**Depends on:** none

Module `issue-327`, from GitHub issue #327 (part 4 of 4 of splitting `agentflow/backlog.py`, issues #324–#327). It is a
**move**: no command, flag, config key, route or message changes. The answers to the three idea questions (q1–q3) are
settled and recorded as D1–D3. D4–D8 are derived from the issue, the spec of #324 and the code. Line numbers are from
`d959e9a3`, after #324 merged; the issue's own line numbers are older.

In short:

- Today `agentflow/backlog.py` (1,765 lines) decides which claims of other machines the Board and
  `agentflow backlog list` show, and how each one looks.
- After this change that code lives in `agentflow/claim_cards.py`, and `backlog.py` calls it. `backlog.py` is about 100
  lines shorter.
- The new module only computes from its arguments: it runs no git and reads no file, clock or network.

## Objective

**Who benefits:** contributors, and the agents of later runs, who change how a claim is shown. One rule decides this for
`snapshot`, `backlog_view`, `add_issue_item`, `begin_start` and `refresh`, and it gets one small module of its own.

**What "done" means:** every name in §Design 1 is defined once, in `claim_cards.py`; the module does not import
`backlog`; the existing tests pass with only the two changes in §Design 3.

## Assumptions

1. #325 or #326 may merge first, since they also edit `backlog.py`. The build reads the line numbers again before it
   edits.
2. No pack, prompt or skill names a moved name: a pack is config only (CLAUDE.md, "What this repository is").

## Design

### 1. The new module: `agentflow/claim_cards.py`

The module docstring says what the module does, that it compares claims with the runs here (which `claims.py` knows
nothing of), that `now` is an argument and nothing here runs git or reads a file, and that it never imports `backlog`.

| Today in `backlog.py` | In `claim_cards.py` |
|---|---|
| `NOTE_MAX` (`:539`) | unchanged, 300 |
| `_cached_claims` (`:557`) | `cached_claims(cfg, state) -> dict[str, claims.Claim]` |
| `_claims_note` (`:574`) | `claims_note(cfg, state) -> str` |
| `_own_claim` (`:585`) | `own_claim(item_id, held, runs) -> bool` |
| `_origin_done` (`:591`) | `_origin_done(state) -> set[str]`: only `shown_claims` calls it, so it keeps its underscore |
| `_shown_claims` (`:600`) | `shown_claims(pic, held) -> dict[str, claims.Claim]` |
| `_claim_fields` (`:627`) | `claim_fields(cfg, held, now) -> dict` |
| `_remote_card` (`:636`) | `remote_card(cfg, item_id, held, pic, lane, now) -> dict` |
| `_claim_detail` (`:646`) | `claim_detail(fields) -> str` |

Bodies, docstrings and comments move word for word, apart from the new names. Arguments and their order do not change.

`shown_claims` reads four keys of `pic`, the dict that `backlog._picture` builds: `entries`, `runs`, `state` and
`file_items`. `remote_card` reads `file_items`. The `shown_claims` docstring names its four keys, because the dict is now
passed between modules; that is the one addition to the moved text.

**Imports:** `claims`, `module_queue`, `sources` and `work_source`; `TITLE_MAX` and `_one_line` from `issue_cards`;
`datetime`, `Config` and `Run` for annotations only.

### 2. `agentflow/backlog.py`

- Delete the moved names and the heading "other machines' claims (D5)". Import the module and reach every moved name
  through it (`claim_cards.shown_claims(...)`), with no alias of an old name (D5).
- The callers:

  | Caller | Calls |
  |---|---|
  | `_picture` (`:687`) | `cached_claims` |
  | `snapshot` (`:796`, `:905`, `:906`) | `shown_claims`, `remote_card`, `claims_note` |
  | `backlog_view` (`:984`–`:1012`) | `shown_claims`, `claim_fields`, `claim_detail` |
  | `add_issue_item` (`:1440`) | `shown_claims` |
  | `begin_start` (`:1605`, `:1606`) | `own_claim`, `NOTE_MAX` |
  | `refresh` (`:1704`) | `cached_claims` |
  | `_file_note` (`:547`) | `NOTE_MAX` (D1) |

- The docstring of `snapshot` (`:788`) and the comment in `backlog_view` (`:997`) use the new names.
- **These stay:** `_file_note`, `NOT_STARTABLE`, `_startable`, the refusal texts of `add_issue_item` and `begin_start`,
  the section "claims: a person frees one" (`:1084`), and every read and write of `backlog_state.json`.
- Remove the import of `TITLE_MAX`, which the move leaves unused (D6). The `X as X` aliases beside it stay.

### 3. Tests

**Existing tests:** two lines change, because they read `TITLE_MAX` through `backlog`. Both read it from `issue_cards`,
which each file already imports:

- `test_backlog.py:1157`
- `test_boards_sync.py:454`

No test reads or patches a moved name today.

**New file `test_claim_cards.py`** (D3). It calls `shown_claims` with a small hand-made `pic` and needs no repository or
git:

1. A claim is not shown in each of these cases. Every case also holds a claim on a second, free item, which must still be
   shown, so a function that returns nothing fails the test.
   - **dropped:** the item is `dropped` in the file;
   - **done here:** the item is `done` in the file, and, as a second case, `done` in `entries`;
   - **done on origin:** the item is in the state's `origin_done`;
   - **held by a run here:** the item's entry names a run here that is still live.
2. In a fresh Python process, importing `agentflow.claim_cards` does not load `agentflow.backlog`. It follows
   `test_synced_issues.py:46`.

### 4. Docs and changelog

- `docs/large-files.md`: the `backlog.py` row shows the real `wc -l` count, and the header sentence records the recount
  after issue 327. The row stays, because the file is still over 1,000 lines; it moves only if its place in the order
  changes.
- `ARCHITECTURES.md` §5: a row after `synced_issues.py` (`:352`) for `claim_cards.py`: "Other machines' claims as the
  Board and `backlog list` show them, moved out of `backlog.py`: which cached claims decide their item's state, the
  read-only card and the wording. It runs no git and reads no file." The "Work intake" row (`:384`) and the diagram node
  (`:211`) name the module too.
- `docs/feature-map.md`: the **Code** line of `claims` (`:236`) links `claim_cards.py` (D2).
- `changelog.d/issue-327.md`: one bullet under `### Changed`: the code that shows other machines' claims moved from
  `backlog.py` into `claim_cards.py`, with no change to commands or messages.
- Unchanged: the version, `CHANGELOG.md`, the playbook and `pack_fix.py`.

## Settings page

No config key is added, renamed or removed, so the page does not change.

## Contracts

- **Provided:** `agentflow.claim_cards`, with `NOTE_MAX` and the seven public functions of §Design 1.
- **Kept:** `backlog.snapshot`, `backlog_view`, `add_issue_item`, `begin_start` and `refresh`, with the same signatures
  and results, including the fields of each `remote_claims` card. The keys of `backlog_state.json` do not change.
- **Trust:** the cached claims and `origin_done` come from a file on disk and are still checked entry by entry
  (`claims.restore`, `sources.MODULE_ID`), and the length limits stay.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_claim_cards.py agentflow/tests/test_boards_sync.py agentflow/tests/test_backlog_cli.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_backlog.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py --import-mode=prepend -q
python3 .github/scripts/policy_checks.py --base origin/main --worktree --changelog
uvx ruff@0.17.4 check .
wc -l agentflow/backlog.py agentflow/claim_cards.py
```

The full suite runs in CI only.

## Project structure

- New: `agentflow/claim_cards.py`, `agentflow/tests/test_claim_cards.py`, `changelog.d/issue-327.md`.
- Edited, code: `agentflow/backlog.py`.
- Edited, tests: `agentflow/tests/test_backlog.py`, `agentflow/tests/test_boards_sync.py`.
- Edited, docs: `docs/large-files.md`, `ARCHITECTURES.md`, `docs/feature-map.md`.

No file on CLAUDE.md's security overlay list changes.

## Testing strategy

- The existing tests are the check that behaviour did not change. The claims section of `test_backlog.py` (from `:2444`)
  claims items from a second clone and checks the Board, `backlog list`, the notes and the refusals; its
  `test_d5_precedence_table` covers which state wins.
- The new tests check the four rules on the function itself, and the import rule, which no existing test covers.
- That the module runs no git and reads no file or clock is checked in review: its imports and calls show it.

## Boundaries

- **Always:** move code, comments and texts word for word, apart from the new names and the docstring addition of
  §Design 1; call moved names through the module; read the current line numbers before editing.
- **Ask first:** moving any code that §Design 1 does not name.
- **Never:** import `backlog` from `claim_cards.py`; run git or read a file, the clock or the network there; change which
  claims are shown or a message; edit `claims.py`, `claim_sync.py` or `claims_boards.py`; keep an alias of a moved name
  in `backlog.py`; add a `# noqa`, `# type: ignore` or `# pragma: no cover`; edit the `explain` goldens or the invariants
  baseline.

## Success criteria

- [ ] `claim_cards.py` defines `NOTE_MAX` and the eight functions of §Design 1, and does not import `backlog`.
- [ ] It runs no git and reads no file, clock or network; `now` is an argument.
- [ ] `backlog.py` defines none of them, has no alias of a moved name, and is about 100 lines shorter (D7).
- [ ] No shown claim, message, command, flag, config key or key of `backlog_state.json` changes.
- [ ] Existing tests change only in the two lines of §Design 3, and the test files of §Commands pass, with the new tests.
- [ ] `agentflow/tests/fixtures/explain/*.txt` and `agentflow/tests/fixtures/invariants/baseline.json` are unchanged, and
      the `portability` gate passes.
- [ ] `docs/large-files.md` shows the real `backlog.py` count; `ARCHITECTURES.md` §5 names the new module;
      `docs/feature-map.md` links it under `claims`.
- [ ] `changelog.d/issue-327.md` exists; the version and `CHANGELOG.md` are not edited.
- [ ] `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Out of scope (deferred)

- Which claims are shown, and the words used for them.
- `claims.py`, `claim_sync.py` and `claims_boards.py`.
- Direct tests of the card, its fields and its wording (D3), and moving the existing claim tests out of
  `test_backlog.py`.
- A typed object in place of the `pic` dict.
- The other parts: the card log and form cards (#325) and hand edits of `backlog.yml` (#326).
- Bringing `backlog.py` under 1,000 lines: that needs all four parts.

## Decisions

- **D1 (q1, answer A).** `NOTE_MAX` is defined once, in `claim_cards.py`. `begin_start` and `_file_note` read it there,
  although `_file_note` is about the backlog file and not about claims.
- **D2 (q2, answer A).** In the feature map only the `claims` entry links `claim_cards.py`. That entry already says that
  `backlog list --json` shows a held card's claim. The `board` entry does not change.
- **D3 (q3, answer A).** `test_claim_cards.py` tests the four rules the issue names and the import rule, and nothing
  more.
- **D4 (derived).** The issue's proposed name, `claim_cards.py`, is kept: no module or doc uses it. The code does not go
  into `claims.py`, which knows nothing of runs.
- **D5 (derived from the issue and #324 D6).** Names `backlog.py` uses lose the underscore, the one internal helper keeps
  its own, and callers use `claim_cards.<name>`, so one patch reaches every caller.
- **D6 (derived from #324 D3).** `backlog.py` drops the import it no longer uses, and the two tests read `TITLE_MAX` from
  `issue_cards`, where it is defined.
- **D7 (derived from #324 D7).** "About 100 fewer lines" is an estimate, not a target.
- **D8 (derived).** The issue says the `docs/large-files.md` row still shows 2170. #324 has already corrected it to 1765,
  so this change only updates that count.

## Open Questions

None. The three idea questions are answered (D1–D3), and the rest is settled by the issue or derived above.

## Next step

A human approves this spec (edit `Status: proposed` to `approved`), then `writing-plans` writes
`docs/plans/YYYY-MM-DD-issue-327.md`.
