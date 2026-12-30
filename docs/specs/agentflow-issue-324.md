# Spec: `backlog.py` moves the synced issues into `synced_issues.py` — V1

Status: proposed

**Depends on:** none

Module `issue-324`, from GitHub issue #324 (part 1 of 4 of splitting `agentflow/backlog.py`, issues #324–#327). It is a
**move**: no command, flag, config key, route or message changes. The answers to the four idea questions (q1–q4) are
settled and recorded as D1–D4. D5–D10 are derived from the issue, the specs of #256 and #257, and the code. Line numbers
are from `80f14be4`.

In short:

- Today `agentflow/backlog.py` (2,020 lines) reads, checks and words the synced issues of GitHub, GitLab and Azure
  Boards itself, and is the only writer of `backlog_state.json`.
- After this change that code lives in `agentflow/synced_issues.py`. It gets the saved state as an argument and returns
  what to save. `backlog.py` still does every read and write of the state file.
- One small timing difference is accepted: the check at the moment of starting uses the state read just before the host
  is asked, not just after (D1).

## Objective

**Who benefits:** contributors, and the agents of later runs, who change how issues are synced or worded. The code sits
in one module of about 300 lines, beside `alert_cards.py`, which does the same job for Dependabot alerts. #325 builds on
it.

**What "done" means:** every name in §Design 1 is defined once, in `synced_issues.py`; the module writes no file and does
not import `backlog`; the existing tests pass with only the changes in §Design 4.

## Assumptions

1. #327 may merge first, since it also edits `backlog.py`. The build reads the line numbers again before it edits.
2. No pack, prompt or skill names a moved name: a pack is config only (CLAUDE.md, "What this repository is").

## Design

### 1. The new module: `agentflow/synced_issues.py`

The module docstring says what the module does and, as in `alert_cards.py`, that `backlog` owns `backlog_state.json`,
that nothing here writes, and that the module never imports `backlog`.

**Constants**, moved word for word with their comments (`:80`–`:92`): `ISSUE_MODULE`, `ISSUE_RESPONSIBILITY`,
`ALL_ISSUES`, `TAKEN`, `TAKEN_GITLAB`, `ISSUE_RESPONSIBILITY_GITLAB`, `TAKEN_BOARDS`, `ISSUE_RESPONSIBILITY_BOARDS`,
`BOARDS`, `ISSUE_MODULE_BOARDS`, `BOARDS_SYNC_OFF`.

**Functions other modules call:**

| Today in `backlog.py` | In `synced_issues.py` |
|---|---|
| `_boards` (`:465`) | `boards(cfg) -> bool` |
| `sync_on` (`:470`) | unchanged |
| `_issues_note` (`:476`) | `issues_note(cfg, state) -> str` |
| `_ref` (`:484`) | `ref(number, pic) -> str` |
| `_module_of` (`:489`) | `module_of(number, pic) -> str` |
| `ref_text` (`:494`), `issue_module` (`:499`), `leaves_text` (`:504`) | unchanged |
| the body of `sync_issues` (`:552`) | `refreshed(cfg, repo, state) -> dict` (D5) |
| `_synced` (`:586`) | `synced(cfg, state, host=GITHUB_HOST) -> list[dict]` |
| `_taken_now` (`:721`) | `taken_now(cfg, repo, number, state) -> str \| None` (D1) |
| `_taken_card` (`:888`) | `taken_card(cfg, entry, now) -> tuple[str, dict]` |

**Functions used only inside the module** keep their names: `_synced_words`, `_boards_reason`, `_sync_boards`,
`_waiting_on`, `_taken_now_boards`. Three of them get the state, last in the argument list:

- `_sync_boards(cfg, repo, state) -> dict`;
- `_waiting_on(repo, refs, state) -> list[dict]`, which still reads the runs with `list_runs(repo)`;
- `_taken_now_boards(cfg, repo, number, state) -> str | None`.

**What `refreshed` returns.** The dict holds exactly the keys today's code passes to `_save_state`:

