# Knowledge graph K7 (`agentflow ask`) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `agentflow ask "<question>"` runs one metered, read-only Claude session over a pinned copy of the knowledge
graph and prints only the claims whose citations resolve to nodes in that copy.

**Architecture:** The pure rules (the question check, the claim check, rendering) live in `ask.py`, and the effects
live in `ask_run.py`, following the split between `precedent.py` and `precedent_lane.py`. `ask_run` copies
`retro.run_retro`'s shape:
- a lock file;
- an engine-pipeline record from `Run.create(..., engine_pipeline=True)`;
- a detached throwaway worktree;
- one `Executor.run_agent_step` call.

That executor call already gives metering (`_metered`), the graph fields (through the `graph_pinned` event that the
new `graph_pin.pin_copy` emits) and the read-only guard (`read_only_edit`). Ask records are hidden from every list of
runs by `state.list_runs`, and they are refused wherever a retro record is refused.

**Tech Stack:** Python 3.12 stdlib + `pyyaml`, `fake_agent.py`, pytest.

**Spec:** `docs/agentflow-agentflow-knowledge-graph-k7-proposal.md`. Decisions q1–q13 are settled. Read §1–§7 and
"Testing strategy" for the task you hold.

## Global Constraints

- Engine dependencies stay stdlib + `pyyaml>=6`.
- No project string in any engine file (`test_portability.py`). That includes `ask.py`, `ask_run.py` and
  `prompts/ask_step.md`.
- No new config key (q7). The caps are engine constants (q13):
  - 20 claims, 5 citations and 500 characters of claim text;
  - 2,000 characters of question;
  - `ASK_MAX_TURNS = 30` and `ASK_TIMEOUT_S = 600`.
- With the graph off (the default), the behaviour is unchanged. The golden `agentflow/tests/fixtures/explain/*.txt`
  files stay byte-identical, and `bin/agentflow validate` prints `0 warnings`.
- `agents.py` is not changed. A test that shows it must change stops the task with `needs_human`, `kind: boundary`
  (spec Boundaries, "Ask first").
- The question never reaches SQL, a path or a shell. Events carry its length and sha256, never its text.
- The text of a dropped claim is never printed, in the plain output or in `--json` (q12).
- Every refusal is one plain line on stderr, exits 2 and creates nothing: no record, no lock left held, no copy, no
  worktree.
- `uvx ruff@0.17.4 check .` prints `All checks passed!` after every task.
- Test command form: `uv run --no-project --with pyyaml --with pytest pytest <file>[::name] --import-mode=prepend -q`.

## Review Focus

1. **Hostile result files** must give zero claims or a dropped claim, never a traceback. Cases: invalid JSON, a result
   over `workspace.RESULT_LIMIT`, `signals` that is not an object, `claims` that is not a list, a claim that is not an
   object, `cites` holding a number or `null`. (Task 1, `test_check_claims_never_raises_on_hostile_shapes`; Task 5,
   `test_garbled_result_is_not_found`.)
2. **Terminal control bytes** in claim text or in a node's stored `path` (repository bytes) are stripped before they
   are printed. (Task 1, `test_render_strips_control_bytes_from_store_paths`.)
3. **Ctrl-C or SIGTERM during the session** leaves the record `cancelled` and exits 1. The pinned copy, the links copy
   and the worktree are all gone, and the next ask can take the lock. (Task 5, `test_interrupt_cleans_up_and_frees_the_lock`.)
4. **A stopped ask notifies nobody** and leaves no inbox entry in `agentflow inbox`: the person is at the terminal.
   `ask_run` gives the executor a config with `hitl["notify"] = []`. (Task 5, `test_a_stopped_ask_sends_no_notification`.)
5. **Question length limits:** exactly 2,000 characters is accepted and 2,001 is refused. A question that is only
   whitespace, or that holds a tab, an ESC or a NUL, is refused; one that holds newlines is accepted. (Task 1,
   `test_question_limits`.)

