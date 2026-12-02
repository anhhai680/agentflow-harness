# Spec: knowledge graph slice K5 — precedents (auto mode)

Status: proposed

**Depends on:** agentflow-knowledge-graph-k4

This spec covers slice K5 of `docs/agentflow-knowledge-graph-proposal.md` (status `approved`, §6 "Precedents", the
rollout table and success criterion 6) and GitHub issue #75. It builds on K4
(`docs/agentflow-agentflow-knowledge-graph-k4-proposal.md`), whose retrieve, propose and dispose steps, events and
inbox block stay as built. This spec does not repeat them. It settles what K5 adds:
- when `auto` answers a question set from its precedents, and when it still asks a person;
- what is recorded, and how a precedent answer is told apart from a person's and from the runner's own;
- where the citation shows: the spec in `define`, the PR body, the notification;
- how `auto` keeps a chain of precedents from forming with no person looking;
- `validate`'s evidence warning and the auto-merge refusal.

The decisions below (q1 to q6) were settled when the idea's questions were answered on 2026-12-02; q7 and q8 were
settled when this spec's open questions were answered.

## Objective

A question a person already answered, in the repository's docs or in an earlier run on this machine, should not be
asked again. With `autonomy.precedent: auto`, the runner answers it from that earlier decision and says where the
answer came from. The users are the people who answer a run's questions (they get fewer) and the people who review
a spec, a plan or a PR (they see each precedent answer with its source).

