# Issue 258: move the step's prompt methods out of `lanes.py` into a `StepPrompts` mixin — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the 19 `Executor` methods that build a step's prompts and reports into a new mixin, `StepPrompts`, and make the citation rule three pure functions, with no behaviour change.

**Architecture:** `agentflow/prompt_lane.py` holds the mixin and `Executor` inherits it, so every caller and every patch on `Executor` works as before. The decisions of the citation rule go to `agentflow/precedent.py`; the git reads stay in the mixin. The rule comes first with its unit tests, then the move uses it.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, pytest via `uv`, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-issue-258.md` (§Design 1–5, §Boundaries, Decisions D1–D9). Read §Design before Task 1.

## Global Constraints

- Move methods, docstrings, comments and text word for word, apart from `_citations_due` and `_missing_citations`. No prompt text changes.
- `prompt_lane.py` never imports `lanes`, not even under `TYPE_CHECKING`. `lanes.py` keeps no alias of a moved constant, and no import only a test needs.
- The mixin's annotations get no value: a value would shadow the real attribute.
- Moving code that §Design 1 does not name, or changing what counts as a citation, needs a human: stop and ask.
- No new `# noqa`, `# type: ignore` or `# pragma: no cover`. `agentflow/tests/fixtures/explain/*.txt` and `agentflow/tests/fixtures/invariants/baseline.json` stay byte-identical.
- `precedent.py` reads no file, git or clock.
- Of the existing tests, only the import at `test_refine.py:283` changes.
- Never run the full suite locally. Never commit: the runner does.
- Line numbers are those of `b3f0ec81`. Read the current ones before editing.

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/prompt_lane.py` (new) | Builds the text of each of a step's turns and of its stops' reports, and reads git for the citation check | `StepPrompts` (19 methods), `RESULT_REMINDER` | `lanes.py`; `test_refine.py` reads `RESULT_REMINDER` |
| `agentflow/precedent.py` | The pure precedent rules, now with the citation rule | adds `citations_owed`, `citations_due`, `citations_missing` | as today, plus `prompt_lane.py` |
| `agentflow/lanes.py` | `Executor` and the step lifecycle | unchanged; `Executor` gains the base `StepPrompts` | as today |

No other engine module changes, apart from the version in `pack.py`.

## Review Focus

Ways a slip would reach a person, most likely first, each with what catches it.

1. A moved prompt that differs by a word: Task 2 Step 6 compares each method's source with the old file.
2. An event of an old or damaged log with a missing or wrongly typed field, which must be skipped and never stop a step: `test_citations_owed_skips_events_with_unusable_fields` and `test_citations_due_skips_events_without_a_usable_cite` (Task 1).
3. A precedent applied before a later stop on the same step, whose citation is still owed: `test_citations_owed_counts_events_before_a_later_stop` (Task 1).
4. A git call in a run that applied no precedent: `test_no_applied_precedent_means_no_citation_work` (exists, Task 2 Step 7).
5. An import cycle that shows only when one module loads first: Task 2 Step 5 loads each on its own.

---

### Task 1: The citation rule as pure functions in `precedent.py`

**Depends on:** none

**Files:**
- Modify: `agentflow/precedent.py` (after `cite_needle`, `:432`)
- Test: `agentflow/tests/test_precedent.py` (after `test_cite_source_tag_and_needle`, `:371`)

**Interfaces:**
- Consumes: `applied_events(events, key)`, `cite_tag(cite)`, `cite_needle(cite)`, all in `precedent.py`.
- Produces:
  - `citations_owed(events: list[dict], key: str, phase: str, recording: bool) -> list[dict]`
  - `citations_due(owed: list[dict], before: str) -> list[str]`
  - `citations_missing(needles: list[str], diff: str) -> list[str]`

- [x] **Step 1: Write the failing tests**

```python
STEP = "build/task-1.a/implement"
DOC_CITE = "previously decided at docs/x.md:212"
RUN_CITE = "run 20261101-0101-feature-a, answered 2026-11-01"


def applied(key=STEP, question="q1", cite=DOC_CITE):
    return {"type": "precedent_applied", "key": key, "question": question, "cite": cite}


def test_citations_owed_record_step_owes_only_its_own_question():
    q1, q10 = applied(), applied(question="q10")
    events = [q1, q10]
    assert precedent.citations_owed(events, f"{STEP}/record-q1", "build", recording=True) == [q1]
    assert precedent.citations_owed(events, f"{STEP}/record-q1-2", "build", recording=True) == [q1]
    assert precedent.citations_owed(events, f"{STEP}/record-q10", "build", recording=True) == [q10]
    assert precedent.citations_owed(events, f"{STEP}/record-q1-x", "build", recording=True) == []


