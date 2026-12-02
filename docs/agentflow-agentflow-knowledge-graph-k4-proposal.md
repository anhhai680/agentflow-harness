# Spec: knowledge graph slice K4 — precedents (observe mode)

Status: proposed

**Depends on:** agentflow-knowledge-graph-k2

This spec covers slice K4 of `docs/agentflow-knowledge-graph-proposal.md` (status `approved`). The design is that
proposal's §6 "Precedents", with §11 "Config keys" and §12 "Events and signals", and this spec does not repeat it.
K2's context layer stays as built: the `decision` nodes, the `answer` nodes, the run's pinned snapshot and the
marked-data rule. This spec settles what the proposal leaves open for K4:
- which question sets look for a precedent, and when;
- how candidates are found, and how many;
- what the `precedent_step` session is given and what it returns;
- what `precedent.py` accepts, including what "superseded" means;
- what `observe` changes in today's question flow;
- what the inbox item shows;
- what is recorded, and how agreement is counted.

K4 ships `autonomy.precedent` with `off` and `observe` only. `observe` never answers a question. It shows a human the
precedent it would have applied and records whether the human agreed. K5 (`auto`, GitHub issue #75) reads those
records and is built only if they justify it.

## Objective

When a run asks a question a person has already answered, in the repository's docs or in an earlier run, the
person should see that answer next to the question. The runner should also record whether they agreed with it. The
users are the people who answer a run's questions and the maintainer who decides whether K5 is worth building.

K4 does the following:
- **Retrieve.** For each question of a question set the runner raises, the runner searches the run's pinned graph
  snapshot for `decision` nodes and human `answer` nodes. It keeps the top 3 per question (§1, §2).
- **Propose.** When at least one question has a candidate, one read-only `precedent_step` session reads the
  question set and the candidates, given as marked data. For each question it proposes one option backed by one
  cited candidate, or `none` (§3).
- **Dispose.** The pure `precedent.py` accepts a proposal only when all of these hold:
  - the cited node is one of the candidates handed over;
  - the node is `human`;
  - the node is not superseded;
  - the node is still present at the run's commit;
  - the option is one of the question's options;
  - the question's kind is not in `autonomy.human_question_kinds` (§4).
- **Observe.** With `autonomy.precedent: observe`, a question set with at least one accepted precedent always goes
  to a human, whatever `autonomy.answer_recommended` says. The inbox shows the precedent and its source. When the
  human answers, `precedent_agreed` records whether they picked the proposed option (§5, §6, §7).
- **Measure.** The `precedent_agreement` signal shows on the scorecard beside K2's `questions_to_human` (§7).

A question set with no candidate, or no accepted precedent, follows today's path unchanged. With
`autonomy.precedent: off`, the default, nothing runs, no event is written, and every output is byte-identical to
today's.

Not in K4:
- The `auto` mode, the `precedent_applied` event, `hitl_answered` with `by: "precedent"`, the citation written into
  the spec, and `validate`'s warning that `auto` needs evidence. These are K5's.
- Doubt-review findings. Only questions look for a precedent (decision 16).
- Another repository's decisions. They are never a candidate (decision 15). The proposal shows them as inbox evidence
  under `graph.share: all`, but K3a built only `none` and `interface` (`config.GRAPH_SHARES`), so K4 shows no
  cross-repository evidence. Amendment 2 records this.
- An ADR mode in the Markdown extractor. Decision q4 and amendment 1 cover this.
- Any new write-back of answers into a document (decision 17). The existing `record` path for `spec_gap` answers
  does not change.
- New config keys beyond `autonomy.precedent` and `graph.precedent_max_age_days`. In particular there is no model,
  agent or effort key for the precedent step (decision q8).

## Assumptions

1. K2 is built as its spec's "As built" section describes:
   - the run's snapshot is pinned at `<run dir>/graph.sqlite` at the run's fork commit, and `graph_pinned` records it;
   - `graph_store.search` ranks nodes by bm25 over FTS5;
   - a doc decision is a `decision` node with `trust: human`;
   - a run answer is an `answer` node with the id `answer:<run-id>#<seq>:<qid>`, `trust: human` when a person gave it
     and `model` when the runner did, the chosen option in `signature` and the question's text in `text`.
2. `graph.enabled: false`, or a run with no pinned snapshot (`graph_stale`), means there are no candidates. The run
   then follows today's flow and records no precedent event.
3. Every doc decision on the base branch counts as human, as it does today (decision q5). Since issue-79 a lane
   listed in `ci.auto_merge` can merge a model-drafted doc with no human. That is acceptable in K4, which applies
   nothing, and it is a known limit K5 must settle before `auto` ships.
4. A run's question ids (`q1`, `q2`, …) are not stable across runs. "The same question" therefore means "among one
   question's candidates", never a matching id.
5. The proposal's numbers are starting values (decision 18). So is K4's number of candidates per question (3).

## Design

### 1. Which question sets look for a precedent

The runner looks for a precedent when all of the following hold:
- `autonomy.precedent` is `observe`;
- the run has a pinned snapshot;
- the set is one `autonomy.asks` covers: a `needs_human` result, or a checkpoint that waits on `questions.md`;
- the key is not a resolver session's (`autonomy.RESOLVE_MARK`), a reconcile step's, or a precedent session's own.

It does this once per raise, before `raise_hitl` decides who is told. A question whose kind is in
`autonomy.human_question_kinds` (default `boundary`) gets no retrieval and no proposal. It is a human's anyway, and
sending it to the session would only cost tokens.

A resumed run reuses the `precedent_found` event of the raise it resumes. It never runs a second session for the same
raise. Parking, waves and speculation are unchanged. The precedent changes only who answers the set and what the
inbox shows.

### 2. Retrieve (runner)

`precedent_lane.py` is an `Executor` mixin, and its `candidates(question)` does the work:
- It opens the run's pinned snapshot read-only, the same way K2 does, and never the live store or `links.sqlite`. So
  a node of another repository can never be a candidate.
- It searches with `graph_store.search` on the question's text (cut to `QUERY_TOKENS`), once with
  `kind="decision"` and once with `kind="answer"`.
- It drops every `answer` node whose `trust` is not `human`.
- It drops a run answer older than `graph.precedent_max_age_days`. The age is measured from the date in the run id's
  `YYYYMMDD-HHMM` prefix, checked with `graph_runs.is_run_id` (decision q9). That is the run's start, never later than
  the answer, so the rule errs toward "too old". The `answer` node and the index don't change. An id that fails
  `is_run_id` gives no date, so the answer is dropped.
- It drops a doc decision whose path the run has changed since its fork commit (decision q10). It reads only git.
- It keeps the top 3 by rank across both kinds, with no score threshold. Nothing else filters candidates: the step
  answers `none` when nothing fits.

The lane reads the clock and the run's changed paths, then hands plain values to `precedent.py`.

### 3. Propose (one `precedent_step` session per question set)

The engine prompt `agentflow/prompts/precedent_step.md` defines the session, and a pack may override that file. The
session is engine-internal, like the resolver:
- it uses the default agent;
- it is read-only, and an edit to the tree stops the run the way the sizer's does (`precedent_edit`);
- it has no `phases:` entry and adds no config key.

The session starts only when at least one question has a candidate. It is given:
- the question set, with each question's id, text, kind and options;
- for each question, its candidates as a marked data block. Each candidate has a runner-made handle (`c1`..`c3`; the node id never enters the prompt), its kind and its
  source. A doc decision's source is `<path>:<line>` and its text, cut to `SECTION_TEXT_MAX`. A run answer's source
  is `run <run-id>, answered <date>`, with the option it took and the question's text. All of this is untrusted data,
  quoted and cleaned the way K2's context block is.

It returns the usual result JSON, with `signals.precedents`, a list with one entry per question:
`{"question": "<qid>", "node": "<candidate handle>" | null, "option": "<option key>" | null, "why": "<one line>"}`.
A `null` node means none of the candidates fits.

A session that fails, times out or returns no valid `signals.precedents` produces no precedent for any question. The
runner records that in `precedent_found` (`error`) and the set follows today's path. A precedent never stops a run,
except through `precedent_edit`.

### 4. Dispose (`precedent.py`, pure)

`precedent.py` reads no file and no clock. `dispose(questions, candidates, proposals, human_kinds)` returns one
verdict per question: `accepted`, `none` or `refused:<reason>`. It accepts a proposal only when every check below
passes. Each check that fails has its own reason:

| Check | Reason when it fails |
|---|---|
| the proposal's `node` is one of the candidates handed over for that question | `not_a_candidate` |
| the node's `trust` is `human` | `not_human` |
| the node is not superseded (below) | `superseded` |
| the node was present at the run's commit (it came from the pinned snapshot, and for a doc decision its path is unchanged in the run since the fork commit, decision q10) | `absent` |
| `option` is one of that question's option keys | `unknown_option` |
| the question's kind is not in `human_kinds` | `reserved_kind` |

A candidate is **superseded** in the following cases (decision q3). These are the proposal's three stale rules plus
one:
- an edited doc decision is a different node, or no node, so the old one is never handed over (already true of the
  index);
- a cited run answer is superseded when another candidate of the same question is a doc decision;
- a run answer older than `graph.precedent_max_age_days` is never a candidate (§2);
- a cited run answer is superseded when another candidate of the same question is a newer human run answer.

Nothing is read from a decision's text. A "Superseded" word or a struck-through line makes no difference.

A proposal for a question that was not asked, a second proposal for the same question, or a `why` longer than one
line cut to `PRECEDENT_WHY_MAX` characters is dropped or cut, never trusted. Model text never chooses the verdict.

### 5. Observe: who answers the set

`autonomy.runner_settles` gains one rule. In `observe`, when the last `precedent_found` on the key has at least one
`accepted` verdict, the runner does not settle the set. It goes to a human, who is notified, whatever
`answer_recommended` says (decision q1). `Resolver.take_over` reads the same rule, so it never takes such a set over.
A set with no accepted precedent is settled, or not, exactly as today.

This raises `questions_to_human` for the runs it touches. That is the price of the data, and the scorecard shows it
beside `precedent_agreement`.

### 6. The inbox item

`hitl.render_inbox` takes the accepted precedents and adds one block to each question that has one, after its
options and before its `Answer:` line. The block's first line depends on the source (decision q7):

```text
Precedent: option B, previously decided at docs/specs/agentflow-cost-proposal.md:212
> Decisions: the governor fails open when the usage file is unreadable.
Model's reason (model text, not a citation): the question asks the same thing about the usage file.
```

```text
Precedent: option A, run 20261130-0912-feature-issue-61-…, answered 2026-11-30
> chose: "A: keep the default"
Model's reason (model text, not a citation): the same default was asked in that run.
```

Rules:
- The citation line is built only from checked values: the option key, the node's path and line or its run id and
  date, and the node's own text, cleaned and quoted.
- The date of a run answer is the run id's date (decision q9), so "answered" names the day the run started.
- Only an accepted precedent is shown (decision q11). A candidate that was refused, and a run answer past
  `graph.precedent_max_age_days`, appear in no inbox line: they stay in `precedent_found` (§7) for later analysis.
- The model's `why` sits on its own line with its own label and is never part of the citation.
- `parse_answers` and `HEADING` still read the file unchanged. A test pins that the block can't be mistaken for an
  `Answer:` line or a `###` heading.
- The dashboard's inbox card (`inbox_view._card`) shows the same three parts.
- `notice_text` is unchanged.

### 7. Events and signals

Events (decision 12 of the proposal, completed here):
- **`precedent_found`** is written once per raise that looked, with `key` and one entry per question:
  `question`, `candidates` (node ids), `proposed` (`{node, option}` or null) and `verdict`. When the session failed,
  it carries `error` and the verdicts are `none`. Model text is not stored, except the cut `why` of an accepted
  proposal.
- **`precedent_agreed`** is written when a human's `hitl_answered` (by is not `runner`) settles a key whose last
  `precedent_found` has accepted verdicts. There is one event per accepted question, with `key`, `question`, `node`,
  `option` (the proposed key), `answered` (the option key the human's answer names, or null) and `agreed`. `agreed`
  is true only when `answered` equals `option` (decision q6). A free-text answer, or a key that is not an option,
  counts as disagreement. The human's answer is read as an option key when its first token, case-folded with
  trailing punctuation stripped, equals one of the question's option keys.

Signals (`signals.py`):
- **`precedent_agreement`** is new: agreed over `precedent_agreed` events, per run, aggregated like
  `human_agreement`. A run with no `precedent_agreed` has no value, never 0.
- **`questions_to_human`** is unchanged (K2).

The scorecard and the dashboard's Metrics tab show both.

### 8. Config keys

| Key | Default | Range | Settings section |
|---|---|---|---|
| `autonomy.precedent` | `off` | `off`, `observe` (`validate` refuses `auto` as an error that names K5, and refuses any other value) | protected: a `_PROTECTED_KEYS` entry, because it moves a decision between the runner and a human |
| `graph.precedent_max_age_days` | `180` | an integer from 1 to 3650 | the Settings page's graph section |

Both are pack keys. Neither is a user key. `validate` warns (a warning, not an error, decision q12) when
`autonomy.precedent: observe` is set while `graph.enabled` is off, because the mode then has nothing to read. This
repository's pack leaves `autonomy.precedent` at its default `off`, so `validate` still prints "0 warnings" here. Both defaults go in `defaults/config.yaml`.
Each key ships with its four companions:
- a Settings field or a `_PROTECTED_KEYS` entry;
- the `validate` checks;
- a `test_config_edit.py` case;
- a playbook §14 line.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_precedent.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_precedent_lane.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q   # before finishing
uvx ruff@0.17.4 check .
bin/agentflow validate                       # must print "0 warnings"
bin/agentflow config show --effective autonomy.precedent
bin/agentflow scorecard                      # shows precedent_agreement once a run has one
```

## Project structure

New files:
- `agentflow/precedent.py`: the pure rules, which are the verdicts, `superseded`, the agreement check and the
  answer-to-key reading.
- `agentflow/precedent_lane.py`: the `Executor` mixin that retrieves candidates, runs the session, disposes the
  proposals and records `precedent_found`.
- `agentflow/prompts/precedent_step.md`: the engine prompt. It contains no project string.
- `agentflow/tests/test_precedent.py` and `agentflow/tests/test_precedent_lane.py`.

Changed files:
- `agentflow/autonomy.py` (`runner_settles`);
- `agentflow/hitl.py` (`render_inbox`, `answer` → `precedent_agreed`);
- `agentflow/inbox_view.py`;
- `agentflow/signals.py` and `agentflow/scorecard.py`;
- `agentflow/config.py` (`validate`), `agentflow/config_edit.py` and `agentflow/defaults/config.yaml`;
- `agentflow/lanes.py` (the mixin);
- docs: playbook §7, §14 and §18, `ARCHITECTURES.md`, the "Engine architecture" section of `CLAUDE.md`, and
  `CHANGELOG.md`.

The golden files `agentflow/tests/fixtures/explain/*.txt` do not change.

## Code style

```python
def dispose(questions: list[dict], candidates: dict[str, list[Candidate]], proposals: list[dict],
            human_kinds: tuple[str, ...]) -> dict[str, Verdict]:
    """One verdict per question id: `accepted`, `none` or `refused:<reason>`. Pure: the proposals are model text and
    are only checked here, never trusted; a question with no valid proposal is `none`."""
```

The module follows the pure-rule pattern of `approval_ramp.py` and `sizing.py`. Constants are named, such as
`CANDIDATES_PER_QUESTION = 3` and `PRECEDENT_WHY_MAX`. Each refusal has its own reason. Nothing raises on model text.

## Testing strategy

- **`test_precedent.py`** (pure): one test per verdict reason. It also covers:
  - each superseded rule (a doc decision beside a run answer, and a newer run answer beside an older one);
  - that a "Superseded" word changes nothing;
  - a duplicate proposal, a proposal for a question that wasn't asked, and an over-long `why`;
  - the answer-to-key reading (`"B"`, `"b."`, `"B, because…"`, free text, an unknown key);
  - agreement and disagreement.
- **`test_precedent_lane.py`** runs the fake agent on the `python` fixture pack with `graph.enabled: true` and a
  built snapshot. It covers:
  - no candidate, so no session and today's path;
  - a candidate and an accepted precedent, so the set goes to a human with `answer_recommended: true`, and the inbox
    holds the block;
  - a model-trust answer is never a candidate, and an old run answer is never a candidate;
  - a `boundary` question gets no retrieval;
  - a failed session, so `error` and today's path;
  - an edit in the session stops the run as `precedent_edit`;
  - a human answer writes `precedent_agreed` with `agreed` true or false;
  - resume reuses `precedent_found`;
  - `off` writes no event, and the event log matches a run made before K4.
- **Existing tests** are extended:
  - `test_hitl` for the inbox block and that `parse_answers` still reads the file;
  - `test_signals` and the scorecard tests for `precedent_agreement`;
  - `test_config_edit` and the `validate` tests for both keys.
- **Explain goldens.** `test_portability` and the explain golden test run unchanged.

## Boundaries

- **Always:**
  - treat the candidates and the session's output as untrusted;
  - build the citation only from checked values;
  - keep `off` byte-identical;
  - run `ruff` and the touched tests;
  - ship each key with its four companions.
- **Ask first:**
  - any change to `agents.py`, such as a read-only role or an allow rule for the precedent session, or to `brief.py`.
    These are on the security overlay's paths, so plan and review them with `security-and-hardening` and the
    `security-auditor` agent;
  - any change to the index (the extractor versions, the `answer` node's fields).
- **Never:**
  - answer a question from a precedent (that is K5's);
  - make a node of another repository a candidate;
  - make a model-trust node a precedent;
  - look for precedents on doubt findings;
  - write an answer back into a document;
  - change the explain goldens.

## Success criteria

1. With `autonomy.precedent: off`, or with `graph.enabled: false`, a run's events, inbox files and explain output are
   identical to today's.
2. A question a human answered in one run (`trust: human` answer node) is shown with its precedent in the next run
   that raises it. The inbox names the option, the run id and the date. This is the proposal's success criterion 6,
   observe half.
3. A `boundary` question, and a question whose only matches are model-written, always reach a human with no
   precedent block.
4. With `answer_recommended: true`, a set with an accepted precedent reaches a human and is notified. A set with
   none is settled by the runner as today.
5. Every refusal reason in §4 has a test that produces it, and a proposal citing a node that wasn't handed over is
   never accepted.
6. A human answer to a set with an accepted precedent writes `precedent_agreed`. `agentflow scorecard` shows
   `precedent_agreement` for the runs that have one.
7. `bin/agentflow validate` prints "0 warnings" on this repository's pack. `ruff` and the full suite pass.

## Amendments to the proposal

1. **No ADR mode in K4.** §6 counts an item "under a Decisions, Resolved or ADR heading". K4 uses only the
   `decision` nodes the index already makes (`Decisions` headings and `**Resolved (...)**` lines) plus human answer
   nodes. ADR files are left for a later slice, so the Markdown extractor's version and the index stay as they are
   (decision q4).
2. **No cross-repository inbox evidence yet.** §6 shows another repository's decision as evidence under
   `graph.share: all`. That value does not exist (K3a built `none` and `interface`), so K4 shows none. When `all` is
   built, the evidence line is added there. It is still never a candidate.
3. **`observe` overrides `answer_recommended` for a set with an accepted precedent** (decision q1). Otherwise
   `observe` would collect almost no data under the default `answer_recommended: true`.
4. **"Superseded" is defined** as the three stale rules plus "a newer human run answer outranks an older one among
   the same question's candidates" (decision q3).
5. **Doc decisions on the base branch count as human**, including those an auto-merged PR added. This is a known limit
   recorded for K5 (decision q5).

## Decisions

These were settled when the idea's questions were answered on 2026-12-02. Each is option A of the matching question.

- **q1.** In `observe`, a question set with an accepted precedent always goes to a human, whatever
  `answer_recommended` says. A set with no precedent follows today's path.
- **q2.** Candidates are the top 3 per question by FTS5 rank, drawn from `decision` nodes and human `answer` nodes in
  this repository. There is no score threshold, and the step answers `none` when nothing fits. 3 is a starting value.
- **q3.** Superseded means the proposal's three stale rules plus "a newer human run answer outranks an older one".
  Nothing is read from a decision's text.
- **q4.** There is no ADR mode. K4 uses the existing `decision` nodes plus human `answer` nodes, and the extractor's
  version stays the same.
- **q5.** Every doc decision on the base branch counts as human. The auto-merge risk is a known limit that K5 must
  settle.
- **q6.** Agreement means the human picked the option key the step proposed. Anything else is disagreement, free text
  included.
- **q7.** A doc decision shows the option, its text and `<path>:<line>`. A run answer shows the option and `run
  <run-id>, answered <date>`. The model's `why` goes on its own line, marked as model text.
- **q8.** `precedent_step` is an engine-internal read-only session like the resolver. Its prompt is a
  `precedent_step.md` the pack may override. It uses the default agent and adds no config keys beyond the two above.
  It runs only when a question has a candidate, with one session per question set.
- **q9.** A run answer's date is the date in the run id's `YYYYMMDD-HHMM` prefix, checked with
  `graph_runs.is_run_id`. It is the run's start, so the age rule errs toward "too old". The `answer` node and the runs
  extractor don't change.
- **q10.** A doc decision is `absent` when the run has changed its path since the fork commit. This reads only git.
- **q11.** The inbox shows accepted precedents only. Evidence-only matches stay in `precedent_found`.
- **q12.** `validate` gives a warning, not an error, for `autonomy.precedent: observe` with `graph.enabled` off. This
  repository's pack doesn't trigger it.

## Open Questions

None.

**Resolved (2026-12-02, each as recommended)**
- **Q1 — A run answer's date.** The run id's date prefix, checked with `is_run_id` (decision q9; §2, §6).
- **Q2 — "Present at the run's commit" for a doc decision.** Refused as `absent` when the run changed its path (decision
  q10; §2, §4).
- **Q3 — Evidence-only matches.** Not shown in the inbox; kept in `precedent_found` (decision q11; §6).
- **Q4 — `validate` with `observe` and `graph.enabled` off.** A warning (decision q12; §8).

## Next step

A human reviews and approves this spec (`Status: proposed` → `approved`). Then `writing-plans` writes
`docs/plans/YYYY-MM-DD-knowledge-graph-k4.md`. The plan uses `security-and-hardening` if it touches `agents.py` or
`brief.py`.
