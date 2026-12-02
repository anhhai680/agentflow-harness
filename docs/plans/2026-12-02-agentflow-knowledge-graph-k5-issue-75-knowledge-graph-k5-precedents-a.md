# Knowledge graph K5 (precedents, auto mode) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `autonomy.precedent: auto`. When K4 accepts a precedent for every question of a set the runner may answer, the runner answers that set from the precedents. It records the answer, cites it in the spec and the PR body, never lets the ramp auto-approve that phase, and `validate` guards the mode.

**Architecture:** The pure rules go in `precedent.py`: settling, the applied lines, the citation text and the evidence count. `autonomy.runner_settles` and `Resolver.take_over` act on them at K4's two raise sites, which are unchanged. Each "did a person answer" check reads a new `MACHINE_BY = (AUTO_BY, PRECEDENT_BY)`. The citation reaches the spec through two added prompt lines and the runner's `{evidence}` value. A runner check gives one reminder turn when a citation is missing. `approval_ramp` gains `no_precedent_applied`, and `validate` gains the §7 rows.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, pytest through `uv`, ruff 0.17.4.

**Spec:** `docs/agentflow-agentflow-knowledge-graph-k5-proposal.md`. Read its sections §1–§8, Testing strategy, Boundaries and Success criteria. It builds on K4 (`docs/agentflow-agentflow-knowledge-graph-k4-proposal.md`, the `precedent.py` and `precedent_lane.py` already on `main`).

## Global Constraints

- `PRECEDENT_MODES = ("off", "observe", "auto")`.
- `off` and `observe` stay byte-identical to K4: the same events and fields, inbox text, PR body and `explain` output. Every new event field and PR or approval section appears only when it has content.
- No new config key. `autonomy.precedent` stays in `config_edit._PROTECTED_KEYS`.
- `PRECEDENT_BY = "precedent"` and `MACHINE_BY = (AUTO_BY, PRECEDENT_BY)` (in `autonomy.py`). A precedent answer is model trust. It is never counted in `questions_to_human`, never records `precedent_agreed`, and never becomes a precedent (graph `answer` nodes come only from `by not in MACHINE_BY`).
- `PRECEDENT_MIN_OBSERVED = 20` and `PRECEDENT_MIN_AGREEMENT = 0.9` (in `precedent.py`).
- Notification copy: `took precedent answer(s) q1=B (docs/x.md:212) in <key>; the decisions are recorded`.
- Applied block, first line `Applied precedent: option <X>, <cite>`, then `> <quote>`, under the question and before `Answer:`.
- Spec heading `**Resolved (YYYY-MM-DD, from a precedent)**`, with each line ending `(precedent: docs/x.md:212)` or `(precedent: run <run-id>, answered <date>)`.
- PR line: `` - `<key>` <qid> (option <key>): <question> → <label>, from <cite> ``. The model text goes through `clean_fact`.
- validate copy:
  - error `precedent: auto needs a person to review every PR; ci.auto_merge lists <lanes>`;
  - warning `precedent: auto has <n> observed question(s) at <r>% agreement; run observe until it has 20 at 90%`.