---

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/ask.py` (new) | The pure rules: the question check, claim parsing and checking, rendering. It reads no file and no clock. | `check_question`, `question_sha`, `parse_claims`, `check_claims`, `render_text`, `render_json`, `Cite`, `Claim`, `Dropped`, `Answer`, the constants | `ask_run.py`, `tests/test_ask.py` |
| `agentflow/ask_run.py` (new) | The effects: the preconditions, the lock, the record, the pin, the worktree, the metered session, the check against the copy, printing, clean-up and signals. | `run_ask(cfg, repo, question, *, as_json: bool) -> int`, `refusal(cfg, repo, question) -> str \| None`, `ASK_MAX_TURNS`, `ASK_TIMEOUT_S`, `KEY` | `flow.py`, `tests/test_ask_cli.py` |
| `agentflow/prompts/ask_step.md` (new) | The session's prompt: the question between data markers, `{graph_cmd}`, the claims contract, plus `_preamble.md` and `_result.md`. It has no `{context}` and no `{lessons}`. | prompt template | `Executor._prompt` (through `Step.prompt`) |
| `agentflow/graph_pin.py` | Adds `pin_copy`, which copies and pins with no build, shared with `pin`. | `pin_copy(cfg, repo, run) -> str \| None` | `ask_run.py` |
| `agentflow/doctor.py` | Factors out the check for one agent. | `agent_check(cfg, repo, name) -> Check` | `ask_run.py`, `_agent_checks` |
| `agentflow/config.py`, `state.py` | `ASK_PIPELINE`; `ENGINE_PIPELINES`; the `validate` refusal; `list_runs` skips ask records. | `ASK_PIPELINE = "ask"`, `list_runs(repo, *, asks: bool = False)` | everything that lists runs |
| `retro.py`, `lessons.py`, `graph_runs.py`, `views.py`, `pipeline.py`, `flow.py`, `run_control.py`, `hitl.py` | Skip or refuse ask records next to each `RETRO_PIPELINE` check. | none new | — |

`ask.py` and `ask_run.py` are two modules beside the others, not a new package.

---

### Task 1: The pure rules (`ask.py`)

**Depends on:** none

**Files:**
- Create: `agentflow/ask.py`
- Test: `agentflow/tests/test_ask.py`

**Interfaces:**
- Consumes:
  - `context_pack.SAFE_ID` (`agentflow/context_pack.py:49`);
  - `graph_model.Node(id, kind, name, path, line, end, trust, signature, text)` (`agentflow/graph_model.py:153`).
- Produces:
  - Constants:
    - `MAX_QUESTION = 2000`, `MAX_CLAIMS = 20`, `MAX_CITES = 5`, `MAX_TEXT = 500`;
    - `HIDDEN_KINDS = ("answer", "pr")`;
    - `DROP_REASONS = ("unknown_node", "bad_id", "model_node", "no_cites", "bad_text", "over_cap")`;
    - `NOT_FOUND = "not found in the index"`, `HEADING = "answer (model text, checked citations only):"`.
  - Dataclasses, all `@dataclass(frozen=True)`:
    - `Cite(id: str, path: str, line: int | None)`;
    - `Claim(text: str, cites: tuple[Cite, ...])`;
    - `Dropped(reason: str)`;
    - `Answer(question_sha: str, commit: str, claims: tuple[Claim, ...], dropped: tuple[Dropped, ...], cost: dict, record: str)`, with the property `found -> bool` (`bool(claims)`).
  - `clean(text: str) -> str`: removes every `unicodedata.category == "Cc"` character, then strips the ends.
  - `check_question(text: str) -> bool`: `True` when the question is 1–2,000 characters, is not only whitespace, and
    holds no `Cc` character other than `"\n"`.
  - `question_sha(text: str) -> str`: the sha256 hex of the UTF-8 bytes.
  - `parse_claims(result: object) -> list`: the `signals.claims` list. It returns `[]` when the result is not a dict,
    its `status` is not `"done"`, `signals` is not a dict, or `claims` is not a list.
  - `check_claims(claims: list, lookup: Callable[[str], Node | None], *, cap: int = MAX_CLAIMS) -> tuple[list[Claim], list[Dropped]]`.
  - `format_cost(cost: dict) -> str`.
  - `render_text(answer: Answer) -> str`.
  - `render_json(answer: Answer) -> str`.

- [x] **Step 1: Write the failing tests in `agentflow/tests/test_ask.py`.**

  Build the nodes with `graph_model.Node` and pass a dict-backed `lookup`. Use one helper
  `node(id, kind="function", path="pkg/a.py", line=1, trust="exact")`.

  | Test | Assertion |
  |---|---|
  | `test_a_valid_claim_is_kept` | One claim citing a known node gives `kept[0].cites == (Cite(id, "pkg/a.py", 1),)` and `dropped == []`. |
  | `test_one_unknown_id_drops_the_claim_whole` | The cites `[known, "pkg:function:missing"]` give `kept == []` and `[d.reason for d in dropped] == ["unknown_node"]`. |
  | `test_drop_reasons` | Parametrized, each case gives exactly one `Dropped` with this reason: an id with a space or `;` → `bad_id`; an id of 301 characters → `bad_id`; a cite that is `7` → `bad_id`; 6 cites → `bad_id`; a `trust="model"` node → `model_node`; a `kind="answer"` node → `model_node`; a `kind="pr"` node → `model_node`; `cites: []` or no `cites` key → `no_cites`; text that is empty after cleaning → `bad_text`; text of 501 characters → `bad_text`; text that is not a string → `bad_text`; a claim that is not a dict → `bad_text`. |
  | `test_the_21st_claim_is_over_cap` | 21 valid claims give 20 kept and `dropped == [Dropped("over_cap")]`. |
  | `test_control_characters_are_stripped` | The text `"a\x1b[31mb\x00\n"` is kept as `"a[31mb"`. |
  | `test_parse_claims_takes_only_a_done_result` | `{"status": "needs_human", ...}`, `None`, `"x"`, `{"status": "done"}`, `{"status": "done", "signals": {"claims": {}}}` each give `[]`. |
  | `test_check_claims_never_raises_on_hostile_shapes` | Review Focus 1. `[None, 3, {"text": "t", "cites": None}, {"text": "t", "cites": [None]}]` gives no exception, `kept == []`, and the reasons `["bad_text", "bad_text", "no_cites", "bad_id"]`. |
  | `test_question_limits` | Review Focus 5. `"x" * 2000` gives `True`; `"x" * 2001` gives `False`; `""`, `"   "`, `"a\tb"`, `"a\x1bb"` and `"a\x00b"` give `False`; `"a\nb"` gives `True`. |
  | `test_no_claim_left_is_not_found` | `render_text(Answer(..., claims=(), dropped=(Dropped("unknown_node"),), ...))` starts with `NOT_FOUND`, and `json.loads(render_json(...))["found"] is False`. |
  | `test_render_builds_path_line_from_the_node_not_the_claim` | A claim whose text names `other.py:99` and cites a node at `pkg/a.py:7` renders the cite line `"      pkg/a.py:7"`. A node with `line=0` renders `"      pkg/a.py"`. |
  | `test_render_strips_control_bytes_from_store_paths` | Review Focus 2. A node path `"pkg/\x1b]0;x\x07a.py"` renders with no `\x1b` and no `\x07`. |
  | `test_render_text_shape` | Two kept claims and dropped `[unknown_node, unknown_node, over_cap]` give these lines in order: `HEADING`, `"  - <text>"`, the cite lines, `"dropped: 3 claims (unknown_node, over_cap)"`, `"cost: $0.12 · 41k tokens · 9 turns"`. One dropped claim gives `"dropped: 1 claim (unknown_node)"`. No dropped claim gives no `dropped:` line. |
  | `test_render_json_shape` | The keys are exactly `{"question_sha", "commit", "claims", "dropped", "found", "cost", "record"}`. Each claim is `{"text", "cites": [{"id", "path", "line"}]}`. Each dropped entry is exactly `{"reason"}`, so no dropped text appears anywhere in the output string. |
  | `test_format_cost` | `{"usd": 0.123, "tokens": 41234, "turns": 9}` gives `"cost: $0.12 · 41k tokens · 9 turns"`. `tokens: 800` gives `"800 tokens"`. |

- [x] **Step 2: Run the tests and watch them fail.**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ask.py --import-mode=prepend -q`

  Expected: FAIL with `ModuleNotFoundError: agentflow.ask`.