| Case (both the GitHub/GitLab path and the Boards path) | Returned |
|---|---|
| Azure DevOps is off (Boards path only) | `{}` |
| The sync is off and the state has no `issues_label` | `{}` |
| The sync is off and the state has an `issues_label` | `issues: []`, `issues_label: ""`, `issues_note: ""` |
| The host call or its reply fails | `issues_note` alone, so the last list stays |
| The sync works | `issues`, `issues_label`, `issues_note`, `issues_at` |

It catches the same exceptions as today, so a failed host call still never raises.

**Two local variables must be renamed.** Inside today's `_synced`, a local is called `boards`; inside `_taken_now`, a
local is called `synced`. Once the functions `boards` and `synced` have those names, each local would hide the function
in its own body and raise `UnboundLocalError`. The locals become `on_boards` and `issues`.

**Imports:** only what the moved code uses, at the top of the file, with `reason_of` from `alert_cards`. The exception is
`tracker_azure`, which stays imported inside `_sync_boards` and `_taken_now_boards` with its comment, so a repository
with Azure DevOps off never loads it. `datetime` is a module-level name, so a test can patch the clock.

### 2. `agentflow/backlog.py`

- Delete the moved constants and functions. Import the module and reach every moved name through it
  (`synced_issues.ref(...)`), with no alias of an old name (D6).
- `sync_issues` stays, in the shape of `sync_alerts`:

  ```python
  def sync_issues(cfg: Config, repo: Path) -> str:
      """Save what `synced_issues.refreshed` returns into `backlog_state.json`; returns the note the board shows ("" when
      all is well). It never raises when the host fails."""
      repo = Path(repo)
      changes = synced_issues.refreshed(cfg, repo, _load_state(repo))
      if changes:
          _save_state(repo, **changes)
      return changes.get("issues_note", "")
  ```

- `run_start` calls `synced_issues.taken_now(cfg, repo, number, _load_state(repo))`, inside `_SPAWN_LOCK` as today and
  only when the job has an issue.
- `_picture` keeps its choice of the "taken" and responsibility texts, and reads the constants and `boards(cfg)` from
  the new module (D2).
- **These stay:** `_issue_item`, `_issue_blocker`, `_issue_run_params`, `_refuse_starting_issue`, `_refuse_taken`,
  `_load_state`, `_save_state`, `_recheck_after`, and the `sync_alerts` section.
- Remove the imports the move leaves unused; `ruff` names them. By reading, they are `integrations_run`, `tracker` and,
  from `issue_cards`, `GITHUB_HOST`, `ISSUES_MAX`, `UNKNOWN_GITLAB`, `UNKNOWN_OLD_GH`, `IssueHost`, `_cached_card`,
  `_fold`, `_here`, `_label_names`, `_parse_issues`, `_parse_refs` and `with_blockers`. The existing `X as X` aliases
  stay (D3).
- The module docstring's paragraphs on issues and Azure Boards name `synced_issues` where they name moved code.

### 3. Other engine files

- `dashboard.py:833` and `:1412` call `synced_issues.sync_on` and `synced_issues.leaves_text`; `:834` still calls
  `backlog.sync_issues`. The file is over 1,000 lines and may not grow, so the import joins an existing line of the
  `from agentflow import (...)` block.
- Comments only, each on its own line so no file grows: `module_queue.py:152` names
  `synced_issues.ISSUE_MODULE_BOARDS`, and `gitlab_issues.py:91` names `issue_cards._fold`, where that function already
  lives.

### 4. Tests

**Existing tests** change only in the module, the name, the patch target and the new `state` argument of `taken_now`
(D1). What each test checks does not change.

| File | Change |
|---|---|
| `test_backlog.py` | `_synced`, `TAKEN` → `synced_issues`; `ISSUES_MAX`, `_parse_issues` → `issue_cards` |
| `test_backlog_boards.py` | `_synced`, `_taken_now` (with the state), `sync_on`, `ref_text`, `issue_module`, `leaves_text` and the Boards constants → `synced_issues` |
| `test_gitlab_cards.py` | `_synced`, `_taken_now` (with the state), `leaves_text`, `TAKEN_GITLAB` → `synced_issues`; the `datetime` patch at `:101` and its helper's docstring → `synced_issues` |
| `test_issue_cards.py` | `_synced`, `_taken_now` (with the state) → `synced_issues` |
| `test_boards_sync.py` | `:454` reads `ISSUES_MAX` from `issue_cards` |
| `test_config.py` | `:4708` calls `synced_issues.sync_on` |

