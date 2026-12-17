# Spec: cross-model review — run `branch_review` on a different agent than build — V1

Status: proposed

**Depends on:** none

Backlog item `cross-model-review`. It is the part of `docs/proposals/agentflow-slop-prevention-proposal.md` §4.3
(Rule 3, "Separate the Builder from the Judge") that is still open (§6 "Still open"). The other half, context isolation,
already ships: every step is a fresh session. The doubt-review proposal's follow-up
(`docs/proposals/agentflow-doubt-review-proposal.md`, "Follow-ups") named the seam: a step-level `agent:` key.

## Objective

Today every step of a phase runs on the phase's agent (`phase.agent or defaults.agent`, `agentflow/lanes.py:813`). The
whole-branch review is judged by the same model family that wrote the code, so they share blind spots. A pack can't
move only the review to Codex: a phase-level `agent: codex` on `review` would also send `plan_fixes` and
`fix_findings`, which edit the tree, to Codex.

This change lets a pack put one review step on another agent:

```yaml
phases:
  review:
    steps:
      - {id: branch_review, lanes: [feature, bug], skill: "@skills.map.review", role: review,
         prompt: branch_review.md, blocks_on_findings: true, agent: codex}
```

When it holds, the runner:

- runs `branch_review` on Codex, held read-only by the runner (the model can write nowhere; the CLI writes the result
  file in the workspace's `out/` from the session's final message);
- falls back to the build agent when Codex can't run (disabled, not installed, the session fails or times out), and
  records and shows that review as **single-model**, never silently;
- prices the Codex session from its token use (`agents.codex.prices`), marked as an estimate, and counts it toward the
  run's budgets;
- shows, on the PR and on the review approval page, which agent judged the branch and whether that was cross-model.

The user is an operator who enables Codex in a pack. Success: with `agents.codex.enabled: true` and `agent: codex` on
`branch_review`, a feature run's branch review runs on Codex, its findings go through the existing refine loop
unchanged, and the PR says "cross-model". With Codex disabled, the same run reviews on Claude and the PR says
"single-model" and why.

## Decided (the human's answers to the idea questions, 2026-12-17)

- **q1, the seam — A.** A step-level `agent:` key. It overrides the phase's agent for that step only, and is validated
  like the phase key.
- **q2, which steps — A.** V1 covers the whole-branch `branch_review` in the `review` phase. The per-task review inside
  `build` and the define/plan doubt reviews (`plan_review`, `vuln_plan_review`) keep their phase's agent.
- **q3, what counts as cross-model — A.** A different agent CLI (`claude` vs `codex`) than the one that ran the build
  steps. A different model of the same agent (opus reviewing sonnet) is not cross-model.
- **q4, when the review agent can't run — B.** Fall back to the build agent, and record and show the review as
  "single-model". Never fall back silently.
- **q5, Codex read-only — A.** For a `read_only_roles` step the runner forces Codex's read-only sandbox and lets it
  write only the workspace's `out/`. `validate` refuses a Codex review step the runner can't hold read-only.