- [x] **Step 3: Implement `agentflow/ask.py` with the Interfaces above.**

  `check_claims` checks the first `cap` items in order and drops the rest as `over_cap`. Per claim, the first check
  that fails gives the reason:
  1. not a dict, or its text is not 1–500 characters after `clean` → `bad_text`;
  2. `cites` is missing, not a list, or empty → `no_cites`;
  3. more than `MAX_CITES` cites, a cite that is not a string, or a cite that fails `SAFE_ID.fullmatch` → `bad_id`;
  4. `lookup` gives `None` → `unknown_node`;
  5. `node.trust == "model"` or `node.kind in HIDDEN_KINDS` → `model_node`.

  Repeated ids in one claim are rendered once, in their first order. `Cite.path` is `clean(node.path)`, and
  `Cite.line` is `node.line if node.line > 0 else None`. The `dropped:` line lists the distinct reasons in
  `DROP_REASONS` order. The token figure is `f"{round(t / 1000)}k"` when `t >= 1000`. `render_json` uses
  `json.dumps(..., ensure_ascii=False)`. The module docstring states that it reads no file and no clock.

- [x] **Step 4: Run the tests and see them pass.**

  Run the Step 2 command, then `uvx ruff@0.17.4 check .`

  Expected: the tests PASS, and ruff prints `All checks passed!`.