A `datetime` patch left on `backlog` would raise no error, because `backlog.py` still imports `datetime`. The tests at
`test_gitlab_cards.py:157` and `:207` use that clock, so they must be run after the patch moves.

**New file `test_synced_issues.py`** (D4), with a stand-in tracker and no real host:

1. `refreshed` on a working sync returns the four keys, and no `backlog_state.json` exists afterwards.
2. `refreshed` on a failed host call returns `issues_note` alone, and no `backlog_state.json` exists afterwards.
3. In a fresh Python process, importing `agentflow.synced_issues` loads neither `agentflow.backlog` nor
   `agentflow.tracker_azure`, `agentflow.ado_http` or `agentflow.ado_auth`. It follows
   `test_backlog_boards.py:259`, which stays.

### 5. Docs and changelog

- `docs/large-files.md`: the `backlog.py` row shows the real `wc -l` count (it says 2170) and moves to its place in the
  order, with the `#` column renumbered. The header sentence records the recount after issue 324. The row stays, because
  the file is still over 1,000 lines.
- `ARCHITECTURES.md` §5: a row after `alert_cards.py` for `synced_issues.py`: "The Backlog's synced issue cards, moved
  out of `backlog.py`: reading the open issues of GitHub, GitLab or Azure Boards, checking the cached ones, the check at
  the moment of starting and each host's wording. It writes nothing." The "Work intake" row (`:383`) and the diagram node
  (`:211`) name the module too.
- `docs/feature-map.md`: the **Code** line of `issue-cards` links `synced_issues.py` beside `backlog.py` (D8).
- `changelog.d/issue-324.md`: one bullet under `### Changed`: the synced issues of the Backlog moved from `backlog.py`
  into `synced_issues.py`, with no change to commands or messages.
- Unchanged: the version, `CHANGELOG.md`, the playbook and `pack_fix.py`.

## Settings page

No config key is added, renamed or removed, so the page does not change.

## Contracts

- **Provided:** `agentflow.synced_issues`, with the constants and public functions of §Design 1. #325 calls `ref_text`.
- **Kept:** `backlog.sync_issues(cfg, repo) -> str`, `backlog.refresh` and `backlog.snapshot`, with the same signatures
  and results. The keys and values of `backlog_state.json` do not change, so a state file written before the change is
  read as before.
- **Trust:** the cached issues are still checked field by field as untrusted input (`synced`), and no issue title reaches
  a refusal text.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_synced_issues.py agentflow/tests/test_backlog_boards.py agentflow/tests/test_gitlab_cards.py agentflow/tests/test_issue_cards.py agentflow/tests/test_boards_sync.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_backlog.py agentflow/tests/test_alert_cards.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py -k "backlog or board or issue or sync" --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py -k "sync" --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py --import-mode=prepend -q
python3 .github/scripts/policy_checks.py --base origin/main --worktree --changelog
uvx ruff@0.17.4 check .
wc -l agentflow/backlog.py agentflow/synced_issues.py agentflow/dashboard.py
```

The full suite runs in CI only.

## Project structure

- New: `agentflow/synced_issues.py`, `agentflow/tests/test_synced_issues.py`, `changelog.d/issue-324.md`.
- Edited, code: `agentflow/backlog.py`, `agentflow/dashboard.py`.
- Edited, comments only: `agentflow/module_queue.py`, `agentflow/gitlab_issues.py`.
- Edited, tests: the six files of §Design 4.
- Edited, docs: `docs/large-files.md`, `ARCHITECTURES.md`, `docs/feature-map.md`.

No file on CLAUDE.md's security overlay list changes.

## Testing strategy

- The existing tests are the check that behaviour did not change: they sync from stand-in hosts, read the board, start
  cards and compare the exact texts.
- The three new tests cover the rules the existing ones cannot: the module writes nothing and does not load `backlog`.
- A test that still reads a moved name through `backlog` fails with `AttributeError`, because no alias is kept. The
  `datetime` patch is the one exception (§Design 4).

## Boundaries

- **Always:** move code, comments and texts word for word, apart from the renames, the `state` argument and the returned
  changes of §Design 1; call moved names through the module; read the current line numbers before editing.
- **Ask first:** moving any code that §Design 1 does not name.
- **Never:** import `backlog` from `synced_issues.py`; write a file there; import `tracker_azure` at its top level; change
  a message; keep an alias of a moved name in `backlog.py`; add a `# noqa`, `# type: ignore` or `# pragma: no cover`;
  edit the `explain` goldens or the invariants baseline.