def test_citations_owed_escapes_the_key():
    other = "build/task-1xa/implement"  # what an unescaped `.` would match
    for suffix in ("record-q1", "record-q1-2"):
        assert precedent.citations_owed([applied()], f"{other}/{suffix}", "build", recording=True) == []


def test_citations_owed_other_step_owes_its_phase():
    mine, longer, define = applied(), applied(key="build2/x"), applied(key="define/x")
    assert precedent.citations_owed([mine, longer, define], "build/other", "build", recording=False) == [mine]


def test_citations_owed_skips_events_with_unusable_fields():
    events = [applied(key=None), applied(key=7), {"type": "precedent_applied"}]
    assert precedent.citations_owed(events, "build/x", "build", recording=False) == []
    events += [applied(question=None), applied(question=1)]
    assert precedent.citations_owed(events, f"{STEP}/record-1", "build", recording=True) == []


def test_citations_owed_counts_events_before_a_later_stop():
    first = applied()
    events = [first, {"type": "hitl_raised", "key": STEP}]
    assert precedent.citations_owed(events, f"{STEP}/record-q1", "build", recording=True) == [first]
    assert precedent.citations_owed(events, "build/other", "build", recording=False) == [first]


def test_citations_owed_is_empty_without_an_applied_precedent():
    events = [{"type": "hitl_answered", "key": STEP, "question": "q1", "cite": DOC_CITE}]
    assert precedent.citations_owed([], f"{STEP}/record-q1", "build", recording=True) == []
    assert precedent.citations_owed(events, f"{STEP}/record-q1", "build", recording=True) == []
    assert precedent.citations_owed(events, "build/other", "build", recording=False) == []


def test_citations_due_gives_each_needle_once_in_event_order():
    owed = [applied(cite=RUN_CITE), applied(), applied(question="q2")]
    assert precedent.citations_due(owed, "") == ["20261101-0101-feature-a", "docs/x.md:212"]


def test_citations_due_leaves_out_what_the_spec_already_cites():
    before = "Cache per process. (precedent: docs/x.md:212)\n"
    assert precedent.citations_due([applied(), applied(cite=RUN_CITE)], before) == ["20261101-0101-feature-a"]
    assert precedent.citations_due([applied()], "See docs/x.md:212.\n") == ["docs/x.md:212"]  # named, not cited


def test_citations_due_skips_events_without_a_usable_cite():
    owed = [applied(cite=None), applied(cite=""), applied(cite=3), {"type": "precedent_applied"}]
    assert precedent.citations_due(owed, "") == []


def test_citations_missing_reads_only_the_added_lines():
    needle = "docs/x.md:212"
    assert precedent.citations_missing([needle], f"@@ -1 +1 @@\n+Cache. (precedent: {needle})\n") == []
    for line in (f"-Cache. (precedent: {needle})", f" Cache. (precedent: {needle})", f"+++ b/{needle}"):
        assert precedent.citations_missing([needle], f"{line}\n+Something else.\n") == [needle]


def test_citations_missing_with_an_empty_diff_is_every_needle():
    assert precedent.citations_missing(["a.md:1", "b.md:2"], "") == ["a.md:1", "b.md:2"]
```

If `applied`, `STEP`, `DOC_CITE` or `RUN_CITE` already names something in the file, pick another name; do not redefine one.

- [x] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_precedent.py --import-mode=prepend -q`
Expected: the 11 new tests FAIL with `AttributeError: module 'agentflow.precedent' has no attribute 'citations_...'`; the rest pass.

- [x] **Step 3: Implement the three functions**

Use the signatures and docstrings of spec §Design 2. The conditions are today's, taken from `lanes.py:1590-1597` (owed, with `applied_events(events, "")`), `:1601-1609` (due) and `:1621-1622` (missing). Leave `lanes.py` alone in this task. `precedent.py` already imports `re`.