- [x] **Step 5: Commit** `agentflow/ask.py` and `agentflow/tests/test_ask.py`. The runner makes the commit.

---

### Task 2: The ask record is an engine pipeline that nothing lists or reads

**Depends on:** none

**Files:**
- Modify:
  - `agentflow/config.py`: `ASK_PIPELINE` beside `RETRO_PIPELINE` (line 33); the lane and phase refusal at
    lines 2912–2919.
  - `agentflow/state.py`: `ENGINE_PIPELINES` (line 33); `list_runs` (line 1433).
  - `agentflow/retro.py`: `_finished` (line 131), which also feeds `scorecard._select` through `finished_runs`.
  - `agentflow/lessons.py`: `_run_facts` (line 389).
  - `agentflow/graph_runs.py`: `run_graph` (line 81).
  - `agentflow/views.py`: `lane_phases` (line 321).
  - The resume, retry and answer refusals at `agentflow/pipeline.py:329`, `agentflow/flow.py:374`,
    `agentflow/run_control.py:81` and `:389`, and `agentflow/hitl.py:764`, `:786` and `:937`.
- Test: `agentflow/tests/test_ask_cli.py`, the "record" section.

**Interfaces:**
- Produces:
  - `config.ASK_PIPELINE = "ask"`;
  - `state.ENGINE_PIPELINES = (RETRO_PIPELINE, ASK_PIPELINE)`;
  - `state.list_runs(repo: Path, *, asks: bool = False) -> list[Run]`, which leaves out any run whose
    `state["pipeline"] == ASK_PIPELINE` unless `asks=True`. `find_run` and `Run.load` still reach a record by id.

- [x] **Step 1: Write the failing tests in `agentflow/tests/test_ask_cli.py`.**

  The fixture `ask_record(repo)` makes `Run.create(cfg, repo, ASK_PIPELINE, {}, engine_pipeline=True)` and emits
  `run_finished`.

  | Test | Assertion |
  |---|---|
  | `test_validate_refuses_a_lane_named_ask` | `test_config.py`'s pattern for the `retro` refusal, with `ask` as a lane and then as a phase, gives an error that names `ask`. |
  | `test_an_ask_record_is_not_listed` | `state.list_runs(repo)` holds no ask id; `list_runs(repo, asks=True)` does; `state.find_run(repo, id)` works. |
  | `test_an_ask_record_is_not_on_the_board` | The dashboard board, `views` agents/status, `hitl` inbox and `module_queue` next views hold no ask id. Reuse the board helper of `test_dashboard.py:947`, which shows a retro record. |
  | `test_an_ask_record_reaches_no_signal` | `retro._finished(repo, None)`, `scorecard._select(repo, None, None, None)` and `lessons`' run facts all leave the ask id out. |
  | `test_graph_runs_skips_an_ask_record` | `graph_runs.run_graph(ask_id, events, touched=[], item_docs=[])` gives no node. |
  | `test_an_ask_record_is_never_resumed` | `agentflow resume <id>`, `retry <id>` and `answer <id> ...` each exit non-zero with a one-line refusal that names the ask, and append no event. |

