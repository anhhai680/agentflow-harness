# Spec: Vuln lane: run the full plan-to-review workflow when the upgrade is a major bump — V1

Status: proposed

**Depends on:** none

Module `issue-191`, from GitHub issue #191 ("Vuln lane: run the full plan-to-review workflow when the upgrade is a major
bump"). The issue is the design. This spec writes it down as the module's contract, adds what the code shows, and
records the five answers to the run's idea questions (the run's `questions.md`, each answered as recommended: D1–D5).

In short:

- A new pure module, `agentflow/vuln_bump.py`, decides whether a vuln run's upgrade is a **major bump**. It uses two
  signals from the triage's facts: the `bump` label, and the first non-zero version component. Either one is enough.
- A new check `vuln_major_bump` and a named condition `major_bump` (`on_unknown: false`) let the engine defaults run
  extra steps only for a major vuln run. Before triage, and in `explain`, the condition is false, so the short path is
  unchanged.
- A major vuln run gets the full workflow: a plan (with reconcile and a doubt review) and its approval, a per-task build
  with per-task review, a runner-only `advisory_cleared` probe after the build, verify, a whole-branch review, then the
  existing `vuln_review`, then ship. Patch and minor runs keep today's path exactly.
- A vuln run gets a plan key with no module, `vuln-<slug>`, so its plan can be written and found again on resume.
- Policy obligations make conformance report a major run that skipped the plan approval or the branch review. A
  major run is never auto-merged (D4).
- The approved vuln spec (`docs/specs/agentflow-vuln-fix-proposal.md`) is amended to point here (D1).

## Objective

Today a `vuln` run treats every bump the same way. A human approves the triage (`define`). Then one `patch` session
upgrades the package and fixes whatever breaks, followed by `verify` and the supply-chain-focused `vuln_review`. The
vuln spec chose this on purpose: its Boundaries say "the fix is a major bump (the triage approval covers this)"
(`docs/specs/agentflow-vuln-fix-proposal.md`, "Boundaries"). The triage prompt says the same: "A major bump is not a
stop… the human's approval of this phase is the approval of the bump" (`agentflow/prompts/vuln_triage.md:14`).

A major version bump can break the code that uses the package, and one session that "fixes whatever breaks" has no
plan a human approved, no per-task review, and no review of the whole branch for correctness. Only the supply-chain
review looks at it. For a major bump, the run should take the normal workflow: plan the migration, review the plan
before anything is built, build it task by task with per-task review, then review the whole branch.

What the code has today (checked at `c5559292`):

- Triage records `signals.triage` with `bump` (`patch|minor|major`), `current_version` and `target_version`
  (`agentflow/prompts/vuln_triage.md:13`). The runner cleans them with `hitl.clean_fact` into `runs/<run>/triage.md`
  and a `triage_rendered` event whose `facts` map holds the cleaned strings (`flow_control.py:623`, `_render_triage`).
- The `plan` phase holds only feature steps (`agentflow/defaults/config.yaml:337`–`343`), so a vuln run's plan phase
  shows "all steps skipped".
- The `build` phase: the vuln lane has `advisory_red` (`:368`) and one `patch` step (`:369`). The per-task `build` step
  (`:351`) is feature-only, and the phase's `skip_if: build_done` is feature-only too (`build_done` at `:245`).
- The `review` phase: `branch_review` is `[feature, bug]` (`:393`), so a vuln run gets only `vuln_review` (`:395`).
- Obligations: `plan_approved` is feature-only (`:184`), and the vuln lane has `vuln_reviewed` (`:187`).
- Plans are keyed by module, and a vuln run has none. `plan_target` is `""` without a module (`conditions.py:79`) and
  `sources.find_plan` returns None for an empty module (`sources.py:254`). There is nowhere to write or find a vuln plan.
- `bug_eval._run_gate_step` (`bug_eval.py:294`) handles `expect: advisory_present` on a gate step
  (`_run_probe_step`, `:273`), but not `expect: advisory_cleared`. A gate step with that expectation would run as a
  plain gate step and never probe.
- `config_validate_lanes.vuln_lane` (`config_validate_lanes.py:126`) requires a vuln step for each of the two
  expectations.