- [x] **Step 4: Run the tests and lint**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_precedent.py --import-mode=prepend -q`
Expected: all pass.

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

- [x] **Step 5: Leave the commit to the runner**

---

### Task 2: Move the methods into `StepPrompts`

**Depends on:** Task 1

One task, because no alias is kept: the module, `Executor` and the test import change together or nothing loads.

**Files:**
- Create: `agentflow/prompt_lane.py`
- Modify: `agentflow/lanes.py`: imports `:21-74`, constants `:84-87` and `:138-139`, the base list `:148-149`, methods `:1276-1306` and `:1500-1676`
- Test: `agentflow/tests/test_refine.py:283`

**Interfaces:**
- Consumes: Task 1's three functions.
- Produces: `agentflow.prompt_lane.StepPrompts` and `agentflow.prompt_lane.RESULT_REMINDER`.

- [x] **Step 1: Point the existing test at the new module**

`test_refine.py:283` becomes `from agentflow.prompt_lane import RESULT_REMINDER`.

Run: `uv run --no-project --with pyyaml --with pytest pytest "agentflow/tests/test_refine.py::test_refine_resume_sends_only_the_note" --import-mode=prepend -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'agentflow.prompt_lane'`.

- [x] **Step 2: Create `agentflow/prompt_lane.py`**

- A short module docstring, as spec §Design 1 describes it.
- The constants `RESULT_REMINDER`, `RESOLVER_FINDINGS_SHOWN`, `RESOLVER_FINDING_MAX`, `DENIED_TEXT_MAX`, `READ_ONLY_DENIED`, word for word.
- `class StepPrompts` with a one-line docstring, then the annotations of the §Design 1 table, laid out as in `sync_lane.py:84-96`: `cfg`, `run`, `ctx`, `dry_run`, `worktree`, `_decide_brief`, `_decide_read_only`, `_set_read_only_note`, `_self_contained`, `context_for`, `set_features`.
- The 19 methods in today's order: `_rec` to `_prompt`, then `_result_partial` to `_fix_prompt`.

Imports at the top of the file:

| Needed at run time | From |
|---|---|
| `dataclasses`, `subprocess` | stdlib |
| `graph_lane`, `overlays`, `precedent`, `prompt_build`, `step_state` | `agentflow` |
| `AUTO_BY`, `PRECEDENT_BY` | `agentflow.autonomy` |
| `fmt` | `agentflow.conditions` |
| `failure_report`, `resume_report` | `agentflow.gates` |
| `HARDENED`, `changed_paths` | `agentflow.guards` |
| `DENIED_SHOWN` | `agentflow.step_state` |

`Callable`, `Path`, `Config`, `Run`, `Ctx`, `Pack` (`agentflow.context_pack`), `GateResult` and `StepRun` are used only in annotations; with `from __future__ import annotations` they may sit under `TYPE_CHECKING`.

- [x] **Step 3: Rewrite the two citation methods**

`_citations_due` has the body given in spec §Design 2. Keep that order: the events first, then `changed_paths`, then `git show`. Both methods keep today's docstrings. `_missing_citations` keeps its body, except that it reads `self.ctx.values.get("spec")` with no `# type: ignore` and its last two lines become `return precedent.citations_missing(needles, diff)`. With no needles it returns `[]` before the `git diff`; when the diff is `None` it returns `[]`.

Security check (untrusted repository content): `_spec_git` moves unchanged, so git still gets an argument list with `HARDENED`, no shell and a 60 s timeout, and the diff still has `--no-ext-diff`, `--no-textconv` and `--` before the path.

- [x] **Step 4: Clean up `lanes.py`**

- Delete the 19 methods, the five constants and the comment `# -- prompt pieces`. Keep `READ_ONLY_REVERT`, `BRIEF_FLAGS`, `BRIEF_LEAD`, `BRIEF_CARRIED` and every method spec §Design 3 lists as staying, `_uncommitted_forbidden` (`:1678`) included.
- Add `from agentflow.prompt_lane import StepPrompts`, and `StepPrompts` as the last base of `Executor`.
- Remove the seven imports left unused: `AUTO_BY`, `PRECEDENT_BY`, `DENIED_SHOWN`, `failure_report`, `resume_report`, `graph_lane`, `precedent`. `GraphLane`, `PrecedentLane` and `PRECEDENT_STOPPED` stay. The `# type: ignore[attr-defined]` in `_ci_scope` stays.

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

- [x] **Step 5: Load each module on its own**

Four separate commands; each prints nothing and exits 0:

```bash
uv run --no-project --with pyyaml python -c "import agentflow.prompt_lane"
uv run --no-project --with pyyaml python -c "import agentflow.lanes"
uv run --no-project --with pyyaml python -c "import agentflow.graph_lane"
uv run --no-project --with pyyaml python -c "import agentflow.autonomy"
```

- [x] **Step 6: Compare the moved methods with the old file**