- Engine prompt edits only **add** lines, so `pack_fix.py` needs no `Retired` entry. Do not touch `agents.py`, `brief.py`, `pack_fix.py`, `.agentflow/**` or `agentflow/tests/fixtures/explain/*.txt`.
- Test command: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/<file> --import-mode=prepend -q`. Lint: `uvx ruff@0.17.4 check .` must print `All checks passed!`. `bin/agentflow validate` must print `0 warnings`.

## Review Focus

1. **A set with a person's written answer and an accepted precedent on the same question.** `take_over` reads `_given` (a person's answer in `questions.md`). That answer must win, and the question must not be counted as applied. Test it in Task 4.
2. **A precedent whose `precedent_found` came before a re-raise of the same key.** `current_found` must be read since the last raise only, and a stale accepted verdict must not settle a new set. Test it in Task 4.
3. **An `answered_file` checkpoint settled by a precedent.** `_answered_file` must not call `record_agreement` when the latest `hitl_answered` on the key is `by` in `MACHINE_BY`, and the applied block must reach `questions.md`. Test it in Task 2 and Task 4.
4. **A run with a precedent answer, finished, and then read by the graph build.** `graph_runs` must not turn a `by: "precedent"` answer into a human `answer` node, which would be a chain of precedents. Test it in Task 2.
5. **A cite or quote that holds markdown, a newline or a backtick.** The PR line and the approval page must use `clean_fact`, and the applied block the already-checked `cite`/`quote` from `precedent_found`, so model text cannot open a new section. Test it in Task 7.

---

## File Structure

There is no new module. Each change lands in the file that owns that behaviour today:

| File | Change |
|---|---|
| `agentflow/precedent.py` | Pure K5 rules: `verdicts_of`, `settles_in_auto`, `applied_lines`, `applied_blocks`, `applied_events`, `cite_source`, `cite_tag`, `cite_needle`, `applied_notice`, `evidence`, `evidence_warning`, plus the two constants |
| `agentflow/autonomy.py` | `PRECEDENT_BY`, `MACHINE_BY`, `asks_ignoring_recommended`, the `auto` branch of `runner_settles`, precedent answering in `take_over`, `asked_again` |
| `agentflow/hitl.py` | `answer(..., precedents=None)`, `write_applied`, the agreement skip |
| `agentflow/flow_control.py` | `_answered_file`: the agreement skip and the applied blocks |
| `agentflow/precedent_lane.py` | `_looks` accepts `auto` |
| `agentflow/lanes.py` | `_answered_by_runner` wording, and the citation check with one reminder turn |
| `agentflow/feature_lane.py` | `_record_one` evidence, `_runner_decisions` filter, the "Precedents applied" PR section |
| `agentflow/pipeline.py` | `approval_text`: the applied precedents and "citation missing from the spec" |
| `agentflow/approval_ramp.py` | The `no_precedent_applied` check, in `auto` only |
| `agentflow/signals.py` | `precedents_applied`, and `questions_to_human` excluding precedent answers |
| `agentflow/config.py` | `PRECEDENT_MODES` and the §7 validate rows |
| `agentflow/graph_runs.py`, `doubt.py`, `activity.py`, `inbox_view.py`, `dashboard_ui/inbox.js` | `MACHINE_BY` and the precedent wording |
| `agentflow/prompts/spec_apply.md`, `record_decision.md` | One added line each |
| Docs | Playbook §7/§14/§15/§18, `ARCHITECTURES.md`, `CLAUDE.md` K5 paragraph, `CHANGELOG.md`, version 3.30 → 3.31 |

No security-overlay path (`guards.py`, `agents.py`, `config_trust.py`, `safeio.py`, `workspace.py`, `pack.py`, `layers.py`, `detect.py`, `init.py`, `pack_fix.py`, `brief.py`, `vuln.py`, `intake.py`) is modified. The security checks below cover the model text that crosses into the spec, the PR body, the inbox and the approval page.

---

### Task 1: The pure rules in `precedent.py`

**Files:**
- Modify: `agentflow/precedent.py` (append after `agreements`, ~line 340; constants beside `CITE_MAX` ~line 299)
- Test: `agentflow/tests/test_precedent.py`

**Depends on:** none

**Interfaces:**
- Consumes: the existing `Verdict(verdict, node, option, why)`, `current_found(events, key)`, `citation(c)`, `_last_index`, `_after`, `ANSWERED`.
- Produces:
  - `PRECEDENT_MIN_OBSERVED: int = 20`, `PRECEDENT_MIN_AGREEMENT: float = 0.9`
  - `verdicts_of(found: dict | None) -> dict[str, Verdict]`: maps a question id to its verdict, built from the `precedent_found` entries (`question`, `verdict`, `proposed.node`, `proposed.option`, `why`). Returns `{}` for `None` or a found event with `error`.
  - `settles_in_auto(questions: list[dict], verdicts: Mapping[str, Verdict], recommended: Mapping[str, str] | None, answer_recommended: bool, human_kinds: tuple[str, ...]) -> dict[str, str] | None` (the spec's signature): it returns the answers, or `None` when the runner may not answer the whole set.
  - `applied_lines(option: str, cite: str, quoted: str) -> list[str]`, which returns `[f"Applied precedent: option {option}, {cite}", f"> {quoted}"]`.
  - `applied_events(events: list[dict], key: str) -> list[dict]`: the `precedent_applied` payloads on `key` since the last `hitl_raised` on it (all keys when `key` is `""`).
  - `applied_blocks(events: list[dict], key: str) -> dict[str, list[str]]`: question id → `applied_lines(...)` built from `applied_events`.
  - `cite_source(cite: str) -> str`: `"previously decided at docs/x.md:212"` → `"docs/x.md:212"`, and `"run R, answered D"` stays as it is.
  - `cite_tag(cite: str) -> str`, which returns `f"(precedent: {cite_source(cite)})"`.
  - `cite_needle(cite: str) -> str`: `"docs/x.md:212"`, or the run id alone.
  - `applied_notice(key: str, applied: Sequence[tuple[str, str, str]], recommended: Mapping[str, str]) -> str`: `applied` holds `(qid, option, source)`.
  - `evidence(logs: Iterable[list[dict]]) -> tuple[int, float]`: the count of `precedent_agreed` events and the share with `agreed: true`. The rate is 0.0 when the count is 0.
  - `evidence_warning(n: int, rate: float) -> str | None`: `None` when `n >= 20 and rate >= 0.9`.

- [x] **Step 1: Write the failing tests**

```python
def test_settles_in_auto_takes_accepted_over_recommended():
    qs = [{"id": "q1", "kind": "spec_gap"}, {"id": "q2", "kind": "ambiguity"}]
    v = {"q1": Verdict("accepted", "n1", "B", "")}
    assert settles_in_auto(qs, v, {"q1": "A", "q2": "A"}, True, ("boundary",)) == {"q1": "B", "q2": "A"}