## Success criteria

- [ ] `synced_issues.py` defines every constant and function of §Design 1, is under 500 lines, writes no file, and does
      not import `backlog`.
- [ ] `backlog.py` defines none of them, has no alias of a moved name, and is about 250 lines shorter (D7).
- [ ] `tracker_azure` is imported only inside the two functions that need it.
- [ ] No message, command, flag, config key or key of `backlog_state.json` changes.
- [ ] Existing tests change only as §Design 4 says, and the test files of §Commands pass, with the three new tests.
- [ ] `agentflow/tests/fixtures/explain/*.txt` and `agentflow/tests/fixtures/invariants/baseline.json` are unchanged, and
      the `portability` gate passes.
- [ ] `docs/large-files.md` shows the real `backlog.py` count; `ARCHITECTURES.md` §5 names the new module;
      `docs/feature-map.md` links it under `issue-cards`.
- [ ] `changelog.d/issue-324.md` exists; the version and `CHANGELOG.md` are not edited.
- [ ] `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Out of scope (deferred)

- One adapter per host in place of the `boards(cfg)` branches, including the one left in `_picture` (D2).
- The `X as X` aliases for `issue_cards` in `backlog.py`.
- Moving the existing sync tests into `test_synced_issues.py` (D4).
- The other parts: the card log and form cards (#325), hand edits of `backlog.yml` (#326), other machines' claims (#327).
- Bringing `backlog.py` under 1,000 lines: that needs all four parts.

## Decisions

- **D1 (q1, answer A).** `run_start` reads the state and passes it to `taken_now`. The file is then read just before the
  host call instead of after it. If a refresh saves new data during that call, the check uses the slightly older data; for
  example, a start can still be refused as blocked until the next try. Tests that call `taken_now` gain the argument.
- **D2 (q2, answer A).** Only what the issue lists moves. `_picture` keeps its host choice.
- **D3 (q3, answer A).** `backlog.py` drops every import it no longer uses, and the tests read `ISSUES_MAX` and
  `_parse_issues` from `issue_cards`. The existing `X as X` aliases stay.
- **D4 (q4, answer A).** A small `test_synced_issues.py` is added. Existing tests stay where they are.
- **D5 (derived from the issue and `alert_cards.py`).** The moved sync is called `refreshed`, like
  `alert_cards.refreshed`, so that `sync_issues` names only the function that saves. The state is read before the host
  call here too. For GitLab, the cached blockers therefore come from that earlier read. Only `sync_issues` writes the
  cached issues, so this matters only if two syncs of one repository overlap.
- **D6 (derived from #256 D3, #257 D1 and D5).** Names other modules use lose the underscore, helpers keep theirs, and
  callers use `synced_issues.<name>`, so one patch reaches every caller.
- **D7 (derived from #257 D8).** "About 250 fewer lines" is an estimate, not a target. "Under 500 lines" for the new
  module is a limit.
- **D8 (derived).** In the feature map, only `issue-cards` links `backlog.py` for this code. The `board` entry links it
  for the Board as a whole, so it does not change.
- **D9 (derived).** The issue's proposed name, `synced_issues.py`, is kept: no module or doc uses it.
- **D10 (derived).** `boards` and `synced` keep the plain names of D6, and the two clashing locals are renamed instead.

## Open Questions

None. The four idea questions are answered (D1–D4), and the rest is settled by the issue or derived above.

## Next step

A human approves this spec (edit `Status: proposed` to `approved`), then `writing-plans` writes
`docs/plans/YYYY-MM-DD-issue-324.md`.
