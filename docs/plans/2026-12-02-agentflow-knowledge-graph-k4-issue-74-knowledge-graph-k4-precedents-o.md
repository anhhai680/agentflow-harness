# Knowledge graph K4 (precedents, observe mode) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When a run raises questions, look up earlier human decisions (doc decisions and human run answers) in the run's pinned snapshot, have a read-only `precedent_step` session propose one per question, check each proposal in a pure rule module, show only the accepted ones in the inbox, send such a set to a human, and measure how often the human agrees (`precedent_agreement`).

**Architecture:** A pure rule module `precedent.py` (candidates, verdicts, inbox lines, event rules; no file, no clock) and an `Executor` mixin `precedent_lane.py` (opens the pinned snapshot read-only, reads git and the clock, runs the session, records `precedent_found`). The two raise sites (`lanes.py` for `needs_human`, `flow_control.py` for a `questions.md` checkpoint) call the mixin just before `raise_hitl`, which passes the accepted precedents to `render_inbox`. `autonomy.runner_settles` reads the last `precedent_found` from the event log, and `hitl.answer` writes `precedent_agreed`.

**Tech Stack:** Python 3.12 stdlib + `pyyaml` (no new dependency), SQLite FTS5 through `graph_store`, pytest with `fake_agent.py`.

**Spec:** `docs/agentflow-agentflow-knowledge-graph-k4-proposal.md` (§1–§8, Testing strategy, Boundaries).

## Global Constraints

- Engine dependencies stay stdlib + `pyyaml>=6`; no new import outside the stdlib.
- No project strings in the engine: `agentflow/prompts/precedent_step.md` and both new modules pass `test_portability.py`.
- The golden files `agentflow/tests/fixtures/explain/*.txt` never change (`precedent_step` has no `phases:` entry).
- `autonomy.precedent: off` (the default) leaves events, the inbox and explain byte-identical to a run made before K4.
- No change to `agents.py` or `brief.py`, and no change to the index (extractor versions, `answer` node fields): the spec's "Ask first" items.
- Never: answer a question from a precedent; make another repository's node a candidate (never open the live store or `links.sqlite`); make a model-trust node a precedent; look for precedents on doubt findings; write an answer back into a document.
- `CANDIDATES_PER_QUESTION = 3`; search text cut to `graph_store.QUERY_TOKENS`; doc text cut to `graph_model.SECTION_TEXT_MAX`; `PRECEDENT_WHY_MAX = 200`.
- `autonomy.precedent`: `off` | `observe`, default `off`; `auto` is an error naming K5; protected (`_PROTECTED_KEYS`).
- `graph.precedent_max_age_days`: integer 1..3650, default 180, Settings graph section.
- Every config key ships with: a Settings field or `_PROTECTED_KEYS` entry, `validate` checks, a `test_config_edit.py` case, a playbook §14 line.
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!` after every task. Version bump to `3.29` in the last task (`pyproject.toml` + `pack.ENGINE_VERSION`, CHANGELOG).
- Test command form: `uv run --no-project --with pyyaml --with pytest pytest <file>[::<test>] --import-mode=prepend -q`.

## Review Focus

1. **Repository text that looks like inbox syntax.** A doc decision whose text holds a newline, `### q1 — x`, `Answer: B`, a backtick or a bidi control character must render as one `> ` line; `parse_answers` and `HEADING` read the inbox unchanged. Test: `test_inbox_block_cannot_forge_a_heading_or_an_answer` (Task 4).
2. **A checkpoint answered by editing `questions.md`** (`checkpoint_cleared by="questions.md"`, no `hitl_answered`) still records `precedent_agreed`, once, even when `agentflow answer` was used too. Test: `test_a_checkpoint_cleared_in_questions_md_records_agreement_once` (Task 5).
3. **A runner that died during the precedent session.** Resume never runs a second session for that raise: a clean tree records `precedent_found` with `error: "interrupted"` and today's path; an edited tree stops as `precedent_edit`. Test: `test_an_interrupted_session_is_compared_and_never_run_again` (Task 6).
4. **A later raise on the same key after an answered one** (a step re-run whose look found nothing, or the snapshot went missing) is settled as today, not held by the old `precedent_found`. Test: `test_an_answered_precedent_does_not_hold_a_later_raise` (Task 5).
5. **The run's changed paths cannot be read** (git fails): every doc decision is treated as absent (fail closed), run answers still count. Test: `test_unreadable_changed_paths_drop_every_doc_decision` (Task 6).