def test_settles_in_auto_needs_every_question_covered():
    qs = [{"id": "q1", "kind": "spec_gap"}, {"id": "q2", "kind": "spec_gap"}]
    v = {"q1": Verdict("accepted", "n1", "B", "")}
    assert settles_in_auto(qs, v, {"q1": "A", "q2": "A"}, False, ("boundary",)) is None
    assert settles_in_auto(qs, v, None, True, ("boundary",)) is None

def test_settles_in_auto_refuses_a_reserved_kind():
    qs = [{"id": "q1", "kind": "boundary"}]
    assert settles_in_auto(qs, {"q1": Verdict("accepted", "n", "B", "")}, {"q1": "A"}, True, ("boundary",)) is None

def test_settles_in_auto_ignores_rejected_and_none_verdicts():
    qs = [{"id": "q1", "kind": "spec_gap"}]
    for word in ("rejected", "none"):
        assert settles_in_auto(qs, {"q1": Verdict(word, "n", "B", "")}, None, False, ()) is None

def test_settles_in_auto_whole_set_from_precedents_without_answer_recommended():
    qs = [{"id": "q1", "kind": "spec_gap"}]
    assert settles_in_auto(qs, {"q1": Verdict("accepted", "n", "C", "")}, None, False, ("boundary",)) == {"q1": "C"}

def test_cite_source_tag_and_needle():
    assert cite_source("previously decided at docs/x.md:212") == "docs/x.md:212"
    assert cite_tag("previously decided at docs/x.md:212") == "(precedent: docs/x.md:212)"
    assert cite_tag("run 20261101-0101-feature-a, answered 2026-11-01") == "(precedent: run 20261101-0101-feature-a, answered 2026-11-01)"
    assert cite_needle("previously decided at docs/x.md:212") == "docs/x.md:212"
    assert cite_needle("run 20261101-0101-feature-a, answered 2026-11-01") == "20261101-0101-feature-a"

def test_applied_notice_copy():
    assert applied_notice("define/x", [("q1", "B", "docs/x.md:212")], {}) == \
        "took precedent answer(s) q1=B (docs/x.md:212) in define/x; the decisions are recorded"
    assert applied_notice("define/x", [("q1", "B", "docs/x.md:212")], {"q2": "A"}) == \
        "took precedent answer(s) q1=B (docs/x.md:212) and the recommended answer(s) q2=A in define/x; the decisions are recorded"

def test_applied_blocks_reads_since_the_last_raise():
    ev = [{"type": "precedent_applied", "key": "k", "question": "q1", "option": "A", "cite": "c0", "quote": "old"},
          {"type": "hitl_raised", "key": "k"},
          {"type": "precedent_applied", "key": "k", "question": "q1", "option": "B", "cite": "previously decided at d.md:3", "quote": "use B"}]
    assert applied_blocks(ev, "k") == {"q1": ["Applied precedent: option B, previously decided at d.md:3", "> use B"]}

def test_verdicts_of_rebuilds_and_skips_errors():
    found = {"key": "k", "entries": [{"question": "q1", "verdict": "accepted", "proposed": {"node": "n", "option": "B"}, "why": "w"}]}
    assert verdicts_of(found) == {"q1": Verdict("accepted", "n", "B", "w")}
    assert verdicts_of({"key": "k", "entries": [], "error": "x"}) == {}
    assert verdicts_of(None) == {}

def test_evidence_and_warning():
    logs = [[{"type": "precedent_agreed", "agreed": True}] * 18 + [{"type": "precedent_agreed", "agreed": False}] * 2]
    assert evidence(logs) == (20, 0.9)
    assert evidence_warning(20, 0.9) is None
    assert evidence_warning(3, 2 / 3) == \
        "precedent: auto has 3 observed question(s) at 66% agreement; run observe until it has 20 at 90%"
    assert evidence([]) == (0, 0.0)
    assert evidence_warning(0, 0.0) == \
        "precedent: auto has 0 observed question(s) at 0% agreement; run observe until it has 20 at 90%"
```

- [x] **Step 2: Run it and see it fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_precedent.py --import-mode=prepend -q`
Expected: FAIL with ImportError on `settles_in_auto`.

- [x] **Step 3: Implement the functions and constants listed under Interfaces in `agentflow/precedent.py`**

- Pure functions only: no file, no clock, no import of `autonomy` (autonomy imports precedent).
- `settles_in_auto`:
  - return `None` if any question's `kind` is in `human_kinds`;
  - for each question, use the accepted verdict's `option`, else `recommended[qid]` when `answer_recommended` and `recommended` is not `None`, else return `None`.
- `evidence_warning` writes `r` as `int(rate * 100)` (floor).
- `cite_needle` takes the run id as the second token of a `run <id>, answered <d>` cite, with the comma dropped.