- **q6, Codex cost — A.** Estimate Codex cost from its token use with an `agents.codex.prices` table (as Claude's),
  mark it estimated, and count it toward the run's budget.
- **q7, audit — A.** Config only. The agent each step ran on is recorded in events (`step_started` already carries
  `agent`) and shown on the PR and the review page. No new policy obligation.
- **q8, this pack — A.** Engine support only: the seam, `validate`, tests on the fixture packs, and a playbook recipe.
  `.agentflow/config.yaml` keeps Codex disabled until a human turns it on in a separate change.

Settled facts carried from the idea step: only the runner commits, pushes and merges, whichever CLI reviews; findings
from a cross-model review go through `plan_fixes`/`fix_findings` and `blocks_on_findings` unchanged; the engine names no
project; a disabled agent is never invoked; there are no ADRs in the repository.

## Behaviour

### 1. The step-level `agent:` key

- `config.Step` gains `agent: str | None` (parsed from `raw.get("agent")`, as `Phase.agent` is at
  `agentflow/config.py:1362`). It is part of `phases.<name>.steps[]`, so it is **protected with the rest of the
  workflow**: only git changes it, and the Settings page needs no field for it.
- One pure helper decides a step's agent, and every place that picks one today calls it:
  `config.step_agent(cfg, phase, step) -> str` = `step.agent or phase.agent or cfg.defaults.agent`. The callers are
  `lanes.py` (`run_agent_step`, `dry_agent_argv`), `config.resolve_model`, `config.speculation_writes`,
  `flow_control.py:460`, and `config_validate_steps.py`'s `read_only_roles` walk.
- **Where it may be set (from q2).** `validate` accepts `agent:` only on a top-level `agent`-type step with
  `role: review` that edits nothing (none of `commit`, `reconciles`, `fix_loop`, `output`, `expect`, `gates`), in a
  phase that has no `reconciles` step. That admits `branch_review` (and the vuln lane's `vuln_branch_review` and
  `vuln_review`, which have the same shape) and refuses the doubt reviews, the per-task review (a nested `review:`
  step) and every editing step, with a message that names the step and the rule. The engine defaults set `agent:` on
  no step.
- **Values.** `validate` refuses an `agent:` that names no entry of `agents` (an error, as for the phase key). An
  `agent:` that names a **disabled** agent is a warning: "`agents.<name>` is disabled: step `<id>` runs on
  `<fallback>`, single-model". It is not an error, because q4 makes the fallback a supported path.
- **Model.** When the step's agent differs from its phase's, `resolve_model` skips the phase's `model:`, because it names
  the phase agent's models (the `review` phase sets `model: {default: sonnet, …}`, which Codex can't run). The step's own
  `model:` comes first, then `agents.<step agent>.models[role]`. A `--model <phase>=<m>` CLI override names the phase
  agent's models, so `resolve_model` skips it too for a step whose agent differs from its phase's (Resolved Q2). The
  `model_source` of that step's `step_started` and `explain` show where the model came from (the step's `model:` or the
  agent's `models[role]`, never the CLI override). The fallback session runs on the phase's agent and still takes the
  override.
- **`explain` and `--dry-run`** show the agent a step would run on, and print an agent only for a step that sets
  `agent:`. The golden files `agentflow/tests/fixtures/explain/*.txt` stay byte-identical: the `python` fixture pack
  sets no step agent.

### 2. Cross-model, recorded and shown (q3, q7)

- A pure rule module, `agentflow/cross_review.py` (it reads no file, clock or `gh`), works from a run's events:
  - `build_agents(events)`: the agents of the run's `step_started` events whose step has `role: build`. With none, it
    falls back to the configured agent of the `build` phase.
  - `review_runs(events)`: one record per `role: review` step that set `agent:`: the step key, the agent and model it
    ran on, the agent it asked for, and the fallback reason, if any.
  - `label(review, build_agents)`: `cross-model` when the agent it ran on is not among the build agents, else
    `single-model`.
- `step_started` already records `agent` and `model`. A fallback adds one event (§3). The run's state needs no new
  field: views read the events.
- **PR body.** `feature_lane`'s PR body gains a "Review" section (rendered by `cross_review`, and only when a step set
  `agent:`). It has one line per such step, for example:
  - `` `review/branch_review`: codex (gpt-5-codex), cross-model ``
  - `` `review/branch_review`: claude (sonnet), single-model: codex was not installed ``
- **Review approval page.** The "Review findings" section (`phase_approval.show: review_findings`) of the `review`
  phase gets the same line above its findings. The define/plan doubt-review line in `doubt.py` ("…, single-model; …")
  does not change: those steps can't set `agent:` in V1.
- No new obligation and no `conformance.py` change (q7).

### 3. Fallback when the review agent can't run (q4)

- **Fallback agent:** the agent the step would run on without its `agent:` (`phase.agent or defaults.agent`), which is
  the build agent in every default lane. Its model is resolved as if the step set no `agent:`.
- **Triggers:**
  1. `disabled`: the step's agent is not in the runner's enabled agents (`make_agents`). The runner falls back before
     any call and never invokes the disabled agent.
  2. `not_installed`: the agent's command can't be started (the program is not found).
  3. `failed`: the session ended without a valid result file (a non-zero exit, or an exit with no result or a result
     that does not parse).
  4. `timeout`: the step timeout or the idle watchdog ended the session.
