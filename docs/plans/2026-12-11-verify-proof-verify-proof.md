# Verify proof Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** After the verify step's gates pass, the runner checks each claim in verify's `signals.verification` against the gate events on the verified tree and the Bash calls in the step's own transcripts, gives one reminder turn for unbacked claims, records a `verify_proof` event, and a new default `proven` obligation (`proof:verify`) fails a run whose story is unproven or leaves a numbered criterion or touched feature unaccounted for.

**Architecture:** Two new pure rule modules, `verify_proof.py` (transcript commands, verdicts, accounting, reminder text, event fields) and `feature_map.py` (parse the map, touched features, the `{features}` block), read no file and no clock. One new `Executor` mixin, `proof_lane.py`, reads the inputs (events, transcripts, the spec and the map at fixed commits) and acts: the `{features}` prompt value, the reminder turn and the event. `conformance.py` evaluates `proof:verify` from the event; `verification.py` parses the new binding fields and renders the verdicts in the PR body.

**Tech Stack:** Python 3.12, stdlib + `pyyaml` only; pytest with `fake_agent.py` for the lane test.

**Spec:** `docs/specs/agentflow-verify-proof.md` (read sections B, C, D by heading; the plan argues from them).

## Global Constraints

- Engine dependencies stay stdlib + `pyyaml>=6`; no headless browser, no new dependency.
- The story, the transcripts and the feature map are untrusted input. No model text in any event or in the reminder prompt: only list names, indices, numbers, feature ids, declared gate names and fixed reason strings.
- The runner never re-runs a claimed command. The proof check never stops the verify step; blocking is `proven` + `policy.enforce`.
- Binding is whitespace normalisation only: each run of whitespace collapsed to one space, ends stripped. No quoting, path or `bin/` rules.
- Limits: `CMD_MAX = 2000` characters, `LINE_MAX = 1 MiB` per transcript line, `TRANSCRIPT_MAX = 64 MiB` per step, `FEATURES_MAX = 20` features with text, `MAX_TEXT = 300` (existing `verification.MAX_TEXT`), `number` 1..999, feature id `^[a-z][a-z0-9-]{1,39}$`.
- `proven` is an engine default for lanes `[feature, bug]`, `require: ["proof:verify"]`, switchable with `proven: null`, never in `FLOOR_IDS`.
- `verify.feature_map` default `""` (off); covered by the existing `verify` entry of `config_edit._PROTECTED_KEYS`.
- The explain golden files `agentflow/tests/fixtures/explain/*.txt` never change; the `python` fixture pack does not set `verify.feature_map`.
- Every reworded engine prompt line gets a `pack_fix.RETIRED` entry with `retired_in` equal to this PR's engine version (`"3.70"` unless `main` has moved past it; Task 9 re-checks).
- `uvx ruff@0.17.4 check .` prints `All checks passed!` after every task; no new `# noqa`, `# type: ignore` or `# pragma: no cover`.

## Review Focus

1. **A transcript line crafted to smuggle a Bash call.** A line over `LINE_MAX` whose tail (past the cut) is a valid `tool_use` JSON object must not be read as a call: the whole oversized line is skipped through its newline. Test in Task 2.
2. **The same command run several times with different outcomes.** One failing and one passing call of `X` after the last edit: a `passed: true` claim is `backed`, a `passed: false` claim is `backed` too; a claim whose only matching calls precede an `Edit` is `unproven` with the edit reason, not "no such command". Test in Task 2.
3. **A criterion naming an undeclared gate, or both `gate` and `cmd`.** The field is dropped, the item stays, and it is `unproven` ("names no gate or command"); the name never reaches the reminder or the event. Tests in Tasks 1 and 3.
4. **Spec criteria in odd shapes.** `## SUCCESS CRITERIA` counts (case-insensitive), `### Success criteria` and indented or fenced `1.` lines don't, and the section ends at the next `#`/`##` heading. Test in Task 3.
5. **A verify step whose gates did not run on its tree** (no verified tree, or a resumed step with sessions before an earlier `step_started`). Gate lines and `gate:` criteria are `unproven` with "no result for this gate on the verified tree"; only sessions since the last `step_started` of `verify/verify` are read. Tests in Tasks 2 and 3.