- [x] **Step 4: Run it and see it pass**

Run the same command. Expected: all pass.

- [x] **Step 5: Lint and commit**

Run: `uvx ruff@0.17.4 check .` and expect `All checks passed!`. Then commit `agentflow/precedent.py` and `agentflow/tests/test_precedent.py`.

---

### Task 2: `PRECEDENT_BY` / `MACHINE_BY` and every "did a person answer" reader

**Files:**
- Modify:
  - `agentflow/autonomy.py:61` (constants) and `:278` (`asked_again`)
  - `agentflow/hitl.py:971-1006` (`answer`)
  - `agentflow/flow_control.py:717-743` (`_answered_file`, the agreement call at ~733)
  - `agentflow/graph_runs.py:137`
  - `agentflow/doubt.py:351` (`answered_boundary`)
  - `agentflow/feature_lane.py:1605` (`_runner_decisions`)
  - `agentflow/lanes.py:2079,2102` (`_answered_by_runner` and its sentence)
  - `agentflow/signals.py:185,432` (`_questions_to_human`) and the `out.update` near 670
  - `agentflow/activity.py:121`, `agentflow/inbox_view.py:225`, `agentflow/dashboard_ui/inbox.js:160`
- Test: `test_autonomy.py`, `test_hitl.py`, `test_graph_context.py`, `test_doubt.py`, `test_signals.py`, `test_activity.py`, `test_inbox_view.py`, `test_dashboard_js.py`

**Depends on:** none

**Interfaces:**
- Produces:
  - `autonomy.PRECEDENT_BY = "precedent"` and `autonomy.MACHINE_BY = (AUTO_BY, PRECEDENT_BY)`.
  - `hitl.answer(run, key, answers, by, record=False, precedents: Sequence[str] | None = None)`: adds `precedents=list(precedents)` to `hitl_answered` only when `precedents` is truthy.
  - `hitl.write_applied(path: Path, blocks: Mapping[str, list[str]]) -> None` (used by Tasks 4 and 5): in each `## <qid>` section of `blocks`, it inserts the lines before that section's `Answer:` line. It drops any K4 `Precedent: option` line in the section, with the `> ` and `Model's reason` lines that follow it. It does nothing if `Applied precedent:` is already in the section, and it writes through the same safe writer `write_answers` uses.
  - signal `precedents_applied` (direction `"higher"`, count family): the number of `precedent_applied` events. The key is emitted only when > 0.
- Readers that change from `== AUTO_BY`/`== "runner"` to `in MACHINE_BY`: `asked_again`, `hitl.answer`'s `record_agreement` guard, `graph_runs` `by_runner`, `doubt.answered_boundary`, `_runner_decisions` (still listing only `AUTO_BY` decisions; precedent ones go to Task 7's section), `signals._questions_to_human`, `inbox_view._recent`.
- `_answered_file`: call `record_agreement` only when the latest `hitl_answered` on the key has `by not in MACHINE_BY`.

- [x] **Step 1: Write the failing tests**
  - `test_hitl.py::test_answer_by_precedent_records_no_agreement_and_lists_precedents`: `answer(run, k, {"q1": "B"}, by="precedent", precedents=["q1"])` emits `hitl_answered` with `by == "precedent"` and `precedents == ["q1"]`, and no `precedent_agreed` event.
  - `test_hitl.py::test_answer_by_person_has_no_precedents_field`: the payload keys are equal to K4's (no `precedents`).
  - `test_hitl.py::test_write_applied_inserts_before_answer_and_drops_proposal`: an inbox with `Precedent: option B, ...` / `> q` / `Model's reason ...` lines, after `write_applied(p, {"q1": [...]})`, holds `Applied precedent:` before `Answer:` and no `Precedent: option`. A second call leaves the file unchanged.
  - `test_autonomy.py::test_asked_again_counts_a_precedent_answer`: a re-raise after `hitl_answered by="precedent"` gives `asked_again` true.
  - `test_doubt.py::test_answered_boundary_ignores_precedent`: `answered_boundary` is false for `by="precedent"`.
  - Graph-runs test `test_precedent_answer_is_not_a_human_answer_node` (Review Focus 4): a terminal log with `hitl_answered by="precedent"` yields no human-trust `answer` node.
  - `test_signals.py::test_precedent_answers_are_not_questions_to_human` and `test_precedents_applied_counted`: two `precedent_applied` events give `precedents_applied == 2`, and a log without them has no `precedents_applied` key.
  - `test_activity.py::test_precedent_answer_wording`: `by="precedent"` reads "A precedent answered …".
  - `test_inbox_view.py::test_recent_skips_precedent_answers`.
  - `test_dashboard_js.py` case: `inbox.js` renders `"from a precedent"` for `by: "precedent"`.
  - `test_flow_control`/`test_pipeline` case `test_answered_file_checkpoint_skips_agreement_after_precedent` (Review Focus 3): an `answered_file` key whose last `hitl_answered` is `by="precedent"` clears without a `precedent_agreed` event.

