# Issue 352: Tell the Second Branch Review Which Verify Evidence Is Old - Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** After a review fix, the next review's prompt says that verify's evidence predates the fix and marks each criterion that ran, with the sha the PR shows.

**Architecture:** `verification.render_prompt` gains an optional `stale` sha and renders one fixed runner line plus the PR's mark. `prompt_build.build_prompt` passes it `verification.stale_sha` of the run's events, only when the template has `{verification}`. The playbook gets one note and two corrections.

**Tech Stack:** Python 3.12 stdlib, pytest, Markdown.

**Spec:** `docs/specs/agentflow-issue-352.md`. §Design 1–4 and D1–D9 are the source of truth.

## Global Constraints

- The sha comes only from `verification.stale_sha`. The mark ` (before review fix <sha>)` is built in one helper, used by `render_pr` and `render_prompt`.
- With no review fix after verify, the `{verification}` text is the same as today. The output of `render_pr` never changes.
- The fixed line's wording is approved text: copy it exactly (Task 1, Step 3). It holds no model text.
- Never edit a prompt file (`agentflow/prompts/*.md`), `agentflow/conformance.py`, `agentflow/tests/test_agent_step.py`, `agentflow/tests/fixtures/explain/*.txt`, `CHANGELOG.md`, the version or `.agentflow/**`.
- Never change the phase order, steps, obligations or config keys, and never make verify or its commands run again after a review fix.
- No config key changes, so there is no Settings page work. No engine prompt changes, so `pack_fix.py` needs no `Retired` entry. No security-overlay path is touched. `docs/feature-map.md` stays as it is.
- Add no `# noqa`, `# type: ignore` or `# pragma: no cover`.
- Line numbers are from `9bf182ac`. Find each place again by its text before editing.
- In a run, never commit: the runner does. Use one command per Bash call, without pipes. Never run the full suite locally.

## File Structure

| File | Responsibility in this change | Interface and importers |
|---|---|---|
| `agentflow/verification.py` | Renders verify's account. Gains the fixed line and the shared mark helper | `render_prompt(found, story, stale=None)`, called only by `prompt_build.py`; `render_pr` unchanged, called by `feature_lane.py` |
| `agentflow/prompt_build.py` | Passes the sha of the last review fix to `render_prompt` | `build_prompt` unchanged |
| `agentflow/tests/test_verification.py` | Tests of the pure rendering. Existing tests stay unedited | none |
| `agentflow/tests/test_verification_prompt.py` (new) | Tests through `build_prompt` with a run's real events | none |
| `changelog.d/issue-352.md` (new) | The changelog bullet | none |
| `docs/agentflow-playbook.md` | Why verify runs before review, and the real staleness rule | none |

## Review Focus

Each is pinned by a named test in Task 1.

- A story with only gates and gaps, after a review fix: the line shows and nothing is marked (`test_render_prompt_stale_story_without_criteria`).
- Verify's text copies the runner's line: it stays inside a `- ` item, so only the first line is the runner's (`test_model_text_cannot_pass_for_the_runner_line`).
- A `review/fix_findings` commit event without a sha: ignored, never `review fix None` (`test_a_fix_event_without_a_sha_marks_nothing`).
- A template without `{verification}`: the prompt builds without asking for the sha (`test_a_template_without_the_slot_does_not_ask_for_the_sha`).
- The PR and the prompt built from the same run name the same sha (`test_the_prompt_and_the_pr_show_the_same_mark`).

---

### Task 1: Mark old evidence in the review prompt

**Depends on:** none
**Parallel group:** A

**Files:**
- Create: `agentflow/tests/test_verification_prompt.py`, `changelog.d/issue-352.md`
- Modify: `agentflow/verification.py` (constants at `:22-32`, `render_prompt` at `:201`, `render_pr` at `:257`), `agentflow/prompt_build.py:323-325`
- Test: `agentflow/tests/test_verification.py`, `agentflow/tests/test_verification_prompt.py`