- **Not triggers:** a valid result of any status (`done` with findings, `needs_human`, `blocked`), a guard violation
  (for example `read_only_edit`), a budget stop, or a cancel or pause. These keep today's handling on the agent that ran.
- **What the runner does:** it emits `review_agent_fallback` with `key`, `wanted` (the step's agent), `ran_on` (the
  fallback), and `reason` (one of the four above, plus a short detail such as the exit code). Then it starts a **fresh**
  session of the step on the fallback agent. It never resumes the other agent's session id. Each step attempt falls back
  at most once. If the fallback session also fails, the step fails as any step does today.
- **Shown:** the PR's "Review" line and the approval page say `single-model` with the reason (§2). `status` and the
  inbox need no change.
- **Resume:** a runner that restarts after `review_agent_fallback` keeps the step on the fallback agent for that
  attempt. A `retry` of the step starts again from the step's own `agent:`.

### 4. Codex held read-only (q5)

- `CodexAgent` honours `AgentCall.read_only_role`: `takes_read_only_role` becomes true for it, and
  `agents.codex.read_only_roles` takes effect. `validate`'s warning "only the claude agent's calls are read-only: this
  has no effect on `codex`" (`config_validate_steps.py`) is removed.
- **For a `read_only_roles` call, the runner always:**
  - passes Codex's read-only sandbox, whatever the pack's `profile` says (a CLI flag overrides the profile);
  - gives the model **no writable place at all**: the argv is `-s read-only --cd <worktree>` plus
    `--output-last-message <out>/<result file>` (Resolved Q1), and no `--add-dir`. The CLI itself writes the session's
    final message to the result path, outside the sandbox, so nothing the model runs can write anywhere. For a
    read-only Codex call the step's brief therefore tells Codex to make its final message the result JSON and nothing
    else, instead of telling it to write the result file. The plan's first task checks that the installed CLI's
    `codex exec --help` lists `--output-last-message`; if it doesn't, the step is `blocked`, not changed to another mode;
  - starts a fresh session. `codex exec resume` takes no sandbox flag, so a read-only Codex session is **never
    resumed**: a continuation (an answer to `needs_human`, a refine round of the step) starts a fresh session with the
    continue prompt.
- **What already holds, whichever agent ran:** the runner snapshots the tree before the step and refuses a read-only
  step's edits (`_read_only_edits_left`, `read_only_edit`), and only the runner commits.