- `policy.applicable` (`policy.py:13`) already supports an obligation's `when:`. An unknown result counts as holding.
- `auto_merge.eligibility` (`auto_merge.py:79`) already gets the run's events and the lane, and already refuses a vuln
  run that changed code (`vuln_code_change`).

**Who benefits:** an operator who runs the `vuln` lane on a repository whose upgrades sometimes cross a major
version. A major upgrade then gets a plan they approve and a branch review before the PR. Patch and minor upgrades
stay as fast as today.

## Assumptions

1. The triage's facts in the last `triage_rendered` event are the only input to the major-bump decision. The runner
   already cleaned them (`hitl.clean_fact`), and a refine round of `define` emits a new event, so the last one wins.
   The engine parses no lockfile and asks no registry (vuln spec, "Decided behaviour").
2. A vuln run always has a slug: intake sets `slug` to `slugify("<package>-<first advisory id>")` (`vuln.py:704`,
   `:829`). The plan key is built from it, so it is stable across a resume (the run's params are stored).
3. No engine code special-cases the step ids `plan`, `plan_review`, `build` or `branch_review` (checked by grep: none
   outside the tests and `pack_fix.py`'s retired text). So new steps with new ids get the same runner behaviour (doubt
   review, `reconciles`, `foreach: plan_task`, per-task review, small plan, batching, waves) from their fields alone.
   The plan re-checks this point.
4. The `route` profiles apply only to `route.lanes` (`[feature]` by default), so a vuln run is never sized. This change
   doesn't add `vuln` there.
5. `conditions`, `policy` and `phases` are already protected keys (`config_edit._PROTECTED_KEYS`,
   `config_edit.py:74`–`89`). New entries under them are no new config key, so no Settings field is needed (the issue
   asks the plan to confirm this).

## Design

### 1. Detection: `vuln_bump.py` (new, pure)

`agentflow/vuln_bump.py` reads no file, clock, git or `gh`. It holds:

- `parse_version(text: str) -> tuple[int, ...] | None`. It strips surrounding whitespace and backticks and one leading
  `v` or `V`, then takes the leading run of dot-separated decimal components (`4.0.0-rc.1` → `(4, 0, 0)`,
  `v2.1` → `(2, 1)`). It returns None when there is no leading digit or the text is longer than 64 characters.
- `assess(facts: Mapping[str, object]) -> Assessment`, where `Assessment` is a frozen dataclass
  `(major: bool, reason: str)`. The rule:
  1. `label` is `str(facts.get("bump") or "").strip().lower()`. It is *usable* when it is one of `patch`, `minor`,
     `major`.
  2. The versions are *usable* when both `current_version` and `target_version` parse. Missing components count as
     `0` (`3` → `3.0.0`) when the two are compared.
  3. The versions *differ at the first non-zero component* when the index of the first non-zero component of the
     current version holds a different value in the target. If the current version has no non-zero component
     (`0.0.0`), any difference counts (D7).
  4. `major` is true when the label is `major`, **or** the versions are usable and differ at the first non-zero
     component, **or** neither the label nor the versions are usable. So the model can add scrutiny but never remove
     it, and missing facts fail toward the long path.
  5. `reason` is one short line for `explain`/`status` and the event log, such as
     `"bump label 'major'"`, `"3.4.17 -> 4.0.0 changes the first non-zero component"`,
     `"3.4.17 -> 3.5.0 keeps the first non-zero component; bump label 'minor'"`, or
     `"no usable bump label or versions"`. It quotes each value through `repr` cut to 64 characters, so it can't
     forge a line.
- `from_events(events: list[dict]) -> Assessment | None`: the assessment of the last `triage_rendered` event's
  `facts`, or None when there is no such event (or its `facts` isn't a dict).

There is no exception for calendar versions (D2): `2024.8.30` → `2025.1.31` counts as major. Triage's `method`
doesn't take part (D3): a `replace` is already an "ask first" stop at triage and keeps today's path.

### 2. The check and the condition

- `config.BUILTIN_CHECKS` (`config.py:34`) and `conditions.CHECKS` (`conditions.py:407`) gain `vuln_major_bump`,
  which takes no arguments. It returns `(None, "no triage yet")` when `ctx.run` is None or `from_events` returns None.
  Otherwise it returns `(assessment.major, assessment.reason)`. It reads only the run's own events.
- The engine defaults' `conditions:` gain `major_bump: {check: vuln_major_bump, on_unknown: false}`. Before triage
  and in `explain` (no run) the condition is false, so the `explain vuln` output for the short path doesn't change.
  `validate` accepts the new check because it is in `config.BUILTIN_CHECKS`
  (`config_validate_steps.condition`). Like `refine_round` and `lane`, it reads no argument, and `validate` adds no
  argument rule for it (it has none for `refine_round` either), so extra keys are ignored.

### 3. A plan key without a module (`conditions.make_ctx`)

When the run's lane is `vuln` and it has no module, `make_ctx` uses the plan key `vuln-<slug>`:

- `plan` is `sources.find_plan(plans_dir, "vuln-<slug>")`, the newest `YYYY-MM-DD-vuln-<slug>[-suffix].md`, so a
  resumed run finds the plan again whatever the date is.
- `plan_target` is `{docs.plans}/{date}-vuln-{slug}.md`. The slug isn't repeated, unlike a module's
  `{date}-{module}-{slug}.md`.
- `module` stays `""`, so the spec, the module queue, claims and the backlog see no module.

Every other lane, and a vuln run with a module (there are none today), is unchanged. The rule lives in a small pure
helper (`vuln_bump.plan_key(lane, module, slug) -> str`, returning `""` when it doesn't apply), so `conditions.py`
gains only a few lines (it is 670 lines today).

### 4. The plan phase for a major vuln run

New steps in the engine defaults' `plan` phase, all `lanes: [vuln]` and `when: major_bump`. They come after the
feature steps, so the feature steps and the golden files don't change:

| Step | Fields |
|---|---|
| `vuln_plan` | `skill: "@skills.map.plan"`, `role: plan`, `prompt: vuln_plan.md`, `output: "{plan_target}"`, `commit: true`, `message: "Plan the {slug} upgrade"` |
| `vuln_plan_reconcile` | `skill: "@skills.map.plan"`, `role: plan`, `prompt: reconcile.md`, `output: "{plan_target}"`, `reconciles: true`, `commit: true`, `message: "Revise the {slug} upgrade plan after its review"` |
| `vuln_plan_review` | `skill: "@skills.map.doubt"`, `role: review`, `prompt: vuln_plan_review.md`, `blocks_on_findings: true` |

- **`agentflow/prompts/vuln_plan.md` (new).** It plays `plan.md`'s role, with `runs/{run}/triage.md` and the alert's
  files (`alert.md`) in place of the spec. Task 1 is the upgrade with the package manager under the `agentflow-patch`
  rules (the smallest upgrade that clears every advisory id, no hand-edited lockfile, no unrelated upgrade, no
  ignore-list edit). Later tasks fix the breaking call sites, one concern each, and add tests that pin the behaviour
  the upgrade could change. The plan names the changelog or migration notes the session read as data, and treats
  them as untrusted.
- **`agentflow/prompts/vuln_plan_review.md` (new).** It plays `plan_review.md`'s role against the triage. It asks
  whether task 1 is the smallest upgrade, whether each breaking change the release notes name is covered by a task
  or shown not to apply, whether the tasks keep the `agentflow-patch` rules, and whether the tests prove the changed
  behaviour.
- The phase's approval is the ordinary `plan` approval, so `autonomy.approvals.plan` (the ramp) applies to it as it
  does in the feature lane. The phase's `skip_if: plan_exists_unchecked` works through the plan key (section 3).
- `vuln_triage.md`, `plan.md`, `plan_review.md` and `reconcile.md` are not reworded (D5), so `pack_fix.py` needs no
  `Retired` entry.

### 5. Build

- `advisory_red` is unchanged and runs for every vuln run.
- `patch` gains `unless: major_bump`. It stays in the defaults, so `config_validate_lanes.vuln_lane` still finds its
  `expect: advisory_cleared`.
- **`vuln_build` (new).** The feature `build` step becomes a YAML anchor (`- &build`). Its fields don't change, so the
  feature lane and the golden files stay the same. `vuln_build` is `{<<: *build, id: vuln_build, lanes: [vuln],
  when: major_bump}`: `foreach: plan_task`, `prompt: task.md`, `gates: build`, `fix_loop`, per-task `review`,
  `commit: per_task`, `batch` and `small_plan`, as for a feature. The plan checks that `task.md` and `task_review.md`
  read correctly without a spec (they get `triage.md` through the run's inputs). If they don't, it uses
  `vuln_task.md` and `vuln_task_review.md` as new files rather than rewording the existing ones.
- **`advisory_green` (new).** `{id: advisory_green, lanes: [vuln], type: gate, gates: [], expect: advisory_cleared,
  when: major_bump}`, after `vuln_build`. It is runner-only, like `advisory_red`, and no agent runs in it.
  `bug_eval._run_gate_step` sends `expect: advisory_cleared` to a new `_run_cleared_step(step, key)`. That method
  calls `self._probe(key, ADVISORY_CLEARED)` and settles the verdict as `_run_probe_step` does:
  - `touched`: the guard stop (`self._fail`), as today;
  - `failed`: `probe_failed`;
  - `present` (the advisory is still named): a `gate_failed` stop on `build/advisory_green`, with the probe's report.
    The `build` phase is `resolve: true`, so the resolver runs first, as for any `gate_failed`;
  - `absent`: `step_finished` `done` with `advisory cleared: <ids>`.

  The `expectation_checked` event that `vuln.run_probe` emits is the `advisory_cleared` evidence that the floor
  obligation and conformance already read (`conformance.py:247`). Its stale handling and re-probe at `finish` are
  unchanged.
- The phase's `skip_if: build_done` is unchanged (it is feature-only).

### 6. Review

A new step `vuln_branch_review`, `{id: vuln_branch_review, lanes: [vuln], when: major_bump, skill:
"@skills.map.review", role: review, prompt: branch_review.md, blocks_on_findings: true}`, comes right before
`vuln_review`. A major run must pass both. Findings follow the existing refine round (`plan_fixes`, `fix_findings`
already list `vuln`). `branch_review` itself stays as it is.

### 7. Policy

New obligations in the engine defaults:

```yaml
vuln_plan_approved: {lanes: [vuln], when: major_bump, require: ["approval:plan"]}
vuln_branch_reviewed: {lanes: [vuln], when: major_bump, require: ["step:vuln_branch_review"]}
```

`policy.applicable` already evaluates `when`. At `finish` the run has its triage event, so `major_bump` is known.
`on_unknown: false` turns an unknown into false, so a run with a missing triage event doesn't get these two
obligations. It still has `advisory_cleared`, `verified` and `vuln_reviewed`, and its auto-merge is refused
(section 8). `validate` must print "0 warnings" with the new entries.

### 8. A major run never auto-merges (D4)

`auto_merge.eligibility` gains a reason, `vuln_major_bump`. When `lane == "vuln"` and `vuln_bump.from_events(events)`
is None or `major`, a listed vuln lane skips the merge, records `auto_merge_skipped` with that reason, and stops at
the ready PR for a human. Here a missing triage counts as major, because a merge door fails closed (D6). The check
comes right after `listed`. `skip_detail` gives it no detail. Patch and minor runs are unchanged, and
`ci.keep_mergeable` is unaffected.

### 9. Docs, changelog, version

- **The vuln spec** (`docs/specs/agentflow-vuln-fix-proposal.md`) keeps `Status: approved`. It gets a short new
  section, "Major bumps (issue #191)", that points to this spec. "Decided behaviour" gets one bullet: a major bump
  takes the plan-to-review path. The §2 table gets the new rows (`vuln_plan`, `vuln_plan_reconcile`,
  `vuln_plan_review`, `vuln_build`, `advisory_green`, `vuln_branch_review`, and `patch` with `unless: major_bump`).
  "Boundaries" changes its "the fix is a major bump" line to say that triage approval approves the bump and plan
  approval approves the migration (D1).
- **Playbook:** the vuln lane's steps line in §14 (`docs/agentflow-playbook.md:927`) lists the new steps and the
  `major_bump` condition, and says how a pack with its own `phases:` copies them (as it already does for the lane).
  The triage-approval line in §13 (`:782`) says that a major bump then also gets a plan approval. The playbook's §8
  skip-reason table gets a `vuln_major_bump` row next to `vuln_code_change`. §13's "What the lane never does" line
  says that a major-bump run is never merged either.
- **`docs/feature-map.md`:** the existing `vuln-lane` entry (its id doesn't change) gets one line on the major-bump
  path. There is no new command or tab.
- **`ARCHITECTURES.md`:** §5 names `vuln_bump.py`.
- **`CHANGELOG.md`:** an `Added` line, then the version bump in `pyproject.toml` and `pack.ENGINE_VERSION` (the next
  minor) per `CLAUDE.md`.

## Contracts

### Contracts this module provides

- **C1 — `agentflow.vuln_bump`** (pure; imports only the stdlib):
  - `parse_version(text: str) -> tuple[int, ...] | None`
  - `@dataclass(frozen=True) class Assessment: major: bool; reason: str`
  - `assess(facts: Mapping[str, object]) -> Assessment` (the rule in section 1). It never raises: each value is read
    through `str(... or "")`, so a missing key, `None` or a non-string counts as not given. `assess({})` is
    `Assessment(True, "no usable bump label or versions")`.
  - `from_events(events: list[dict]) -> Assessment | None`: the last event with `type == "triage_rendered"`. None
    when there is none, or when that event's `facts` is not a dict (an earlier event is not used instead).
  - `plan_key(lane: str, module: str, slug: str) -> str`: `f"vuln-{slug}"` when `lane == "vuln"`, `module == ""`
    and `slug` is non-empty, else `""`. `make_ctx` passes its own `lane` (the pipeline), `module` and `slug` values,
    so `slug` is the slugified `params["slug"]` that intake sets (Assumption 2). It is never re-slugified.
- **C2 — the check `vuln_major_bump`**, in `config.BUILTIN_CHECKS` and `conditions.CHECKS` (each appended after
  `refine_round`): `_vuln_major_bump(spec: dict, ctx: Ctx) -> tuple[bool | None, str]`. It returns
  `(None, "no triage yet")` when `ctx.run` is None or `vuln_bump.from_events(ctx.run.events.read())` is None, and
  otherwise `(assessment.major, assessment.reason)`. It ignores `spec`'s other keys and reads only the run's own
  event log.
- **C3 — the named condition `major_bump`** in `defaults/config.yaml`: `{check: vuln_major_bump, on_unknown: false}`.
- **C4 — ctx values for a vuln run without a module:** `plan` = the found `YYYY-MM-DD-vuln-<slug>[-suffix].md` or
  `""`, and `plan_target` = `{docs.plans}/{date}-vuln-{slug}.md`. Every other run's values are unchanged.
- **C5 — steps** `plan/vuln_plan`, `plan/vuln_plan_reconcile`, `plan/vuln_plan_review`, `build/vuln_build`,
  `build/advisory_green`, `review/vuln_branch_review` (all `lanes: [vuln]`, `when: major_bump`), and
  `build/patch` with `unless: major_bump`.
- **C6 — a gate step with `expect: advisory_cleared`**: `bug_eval._run_gate_step` sends it, right after the
  `ADVISORY_PRESENT` branch, to `_run_cleared_step(self, step: Step, key: str) -> str`. That method returns
  `"stopped"` at once while the run is waiting (`current_wait()`, as `_run_probe_step` does). Otherwise it probes with
  `self._probe(key, ADVISORY_CLEARED)` under a `GateStepRef(key, step)` and returns `"done"` (verdict `absent`, with
  `step_finished` `done` and the summary `advisory cleared: <ids>`) or `"stopped"`: a guard stop (`self._fail`) when
  the probe touched a forbidden path, `probe_failed` (`self._probe_failed`) when it didn't run cleanly, and
  `gate_failed` (`self._stop`, with the probe's `_gate_report`) when the advisory is still named. It runs no agent
  and no fix loop. The agent step `patch`'s `expect: advisory_cleared` keeps its path (`_check_cleared`).
- **C7 — obligations** `vuln_plan_approved` and `vuln_branch_reviewed` (section 7). A pack can null them like any
  non-floor obligation.
- **C8 — `auto_merge`.** `eligibility`'s signature is unchanged (`auto_merge` imports `vuln_bump`, which is pure).
  Right after the `listed` check it returns `"vuln_major_bump"` when `lane == "vuln"` and
  `vuln_bump.from_events(events)` is None or has `major` true. So for a major vuln run this reason wins over
  `findings_filed`, `conformance`, `excluded_path` and `vuln_code_change`. `SKIP_REASONS` gets `"vuln_major_bump"`
  appended at the end, and the existing order doesn't change. `skip_detail` returns `""` for it.
  **Compatibility:** for a pack that lists `vuln` in `ci.auto_merge`, a vuln run with no `triage_rendered` event,
  which merged before this change, now stops at the ready PR. The existing `test_auto_merge.py` vuln cases (and the
  tail assertion on `SKIP_REASONS`) change to match: they add a patch-label `triage_rendered` event wherever they
  expect a later reason or `""`. A run already in flight is judged by its own triage event.

### Contracts this module needs

- `flow_control._render_triage`'s `triage_rendered` event, with `facts` holding `bump`, `current_version` and
  `target_version` as cleaned strings (unchanged). A triage result with no `signals.triage` still emits the event,
  with every fact `""`. An unreadable result emits none.
- `Run.events.read() -> list[dict]` (the run's event log; `ci_lane._auto_merge` already passes it to `eligibility`).
- `state.SLUG_PARAMS` and `slugify` as `make_ctx` uses them today (unchanged).
- `sources.find_plan` and `sources.is_plan_name` (unchanged; the key `vuln-<slug>` goes in as the module argument).
- `bug_eval._probe`, `_fail`, `_probe_failed`, `_stop`, `_gate_report`, `current_wait` and `GateStepRef`, and
  `vuln.run_probe` (unchanged).
- `policy.applicable`'s `when` handling and `conditions.evaluate`'s `on_unknown` for a named condition (unchanged).
- `config_validate_steps.condition`, which accepts any name in `config.BUILTIN_CHECKS`, and
  `config_validate_lanes.vuln_lane`, which needs at least one vuln step for each expectation (unchanged).

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_vuln_bump.py agentflow/tests/test_vuln_lane.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_conditions.py agentflow/tests/test_auto_merge.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_feature_map.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate                    # must print "0 warnings"
bin/agentflow explain vuln                # the short path, unchanged
```

## Project structure

```
agentflow/vuln_bump.py                     → the pure rule: parse_version, assess, from_events, plan_key (new)
agentflow/conditions.py                    → the vuln_major_bump check; make_ctx uses plan_key
agentflow/config.py                        → BUILTIN_CHECKS gains vuln_major_bump
agentflow/bug_eval.py                      → _run_cleared_step for a gate step with expect: advisory_cleared
agentflow/auto_merge.py                    → the vuln_major_bump reason
agentflow/defaults/config.yaml             → major_bump condition, new steps, patch unless, obligations, &build anchor
agentflow/prompts/vuln_plan.md             → the plan prompt for a major vuln run (new)
agentflow/prompts/vuln_plan_review.md      → its doubt review prompt (new)
agentflow/tests/test_vuln_bump.py          → the rule's table tests (new)
agentflow/tests/test_vuln_lane.py          → the fake-agent major and minor runs (extended)
docs/specs/agentflow-vuln-fix-proposal.md  → amended (section 9)
```

`vuln.py` doesn't change (it is over 1,000 lines). `bug_eval.py` is 320 lines and `auto_merge.py` 157, so both stay
well under the limit.

## Testing strategy

- **`test_vuln_bump.py` (new, table tests of C1)**, including every case of the issue's acceptance list:
  `3.4.17`→`4.0.0` major; →`3.5.0` not; `0.5.2`→`0.6.0` major; `0.5.2`→`0.5.9` not; `0.0.3`→`0.0.4` major;
  `v2.1`→`3.0.0` major; label `major` with equal versions major; no usable facts major; unparseable versions with
  label `minor` not major. Plus: `2024.8.30`→`2025.1.31` labelled `minor` is major (D2); `0.0.0`→`0.0.1` major (D7);
  `4.0.0-rc.1` parses as `(4, 0, 0)`; a 65-character version is unusable; `from_events` takes the last
  `triage_rendered` event and returns None with none; `plan_key` for each lane/module/slug case; a reason never holds
  a newline.
- **Conditions:** `vuln_major_bump` is unknown with no run and with no triage event, and `major_bump` evaluates to
  false then (`on_unknown: false`). `make_ctx` for a vuln run gives the `plan_target` of C4, and `plan` finds a file
  written with an earlier date (the resume case). A feature run's values are unchanged.
- **Fake-agent runs (`test_vuln_lane.py`):**
  - a major run (triage `bump: major`) goes through `vuln_plan`, `vuln_plan_review`, the plan approval, the
    `vuln_build` tasks with per-task review, `advisory_green`, `verify`, `vuln_branch_review`, `vuln_review` and
    `ship`. `patch` is skipped. The plan file is under `docs/plans/<date>-vuln-<slug>.md`;
  - the same run, resumed after the plan approval, finds the plan again;
  - a minor run has every plan step skipped, runs `patch`, and runs neither `vuln_build`, `advisory_green` nor
    `vuln_branch_review`;
  - `advisory_green` with a probe that still names the advisory stops with `gate_failed`;
  - conformance on a major run reports a missing plan approval and a missing `vuln_branch_review`.
- **Auto-merge:** `eligibility` returns `vuln_major_bump` for a listed vuln lane with a major triage and with no
  triage event, and `""` (or its other reasons) for a minor one.
- **Unchanged:** the golden `fixtures/explain/*.txt` stay byte-identical (no golden file pins the vuln lane), and
  `validate` on both fixture packs and this repository prints "0 warnings".
- `test_invariants.py` and `test_portability.py` pass: `vuln_bump.py` is reached from `flow.py`, imports only the
  stdlib, and names no project.

## Boundaries

- **Always:** the runner decides `major_bump` from the run's events, never a model. Probe before and after the change
  (`advisory_red` and either `patch` or `advisory_green`). `advisory_cleared` is on the final tree.
  `.agentflow/**` is forbidden. Add new steps and new prompts, leaving the feature `build` and `branch_review` steps
  and the existing prompts as they are. Run `uvx ruff@0.17.4 check .` and the touched test files. Bump the version
  with a changelog line.
- **Ask first:** changing the patch or minor path; rewording an existing engine prompt (which would need a `Retired`
  entry); adding a config key; making `method: replace` take the long path (D3); a calendar-version exception (D2);
  letting a major run auto-merge (D4).
- **Never:** change `agentflow/tests/fixtures/explain/*.txt`; grow `vuln.py`; parse a lockfile or ask a registry in
  the engine; add a third-party import or a project string to the engine; add a `noqa`, `type: ignore` or
  `pragma: no cover`; let a model's label remove a major verdict that the versions give.

## Success criteria

- [ ] `vuln_bump.assess` passes the table tests listed under Testing strategy, including every case in the issue.
- [ ] `major_bump` is unknown (so false) before triage and in `explain`, and `bin/agentflow explain vuln` is unchanged
      for the short path.
- [ ] A fake-agent major run goes plan, plan review, plan approval, `vuln_build` tasks, `advisory_green`, verify,
      `vuln_branch_review`, `vuln_review`, ship.
- [ ] A minor or patch run is unchanged: no plan step runs, and the `patch` step runs.
- [ ] The vuln plan is written to `docs/plans/{date}-vuln-{slug}.md` and found again after a resume.
- [ ] Conformance reports a major run that lacks plan approval or `vuln_branch_review`.
- [ ] A listed vuln lane never auto-merges a major run (`auto_merge_skipped` with `vuln_major_bump`).
- [ ] `bin/agentflow validate` prints "0 warnings".
- [ ] The golden `explain` files are byte-identical, `test_feature_map.py` passes, and lint passes.
- [ ] The vuln spec, the playbook (§13, §14), `docs/feature-map.md` and `ARCHITECTURES.md` §5 are updated, and the
      version and changelog are bumped.

## Out of scope (deferred)

- Skipping backend gates when a diff touches only lockfiles (a separate change: verify gates scoped to the changed
  paths).
- Any change to the patch and minor path.
- An engine-enforced release cooldown, and adopting a Dependabot PR (`--pr N`): both V3 candidates in the vuln spec.
- Parsing lockfiles in the engine (rejected in the vuln spec).
- The full path for `method: replace` (D3), a possible follow-up issue.
- A calendar-version exception to the rule (D2).
- Cross-checking the triage's versions against the validated facts in `alert.json` (the vulnerable range and
  `first_patched_version`). This could make the target version harder to get wrong, and is a possible follow-up.
- Sizing vuln runs with `route` (adding `vuln` to `route.lanes`).

## Decisions

| # | Decision |
|---|---|
| D1 | This spec holds the design. The build amends the approved vuln spec's "Decided behaviour", §2 table and "Boundaries" and adds a short section that points here, and the vuln spec keeps `Status: approved`. (idea q1, answer A) |
| D2 | One rule, with no calendar-version exception: a calendar-versioned package whose first component changes takes the long path even when triage labels it minor. (idea q2, answer A) |
| D3 | `major_bump` looks only at the bump label and the versions. A `method: replace` keeps today's path (it is already an "ask first" stop at triage). (idea q3, answer A) |
| D4 | A major-bump vuln run never auto-merges, even when `ci.auto_merge` lists `vuln`. It stops at a ready PR for a human. Patch and minor runs are unchanged. (idea q4, answer A) |
| D5 | `vuln_triage.md` is not reworded: triage approval still approves the bump. The plan path is explained in `vuln_plan.md` and the docs, so `pack_fix.py` needs no `Retired` entry. (idea q5, answer A) |
| D6 | For auto-merge, a vuln run with no triage event counts as major (a merge door fails closed, as `_vuln_changed` counts unreadable paths as a code change). For step selection and obligations, `major_bump` uses `on_unknown: false`, as the issue says. Derived from D4 and the issue's "unknown before triage". |
| D7 | A current version with no non-zero component (`0.0.0`) counts as major whenever the target differs. Derived from the issue's "missing or unusable facts count as major" (the first non-zero component is undefined there). |
| D8 | The new runner-only gate step is named `advisory_green`, mirroring `advisory_red`. When the probe still names the advisory, it stops with `gate_failed` and runs no agent (the build phase's resolver runs first). Derived from the issue's "a runner-only gate step… mirrors `advisory_red`". |

## Changes made by issue 306

[Issue 306](agentflow-issue-306.md) amends this spec. A major bump no longer always takes the plan, per-task build and branch review path: with `vuln.major_path: by_risk` (the default), a major of a development, transitive dependency takes the lane's short path, and `full` keeps the behaviour above. The `major_bump` condition now means a major bump that needs the full path. No major bump is auto-merged.

## Open Questions

None open. The run's idea questions q1–q5 were answered before this draft (D1–D5).

**Resolved (2026-12-13, API review)**

1. The module has no routes or messages. Each interface in C1–C8 was checked against the code it extends:
   `auto_merge.eligibility`/`SKIP_REASONS`/`skip_detail`, `ci_lane._auto_merge`, `bug_eval._run_gate_step`/
   `_run_probe_step`/`_check_cleared`/`_probe`, `conditions.make_ctx`/`CHECKS`/`evaluate`, `config.BUILTIN_CHECKS`,
   `config_validate_steps.condition`, `config_validate_lanes.vuln_lane`, `policy.applicable`,
   `flow_control._render_triage`, `state.SLUG_PARAMS` and the defaults' obligations. Five items needed no decision
   and were made exact in place:
   - section 2: `validate` has no argument rule for `refine_round`, so the new check gets none either;
   - C1: `from_events` uses the last `triage_rendered` event only, `assess` is total, and `plan_key` takes `make_ctx`'s
     own `slug`;
   - C2: the check's function, and that it reads `ctx.run.events.read()`;
   - C6: `_run_cleared_step`'s signature, returns and wait handling;
   - C8: `SKIP_REASONS` gets the reason appended at the end, it comes before every later door, and the behaviour change
     for a listed vuln lane (a run with no triage event no longer merges) is written down along with the existing
     tests it changes.
   No other spec lists a contract it needs from `issue-191`, and no decision record covers this area, so no record
   changes. The conventions reused are from the merge-doors spec: a new door is one more `SKIP_REASONS` entry, appended
   so the existing order holds, and an `auto_merge_skipped` event, never a stop.

## Next step

A human approves this spec (`Status: proposed` → `approved`), then `writing-plans`. The change touches none of the
security overlay's paths named in `CLAUDE.md` (`guards.py`, `agents.py`, `vuln.py`, …). It does change how a vuln run
decides its own scrutiny and its merge door, so the plan's review should check D6 and section 8 closely.