```bash
uv run --no-project --with pyyaml python -c "
import ast, subprocess
def methods(src, cls):
    body = next(n for n in ast.parse(src).body if isinstance(n, ast.ClassDef) and n.name == cls).body
    return {n.name: ast.get_source_segment(src, n) for n in body if isinstance(n, ast.FunctionDef)}
old = methods(subprocess.run(['git', 'show', 'b3f0ec81:agentflow/lanes.py'], capture_output=True, text=True, check=True).stdout, 'Executor')
new = methods(open('agentflow/prompt_lane.py', encoding='utf-8').read(), 'StepPrompts')
left = methods(open('agentflow/lanes.py', encoding='utf-8').read(), 'Executor')
print(len(new), sorted(k for k in new if new[k] != old.get(k)), sorted(set(new) & set(left)), sorted(set(old) - set(new) - set(left)))
"
```

Expected: `19 ['_citations_due', '_missing_citations'] [] []` (19 methods, two changed, none defined twice, none lost). Then read the diff to check the five constants word for word.

- [x] **Step 7: Run the affected tests**

They do not depend on each other, so they can run at the same time. Expected: all pass.

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_precedent.py agentflow/tests/test_refine.py agentflow/tests/test_headless.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_precedent_lane.py agentflow/tests/test_autonomy.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agent_step.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_lane.py agentflow/tests/test_cross_review_lane.py agentflow/tests/test_proof_lane.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
```

- [x] **Step 8: Leave the commit to the runner**

---

### Task 3: Docs, changelog and version bump

**Depends on:** Task 2

**Files:**
- Modify: `docs/large-files.md`, `ARCHITECTURES.md` (`:175`, `:282`, `:411`), `CHANGELOG.md`, `pyproject.toml:7`, `agentflow/pack.py:27`
- Test: `agentflow/tests/test_packaging.py` (exists, unchanged)

**Interfaces:**
- Consumes: the final `lanes.py` of Task 2.
- Produces: nothing a later task uses.

- [x] **Step 1: Recount `lanes.py` in `docs/large-files.md`**

Run: `wc -l agentflow/lanes.py agentflow/prompt_lane.py agentflow/precedent.py`
Expected: `lanes.py` below 1733 (about 1,520), the other two under 1,000.

Put the real count `<N>` in the `lanes.py` row, move the row to its place (largest first; at about 1,520 that is between `state.py` 1571 and `retro.py` 1424) and renumber the `#` column. After the header's sentence on issue 257, add: "`lanes.py` recounted again on 2026-12-22, after issue 258 moved the step's prompt methods into `prompt_lane.py` (`<N>` lines)." Use the day of the build as the date.

- [x] **Step 2: Update `ARCHITECTURES.md` §5**

- Directly after the `prompt_build.py` row, add: `| | `prompt_lane.py` | `StepPrompts`, the `Executor` mixin that builds the text of each turn (first, continue, refine, reminder, fix) and of a stop's report, and checks that the spec cites the precedents the runner applied (the rule is in `precedent.py`). |`
- In the `precedent.py` / `precedent_lane.py` row, add "the citation rule" to the list of pure rules, after "the event rules `held`/`reusable`/`agreements`".
- In the diagram's "Executor mixins" box, add ` · prompt_lane` after `pin_lane`.

- [x] **Step 3: Bump the version**

Read `main`'s current version with `git show origin/main:agentflow/pack.py`. The new version is `3.101`, or the next minor past `main` if it moved on. Set it in `pyproject.toml` and in `ENGINE_VERSION`; change nothing else in `pack.py` and leave the pack's `version:` key alone.

In `CHANGELOG.md`, rename `## [Unreleased]` to `## [3.101] - <build date, YYYY-MM-DD>`, add a fresh, empty `## [Unreleased]` above it, and give the new version:

```markdown
### Changed

- `lanes.py`'s step prompt methods moved into the `StepPrompts` mixin (`prompt_lane.py`), and the precedent citation rule into `precedent.py` (no behaviour change).
```

- [x] **Step 4: Verify**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_packaging.py --import-mode=prepend -q`
Expected: all pass.

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

Run: `git diff --stat b3f0ec81 -- agentflow/tests/fixtures docs/feature-map.md`
Expected: no output.

Run: `git diff b3f0ec81 -- agentflow/pack.py`
Expected: only the `ENGINE_VERSION` line. `pack.py` is on the security overlay's list, so the review checks this too.

- [x] **Step 5: Leave the commit to the runner**