- **`validate` refuses** (errors, at the step or the agent's key):
  - a step whose `agent:` is `codex` and whose role is not in `agents.codex.read_only_roles` ("the runner can't hold it
    read-only: add `review` to `agents.codex.read_only_roles`");
  - while `agents.codex.read_only_roles` is not empty, the Codex sandbox and approval flags in `command`'s arguments
    and `base_args`: `-s`, `--sandbox`, `--full-auto`, `--dangerously-bypass-approvals-and-sandbox`, `-a`,
    `--ask-for-approval`. This mirrors the claude agent's refusal of `--tools`, `--settings` and the others while its
    `read_only_roles` is not empty.
- `config.speculation_writes` checks the step's own agent (`step_agent`) instead of the phase's.
- These changes touch `agents.py`, a path of the pack's security overlay. The plan and the review of this module use
  the `security-and-hardening` skill and the `security-auditor` agent.

### 5. Codex cost (q6)

- `parse_codex_line` prices each `turn.completed` from its `usage` with `acc.prices` (the agent's `prices[model]`), using
  the existing columns: uncached input (`input_tokens − cached_input_tokens`) at `input`, `cached_input_tokens` at
  `cache_read`, and `output_tokens` at `output`. The cache-write columns are 0 for Codex. Whether `usage` is cumulative
  over the session or per turn must be pinned from a recorded `codex exec --json` stream in a test fixture before the
  sum is written. The plan's first task records one.
- The session's cost is an estimate (`cost_estimated: true` on `agent_exited`, as for an unreported Claude session).
  It is added to the run's spend like any session's, so `run_budget_usd` and `run_budget_hard_usd` count it.
- **No price row** for the session's model: the cost stays 0 and `agent_exited` carries `cost_unknown: true`. `validate`
  warns when an enabled `codex` agent has a model in `models` with no row in `agents.codex.prices`.
- **The engine defaults ship no Codex price row** (Resolved Q3): Codex is disabled by default, and the engine carries no
  vendor price that nobody in the run can check. The playbook's "Review on Codex" recipe shows an example row, and the
  missing-price warning tells an operator who enables Codex to add verified prices. `agentflow/defaults/config.yaml`'s
  `agents.codex` block is unchanged.
- `agents.claude.session_budget_usd` stays Claude-only. A per-session cap for Codex is deferred.

### 6. Settings page, docs and the record

- **Settings form** (`config_edit._catalog`): the `prices` table field and the `read_only_roles` list field move out of
  the `name == "claude"` branch, so the `Agent: codex` section shows them too. The other claude-only fields stay where
  they are. No new protected key: `phases.<name>.steps[].agent` is protected with the workflow.
- **Playbook §14:**
  - a new line `phases.<name>.steps[].agent`: where it may be set, the fallback, and "Protected with the rest of the
    workflow";
  - `agents.<name>` and `read_only_roles`: the key now binds Codex too, and how;
  - a new line `agents.codex.prices` (or the prices line made agent-neutral): the columns Codex uses, and that its cost
    is an estimate.
- **Playbook elsewhere:** §2's budget paragraph ("Codex steps are recorded as 0, so the budget does not count them") and
  the Claude/Codex table row at line 239 say that Codex cost is now estimated from `agents.codex.prices` and counted. A
  short recipe, "Review on Codex", shows the pack lines: `agents.codex.enabled: true`, `read_only_roles: [review]`, a
  price row, and `agent: codex` on `branch_review` (which means restating the `review` phase's steps, since `phases`
  is protected and replaced whole).
- **`docs/feature-map.md`:** a new entry `cross-model-review` (the step `agent:` key, the fallback, the PR's "Review"
  section). `test_feature_map.py` stays green.
- **`ARCHITECTURES.md`:** one line in the module map for `cross_review.py`, and the run lifecycle's note that a step's
  agent can differ from its phase's.
- **`docs/proposals/agentflow-slop-prevention-proposal.md` §6:** move `cross-model-review` from "Still open" to the
  "What Shipped" table once the PR merges. That is a record edit in the same change, written as "this change".
- **`CHANGELOG.md`** under `## [Unreleased]`: `Added` (the step `agent:` key with fallback, Codex held read-only,
  Codex cost estimates) and `Changed` (Codex sessions now count toward the run budget once a price row exists).
- The version bump follows CLAUDE.md "Changelog and versions". `.agentflow/config.yaml` is not touched (q8).

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_cross_review.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_agents.py agentflow/tests/test_config.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py agentflow/tests/test_feature_map.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_explain_golden.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q   # the portability gate
uvx ruff@0.17.4 check .                        # must print "All checks passed!"
bin/agentflow validate                         # must print "0 warnings" (this pack is unchanged)
bin/agentflow explain feature --module x       # no agent line: the pack sets no step agent
```

The full suite (`engine_tests`) runs in the verify gate and in CI.

## Project structure

```
agentflow/config.py                 Step.agent; step_agent(); resolve_model and speculation_writes use it
agentflow/config_validate_steps.py  where `agent:` may be set; unknown/disabled agent; Codex read-only refusals;
                                    the non-claude read_only_roles warning removed; the missing-price warning
agentflow/cross_review.py           NEW, pure: build_agents, review_runs, label, PR/approval-page lines
agentflow/lanes.py                  run_agent_step and dry_agent_argv pick the step's agent; the fallback hook
                                    (kept small: the decision lives in cross_review.py)
agentflow/flow_control.py           step_agent at :460
agentflow/agents.py                 CodexAgent: read_only_role argv (-s read-only, --output-last-message, no --add-dir),
                                    never resumed read-only; parse_codex_line prices
agentflow/feature_lane.py           the PR body's "Review" section (a call into cross_review; no logic added here)
agentflow/config_edit.py            prices and read_only_roles fields on every agent section
agentflow/tests/test_cross_review.py  NEW
agentflow/tests/fixtures/codex/     NEW: a recorded `codex exec --json` stream for the cost test
agentflow/tests/test_agents.py, test_config.py, test_config_edit.py, test_refine.py   cases below
docs/agentflow-playbook.md, docs/feature-map.md, ARCHITECTURES.md, CHANGELOG.md, pyproject.toml, agentflow/pack.py
```

`lanes.py` and `feature_lane.py` are already far over the 1,000-line limit, so new logic goes into `cross_review.py`
and they gain only calls. No change to `guards.py`, `policy.py`, `conformance.py`, `.agentflow/**` or the explain golden
files.

## Code style

The helper is the one place a step's agent is chosen, written like the code around it:

```python
def step_agent(cfg: Config, phase: Phase, step: Step) -> str:
    """The agent a step runs on: its own `agent:`, else its phase's, else `defaults.agent`."""
    return step.agent or phase.agent or cfg.defaults.agent
```

`cross_review.py` takes events and returns plain data or lines; it never reads the run directory, the clock or `gh`.
Messages are one sentence that names the key and the fix, as `validate`'s other messages are.

## Testing strategy

All with `fake_agent.py` and the fixture packs. No test calls a real model, `codex`, `gh` or the network.

- `test_cross_review.py` (pure): `label` for codex-after-claude (`cross-model`), claude-after-claude with another
  model (`single-model`, q3), a fallback (`single-model` with its reason), and no build step (the configured agent);
  `review_runs` from a hand-built event list; the PR lines, byte for byte.
- `test_config.py` / validate: `agent:` parsed on a step; `step_agent` precedence; `resolve_model` skips a
  `--model <phase>=<m>` override for a step on another agent, and `model_source` shows that (Resolved Q2); `agent:`
  refused on a nested review, on `plan_review` (a phase with a `reconciles` step), and on `fix_findings` (edits); an
  unknown agent is an error and a
  disabled one a warning; `agent: codex` without `review` in `agents.codex.read_only_roles` is an error; `-s`,
  `--full-auto` and `--dangerously-bypass-approvals-and-sandbox` in Codex `base_args` are refused while its
  `read_only_roles` is set; a step on another agent skips the phase `model:`; the missing-price warning.
- `test_agents.py`: Codex argv for a `read_only_role` call has `-s read-only`, `--cd <worktree>` and
  `--output-last-message <out>/<result file>`, and no `--add-dir`, with a pack `profile` too; no resume argv is ever
  built for a read-only call; `parse_codex_line` prices the recorded fixture stream (cached and uncached input, output)
  and leaves cost 0 with `cost_unknown` when there is no price row. The engine defaults carry no `agents.codex.prices`
  row (Resolved Q3).
- Lane tests (the `python` fixture pack with a second fake agent standing in for `codex`):
  - `branch_review` runs on it and `step_started.agent` says so; its findings open a refine round whose
    `fix_findings` runs on the phase's agent;
  - each fallback trigger (disabled, not installed, a failed exit, a timeout) emits `review_agent_fallback` once and
    reruns the step fresh on the phase's agent;
  - a valid `needs_human` result and a `read_only_edit` violation do **not** fall back;
  - the PR body's "Review" line in each case;
  - the run's spend includes the estimated Codex cost and a hard budget stops on it.
- `test_config_edit.py`: the `Agent: codex` section lists the prices table and the `read_only_roles` list, and a save
  of a Codex price row writes it. `phases.<name>.steps[].agent` is reported as a protected change.
- `test_explain_golden.py` unchanged and passing. `test_invariants.py` passes: each changed or new key has its §14 line
  and a field or protection.

## Boundaries

- **Always:** route every agent choice through `step_agent`; fall back only on the four triggers, always with the event
  and the visible `single-model` label; start a fresh session after a fallback and for every read-only Codex call; run
  `uvx ruff@0.17.4 check .`, the portability gate and the touched test files before calling a task done; bump the
  version and add the changelog lines.
- **Ask first:** letting `agent:` on any other step (per-task review, doubt reviews, editing steps); a new policy
  obligation; a per-session spend cap for Codex; changing `doubt.py`'s single-model wording.
- **Never:** edit `.agentflow/config.yaml` (q8) or `agentflow/tests/fixtures/explain/*.txt`; invoke a disabled agent;
  resume a read-only Codex session; let a review agent commit, push or merge; add a third-party import; name a project in
  the engine.

## Success criteria

1. A pack with `agents.codex` enabled, `read_only_roles: [review]` and `agent: codex` on `branch_review` runs that step
   on Codex (`step_started.agent == "codex"`), and every other step of `review` (`plan_fixes`, `fix_findings`) on the
   phase's agent.
2. That run's PR body has a "Review" section saying `` `review/branch_review`: codex (<model>), cross-model ``. A run
   whose review fell back says `single-model` and the reason. A pack that sets no step `agent:` gets no new section.
3. Each of `disabled`, `not_installed`, `failed` and `timeout` emits exactly one `review_agent_fallback` and reruns the
   step in a fresh session on the phase's agent. A valid result of any status, a guard violation, a budget stop and a
   cancel never fall back.
4. A read-only Codex call's argv always carries `-s read-only` and `--output-last-message` to the result path, and no
   `--add-dir`, with or without a pack `profile`. The model has no writable place; the CLI writes the result file. No
   read-only Codex call is ever resumed.
5. `validate` refuses `agent:` outside the allowed steps, an unknown agent, a Codex review step without `review` in
   `agents.codex.read_only_roles`, and Codex sandbox flags in `command`/`base_args` while its `read_only_roles` is set.
   It warns for a disabled step agent and a Codex model with no price row. `bin/agentflow validate` on this pack still
   prints `0 warnings`.
6. A Codex session's cost is estimated from the recorded stream's usage and `agents.codex.prices`, marked
   `cost_estimated`, and counted in the run's spend and budgets. Without a price row it is 0 and `cost_unknown`.
7. The Settings page's `Agent: codex` section edits `prices` and `read_only_roles`. Playbook §14 has the new and changed
   lines, and `test_invariants.py` passes.
8. `docs/feature-map.md` has the `cross-model-review` entry and `test_feature_map.py` passes.
9. `test_explain_golden.py` passes byte-identical, `uvx ruff@0.17.4 check .` passes, and `test_packaging.py` passes after
   the bump. No new `# noqa`, `# type: ignore` or `# pragma: no cover`.

## Out of scope (deferred)

- **Cross-model per-task review and doubt reviews** (`build`'s nested `review`, `plan_review`, `vuln_plan_review`). q2
  keeps V1 to `branch_review`. The doubt page keeps saying single-model.
- **Turning Codex on in this pack.** q8: a human does it in a separate change.
- **A `cross_model_review` policy obligation.** q7: config only.
- **Any-model-differs as cross-model** (opus reviewing sonnet). q3.
- **A per-session spend cap for Codex** (`session_budget_usd` on `codex`).
- **Stopping instead of falling back**, or a per-step `fallback:` choice. q4 chose fallback. A pack that wants a stop
  can be a later key.
- **A third agent adapter** (another CLI). Only `claude` and `codex` exist in `agents.ADAPTERS`.

## Open Questions

None.

## Resolved

**Resolved (2026-12-17, grilling, each as recommended by the grilling step; Q3 takes option B, not the option this
spec had marked recommended)**

- **Q1 — How Codex gets a result file under its read-only sandbox.** Option A: `-s read-only --cd <worktree>` plus
  `--output-last-message <out>/<result file>`; the CLI writes the result outside the sandbox, nothing the model runs can
  write, no `--add-dir`; the brief asks Codex to make its final message the result JSON; the plan's first task checks the
  flag in `codex exec --help` and the step is `blocked` if it is missing (Behaviour §4, Testing strategy, Success 4).
- **Q2 — `--model <phase>=<m>` for a step on another agent.** Option A: skipped for a step whose agent differs from its
  phase's, as the phase's `model:` is; `explain` and `model_source` show it; the fallback session still takes it
  (Behaviour §1 "Model", Testing strategy).
- **Q3 — Default Codex prices.** Option B: no default row; the playbook recipe shows an example and `validate` warns when
  an enabled `codex` agent has a model with no price row (Behaviour §5, Testing strategy).
- **Q4 — Which steps may set `agent:`.** Option A: keep the shape rule as written, which also admits the vuln lane's
  `vuln_branch_review` and `vuln_review`; the engine defaults set `agent:` on no step (Behaviour §1 "Where it may be
  set").
- Cross-reference note: the Decided q5 line says "write only the workspace's `out/`"; Resolved Q1 refines how: the
  model writes nothing and the CLI writes the result file there.