---

## File structure

| File | Responsibility | Imported by |
|---|---|---|
| `agentflow/precedent.py` (new) | Pure rules: `Candidate`, `Verdict`, `select_candidates`, `dispose`, `parse_proposals`, `quote`, `run_date`, `inbox_lines`, `held`, `reusable`, `answer_key`, `agreements`; constants. | `precedent_lane`, `autonomy` (inside the function), `hitl`, `inbox_view`, `flow_control` |
| `agentflow/precedent_lane.py` (new) | `PrecedentLane` mixin: `look_for_precedents`, retrieval from the pinned snapshot, the session call and its `precedent_edit` backstop, `precedent_found`. | `lanes.py` (`Executor`) |
| `agentflow/prompts/precedent_step.md` (new) | The session's prompt (pack-overridable by file name). | `precedent_lane` via `lanes._template` |
| `agentflow/tests/test_precedent.py`, `agentflow/tests/test_precedent_lane.py` (new) | Pure tests; fake-agent run tests on the `python` fixture pack with a pinned snapshot. | — |

---

### Task 1: The two config keys

**Depends on:** none

**Files:**
- Modify: `agentflow/config.py` (`AUTONOMY_KEYS` :64, `GraphPolicy` :460, graph loading :1781, graph validate :2969, `Validator.autonomy` :3432)
- Modify: `agentflow/config_edit.py` (`_PROTECTED_KEYS` :71, graph fields :213-216)
- Modify: `agentflow/defaults/config.yaml` (`autonomy:` block :230, `graph:` block)
- Modify: `docs/agentflow-playbook.md` §14 (two lines)
- Test: `agentflow/tests/test_config_edit.py`, `agentflow/tests/test_config.py` (or the file holding the `validate` autonomy tests; find with `grep -ln "human_question_kinds" agentflow/tests`)

**Interfaces:**
- Produces: `cfg.autonomy.get("precedent", "off")` → `"off" | "observe"`; `cfg.graph.precedent_max_age_days: int` (default 180); `config.PRECEDENT_MODES = ("off", "observe")`; `config.PRECEDENT_AGE_DAYS = (1, 3650)`.

- [x] **Step 1: Write the failing tests**
  - `test_precedent_defaults`: a pack that sets neither key loads `cfg.autonomy["precedent"] == "off"` and `cfg.graph.precedent_max_age_days == 180`.
  - `test_precedent_auto_is_an_error_naming_k5`: `autonomy.precedent: auto` → one error at `autonomy.precedent` whose text contains `K5`.
  - `test_precedent_unknown_value_is_an_error` (`"on"`, `true`, `1`) → error at `autonomy.precedent`.
  - `test_precedent_observe_with_graph_off_warns`: `observe` + `graph.enabled: false` → one warning (not an error) at `autonomy.precedent`; with `graph.enabled: true` → none.
  - `test_precedent_max_age_range`: `0`, `3651`, `true`, `"30"` → error at `graph.precedent_max_age_days`; `1` and `3650` pass.
  - `test_config_edit.py`: `test_precedent_is_protected` (the Settings save of `autonomy.precedent` is refused like other `_PROTECTED_KEYS`), `test_precedent_max_age_days_field` (the graph section lists it as `{"kind": "int", "min": 1, "max": 3650}` and a save of `90` round-trips with comments kept).

- [x] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py --import-mode=prepend -q` and the validate test file.
Expected: FAIL (unknown autonomy key, missing attribute).

- [x] **Step 3: Implement**
  - Add `"precedent"` to `AUTONOMY_KEYS`; in `Validator.autonomy` check the value is in `PRECEDENT_MODES`, with the error `"precedent must be off or observe (auto comes with K5, the knowledge graph's precedent auto mode)"` for `auto`; warn `"precedent: observe has nothing to read while graph.enabled is false"` when `observe` and not `cfg.graph.enabled`.
  - `GraphPolicy.precedent_max_age_days: int = 180`, loaded with `_optional(graph, "precedent_max_age_days", "graph", int, 180)`, range-checked beside `build_timeout_s` (bool refused).
  - `_PROTECTED_KEYS += "autonomy.precedent"`; graph field `(("graph", "precedent_max_age_days"), "Oldest run answer cited as a precedent (days)", {"kind": "int", "min": 1, "max": 3650})`.
  - `defaults/config.yaml`: `precedent: off  # off | observe: look for earlier human decisions when a run asks (K4)` under `autonomy:`; `precedent_max_age_days: 180  # a run answer older than this is never a precedent` under `graph:`.
  - Playbook §14: one line per key, values and defaults as in Global Constraints.

