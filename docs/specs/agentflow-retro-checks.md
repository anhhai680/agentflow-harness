# Spec: retro checks — each lesson names its enforcement, and checks become backlog items — V1

Status: proposed (pending approval)

**Depends on:** invariant-checks

Module 4 of the slop-prevention map (`docs/proposals/agentflow-slop-prevention-proposal.md` §4.5 "Rule 5
(Deterministic Corrections)"; the map is in `docs/specs/agentflow-invariant-checks.md` "Capability map"). It builds
on `invariant-checks`, which turned the engine's own prose invariants into tests.

## Objective

`agentflow retro` turns what finished runs showed into lessons: one line of prose each in `.agentflow/lessons.md`,
read into every later step's prompt. Prose is a rule an agent can read and still skip. Most mistakes a retro sees
(a gate that fails the same way, a pattern a review keeps blocking, a boundary an agent keeps crossing) could
instead be caught every time by a test, a lint rule or a `validate` check. Today nothing in a retro's output asks
which one applies, and nothing records the check that should be built.

After this change:

1. Every lesson a retro adds names its **enforcement**: `test`, `lint`, `validate` or `prose`.
2. A lesson whose enforcement is not `prose` also becomes a **backlog item** for building that check, written in
   the same draft retro PR. The lesson keeps guiding runs until the check exists, and it names its item, so a later
   retro can propose expiring it once the item is `done`.
3. A `prose` lesson must say why it can't be a check. The PR body shows that reason to the human who merges it.

**Who it serves:** the human who reviews a retro PR (who sees which lessons should become checks, and gets the
backlog items ready to promote) and every later run (whose prompts carry fewer rules that a check could enforce).

**Success:** a retro over runs with a repeated deterministic failure opens one PR that adds the lesson with
`enforcement: test` (for example) and `check: check-l-0004`, and appends the item `check-l-0004` to `backlog.yml`
with status `backlog`. Nothing exists until a human merges that PR, and nothing runs until a human promotes the item
to `ready`.

## Decided (the user's answers, 2026-12-11)

These come from the idea questions of run `20261211-1631-feature-retro-checks` (q1–q7, all answered A) and the
capability map:

- **The vocabulary is `test`, `lint`, `validate` and `prose`.** It is fixed in the engine, with no config key.
- **q1: Where it is recorded.** A new lesson key, `- enforcement: test|lint|validate|prose`, which is parsed,
  rendered and shown by `agentflow lessons`. Each `lessons.add` proposal must carry `enforcement`, and the runner
  drops a proposal that has none or has an unknown value, with a `Dropped` line.
- **q2: A non-prose lesson is kept as prose too.** The lesson is added and names its backlog item with a new key,
  `- check: <item id>`, so runs keep its guidance until the check lands. A later retro proposes expiring the lesson
  once the item is `done`.
- **q3: How the item is written.** In the same draft retro PR, as a second runner commit that appends the item to
  the pack's backlog file (`backlog_file`), and allows exactly that file. The item exists only once a human merges
  the PR.
- **q4: A pack with no `backlog` work source** (the deprecated `specs` or `capability_map` kinds, or none) gets a
  "Checks to build" list in the PR body instead, as advice in the way `engine_issues` is. Nothing is written, and
  the lesson is kept, with no `check` line.
- **q5: Who decides prose.** The retro model picks the enforcement. A `prose` lesson must give a one-line
  `why_prose` reason, which the PR body shows. The runner checks only the shape and drops a prose lesson that gives
  no reason. It does not judge from the run logs whether a lesson could have been a check.
- **q6: Existing lessons.** A lesson with no `enforcement` key reads as `prose`, with no warning. This change
  backfills the engine's own `agentflow/lessons.md` by hand. A run can't edit `.agentflow/**`, so the pack's
  `L-0001`–`L-0003` stay as they are, and a later retro or a human may add the key.
- **q7: The item's status and lane.** Status `backlog` (a human promotes it to `ready`), and lane `feature` for
  every enforcement, regression tests included. The item's id comes from the lesson's id (see B4).
- The retro stays read-only and ends in a draft PR that a human merges. The runner never merges it.

## Behaviour

### A. The lessons file: two new keys

`lessons.KEYS` gains `enforcement` and `check`, and `Lesson` gains `enforcement: str | None` and
`check: str | None`. Both keys are optional on every lesson, in both layers.

```
## L-0004 Run the portability gate before finishing a build task
- applies: build
- source: 20261210-0912-feature-pack#418, 20261211-1015-feature-x#77
- review_by: 2027-03-11
- target: gate_first_pass:portability
- baseline: 0.33 over 9 runs to 2026-12-11
- enforcement: test
- check: check-l-0004
The portability gate fails on project strings in engine files; grep its denylist first.
```

- **A1. `enforcement`** is one of `lessons.ENFORCEMENTS = ("test", "lint", "validate", "prose")`. Any other value
  is a parse problem, the same as a bad `review_by`: the entry is left out, and `validate` names its line.
  `Lesson.enforcement` is None when the key is absent. Readers that need a value use
  `lessons.enforcement_of(lesson)`, which returns `"prose"` for None (q6).
- **A2. `check`** is a backlog item id (`sources.MODULE_ID`, at most `backlog_file.ID_MAX` characters). A `check`
  that isn't an id, or a `check` on a lesson whose enforcement is `prose` (or absent), is a parse problem.
- **A3. `render`** writes `enforcement` and then `check` after `baseline`, and only when set, so a file with
  neither key renders byte-for-byte as it does today. `parse(render(h, ls)) == ls` still holds.
- **A4. `select`** is unchanged: what a prompt carries does not depend on enforcement.
- **A5. The engine's lessons.** `agentflow/lessons.md` gets `- enforcement: prose` on each `E-` lesson, by hand, in
  this change (q6, OQ2). E-0006 is enforced by `guards.py` too, but that guard is a separate engine floor, and the
  vocabulary has no `guard` value, so it is `prose` like the others.

### B. The retro's proposals and checks

- **B1. The result shape.** `_ADD_FIELDS` gains three optional fields: `enforcement` (string), `check` (string: one
  line saying what to build, for example "a ruff rule that rejects …") and `why_prose` (string). Each is optional
  at the shape level (`parse_proposals`), so one bad add never makes the whole result unreadable. The value rules
  are in `check_proposals`.
- **B2. The value rules** (in `check_proposals`, after the existing ones, each a `Dropped` line naming the add):
  - `enforcement` missing, or not in `ENFORCEMENTS`: dropped (q1).
  - `prose` with `why_prose` missing, or empty once cleaned: dropped (q5). `why_prose` is cleaned (`_clean`) and cut
    to `REASON_MAX`.
  - `test`, `lint` or `validate` with `check` missing, or empty once cleaned: dropped. `check` is cleaned and cut to
    `CHECK_MAX = 160` characters (so the item's title, B4, fits `backlog_file.TITLE_MAX`).
  - A field that doesn't apply (`check` on a prose add, `why_prose` on a non-prose add) is ignored and is shown
    nowhere.
- **B3. `Checked` gains** `checks: list[Check]`. A `Check` holds one non-prose add: the lesson, its enforcement, the
  check text, its sources, and either the item it wrote or the reason it wrote none. `Checked.added` also carries
  each add's enforcement and `why_prose`, for the PR body.
- **B4. The item.** For a non-prose lesson `L-NNNN`, the item is:
  - `id`: `check-l-NNNN`. The id is lowercase, because `sources.MODULE_ID` refuses capitals. `_next_number` already
    never reuses a lesson number, including those of unmerged retros, so the id is new.
  - `title`: `"<Enforcement> for L-NNNN: <check>"`, for example `Test for L-0004: a test that …`, at most
    `backlog_file.TITLE_MAX`.
  - `status: backlog` (q7), and `lane: feature` when `feature` is one of the pack's lanes (q7). A pack without a
    `feature` lane gets no `lane` key, so `dashboard.backlog.module_lane` decides, and the runner never commits an
    item whose `lane` `validate` would call an error (OQ1).
  - `notes`: the lesson's id and title, the enforcement, the retro run's id, the sources, and the sentence "Expire
    L-NNNN once this item is done." It is at most `backlog_file.NOTES_MAX`.
  - No `spec`, `plan`, `depends_on` or `issue`.
- **B5. When the item is not written.** The runner writes no item, and lists the check under "Checks to build" with
  the reason, when any of these holds. The lesson is kept without a `check` line in each case:
  - the pack has no `backlog` work source (`config.backlog_path` is None) (q4);
  - the backlog file on the fork commit can't be read, isn't UTF-8, or `backlog_file.parse` reports an error. The
    retro does not stop `blocked` here, unlike a malformed lessons file, because the file is not rewritten when no
    item is appended, so skipping the write loses nothing (OQ3);
  - an item with that id already exists;
  - `backlog_file.append_item_text` refuses the edit (`EditRefused`), or the file would pass `FILE_MAX` or
    `ITEMS_MAX`.

  The lesson's `check` key is set only when its item is in the text the runner commits.

### C. The retro run: a second commit

- **C1. Read before the session.** `_Retro.go` reads the backlog file at the fork commit from git (`blob_at`), next
  to the lessons file (`base_lessons`), and never reads it from the work tree. `untouched` also refuses a work-tree
  backlog file that differs from that blob, or that is a symlink, FIFO or hard link, the same way it treats the
  lessons path.
- **C2. The commits.** `publish` commits the lessons file first (`commit_lessons`, unchanged: only that file is
  dirty). Then, when at least one item was written, it writes the backlog file and commits it with
  `gitops.commit_backlog(worktree, message, cfg, path, expected_text, expected_head=<lessons sha>)`. That function
  already allows exactly the backlog path and still refuses every other forbidden path, so `.agentflow/**` stays
  refused. The message is `Add checks for lessons L-0004, L-0005 from the retro.`, and `project.commit_trailer` is
  appended as usual. The git-state and `HEAD` checks run again after the second commit, and the push sends that
  commit's sha. A refused or failed backlog commit stops the retro as `blocked`, with nothing pushed, as a refused
  lessons commit does today.
- **C3. Events.** `lessons_committed` is unchanged. A new `checks_committed` event records `key`, `sha`, `path` and
  `items` (the ids). It is not `backlog_updated`, which belongs to module runs (`backlog_writes`, `state.backlog_sha`).
- **C4. "Nothing to learn"** is unchanged: it is decided by the lessons alone, and an item exists only with its
  lesson.
- **C5. No claim, no run.** The item is plain data in the PR. The retro takes no claim and starts nothing.

### D. The PR body

- **D1.** Each `Added` line gains `enforcement <value>`, and either `check <item id>` or, for prose, `prose because
  <why_prose>` (in a code span, like all model text).
- **D2.** A new section, `## Checks to build`, after `## Lessons`: one line per non-prose add, with its enforcement,
  its check text (in a code span), and either "written as `check-l-NNNN` in `<backlog path>` (status `backlog`)" or
  "not written: <reason>" (B5). It shows `(none)` when there is no such add.
- **D3.** `LAST_LINE` names the files the PR changes: the lessons file alone, as today, or the lessons file and the
  backlog file.

### E. The digest and the prompt

- **E1.** The digest's `## Lessons` table gains `ENFORCEMENT` and `CHECK` columns. `CHECK` is `<item id>
  (<status>)`, read from the backlog file at `project.fork_from` through git, or `<item id> (missing)`, or `-`.
- **E2.** `prompts/retro.md` and the bundled `skills/agentflow-retro/SKILL.md` say:
  - every add names its enforcement;
  - prefer `test`, `lint` or `validate` for a failure a check could catch (§4.5's three cases);
  - give `check` for those, and `why_prose` for prose;
  - propose expiring a lesson whose `CHECK` item is `done`.

  The JSON example gains the three fields. This rewords an engine prompt, so `agentflow/pack_fix.py` gains a
  `Retired` entry for the replaced text (CLAUDE.md "Changelog").

### F. Reading and validating

- **F1. `agentflow lessons`.** The table gains an `ENFORCEMENT` column (the value, with `→ <check>` when set), and
  `--json` (`views.lessons_view`) gains `enforcement` (absent reads as `prose`) and `check`. The dashboard's Lessons
  tab shows the same column.
- **F2. `validate`** (`Validator.lessons`) keeps reporting parse problems (A1, A2). It adds one warning: for a
  `backlog` pack, a lesson whose `check` names no item of the backlog file. It adds no warning for a missing
  `enforcement` (q6).
- **F3.** No new config key, so the four-part config-key invariant doesn't apply.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_lessons.py agentflow/tests/test_retro.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q   # the portability gate
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_explain_golden.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .                        # must print "All checks passed!"
bin/agentflow validate                         # must print "0 warnings"
bin/agentflow retro --dry-run                  # the digest shows the new columns; creates nothing
```

## Project structure

```
agentflow/lessons.py              ENFORCEMENTS, enforcement_of, the two keys in KEYS, Lesson, parse and render
agentflow/lessons.md              `- enforcement: prose` on each E- lesson (A5)
agentflow/retro.py                _ADD_FIELDS, check_proposals (B2–B5), Checked/Check, publish (C1–C3), pr_body (D), _lessons_table (E1)
agentflow/prompts/retro.md        the enforcement contract and the JSON example (E2)
agentflow/skills/agentflow-retro/SKILL.md   the same rule for the session (E2)
agentflow/pack_fix.py             a Retired entry for the reworded retro prompt text
agentflow/views.py                lessons_view and lessons_table (F1)
agentflow/dashboard_ui/*.js       the Lessons tab's column (F1)
agentflow/config.py               Validator.lessons: the dangling-check warning (F2)
agentflow/tests/test_lessons.py, test_retro.py, test_views*.py, test_config*.py   the cases under Testing strategy
docs/agentflow-playbook.md        §15 (the keys, the checks, the PR sections) and §16 (items a retro writes)
CLAUDE.md, ARCHITECTURES.md       the retro paragraph and the lessons module's keys
CHANGELOG.md, pyproject.toml, agentflow/pack.py   the version bump and the entry
```

## Code style

Follow `retro.py`'s existing check loop: one `label`, one `Dropped` line per refusal, then `continue`.

```python
enforcement = add.get("enforcement")
if enforcement not in ENFORCEMENTS:
    dropped.append(f"{label}: enforcement {_shown(enforcement)} is not one of {', '.join(ENFORCEMENTS)}")
    continue
if enforcement == "prose":
    why = _clean(add.get("why_prose") or "", REASON_MAX)
    if not why:
        dropped.append(f"{label}: a prose lesson must say why it cannot be a check (`why_prose`)")
        continue
```

## Testing strategy

- **`test_lessons.py`:**
  - each key parses and renders;
  - a file with neither key renders byte-for-byte as before;
  - an unknown enforcement, a bad `check` id, and a `check` on a prose lesson are each a problem;
  - `enforcement_of` returns `prose` for a missing key;
  - the round trip holds.
- **`test_retro.py`,** with `fake_agent.py` results:
  - each B2 rule drops with its line;
  - a prose add with `why_prose` is kept, and the PR shows the reason;
  - a `test` add in a `backlog` pack gives two commits, the second changing only the backlog file, with an item
    `check-l-NNNN` that has status `backlog` and lane `feature`, and the lesson carries `check`;
  - in a `backlog` pack whose `lanes` has no `feature`, the item has no `lane` key (OQ1);
  - each B5 case keeps the lesson, writes no item and lists the reason under "Checks to build", including a backlog
    file that is not UTF-8 or that `parse` reports an error in (OQ3);
  - a session that edits the backlog file is stopped (C1);
  - a refused backlog commit stops with nothing pushed;
  - the pushed sha is the second commit's;
  - the digest shows `ENFORCEMENT` and `CHECK` with the item's status.
- **Views and validate:**
  - the table and the JSON carry the new fields;
  - the dangling-check warning fires only for a `backlog` pack.
- `test_explain_golden.py` stays byte-identical: retro is not a lane.
- No test calls a model, `gh` or the network.

## Boundaries

- **Always:**
  - read the backlog and lessons files the retro builds on from git at the fork commit;
  - put every model string into the file through `lessons.render` / `backlog_file`, and into the PR body only inside
    code spans;
  - run ruff, the portability gate and `test_packaging.py`;
  - bump the version and add the changelog line as CLAUDE.md says.
- **Ask first:**
  - adding a config key (for example, to switch the item off, or to choose its lane or status);
  - letting the runner, rather than the model, decide that a lesson may not be prose (q5's option B);
  - filing the check as a GitHub issue.
- **Never:**
  - set the item to `ready`;
  - merge the PR;
  - let a retro commit any path other than the lessons file and the backlog file;
  - edit `.agentflow/**` in this change's run;
  - change `agentflow/tests/fixtures/explain/*.txt`;
  - add a third-party import.

## Risks

- **Older engines.** An engine without this change reads `enforcement:` and `check:` as unknown keys, so it leaves
  the entry out of prompts, and its retro stops on the malformed entry. This happens only after a retro on the new
  engine has written the keys and that PR is merged. The minor version bump and the changelog line say so.
- **Model text becomes a work order.** An item's title and notes carry retro-model text. If a human promotes the
  item to `ready`, a later run reads it as its task. Two gates stand in front of that: a human merges the PR, then a
  human promotes the item. The text is also cleaned and cut, as lesson text is. The `security-and-hardening` skill
  applies to the plan, because `pack_fix.py` is a security-overlay path.

## Success criteria

1. A lesson file with `enforcement` and `check` lines parses, renders and round-trips. A file with neither key is
   byte-identical after `render`.
2. A retro add without `enforcement`, or with an unknown one, a prose add without `why_prose`, and a non-prose add
   without `check` are each dropped with a `Dropped` line. The rest of the result is still applied.
3. In a `backlog` pack, a retro with one `test` add opens a PR of two runner commits: one changes only
   `.agentflow/lessons.md`, and adds the lesson with `enforcement: test` and `check: check-l-NNNN`; the other changes
   only the backlog file, and appends that item with status `backlog` and lane `feature`. The pushed sha is the
   second commit's.
4. In a pack with no `backlog` work source, the same retro makes one commit, the lesson has no `check` line, and the
   PR body's "Checks to build" lists the check as not written, with the reason.
5. The PR body shows each add's enforcement, a prose add's reason, and the "Checks to build" section. Its last line
   names every file the PR changes.
6. The digest's lessons table shows enforcement and the check item's status, and the prompt asks for expiring a
   lesson whose item is `done`.
7. `agentflow lessons` and `--json` show enforcement (`prose` for a missing key) and check. `validate` warns about a
   `check` with no item in a `backlog` pack, and prints `0 warnings` on this repository.
8. Every `E-` lesson has `enforcement: prose`. `test_explain_golden.py`, ruff and the portability gate pass.

## Out of scope (deferred)

- **The runner judging prose from run logs** (q5 B): for example, refusing a prose lesson whose sources include a
  CI fix round or a rejection. That needs a rule over event kinds that a model can't satisfy by naming.
- **Building the checks.** A retro writes the item. A later feature run, which a human starts, builds the test,
  lint rule or `validate` check.
- **Expiring a lesson automatically** when its item is `done`. The retro proposes the expiry, and a human merges it.
- **Backfilling the pack's `L-` lessons.** `.agentflow/**` is forbidden in a run (q6).
- **A pack-level, `validate`-based version of invariant-checks** for other repositories (invariant-checks, Out of
  scope). A retro may now propose one as a `validate` lesson, but this change doesn't build one.
- **Filing checks as tracker issues** (q3 C).

## Open Questions

None.

**Resolved (2026-12-11, spec grilling, each as recommended)**

- **OQ1 — A pack without a `feature` lane.** Option A: the runner writes `lane: feature` only when `feature` is one
  of the pack's lanes, and otherwise leaves `lane` out, so `dashboard.backlog.module_lane` decides. It never commits
  an item that `validate` would call an error (B4, Decided q7).
- **OQ2 — The engine lessons backfill.** Option A: all six `E-` lessons get `enforcement: prose`. The guard behind
  E-0006 is a separate engine floor, and the vocabulary stays `test|lint|validate|prose`, so `validate` keeps its
  exact meaning (A5).
- **OQ3 — A backlog file with errors on the fork commit.** Option A: the runner writes no item, lists the check under
  "Checks to build" with the reason and keeps the lesson without a `check` line. The retro does not stop `blocked`,
  because nothing is lost by skipping the write (B5).