**Interfaces:**
- Consumes (unchanged): `stale_sha(events: list[dict]) -> str | None`; `read_story(run, gate_names=None) -> tuple[bool, Story | None]`; `_lines(story, with_gates, suffix, show=str, marks=None) -> list[str]`, which already adds `suffix` only to criteria that ran; `ctx.run.events.read() -> list[dict]`.
- Produces: `verification.STALE_NOTE: str`, with one `{sha}` slot; `verification._stale_suffix(stale: str | None) -> str`; `verification.render_prompt(found: bool, story: Story | None, stale: str | None = None) -> str`.

**Failure modes, each with its test:**
- Old evidence shown as current: `test_one_review_fix_marks_the_prompt`, `test_two_review_fixes_name_the_last`.
- Current evidence shown as old: `test_verify_finished_again_clears_the_marks`, `test_no_later_fix_leaves_the_text_as_it_was`.
- Verify's result missing or malformed: `test_render_prompt_stale_without_a_story`, `test_a_fix_with_no_verify_result_is_empty`, `test_a_fix_with_a_malformed_story_says_no_evidence`.
- A malformed event, or hostile verify text: the Review Focus tests.

- [ ] **Step 1: Write the failing rendering tests**

Add to `agentflow/tests/test_verification.py`, after `test_render_prompt_lists_gates_criteria_and_gaps`. Edit no existing test.

```python
STALE_LINE = (
    "Note from the runner, not from verify: this account predates review fix abcdef123456. Judge whether the review "
    "fixes made since verify affect evidence that was not run again. Old evidence is not a finding by itself: flag a "
    "criterion as out of date only when a fix's changes could make its evidence wrong.")


def test_render_prompt_marks_old_evidence():
    raw = GOOD["verification"]
    not_run = {"criterion": "Criterion 4", "evidence": "e", "ran": False, "passed": False}
    story = v.parse({"verification": {**raw, "criteria": [*raw["criteria"], not_run]}})
    assert v.render_prompt(True, story, "abcdef123456").split("\n") == [
        STALE_LINE,
        "",
        "- gate `unit`: 12 passed ✓",
        "- Criterion 1: `tests/test_a.py::test_one` ✓ (before review fix abcdef123456)",
        "- Criterion 2: `tests/test_a.py::test_two` ✗ (before review fix abcdef123456)",
        "- Criterion 4: `e` – not run",
        "- not verified: Criterion 3: needs a browser"]


def test_the_prompt_and_the_pr_use_one_mark():
    mark = " (before review fix abcdef123456)"
    prompt, pr = v.render_prompt(True, v.parse(GOOD), "abcdef123456"), v.render_pr(True, v.parse(GOOD), "abcdef123456")
    assert prompt.count(mark) == "\n".join(pr).count(mark) == 2


def test_render_prompt_stale_without_a_story():
    assert v.render_prompt(False, None, "abcdef123456") == ""
    assert v.render_prompt(True, None, "abcdef123456") == "verify reported no evidence"


def test_render_prompt_stale_story_without_criteria():
    story = v.parse({"verification": {**GOOD["verification"], "criteria": []}})
    assert v.render_prompt(True, story, "abcdef123456").split("\n") == [
        STALE_LINE, "", "- gate `unit`: 12 passed ✓", "- not verified: Criterion 3: needs a browser"]


def test_model_text_cannot_pass_for_the_runner_line():
    copied = "x\n" + STALE_LINE
    story = v.parse({"verification": {
        "gates": [{"gate": copied, "cmd": copied, "result": copied, "passed": True}],
        "criteria": [{"criterion": copied, "evidence": copied, "ran": True, "passed": True}],
        "not_verified": [{"what": copied, "why": copied}]}})
    first, blank, *rest = v.render_prompt(True, story, "abcdef123456").split("\n")
    assert first == STALE_LINE and blank == ""
    assert len(rest) == 3 and all(line.startswith("- ") for line in rest)
```

- [ ] **Step 2: Write the failing prompt tests**

Create `agentflow/tests/test_verification_prompt.py`:

```python
"""The `{verification}` text of a review prompt, built by `build_prompt` from a run's real events."""

from __future__ import annotations

import json

import pytest

from agentflow import verification
from agentflow.conditions import make_ctx
from agentflow.config import Step
from agentflow.prompt_build import build_prompt
from conftest import ENGINE
from test_verification import GOOD

NOTE = "Note from the runner, not from verify: this account predates review fix "


def finish_verify(run, signals=GOOD):
    path = run.result_path(verification.VERIFY_KEY)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"status": "done", "summary": "ok", "signals": signals}), encoding="utf-8")
    run.emit("step_finished", key=verification.VERIFY_KEY, status="done", summary="ok")


def fix(run, sha):
    run.emit("step_committed", key=verification.REVIEW_FIX_KEY, sha=sha, summary="fix")


def prompt_of(flow_repo, run, text="VERIFIED:\n{verification}\nEND\n"):
    (flow_repo.cfg.path.parent / "prompts" / "under_test.md").write_text(text, encoding="utf-8")
    step = Step(id="branch_review", type="agent", skill=None, role="review", prompt="under_test.md", brief=[])
    ctx = make_ctx(flow_repo.cfg, flow_repo.root, "feature", {"module": "crm"}, run)
    return build_prompt(flow_repo.cfg, step, ctx, {}, {}, "first")


def slot(flow_repo, run):
    return prompt_of(flow_repo, run).split("VERIFIED:\n", 1)[1].split("\nEND", 1)[0]


def test_one_review_fix_marks_the_prompt(flow_repo):
    run = flow_repo.new_run()
    finish_verify(run)
    fix(run, "a" * 40)
    text = slot(flow_repo, run)
    assert verification.stale_sha(run.events.read()) == "a" * 12
    assert text.startswith(f"{NOTE}{'a' * 12}. ")
    assert text.count(f" (before review fix {'a' * 12})") == 2 and "a" * 13 not in text


def test_the_prompt_and_the_pr_show_the_same_mark(flow_repo):
    run = flow_repo.new_run()
    finish_verify(run)
    fix(run, "a" * 40)
    found, story = verification.read_story(run)
    pr = "\n".join(verification.render_pr(found, story, verification.stale_sha(run.events.read())))
    mark = f" (before review fix {'a' * 12})"
    assert slot(flow_repo, run).count(mark) == pr.count(mark) == 2


def test_two_review_fixes_name_the_last(flow_repo):
    run = flow_repo.new_run()
    finish_verify(run)
    fix(run, "a" * 40)
    fix(run, "b" * 40)
    text = slot(flow_repo, run)
    assert text.startswith(f"{NOTE}{'b' * 12}. ") and text.count(f"(before review fix {'b' * 12})") == 2
    assert "a" * 12 not in text


def test_verify_finished_again_clears_the_marks(flow_repo):
    run = flow_repo.new_run()
    finish_verify(run)
    fix(run, "a" * 40)
    assert NOTE in slot(flow_repo, run)
    finish_verify(run)
    assert slot(flow_repo, run) == verification.render_prompt(True, verification.parse(GOOD))


@pytest.mark.parametrize("fix_first", [False, True])
def test_no_later_fix_leaves_the_text_as_it_was(flow_repo, fix_first):
    run = flow_repo.new_run()
    if fix_first:
        fix(run, "a" * 40)
    finish_verify(run)
    assert slot(flow_repo, run) == verification.render_prompt(True, verification.parse(GOOD))


def test_a_fix_with_no_verify_result_is_empty(flow_repo):
    run = flow_repo.new_run()
    fix(run, "a" * 40)
    assert slot(flow_repo, run) == ""
    run.emit("step_finished", key=verification.VERIFY_KEY, status="done", summary="ok")  # finished, but left no file
    fix(run, "b" * 40)
    assert slot(flow_repo, run) == ""


@pytest.mark.parametrize("signals", [{}, {"verification": "x"}])
def test_a_fix_with_a_malformed_story_says_no_evidence(flow_repo, signals):
    run = flow_repo.new_run()
    finish_verify(run, signals)
    fix(run, "a" * 40)
    assert slot(flow_repo, run) == "verify reported no evidence"


def test_a_fix_event_without_a_sha_marks_nothing(flow_repo):
    run = flow_repo.new_run()
    finish_verify(run)
    fix(run, None)
    assert slot(flow_repo, run) == verification.render_prompt(True, verification.parse(GOOD))


def test_a_template_without_the_slot_does_not_ask_for_the_sha(flow_repo, monkeypatch):
    def refuse(events):
        raise AssertionError("stale_sha was called")

    run = flow_repo.new_run()
    finish_verify(run)
    fix(run, "a" * 40)
    monkeypatch.setattr(verification, "stale_sha", refuse)
    assert "Goal: x." in prompt_of(flow_repo, run, "Goal: x.\n")


@pytest.mark.parametrize("name", ["branch_review.md", "vuln_review.md"])
def test_the_engine_review_prompts_show_the_line_and_the_marks(flow_repo, name):
    run = flow_repo.new_run()
    finish_verify(run)
    fix(run, "a" * 40)
    prompt = prompt_of(flow_repo, run, (ENGINE / "prompts" / name).read_text(encoding="utf-8"))
    assert prompt.count(f"{NOTE}{'a' * 12}. ") == 1
    assert prompt.count(f" (before review fix {'a' * 12})") == 2
```