---

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/verify_proof.py` (new, pure) | Bash calls from a stream, gate outcomes on the verified tree, each claim's verdict, the accounting of numbered criteria and touched features, the reminder text, the event fields | Task 2 and Task 3 Interfaces | `proof_lane.py`, `conformance.py`, `verification.py` (constants only, lazily) |
| `agentflow/feature_map.py` (new, pure) | Parse a feature map's entries, find touched features from changed paths, render the `{features}` block | Task 4 Interfaces | `proof_lane.py`, `config.py` (validate, lazily) |
| `agentflow/proof_lane.py` (new, `Executor` mixin `ProofLane`) | Reads the map and the spec at fixed commits, the step's events and transcripts; sets `{features}`; runs the check; emits `result_reminded`/`verify_proof`/`feature_map_unread` | Task 7 Interfaces | `lanes.py` (`Executor` bases) |
| `agentflow/verification.py` | New binding fields on `Criterion`/`Gap`, `CMD_MAX`, gate-name check, `render_pr` verdict marks | Tasks 1 and 8 | existing callers |
| `agentflow/conformance.py` | The `proof:verify` item | Task 5 | existing |
| `agentflow/config.py` | `EVIDENCE_KINDS` gains `proof`, `PROOF_EVIDENCE`, `VerifyConfig.feature_map`, `PROMPT_PLACEHOLDERS` gains `features`, validate checks | Tasks 5, 6, 7 | existing |
| `agentflow/lanes.py` | `_StepRun` fields, `ProofLane` joins `Executor`, the hook before `_finish`, `features` default value | Task 7 | existing |

The placeholder set lives in `config.PROMPT_PLACEHOLDERS` (that is where `conditions.py`'s `_PLACEHOLDER` scan is validated against); `conditions.py` needs no change unless the test in Task 7 shows one.

---

### Task 1: The story's binding fields

**Files:**
- Modify: `agentflow/verification.py` (`Criterion`, `Gap`, `_criterion`, `_gap`, `parse`, `read_story`)
- Modify: `agentflow/prompts/verify.md:10` (the contract line)
- Modify: `agentflow/pack_fix.py` (one `Retired` entry, appended to `RETIRED`)
- Test: `agentflow/tests/test_verification.py`, `agentflow/tests/test_pack_fix.py`

**Interfaces:**
- Consumes: nothing new.
- Produces:
  - `verification.CMD_MAX = 2000`, `verification.FEATURE_ID = re.compile(r"[a-z][a-z0-9-]{1,39}")`, `verification.NUMBER_MAX = 999`
  - `Criterion(criterion, evidence, ran, passed, number: int | None = None, feature: str = "", gate: str = "", cmd: str = "", cmd_too_long: bool = False)` — `cmd` is the model's string kept whole (never cleaned, never displayed, never emitted)
  - `Gap(what, why, number: int | None = None, feature: str = "")`
  - `parse(signals: object, gate_names: Collection[str] | None = None) -> Story | None`
  - `read_story(run: Run, gate_names: Collection[str] | None = None) -> tuple[bool, Story | None]`

**Depends on:** none

- [x] **Step 1: Write the failing tests** in `test_verification.py`:
  - `test_criterion_binding_fields_parsed`: `{"criterion": "C", "evidence": "e", "ran": True, "passed": True, "number": 3, "feature": "board", "gate": "tests"}` with `gate_names={"tests"}` → `number == 3`, `feature == "board"`, `gate == "tests"`, `cmd == ""`.
  - `test_cmd_kept_whole`: `cmd: "bin/agentflow  backlog list\t--json"` is kept byte for byte (no cleaning, no cut) and `cmd_too_long is False`; a `cmd` of `"x" * 2001` gives `cmd == ""`, `cmd_too_long is True`; a whitespace-only `cmd` is dropped.
  - `test_bad_binding_fields_dropped_item_kept` (parametrized): `number` of `True`, `0`, `1000`, `"3"`, `3.0` → `None`; `feature` of `"Board"`, `"b"`, `"a" * 41`, `5` → `""`; `gate` not in `gate_names` → `""`; each item still parsed.
  - `test_gate_and_cmd_together_unbinds`: both given → `gate == "" and cmd == "" and not cmd_too_long`.
  - `test_gate_names_none_keeps_gate`: `parse(signals)` with no `gate_names` keeps a non-empty gate as `_text(gate, True)`.
  - `test_gap_binding_fields`: gap with `number: 7, feature: "board"` → kept; bad values dropped as above.
  - `test_read_story_passes_gate_names`: a result file with an undeclared gate → `read_story(run, {"tests"})` drops it.
  - In `test_pack_fix.py`: `test_verify_contract_retired` — an override holding the old line is found by `validate` and `--fix` rewrites it to the new line (copy the shape of the existing `retro-example-enforcement` case).

- [x] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_verification.py agentflow/tests/test_pack_fix.py --import-mode=prepend -q`
Expected: FAIL (`TypeError` on the new keyword fields; the retired id is unknown).

- [x] **Step 3: Implement the parse rules in `verification.py`.** New fields default so every existing constructor call keeps working. `number` must be `int`, not `bool`, `1 <= n <= NUMBER_MAX`; `feature` must `fullmatch` `FEATURE_ID`; `gate` must be a `str` whose `_text(gate, True)` is in `gate_names` (when `gate_names` is not None); `cmd` must be a `str` with `cmd.strip()` non-empty, kept as given if `len(cmd) <= CMD_MAX`, else `cmd=""`, `cmd_too_long=True`. When both a valid `gate` and a `cmd` (or `cmd_too_long`) survive, all three are cleared. A failing field never drops the item. `read_story` forwards `gate_names` to `parse`.

- [x] **Step 4: Reword the contract line `agentflow/prompts/verify.md:10`** to exactly:

```text
Put that account in the result's `signals` as `{"verification": {"gates": [{"gate": "name", "cmd": "command", "result": "result line", "passed": true}], "criteria": [{"criterion": "Success Criterion 3", "number": 3, "gate": "name", "evidence": "the test that proves it", "ran": true, "passed": true}, {"criterion": "the board lists the card", "feature": "board", "cmd": "the exact command you ran", "evidence": "what its output showed", "ran": true, "passed": true}], "not_verified": [{"what": "Success Criterion 7", "number": 7, "why": "needs a browser"}]}}`. Bind each criterion that ran to exactly one `gate` (a gate of this run whose result proves it) or `cmd` (a command you ran in this session, copied exactly as you ran it): the runner checks each claim against the gate results and this session's commands, and marks a claim it cannot find as unproven. Give `number` for a numbered success criterion of the spec and `feature` for a feature id the runner lists.
```

Add the `Retired` entry: `id="verify-contract-binding"`, `file="verify.md"`, `retired_in="3.70"`, `detect='"criteria": [{"criterion": "Success Criterion 3", "evidence"'`, `old` = the current line 10 text exactly (without its newline), `new` = the line above.

- [x] **Step 5: Run the tests to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_verification.py agentflow/tests/test_pack_fix.py agentflow/tests/test_verify_ci.py --import-mode=prepend -q`
Expected: PASS. Then `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 6: Commit**

```bash
git add agentflow/verification.py agentflow/prompts/verify.md agentflow/pack_fix.py agentflow/tests/test_verification.py agentflow/tests/test_pack_fix.py
git commit -m "Parse the binding fields of verify's evidence"
```

---

### Task 2: Commands from the step's transcripts

**Files:**
- Create: `agentflow/verify_proof.py`
- Test: `agentflow/tests/test_verify_proof.py` (new)

**Interfaces:**
- Consumes: nothing.
- Produces (all in `verify_proof.py`):
  - Verdicts `BACKED = "backed"`, `UNPROVEN = "unproven"`, `UNCHECKED = "unchecked"`.
  - Limits `LINE_MAX = 1 << 20`, `TRANSCRIPT_MAX = 64 << 20`; `CLAUDE_AGENT = "claude"`; `EDIT_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})`.
  - Reasons (module constants, exact copy): `NO_SUCH_COMMAND = "no Bash call in this step ran this command"`, `EDITED_AFTER = "a file was edited after the command ran"`, `RESULT_DIFFERS = "the command's result differs from the claim"`, `TRANSCRIPT_TOO_LARGE = "transcript too large to check"`, `CMD_TOO_LONG = "command too long to check"`, `NOT_READ = "the runner does not read this agent's commands"`.
  - `@dataclass(frozen=True) class BashCall: order: int; command: str; ok: bool | None` (`None`: no `tool_result` seen)
  - `@dataclass(frozen=True) class Commands: calls: tuple[BashCall, ...]; last_edit: int; truncated: bool` (`last_edit` is `-1` when no edit tool was called)
  - `normalise(cmd: str) -> str` — `" ".join(cmd.split())`
  - `read_commands(streams: Iterable[BinaryIO]) -> Commands`
  - `judge_command(cmd: str, passed: bool, commands: Commands) -> tuple[str, str]`
  - `step_sessions(events: Sequence[dict], key: str) -> list[tuple[int, str]]` — `(attempt, agent)` of each session of `key` since its last `step_started`