- [x] **Step 2: Run each file and see the new tests fail**

Run, one file per call:
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_hitl.py --import-mode=prepend -q`
- the same command with `test_autonomy.py`, `test_doubt.py`, `test_signals.py`, `test_activity.py`, `test_inbox_view.py`, `test_dashboard_js.py`, `test_graph_context.py` and `test_pipeline.py`

Expected: the new cases FAIL.

- [x] **Step 3: Implement the constants, `answer`'s `precedents` parameter, `write_applied`, the `MACHINE_BY` readers, the signal and the wordings listed under Interfaces**

`lanes._answered_by_runner` keeps its name. Its sentence at 2079 says "The runner took a precedent's answer…" when the latest `hitl_answered` on the key is `by == PRECEDENT_BY`.

- [x] **Step 4: Run every file from Step 2 and see it pass**

- [x] **Step 5: Lint and commit**

---

### Task 3: The mode in `config.py` and validate's §7 rows

**Files:**
- Modify: `agentflow/config.py:66` (`PRECEDENT_MODES`) and `:3470-3476` (the precedent block in the validator)
- Modify: `docs/agentflow-playbook.md` §14 (the `autonomy.precedent` line)
- Test: `agentflow/tests/test_config.py`, `agentflow/tests/test_config_edit.py`

**Depends on:** Task 1

**Interfaces:**
- Consumes: `precedent.evidence`, `precedent.evidence_warning`, `retro.finished_runs(repo, None)` (retro.py:144) (imported inside the function; `retro` imports config). Reading every finished run's `events.jsonl` happens there. An unreadable log is skipped, and with no state dir the count is 0.
- Produces: the validate rows.
  1. A value outside `PRECEDENT_MODES` is an error naming `off`, `observe` and `auto`. Keep the bare-`off` YAML-boolean hint.
  2. `auto` with a non-empty `ci.auto_merge` is the error `precedent: auto needs a person to review every PR; ci.auto_merge lists <lanes>`, where `<lanes>` is `", ".join(lanes)`.
  3. `auto` or `observe` with `graph.enabled` false is the warning `precedent: <mode> has nothing to read while graph.enabled is false`. The `observe` text stays byte-identical.
  4. `auto` with too little evidence gives the `evidence_warning` text.

- [x] **Step 1: Write the failing tests**
  - `test_config.py::test_precedent_rejects_unknown_mode_naming_all_three`: `precedent: sometimes` gives an error containing `off`, `observe` and `auto`.
  - `test_config.py::test_precedent_auto_with_auto_merge_is_an_error`: `auto` with `ci.auto_merge: [bug]` gives exactly `precedent: auto needs a person to review every PR; ci.auto_merge lists bug`.
  - `test_config.py::test_precedent_auto_graph_off_warns`: the warning names `auto`.
  - `test_config.py::test_precedent_auto_evidence_warning_counts_finished_runs`: write two finished run logs with 3 `precedent_agreed` events (2 agreed) in the test state dir. Expect `precedent: auto has 3 observed question(s) at 66% agreement; run observe until it has 20 at 90%`. A garbage `events.jsonl` in a third run is skipped.
  - `test_config.py::test_precedent_auto_evidence_met_no_warning`: 20 agreed events give no evidence warning.
  - `test_config.py::test_precedent_observe_unchanged`: the `observe` + graph-off warning is the K4 string.
  - `test_config_edit.py::test_settings_cannot_set_precedent_auto`: `propose` (or the save path) with `autonomy.precedent: auto` is refused as a protected key.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py --import-mode=prepend -q`, then the same command with `agentflow/tests/test_config_edit.py`.

- [x] **Step 3: Implement the four rows listed under Interfaces and set `PRECEDENT_MODES = ("off", "observe", "auto")`**

Count the evidence only when the mode is `auto`, so `observe` and `off` packs read no run logs. Update the playbook §14 `autonomy.precedent` line to read "`off`, `observe` or `auto` (K5: answers a set from accepted precedents; refused with `ci.auto_merge`; warns until 20 observed at 90%)".

- [x] **Step 4: Run both files and see them pass. Run `bin/agentflow validate` and expect `0 warnings`.**

- [x] **Step 5: Lint and commit**

---

### Task 4: Settling and answering in `auto`

**Files:**
- Modify:
  - `agentflow/autonomy.py`: `eligible` (238) and `runner_settles` (285)
  - `agentflow/autonomy.py` `Resolver.take_over` (357-386)
  - `agentflow/precedent_lane.py:139` (`_looks`)
  - `agentflow/flow_control.py:717-743` (the applied blocks into `questions.md`)
- Test: `agentflow/tests/test_precedent_lane.py`, `agentflow/tests/test_autonomy.py`

**Depends on:** Task 1, Task 2, Task 3