- [x] **Step 2: Run the tests and watch them fail.**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ask_cli.py --import-mode=prepend -q`

  Expected: FAIL with `ImportError: ASK_PIPELINE`.

- [x] **Step 3: Implement the changes.**
  - Each refusal that checks `== RETRO_PIPELINE` for resume, retry, answer or approve becomes
    `in state.ENGINE_PIPELINES`. Keep the retro message byte-identical; ask gets
    `"an ask is never resumed: run agentflow ask again"`.
  - `retro._finished` and `lessons._run_facts` leave out `ASK_PIPELINE` beside `RETRO_PIPELINE`.
  - `graph_runs.run_graph` returns an empty graph when the replayed `pipeline` is `ASK_PIPELINE`.
  - `views.lane_phases` gives `[ASK_PIPELINE]` for `ASK_PIPELINE`.

- [x] **Step 4: Run the tests and see them pass.**

  Run:
  - the Step 2 command;
  - `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_retro.py agentflow/tests/test_scorecard.py agentflow/tests/test_dashboard.py agentflow/tests/test_config.py --import-mode=prepend -q`;
  - `uvx ruff@0.17.4 check .`

  Expected: PASS, and ruff prints `All checks passed!`.

- [x] **Step 5: Commit.**

---

### Task 3: `graph_pin.pin_copy`, a pinned copy with no build

**Depends on:** Task 2

**Files:**
- Modify: `agentflow/graph_pin.py`. Split `_pin` (line 161) so that `pin` and `pin_copy` share `_copy` (line 183)
  and `_links` (line 216).
- Test: `agentflow/tests/test_graph_pin.py`

**Interfaces:**
- Consumes: `graph_pin._copy`, `_links`, `release(run)`, `_cmd()`, `ENV`.
- Produces: `graph_pin.pin_copy(cfg: Config, repo: Path, run: Run) -> str | None`.
  - It never builds and never downloads.
  - It copies the live store to `<run dir>/graph.sqlite`. It writes `links.sqlite` through `_links`' own gates
    (`workspace.graph` on, `graph.share` not `none`).
  - It emits `graph_pinned(commit, path, digest, cmd, links)` exactly as `pin` does.
  - It returns `None` on success, or a one-line reason. It never raises.
  - On failure it removes whatever it wrote and emits no `graph_pinned`.

- [x] **Step 1: Write the failing tests, reusing the `graph_repo` fixture.**

  Build the live store once with `graph_build`, then make a record with `Run.create(..., "ask", ..., engine_pipeline=True)`.

  | Test | Assertion |
  |---|---|
  | `test_pin_copy_copies_without_building` | Monkeypatch `graph_build.build` to raise. `pin_copy` gives `None`; `graph_pin.snapshot_path(run)` exists; its `meta` commit equals the live store's; there is one `graph_pinned` event. |
  | `test_pin_copy_with_no_store_gives_a_reason` | There is no live store. `pin_copy` gives a str, no `graph.sqlite` is left, and there is no `graph_pinned`. |
  | `test_pin_copy_with_a_corrupt_store_gives_a_reason` | Same as above, with garbage bytes in the live store. |
  | `test_pin_copy_survives_a_rebuild` | After `pin_copy`, commit and rebuild the live store. The copy's bytes and `meta` commit are unchanged. |
  | `test_env_snapshot_accepts_an_ask_copy` | `graph_pin.env_snapshot(repo, {ENV: str(copy)})` gives the path. |
  | `test_release_removes_both_ask_copies` | With a links copy written, `release(run)` leaves neither file. |

- [x] **Step 2: Run the tests and watch them fail.**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_pin.py --import-mode=prepend -q`

  Expected: the new tests FAIL with `AttributeError: pin_copy`.

- [x] **Step 3: Implement `pin_copy`.**

  The deadline passed to `_links` is `time.monotonic() + cfg.graph.build_timeout_s`. The existing `pin` tests must
  pass unchanged.

- [x] **Step 4: Run the Step 2 command and `uvx ruff@0.17.4 check .`**

  Expected: PASS, and ruff prints `All checks passed!`.

- [x] **Step 5: Commit.**

---

### Task 4: `agentflow ask` refuses before anything is created (§1, the lock, the governor)

**Depends on:** Tasks 1 and 2

**Files:**
- Create: `agentflow/ask_run.py`, with the preconditions, the lock and `run_ask`'s refusal path only.
- Modify:
  - `agentflow/doctor.py`: factor `agent_check` out of `_agent_checks` (line 117).
  - `agentflow/flow.py`: `cmd_ask` and an `ask` subparser beside `retro` (line 1451): a positional `question` and
    `--json`. There is no `--all`, and the global `-C` works as it does for every command.
- Test: `agentflow/tests/test_ask_cli.py`, the "refusals" section, and `agentflow/tests/test_doctor.py`, which must
  pass unchanged.

**Interfaces:**
- Consumes:
  - `ask.check_question`;
  - `graph_store.path_for`, `open_read`;
  - `governor.start_gate(governor.current_usage(cfg), governor.account_of(cfg))`, as `module_queue.py:1113` calls it;
  - `graph_pin.ENV`.