- [ ] **Step 3: Run both files and see the new tests fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_verification.py agentflow/tests/test_verification_prompt.py --import-mode=prepend -q`

Expected: the five new tests in `test_verification.py` fail with a `TypeError` about the third argument. In `test_verification_prompt.py` the tests that expect the line or the marks fail. The "unchanged", "empty", "no evidence", "without a sha" and "without the slot" tests already pass: they pin today's behaviour. If another test fails, fix its setup before going on.

- [ ] **Step 4: Implement the rendering in `agentflow/verification.py`**

- Add the constant `STALE_NOTE`, one line of text with no newline (the source may split the literal). The exact text:

  ```text
  Note from the runner, not from verify: this account predates review fix {sha}. Judge whether the review fixes made since verify affect evidence that was not run again. Old evidence is not a finding by itself: flag a criterion as out of date only when a fix's changes could make its evidence wrong.
  ```

- Add `_stale_suffix(stale: str | None) -> str`: ` (before review fix <stale>)`, or an empty string when `stale` is empty or `None`. `render_pr` uses it in place of its inline f-string.
- Change to `render_prompt(found: bool, story: Story | None, stale: str | None = None) -> str`. The checks for `found` and `story` come first and return what they return today. With a story and a sha, return the filled `STALE_NOTE`, an empty line, then `_lines(story, True, _stale_suffix(stale))`. Fill only `STALE_NOTE`, never text that already holds verify's lines.
- Say in the docstring what `stale` is and that no usable story means no line (D3).

- [ ] **Step 5: Pass the sha in `agentflow/prompt_build.py`**

Where `values["verification"]` is set, pass `verification.stale_sha(ctx.run.events.read())` as the third argument. Keep the existing condition (`ctx.run is not None and "{verification}" in body`) around the whole call, so the events are read for this only when the template has the slot. Update the comment above it: the result file and the events are read only then.

- [ ] **Step 6: Run the tests and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_verification.py agentflow/tests/test_verification_prompt.py --import-mode=prepend -q`
Expected: all pass.

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agent_step.py -k verification --import-mode=prepend -q`
Expected: all pass, with the file unedited.

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_lane.py -k pr_body --import-mode=prepend -q`
Expected: all pass. The PR body did not change.

- [ ] **Step 7: Add `changelog.d/issue-352.md`**

```markdown
### Changed

- After a review fix, the next branch review is told which of verify's evidence predates the fix: its prompt names the
  fix's commit and marks each criterion that ran, as the pull request already does.
```

- [ ] **Step 8: Run the gates**

