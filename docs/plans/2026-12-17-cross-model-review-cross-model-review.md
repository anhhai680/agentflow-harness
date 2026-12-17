# Cross-model review Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a pack run one `role: review` step (`branch_review`) on another agent (Codex) than the build, held
read-only, priced, with a recorded single-model fallback and a visible "cross-model" / "single-model" line.

**Architecture:** One pure helper, `config.step_agent`, picks every step's agent. A pure rule module,
`agentflow/cross_review.py`, decides the fallback trigger and renders the Review lines from events. A small `Executor`
mixin, `agentflow/cross_review_lane.py`, holds the fallback's run-time side, so `lanes.py` only gains calls.
`CodexAgent` learns a read-only argv (`-s read-only`, `--output-last-message`, no `--add-dir`, never resumed) and
prices its stream from `agents.codex.prices`.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, pytest with `tests/fake_agent.py` and a new `tests/fake_codex.py`.

**Spec:** `docs/specs/agentflow-cross-model-review.md` (read it with this plan; section names below are its own).

## Global Constraints

- Engine imports stay stdlib + `pyyaml>=6`. No new third-party import.
- No project name in an engine file (`test_portability.py`). `agentflow/tests/` is exempt.
- Never edit `.agentflow/config.yaml` (q8) or `agentflow/tests/fixtures/explain/*.txt`. `test_explain_golden.py` stays byte-identical.
- Never invoke a disabled agent. Never resume a read-only Codex session. A review agent never commits, pushes or merges.
- No new `# noqa`, `# type: ignore` or `# pragma: no cover` (`test_invariants.py` baseline).
- `lanes.py` and `feature_lane.py` are over 1,000 lines: they gain calls only. New logic goes in `cross_review.py`, `cross_review_lane.py` and `config_validate_step_agents.py`.
- The engine defaults set `agent:` on no step and ship no `agents.codex.prices` row (Resolved Q3). `agentflow/defaults/config.yaml` is unchanged.
- No change to `guards.py`, `policy.py`, `conformance.py` or `doubt.py`'s single-model wording.
- Messages are one sentence that names the key and the fix.
- `agents.py` is on the security overlay's paths: Task 5 is planned and reviewed with `security-and-hardening` and the `security-auditor` agent.
- Every task ends with `uvx ruff@0.17.4 check .` printing `All checks passed!` and the portability gate passing:
  `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`.

## Review Focus