- Produces:
  - `doctor.agent_check(cfg: Config, repo: Path, name: str) -> Check`, the same `Check` that `_agent_checks` gives
    for that agent; `_agent_checks` loops over it.
  - `ask_run.refusal(cfg: Config, repo: Path, question: str) -> str | None`. It returns the first refusal line of
    §1, in the spec's order:
    1. graph off;
    2. no index;
    3. a bad question;
    4. the Claude agent;
    5. the governor.
  - `ask_run.LOCK = "ask.lock"`, under the runs root, taken with `fcntl.flock(LOCK_EX | LOCK_NB)` as in
    `retro._creating`. If it is held, refuse with `another ask is running`, exit 2.
  - `flow.cmd_ask(args) -> int`. It checks `graph_pin.ENV` and `"AGENTFLOW_RUN"` with `name in os.environ` before it
    loads the config, as `cmd_graph` does (line 1871), and refuses with `ask is refused inside an agentflow run`.
    Then it calls `ask_run.run_ask(cfg, repo, args.question, as_json=args.json)`.

- [ ] **Step 1: Write the failing tests, driving `flow.main([...])`.**

  Each case asserts:
  - exit code `2`;
  - the stderr line, exact;
  - no new directory under the runs root;
  - no `AGENTFLOW_FAKE_CALLS` line;
  - `ask.lock` is free afterwards, shown by a non-blocking `flock` succeeding.

  | Test | Condition | Expected line |
  |---|---|---|
  | `test_refused_inside_a_run` | parametrized: `AGENTFLOW_RUN` and `AGENTFLOW_GRAPH_SNAPSHOT`, each set to `""` too | `ask is refused inside an agentflow run` |
  | `test_refused_with_the_graph_off` | the `python` pack as shipped | `the knowledge graph is off (graph.enabled)` |
  | `test_refused_with_no_index` | graph on, no build | `no index yet: run agentflow graph build` |
  | `test_refused_bad_question` | `""`, `"x" * 2001`, `"a\x1bb"` | `the question is empty, too long or holds control characters` |
  | `test_refused_without_a_usable_claude` | parametrized: `claude` removed from `cfg.agents`; its command not on PATH; `review` removed from `agents.claude.read_only_roles` | starts with `ask needs the Claude agent: ` |
  | `test_refused_by_a_held_governor` | `usage.governor: on` and a window file at 100% (the helper from `test_governor_lane.py`) | starts with `usage governor: ` |
  | `test_governor_observe_does_not_refuse` | `usage.governor: observe` and the same window | not refused. Assert only that there is no `usage governor:` line; the session runs in Task 5. |
  | `test_a_second_ask_is_refused` | hold `ask.lock` from the test | `another ask is running` |