**Depends on:** none

- [x] **Step 1: Write the failing tests** (streams built with `io.BytesIO` from JSON lines shaped like `fake_agent.tool_turn`'s: an `assistant` line with a `tool_use` block `{"id", "name", "input"}`, then a `user` line with a `tool_result` block `{"tool_use_id", "content", "is_error"?}`, each with `parent_tool_use_id`):
  - `test_bash_call_matched_after_whitespace_normalisation`: ran `"pytest  -q\tx"`, claim `" pytest -q x "` → `(BACKED, "")`.
  - `test_command_not_run`: → `(UNPROVEN, NO_SUCH_COMMAND)`; a different command with the same words reordered is not a match.
  - `test_error_result`: matched call with `is_error: true`, claim `passed=True` → `(UNPROVEN, RESULT_DIFFERS)`; claim `passed=False` → `(BACKED, "")`.
  - `test_mixed_results_any_match_backs`: two calls of `X` after the last edit, one error one ok → both `passed=True` and `passed=False` are `BACKED`.
  - `test_edit_after_command`: `Bash X`, then `Edit` → `(UNPROVEN, EDITED_AFTER)`; `Edit`, then `Bash X` → `BACKED`; the order is across streams, so an `Edit` in stream 2 stales a call in stream 1.
  - `test_subagent_call_counts`: a `tool_use` with `parent_tool_use_id` set → `BACKED`.
  - `test_no_result_is_not_backed`: a `tool_use` with no `tool_result` → `(UNPROVEN, RESULT_DIFFERS)`.
  - `test_malformed_lines_skipped`: a non-JSON line, a JSON array line, a `tool_use` with non-string `command` → ignored, later lines still read.
  - `test_oversized_line_skipped_whole`: a line of `LINE_MAX + 10` bytes whose last bytes (after the cut point) are a full valid Bash `tool_use` JSON object followed by `\n` → no call read; a valid call on the next line is read.
  - `test_transcript_cap`: monkeypatch `verify_proof.TRANSCRIPT_MAX` to a small value; a call after the cap → `truncated is True`, and its claim → `(UNPROVEN, TRANSCRIPT_TOO_LARGE)`; a call before the cap still backs its claim.
  - `test_step_sessions`: events with two earlier `agent_started` for `verify/verify` (attempts 1, 2), a `step_started` for it, a sizer `agent_started` (`sizer: true`, not counted), then two more (`agent: "claude"`, `agent: "codex"`) → `[(3, "claude"), (4, "codex")]`; another key's sessions are ignored.

- [x] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_verify_proof.py --import-mode=prepend -q`
Expected: FAIL (`ModuleNotFoundError: agentflow.verify_proof`).

- [x] **Step 3: Implement.** Module docstring in the style of `pr_sync.py` (pure; reads no file and no clock; a stream is handed in open). `read_commands` reads each stream with `stream.readline(LINE_MAX + 1)`: a chunk longer than `LINE_MAX` is an oversized line, and it and every following chunk up to and including the one ending in `b"\n"` are skipped. Every byte read counts toward `TRANSCRIPT_MAX`; past it, set `truncated` and stop reading every stream. A line is used only if it decodes (`errors="replace"`) to a JSON `dict`; `RecursionError`/`ValueError` skip it. One running `order` counter over all streams; each `tool_use` block in an `assistant` line takes the next order: a `Bash` with a `str` `input.command` becomes a pending call keyed by its `id`, a tool in `EDIT_TOOLS` sets `last_edit`. A `tool_result` in a `user` line sets the pending call's `ok = not is_error`. `judge_command` (in this order): no call with `normalise(c.command) == normalise(cmd)` → `TRANSCRIPT_TOO_LARGE` if `truncated` else `NO_SUCH_COMMAND`; none of those after `last_edit` → `EDITED_AFTER`; any of those after `last_edit` with `ok is passed` → `BACKED`; else `RESULT_DIFFERS`. `step_sessions` numbers attempts as `sessions.run_sessions` does (each non-sizer `agent_started` whose `step` is `key` adds one, over the whole log) and returns those after the last `step_started` whose `key` is `key`.

- [x] **Step 4: Run the tests to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_verify_proof.py --import-mode=prepend -q`
Expected: PASS. Then `uvx ruff@0.17.4 check .`

- [x] **Step 5: Commit**

```bash
git add agentflow/verify_proof.py agentflow/tests/test_verify_proof.py
git commit -m "Read the Bash calls of a verify step's transcripts"
```

---

### Task 3: Verdicts, accounting, reminder and event fields

**Files:**
- Modify: `agentflow/verify_proof.py`
- Test: `agentflow/tests/test_verify_proof.py`

**Interfaces:**
- Consumes: `verification.Story`, `Criterion`, `GateLine`, `Gap` (Task 1); `Commands`, `judge_command`, reasons (Task 2).
- Produces (in `verify_proof.py`):
  - Gate outcomes `PASSED = "passed"`, `FAILED = "failed"`, `SKIPPED = "skipped"`.
  - Reasons: `NO_GATE_OR_CMD = "names no gate or command"`, `NO_GATE_RESULT = "no result for this gate on the verified tree"`, `GATE_PASSED = "the gate passed on the verified tree"`, `GATE_FAILED = "the gate failed on the verified tree"`; `REASONS` = every reason constant of Tasks 2 and 3.
  - `SPEC_MAX = 1 << 20` (bytes of the spec the lane reads).
  - `@dataclass(frozen=True) class Verdict: list: str; index: int; verdict: str; reason: str` (`list` is `"gates"` or `"criteria"`; `reason` is `""` for `BACKED`, else one of `REASONS`)
  - `@dataclass(frozen=True) class Proof: claims: tuple[Verdict, ...]; numbered: int; missing_numbers: tuple[int, ...]; touched: tuple[str, ...]; missing_features: tuple[str, ...]`
  - `verified_tree(events: Sequence[dict], key: str) -> str | None`
  - `gate_outcomes(events: Sequence[dict], tree: str | None) -> dict[str, str]`
  - `numbered_criteria(spec_text: str) -> int`
  - `check(story: Story | None, outcomes: Mapping[str, str], commands: Commands | None, numbered: int, touched: Sequence[str]) -> Proof` (`commands=None`: the step ran on an agent whose commands the runner doesn't read)
  - `unbacked(proof: Proof) -> bool`
  - `reminder(proof: Proof) -> str`
  - `event_fields(proof: Proof, *, tree: str | None, agent: str, reminded: bool) -> dict`

**Depends on:** Task 1, Task 2

- [x] **Step 1: Write the failing tests:**
  - `test_verified_tree`: the `tree` of the last `gate_result` or `gates_reused` with `key == "verify/verify"` after its last `step_started`; another key's results and results before the `step_started` don't count; none → `None`.
  - `test_gate_outcomes`: the latest (by `seq`) of `gate_result` (any key, any tier; `skipped` → `SKIPPED`) and `gates_reused` entries (→ `PASSED`) whose `tree` equals `tree`; another tree ignored; `tree=None` → `{}`.
  - `test_gate_line_verdicts`: line `passed=True` with outcome `PASSED` → `BACKED`; with `FAILED` → `(UNPROVEN, GATE_FAILED)`; line `passed=False` with `PASSED` → `(UNPROVEN, GATE_PASSED)`; no outcome or `SKIPPED` → `(UNPROVEN, NO_GATE_RESULT)`; same with `commands=None` (gate lines are checked on any agent).
  - `test_gate_criterion`: `gate="tests"`, `passed=True` + `PASSED` → `BACKED`; `passed=False` + `FAILED` → `BACKED` but not counted for its number; `passed=True` + `SKIPPED` → `(UNPROVEN, NO_GATE_RESULT)`.
  - `test_cmd_criterion`: delegates to `judge_command`; `cmd_too_long` → `(UNPROVEN, CMD_TOO_LONG)`; `commands=None` → `(UNCHECKED, NOT_READ)`.
  - `test_unbound_and_not_ran`: `ran=True` with neither binding → `(UNPROVEN, NO_GATE_OR_CMD)`; `ran=False` gets no `Verdict` at all.
  - `test_numbered_criteria` (parametrized): the spec's own `## Success criteria` shape → 11 for `docs/specs/agentflow-verify-proof.md`'s text read from the repo; `## SUCCESS CRITERIA` counts; `### Success criteria` → 0; indented `   1. x` and lines inside a ``` fence don't count; a following `## Out of scope` with `1.` lines doesn't count; no heading → 0.
  - `test_accounting`: numbered 5, criteria for 1–4 backed and passed → `missing_numbers == (5,)`; adding `Gap(what="SC5", why="needs a browser", number=5)` → `()`; a gap with `why=""` doesn't count; a criterion with `number=9` is ignored; an `UNCHECKED` passed criterion counts; an `UNPROVEN` one doesn't. Features likewise with `touched=("board",)` and `feature="board"`; a feature not in `touched` is ignored.
  - `test_story_none`: `check(None, {}, cmds, 3, ("board",))` → no claims, `missing_numbers == (1, 2, 3)`, `missing_features == ("board",)`.
  - `test_reminder_carries_no_model_text`: a story whose criterion text, evidence and `cmd` hold the marker `"ZZMODEL"` and an undeclared gate name → `"ZZMODEL" not in reminder(proof)`; the text names `criteria[0]` and the fixed reason, `4, 7` and `` `board` ``.
  - `test_event_fields`: exact dict `{"tree": "t", "agent": "claude", "claims": [{"list": "criteria", "index": 0, "verdict": "unproven", "reason": NO_SUCH_COMMAND}], "criteria": {"numbered": 5, "missing": [5]}, "features": {"touched": ["board"], "missing": []}, "reminded": True}`.
  - `test_unbacked`: true for any `UNPROVEN` claim or any missing number or feature; false for only `UNCHECKED`.

- [x] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_verify_proof.py --import-mode=prepend -q`
Expected: FAIL (`AttributeError`/`ImportError` on the new names).

- [x] **Step 3: Implement.** `numbered_criteria`: the section starts at a line matching `^##\s+success criteria\s*$` (`re.IGNORECASE`) and ends at the next line matching `^#{1,2}\s`; inside it, lines toggled by a ```` ``` ```` fence are skipped, and the count is the lines matching `^\d+\.\s`. A number `n` is accounted for by a criterion with `number == n`, `ran`, `passed` and a verdict in `(BACKED, UNCHECKED)`, or by a gap with `number == n` and a non-empty `why`; features the same by `feature`. `missing_numbers` is every `1..numbered` not accounted for, ascending; `missing_features` keeps `touched` order. The reminder text is exactly:

```text
The runner checked your verification against this run's gate results and this step's own commands, and could not back these claims:
- <list>[<index>]: <reason>            (one line per UNPROVEN claim; the header and lines only when there is one)
These numbered success criteria of the spec are not accounted for: <n>, <n>.     (only when missing_numbers)
These features the branch touches are not accounted for: `<id>`, `<id>`.        (only when missing_features)
For each one, run the command now and keep the claim, or move it to `not_verified` with its `number` or `feature` and the reason. Then write the result file again.
```

(the parentheses above are notes for the implementer, not copy).

- [x] **Step 4: Run the tests to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_verify_proof.py --import-mode=prepend -q`
Expected: PASS. Then `uvx ruff@0.17.4 check .`

- [x] **Step 5: Commit**

```bash
git add agentflow/verify_proof.py agentflow/tests/test_verify_proof.py
git commit -m "Judge verify's claims and account for the spec's criteria"
```

---

### Task 4: The feature map reader

**Files:**
- Create: `agentflow/feature_map.py`
- Test: `agentflow/tests/test_feature_map_reader.py` (new)

**Interfaces:**
- Consumes: `verification.MAX_TEXT`, `verification.FEATURE_ID` (Task 1), `hitl.clean_fact`.
- Produces (in `feature_map.py`):
  - `MAP_MAX = 1 << 20` (bytes read), `FEATURES_MAX = 20`
  - `@dataclass(frozen=True) class Feature: id: str; title: str; see: str; code: tuple[str, ...]` (`code`: repository-relative posix paths)
  - `parse(text: str, map_path: str) -> tuple[Feature, ...]`
  - `touched(features: Sequence[Feature], changed: Collection[str]) -> tuple[Feature, ...]`
  - `block(features: Sequence[Feature]) -> str` (`""` for no features)

**Depends on:** Task 1

- [ ] **Step 1: Write the failing tests:**
  - `test_parses_the_real_map`: `parse(Path("docs/feature-map.md").read_text(), "docs/feature-map.md")` finds `ship-pr` with `code == ("agentflow/feature_lane.py", "agentflow/verification.py")`, a non-empty `see`, and at least 40 features.
  - `test_multiline_bullets`: a See it work and a Code bullet continued on indented lines (the format's `run-start` example) are joined; all Code links are kept.
  - `test_malformed_entries_skipped` (parametrized): bad id (`` ### `Bad`: x ``), a duplicate id (the second skipped), no See it work, no Code link → the entry is absent and the others are kept; no exception.
  - `test_links_resolved_against_the_map_folder`: map at `docs/feature-map.md`, link `../agentflow/a.py` → `agentflow/a.py`; a map at the root with `../x.py`, an absolute `/etc/x`, a `https://` link and `a.py#L3` (fragment dropped → `a.py`) behave as: dropped, dropped, dropped, kept.
  - `test_touched`: a feature is touched when one of its `code` paths is in `changed`; order follows the map.
  - `test_block_caps_and_cleans`: 25 touched features → 20 lines with title and See it work, one line naming the other 5 by id only; a title with a newline and a 400-character See it work are one line each, cut to `MAX_TEXT`; `block(())` is `""`.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map_reader.py --import-mode=prepend -q`
Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement.** The format is `docs/specs/agentflow-feature-map.md` "The format": an entry is a `` ### `<id>`: <title> `` heading up to the next `##`/`###` heading; bullets start with `- **See it work:**` and `- **Code:**`; a line indented by two or more spaces continues the bullet above. Code links are `](target)`; a target with a scheme, an absolute path, or one whose `posixpath.normpath(posixpath.join(dirname(map_path), target))` starts with `../` or is `..` is dropped; a `#fragment` is cut. An entry needs a valid id, a See it work text and at least one kept Code link. The block is exactly:

```text
This branch changes code of these features of the feature map. Account for each one: run its See it work check and bind the criterion with `feature`, or list it in `not_verified` with `feature` and the reason.
- `<id>`: <title>. See it work: <see>
- also touched: `<id>`, `<id>`
```

with `<title>` and `<see>` each `clean_fact` and cut to `MAX_TEXT` (as `verification._text` does), and the `also touched` line only past `FEATURES_MAX`.

- [ ] **Step 4: Run the tests to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map_reader.py agentflow/tests/test_portability.py --import-mode=prepend -q`
Expected: PASS. Then `uvx ruff@0.17.4 check .`

- [ ] **Step 5: Commit**

```bash
git add agentflow/feature_map.py agentflow/tests/test_feature_map_reader.py
git commit -m "Read the feature map and find the features a change touches"
```

---

### Task 5: The `proven` obligation

**Files:**
- Modify: `agentflow/config.py:541-562` (`EVIDENCE_KINDS`, `parse_evidence`)
- Modify: `agentflow/defaults/config.yaml:179-184` (`policy.obligations`)
- Modify: `agentflow/conformance.py:286` (`_item`) and a new `_proof`
- Modify: `docs/agentflow-playbook.md` §14 (the `policy.obligations` line: add `proven` and the `proof:verify` item)
- Test: `agentflow/tests/test_conformance.py`, `agentflow/tests/test_config.py`

**Interfaces:**
- Consumes: the `verify_proof` event shape (Task 3 `event_fields` plus `key`), `verify_proof.UNPROVEN` (Task 3).
- Produces: `config.PROOF_EVIDENCE = ("verify",)`; `EVIDENCE_KINDS = ("gates", "step", "approval", "expect", "proof")`; `conformance.NO_PROOF = "verify left no proof check"`.

**Depends on:** Task 3

- [ ] **Step 1: Write the failing tests:**
  - `test_config.py::test_parse_proof_evidence`: `parse_evidence("proof:verify") == Evidence("proof", "verify")`; `parse_evidence("proof:other") is None`; `parse_evidence("proof:")` is None.
  - `test_config.py::test_proven_is_a_default_obligation`: the loaded fixture pack has `proven` with `lanes == ("feature", "bug")` and `require == (Evidence("proof", "verify"),)`; `"proven" not in FLOOR_IDS`; a pack with `proven: null` drops it and lists it in `policy.disabled`.
  - In `test_conformance.py` (events built as the file's existing helpers do; `ob("proven", "proof:verify")`):
    - `test_proof_met`: a `verify_proof` event with only `backed`/`unchecked` claims and empty `missing` lists → `satisfied`, its seq in `evidence`.
    - `test_proof_missing_reasons`: two `unproven` claims, `criteria.missing [4, 7]`, `features.missing ["board"]` → `missing` with note exactly `"2 unproven claims; criteria 4, 7 unaccounted; feature board unaccounted"`; one claim → `"1 unproven claim"`; one criterion → `"criterion 4 unaccounted"`.
    - `test_no_proof_event`: → `missing`, note `NO_PROOF`.
    - `test_proof_stale`: a `step_committed` of `build/implement` after the event → `missing`, note naming both seqs (the `_step` wording: `"verify's proof check at {seq} is older than the last code change at {change}"`); a `step_committed` with key `verify/verify` after it does not stale it.
    - `test_proof_block_stops_finish`: with `policy.enforce: block` and an unproven `verify_proof`, the existing finish-audit harness in this file stops with `conformance_failed` (Success criterion 6).
  - Run the files below once before implementing to know the baseline; after implementing, update only tests that assert the whole default set: `test_config.py:2098-2099` (the pack that nulls every default also nulls `proven`, and `disabled` gains `"proven"` in its place in the order).

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_conformance.py agentflow/tests/test_config.py --import-mode=prepend -q`
Expected: FAIL on the new tests only.

- [ ] **Step 3: Implement.** `parse_evidence` refuses a `proof:` arg not in `PROOF_EVIDENCE`. Defaults: `proven: {lanes: [feature, bug], require: ["proof:verify"]}` after `red_then_green`, with a comment. `conformance._proof(cfg, events, changes) -> _Item`: the latest `verify_proof` event; `phase=step_phase(cfg, "verify")` on every unmet item so a mark-done can waive it; staleness through `_stale_by(changes, event)`; counts read defensively (`claims` not a list, an entry not a dict, a non-int number → ignored); `unchecked` never fails it. `_item` dispatches `evidence.kind == "proof"` to it. With `verify.evidence: ci` nothing changes here (the lane checks the local results the step has).

- [ ] **Step 4: Run the tests to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_conformance.py agentflow/tests/test_config.py agentflow/tests/test_feature_lane.py agentflow/tests/test_approval_ramp.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: PASS. A failure in an end-to-end test that asserts every obligation is `satisfied` and isn't about proof: give that test's pack `policy: {obligations: {proven: null}}` through its existing configure patch, never by editing the fixture pack. Then `uvx ruff@0.17.4 check .`

- [ ] **Step 5: Commit**

```bash
git add agentflow/config.py agentflow/defaults/config.yaml agentflow/conformance.py docs/agentflow-playbook.md agentflow/tests/test_conformance.py agentflow/tests/test_config.py
git commit -m "Add the proven obligation and its proof:verify evidence"
```

---

### Task 6: The `verify.feature_map` key

**Files:**
- Modify: `agentflow/config.py:485-488` (`VerifyConfig`), `:1989-1994` (loading), `:3210` (`_Validator.verify`)
- Modify: `agentflow/defaults/config.yaml:130-133` (`verify:` block)
- Modify: `docs/agentflow-playbook.md` §14 (a `verify.feature_map` line after `verify.ci_paths`)
- Test: `agentflow/tests/test_config.py`, `agentflow/tests/test_config_edit.py`

**Interfaces:**
- Consumes: `feature_map.parse`, `feature_map.MAP_MAX` (Task 4); `gitops.commit_at`, `gitops.read_blob`; `pack.checkout_root`.
- Produces: `VerifyConfig.feature_map: str = ""`.

**Depends on:** Task 4

- [ ] **Step 1: Write the failing tests:**
  - `test_config.py::test_verify_feature_map_loads`: unset → `""`; `docs/feature-map.md` → kept.
  - `test_config.py::test_verify_feature_map_validate` (parametrized over a temp pack repo with a committed map): `/abs/map.md` → error on `verify.feature_map`; `docs/../map.md` and `../map.md` → error; a path not committed on the base branch → warning `"... is not a file on <fork_from>"`; a committed file with no valid feature → warning `"... has no feature in it"`; a committed valid map → no message; unset → no message.
  - `test_config_edit.py`: add `["verify", "feature_map"]` to the parametrize list of `test_null_on_a_protected_key_is_refused_first`, and a case that proposing `(["verify", "feature_map"], "docs/feature-map.md")` is refused with `"is not a setting this page can change"`.
  - The repo's own pack: `bin/agentflow validate` still prints `0 warnings`.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py agentflow/tests/test_config_edit.py -k "feature_map" --import-mode=prepend -q`
Expected: FAIL.

- [ ] **Step 3: Implement.** Load with the existing `_optional(verify, "feature_map", "verify", str, "")`. In `_Validator.verify`, after the current checks: an absolute `PurePosixPath`, a leading `/` or `\`, a drive (`re.match(r"[A-Za-z]:", value)`) or any `..` segment → `self.error("verify.feature_map", ...)` and return. Otherwise import `feature_map` and `gitops` inside the method (as `agent_rules` does); `root = pack.checkout_root(self.repo)`; `commit = gitops.commit_at(root, self.cfg.project.fork_from) or gitops.commit_at(root, "HEAD")`; no commit → no message; `gitops.read_blob(root, commit, value, feature_map.MAP_MAX)` None → the "not a file" warning; `feature_map.parse(text, value)` empty → the "no feature" warning. Defaults line: `feature_map: ""   # a repository-relative feature map (docs/feature-map.md); "" is off. On: verify's prompt lists the features a change touches, and proven needs each accounted for`. §14 line: the key, default, what it does, validate's error and warnings, "Protected with the rest of `verify`".

- [ ] **Step 4: Run the tests to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py agentflow/tests/test_config_edit.py agentflow/tests/test_invariants.py agentflow/tests/test_explain_golden.py --import-mode=prepend -q`
Expected: PASS. Then `bin/agentflow validate` → `0 warnings`; `uvx ruff@0.17.4 check .`

- [ ] **Step 5: Commit**

```bash
git add agentflow/config.py agentflow/defaults/config.yaml docs/agentflow-playbook.md agentflow/tests/test_config.py agentflow/tests/test_config_edit.py
git commit -m "Add verify.feature_map with its validate checks"
```

---

### Task 7: The proof lane: `{features}`, the check, the reminder and the event

**Files:**
- Create: `agentflow/proof_lane.py`
- Modify: `agentflow/lanes.py` (`_StepRun` at `:597`, `Executor` bases at `:724`, the hook just before `return self._finish(sr, result)` at `:1162`, `_prompt` at `:1899`, `build_prompt`'s defaults near `:414`)
- Modify: `agentflow/config.py:140` (`PROMPT_PLACEHOLDERS` gains `"features"`)
- Modify: `agentflow/prompts/verify.md` (a `{features}` line right after the contract line)
- Test: `agentflow/tests/test_proof_lane.py` (new), `agentflow/tests/test_verify_proof.py` (none new)

**Interfaces:**
- Consumes: Tasks 1–4 and 6: `verification.read_story(run, gate_names)`, `VERIFY_KEY`; `verify_proof.step_sessions`, `read_commands`, `verified_tree`, `gate_outcomes`, `numbered_criteria`, `check`, `unbacked`, `reminder`, `event_fields`, `CLAUDE_AGENT`, `SPEC_MAX`; `feature_map.parse`, `touched`, `block`, `MAP_MAX`; `cfg.verify.feature_map`; `gitops.read_blob`, `gitops.changed_since`; `run.transcript_path(key, n)`.
- Produces:
  - `class ProofLane` with `set_features(self, sr) -> None` (called from `_prompt` for a fresh session) and `check_proof(self, sr) -> str | None` (the reminder text when one is due, else `None` after emitting `verify_proof`).
  - `_StepRun.proof_reminded: bool = False`, `_StepRun.features: tuple[str, ...] | None = None` (touched ids, computed once per step run).
  - Events: `result_reminded {key, kind: "proof", error}` (error is the fixed `"verify's evidence has unbacked claims"`), `verify_proof {key, **event_fields}`, `feature_map_unread {key, path, reason}` with `reason` one of `"not a file at the fork commit"`, `"no feature in it"`.

**Depends on:** Task 1, Task 3, Task 4, Task 6

- [ ] **Step 1: Write the failing lane tests** in `test_proof_lane.py`, built like `test_ci.to_ship` (a `bug` run with `flow.configure(..., autopilot=True)`, scripted acts, `advance`), with the verify step's acts scripted under `"verify/verify"`; a verify act writes its result with `signals.verification` and uses `tool_calls: [{"name": "Bash", "input": {"command": ...}}]`:
  - `test_unbacked_command_gets_one_reminder_then_backed` (SC1): act 1 claims `cmd: "python -m pytest -q"` with no tool call; act 2 runs it as a tool call and writes the same result → one `result_reminded` with `kind == "proof"`, the second call's prompt contains `criteria[0]` and `NO_SUCH_COMMAND` and not the claim's text; the `verify_proof` event has `claims == [{"list": "criteria", "index": 0, "verdict": "backed", "reason": ""}]` and `reminded is True`.
  - `test_still_unbacked_after_reminder_finishes_done` (SC2): both acts claim without running → exactly one `result_reminded` of kind `proof`, the step finishes `done`, the event marks the claim `unproven`.
  - `test_clean_story_no_reminder`: a gate line for a gate that passed and a criterion `gate:` bound to it → no `result_reminded`, `verify_proof` with `reminded is False`.
  - `test_codex_step_unchecked` (SC8): the step's `agent_started` names `codex` (route the verify step to the fake under a codex agent the way existing codex tests do; if no such harness exists, unit-test `check_proof`'s agent rule by monkeypatching `verify_proof.step_sessions` to return `[(1, "codex")]`) → `cmd:` claim `unchecked`, no reminder.
  - `test_features_in_prompt` (SC7): configure `verify: {feature_map: docs/feature-map.md}` and commit a two-entry map before the run starts, a build act that writes a file one entry links → the verify prompt contains that feature's id and See it work text and not the other's; the event's `features.touched` is `[that id]` and, with no account in the story, `features.missing` too.
  - `test_feature_map_unset_no_block`: key unset → the prompt has no feature-map sentence and the event has `features == {"touched": [], "missing": []}`.
  - `test_unreadable_map_event`: key set to a path not committed → one `feature_map_unread` with `reason == "not a file at the fork commit"`, no block.
  - `test_not_run_in_dry_run`: `run --dry-run` path emits no `verify_proof` (or skip the check when `self.dry_run or sr.dry`).

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_proof_lane.py --import-mode=prepend -q`
Expected: FAIL (no `verify_proof` event).

- [ ] **Step 3: Implement `proof_lane.py`** (module docstring: what it reads, at which commit, and that it never stops the step).
  - `set_features(sr)`: only for `sr.key == VERIFY_KEY` and a non-empty `cfg.verify.feature_map`; reads the map with `gitops.read_blob(self.worktree, run.state["base_sha"], path, feature_map.MAP_MAX)`; None or no feature → one `feature_map_unread` and `sr.features = ()`; else `changed = gitops.changed_since(self.worktree, base_sha)` (a `GitError` → `sr.features = ()`), `hit = feature_map.touched(...)`, `sr.features = ids`, `sr.extra["features"] = feature_map.block(hit)`. Runs once per step run (`sr.features is not None` → return).
  - `check_proof(sr)`: `events = self.run.events.read()`; `sessions = verify_proof.step_sessions(events, sr.key)`; `commands` is `None` when any session's agent is not `CLAUDE_AGENT`, else `read_commands` over the files `run.transcript_path(sr.key, n)` that exist, each opened `"rb"` in a `contextlib.ExitStack` (an `OSError` on one is skipped); `tree = verified_tree(events, sr.key)`; `outcomes = gate_outcomes(events, tree)`; `found, story = read_story(self.run, set(self.cfg.gates))`; `numbered = numbered_criteria(text)` with the spec at `self.ctx.values["spec"]` read by `gitops.read_blob(self.worktree, sr.start_head, spec, SPEC_MAX)` (no spec, no start head or None → 0); `touched = sr.features or ()` (call `set_features` first if it is None). If `unbacked(proof)` and not `sr.proof_reminded`: set it, emit `result_reminded`, return `reminder(proof)`. Else emit `verify_proof` (`key=sr.key`, `**event_fields(proof, tree=tree, agent=<last session's agent or sr.agent_name>, reminded=sr.proof_reminded)`) and return None.
  - `lanes.py`: `ProofLane` joins the `Executor` bases; `_StepRun` gains the two fields; `build_prompt` sets `values["features"] = ""` beside `gate_evidence` (an extra overrides it); `_prompt` calls `self.set_features(sr)` when `resume is None` and not `(self.dry_run or sr.dry)`, before `build_prompt`; before `return self._finish(sr, result)`:

```python
if sr.key == verification.VERIFY_KEY and not (self.dry_run or sr.dry):
    text = self.check_proof(sr)
    if text is not None:
        turn = _Turn(f"{text}\n\n{self._result_partial(sr)}", sr.session)
        continue
```

  - `verify.md`: add a line `{features}` directly after the contract line. `PROMPT_PLACEHOLDERS` gains `"features"` with a comment (`proof_lane.set_features`: the touched features of `verify.feature_map`; "" when off).

- [ ] **Step 4: Run the tests to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_proof_lane.py agentflow/tests/test_verify_proof.py agentflow/tests/test_agent_step.py agentflow/tests/test_explain_golden.py agentflow/tests/test_ci_evidence_lane.py agentflow/tests/test_invariants.py agentflow/tests/test_portability.py --import-mode=prepend -q`
Expected: PASS, explain goldens byte-identical. Then `bin/agentflow explain feature --module verify-proof` runs clean, `bin/agentflow validate` prints `0 warnings`, `uvx ruff@0.17.4 check .`

- [ ] **Step 5: Commit**

```bash
git add agentflow/proof_lane.py agentflow/lanes.py agentflow/config.py agentflow/prompts/verify.md agentflow/tests/test_proof_lane.py
git commit -m "Check verify's evidence against what ran, with one reminder"
```

---

### Task 8: Verdicts in the PR body

**Files:**
- Modify: `agentflow/verification.py:146-180` (`_lines`, `render_pr`)
- Modify: `agentflow/feature_lane.py:1931-1948` (`render_pr_body` passes the latest `verify_proof` event and `gate_names`)
- Test: `agentflow/tests/test_verification.py`, `agentflow/tests/test_feature_lane.py`

**Interfaces:**
- Consumes: the `verify_proof` event shape (Task 3); `verify_proof.UNPROVEN`, `UNCHECKED`, `REASONS` (imported inside `render_pr` to keep `verification` free of a module-level import of `verify_proof`).
- Produces: `render_pr(found, story, stale, untested=(), proof: Mapping | None = None) -> list[str]`; `verification.UNACCOUNTED = "- not accounted for: "`.

**Depends on:** Task 1, Task 3

- [ ] **Step 1: Write the failing tests:**
  - `test_render_pr_marks_verdicts`: a criterion with an `unproven` claim at its index → the line ends `✓ (unproven: no Bash call in this step ran this command)`; `unchecked` → `(unchecked: the runner does not read this agent's commands)`; `backed` → no suffix; a stale suffix and a verdict both show, stale first.
  - `test_render_pr_gate_line_unproven`: an `unproven` `gates` claim at index 0 for a gate line `tests` → a line ``- verify's line for gate `tests` is unproven: the gate failed on the verified tree`` after the story lines.
  - `test_render_pr_unaccounted`: `criteria.missing [5]`, `features.missing ["board"]` → `` - not accounted for: criterion 5; feature `board` ``; two of each → `criteria 4, 5` and `` features `a`, `b` ``; nothing missing → no line.
  - `test_render_pr_ignores_bad_proof`: an index out of range, a reason not in `REASONS`, a verdict not one of the three, a non-dict claim → no suffix and no exception; `proof=None` → today's output exactly.
  - `test_feature_lane.py::test_pr_body_shows_unproven`: a run with a verify result and a `verify_proof` event with an unproven claim → its Verification section line carries `(unproven: ...)` (SC2).

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_verification.py agentflow/tests/test_feature_lane.py -k "render_pr or unproven" --import-mode=prepend -q`
Expected: FAIL.

- [ ] **Step 3: Implement.** A reason is shown only if it is in `REASONS` (fixed text, so no code span); model text stays a code span as today. The gate line's name is `_span(gate.gate)`. Singular/plural: one number → `criterion N`, more → `criteria N, M`; features the same with each id in a code span. `render_pr_body` reads the last `verify_proof` event from the run's events and passes `set(cfg.gates)` to `read_story` when `cfg` is given.

- [ ] **Step 4: Run the tests to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_verification.py agentflow/tests/test_feature_lane.py agentflow/tests/test_verify_ci.py agentflow/tests/test_issue_status.py --import-mode=prepend -q`
Expected: PASS. Then `uvx ruff@0.17.4 check .`

- [ ] **Step 5: Commit**

```bash
git add agentflow/verification.py agentflow/feature_lane.py agentflow/tests/test_verification.py agentflow/tests/test_feature_lane.py
git commit -m "Show proven and unproven marks in the PR's Verification section"
```

---

### Task 9: The spec review line, docs, feature map entry and the release

**Files:**
- Modify: `agentflow/prompts/spec_review.md:21`
- Modify: `agentflow/pack_fix.py` (a second `Retired` entry)
- Modify: `docs/feature-map.md` (a `verify-proof` entry under `## Shipping`, right after `ship-pr`)
- Modify: `docs/agentflow-playbook.md` §8 (a "Verify proof" subsection)
- Modify: `ARCHITECTURES.md` §5 (module map and reference table: `verify_proof.py`, `feature_map.py`, `proof_lane.py`)
- Modify: `CLAUDE.md` (the architecture notes: one paragraph on the proof check, `proven` and `verify.feature_map`)
- Modify: `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` (version bump)
- Test: `agentflow/tests/test_pack_fix.py`, `agentflow/tests/test_feature_map.py`, `agentflow/tests/test_packaging.py`

**Interfaces:**
- Consumes: everything above (for the docs' names).
- Produces: nothing code uses.

**Depends on:** Task 5, Task 7, Task 8

- [ ] **Step 1: Write the failing test** in `test_pack_fix.py`: `test_spec_review_numbered_criteria_retired` — an override of `spec_review.md` holding `- success criteria that are missing\n` is found and fixed to the new line.

- [ ] **Step 2: Run it to see it fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_pack_fix.py --import-mode=prepend -q`
Expected: FAIL.

- [ ] **Step 3: Make the changes.**
  - `spec_review.md:21` becomes ``- success criteria that are missing or not a numbered list under `## Success criteria` ``. `Retired(id="spec_review-numbered-criteria", file="spec_review.md", retired_in=<the bumped version>, detect="success criteria that are missing\n", old="- success criteria that are missing\n", new="- success criteria that are missing or not a numbered list under `## Success criteria`\n")`.
  - Feature map entry (decision 10 and Resolved Q1 of the spec): id `verify-proof`, title "Check verify's evidence against what ran"; GitHub: the Verification section's `(unproven: …)`/`(unchecked: …)` marks and the not-accounted line; Files: `.agentflow/config.yaml` (`verify.feature_map`); See it work: the `verify_proof` event in `agentflow status <run>` and the `proven` line of the PR's Conformance section (needs a run), plus `bin/agentflow config show --effective verify` showing `feature_map`; Code: `feature_map.py`, `verification.py`, `conformance.py` (and `verify_proof.py`, `proof_lane.py`). `ship-pr` and `gates` are not edited.
  - Playbook §8 "Verify proof": what is checked against what, the binding rule, the one reminder, the `verify_proof` event fields, `proven` and `policy.enforce`, Codex claims `unchecked`, and the accepted V1 gap (a Bash command that edits files is not seen by the edit-order rule).
  - Version: raise `pyproject.toml` `version` and `pack.ENGINE_VERSION` to the next minor past `main` (`3.70` unless `main` moved on), rename `## [Unreleased]` to `## [<version>] - <today>` after adding under it, in `Added`: the proof check, the `proven` obligation, `verify.feature_map`; in `Changed`: the verify contract and spec review lines. Open a fresh empty `## [Unreleased]`. Set both `Retired` entries' `retired_in` to that version.

- [ ] **Step 4: Run the tests and checks**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_pack_fix.py agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_explain_golden.py --import-mode=prepend -q`
Expected: PASS. Then `bin/agentflow validate` → `0 warnings`; `uvx ruff@0.17.4 check .` → `All checks passed!`

- [ ] **Step 5: Commit**

```bash
git add agentflow/prompts/spec_review.md agentflow/pack_fix.py docs/feature-map.md docs/agentflow-playbook.md ARCHITECTURES.md CLAUDE.md CHANGELOG.md pyproject.toml agentflow/pack.py agentflow/tests/test_pack_fix.py
git commit -m "Document verify proof, ask for numbered criteria and bump the version"
```

---

## Spec coverage

| Spec | Task |
|---|---|
| A (binding fields, `CMD_MAX`, contract line, Retired) | 1 |
| B (verified tree, gate lines, `gate:`/`cmd:` criteria, transcripts, Codex) | 2, 3, 7 |
| C (check at verify's finish, one reminder, `verify_proof` event, never stops) | 3, 7 |
| D (numbered criteria, accounting) | 3, 7 |
| E (`verify.feature_map`, reader, touched features, `{features}`) | 4, 6, 7 |
| F (`proof` evidence, `proven` default, conformance) | 5 |
| G (PR body) | 8 |
| Decisions 10–11, SC 11, docs, version | 9 |
| SC 1–2 → 7 and 8; SC 3–4 → 2, 3; SC 5–6 → 3, 5; SC 7 → 6, 7; SC 8 → 3, 7; SC 9 → 6; SC 10 → every task's checks; SC 11 → 9 |