1. **Codex's final message is not bare JSON** (a code fence, a sentence before it). The result fails to parse, so the step falls back as `failed` and is shown single-model. It never resumes Codex for a reminder. Test in Task 6 (`test_fenced_final_message_falls_back_once`).
2. **A detail string from the agent reaches the PR body.** Only runner-made details (an exit code, `step timeout`, `idle watchdog`, a refused flag's name) go in `review_agent_fallback.detail`, never stderr or model text, and the line is cut to 80 characters. Test in Task 4 (`test_pr_line_detail_is_one_short_line`).
3. **A runner restarts mid-step after a fallback.** The resumed step stays on the agent its last `step_started` recorded, and a `retry` starts again from the step's own `agent:`. Test in Task 6 (`test_restart_after_fallback_stays_on_fallback_agent`).
4. **A `--model review=opus` override with `agent: codex`.** Codex never gets `-m opus`, and the fallback session does get it. Tests in Task 2 and Task 6 (`test_fallback_session_takes_cli_override`).
5. **A refine round re-runs `branch_review`.** Each round's attempt asks for Codex again and falls back at most once per attempt. `fix_findings` stays on the phase's agent. Test in Task 6 (`test_refine_round_reruns_review_on_codex`).

---

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/config.py` (modify) | `Step.agent`; `step_agent()`; `resolve_model` and `speculation_writes` use it | `step_agent(cfg: Config, phase: Phase, step: Step) -> str` | lanes, flow_control, conditions, validate, cross_review |
| `agentflow/config_validate_step_agents.py` (new) | `validate`: where `agent:` may be set, unknown/disabled agent, Codex read-only refusals, missing-price warning | mixin `_StepAgentChecks.step_agents(self) -> None` | `config_validate.py` |
| `agentflow/cross_review.py` (new, pure: no file, clock or `gh`) | the fallback trigger, the build agents, the review records, the label and the lines | see Task 4 | `cross_review_lane.py`, `feature_lane.py`, `pipeline.py` |
| `agentflow/cross_review_lane.py` (new) | `Executor` mixin: pick the step's agent, emit `review_agent_fallback`, switch a step run to its fallback | see Task 6 | `lanes.py` (`Executor` bases) |
| `agentflow/agents.py` (modify) | Codex read-only argv, never resumed read-only, final-message note, model on the accumulator, pricing, `cost_unknown` | see Task 5 | unchanged |
| `agentflow/lanes.py`, `flow_control.py` (modify) | calls only: `step_agent`, the mixin's hooks, the adapter's read-only note | — | — |
| `agentflow/feature_lane.py`, `pipeline.py`, `conditions.py`, `flow.py` (modify) | the PR "Review" section, the approval-page line, the `explain` agent label | calls into `cross_review` | — |
| `agentflow/config_edit.py` (modify) | `prices` and `read_only_roles` fields on every agent section | — | — |
| `agentflow/state.py` (modify) | `review_agent_fallback`'s required fields | one table row | — |
| `agentflow/tests/fake_codex.py` (new) | a scripted stand-in for `codex exec --json` | see Task 6 | lane tests |
| `agentflow/tests/fixtures/codex/` (new) | the recorded streams and their README | — | `test_agents.py`, `test_codex_fixture.py` |

---

### Task 1: Pin the Codex CLI: the result flag and a recorded stream

The spec makes this the first task (Behaviour §4 and §5). It needs a real `codex` on PATH, signed in. **If `codex` is
not found, or `codex exec --help` does not list `--output-last-message`, stop as `blocked`, naming which one.** Do not
switch to another mode and do not write a stream by hand.

**Depends on:** none

**Files:**
- Create: `agentflow/tests/fixtures/codex/fresh.jsonl`, `agentflow/tests/fixtures/codex/resume.jsonl`, `agentflow/tests/fixtures/codex/README.md`
- Test: `agentflow/tests/test_codex_fixture.py`

**Interfaces:**
- Produces: the two fixture files, plus the README's line `usage: per_turn` or `usage: cumulative`, which Task 5 reads.

- [x] **Step 1: Check the flag.** Run `codex --version`, then `codex exec --help`. Expected: the help lists `--output-last-message`. Copy the version and that help line into the README.
- [x] **Step 2: Record a fresh read-only session.** Run `codex exec --json -s read-only --output-last-message <tmp>/last.json -m gpt-5-codex "Reply with exactly {\"status\": \"done\", \"summary\": \"ok\"} and nothing else. Run no command."` from a scratch directory outside the repository, and save stdout as `fresh.jsonl`. Check that `<tmp>/last.json` holds the JSON.
- [x] **Step 3: Record one resumed turn.** Run `codex exec --json resume <thread_id> "Reply with the same JSON again."` and save it as `resume.jsonl`. Compare the two `turn.completed.usage` objects. If the resumed turn's `input_tokens` covers the first turn's too, write `usage: cumulative`; otherwise write `usage: per_turn`. Add one sentence of evidence.
- [x] **Step 4: Scrub both files.** Replace `thread_id` with `00000000-0000-4000-8000-000000000001` and any absolute path or user name with `/tmp/scratch`. Keep every `type` and every `usage` number unchanged.
- [x] **Step 5: Write the shape test**

```python
FIX = Path(__file__).parent / "fixtures" / "codex"

def test_fresh_stream_has_a_session_a_final_message_and_usage():
    events = [json.loads(line) for line in (FIX / "fresh.jsonl").read_text().splitlines() if line.strip()]
    types = [e["type"] for e in events]
    assert types[0] == "thread.started" and "turn.completed" in types
    final = [e["item"]["text"] for e in events if e["type"] == "item.completed" and e["item"].get("type") == "agent_message"]
    assert json.loads(final[-1]) == {"status": "done", "summary": "ok"}
    usage = [e for e in events if e["type"] == "turn.completed"][-1]["usage"]
    assert {"input_tokens", "cached_input_tokens", "output_tokens"} <= set(usage)

def test_readme_pins_the_usage_semantics():
    text = (FIX / "README.md").read_text()
    assert "--output-last-message" in text and ("usage: per_turn" in text or "usage: cumulative" in text)
    for name in ("fresh.jsonl", "resume.jsonl"):
        raw = (FIX / name).read_text()
        assert "/Users/" not in raw and "/home/" not in raw
```

- [x] **Step 6: Run it.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_codex_fixture.py --import-mode=prepend -q`. Expected: 2 passed.
- [x] **Step 7: Commit** (the runner commits): "Record a Codex exec stream for the cost and read-only tests".

---

### Task 2: The step-level `agent:` key and `step_agent`

**Depends on:** none

**Files:**
- Modify: `agentflow/config.py:740-783` (`Step`), `:1308-1349` (parse), `:896-912` (`speculation_writes`), `:2076-2098` (`resolve_model`)
- Test: `agentflow/tests/test_config.py`, `agentflow/tests/test_conditions.py` (the `resolve_model` tests live there, around line 712)

**Interfaces:**
- Produces: `Step.agent: str | None = None`. `step_agent(cfg: Config, phase: Phase, step: Step) -> str` (body as in the spec's Code style). `resolve_model(cfg, phase, step, role, overrides)` keeps its signature and its `source` values (`cli`, `step`, `phase`, `phase_role`, `agent_role`).

- [ ] **Step 1: Write the failing tests**

```python
# test_config.py
def test_step_agent_is_parsed_and_takes_precedence(tmp_cfg):
    cfg = load(tmp_cfg, {"agents": {"codex": {"enabled": True}},
                         "phases": {"review": {"steps": review_steps(agent="codex")}}})
    phase = cfg.phases["review"]
    review = next(s for s in phase.steps if s.id == "branch_review")
    fix = next(s for s in phase.steps if s.id == "fix_findings")
    assert review.agent == "codex" and fix.agent is None
    assert step_agent(cfg, phase, review) == "codex"
    assert step_agent(cfg, phase, fix) == "claude"          # phase.agent unset: defaults.agent

# test_conditions.py
def test_resolve_model_for_a_step_on_another_agent(cfg):
    review = cfg.phases["review"]                            # model: {default: sonnet, ...}
    step = Step(id="branch_review", type="agent", role="review", agent="codex")
    assert resolve_model(cfg, review, step, "review", {}) == ("gpt-5-codex", "agent_role")
    assert resolve_model(cfg, review, step, "review", {"review": "opus"}) == ("gpt-5-codex", "agent_role")
    assert resolve_model(cfg, review, dataclasses.replace(step, model="gpt-5"), "review", {"review": "opus"}) == ("gpt-5", "step")
    plain = dataclasses.replace(step, agent=None)            # the fallback session
    assert resolve_model(cfg, review, plain, "review", {"review": "opus"}) == ("opus", "cli")

def test_speculation_writes_reads_the_steps_own_agent(cfg):
    # a review step on codex whose codex agent has no `review` in read_only_roles: refused by name
    ...  # build the phase with agent="codex" on the review step; assert "agents.codex.read_only_roles" in the reason
```

`review_steps(**extra)` is a test helper: the engine default `review` phase's step list, with `extra` added to
`branch_review`. `load` is the file's existing way to load a patched pack.

- [ ] **Step 2: Run them to see them fail.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py agentflow/tests/test_conditions.py --import-mode=prepend -q -k "step_agent or another_agent or speculation_writes"`. Expected: FAIL (`Step` has no `agent`).
- [ ] **Step 3: Implement.** Add `agent: str | None = None` to `Step` and `agent=raw.get("agent")` to the parse. Add `step_agent` beside `for_lane`. In `resolve_model`, compute `own = step_agent(...)` and `other = own != (phase.agent or cfg.defaults.agent)`. Skip the `cli` and `phase`/`phase_role` branches when `other`, then look up `agents.<own>.models[role]`. Update the docstring. In `speculation_writes`, use `step_agent(cfg, phase, step)` per step instead of the phase's agent.
- [ ] **Step 4: Run them to see them pass,** plus the existing model tests: `... pytest agentflow/tests/test_config.py agentflow/tests/test_conditions.py agentflow/tests/test_explain_golden.py --import-mode=prepend -q`. Expected: all pass, golden files unchanged.
- [ ] **Step 5: Commit:** "Add a step-level agent key and one helper that picks a step's agent".

---

### Task 3: `validate` for step agents and Codex read-only

**Depends on:** Task 2
**Parallel group:** B

**Files:**
- Create: `agentflow/config_validate_step_agents.py`
- Modify: `agentflow/config_validate.py` (add `_StepAgentChecks` to `_Validator`'s bases; call `v.step_agents()` right after `v.agents()`), `agentflow/config_validate_steps.py:700-734` (drop the non-claude `read_only_roles` warning and update the docstring; `walk(step, step_agent(cfg, phase, step))`)
- Test: `agentflow/tests/test_config_validate_step_agents.py` (new); fix any existing test that expects the dropped warning

**Interfaces:**
- Consumes: `Step.agent`, `step_agent` (Task 2); `agents._price_row(prices, model)` for the price lookup (exact name, then prefix).
- Produces: `class _StepAgentChecks` with `step_agents(self) -> None`, and `CODEX_SANDBOX_FLAGS = ("-s", "--sandbox", "--full-auto", "--dangerously-bypass-approvals-and-sandbox", "-a", "--ask-for-approval")`.

Rules (paths are the step's `path` + `.agent` unless said otherwise):
- `agent:` on a nested step (`steps`, `review`, `fix`, `sync`) or on `record_step`/`resolve_step`/`retro_step`: error.
- `agent:` on a top-level step that is not `type: agent`, not `role: review`, edits (any of `commit`, `reconciles`, `fix_loop`, `output`, `expect`, `gates`), or sits in a phase that has a `reconciles` step: error. The message names the step and the rule.
- `agent:` naming no `agents` entry: error. Naming a disabled agent: warning, text exactly `` `agents.<name>` is disabled: step `<id>` runs on `<fallback>`, single-model ``.
- A step whose agent is `codex` and whose role is not in `agents.codex.read_only_roles`: error, `the runner can't hold it read-only: add \`review\` to \`agents.codex.read_only_roles\``.
- While `agents.codex.read_only_roles` is not empty, any `CODEX_SANDBOX_FLAGS` flag in `command[1:]` or `base_args` (split on `=` or whitespace, as `agents()` does): error at `agents.codex.command` / `agents.codex.base_args`.
- An enabled `codex` agent with a model in `models` and no price row: warning at `agents.codex.prices`, naming the model and saying its sessions count 0 toward the budgets until a row is added.

- [ ] **Step 1: Write the failing tests** (use `issues_for` / `errors` as `test_config.py` does)

```python
CODEX_ON = {"enabled": True, "read_only_roles": ["review"], "prices": {"gpt-5-codex": PRICE}}

def test_branch_review_on_codex_is_accepted(tmp_cfg):
    assert issues_for(tmp_cfg, {"agents": {"codex": CODEX_ON}, "phases": {"review": {"steps": review_steps(agent="codex")}}}) == []

@pytest.mark.parametrize("where", ["fix_findings", "plan_fixes"])
def test_agent_refused_on_an_editing_or_non_review_step(tmp_cfg, where): ...   # error at phases.review.steps[i].agent
def test_agent_refused_on_plan_review(tmp_cfg): ...      # plan phase has a reconciles step
def test_agent_refused_on_a_nested_review(tmp_cfg): ...  # build's per-task `review:`
def test_unknown_step_agent_is_an_error(tmp_cfg): ...    # agent: ghost
def test_disabled_step_agent_is_a_warning(tmp_cfg):
    issues = issues_for(tmp_cfg, {"phases": {"review": {"steps": review_steps(agent="codex")}}})
    assert [i.message for i in issues if i.level == "warning"] == [
        "`agents.codex` is disabled: step `branch_review` runs on `claude`, single-model"]
def test_codex_step_without_review_in_read_only_roles(tmp_cfg): ...
@pytest.mark.parametrize("flag", ["-s", "--full-auto", "--dangerously-bypass-approvals-and-sandbox", "--sandbox=danger-full-access"])
def test_codex_sandbox_flags_refused_while_read_only_roles_set(tmp_cfg, flag): ...   # base_args: [exec, --json, flag]
def test_codex_sandbox_flags_allowed_without_read_only_roles(tmp_cfg): ...
def test_enabled_codex_without_a_price_row_warns(tmp_cfg): ...
def test_codex_read_only_roles_no_longer_warns(tmp_cfg): ...   # the old "has no effect on `codex`" text is gone
```

- [ ] **Step 2: Run to see them fail.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_validate_step_agents.py --import-mode=prepend -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the mixin with the rules above, and the two edits in `config_validate_steps.py`.
- [ ] **Step 4: Run to see them pass,** plus `test_config.py`: `... pytest agentflow/tests/test_config_validate_step_agents.py agentflow/tests/test_config.py --import-mode=prepend -q`. Then `bin/agentflow validate` must still print `0 warnings`.
- [ ] **Step 5: Commit:** "Validate where a step agent may be set and refuse a Codex review the runner can't hold read-only".

---

### Task 4: `cross_review.py`, the pure rules, and the PR's "Review" section

The PR section lands here so that `feature_lane.py` imports the new module in the same task. Otherwise
`test_invariants.py` would fail the portability gate on an engine module that no entry point reaches.

**Depends on:** Task 2
**Parallel group:** B

**Files:**
- Create: `agentflow/cross_review.py`
- Modify: `agentflow/feature_lane.py:1945-1970` (`render_pr_body` `parts`: one entry)
- Test: `agentflow/tests/test_cross_review.py`

**Interfaces:**
- Consumes: `Config`, `Phase`, `Step`, `step_agent`, `for_lane` (config).
- Produces:
  - `CROSS = "cross-model"`, `SINGLE = "single-model"`, `REASONS = ("disabled", "not_installed", "failed", "timeout")`
  - `@dataclass(frozen=True) class ReviewRun: key: str; wanted: str; ran_on: str; model: str; reason: str | None = None; detail: str = ""`
  - `wanted_agents(cfg: Config, lane: str) -> dict[str, str]`: `"<phase>/<step id>" -> step.agent`, for the top-level steps of `lane` that set `agent:` to an agent other than their phase's.
  - `can_fall_back(cfg: Config, phase: Phase, step: Step, ran_on: str) -> bool`: `step.agent` is set, differs from `phase.agent or defaults.agent`, and `ran_on == step.agent`.
  - `fallback_trigger(*, timed_out: bool, stalled: bool, refused_flag: str | None, exit_code: int, result_error: str | None) -> tuple[str, str] | None`. `result_error is None` means a valid result was read. Order: `timed_out` → `("timeout", "step timeout")`, `stalled` → `("timeout", "idle watchdog")`, `refused_flag` → `("failed", f"refused {flag}")`, `result_error is not None` → `("failed", f"exit {exit_code}, no valid result")`, else None.
  - `build_agents(events: list[dict], configured: str) -> set[str]`: the `agent` of every `agent_started` with `role == "build"` and not `sizing`. When there are none, `{configured}`. `agent_started` carries the role; `step_started` does not.
  - `review_runs(events: list[dict], wanted: dict[str, str]) -> list[ReviewRun]`: for each key in `wanted` that has a `step_started`, take the last one (`agent` → `ran_on`, `model`). When `ran_on != wanted`, `reason`/`detail` come from the last `review_agent_fallback` of that key before it.
  - `label(run: ReviewRun, build: set[str]) -> str`: `CROSS` when `run.ran_on not in build`, else `SINGLE`.
  - `review_lines(runs: list[ReviewRun], build: set[str]) -> list[str]`, one per run: `` `<key>`: <ran_on> (<model>), <label> `` plus `: <reason text>` for a fallback. Reason texts: `disabled` → `<wanted> is disabled`, `not_installed` → `<wanted> was not installed`, `failed` → `<wanted> failed (<detail>)`, `timeout` → `<wanted> timed out (<detail>)`. `detail` is one line, at most 80 characters.
  - `summary_lines(cfg: Config, events: list[dict], lane: str, phase: str | None = None) -> list[str]`: `review_lines` over `review_runs(events, wanted_agents(cfg, lane))`, filtered to keys under `phase` when given. `configured` is the `build` phase's agent, else `defaults.agent`. Returns `[]` when no step sets `agent:`.

- [ ] **Step 1: Write the failing tests** (events built by hand, no run directory)

```python
def started(key, agent, model): return {"type": "step_started", "key": key, "agent": agent, "model": model}
def built(agent): return {"type": "agent_started", "role": "build", "agent": agent, "sizing": False}
KEY = "review/branch_review"

def test_codex_after_claude_is_cross_model():
    events = [built("claude"), started(KEY, "codex", "gpt-5-codex")]
    runs = review_runs(events, {KEY: "codex"})
    assert review_lines(runs, build_agents(events, "claude")) == ["`review/branch_review`: codex (gpt-5-codex), cross-model"]

def test_another_model_of_the_same_agent_is_single_model():      # q3
    events = [built("claude"), started(KEY, "claude", "opus")]
    assert label(review_runs(events, {KEY: "claude"})[0], build_agents(events, "claude")) == SINGLE

def test_a_fallback_is_single_model_with_its_reason():
    events = [built("claude"), {"type": "review_agent_fallback", "key": KEY, "wanted": "codex", "ran_on": "claude",
              "reason": "not_installed", "detail": ""}, started(KEY, "claude", "sonnet")]
    assert review_lines(review_runs(events, {KEY: "codex"}), {"claude"}) == [
        "`review/branch_review`: claude (sonnet), single-model: codex was not installed"]

def test_no_build_step_uses_the_configured_agent():
    assert build_agents([], "claude") == {"claude"}

@pytest.mark.parametrize("kw,expected", [
    (dict(timed_out=True), ("timeout", "step timeout")), (dict(stalled=True), ("timeout", "idle watchdog")),
    (dict(result_error="no result.json"), ("failed", "exit 1, no valid result")), (dict(), None)])
def test_fallback_trigger(kw, expected):
    args = dict(timed_out=False, stalled=False, refused_flag=None, exit_code=1, result_error=None) | kw
    assert fallback_trigger(**args) == expected

def test_pr_line_detail_is_one_short_line(): ...   # a 300-char, two-line detail renders as one line of <= 80 chars
def test_wanted_agents_and_summary_lines_from_config(cfg_with_codex_review): ...  # {"review/branch_review": "codex"}; [] for a pack with none
def test_can_fall_back_only_on_the_wanted_agent(cfg_with_codex_review): ...
def test_pr_body_has_a_review_section_only_when_a_step_sets_agent(flow_repo): ...
    # hand-emitted built/started events in a run; render_pr_body(run, cfg=cfg) has "## Review" and
    # "`review/branch_review`: codex (gpt-5-codex), cross-model"; the same run under the plain pack has no "## Review"
```

`cfg_with_codex_review` is a fixture local to the test file: the `python` fixture pack loaded with `agents.codex`
enabled and `agent: codex` on `branch_review`.

- [ ] **Step 2: Run to see them fail.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_cross_review.py --import-mode=prepend -q`. Expected: FAIL (no module).
- [ ] **Step 3: Implement** `agentflow/cross_review.py` with the interfaces above. It imports only `config` and the stdlib. In `render_pr_body`, add `_section("Review", lines) if lines else None` after `Verification`, with `lines = cross_review.summary_lines(cfg, events, lane)` when `cfg` is set (`lane` is `state["pipeline"]`).
- [ ] **Step 4: Run to see them pass,** plus the gate: `... pytest agentflow/tests/test_cross_review.py agentflow/tests/test_feature_lane.py agentflow/tests/test_invariants.py --import-mode=prepend -q`. Expected: all pass. Existing PR-body tests are unchanged, because the default pack sets no step agent.
- [ ] **Step 5: Commit:** "Add the pure cross-model review rules and the PR's Review section".

---

### Task 5: Codex held read-only and priced

Security path (`agents.py`): plan and review this task with `security-and-hardening` and the `security-auditor` agent.
The property is that a read-only Codex call has no writable place and is never resumed.

**Depends on:** Task 1
**Parallel group:** C

**Files:**
- Modify: `agentflow/agents.py:747-780` (`parse_codex_line`), `:897-1028` (`_CliAgent.run`: add `cost_unknown`), `:1110-1258` (`ClaudeAgent` comment, `CodexAgent`), `StreamAccumulator` (`cost_unknown: bool = False`)
- Modify: `agentflow/lanes.py:1964-1973` (`_set_read_only_note`: one expression)
- Test: `agentflow/tests/test_agents.py`; `agentflow/tests/test_agent_step.py:2745` (`test_a_codex_review_gets_todays_argv` asserts the old behaviour: rewrite it as below)

**Interfaces:**
- Consumes: the fixtures and the README's `usage:` line (Task 1).
- Produces:
  - `CodexAgent.takes_read_only_role = True`; `CodexAgent.read_only_note: str = CODEX_READ_ONLY_NOTE`. `_CliAgent` gets `read_only_note: str | None = None`.
  - `CodexAgent.argv(call)` for `call.read_only_role`: always a fresh argv, whatever `call.resume_session` says: `[*command, *base_args, "-m", model, *effort, (-p profile), "-s", "read-only", "--cd", cwd, "--output-last-message", str(call.result_path), prompt]`, with no `--add-dir` and no `resume`. Other calls are unchanged.
  - `CodexAgent._accumulator(call)` sets `acc.model = call.model`, so the stream is priced by the configured model name.
  - `agent_exited` carries `cost_unknown: True` only when the model has no price row (the key is absent otherwise, so existing payloads don't change).
  - `CODEX_READ_ONLY_NOTE` (in `agents.py`): the read-only note for Codex. It says that the sandbox lets nothing be written, and that the final message is the result: the result JSON object and nothing else, with no code fence. The runner writes it to the result file, and this replaces any instruction above to write the result file. It also says not to write `{progress}`.

Pricing (Behaviour §5): each `turn.completed` maps `usage` to the Claude columns: `input = input_tokens - cached_input_tokens`, `cache_read = cached_input_tokens`, `output = output_tokens`, cache writes 0. The result is priced with `estimate_cost(acc.prices, ...)`, and `acc.cost_usd` and the `agent_turn` cost carry it. With `usage: per_turn`, an invocation sums its turns. With `usage: cumulative`, the invocation's last `turn.completed` is its cost. A resumed, non-read-only session then counts its earlier turns again: that over-counts, which is the safe side for a budget, and the playbook says so (Task 8). `agent_exited.cost_estimated` already follows (`not cost_reported and cost > 0`).

- [ ] **Step 1: Write the failing tests**

```python
def test_codex_read_only_role_argv(codex_agent, call):
    for profile in (None, "agentflow"):
        argv = codex_agent(profile=profile).argv(replace(call, read_only_role=True))
        assert argv[argv.index("-s") + 1] == "read-only"
        assert argv[argv.index("--cd") + 1] == str(call.cwd)
        assert argv[argv.index("--output-last-message") + 1] == str(call.result_path)
        assert "--add-dir" not in argv and (profile is None or argv[argv.index("-p") + 1] == profile)

def test_codex_read_only_call_is_never_resumed(codex_agent, call):
    argv = codex_agent().argv(replace(call, read_only_role=True, resume_session="t-1"))
    assert "resume" not in argv and "t-1" not in argv and "-s" in argv

def test_codex_takes_read_only_role_and_has_its_own_note():
    assert CodexAgent.takes_read_only_role is True and "final message" in CodexAgent.read_only_note

def test_parse_codex_line_prices_the_recorded_stream():
    acc = StreamAccumulator(default_window=200000, model="gpt-5-codex", prices={"gpt-5-codex": PRICE})
    for line in (FIX / "fresh.jsonl").read_text().splitlines(): parse_codex_line(line, acc)
    u = last_usage(FIX / "fresh.jsonl")
    want = ((u["input_tokens"] - u["cached_input_tokens"]) * PRICE["input"] + u["cached_input_tokens"] * PRICE["cache_read"]
            + u["output_tokens"] * PRICE["output"]) / 1_000_000
    assert acc.cost_usd == pytest.approx(want) and not acc.cost_unknown

def test_parse_codex_line_without_a_price_row_is_cost_unknown(): ...   # cost 0.0, acc.cost_unknown True
def test_codex_agent_exited_says_cost_estimated_or_cost_unknown(fake_codex): ...  # through _CliAgent.run with fake_codex.py
def test_engine_defaults_ship_no_codex_prices():
    assert "prices" not in yaml.safe_load(DEFAULTS.read_text())["agents"]["codex"]

# test_agent_step.py, replacing test_a_codex_review_gets_todays_argv
def test_a_codex_review_runs_read_only_when_its_role_is_listed(flow_repo):
    ...  # roles [] -> no "-s"; roles ["review"] -> "-s read-only", "--output-last-message", no "--add-dir",
         # and the prompt carries CODEX_READ_ONLY_NOTE, not READ_ONLY_NOTE
```

- [ ] **Step 2: Run to see them fail.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agents.py agentflow/tests/test_agent_step.py --import-mode=prepend -q -k "codex"`. Expected: FAIL.
- [ ] **Step 3: Implement** the interfaces above. In `lanes._set_read_only_note`, use `getattr(sr.agent, "read_only_note", None) or READ_ONLY_NOTE`. Change nothing else in `lanes.py`.
- [ ] **Step 4: Run to see them pass.** Same command without `-k`. Expected: all pass.
- [ ] **Step 5: Commit:** "Hold a Codex review read-only with the CLI writing its result, and price Codex sessions".

---

### Task 6: Run the step on its agent, and fall back visibly

**Depends on:** Task 2, Task 4, Task 5

**Files:**
- Create: `agentflow/cross_review_lane.py`, `agentflow/tests/fake_codex.py`, `agentflow/tests/test_cross_review_lane.py`
- Modify: `agentflow/lanes.py` (`Executor` bases at :730; `run_agent_step` :813-816 and its `step_started`; `dry_agent_argv` :971; `_loop` :1026, :1044-1058, :1073), `agentflow/flow_control.py:460`, `agentflow/state.py` (required fields: `"review_agent_fallback": ("key", "wanted", "ran_on", "reason")`)

**Interfaces:**
- Consumes: `step_agent`, `resolve_model` (Task 2); `can_fall_back`, `fallback_trigger`, `REASONS` (Task 4); the Codex read-only argv (Task 5).
- Produces: `class CrossReviewLane` (an `Executor` mixin):
  - `pick_agent(self, phase: Phase, step: Step, key: str, started: dict | None, resuming: bool) -> str`: a resuming step keeps `started["agent"]`. Otherwise it is `step_agent(...)`. When that agent is not in `self.agents` and `can_fall_back` holds, it emits `review_agent_fallback(reason="disabled")` and returns the phase's agent. It never touches the disabled agent.
  - `fall_back(self, sr: _StepRun, reason: str, detail: str) -> _Turn`: emits `review_agent_fallback` with `key`, `wanted`, `ran_on`, `reason` and `detail`. It then switches `sr` to the phase's agent: `agent_name`, `agent`, and `model`/`source` from `resolve_model(cfg, phase, replace(step, agent=None), role, self.overrides)`. It clears `session`, decides read-only again, re-pins the brief, emits a fresh `step_started` (same `start_head`/`start_tree`) and returns a fresh `_Turn(self._prompt(sr), None)`.
  - `may_fall_back(self, sr: _StepRun) -> bool`: `can_fall_back(cfg, sr.phase, sr.step, sr.agent_name)`. After a switch it is False, so an attempt falls back at most once.
- `fake_codex.py`: a scripted stand-in for `codex exec --json` that shares `fake_agent.py`'s script, cursor and call log (it imports them). It emits `thread.started`, an `item.completed` `agent_message` whose text is the act's `result` as JSON (or `result_raw`), and `turn.completed` with the act's `usage`. With `--output-last-message <p>` it writes that text to `p`; otherwise it writes `$AGENTFLOW_RESULT`. Act keys: `result`, `result_raw`, `usage`, `exit`, `sleep`, `no_result`, `write {relpath: text}`.

Wiring in `lanes.py` (calls only):
- `run_agent_step`: `agent_name = self.pick_agent(phase, step, key, started, resuming)`. Compute `started`/`resuming` before the agent pick. `dry_agent_argv` and `flow_control.py:460` use `step_agent`.
- `_loop`, for an attempt where `self.may_fall_back(sr)` holds:
  - `FileNotFoundError` from `self._call` → `fall_back(sr, "not_installed", "")`. Without `may_fall_back`, re-raise.
  - After the guard check (`violations`, which stay first), compute `fallback_trigger(...)` once, reading the result at most once. A trigger → `turn = self.fall_back(...)`, `continue`. A valid result goes down the existing path with the result already read.
  - The reminder, hold and rollover branches are not reached for such an attempt.
- A budget stop, a cancel/pause and a guard violation keep today's handling: they come before the trigger.

- [ ] **Step 1: Write the failing lane tests** (`python` fixture pack, `agents.codex = {enabled: true, command: [python, fake_codex.py, exec, --json], read_only_roles: [review], prices: {...}}`, `agent: codex` on `branch_review`)

```python
def test_branch_review_runs_on_codex_and_fix_findings_on_the_phase_agent(lane): ...
    # step_started(review/branch_review).agent == "codex"; its findings open a refine round;
    # step_started(review/fix_findings).agent == "claude"; codex argv has -s read-only and --output-last-message
@pytest.mark.parametrize("reason,setup", [
    ("disabled", {"agents": {"codex": {"enabled": False}}}),
    ("not_installed", {"agents": {"codex": {"command": ["/nonexistent/codex"]}}}),
    ("failed", {"act": {"exit": 1, "no_result": True}}),
    ("timeout", {"act": {"sleep": 5}, "defaults": {"step_timeout_min": 0.01}})])
def test_each_trigger_falls_back_once_and_reruns_fresh(lane, reason, setup):
    ...  # exactly one review_agent_fallback with that reason; the next agent_started is claude with no --resume;
         # no codex call at all for "disabled"
def test_fenced_final_message_falls_back_once(lane): ...           # result_raw "```json\n{...}\n```" -> failed, no reminder
def test_needs_human_result_does_not_fall_back(lane): ...
def test_read_only_edit_does_not_fall_back(lane): ...              # act write -> read_only_edit violation, no fallback event
def test_restart_after_fallback_stays_on_fallback_agent(lane): ... # kill after review_agent_fallback; resume -> claude
def test_retry_starts_again_from_the_steps_agent(lane): ...
def test_fallback_session_takes_cli_override(lane): ...            # --model review=opus: codex argv has gpt-5-codex, claude argv opus
def test_refine_round_reruns_review_on_codex(lane): ...
def test_codex_cost_counts_and_a_hard_budget_stops_on_it(lane): ... # spend_usd includes the estimate; low hard budget -> budget_exceeded
def test_pr_body_review_line_in_each_case(lane): ...               # cross-model; single-model + reason; no section without agent:
```

- [ ] **Step 2: Run to see them fail.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_cross_review_lane.py --import-mode=prepend -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `fake_codex.py`, the mixin and the wiring above.
- [ ] **Step 4: Run to see them pass,** plus the neighbours: `... pytest agentflow/tests/test_cross_review_lane.py agentflow/tests/test_agent_step.py agentflow/tests/test_refine.py agentflow/tests/test_feature_lane.py --import-mode=prepend -q`. Expected: all pass.
- [ ] **Step 5: Commit:** "Run a review step on its own agent and fall back to the build agent, recorded and visible".

---

### Task 7: Show it on the approval page and in `explain`

**Depends on:** Task 2, Task 4
**Parallel group:** C

**Files:**
- Modify: `agentflow/pipeline.py:1165-1180` (`_review_findings`), `agentflow/conditions.py:537-542,585` (`ExplainLine`, `_explain_steps`), `agentflow/flow.py:785-795` (`_explain_row`)
- Test: `agentflow/tests/test_cross_review_views.py` (new)

**Interfaces:**
- Consumes: `summary_lines` (Task 4), `step_agent` (Task 2).
- Produces: `ExplainLine.agent: str | None = None`, set only for a step that sets `agent:`. `_explain_row` renders `[<agent>: <model>]` for such a line and `[<model>]` as today otherwise.

- [ ] **Step 1: Write the failing tests**

```python
def test_review_approval_page_shows_the_line_above_findings(flow_repo): ...
    # pipeline's "Review findings" section for phase "review" starts with the line; phase "build" gets none
def test_explain_names_the_agent_only_for_a_step_that_sets_it(flow_repo, capsys):
    ...  # "branch_review  [codex: gpt-5-codex]" and "fix_findings  [sonnet]"
```

- [ ] **Step 2: Run to see them fail.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_cross_review_views.py --import-mode=prepend -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** In `_review_findings`, put `summary_lines(cfg, run.events.read(), lane, phase)` and a blank line before the findings. Leave the doubt-review branch alone. In `_explain_steps`, set `agent=step.agent` when `step.agent` is set.
- [ ] **Step 4: Run to see them pass,** and check the golden files: `... pytest agentflow/tests/test_cross_review_views.py agentflow/tests/test_explain_golden.py agentflow/tests/test_doubt_flow.py --import-mode=prepend -q`. Expected: all pass. `bin/agentflow explain feature --module x` prints no agent label.
- [ ] **Step 5: Commit:** "Show which agent judged the branch on the review page and in explain".

---

### Task 8: Settings form, docs, changelog and version

**Depends on:** Task 3, Task 5, Task 6, Task 7

**Files:**
- Modify: `agentflow/config_edit.py:494-514` (move the `read_only_roles` list and the `prices` table fields out of `if name == "claude"`), `agentflow/tests/test_config_edit.py`
- Modify: `docs/agentflow-playbook.md`: §2's budget paragraph ("Codex steps are recorded as 0…"); §6's Claude/Codex table rows for cost and resume; a "Review on Codex" recipe under §6 `### Codex`; §14 lines.
- Modify: `docs/feature-map.md` (new entry `cross-model-review` under "Review and autonomy"), `ARCHITECTURES.md` (§5 module map: `cross_review.py`, `cross_review_lane.py`; §6: a step's agent can differ from its phase's), `docs/proposals/agentflow-slop-prevention-proposal.md` §6 (move `cross-model-review` from "Still open" to "What Shipped", written as "this change"), `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`

**Interfaces:**
- Consumes: the behaviour of Tasks 2-7, as the docs describe it.

- [ ] **Step 1: Write the failing Settings tests**

```python
def test_codex_section_lists_prices_and_read_only_roles(tmp_cfg): ...
    # the "Agent: codex" section has fields ["agents","codex","prices"] (table, PRICE_KEYS) and ["agents","codex","read_only_roles"] (list)
def test_saving_a_codex_price_row_writes_it(tmp_cfg): ...
def test_a_step_agent_edit_is_a_protected_change(tmp_cfg):
    ...  # a change to phases.review.steps[..].agent is refused as protected ("phases.review")
```

- [ ] **Step 2: Run to see them fail.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py --import-mode=prepend -q -k "codex or step_agent"`. Expected: the first two FAIL. The protected-change test may already pass: keep it as a pin.
- [ ] **Step 3: Implement the form change, then the docs.** §14 gets:
  - a `phases.<name>.steps[].agent` line: where it may be set, the fallback, "Protected with the rest of the workflow";
  - the `read_only_roles` line: it now binds Codex too (`-s read-only`, `--output-last-message`, never resumed);
  - the prices line made agent-neutral: the columns Codex uses, that its cost is an estimate, the over-count on a resumed session if Task 1 found `usage: cumulative`, and that the engine ships no Codex row.

  The recipe shows `agents.codex.enabled: true`, `read_only_roles: [review]`, an example price row marked "check the vendor's current prices", and the whole `review` phase restated with `agent: codex` on `branch_review`.
- [ ] **Step 4: Changelog and version.** Under `## [Unreleased]`: `Added` (the step `agent:` key with its fallback, Codex held read-only, Codex cost estimates) and `Changed` (Codex sessions count toward the run budget once a price row exists). Then raise `pyproject.toml` and `pack.ENGINE_VERSION` to the next minor past `main` (3.87 if `main` is still at 3.86). Rename `## [Unreleased]` to `## [3.87] - <date>` and add a fresh, empty `## [Unreleased]` above it.
- [ ] **Step 5: Run the checks.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py agentflow/tests/test_invariants.py agentflow/tests/test_portability.py --import-mode=prepend -q`, `uvx ruff@0.17.4 check .`, `bin/agentflow validate` (`0 warnings`). Expected: all pass.
- [ ] **Step 6: Commit:** "Document cross-model review and bump the version".

---

## Self-review notes

- Spec coverage: §1 → Tasks 2, 3, 6 and 7 (explain). §2 → Tasks 4 (PR) and 7 (approval page). §3 → Tasks 4 and 6. §4 → Tasks 3 and 5. §5 → Tasks 1 and 5 (budget in Task 6). §6 → Task 8. Success 1-9 map to Tasks 6, 4/6, 6, 5, 3, 5/6, 8, 8 and every task.
- `build_agents` takes `configured` as an argument because the module is pure and can't read the build phase's agent itself. `summary_lines` supplies it. It reads `agent_started.role`, because `step_started` carries no role (an equivalent reading of "steps with `role: build`").
- Task 1 needs the real `codex` CLI. Tasks 2, 3, 4 and 7 don't depend on it and can be built while Task 1 waits.
