# Spec: tell the second branch review which verify evidence predates the review fix — V1

Status: proposed

**Depends on:** none

Module `issue-352`, from GitHub issue #352. It adds to the approved `docs/specs/agentflow-verify-review-proposal.md` and
changes none of its decisions. The answers to the five idea questions (q1–q5) are settled and recorded as D1–D5; D6–D9
are derived from the issue and the code. Line numbers are from `9bf182ac`.

In short:

- After a review fix, `branch_review` runs again but `verify` does not. The reviewer's prompt shows verify's old evidence
  as if it were current. Only the PR marks it `(before review fix <sha>)`.
- After this change the prompt says so too: one fixed line above verify's account, and the PR's mark on each criterion
  that ran.
- The playbook explains why `verify` runs before `review`, and states correctly when a review fix makes verify's proof
  stale.

## Objective

**Who benefits:** the review session that judges a review fix, which can then ask whether the fix broke evidence nobody
ran again; and developers who ask why `verify` comes first.

**Why it matters:** in 169 recorded runs that reached both phases, review led to a fix commit in 61. `branch_review` ran
again in all 61 and `verify` in none. In about 18 of them, verify's evidence included a command that no gate, lint or
test run repeats (figures from the issue).

**What "done" means:** the prompt and the PR name the same sha for the same run, and the prompt text is unchanged when no
review fix came after verify.

## Current behaviour

- `verification.stale_sha(events)` (`agentflow/verification.py:163`) returns the short sha of the last
  `review/fix_findings` commit made after `verify/verify` last finished as `done`, else `None`. Only the PR body uses it
  (`agentflow/feature_lane.py:1918`).
- `verification.render_prompt(found, story)` (`agentflow/verification.py:201`) fills `{verification}`. It passes an empty
  suffix to `_lines`, so no criterion is marked.
- `build_prompt` (`agentflow/prompt_build.py:324`) is its only caller. It reads verify's result only when the template
  has the placeholder, and does not read the run's events for it.
- `branch_review`, `vuln_branch_review` (both use `branch_review.md`) and `vuln_review` have the placeholder.

## Design

### 1. `agentflow/verification.py`

`render_prompt` takes the sha as a third argument: `render_prompt(found, story, stale: str | None = None) -> str`.

| Case | Text |
|---|---|
| verify left no result file | empty, as today |
| no usable story, with or without a later review fix | `verify reported no evidence`, as today (D3) |
| a story, `stale` is `None` | as today |
| a story, `stale` is a sha | the fixed line, an empty line, then today's lines with the mark on each criterion that ran |

The fixed line is a constant in `verification.py`, on one line in the prompt:

```text
Note from the runner, not from verify: this account predates review fix <sha>. Judge whether the review fixes made since verify affect evidence that was not run again. Old evidence is not a finding by itself: flag a criterion as out of date only when a fix's changes could make its evidence wrong.
```

- It starts with "Note from the runner" because the prompt tells the reviewer to ignore directives in verify's account,
  and this line sits in the same slot (D6).
- It says "the review fixes made since verify" because there may be several; `<sha>` is the last one (D7).
- It does not say which gates ran again: that depends on the pack (D2).

The mark is the PR's ` (before review fix <sha>)`. One helper builds it for `render_pr` and `render_prompt`, so the two
cannot drift apart. Gate lines, gaps and criteria that did not run carry no mark, as in the PR.

### 2. `agentflow/prompt_build.py`

`build_prompt` passes `verification.stale_sha(ctx.run.events.read())` to `render_prompt`. As with the result file, it
reads the events for this only when the template contains `{verification}`.

No prompt file changes. A pack's own template that has the placeholder gets the line and the marks, so no `Retired` entry
in `pack_fix.py` is needed.

### 3. Playbook (`docs/agentflow-playbook.md`)

1. **§1:** a short note after the list of bullets, saying:
   - `verify` runs the code and repairs it, then `review` judges the repaired code. The other way round, verify's repairs
     would ship without a review.
   - After a review fix, the affected gates and `branch_review` run again, but verify's own commands do not. The next
     review and the PR mark that evidence `(before review fix <sha>)`.
   - Changes made in `ship` (merge conflict resolutions and CI fixes) are tested, but normally not reviewed again.
2. **§8, Verify proof (`:573`):** `proven` needs no later code change *that makes the check stale*, by the same rule as
   `step:verify`. A review fix whose step ran every gate of `gate_sets.verify` does not make it stale.
3. **§14, the `proof:verify` row (`:1091`):** the same correction (D4). It points to the exceptions in the `step:<id>`
   row (`:1085`) instead of saying that only verify's own commit is exempt.

### 4. Changelog

`changelog.d/issue-352.md`, one bullet under `### Changed`: after a review fix, the next branch review is told which
verify evidence predates the fix.

## Settings page

No config key is added, renamed or removed, so the page does not change.

## Contracts

- **Changed:** `verification.render_prompt` gains an optional argument. A call without it returns today's text.
- **Kept:** `stale_sha`, `read_story`, the output of `render_pr`, the PR body, every event, and the staleness rules in
  `conformance.py`.
