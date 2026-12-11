# Retro checks Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every lesson a retro adds names its enforcement (`test`, `lint`, `validate` or `prose`). A non-prose lesson also becomes a `check-l-NNNN` backlog item, which the runner writes as a second commit in the same draft retro PR.

**Architecture:** `lessons.py` gains two optional keys. `retro.check_proposals` checks the new add fields and, given the backlog file read from git at the fork commit (`BacklogBase`), appends one item per non-prose add through `backlog_file.append_item_text`. `_Retro.publish` commits the lessons file, then the backlog file (`gitops.commit_backlog`), and pushes the second sha. The views, `validate`, the digest and the prompt show the new fields. There is no new module, no new config key and no third-party import.

**Tech Stack:** Python 3.12, stdlib plus `pyyaml`, pytest with `fake_agent.py` and the fake `gh`.

**Spec:** `docs/specs/agentflow-retro-checks.md` (read it by section: `grep -n '^#'`).

## Global Constraints

- The vocabulary is `lessons.ENFORCEMENTS = ("test", "lint", "validate", "prose")`. It is fixed in the engine, with no config key.
- `CHECK_MAX = 160` characters for a check's text. `why_prose` is cut to `REASON_MAX` (200).
- Item id `check-l-NNNN` (lowercase; `sources.MODULE_ID`, at most `backlog_file.ID_MAX`), `status: backlog`, never `ready`.
- `lane: feature` only when `"feature" in cfg.lanes`. Otherwise the item has no `lane` key.
- The backlog and lessons files the retro builds on are read from git at the fork commit, never from the work tree.
- A retro commits only the lessons file and the backlog file. The runner never merges.
- No new config key. No `# noqa`, `# type: ignore` or `# pragma: no cover` (`test_invariants.py` baseline).
- `agentflow/tests/fixtures/explain/*.txt` stays byte-identical, and nothing in `.agentflow/**` is edited.
- Model text reaches a file only through `lessons.render` / `backlog_file`, and reaches the PR body only inside code spans (`_code` / `_shown`).
- `uvx ruff@0.17.4 check .` prints `All checks passed!` after every task.

## Review Focus