**Interfaces:**
- Consumes:
  - from Task 1: `verdicts_of`, `settles_in_auto`, `applied_lines`, `applied_blocks`, `cite_source`, `applied_notice`, and K4's `current_found`;
  - from Task 2: `PRECEDENT_BY`, `hitl.answer(..., precedents=)`, `hitl.write_applied`.
- Produces:
  - `autonomy.asks_ignoring_recommended(cfg, run, kind, key, questions) -> bool`: `eligible`'s rule without its `answer_recommended` clause (not a resolver or reconcile key, not a human checkpoint key, and no kind in `human_kinds(cfg)`). `eligible` calls it, so `eligible` behaves exactly as before.
  - `runner_settles`, in `auto` with an accepted precedent in the key's `current_found`: it returns true only when `asks_ignoring_recommended(...)` holds, `asked_again` is false, and `settles_in_auto(questions, verdicts_of(found), recommended_answers(questions), cfg.autonomy answer_recommended, human_kinds(cfg))` is not `None`. Otherwise it returns false (held for a person, as in `observe`). With no accepted precedent the `auto` branch is today's rule.
  - `take_over` in `auto`:
    - Answers: `_given` first (a person's text wins and is not applied, per Review Focus 1), then the accepted options, then the recommended options.
    - It emits one `precedent_applied{key, question, node, option, cite, quote}` per applied question. Each value is copied from the checked `precedent_found` entry, never from the verdict's `why`.
    - It writes the applied blocks into `run.inbox_path(key)` with `write_applied`.
    - It calls `hitl.answer(run, key, answers, by=PRECEDENT_BY, precedents=[...])`.
    - It notifies `applied_notice(key, [(qid, option, cite_source(cite))...], recommended_taken)`.
    - When nothing is applied, it is today's `AUTO_BY` path unchanged.
  - `_looks`: accepts `cfg.autonomy.get("precedent") in ("observe", "auto")`.
  - `_answered_file`: calls `write_applied(run.questions_path(), applied_blocks(events, key))` before `write_answers`.

- [x] **Step 1: Write the failing tests**

Drive these through the fake agent the way K4's `test_precedent_lane.py` cases do:
- `test_auto_answers_set_from_precedent`: a `needs_human` result with one `spec_gap` question and an accepted precedent.
  - Events: `precedent_found`, then `precedent_applied` (`question q1`, `option B`, cite `previously decided at docs/x.md:212`), then `hitl_answered` with `by == "precedent"` and `precedents == ["q1"]`.
  - There is no `precedent_agreed` event.
  - The inbox holds `Applied precedent: option B, previously decided at docs/x.md:212` before `Answer:`.
  - The notification is `took precedent answer(s) q1=B (docs/x.md:212) in <key>; the decisions are recorded`.
- `test_auto_mixed_set_takes_recommended_for_the_rest`: q1 has an accepted precedent and q2 a recommended `A` with `answer_recommended: true`. The answers are `{"q1": "B", "q2": "A"}`, with one `precedent_applied`.
- `test_auto_boundary_question_goes_to_a_person`: the set holds a `boundary` question, so there is a `hitl_raised`, no `hitl_answered`, and the inbox shows K4's `Precedent:` lines.
- `test_auto_partial_cover_without_answer_recommended_goes_to_a_person`.
- `test_auto_rejected_or_none_verdict_goes_to_a_person`: model-only matches.
- `test_auto_asked_again_goes_to_a_person`.
- `test_auto_stale_found_before_reraise_is_ignored` (Review Focus 2).
- `test_auto_person_written_answer_wins_over_precedent` (Review Focus 1): for a checkpoint, `_given` has `q1: C`. The answer is `C` and no `precedent_applied` is emitted for q1.
- `test_auto_answered_file_checkpoint_writes_applied_block_into_questions_md` (Review Focus 3).
- `test_observe_unchanged_by_k5`: an `observe` run's event types and payload keys are equal to the K4 baseline, with no `precedent_applied` and no `precedents` field.
- `test_autonomy.py::test_eligible_unchanged`: the existing `eligible` truth table still holds.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_precedent_lane.py --import-mode=prepend -q`, then the same command with `agentflow/tests/test_autonomy.py`.

- [x] **Step 3: Implement `asks_ignoring_recommended`, the `auto` branch of `runner_settles`, the `take_over` path, `_looks` and `_answered_file` as listed under Interfaces**

**Security check:**
- `option` must be one of the question's option keys. The K4 dispose step already checked it, so re-assert it before the answer and skip the question if it is not.
- `cite` and `quote` come only from the `precedent_found` entry, which K4 bounded with `CITE_MAX`/`OPTION_MAX`. The model's `why` never reaches the applied block, the event or the notification.

- [x] **Step 4: Run both files and see them pass**

- [x] **Step 5: Lint and commit**

---

### Task 5: The citation in the spec

**Files:**
- Modify:
  - `agentflow/prompts/spec_apply.md` (add one line after line 4)
  - `agentflow/prompts/record_decision.md` (add one line after line 9)
  - `agentflow/feature_lane.py:1306` (`_record_one`'s `extra["evidence"]`)
  - `agentflow/lanes.py`: the citation check after a valid `done` result and before the gates (~1085-1116), reusing the reminder pattern at 1074-1077
- Test: `agentflow/tests/test_feature_lane.py`, `agentflow/tests/test_precedent_lane.py`

**Depends on:** Task 4

**Interfaces:**
- Consumes: `precedent.applied_events`, `cite_tag`, `cite_needle`.
- Produces:
  - The `spec_apply.md` line, exactly: `A question the runner answered from a precedent (its inbox shows "Applied precedent:") is filed under a \`**Resolved (YYYY-MM-DD, from a precedent)**\` heading instead, and its line ends with the citation, as \`(precedent: docs/x.md:212)\` or \`(precedent: run <run-id>, answered <date>)\`.`
  - The `record_decision.md` line, exactly: `If the evidence ends with a \`(precedent: …)\` citation, use the heading \`**Resolved (YYYY-MM-DD, from a precedent)**\` and end the decision's line with that citation, as it is.`
  - `_record_one`: for a question with a `precedent_applied` event on its key, `extra["evidence"]` gains `" " + cite_tag(cite)`.
  - `Executor._citations_due(sr) -> list[str]` (lanes.py, private): the needles of the applied precedents the step must cite. It is empty unless the step's result is `done` and the step changed the spec file (`ctx.values["spec"]`). A `<key>/record-<qid>` step checks only its own question, and any other step checks the phase's `applied_events`.
  - `Executor._missing_citations(sr) -> list[str]`: the needles not found in the spec's added lines (`git diff` of the step against its start).
  - A missing citation on the first try gives one `result_reminded` (error `citation missing from the spec: <needles>`) and a reminder turn naming them. On the second try the step goes on (q7). There is no new event type.

- [x] **Step 1: Write the failing tests**
  - `test_feature_lane.py::test_record_step_evidence_carries_precedent_citation`: the rendered `record_decision` prompt contains `(precedent: docs/x.md:212)` in its Evidence line.
  - `test_feature_lane.py::test_record_step_evidence_unchanged_without_precedent`: the evidence equals K4's string.
  - `test_precedent_lane.py::test_citation_missing_gets_one_reminder_then_goes_on`: the fake agent's spec edit lacks `docs/x.md:212`. The events show exactly one `result_reminded` whose error starts with `citation missing from the spec`, the second turn still lacks it, and the step finishes `done`.
  - `test_precedent_lane.py::test_citation_present_no_reminder`.
  - `test_precedent_lane.py::test_spec_apply_prompt_has_precedent_line`: the engine `spec_apply.md` contains `from a precedent` and `(precedent: `.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_lane.py --import-mode=prepend -q`, then the same command with `agentflow/tests/test_precedent_lane.py`.

- [x] **Step 3: Add the two prompt lines and implement `_record_one`'s evidence, `_citations_due`, `_missing_citations` and the single reminder**

**Security check:**
- The citation text written into `{evidence}` is `cite_tag(cite)` of the K4-checked `cite` only.
- The needle check is a plain substring test on the diff text: no regex is built from model text.
- The reminder prompt quotes the needles inside backticks after `clean_fact`.

- [x] **Step 4: Run both files and see them pass. Also run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_explain_golden.py --import-mode=prepend -q`, which must pass with the goldens untouched.**

- [x] **Step 5: Lint and commit**

---

### Task 6: The ramp check and the approval page

**Files:**
- Modify: `agentflow/approval_ramp.py:32,82` (`CHECKS`, `verdict`)
- Modify: `agentflow/pipeline.py:1139-1177` (`approval_text`)
- Test: `agentflow/tests/test_approval_ramp.py`, `agentflow/tests/test_pipeline.py`

**Depends on:** Task 4, Task 5

**Interfaces:**
- Consumes: `precedent.applied_events`, `cite_needle`, `cite_source`, `hitl.clean_fact` (hitl.py:148).
- Produces:
  - `approval_ramp.checks(cfg) -> tuple[str, ...]`: `CHECKS + ("no_precedent_applied",)` in `auto`, and `CHECKS` otherwise. `verdict` uses it, and `no_precedent_applied` holds when the phase has no `precedent_applied` event.
  - `approval_text`: when the phase has at least one applied precedent, it adds a section `Precedents applied:` with one line per event, `` - `<key>` <qid> (option <X>): <question> → <label>, from <cite_source> ``. When a needle is absent from the spec file at the phase's head, it adds ` — citation missing from the spec`. With none, the text is byte-identical.

- [ ] **Step 1: Write the failing tests**
  - `test_approval_ramp.py::test_auto_never_ramps_a_phase_with_a_precedent`: in `auto`, with all other checks held and one `precedent_applied` in the phase, the verdict fails on `no_precedent_applied`.
  - `test_approval_ramp.py::test_observe_checks_unchanged`: in `observe`, the CHECKS tuple and the verdict match K4.
  - `test_pipeline.py::test_approval_page_lists_applied_precedents`.
  - `test_pipeline.py::test_approval_page_marks_citation_missing`.
  - `test_pipeline.py::test_approval_page_unchanged_without_precedents`.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_approval_ramp.py --import-mode=prepend -q`, then the same command with `agentflow/tests/test_pipeline.py`.

- [ ] **Step 3: Implement `checks(cfg)`, the `verdict` change and the `approval_text` section as listed under Interfaces**

- [ ] **Step 4: Run both files and see them pass**

- [ ] **Step 5: Lint and commit**

---

### Task 7: The PR body and the scorecard

**Files:**
- Modify: `agentflow/feature_lane.py:1826-1846` (the PR body parts)
- Modify: `agentflow/scorecard.py`, only if its signal list is explicit
- Test: `agentflow/tests/test_feature_lane.py`, `agentflow/tests/test_scorecard.py`

**Depends on:** Task 2, Task 4

**Interfaces:**
- Consumes: `precedent.applied_events(events, "")`, `cite_source`, `clean_fact`, and the question text and option label from the run's questions (the inbox file's parsed questions, or the `hitl_raised` payload).
- Produces: `feature_lane._precedent_lines(events) -> list[str]`, one `` - `<key>` <qid> (option <X>): <question> → <label>, from <cite_source> `` per event, with the question, label and cite cleaned by `clean_fact`. The PR body adds `_section("Precedents applied", lines)` right after "Decisions the runner took", only when `lines` is non-empty, the way the sync section is added.

- [ ] **Step 1: Write the failing tests**
  - `test_feature_lane.py::test_pr_body_lists_precedents_applied`: the body holds `## Precedents applied` and the exact line for q1.
  - `test_feature_lane.py::test_pr_body_unchanged_without_precedents`: there is no `Precedents applied` heading, and the text after `"## Decisions the runner took\n\n"` is the K4 value.
  - `test_feature_lane.py::test_pr_precedent_line_cleans_model_text` (Review Focus 5): a question with `"\n## Injected"` and a backtick label renders on one line with no new heading.
  - `test_scorecard.py::test_precedents_applied_signal_compared`: `precedents_applied` appears in the comparison when present.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_lane.py --import-mode=prepend -q`, then the same command with `agentflow/tests/test_scorecard.py`.

- [ ] **Step 3: Implement `_precedent_lines` and the conditional section**

- [ ] **Step 4: Run both files and see them pass**

- [ ] **Step 5: Lint and commit**

---

### Task 8: Docs, changelog and the version bump

**Files:**
- Modify:
  - `docs/agentflow-playbook.md` §7 (HITL: auto answers), §15 (signals: `precedents_applied`) and §18 "Precedents" (the `auto` mode, the citation, no chain, the ramp, validate)
  - `ARCHITECTURES.md` §7 (HITL), with one line on `precedent_applied`
  - `CLAUDE.md` (a K5 paragraph after K4's)
  - `CHANGELOG.md`
  - `pyproject.toml:7`
  - `agentflow/pack.py` (`ENGINE_VERSION`)
- Test: `agentflow/tests/test_packaging.py`

**Depends on:** Task 1, Task 2, Task 3, Task 4, Task 5, Task 6, Task 7

**Interfaces:** none (docs and release).

- [ ] **Step 1: Write the docs listed under Files**

Find each section with `grep -n '^## '` and edit only the sections named. The CLAUDE.md K5 paragraph says:
- `autonomy.precedent: auto` reuses K4's sites;
- `runner_settles` settles a whole set with `settles_in_auto`;
- `take_over` emits `precedent_applied` and answers `by: "precedent"` (`MACHINE_BY`);
- the citation goes to the spec with one reminder turn;
- the PR has a "Precedents applied" list;
- the ramp has a `no_precedent_applied` check;
- `validate` has the auto-merge error and the evidence warning.

- [ ] **Step 2: Add one `Added` line under `## [Unreleased]` in `CHANGELOG.md`**

The line: "Knowledge graph K5: `autonomy.precedent: auto` answers a question set from accepted precedents, cites them in the spec and the PR body, and never lets the approval ramp auto-approve that phase; `validate` refuses it with `ci.auto_merge` and warns until 20 observed questions agree at 90%."

- [ ] **Step 3: Bump the version 3.30 → 3.31**

Set it in `pyproject.toml` `[project] version` and in `agentflow/pack.py` `ENGINE_VERSION`. Rename `## [Unreleased]` to `## [3.31] - <today>` and add a fresh empty `## [Unreleased]` above it. If `main` has moved past 3.30 by then, bump past `main`'s version instead.

- [ ] **Step 4: Verify**

Run:
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q`, expecting it to pass;
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py --import-mode=prepend -q`, expecting it to pass;
- `bin/agentflow validate`, expecting `0 warnings`;
- `uvx ruff@0.17.4 check .`, expecting `All checks passed!`.

- [ ] **Step 5: Commit**