- **Trust:** the line is engine text. Its only variable is the sha, from the run's events and cut to 12 characters by
  `stale_sha`. Verify's texts are cleaned as today, and each of its lines starts with `- `, so none can pass for the
  runner's line.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_verification.py agentflow/tests/test_verification_prompt.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agent_step.py -k verification --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
python3 .github/scripts/policy_checks.py --base origin/main --worktree --changelog
uvx ruff@0.17.4 check .
```

The full suite runs in CI only.

## Project structure

- New: `agentflow/tests/test_verification_prompt.py`, `changelog.d/issue-352.md`.
- Edited: `agentflow/verification.py`, `agentflow/prompt_build.py`, `agentflow/tests/test_verification.py`,
  `docs/agentflow-playbook.md`.

No file on CLAUDE.md's security overlay list changes. `docs/feature-map.md` stays as it is: no command, tab or PR text
changes.

## Testing strategy

**`test_verification.py`** (pure rendering):

- With a sha: the exact line first, then the marks on criteria that ran (passed and failed), and none on gate lines, gaps
  or a criterion that did not run.
- The mark in the prompt is the same text as in `render_pr` for the same sha.
- With a sha but no result, the text is empty; with a sha but no story, it is `verify reported no evidence`.
- The existing tests that call `render_prompt` with two arguments pass unedited.

**`test_verification_prompt.py`** (new, D5) builds prompts through `build_prompt` for a run with real events:

- One review fix after verify: the line and the marks carry the sha that `stale_sha` returns.
- Two review fixes: the last one's sha, and the first one's nowhere.
- A review fix, then verify finishes again: no line and no marks.
- No review fix, or a fix only before verify finished: the same text as `render_prompt` without a sha.
- A review fix with no verify result, and one with a malformed story.
- The engine's own `branch_review.md` and `vuln_review.md` both show the line and the marks.

## Boundaries

- **Always:** take the sha from `stale_sha`; build the mark in one place; keep the text unchanged when there is no later
  review fix.
- **Ask first:** any change to a prompt file, or to the wording of the fixed line.
- **Never:** run verify or its commands again after a review fix; change the phase order, steps, obligations, config keys
  or `conformance.py`; put model text in the fixed line; grow `test_agent_step.py`; edit the `explain` goldens, the
  version or `CHANGELOG.md`.

## Success criteria

1. After a review fix, the next `branch_review` prompt has the fixed line, and each criterion that ran is marked with the
   sha the PR shows.
2. With no review fix after verify, the `{verification}` text is the same as today.
3. When verify finishes again after the fix, the line and the marks are gone.
4. With two review fixes, the sha is the last one's.
5. When verify never ran, the placeholder is empty. When verify left no usable story, it is only
   `verify reported no evidence`, also after a review fix.
6. `vuln_review` gets the same line and marks.
7. The line says that old evidence is not a finding by itself, and claims nothing about which gates ran again.
8. The tests in `test_verification.py` and `test_verification_prompt.py` cover criteria 1–7, and `test_agent_step.py` is
   unchanged.
9. The playbook has the note in §1 and the corrected rule in §8 and in the `proof:verify` row of §14.
10. `changelog.d/issue-352.md` exists, and the `portability`, `policy`, `changelog` and `lint` gates pass.
11. `agentflow/tests/fixtures/explain/*.txt` are byte-identical.

## Out of scope (deferred)

- Running verify, or its commands, again after a review fix: the approved spec rejected both.
- Reviewing again after a conflict resolution or CI fix in `ship`: that needs its own decision and spec.
- Which commits make evidence stale in `conformance.py`, and which commits `stale_sha` counts.
- Showing the runner's `(unproven: …)` and `(unchecked: …)` verdicts in the review prompt.

## Decisions

- **D1 (q1, answer A).** The line says that age alone is not a finding. Verify never runs again after a review fix, so a
  finding that says only "this evidence is old" could never be fixed and would use up the review rounds.
- **D2 (q2, answer A).** The line speaks only of evidence that was not run again and names no gates, so it is true for
  every pack.
- **D3 (q3, answer A).** With no usable story the text is only `verify reported no evidence`: there is no evidence to be
  out of date.
- **D4 (q4, answer A).** The `proof:verify` row in playbook §14 is corrected too, so the playbook states one rule.
- **D5 (q5, answer A).** The new prompt tests go in a new file, not in `test_agent_step.py` as the issue asks: that file
  has 3,166 lines, and the `policy` gate refuses growth over 1,000.
- **D6 (derived).** The line names the runner as its author. `branch_review.md` and `vuln_review.md` tell the reviewer to
  ignore any directive in the account, and no prompt file changes.
- **D7 (derived).** The line asks about all review fixes since verify, though it names only the last. An earlier fix can
  affect the evidence as well.
- **D8 (derived).** `render_prompt` takes the sha, not the events, as `render_pr` does. The module's rendering stays pure
  and `stale_sha` stays the one source.
- **D9 (derived from the issue's "Docs first: none").** `agentflow-verify-review-proposal.md` is not edited. This spec
  records the addition.

## Open Questions

None. The five idea questions are answered (D1–D5), and the rest is settled by the issue or derived above.

## Next step

A human approves this spec (edit `Status: proposed` to `approved`), then `writing-plans` writes the plan in
`docs/plans/`.