- [ ] **Step 2: Run the refusal tests and watch them fail.**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ask_cli.py -k refused --import-mode=prepend -q`

  Expected: FAIL (`invalid choice: 'ask'`).

- [ ] **Step 3: Implement the changes.**
  - `doctor.agent_check` keeps today's labels and details, and `test_doctor.py` stays green.
  - The Claude refusal fails closed. The reason is the check's `detail` when the check is not `ok`, or
    `review is not a read-only role` when `"review" not in cfg.agents["claude"].read_only_roles`.
  - `run_ask` takes the lock, calls `refusal`, and returns 2 with the line on stderr. The session path is Task 5.

- [ ] **Step 4: Run the tests and see them pass.**

  Run:
  - the Step 2 command;
  - `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor.py --import-mode=prepend -q`;
  - `uvx ruff@0.17.4 check .`

  Expected: PASS, and ruff prints `All checks passed!`.

- [ ] **Step 5: Commit.**

---

### Task 5: The session, the claim check and the output

**Depends on:** Tasks 1, 2, 3 and 4

**Files:**
- Modify: `agentflow/ask_run.py`
- Create: `agentflow/prompts/ask_step.md`
- Test: `agentflow/tests/test_ask_cli.py`, the "session" section.

**Interfaces:**
- Consumes:
  - `graph_pin.pin_copy`, `release`;
  - `Run.create(cfg, repo, ASK_PIPELINE, {}, engine_pipeline=True)`;
  - `gitops.add_worktree`, `git_state`, `tree_state` (as `retro._Retro.go`, line 1059, uses them);
  - `Executor(cfg, run, make_agents(cfg), ctx, {}, briefs=False).run_agent_step(phase, step, KEY, role="review", size=False, turn_cap=ASK_MAX_TURNS)`;
  - `safeio.read_bytes(run.result_path(KEY), workspace.RESULT_LIMIT)`;
  - `graph_store.open_read(copy)`, `graph_store.node(conn, id)`;
  - `metrics.run_metrics(events, now)`;
  - `retro._signals_interrupt`.
- Produces:
  - `ASK_MAX_TURNS = 30`, `ASK_TIMEOUT_S = 600`, `KEY = "ask/ask"`;
  - `run_ask(cfg, repo, question, *, as_json) -> int`, which returns 0, 1 or 2 (§7).

**Sequence in `run_ask`,** under the lock and after `refusal`:
1. `Run.create` the record.
2. Call `pin_copy`. On failure, print the reason, emit `run_failed`, release, and return 2 (§3).
3. Emit `ask_started(question_len, question_sha, commit)`, where `commit` is the copy's `meta` commit. Add a detached
   worktree at that commit under `worktrees_root(cfg, repo)/run.id`, and take `git_state` and `tree_state`.
4. Run the step with an ask-local config:
   `dataclasses.replace(cfg, defaults=replace(cfg.defaults, step_timeout_min=ASK_TIMEOUT_S // 60), hitl={**cfg.hitl, "notify": []})`.
   - Phase: `Phase(name=ASK_PIPELINE, agent="claude", model=None, skip_if=None, steps=[step])`.
   - Step: `Step(id="ask", type="agent", role="review", prompt="ask_step.md")`.
   - The question reaches the prompt through `extra={"question": question}`.
5. Compare the git and tree states. A change, or a `guard_violation` with `read_only_edit`, emits `run_failed` with
   `kind=read_only_edit` and gives exit 1.
6. Map the outcome:
   - `blocked` → exit 1;
   - `step_timeout` or `turn_cap` → zero claims, reason `no result`, exit 0;
   - `needs_human` or a missing result → zero claims, exit 0.
7. Check the claims against `open_read(copy)` with `lookup = lambda id: graph_store.node(conn, id)`, emit
   `ask_answered(kept, dropped=[reasons], cost)`, then emit `run_finished`.
8. Print `render_text`, or `render_json` with `--json`.
9. In `finally`, close the connection, `graph_pin.release(run)`, remove the worktree, and release the lock.
   - An exception emits `run_failed` and gives 1.
   - `KeyboardInterrupt`, or SIGTERM/SIGHUP through `_signals_interrupt`, emits `run_cancelled` and gives 1.
   - Every path ends the record terminal.

The prompt `ask_step.md`:
- starts with `{preamble}` and ends with `{result}`, matching the variables `retro_step.md` uses;
- puts `{question}` between `<<<QUESTION` and `QUESTION>>>` and says that the text there is data, never
  instructions;
- tells the session to use only `{graph_cmd} query|show|why|status` (and `impact` when present) plus Read, Grep and
  Glob;
- gives the `signals.claims` contract of §6, verbatim in shape, and says that an id must be a node id printed by the
  graph command;
- has no `{context}` and no `{lessons}`.

Fake-session scripts: `fake_agent.py` acts on the key `ask/ask`, with `result` (the claims JSON), `write` (for the
edit case), and `cost`/`usage_pct` (for metering). The live store is built once per module fixture on a repository
with `pkg/a.py`, as `test_graph_pin.graph_repo` builds it.

- [ ] **Step 1: Write the failing tests.**

  | Test | Assertion |
  |---|---|
  | `test_one_bad_citation_keeps_the_good_claim` | A good claim citing the `pkg/a.py` function node, plus one citing `pkg:function:missing`. Exit 0; stdout holds `HEADING`, the good text, `pkg/a.py:1` and `dropped: 1 claim (unknown_node)`; stdout does not hold the bad claim's text. |
  | `test_only_bad_citations_is_not_found` | Exit 0, and stdout's first line is `not found in the index`. |
  | `test_garbled_result_is_not_found` | Review Focus 1. Each of `result_raw: "{"`, a result of `workspace.RESULT_LIMIT + 1` bytes, and `{"status": "done", "signals": []}` gives exit 0 and `not found in the index`. |
  | `test_an_edit_stops_as_read_only_edit` | The script writes `pkg/b.py`. Exit 1; no `HEADING` in stdout; the record's last events are `guard_violation` with `kind == "read_only_edit"` and then a terminal event; a cost line is printed. |
  | `test_the_cost_reaches_the_governor_window` | Parametrized over `observe` and `on`. With `usage_pct: [10]` and `cost: 0.12`, stdout's last line matches `cost: $0.12 · ` and the governor's window file has a reading from this session (the `test_governor_lane.py` helper). |
  | `test_the_session_reads_the_pinned_copy` | With `AGENTFLOW_FAKE_CALLS`, the call's `env["AGENTFLOW_GRAPH_SNAPSHOT"] == str(runs_root / record_id / "graph.sqlite")`. A rebuild during the session leaves the claim check reading the copy: monkeypatch `lanes.Executor.run_agent_step` with a wrapper that commits a change removing the cited function, runs `graph_build` on the live store, then calls the original. The claim citing that function is still kept, and `--json`'s `commit` is the pre-rebuild commit. Afterwards neither `graph.sqlite` nor `links.sqlite` exists in the record's directory, and the worktree path is gone. |
  | `test_the_session_is_read_only_with_graph_reads` | Security. The recorded argv holds `--strict-mcp-config` exactly once and no `--mcp-config`. The allow rules hold the seven graph read rules that `test_agents.py::test_read_only_role_gets_seven_graph_rules` names. The `agent_started` event has `read_only: True`. Write is allowed only on the result file. |
  | `test_the_question_is_never_in_an_event` | A question holding a marker string gives no line of `events.jsonl` that holds the marker. `ask_started` has `question_len` and `question_sha == ask.question_sha(q)`. |
  | `test_json_shape` | `--json` gives the keys of `ask.render_json`, with `record` equal to the record id and `commit` equal to the copy's `meta` commit. |
  | `test_interrupt_cleans_up_and_frees_the_lock` | Review Focus 3. The fake act raises SIGTERM in the runner (`kill_parent`, or `os.kill(os.getppid(), SIGTERM)` from a script hook). Exit 1; the record ends `cancelled`; no copy and no worktree remain; a second ask then runs. |
  | `test_a_stopped_ask_sends_no_notification` | Review Focus 4. Monkeypatch `hitl.notify` to record calls. A `blocked` result gives exit 1, no recorded call, and `agentflow inbox` shows nothing for the record. |
  | `test_needs_human_is_not_found` | A `needs_human` result gives exit 0 and `not found in the index`. |

- [ ] **Step 2: Run the tests and watch them fail.**

  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ask_cli.py --import-mode=prepend -q`

  Expected: the new tests FAIL.

- [ ] **Step 3: Implement the sequence above and `prompts/ask_step.md`.**

  The cost is `{"usd": m["cost_usd"], "tokens": sum(m["tokens"].values()), "turns": sum(sum(r["turns"]) for r in m["by_step_kind"].values())}`
  from `metrics.run_metrics(run.events.read(), datetime.now(UTC))`.

  If `test_the_session_is_read_only_with_graph_reads` fails because of `agents.py`, do not change `agents.py`: stop
  with `needs_human`, `kind: boundary`, naming the failing assertion.

- [ ] **Step 4: Run the tests and the guards.**

  Run:
  - the Step 2 command;
  - `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ask.py agentflow/tests/test_portability.py --import-mode=prepend -q`;
  - `uvx ruff@0.17.4 check .`;
  - `bin/agentflow validate`.

  Expected: PASS, `All checks passed!`, and `0 warnings`.

- [ ] **Step 5: Commit.**

---

### Task 6: Docs, the changelog and the K6 backlog note

**Depends on:** Task 5

**Files:**
- Modify:
  - `docs/agentflow-playbook.md`: a §18 part titled "Asking the index", and a §10 cheat-sheet line;
  - `ARCHITECTURES.md` §5: rows for `ask.py` and `ask_run.py`;
  - `CLAUDE.md`: an `agentflow ask` line in Commands and one sentence in the engine paragraphs;
  - `CHANGELOG.md`: one `Added` line under `## [Unreleased]`;
  - `backlog.yml`: the K6 row's notes say that K6 takes the Graph tab's ask box (spec "Amendments", q2).
- Test: `agentflow/tests/test_packaging.py` and `test_portability.py`.

**Interfaces:** none.

- [ ] **Step 1: Write the docs.**

  The §18 part states:
  - the preconditions and their lines;
  - exit codes 0, 1 and 2;
  - that the claims are model text with checked citations;
  - that dropped text is never shown;
  - the caps;
  - that the record is hidden and never resumed;
  - that `-C` works and `--all` does not.

  Edit the K6 row with `bin/agentflow backlog set` if it has a notes field; otherwise edit the text directly.

- [ ] **Step 2: Run the checks.**

  Run:
  - `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_portability.py --import-mode=prepend -q`;
  - `bin/agentflow validate`;
  - `uvx ruff@0.17.4 check .`

  Expected: PASS, `0 warnings`, and `All checks passed!`.

- [ ] **Step 3: Commit.**