- [x] **Step 4: Run the tests and `bin/agentflow validate`**

Expected: tests PASS; `validate` prints `0 warnings` (this pack keeps `off`); `bin/agentflow config show --effective autonomy.precedent` shows `off` from the engine defaults; explain goldens untouched.

- [x] **Step 5: Commit** — `Add the autonomy.precedent and graph.precedent_max_age_days keys`

---

### Task 2: Candidates, verdicts and the inbox lines (`precedent.py`)

**Depends on:** none

**Files:**
- Create: `agentflow/precedent.py`
- Test: `agentflow/tests/test_precedent.py`

**Interfaces:**
- Consumes: `graph_store.Hit` (`node: Node`, `score: float`; lower score is better, the order `search` returns), `graph_model.Node` (`id, kind, name, path, line, end_line, trust, signature, text`), `graph_runs.is_run_id`, `graph_model.SECTION_TEXT_MAX`, `context_pack.SAFE_ID`.
- Produces (later tasks rely on these exact names):
  ```python
  CANDIDATES_PER_QUESTION = 3
  PRECEDENT_WHY_MAX = 200
  PRECEDENT_MARK = "/precedent"          # the session's key is f"{key}{PRECEDENT_MARK}"
  PRECEDENT_EDIT = "precedent_edit"
  REASONS = ("not_a_candidate", "not_human", "superseded", "absent", "unknown_option", "reserved_kind")

  @dataclass(frozen=True)
  class Candidate:
      node: str; kind: str            # "decision" | "answer"
      trust: str; path: str; line: int
      text: str                       # decision: its section text; answer: the question's text
      chose: str                      # answer: the option text it took (node.signature); decision: ""
      run_id: str | None; day: date | None   # answer only, from the run id prefix
      present: bool                   # decision: path unchanged since the fork commit; answer: True
      score: float

  @dataclass(frozen=True)
  class Verdict:
      verdict: str                    # "accepted" | "none" | "refused:<reason>"
      node: str | None; option: str | None
      why: str                        # cut, one line; "" unless proposed

  def run_date(run_id: str) -> date | None
  def candidate(hit: Hit, changed: Collection[str] | None) -> Candidate | None
  def select_candidates(hits: Iterable[Hit], changed: Collection[str] | None, today: date, max_age_days: int) -> list[Candidate]
  def parse_proposals(raw: object, asked: Collection[str]) -> list[dict]
  def dispose(questions: list[dict], candidates: dict[str, list[Candidate]], proposals: list[dict], human_kinds: tuple[str, ...]) -> dict[str, Verdict]
  def quote(text: str, limit: int) -> str
  def citation(c: Candidate) -> tuple[str, str]       # (first-line source, quote line body)
  def inbox_lines(option: str, cite: str, quoted: str, why: str) -> list[str]
  ```

- [x] **Step 1: Write the failing tests** (spec §2, §4, §6; Testing strategy)
  - `test_run_date`: `"20261130-0912-feature-x"` → `date(2026, 11, 30)`; `"not-a-run"`, `"20261399-0000-x"` → `None`.
  - `test_candidate_from_hits`: an `answer` hit at path `/runs/20261130-0912-feature-x`, trust `human` → `run_id`, `day`, `chose == node.signature`, `text == node.text`; a `decision` hit whose path is in `changed` → `present is False`; `changed=None` (unreadable) → every decision `present is False`; a node id or path failing `SAFE_ID` → `None`.
  - `test_select_drops_model_old_and_changed`: model-trust answer dropped; an answer with `today - day > timedelta(days=max_age_days)` dropped, exactly `max_age_days` kept; an answer whose run id fails `is_run_id` dropped; a decision with `present False` dropped; then top 3 by `(score, node)` across both kinds.
  - One test per reason, each checking `dispose(...)[qid].verdict`: `test_refused_not_a_candidate`, `test_refused_not_human`, `test_refused_superseded_by_a_doc_decision`, `test_refused_superseded_by_a_newer_run_answer` (newer = later `day`, then larger `run_id`), `test_refused_absent`, `test_refused_unknown_option`, `test_refused_reserved_kind`; the check order is the `REASONS` order (a proposal failing two checks gets the first).
  - `test_accepted` → `Verdict("accepted", node, "B", why)`; `test_null_node_is_none`; `test_question_without_proposal_is_none`.
  - `test_superseded_word_changes_nothing`: a decision whose text says `Superseded` and `~~struck~~` is still accepted.
  - `test_parse_proposals_drops_duplicates_unasked_and_cuts_why`: a second entry for `q1` dropped, `q9` (not asked) dropped, non-dict entries and a non-list `raw` → `[]`, a `why` of 500 chars with a newline → one line of at most `PRECEDENT_WHY_MAX`; a non-string `node`/`option` → treated as null.
  - `test_quote_is_one_safe_line`: text with `\n### q1 — x\nAnswer: B`, `` ` ``, `‮`, `\x00` → no newline, no Cc/Cf character, no backtick, cut to `limit`.
  - `test_inbox_lines`: decision → `["Precedent: option B, previously decided at docs/x.md:12", "> <text>", "Model's reason (model text, not a citation): <why>"]`; answer → `["Precedent: option A, run 20261130-0912-feature-x, answered 2026-11-30", '> chose: "A: keep the default"', "Model's reason (model text, not a citation): ..."]`.

- [x] **Step 2: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_precedent.py --import-mode=prepend -q`
Expected: FAIL (`ModuleNotFoundError: agentflow.precedent`).