K5 does the following:
- **Apply.** In `auto`, when the runner can settle a whole question set (§2), each question with an accepted
  precedent (K4's `dispose` verdict `accepted`) takes the precedent's option, and the set's other questions take
  their recommended option as today. A precedent outranks the model's recommended option.
- **Record.** Each applied precedent is a `precedent_applied` event with its checked citation. The set's answer is
  one `hitl_answered` with `by: "precedent"` (§3).
- **Show.** In `define`, the spec's `**Resolved (...)**` item carries the citation, so the doubt review and the
  person approving the spec both see it (§4). The PR body lists every precedent answer with its citation (§5).
- **Keep a person in the loop.** A `boundary` question, a set the runner may not settle, and the approval of a phase
  that took a precedent answer always reach a person (§2, §6).
- **Gate it on evidence.** `validate` warns when `auto` is set with fewer than 20 observed questions or an agreement
  rate under 90% (§7). It refuses `auto` as an error while `ci.auto_merge` lists any lane (decision q2).

With `autonomy.precedent: off` or `observe`, every output stays byte-identical to K4's.

Not in K5:
- Sampling: in `auto`, no applied precedent is sent to a person "to keep measuring" (decision q6).
- New config keys. `auto` is a new value of the existing `autonomy.precedent` key; 20 and 90% are engine constants.
- A partly answered set: a precedent is never applied to some questions while the rest go to a person (decision q4).
- Doubt-review findings, another repository's decisions, an ADR mode and any new write-back of answers into a
  document: the proposal's decisions 15, 16 and 17 and K4's amendments 1 and 2 still hold.

## Assumptions

1. K4 is built as its spec describes: `precedent.py` (`dispose`, `held`, `current_found`, `shown`, `agreements`),
   `precedent_lane.look_for_precedents` at the two raise sites, `precedent_found` and `precedent_agreed`.
2. A precedent is still only a `decision` node or a human `answer` node of this repository, in the run's pinned
   snapshot. No pinned snapshot, or no accepted precedent, means the set follows today's path.
3. Only human-written or human-merged text is a precedent (the proposal's decision 8). So an answer given with
   `by: "precedent"` is `model` trust when the runs extractor indexes it, as a `by: "runner"` answer is. No log
   written before K5 holds `by: "precedent"`, so the runs extractor's version does not change.
4. The thresholds (20 observed questions, 90% agreement) and K4's 180 days are starting values (the proposal's
   decision 18). K4's data decides whether they move.
5. This repository's pack leaves `autonomy.precedent` at `off`. No run here has recorded `precedent_agreed` yet, and
   K5 is built anyway: `auto` is opt-in, and the evidence warning gates each pack (decision q1).

## Design

### 1. The mode

`config.PRECEDENT_MODES` becomes `("off", "observe", "auto")`. `auto` runs K4's retrieve, propose and dispose steps
unchanged, at the same raise sites and under the same conditions (K4 §1). Only who answers the set changes.

### 2. Who answers the set (`autonomy.runner_settles`)

In `auto`, when the last `precedent_found` on the key has at least one `accepted` verdict, the runner settles the
set only when all of the following hold (decision q4):
- `eligible` holds without its `answer_recommended` clause: the key is not a resolver's, a reconcile step's or a
  human checkpoint's, and no question's kind is in `autonomy.human_question_kinds`;
- every question has either an accepted precedent or, when `autonomy.answer_recommended` is true, a recommended
  option;
- `asked_again` is false for the set (§3 makes a precedent answer count as the runner's there).

So with `answer_recommended: false`, a set where every question has an accepted precedent is still settled by the
runner. A set where only some do goes to a person.

A set the runner does not settle goes to a person exactly as in `observe`: notified, the precedent block in the inbox,
`precedent_agreed` recorded on the answer. Those answers keep feeding `precedent_agreement`.

A set with no accepted precedent is settled, or not, exactly as today. `Resolver.take_over` reads the same rule.

### 3. Applying and recording

`Resolver.take_over` settles a set with precedents this way:
1. For each accepted question, the answer is the proposed option key. For each other question, it is the recommended
   option (or an answer a person already wrote in `questions.md`, as `_given` keeps today).
2. One `precedent_applied` event per applied question: `key`, `question`, `node`, `option`, `cite` and `quote`. The
   last two are the checked citation values K4 already stores on the `precedent_found` entry (`precedent.citation`),
   never model text.
3. One `hitl.answer` call with `by: "precedent"`, which writes one `hitl_answered` carrying `precedents`: the ids of
   the questions answered from a precedent. The others in the same event took their recommended option.
4. Before the answers are written, the questions file the answers go to holds, under each applied question and
   before its `Answer:` line, the applied block (the K4 block with its first line reading `Applied precedent:`), so
   the step that reads the file sees the source. `parse_answers` and `HEADING` still read the file unchanged.
5. The run notification names each applied answer and its source: `took precedent answer(s) q1=B (docs/x.md:212)
   in define/grill_open_questions/answers; the decisions are recorded`.

`autonomy.PRECEDENT_BY = "precedent"` and `autonomy.MACHINE_BY = (AUTO_BY, PRECEDENT_BY)`. Every reader of a
`hitl_answered`'s `by` that asks "did a person answer this" tests `by not in MACHINE_BY`. These include:
- `graph_runs` (an answer node's trust, assumption 3);
- `signals._questions_to_human` (a precedent answer is not a person's);
- `hitl.answer`'s `record_agreement` call (a precedent answer records no `precedent_agreed`);
- `autonomy.asked_again` (a precedent answer counts as the runner's, so the same question asked again on the key
  goes to a person);
- `feature_lane._runner_decisions` (it keeps listing only `by: "runner"` answers, plus the non-precedent questions of
  a `by: "precedent"` event, which took their recommended option);
- the dashboard's views that name who answered (`activity.py`, `inbox_view.py`), which show "precedent".

The plan lists every reader by grepping for `AUTO_BY` and `"runner"`, and a test pins each one.

### 4. The citation in the spec (`define`)

In `define`, `grill_open_questions`'s `answers` checkpoint is the usual place a precedent applies. Its `apply` step
(`spec_apply.md`) reads the questions file, which now holds the applied block (§3 step 4). A `spec_gap` answer in a
later phase reaches the spec through `record_step` (`record_decision.md`), whose `{answer}` and `{evidence}` the
runner fills.

- The engine prompts `spec_apply.md` and `record_decision.md` gain one instruction: an answer that came from a
  precedent is filed under `**Resolved (YYYY-MM-DD, from a precedent)**`, and its line ends with the citation as the
  block gives it (`(precedent: docs/x.md:212)` or `(precedent: run <run-id>, answered <date>)`). Only lines are added;
  if the plan rewords an existing line, it adds a `Retired` entry to `pack_fix.py`.
- For `record_step`, the runner appends the same citation to the `{evidence}` value of a precedent-answered question.
- After the step, the runner checks that each applied citation's source (the path and line, or the run id) appears in
  the spec's change. If one is missing, the step gets one reminder turn naming the missing citations (the existing
  reminder-turn pattern, `lanes.py` `_reminder_prompt`). If one is still missing after it, the run does not stop: the
  phase's approval page (a person's in `auto`, §6) shows "citation missing from the spec" beside that precedent, and
  the run goes on (decision q7).

The doubt review (`spec_review`) reads the spec, so it sees the citation. The approval page lists the run's applied
precedents from the events (§6), whatever the spec says.

### 5. The PR body and the signals

- The PR body gains a **Precedents applied** list beside the runner's recommended-option decisions, one line per
  `precedent_applied`: `` - `<key>` <qid> (option <key>): <question> → <label>, from <cite> ``. The citation comes
  from the event's checked values; the question and label are model text, cleaned with `clean_fact` as
  `_runner_decisions` does (decision q5).
- `questions_to_human` does not count a precedent answer (§3).
- A new signal, `precedents_applied`, counts the run's `precedent_applied` events. It shows on the scorecard and the
  dashboard's Metrics tab beside `questions_to_human` and `precedent_agreement`.
- `precedent_agreement` is unchanged: it counts only answers a person gave (decision q6).

### 6. No chain of precedents with no person looking (decision q3)

A precedent-cited `**Resolved (...)**` item is a `decision` node with `trust: human` once it is on the base branch,
as every doc decision is. To keep a person between one precedent and the next:
- `approval_ramp` gains a check, `no_precedent_applied`: it fails when the run has a `precedent_applied` event whose
  key is in the phase. The ramp never auto-approves such a phase, so its approval waits for a person. The check is in
  `CHECKS` only when `autonomy.precedent` is `auto`, so `off` and `observe` write the same `ramp_decision` events as
  today.
- The phase approval page lists the phase's applied precedents, one line each, from the events.
- A phase with no approval (`needs_approval: false`, such as `build`) is covered by the PR body (§5) and by the
  refusal of `auto` next to `ci.auto_merge` (§7), so a person reviews the PR before it merges. That is enough: no new
  stop is added in phases designed to run unattended (decision q8).

### 7. `validate`

| Condition | Level | Message |
|---|---|---|
| `autonomy.precedent` is not `off`, `observe` or `auto` | error | as today, naming the three values |
| `auto` while `ci.auto_merge` lists any lane | error | `precedent: auto needs a person to review every PR; ci.auto_merge lists <lanes>` (decision q2) |
| `auto` or `observe` while `graph.enabled` is false | warning | as K4's, naming the mode |
| `auto` with fewer than `PRECEDENT_MIN_OBSERVED` (20) `precedent_agreed` events, or an agreement rate under `PRECEDENT_MIN_AGREEMENT` (0.9) | warning | `precedent: auto has <n> observed question(s) at <r>% agreement; run observe until it has 20 at 90%` |

The evidence warning counts `precedent_agreed` events live, across every finished run of this repository in this
machine's state dir (decision q6). It needs no frozen scorecard baseline. With no state dir, for example in CI, it
counts 0 and warns. The count is a pure function in `precedent.py` over the runs' event lists; the reader that
lists the finished runs is the one `scorecard.py` uses. A run log it cannot read is skipped, never fatal.

The auto-merge refusal keeps the proposal's rule that every doc decision on the base branch is human (K4 decision
q5): with `auto`, no lane can merge a model-drafted doc without a person.

### 8. Config keys

| Key | Default | Range | Settings section |
|---|---|---|---|
| `autonomy.precedent` | `off` | `off`, `observe`, `auto` | protected (its `_PROTECTED_KEYS` entry stays) |

No new key. The changed range ships with its four companions: the `_PROTECTED_KEYS` entry (kept, and a
`test_config_edit.py` case that the Settings page cannot set `auto`), the `validate` checks of §7, and the playbook
§14 line. `PRECEDENT_MIN_OBSERVED` and `PRECEDENT_MIN_AGREEMENT` are engine constants in `precedent.py`, not keys.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_precedent.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_precedent_lane.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_approval_ramp.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q   # before finishing
uvx ruff@0.17.4 check .
bin/agentflow validate                       # must print "0 warnings" (this pack keeps precedent off)
bin/agentflow config show --effective autonomy.precedent
bin/agentflow scorecard                      # shows precedents_applied once a run has one
```

## Project structure

No new module. Changed files:
- `agentflow/precedent.py`: `PRECEDENT_MIN_OBSERVED`, `PRECEDENT_MIN_AGREEMENT`, the evidence count, the applied
  block's lines and the "settles in auto" rule over a set's verdicts.
- `agentflow/autonomy.py`: `PRECEDENT_BY`, `MACHINE_BY`, `runner_settles`, `asked_again`, `Resolver.take_over`.
- `agentflow/hitl.py` (`answer`'s `precedents` field and agreement rule, the applied block in the questions file).
- `agentflow/approval_ramp.py` (`no_precedent_applied`) and the approval page's precedent lines.
- `agentflow/feature_lane.py` (the PR body list, `record_step`'s evidence).
- `agentflow/graph_runs.py`, `agentflow/signals.py`, `agentflow/scorecard.py`, `agentflow/activity.py`,
  `agentflow/inbox_view.py`.
- `agentflow/config.py` (`PRECEDENT_MODES`, `validate`), `agentflow/config_edit.py` if the protected entry needs a
  change.
- `agentflow/prompts/spec_apply.md`, `agentflow/prompts/record_decision.md` (lines added only).
- docs: playbook §7, §14, §15 and §18 "Precedents", `ARCHITECTURES.md`, the "Engine architecture" section of
  `CLAUDE.md` and `CHANGELOG.md`. The proposal itself is not edited: its amendments are listed below, and a change to
  it goes through the design lane.

This repository's pack overrides `spec_apply.md` and `record_decision.md` in `.agentflow/prompts/`, which a run may
never edit. The applied block in the questions file (§3) and the runner's `{evidence}` text (§4) carry the citation
to those overrides too. Adding the instruction to the pack's overrides is a separate human change.

The golden files `agentflow/tests/fixtures/explain/*.txt` do not change.

## Code style

```python
def settles_in_auto(questions: list[dict], verdicts: Mapping[str, Verdict], recommended: Mapping[str, str] | None,
                    answer_recommended: bool, human_kinds: tuple[str, ...]) -> dict[str, str] | None:
    """The answers the runner gives a set in `auto`, by question id, or None when the set is a person's: a reserved
    kind, or a question with neither an accepted precedent nor (with `answer_recommended`) a recommended option. An
    accepted precedent's option outranks the recommended one. Pure: verdicts come from `dispose`, never model text."""
```

Pure rules stay in `precedent.py` (no file, no clock), as in K4 and `approval_ramp.py`. Constants are named. Nothing
raises on model text or on a malformed run log.

## Testing strategy

- **`test_precedent.py`** (pure): `settles_in_auto` for an all-precedent set, a mixed set with and without
  `answer_recommended`, a reserved kind, a precedent whose option differs from the recommended one; the evidence
  count (no runs, below 20, below 90%, at both thresholds, an unreadable log); the applied block's lines.
- **`test_precedent_lane.py`** on the fake agent and the `python` fixture pack with a built snapshot:
  - `auto` answers a `needs_human` set and a `define` checkpoint from an accepted precedent: `precedent_applied`,
    `hitl_answered` with `by: "precedent"` and `precedents`, no person notified of a question;
  - `define`'s spec gets the citation (success criterion 6, `auto` half), and the missing-citation path (one reminder turn, then the approval page's "citation missing from the spec" line, decision q7);
  - a mixed set with `answer_recommended: false` and a set with a `boundary` question reach a person, as in
    `observe`, and record `precedent_agreed`;
  - a precedent answer records no `precedent_agreed` and is not counted in `questions_to_human`;
  - a question asked again on the same key after a precedent answer goes to a person;
  - `off` and `observe` event logs match K4's.
- **Existing tests** are extended: `test_approval_ramp` (`no_precedent_applied`, and `CHECKS` unchanged outside
  `auto`), `test_signals` and the scorecard tests (`precedents_applied`), the graph runs tests (a `by: "precedent"`
  answer is `model`), the PR body tests, `test_hitl`, `test_config_edit` and the `validate` tests (each row of §7,
  firing below the thresholds and not above them).
- **Explain goldens** and `test_portability` run unchanged.

## Boundaries

- **Always:** build every citation from checked values; treat the session's output as untrusted; keep `off` and
  `observe` byte-identical to K4; send a `boundary` question to a person; run `ruff` and the touched tests; ship the
  changed key with its four companions.
- **Ask first:** any change to `agents.py`, `brief.py` or `pack_fix.py` (security overlay paths: plan and review with
  `security-and-hardening` and the `security-auditor` agent); any change to the index beyond the trust rule of
  assumption 3; any change to `NEVER_AUTO`.
- **Never:** answer part of a set from precedents and send the rest to a person; let a model-trust node, a node of
  another repository or a refused proposal answer a question; let the ramp auto-approve a phase that took a
  precedent answer; count a precedent answer as a person's anywhere; edit `.agentflow/**` or the explain goldens.

## Success criteria

1. With `autonomy.precedent: off` or `observe`, a run's events, inbox files, PR body and explain output are identical
   to K4's.
2. In `auto`, a question a person answered before is answered from its precedent, with the citation in the spec
   (proposal success criterion 6, `auto` half): `precedent_applied`, `hitl_answered` with `by: "precedent"`, and a
   `**Resolved (..., from a precedent)**` line naming the source.
3. A `boundary` question, a set with a question the runner may not answer, and a question whose only matches are
   model-written always reach a person.
4. A precedent answer is `model` trust in the next build, is not counted in `questions_to_human`, records no
   `precedent_agreed`, and appears in the PR body's Precedents applied list with its citation.
5. A phase with a precedent answer is never auto-approved by the ramp.
6. `validate` errors on `auto` with a non-empty `ci.auto_merge`, and warns below 20 observed questions or 90%
   agreement and not at or above them. `bin/agentflow validate` prints "0 warnings" on this repository's pack.
7. `ruff` and the full suite pass.

## Amendments to the proposal

1. **The evidence warning reads live counts, not the scorecard.** §6 says the numbers are "read from the
   scorecard". K5 counts `precedent_agreed` across the finished runs in the state dir, with no frozen baseline
   (decision q6).
2. **`auto` is refused next to `ci.auto_merge`.** This settles K4's known limit (K4 decision q5) by keeping a person
   on every PR (decision q2).
3. **`auto` settles only whole sets** (decision q4), and settles an all-precedent set even with
   `answer_recommended: false`.
4. **A phase that took a precedent answer is never auto-approved** (decision q3).

## Decisions

q1–q6 were settled when the idea's questions were answered on 2026-12-02, and q7–q8 when this spec's open questions
were answered on the same day. Each is option A of the matching question.

- **q1.** Build `auto` now. It stays opt-in, and `validate`'s evidence warning gates each pack. The thresholds keep
  their starting values until data moves them.
- **q2.** `validate` refuses `autonomy.precedent: auto` as an error while `ci.auto_merge` lists any lane. Doc
  decisions still count as human.
- **q3.** A precedent-cited Resolved item counts as human once it is on the base branch. In `auto`, the approval of
  a phase whose artifact took a precedent answer always waits for a person, and the ramp never auto-approves it.
- **q4.** `auto` applies a precedent only when the runner settles the whole set: each question takes its accepted
  precedent, or else its recommended option where `answer_recommended` allows it, and the set has no reserved kind.
  A set that reaches a person behaves as in `observe`. With `answer_recommended: false`, an all-precedent set is
  settled by the runner.
- **q5.** The PR body lists each precedent answer with its checked citation beside the runner's recommended-option
  decisions. A precedent answer is not counted in `questions_to_human`; `precedents_applied` counts it.
- **q6.** No sampling and no new key. Agreement comes only from answers a person gave. `validate` counts
  `precedent_agreed` live across the finished runs in this machine's state dir; with no state dir it counts 0 and
  warns.
- **q7.** A citation missing from the spec (§4) gets one reminder turn naming the missing citations, using the
  existing reminder-turn pattern. If one is still missing, the run does not stop: the phase's approval page shows
  "citation missing from the spec" beside that precedent.
- **q8.** A precedent applied in a phase with no approval (`needs_approval: false`) reaches a person through the PR
  body's "Precedents applied" list. That is enough, because `auto` is refused next to `ci.auto_merge` (q2); no new
  stop is added to phases that run unattended.

## Open Questions

None.

**Resolved (2026-12-02, each as recommended)**

- **Q1 — A citation missing from the spec.** One reminder turn naming the missing citations; if one is still missing,
  the phase approval shows "citation missing from the spec" beside that precedent and the run goes on (decision q7,
  §4, Testing strategy).
- **Q2 — The approval page with no approval.** Yes, the PR body's list is enough, since `auto` is refused next to
  `ci.auto_merge` (decision q8, §6).

## Next step

A human reviews and approves this spec (`Status: proposed` → `approved`). Then `writing-plans` writes
`docs/plans/YYYY-MM-DD-agentflow-harness-knowledge-graph-k5.md`. The plan uses `security-and-hardening` if it
touches `agents.py`, `brief.py` or `pack_fix.py`.