1. **Model text that YAML or the lessons file can't hold** (a `#`, `: `, quotes, a leading `-` or `[`, U+2028, a lone surrogate) in `check` or `why_prose`. The item is either written so that it reads back the same, or refused with a "not written" reason. The backlog file is never left broken. (Task 4 test `test_hostile_check_text_is_written_safely_or_refused`.)
2. **A backlog file in an unusual but valid shape** (`items: []`, CRLF line endings, a comment after the last item). The append keeps every other line byte-identical. (Task 4 test `test_append_keeps_an_empty_or_crlf_backlog_intact`.)
3. **A non-prose add dropped after its item was built** (over `MAX_ADDS`, or a lesson that won't read back). It leaves no orphan item in the committed backlog text. (Task 4 test `test_a_dropped_add_leaves_no_item`.)
4. **Two non-prose adds in one retro** give two items in order and one backlog commit whose message names both lessons. (Task 5 test `test_two_checks_make_one_backlog_commit`.)
5. **An enforcement in the wrong case or with spaces** (`"Test"`, `" lint "`) is dropped with its `Dropped` line and is never normalised. (Task 3 test `test_enforcement_is_matched_exactly`.)

---

## File Structure

There is no new file. Each change stays in the module that owns it:

| File | Change | Imported by |
|---|---|---|
| `agentflow/lessons.py` | `ENFORCEMENTS`, `enforcement_of`, `Lesson.enforcement` and `Lesson.check`, `KEYS`, parse and render | retro, views, config (Validator) |
| `agentflow/lessons.md` | `- enforcement: prose` on E-0001 to E-0006 | read by `lessons.load` |
| `agentflow/views.py` | `lessons_view` and `lessons_table`: the enforcement and check fields | flow (`agentflow lessons`), dashboard, retro `pr_body` |
| `agentflow/dashboard_ui/lessons.js` | the Lessons tab's Enforcement column | dashboard.html |
| `agentflow/config.py` | `Validator.lessons`: the dangling-check warning | validate |
| `agentflow/retro.py` | `_ADD_FIELDS`, `CHECK_MAX`, `BacklogBase`, `Check`, `Checked`, `check_proposals`, `pr_body`, `_Retro.go/untouched/publish/base_backlog`, `_lessons_table`, `_backlog_statuses` | flow (`agentflow retro`) |
| `agentflow/activity.py` | `checks_committed` in the `commits` kind | dashboard activity |
| `agentflow/prompts/retro.md`, `agentflow/skills/agentflow-retro/SKILL.md` | the enforcement contract (E2) | the retro session |
| `agentflow/pack_fix.py` | one `Retired` entry for the reworded JSON example line | validate `--fix` |
| docs, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | playbook §15 and §16, CLAUDE.md, ARCHITECTURES.md, the version bump | — |

---

### Task 1: Lessons carry `enforcement` and `check`

**Files:**
- Modify: `agentflow/lessons.py` (`KEYS` :61, `Lesson` :73, `_lesson` :143, `render` :246)
- Modify: `agentflow/lessons.md` (each `E-` entry)
- Test: `agentflow/tests/test_lessons.py`

**Depends on:** none

**Interfaces:**
- Produces:
  - `ENFORCEMENTS: tuple[str, ...] = ("test", "lint", "validate", "prose")`
  - `enforcement_of(lesson: Lesson) -> str`: returns `lesson.enforcement or "prose"`
  - `Lesson.enforcement: str | None = None` and `Lesson.check: str | None = None`, added **last and with defaults**, so the positional `Lesson(...)` calls (lessons.py:179, retro.py:735 and the tests) keep working
  - `KEYS = ("applies", "source", "review_by", "target", "baseline", "enforcement", "check")`

- [x] **Step 1: Write the failing tests** in `test_lessons.py`:
  - `test_enforcement_and_check_parse_and_render`: an entry with `- enforcement: test` and `- check: check-l-0004` parses to `enforcement == "test"` and `check == "check-l-0004"`. `render` writes the two lines after `- baseline:`, in that order, and `parse(render(h, ls), "L") == (ls, [])`.
  - `test_a_file_with_neither_key_renders_byte_for_byte`: a fixture lessons file (header plus two entries with every existing key) satisfies `render(split_header(t), parse(t, "L")[0]) == t`.
  - `test_bad_enforcement_and_check_are_problems` (parametrised). Each case leaves the entry out with one problem naming its line:
    - `enforcement: guard` gives `"L-0001 enforcement 'guard' is not one of test, lint, validate, prose"`.
    - `check: Check-L-0004` (capitals) and a 65-character id each give `"L-0001 check '<v>' is not a backlog item id"`.
    - `check: check-l-0004` with `enforcement: prose`, or with no enforcement, gives `"L-0001 has a check but its enforcement is prose"`.
  - `test_enforcement_of_reads_a_missing_key_as_prose`: `enforcement_of` gives `"prose"` for None and `"lint"` for `"lint"`.
  - `test_every_engine_lesson_is_prose`: every lesson of `read(pack.ENGINE_LESSONS, "E")` has `enforcement == "prose"` and `check is None`, with no problems.

- [x] **Step 2: Run them to see them fail**
  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_lessons.py --import-mode=prepend -q`
  Expected: FAIL (`ENFORCEMENTS` and `enforcement_of` don't exist; the unknown key `enforcement`).

- [x] **Step 3: Implement** the interfaces above in `lessons.py`:
  - `_lesson` validates the `check` value with `sources.MODULE_ID.fullmatch(v)` and `len(v) <= backlog_file.ID_MAX` (`backlog_file` imports only `safeio` and `sources`, so there is no cycle).
  - `render` appends `enforcement`, then `check`, after `baseline`, each only when set.
  - Add `- enforcement: prose` after the last key line of E-0001 to E-0006 in `agentflow/lessons.md`.

- [x] **Step 4: Run them to see them pass** (same command). Expected: PASS.

- [x] **Step 5: Lint.** Run `uvx ruff@0.17.4 check .`. Expected: `All checks passed!`

- [x] **Step 6: Commit:** "Give lessons an enforcement and a check key."

---

### Task 2: `agentflow lessons`, the Lessons tab and `validate` show them

**Files:**
- Modify: `agentflow/views.py` (`lessons_view` :1274, `lessons_table` :1312)
- Modify: `agentflow/dashboard_ui/lessons.js` (`renderLessons`)
- Modify: `agentflow/config.py` (`Validator.lessons` :3614)
- Test: `agentflow/tests/test_lessons.py`, `agentflow/tests/test_dashboard_js.py`

**Depends on:** Task 1

**Interfaces:**
- Consumes: `lessons.enforcement_of`, `Lesson.check` (Task 1)
- Produces:
  - each `lessons_view` row gains `"enforcement": enforcement_of(lesson)` and `"check": lesson.check`
  - `lessons_table` gains an `ENFORCEMENT` column after `TARGET`, holding `"<enforcement>"` or `"<enforcement> → <check>"`
  - lessons.js gains a pure `enforcementText(l)` that returns the same string

- [x] **Step 1: Write the failing tests**:
  - `test_lessons_view_and_table_show_enforcement` (beside `test_lessons_view_lists_every_lesson_with_its_effect_and_sources`):
    - a pack lesson with `enforcement: test` and `check: check-l-0004` gives the row values `"test"` and `"check-l-0004"`;
    - a lesson with neither key gives `"prose"` and None;
    - the table has the header `ENFORCEMENT` and a cell `test → check-l-0004`.
  - `test_validate_warns_on_a_check_with_no_backlog_item` (beside the `test_validate_*` cases, :281). It uses a `backlog` pack (`{"work_source": {"kind": "backlog", "path": None}}`) whose `backlog.yml` lacks `check-l-0004`:
    - the warning reads `"lessons .agentflow/lessons.md: L-0001 check 'check-l-0004' names no item of backlog.yml"`;
    - the same lessons file in the default (`capability_map`) pack gives no such warning;
    - adding the item silences it;
    - a lesson with no `enforcement` key gives no warning.
  - `test_enforcement_text_names_the_check` in `test_dashboard_js.py`, loading `lessons.js` with the harness the file already uses: `{enforcement: "lint", check: "check-l-0002"}` gives `"lint → check-l-0002"`, and `{enforcement: "prose", check: null}` gives `"prose"`.

- [x] **Step 2: Run them to see them fail**
  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_lessons.py agentflow/tests/test_dashboard_js.py --import-mode=prepend -q`
  Expected: FAIL.

- [x] **Step 3: Implement:**
  - In views, add the two row keys and the column.
  - In lessons.js, add an "Enforcement" column after "Target", using `enforcementText`. The numeric-column index list `[3, 4, 5]` becomes `[4, 5, 6]`. Set every value as text, never `innerHTML`.
  - In `Validator.lessons`, when `config.backlog_path(cfg.work_source)` is set, read `backlog_file.read(Path(self.repo) / path)` once. When it read, warn for each lesson whose `check` is not an item id. When it didn't, add nothing: `backlog_source` already reports an unreadable file.

- [x] **Step 4: Run them to see them pass** (same command). Expected: PASS.

- [x] **Step 5: Validate.** Run `uvx ruff@0.17.4 check .` and `bin/agentflow validate`. Expected: `All checks passed!` and `0 warnings`.

- [x] **Step 6: Commit:** "Show each lesson's enforcement in lessons, the dashboard and validate."

---

### Task 3: A retro add must name its enforcement

**Files:**
- Modify: `agentflow/retro.py` (`_ADD_FIELDS` :412, `Checked` :435, `check_proposals` :698-742, `_lesson_line` :840, `pr_body` :863, `publish` :1199)
- Test: `agentflow/tests/test_retro.py`

**Depends on:** Task 1

**Interfaces:**
- Consumes: `lessons.ENFORCEMENTS`, `Lesson.enforcement` (Task 1)
- Produces:
  - `_ADD_FIELDS` gains `"enforcement": (str, False)`, `"check": (str, False)` and `"why_prose": (str, False)`. A missing field parses; a non-string raises `ResultError`, as for `target` today.
  - `CHECK_MAX = 160`
  - `Checked.added: list[tuple[Lesson, bool, str]]`: (lesson, engine candidate, `why_prose`), with `""` for a non-prose add. Every added lesson has `enforcement` set.
  - `_lesson_line(lesson: Lesson, candidate: bool, why_prose: str) -> str`

- [x] **Step 1: Update the existing helper first.** `_add(...)` in test_retro.py (:475) gains `enforcement="prose"` and `why_prose="It is a habit of reading the gate's output; no check can see it."` as defaults, put in the dict. Otherwise every existing add would be dropped. Also update `test_parse_proposals_reads_every_field_and_defaults_to_none` (:911) for the three new fields.

- [x] **Step 2: Write the failing tests** (unit tests through the `_apply` helper, :935, unless noted):
  - `test_an_add_without_a_known_enforcement_is_dropped` (parametrised `None`, `"guard"`): each is dropped with the line `"<label>: enforcement <shown> is not one of test, lint, validate, prose"`, and an add after it in the same result is still kept.
  - `test_enforcement_is_matched_exactly` (parametrised `"Test"`, `" lint "`): dropped as above.
  - `test_a_prose_add_needs_why_prose` (parametrised missing, `""`, `"​ "`): dropped with `"<label>: a prose lesson must say why it cannot be a check (`why_prose`)"`.
  - `test_a_non_prose_add_needs_check` (parametrised missing, and whitespace only): dropped with `"<label>: a test lesson must say what check to build (`check`)"` (the enforcement value is substituted).
  - `test_fields_that_do_not_apply_are_ignored`: a prose add with a `check` gets no `check` on its lesson, and the text appears nowhere in the PR body. A test add with a `why_prose` has `""` as its third element.
  - `test_a_prose_add_is_kept_and_the_pr_shows_why` (a flow_repo run, like the happy path :552): the committed lessons file has `- enforcement: prose`, and the PR body's Added line holds `enforcement prose` and `prose because` followed by `_code(why_prose)`.
  - `test_why_prose_is_cleaned_and_cut`: a 300-character `why_prose` with a bidi override appears cut to `REASON_MAX` with the override gone.

- [x] **Step 3: Run them to see them fail**
  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_retro.py --import-mode=prepend -q`
  Expected: the new tests FAIL; the old ones pass with the updated `_add`.

- [x] **Step 4: Implement:**
  - In `check_proposals`, add the B2 rules after the `number > 9999` check, following the spec's "Code style" block (one `label`, one `Dropped` line, `continue`). For a non-prose add, compute the check text as `_clean(add.get("check") or "", CHECK_MAX)` and keep it for Task 4. The new `Lesson` carries `enforcement=`.
  - `_lesson_line` appends `, enforcement <value>`, plus either ` prose because <_code(why)>` or nothing; Task 4 adds the check id.
  - Update the two `checked.added` unpackings (`pr_body`, `publish`).

- [x] **Step 5: Run them to see them pass** (same command). Expected: PASS.

- [x] **Step 6: Lint**, then **commit:** "Make every retro lesson name its enforcement."

---

### Task 4: A non-prose add becomes a backlog item (pure)

**Files:**
- Modify: `agentflow/retro.py` (new `BacklogBase`, `Check`, `NO_BACKLOG`, `_check_item`; `Checked`; `check_proposals`; `apply_proposals`; `pr_body`; `LAST_LINE`)
- Test: `agentflow/tests/test_retro.py`

**Depends on:** Task 3

**Interfaces:**
- Consumes: `backlog_file.parse`, `append_item_text`, `EditRefused`, `BacklogItem`, `FILE_MAX`, `ITEMS_MAX`, `TITLE_MAX` and `NOTES_MAX`; `cfg.lanes`.
- Produces:

```python
NO_BACKLOG = "the pack has no `backlog` work source"

@dataclass(frozen=True)
class BacklogBase:
    """The backlog file as the retro forked from it, read from git (never the work tree)."""
    path: str | None    # config.backlog_path(cfg.work_source); None: no backlog work source
    text: str | None    # the file's text when items may be appended to it, else None
    why_not: str        # "" when `text` is usable; else the reason each check is not written (B5)
    run_id: str = ""    # the retro run, named in each item's notes

@dataclass(frozen=True)
class Check:
    lesson: Lesson                 # as kept: `check` is set only when `item` is
    enforcement: str               # test | lint | validate
    text: str                      # the cleaned check text, at most CHECK_MAX
    sources: tuple[str, ...]
    item: str | None               # the item id written, or None
    why_not: str                   # "" when written
```

  - `Checked` gains `checks: list[Check]`, `backlog_path: str | None` and `backlog_text: str | None`. `backlog_text` is the text to commit, or None when no item was written.
  - `check_proposals(current, p, repo, cfg, digest, today, backlog: BacklogBase | None = None) -> Checked`. None means `BacklogBase(None, None, NO_BACKLOG)`. `apply_proposals` passes the same keyword through.
  - `_check_item(lesson: Lesson, enforcement: str, text: str, run_id: str, lanes: Sequence[str]) -> BacklogItem`
  - `LAST_LINE` stays the lessons-only line. Add `LAST_LINE_CHECKS = f"This PR changes only `{pack.LESSONS_FILE}` and `{{backlog}}`. Merge it to teach future runs and add the checks to the backlog; the runner never merges."` (formatted with the path).

- [x] **Step 1: Write the failing tests** (unit tests through `check_proposals` with a `BacklogBase` built in the test; the sources come from `tmp_git` runs as the existing `_apply` cases do):
  - `test_a_test_add_writes_its_item`: a base text `"items:\n  - id: a\n    title: A\n"` and a `test` add whose check is `"a test that greps the denylist"` give:
    - one `Check` with `item == "check-l-0001"`;
    - a lesson with `check == "check-l-0001"`;
    - a `backlog_text` that parses with no problems to the items `[a, check-l-0001]`, where the new item has `status == "backlog"`, `lane == "feature"` (the python pack's lanes include it), `title == "Test for L-0001: a test that greps the denylist"`, empty `spec`, `plan` and `deps`, and `issue is None`;
    - notes holding `L-0001`, the lesson's title, `test`, the run id, each source, and `"Expire L-0001 once this item is done."`.
  - `test_no_feature_lane_gives_no_lane_key`: with `cfg.lanes` lacking `feature` (patch `lanes: [bug]` through `tmp_cfg`), the appended block has no `lane:` line, so `item.lane == ""`.
  - `test_each_reason_keeps_the_lesson_and_writes_nothing` (parametrised). Each case gives `item is None`, `lesson.check is None`, the lesson still in `checked.lessons`, `backlog_text is None`, and `why_not` containing the shown words:
    - no backlog base: `"no `backlog` work source"`;
    - `BacklogBase("backlog.yml", None, "`backlog.yml` on main is not UTF-8 text")`: `"not UTF-8"`;
    - a parse error passed the same way: its text;
    - an existing item `check-l-0001`: `"already in"`;
    - a flow-style `items: [{id: a}]`: `"flow style"` (`EditRefused`);
    - a base already at `ITEMS_MAX` items: `"more than 2000 items"`;
    - a base within 100 bytes of `FILE_MAX`: `"would pass"`.
  - `test_hostile_check_text_is_written_safely_or_refused` (parametrised: `"a: b # c"`, `"- [x] 'q' \"d\""`, `"x y"`, `"x\ud800y"`): either the item is written and `backlog_file.parse(backlog_text)` returns it with no problems and the original items unchanged, or `item is None` with a reason. It never raises.
  - `test_append_keeps_an_empty_or_crlf_backlog_intact` (parametrised: `"items: []\n"`, and a CRLF file with a comment after its last item): every line of the base is still in `backlog_text` (for CRLF, with CRLF), and the new item parses.
  - `test_a_dropped_add_leaves_no_item`: six `test` adds (`MAX_ADDS` is 5) give exactly 5 items, in add order, with ids `check-l-0001` to `check-l-0005`.
  - `test_the_pr_body_lists_checks_to_build`:
    - `## Checks to build` comes right after `## Lessons`;
    - a written check reads ``written as `check-l-0001` in `backlog.yml` (status `backlog`)``;
    - an unwritten one reads `not written: ` followed by its reason;
    - the check text is in a code span;
    - with no non-prose add, the section is `(none)`;
    - the Added line gains `check check-l-0001` (in a code span);
    - the last line is `LAST_LINE_CHECKS` with `backlog.yml` when `backlog_text` is set, else `LAST_LINE`.

- [x] **Step 2: Run them to see them fail**
  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_retro.py --import-mode=prepend -q`
  Expected: FAIL (`BacklogBase` doesn't exist).

- [x] **Step 3: Implement.** In `check_proposals`, keep a working copy `text = backlog.text`. For each non-prose add, once its `Lesson` is built:
  1. When `backlog.why_not` is set, the reason is that text.
  2. Otherwise, when the id is already among `backlog_file.parse(text)[0]`, the reason is `"an item `check-l-NNNN` is already in `<path>`"`.
  3. Otherwise, build `candidate = append_item_text(text, _check_item(...), name=path)`. `EditRefused` gives the reason `"the backlog edit was refused: <_shown(exc)>"`. More than `ITEMS_MAX` items gives `"`<path>` would hold more than 2000 items"`, and more than `FILE_MAX` UTF-8 bytes gives `"`<path>` would pass 1000000 bytes"`.
  4. With a candidate, set `lesson = replace(lesson, check=item_id)`, then run the existing `_reads_back`. Only when that passes does `text = candidate` stand and the `Check` record the item. An add whose lesson is dropped must not change `text` (Review Focus 3).
  5. Build `_check_item` with `title` cut to `backlog_file.TITLE_MAX`, `notes` cut to `NOTES_MAX`, `status="backlog"`, and `lane="feature" if "feature" in lanes else ""`.
  6. Set `backlog_text = text` only when at least one item was written.
  7. In `pr_body`, add the D2 section after `## Lessons`, the D1 check part on Added lines, and the D3 last line.

- [x] **Step 4: Run them to see them pass** (same command). Expected: PASS.

- [x] **Step 5: Lint**, then **commit:** "Turn each non-prose retro lesson into a backlog item."

---

### Task 5: The retro run reads the backlog from git and commits it second

**Files:**
- Modify: `agentflow/retro.py` (`_Retro.go` :1060, `untouched` :1097, new `base_backlog`, `publish` :1174, new `CHECKS_MESSAGE`)
- Modify: `agentflow/activity.py:42` (`checks_committed` in `"commits"`)
- Test: `agentflow/tests/test_retro.py`

**Depends on:** Task 4

**Interfaces:**
- Consumes: `BacklogBase`, `Checked.backlog_text`, `Checked.backlog_path` and `Checked.checks` (Task 4); `gitops.blob_at`, `gitops.commit_backlog(worktree, message, cfg, path, expected_text, expected_head)`, `config.backlog_path`.
- Produces:
  - `CHECKS_MESSAGE = "Add checks for lessons {ids} from the retro."`, where `ids` is the lesson ids joined with `", "`
  - `_Retro.base_backlog(self, worktree: Path, base: str) -> tuple[BacklogBase, tuple[str, bytes | None] | None]`: the base, plus the (path, bytes) for `untouched` to guard. The guard is None when the file could not be read at all (no item is written then, so nothing needs guarding beyond `tree_state`).
  - `_Retro.untouched(self, worktree, branch, shared, tree, guarded: list[tuple[str, bytes | None, int]]) -> str`. The lessons-path check becomes a loop over `guarded` (path, base bytes, size limit). Keep its current message for the lessons path, and use the same wording with the backlog path.
  - the event `checks_committed` with `key=KEY`, `sha`, `path` and `items` (a list of ids)

- [x] **Step 1: Write the failing tests** (flow_repo runs, as at :552; switch to a backlog pack with `flow_repo.configure({"work_source": {"kind": "backlog", "path": None}})`, then `_commit_on_base(flow_repo, {"backlog.yml": "items:\n  - id: a\n    title: A\n"})` and push the base as the existing base-file tests do):
  - `test_a_test_add_in_a_backlog_pack_makes_two_commits`:
    - `_pr_files == [pack.LESSONS_FILE, "backlog.yml"]` (sorted);
    - `git log --format=%s base..branch` lists `Update lessons from the retro of 2 runs.` and then `Add checks for lessons L-0001 from the retro.`;
    - `git show --name-only` of each commit names one file;
    - the branch's lessons file has `- enforcement: test` and `- check: check-l-0001`;
    - the branch's `backlog.yml` has the item with `status: backlog` and `lane: feature`;
    - the `checks_committed` event's `sha` equals `git rev-parse <branch>` in `flow_repo.origin`, so the push sent the second commit's sha;
    - `lessons_committed` is still emitted with the first sha.
  - `test_two_checks_make_one_backlog_commit`: two `lint` adds give one backlog commit, with the message `Add checks for lessons L-0001, L-0002 from the retro.`, and `items == ["check-l-0001", "check-l-0002"]`.
  - `test_a_pack_without_backlog_makes_one_commit` (the default pack): one commit, `_pr_files == [pack.LESSONS_FILE]`, no `- check:` line, and the PR shows `not written: the pack has no `backlog` work source`.
  - `test_a_broken_backlog_on_the_base_keeps_the_lesson` (parametrised: a file with invalid UTF-8 bytes, and a file `backlog_file.parse` reports an error in): the run finishes with a PR of one commit, and "Checks to build" names the reason. The run is not `blocked`.
  - `test_a_session_that_edits_the_backlog_file_is_stopped` (model: :724, `write={"backlog.yml": ...}`): `guard_violation`, nothing pushed, no PR.
  - `test_a_fifo_at_the_backlog_path_never_hangs_the_runner` (model: :1250): stopped, no PR.
  - `test_the_base_backlog_comes_from_git_not_the_worktree` (model: :1236): an uncommitted change to the main checkout's `backlog.yml` has no effect on the item text committed.
  - `test_a_refused_backlog_commit_stops_with_nothing_pushed`: monkeypatch `retro.commit_backlog` to raise `CommitRejected("x")`. The run is `blocked` with `the backlog commit was refused`, `origin` has no retro branch, and no PR is created (`_blocked_without_push`, :1137).
  - `test_checks_committed_is_a_commit_activity` in `agentflow/tests/test_activity.py`: `checks_committed` is in the `"commits"` kind's event list.

- [x] **Step 2: Run them to see them fail**
  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_retro.py agentflow/tests/test_activity.py --import-mode=prepend -q`
  Expected: FAIL.

- [x] **Step 3: Implement:**
  - **`base_backlog`.** Path is None: `(BacklogBase(None, None, NO_BACKLOG, run.id), None)`. Then `blob_at(worktree, base, path, backlog_file.FILE_MAX)`:
    - `GitError`, `ValueError` or `CalledProcessError`: the reason `"`<path>` on <fork> cannot be read: <exc>"`, guard None;
    - None (no file): the reason `"`<path>` is not on <fork>"`, guard `(path, None)`;
    - not UTF-8: `"`<path>` on <fork> is not UTF-8 text"`, guard `(path, bytes)`;
    - any `error`-level `backlog_file.parse` problem: `"`<path>` on <fork> has an error: <where>: <message>"`, guard `(path, bytes)`;
    - else `BacklogBase(path, text, "", run.id)`, guard `(path, bytes)`.

    It never stops the run (OQ3).
  - **`go`.** Call it right after `base_lessons`, before `git_state` and `tree_state`. Pass `guarded` to `untouched`, and the base to `check_proposals`.
  - **`publish`.** After `lessons_committed`, when `checked.backlog_text` is set:
    1. run `head_moved(worktree, branch, sha)`;
    2. `safeio.write_text(worktree / path, backlog_text)`;
    3. `commit_backlog(worktree, CHECKS_MESSAGE.format(ids=...), cfg, path, backlog_text, expected_head=sha)`. `CommitRejected` gives `"the backlog commit was refused: <exc>"`, `NothingToCommit` the lessons wording with the backlog path, and `GitError` `"<path> could not be committed: <exc>"`, each through `self.stop`;
    4. emit `checks_committed`;
    5. `sha = <new sha>`.

    The existing `git_state` and `head_moved(sha)` checks and `push(sha=sha)` then run on the final sha unchanged.
  - **`activity.py`.** Add `"checks_committed"` to `"commits"`.

- [x] **Step 4: Run them to see them pass** (same command), together with the whole of `test_retro.py`. Expected: PASS.

- [x] **Step 5: Lint**, then **commit:** "Commit a retro's check items to the backlog in a second runner commit."

---

### Task 6: The digest, the prompt and the skill

**Files:**
- Modify: `agentflow/retro.py` (`_lessons_table` :322, `build_digest` :360, new `_backlog_statuses`)
- Modify: `agentflow/prompts/retro.md`, `agentflow/skills/agentflow-retro/SKILL.md`
- Modify: `agentflow/pack_fix.py` (`RETIRED`)
- Test: `agentflow/tests/test_retro.py`, `agentflow/tests/test_pack_fix.py`

**Depends on:** Task 5 (only to serialise the edits to `retro.py` and `test_retro.py`; its code needs only Task 1)

**Interfaces:**
- Consumes: `lessons.enforcement_of` and `Lesson.check` (Task 1); `gitops.blob_at`.
- Produces:
  - `_backlog_statuses(repo: Path, cfg: Config) -> dict[str, str]`: item id to status, read from git at `cfg.project.fork_from`, and `{}` for a pack without a backlog or any read or parse failure (it never raises)
  - `_lessons_table(repo, now, *, full_suite=(), statuses: dict[str, str] | None = None)`: appends the columns `enforcement | check` after `expired`. `check` is `"<id> (<status>)"`, `"<id> (missing)"`, or `-`.

- [x] **Step 1: Write the failing tests**:
  - `test_the_digest_shows_enforcement_and_the_check_status` (beside `test_signals_and_lessons_tables`, :257): a backlog pack whose base `backlog.yml` holds `check-l-0001` with `status: done`, and a lessons file with L-0001 (`test`, `check-l-0001`), L-0002 (`lint`, `check-l-0009`) and L-0003 (no key). The lessons table's header ends with `| enforcement | check |`, and the rows end with `test | check-l-0001 (done) |`, `lint | check-l-0009 (missing) |` and `prose | - |`.
  - `test_the_prompt_asks_for_enforcement_and_expiry`: the rendered dry-run prompt contains `enforcement`, `why_prose`, `"check":`, the sentence about `test`, `lint` or `validate`, and `whose CHECK item is done`.
  - `test_the_retro_example_entry_is_retired` in `test_pack_fix.py`: the entry `retro-example-enforcement` has `file == "retro.md"`, `retired_in == "3.69"` (Task 7 raises both if `main` has moved past 3.68), `old` not in `engine("retro.md")`, and `new` in it.

- [x] **Step 2: Run them to see them fail**
  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_retro.py agentflow/tests/test_pack_fix.py --import-mode=prepend -q`
  Expected: FAIL.

- [x] **Step 3: Implement:**
  - **The digest.** `build_digest` passes `statuses=_backlog_statuses(repo, cfg)`. `_lessons_table` zips `load(repo)` with `effects(...)` as `views.lessons_view` does.
  - **`prompts/retro.md`.** Keep the existing bullets' text. Add a bullet after the lesson bullet: every add names `enforcement` (one of `test`, `lint`, `validate`, `prose`). Prefer `test`, `lint` or `validate` when a check could catch the failure every time: a gate that fails the same way, a pattern a review keeps blocking, or a boundary an agent keeps crossing. Give `check` (one line: what to build) for those, and `why_prose` (one line: why no check can catch it) for `prose`. The runner drops an add without them. Add one bullet after the Expire bullet: also expire a lesson whose `CHECK` item is `done` in the digest's Lessons table.
  - **The JSON example.** Change only its `add` line `"sources": ["<run id>#<seq>"], "engine_candidate": false}],`, which gains `"enforcement": "test", "check": "a test that ...", "why_prose": null`.
  - **`pack_fix.RETIRED`.** Add `Retired(id="retro-example-enforcement", file="retro.md", retired_in="3.69", detect='"engine_candidate": false}],', old=<that exact old line>, new=<the new line(s)>)`.
  - **`SKILL.md`.** Add the same rule (enforcement, `check` or `why_prose`, expiring once the item is `done`) under "What makes a lesson".

- [x] **Step 4: Run them to see them pass** (same command). Expected: PASS. Also run `bin/agentflow validate` (expect `0 warnings`) and `bin/agentflow retro --dry-run` (the digest shows the new columns and nothing is created).

- [x] **Step 5: Lint**, then **commit:** "Ask the retro for each lesson's enforcement and show check status in the digest."

---

### Task 7: Docs, changelog and the version bump

**Files:**
- Modify: `docs/agentflow-playbook.md` §15 (:937; the lesson keys example, the add contract, the two commits, the PR sections) and §16 (:1044; the items a retro writes: `check-l-NNNN`, status `backlog`, and the lane rule)
- Modify: `CLAUDE.md` (the "Lessons and retros" bullets: `lessons.py`'s two keys, `retro.py`'s second commit through `commit_backlog`, `checks_committed`), `ARCHITECTURES.md` (the lessons and retro rows of the §5 table)
- Modify: `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` (`ENGINE_VERSION`)
- Test: `agentflow/tests/test_packaging.py`, the portability gate, explain golden

**Depends on:** Task 2, Task 6

- [x] **Step 1: Write the docs.** Run `grep -n '^## \|^### '` on each file first and edit only the named sections.
- [x] **Step 2: Add the changelog line** under `## [Unreleased]`, `Added`. It names the enforcement key, the check items, and that older engines read the new keys as unknown (spec "Risks").
- [x] **Step 3: Bump the version.** Set `pyproject.toml` and `ENGINE_VERSION` to the next minor above `main`'s (3.68 gives 3.69; if `main` has moved, go past it). Make `pack_fix`'s `retired_in` (Task 6) equal. Rename `[Unreleased]` to `## [3.69] - 2026-12-11` and add a fresh empty `## [Unreleased]`.
- [x] **Step 4: Run the gates:**
  - `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_pack_fix.py agentflow/tests/test_explain_golden.py --import-mode=prepend -q` (expect PASS);
  - `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q` (expect PASS);
  - `uvx ruff@0.17.4 check .` (expect `All checks passed!`);
  - `bin/agentflow validate` (expect `0 warnings`).
- [x] **Step 5: Commit:** "Document retro checks and release 3.69."

---

## Security notes (the `pack_fix.py` overlay, plus untrusted model text)

- Model strings (`check`, `why_prose`, the title) are cleaned by `_clean` (invisible and control characters dropped) and cut before use. They enter `backlog.yml` only as `BacklogItem` fields rendered by `backlog_file`, whose `append_item_text` re-parses the result and refuses any change to the other items (Task 4 Review Focus tests). They enter the PR body only in code spans.
- The item's status is fixed to `backlog` in `_check_item`, never read from the model. Task 4 asserts it.
- The backlog file is read from git at the fork commit (`blob_at`, hardened), and `untouched` guards its work-tree path as it guards the lessons file: no symlink, no FIFO, no hard link (Task 5 tests).
- `commit_backlog` allows exactly `config.backlog_path` and still refuses every other forbidden path, `.agentflow/**` included. The push sends the second commit's sha.
- The `Retired` entry only adds data; `pack_fix`'s apply path is unchanged.