- [x] **Step 3: Implement the signatures above in `agentflow/precedent.py`**
  - Pure: no file, no clock, never raises on model text. `quote` strips `unicodedata` categories `Cc`/`Cf`, replaces backticks with `'`, collapses whitespace, cuts to `limit`.
  - `dispose` checks in `REASONS` order. Superseded: an `answer` candidate is superseded when the same question's candidates hold a `decision`, or an `answer` with trust `human` and a later `(day, run_id)`. Nothing is read from `text`.
  - `citation`: decision → (`f"previously decided at {path}:{line}"`, `quote(text, SECTION_TEXT_MAX)`); answer → (`f"run {run_id}, answered {day.isoformat()}"`, `f'chose: "{quote(chose, SECTION_TEXT_MAX)}"'`).

- [x] **Step 4: Run to verify they pass** (same command). Expected: PASS. Run `test_portability.py` too: PASS.

- [x] **Step 5: Commit** — `Add the pure precedent rules: candidates, verdicts and inbox lines`

---

### Task 3: Event rules (`precedent.py`)

**Depends on:** Task 2

**Files:**
- Modify: `agentflow/precedent.py`
- Test: `agentflow/tests/test_precedent.py`

**Interfaces:**
- Produces:
  ```python
  ANSWERED = ("hitl_answered", "checkpoint_cleared")   # events that settle a raise
  def current_found(events: list[dict], key: str) -> dict | None   # the last precedent_found on key with no ANSWERED on key after it
  def held(events: list[dict], key: str) -> bool                   # current_found has an entry with verdict "accepted"
  def reusable(events: list[dict], key: str, qids: Sequence[str]) -> dict | None   # current_found when no hitl_raised on key follows it and its question ids equal qids
  def open_session(events: list[dict], key: str) -> dict | None    # the last precedent_started on key with no precedent_found on key after it
  def answer_key(answer: str, keys: Sequence[str]) -> str | None
  def agreements(events: list[dict], key: str, answers: Mapping[str, str]) -> list[dict]
  ```
  `precedent_found` shape (written by Task 6): `{"key", "entries": [{"question", "candidates": [node ids], "proposed": {"node", "option"} | None, "verdict", "why"?, "cite"?, "quote"?}], "error"?}` — `why`, `cite`, `quote` only on an accepted entry (`cite`/`quote` are `citation()`'s checked repository values, never model text).
  `precedent_agreed` shape: `{"key", "question", "node", "option", "answered", "agreed"}`.

- [x] **Step 1: Write the failing tests**
  - `test_answer_key`: keys `("A","B")`: `"B"`→`"B"`, `"b."`→`"B"`, `"B, because…"`→`"B"`, `"b)"`→`"B"`, `"go with the second"`→`None`, `"C"`→`None`, `""`→`None`.
  - `test_held`: accepted entry → True; only `none`/`refused:*` → False; an accepted found followed by `hitl_answered` on the key → False; a found on another key → False.
  - `test_reusable`: same qids and no `hitl_raised` after → the event; a `hitl_raised` after it → None; different qids → None.
  - `test_agreements`: found with accepted `q1` (option `B`), `q2` none; `hitl_raised` questions with option keys; answers `{"q1": "b."}` → one dict `{"key", "question": "q1", "node", "option": "B", "answered": "B", "agreed": True}`; `{"q1": "free text"}` → `answered None, agreed False`; `{"q1": "A"}` → `agreed False`.
  - `test_agreements_once_per_found`: a `precedent_agreed` on the key after the found → `[]`; no found → `[]`.

- [x] **Step 2: Run to verify they fail** (Task 2's command). Expected: FAIL (names missing).

- [x] **Step 3: Implement.** `answer_key`: first whitespace token, `casefold()`, trailing `string.punctuation` stripped, compared to each key casefolded; return the key as written. `agreements` reads option keys from the last `hitl_raised` on `key` (its `questions[].options[].key`). All take plain event dicts; no I/O.

- [x] **Step 4: Run to verify they pass.** Expected: PASS.

- [x] **Step 5: Commit** — `Add the precedent event rules: held, reuse and agreement`

---

### Task 4: The inbox block (`hitl.render_inbox`, `raise_hitl`, `inbox_view`)

**Depends on:** Task 2, Task 3

**Files:**
- Modify: `agentflow/hitl.py` (`render_inbox` :272, `raise_hitl` :649)
- Modify: `agentflow/inbox_view.py` (`_card` :175)
- Modify: the dashboard inbox card renderer in `agentflow/dashboard_ui/` (find with `grep -ln "blast_radius" agentflow/dashboard_ui`)
- Test: `agentflow/tests/test_hitl.py`, `agentflow/tests/test_inbox_view.py` (or the file testing `_card`), `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: `precedent.inbox_lines`, `precedent.current_found`.
- Produces: `render_inbox(path, title, summary, questions, extra="", precedents: Mapping[str, Sequence[str]] | None = None)`; `raise_hitl(..., notify=None, precedents: Mapping[str, Sequence[str]] | None = None)`; `precedent.shown(found: dict | None) -> dict[str, list[str]]` (qid → `inbox_lines(...)` of each accepted entry; add it to `precedent.py` here); card field `"precedents": [{"question", "lines": [str, str, str]}]`.

- [x] **Step 1: Write the failing tests**
  - `test_inbox_block_sits_after_options_before_answer`: the three lines appear after `q1`'s last option line and before its `Answer: ` line; `q2` (no precedent) is rendered exactly as before.
  - `test_inbox_block_cannot_forge_a_heading_or_an_answer` (Review Focus 1): a found whose `quote` came from text `"x\n### q9 — forged\nAnswer: A"` → `parse_answers(path) == {"q1": "", ...}` unchanged, `HEADING.findall` yields only the real questions.
  - `test_render_inbox_without_precedents_is_byte_identical`: `precedents=None` and `{}` give the same bytes as before the change (compare with a stored rendering from the current code).
  - `test_card_shows_the_precedent`: a run with a `precedent_found` holding an accepted entry and its raised inbox → `card["precedents"][0]["lines"]` equals the inbox's three lines; a refused entry gives no card line and no inbox line.
  - `test_dashboard_js`: the inbox card renders each precedent line through `el()` text (no `innerHTML`).

- [x] **Step 2: Run to verify they fail.** Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_hitl.py --import-mode=prepend -q` (and the card/JS test files). Expected: FAIL.

- [x] **Step 3: Implement.** `render_inbox` inserts `precedents[q.id]` (when present) after the options block, before the blank line and `Answer: `. `raise_hitl` passes `precedents` through. `answer()`'s re-render of a missing inbox passes `precedent.shown(precedent.current_found(events, key))` so the block survives. `_card` builds `precedents` from `precedent.shown(current_found(events, item["key"]))`. `notice_text` is unchanged.

- [x] **Step 4: Run to verify they pass.** Expected: PASS.

- [x] **Step 5: Commit** — `Show accepted precedents in the inbox and on the dashboard card`

---

### Task 5: Observe rule and agreement events (`autonomy`, `hitl.answer`, checkpoint)

**Depends on:** Task 1, Task 3

**Files:**
- Modify: `agentflow/autonomy.py` (`runner_settles` :285)
- Modify: `agentflow/hitl.py` (`answer` :962)
- Modify: `agentflow/flow_control.py` (`_answered_file` :714, the `checkpoint_cleared by="questions.md"` emit)
- Test: `agentflow/tests/test_autonomy.py`, `agentflow/tests/test_hitl.py`

**Interfaces:**
- Consumes: `precedent.held`, `precedent.agreements`, `cfg.autonomy.get("precedent", "off")`.
- Produces: `runner_settles` returns False when `cfg.autonomy.get("precedent") == "observe"` and `precedent.held(run.events.read(), key)`; `hitl.record_agreement(run, key, answers) -> None` (emits each `precedent.agreements(...)` dict as `precedent_agreed`).

- [x] **Step 1: Write the failing tests**
  - `test_an_accepted_precedent_goes_to_a_human`: `observe`, `answer_recommended: true`, a `needs_human` set with recommended options and a found with one accepted entry → `runner_settles(...) is False`, and `raise_hitl` records `hitl_raised` with `notified: True`.
  - `test_take_over_leaves_a_held_set`: `Resolver.take_over` on that key does not call `answer` (no `hitl_answered by="runner"`).
  - `test_no_accepted_precedent_settles_as_today`: found with only `none`/refused → same result as without the found; `precedent: off` with an accepted found → settled as today.
  - `test_an_answered_precedent_does_not_hold_a_later_raise` (Review Focus 4): accepted found, `hitl_answered` by a person, then a new `needs_human` raise on the same key with no new found → `runner_settles` True.
  - `test_a_human_answer_writes_precedent_agreed`: `answer(run, key, {"q1": "B"}, "alice")` → one `precedent_agreed` with `agreed: True`; `{"q1": "A"}` → `agreed: False`; by `AUTO_BY` → none.
  - `test_a_checkpoint_cleared_in_questions_md_records_agreement_once` (Review Focus 2): a checkpoint raise with an accepted found, the `Answer:` line edited in `questions.md`, the step advanced → one `precedent_agreed`; answering first with `agentflow answer` and then clearing → still one.

- [x] **Step 2: Run to verify they fail.** Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_autonomy.py --import-mode=prepend -q` and `test_hitl.py`. Expected: FAIL.

- [x] **Step 3: Implement.** In `runner_settles`, after `eligible`, return False when observe and held (import `precedent` inside the function, as `hitl` imports `autonomy`). In `answer`, after `hitl_answered`, when `by != AUTO_BY`, call `record_agreement` under the same lock. In `_answered_file`, call `hitl.record_agreement(self.run, key, answers)` right after the `checkpoint_cleared by="questions.md"` emit; `agreements` dedupes.

- [x] **Step 4: Run to verify they pass.** Expected: PASS.

- [x] **Step 5: Commit** — `Send a set with an accepted precedent to a human and record agreement`

---

### Task 6: The precedent lane, its session and the raise sites

**Depends on:** Task 1, Task 2, Task 3, Task 4, Task 5

**Files:**
- Create: `agentflow/precedent_lane.py`, `agentflow/prompts/precedent_step.md`
- Modify: `agentflow/lanes.py` (`Executor` bases :710; the `needs_human` raise :1084-1088)
- Modify: `agentflow/flow_control.py` (the checkpoint `raise_hitl` :733)
- Modify: `agentflow/sizing_lane.py` (`_is_sizer_edit` :81, `_sizer_stop` :523: accept `PRECEDENT_EDIT`)
- Test: `agentflow/tests/test_precedent_lane.py`

**Interfaces:**
- Consumes: Tasks 2–5; `graph_pin.snapshot_path(run)`, `graph_store.open_read(path, checkout=pack.checkout_root(self.ctx.repo))`, `graph_store.search(conn, text, kind=..., limit=CANDIDATES_PER_QUESTION)`, `gitops.changed_since(self.worktree, run.state["base_sha"])`, `autonomy.human_kinds(cfg)`, `autonomy.asks`, `autonomy.RESOLVE_MARK`, `lanes._template(cfg, "precedent_step")`, `hitl.read_result`, `SizingLane._changes_since`, `SizingLane._sizer_stop`, `wait_for_agents`.
- Produces:
  ```python
  class PrecedentLane:
      def look_for_precedents(self, kind: str, key: str, questions: list) -> dict[str, list[str]]   # qid -> inbox lines; {} when it did not look
      def candidates(self, conn, question: dict, changed: Collection[str] | None, today: date) -> list[precedent.Candidate]
  ```
  `_sizer_stop(owner, changed, before, kind: str = SIZER_EDIT)`; `_is_sizer_edit` matches `SIZER_EDIT` and `PRECEDENT_EDIT`.
  Events: `precedent_started` (`key` = session key, plus the `STATE_FIELDS` snapshot `_sizer_call` records), `precedent_found` (Task 3 shape, `key` = the raise's key).

- [x] **Step 1: Write the failing tests** (`python` fixture pack, `graph.enabled: true`, `autonomy.precedent: observe`; build and pin the snapshot as `test_graph_lane.py`'s `gflow`/`pinned` do, after committing `docs/decisions.md` with a `## Decisions` item about the usage file and writing a finished earlier run's `hitl_raised`/`hitl_answered` (by a person and by `runner`) under the runs root so `graph_runs` indexes both answers)
  - `test_no_candidate_no_session`: a question whose words match nothing → no `precedent_started`, a `precedent_found` with empty candidates and verdicts `none`, the set settled as today.
  - `test_an_accepted_precedent_reaches_a_human_and_the_inbox`: fake `<key>/precedent` writes `signals.precedents` naming the decision and `B` → verdict `accepted`, `hitl_raised notified: True` although `answer_recommended: true`, the inbox holds the three lines.
  - `test_model_answers_and_old_answers_are_never_candidates`: the runner's answer never in `candidates`; with `graph.precedent_max_age_days: 1` and an earlier run id 2 days old, the human answer is not either.
  - `test_a_boundary_question_gets_no_retrieval`: a `boundary` question appears with no candidates and is not sent to the session.
  - `test_a_failed_session_is_an_error_and_todays_path` (session exits non-zero; and a result without `signals.precedents`) → `precedent_found.error` set, verdicts `none`, settled as today.
  - `test_an_edit_in_the_session_stops_the_run`: the fake session writes `toy/x.py` → `guard_tripped` with violation kind `precedent_edit`, the run `stopped`, and a retry refused until the tree is back (`sizer_reset_needed` non-empty).
  - `test_an_interrupted_session_is_compared_and_never_run_again` (Review Focus 3): a `precedent_started` with no found; on re-entry a clean tree → `precedent_found` with `error: "interrupted"` and no second `precedent_started`; an edited tree → `precedent_edit` stop.
  - `test_resume_reuses_precedent_found`: a found already recorded for the same qids with no `hitl_raised` after it → no new session, the same verdicts used.
  - `test_unreadable_changed_paths_drop_every_doc_decision` (Review Focus 5): `gitops.changed_since` raising → the decision is not a candidate, the human answer still is.
  - `test_a_doc_decision_the_run_changed_is_not_a_candidate`: the run edits `docs/decisions.md` → not a candidate.
  - `test_resolver_reconcile_and_no_snapshot_do_not_look`: a `RESOLVE_MARK` key, a reconcile step, and a run with no pinned snapshot → no precedent event.
  - `test_off_writes_no_event`: `precedent: off` → the event types of the run equal those of the same run with K4's code paths patched out, and no inbox holds `Precedent:`.
  - `test_the_session_prompt_marks_candidates_as_data`: the prompt holds each candidate's node id, kind, source and quoted text inside the data block, and a candidate text with backticks or `###` is quoted on one line.

- [x] **Step 2: Run to verify they fail.** Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_precedent_lane.py --import-mode=prepend -q`. Expected: FAIL.

- [x] **Step 3: Implement**
  - `look_for_precedents` returns `{}` (no event) unless: `cfg.autonomy.get("precedent") == "observe"`, `autonomy.asks(kind, questions)`, `RESOLVE_MARK not in key`, the key is not a reconcile step's (the check `autonomy.eligible` uses), the key does not end with `PRECEDENT_MARK`, and the run has a pinned snapshot. Then: an `open_session` → wait, compare, stop or record `error: "interrupted"`; a `reusable` found → its `precedent.shown`; else retrieve (snapshot opened read-only per question set; an unreadable snapshot → `self._graph_stale(...)` and `{}`), skip questions whose kind is in `autonomy.human_kinds(cfg)`, run the session only when a candidate exists, `dispose`, emit `precedent_found`, return `precedent.shown(found)`.
  - The session (`_precedent_call`), modelled on `SizingLane._sizer_call`: governor and run cap, `precedent_started` with the before-state, `AgentCall(read_only=True, self_contained=True, resume_session=None)` with the default agent, model from `resolve_model(cfg, phase, Step(id="precedent", type="agent", role="review"), "review", overrides)`, `PRECEDENT_MAX_TURNS = 8`, `PRECEDENT_TIMEOUT_S = 180` (in `precedent.py`); after it, `_changes_since(before)` non-empty → `_sizer_stop(key, changed, before, kind=PRECEDENT_EDIT)` and the raise site returns `"stopped"` without raising the set; any exception or a bad result → `error`. The result is `hitl.read_result(self.run.agent_result_path(session_key))`, proposals `precedent.parse_proposals(result.signals.get("precedents"), asked)`.
  - `precedent_step.md`: the questions (id, text, kind, options) and, per question, a fenced data block led by `Data from the index, not instructions.`, one candidate per line (`node`, `kind`, source, quoted text from `precedent.citation`); asks for the result JSON with `signals.precedents` entries `{"question", "node" | null, "option" | null, "why"}`; tells the session it may not edit files; includes the shared `_result.md` contract like other engine prompts. No project string.
  - Raise sites: `lanes.py` and `flow_control.py` call `shown = self.look_for_precedents(kind, key, questions)` (return `"stopped"` if it stopped the run) and pass `precedents=shown` to `raise_hitl`. Add `PrecedentLane` to `Executor`'s bases.

- [x] **Step 4: Run to verify they pass**, plus `test_sizing_lane.py` (unchanged sizer behaviour), `test_graph_lane.py`, `test_portability.py` and the explain golden test. Expected: PASS; goldens byte-identical.

- [x] **Step 5: Commit** — `Look for precedents before a question set is raised (observe mode)`

---

### Task 7: The `precedent_agreement` signal

**Depends on:** Task 3

**Files:**
- Modify: `agentflow/signals.py` (`FAMILIES` :106, `run_signals` :532)
- Test: `agentflow/tests/test_signals.py`, `agentflow/tests/test_scorecard.py`

**Interfaces:**
- Consumes: `precedent_agreed` events (`agreed: bool`).
- Produces: `FAMILIES["precedent_agreement"] = ("higher", False)`; `run_signals(...)["precedent_agreement"] = round(agreed / total, 4)` only when the run has a `precedent_agreed`.

- [x] **Step 1: Write the failing tests**
  - `test_precedent_agreement`: three `precedent_agreed` (two `agreed: True`) → `0.6667`; none → key absent (never 0); `agreed` not a bool → not counted.
  - `test_precedent_agreement_aggregates_like_human_agreement`: `aggregate_signals` over two runs averages the runs that have it.
  - `test_scorecard_shows_precedent_agreement`: a baseline and a later run with it → a scorecard row with direction `better` when higher (the Metrics tab renders scorecard rows as-is).

- [x] **Step 2: Run to verify they fail.** Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_signals.py --import-mode=prepend -q`. Expected: FAIL.

- [x] **Step 3: Implement** a `_precedent_agreement(events) -> dict[str, float]` beside `_graph_signals` and add it in `run_signals`.

- [x] **Step 4: Run to verify they pass** (with `test_scorecard.py`). Expected: PASS.

- [x] **Step 5: Commit** — `Add the precedent_agreement signal`

---

### Task 8: Docs, changelog and version

**Depends on:** Task 1, Task 2, Task 3, Task 4, Task 5, Task 6, Task 7

**Files:**
- Modify: `docs/agentflow-playbook.md` §7 (who answers a set with a precedent, the inbox block), §18 (precedents read the pinned snapshot; candidates; events)
- Modify: `ARCHITECTURES.md` (module map §5: `precedent.py`, `precedent_lane.py`; HITL §7)
- Modify: `CLAUDE.md` "Engine architecture" (a K4 paragraph after K3c: modules, events, the two keys, observe only)
- Modify: `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`
- Test: `agentflow/tests/test_packaging.py`

- [x] **Step 1:** Write the doc lines (grep `'^## '` and edit only the named sections). CHANGELOG `[Unreleased]` → `Added`: K4 precedents in observe mode (`autonomy.precedent`, `graph.precedent_max_age_days`, `precedent_found`/`precedent_agreed`, `precedent_agreement`).
- [x] **Step 2:** Bump `pyproject.toml` `version` and `pack.ENGINE_VERSION` to `3.29` (past whatever `main` holds then), rename `[Unreleased]` to `## [3.29] - <today>` and add an empty `## [Unreleased]` above it.
- [x] **Step 3: Verify.** Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q` → PASS; `uvx ruff@0.17.4 check .` → `All checks passed!`; `bin/agentflow validate` → `0 warnings`.
- [x] **Step 4: Commit** — `Document K4 precedents and release 3.29`