Run each on its own:

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
uv run --no-project --python 3.12 python .github/scripts/policy_checks.py --base origin/main --worktree
uv run --no-project --python 3.12 python .github/scripts/policy_checks.py --base origin/main --worktree --changelog
uvx ruff@0.17.4 check .
```

The policy script needs Python 3.12 (`tomllib`), and a plain `python3` may be older, so these run it through `uv`.

Expected: the tests pass, both policy checks exit 0, and ruff prints `All checks passed!`.

- [ ] **Step 9: Commit** (in a run, the runner does this)

Message: `Tell the next branch review which verify evidence predates the review fix`

---

### Task 2: Correct the playbook

**Depends on:** none
**Parallel group:** A

**Files:**
- Modify: `docs/agentflow-playbook.md` (§1 after the bullet list, before "You stay in charge of three things" at `:22`; §8 at `:573`; §14 at `:1091`)

**Interfaces:**
- Consumes: the mark's text `(before review fix <sha>)`, from the spec. The rule being described is `_staling` and `_stale_by` in `agentflow/conformance.py:110-130`: read it, do not change it.
- Produces: nothing another task uses.

**Failure modes:** none apply. The task changes no code.

- [ ] **Step 1: Add the note to §1**

Insert as its own paragraph between the last bullet ("All state is an event log …") and "You stay in charge of three things":

```markdown
**Why `verify` comes before `review`.** `verify` runs the code and repairs it, then `review` judges the repaired code. The other way round, verify's repairs would ship without a review. After a review fix, the affected gates and `branch_review` run again, but verify's own commands do not: the next review and the PR mark that evidence `(before review fix <sha>)`. Changes made in `ship` (merge conflict resolutions and CI fixes) are tested, but normally not reviewed again.
```

- [ ] **Step 2: Correct the `proven` rule in §8**

In the paragraph that starts "**`proven` and `policy.enforce`.**", replace

`and no code change since (the same staleness rule as `step:verify`); no event is `missing``

with

`and no later code change that makes the check stale, by the same rule as `step:verify` (section 14): a review fix whose step ran every gate of `gate_sets.verify` does not; no event is `missing``

Leave the rest of the paragraph as it is.

- [ ] **Step 3: Correct the `proof:verify` row in §14**

Replace

`and no code change (other than verify's own commit) came after it.`

with

`and no code change that makes it stale came after it, with the same exceptions as `step:<id>`.`

Leave the rest of the row, and the `step:<id>` row, as they are.

- [ ] **Step 4: Check the text**

Search `docs/agentflow-playbook.md` with Grep:

- `other than verify's own commit` and `no code change since`: no match.
- `before review fix <sha>`: one match, in §1.
- `makes the check stale`: one match, in §8.
- `that makes it stale came after it`: one match, in the `proof:verify` row.

- [ ] **Step 5: Run the tests that read the playbook, and lint**

Run each on its own:

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_docs.py agentflow/tests/test_gitlab_docs.py agentflow/tests/test_feature_map.py agentflow/tests/test_invariants.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
```

Expected: the tests pass and ruff prints `All checks passed!`.

- [ ] **Step 6: Commit** (in a run, the runner does this)

Message: `Explain in the playbook why verify precedes review and when its proof goes stale`

---

## Spec coverage

| Success criterion | Where |
|---|---|
| 1, 4 | Task 1: `test_one_review_fix_marks_the_prompt`, `test_the_prompt_and_the_pr_show_the_same_mark`, `test_two_review_fixes_name_the_last` |
| 2, 3 | Task 1: `test_no_later_fix_leaves_the_text_as_it_was`, `test_verify_finished_again_clears_the_marks`, and the existing two-argument tests |
| 5 | Task 1: `test_render_prompt_stale_without_a_story`, `test_a_fix_with_no_verify_result_is_empty`, `test_a_fix_with_a_malformed_story_says_no_evidence` |
| 6 | Task 1: `test_the_engine_review_prompts_show_the_line_and_the_marks` |
| 7 | Task 1: `test_render_prompt_marks_old_evidence` pins the exact line |
| 8, 10 | Task 1, Steps 1, 2, 7 and 8 |
| 9 | Task 2 |
| 11 | Global Constraints: no task touches the goldens, and CI's full suite compares them |
