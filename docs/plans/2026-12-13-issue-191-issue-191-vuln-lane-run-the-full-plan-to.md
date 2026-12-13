# Vuln lane: the full plan-to-review workflow for a major bump — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A `vuln` run whose upgrade is a major bump takes plan → plan review → plan approval → per-task build →
`advisory_green` → verify → `vuln_branch_review` → `vuln_review` → ship. It is never auto-merged. Patch and minor
runs keep today's path exactly.

**Architecture:** A new pure module `agentflow/vuln_bump.py` makes the major-bump decision from the last
`triage_rendered` event and builds the plan key `vuln-<slug>`. A new check, `vuln_major_bump`, and a named condition,
`major_bump` (`on_unknown: false`), gate the new engine-default steps. `bug_eval` gains a runner-only
`expect: advisory_cleared` gate step (`advisory_green`), and `auto_merge` gains a `vuln_major_bump` door. The new
steps reuse the existing runner machinery (doubt review, `reconciles`, `foreach: plan_task`) through their fields
alone.

**Tech Stack:** Python 3.12, stdlib + PyYAML, pytest with `fake_agent.py` and `tests/bin/gh`.

**Spec:** `docs/specs/agentflow-issue-191.md` (contracts C1–C8, decisions D1–D8). Read it alongside this plan.

## Global Constraints

- The engine stays stdlib + `pyyaml>=6`. `vuln_bump.py` imports only the stdlib and reads no file, clock, git or `gh`.
- No project strings in engine files, including the new prompts (`test_portability.py` DENYLIST).
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical. Never edit them.
- Add no `# noqa`, `# type: ignore` or `# pragma: no cover` (`test_invariants.py` baseline).
- Every source file stays under 1,000 lines. `vuln.py` (>1,000) is not touched. `test_vuln_lane.py` (1,092) and
  `test_conditions.py` (1,003) are already over, so they get only in-place edits that add no net lines. New tests go
  in the new files `test_vuln_bump.py` and `test_vuln_major.py`.
- Existing engine prompts (`vuln_triage.md`, `plan.md`, `plan_review.md`, `reconcile.md`, `task.md`,
  `task_review.md`, `branch_review.md`, `vuln_patch.md`) are not reworded (D5), so `pack_fix.py` gets no `Retired`
  entry.
- The feature `build` and `branch_review` steps keep their fields. The patch and minor path doesn't change.
- `major_bump` is decided by the runner from the run's events, never by a model. The model's label can add a major
  verdict but never remove one that the versions give.
- No new config key. `conditions`, `policy` and `phases` are already in `config_edit._PROTECTED_KEYS`
  (`config_edit.py:74`–`89`), so no Settings field is needed (spec Assumption 5).
- Lint: `uvx ruff@0.17.4 check .` must print `All checks passed!` after every task.
- `bin/agentflow validate` prints `0 warnings`.
- Version: 3.77 → 3.78 in `pyproject.toml` and `pack.ENGINE_VERSION`, or the next minor past `main` if `main` has
  moved on.

## Review Focus

1. **Range-style or prefixed versions from triage** (`^4.0.0`, `>=3.0`, `==2.32.0`, `~> 3.4`, `3.x` with a label):
   a value with no leading digit after an optional `v` is unusable, so the label decides, and with no usable label
   the run is major. Pinned in Task 1 (`test_range_versions_fall_back_to_the_label`).
2. **A label in odd case or with spaces** (`" Major "`, `"MAJOR"`) is still `major`, and an unknown label
   (`"breaking"`) is unusable. Pinned in Task 1 (`test_label_is_case_and_space_insensitive`).
3. **A refine round of `define` that changes the triage** (minor → major or back): the last `triage_rendered` wins
   in the condition and in the merge door. Pinned in Task 1 (`test_from_events_takes_the_last_triage`) and Task 2
   (`test_vuln_major_bump_uses_the_last_triage`).
4. **Model text in the facts** (a newline, control characters, a 500-character value) never makes the `reason` span
   two lines, and the `reason` stays bounded. Pinned in Task 1 (`test_reason_is_one_bounded_line`).
5. **A major run resumed in the middle of the build** does not probe `advisory_red` again or redo a committed task
   (the build phase's `skip_if: build_done` is feature-only). Pinned in Task 5
   (`test_a_resumed_major_build_redoes_nothing`).

## Decisions this plan takes (inside the spec's latitude)

- **The per-task prompts are reused (spec §5).** `task.md`, `task_next.md` and `task_inline.md` say to read "only the
  spec sections the task cites". In a vuln run `{spec}` is `""`, and the code reading `spec` already handles an
  empty value (`feature_lane.py:1308`, `lanes.py:2224`). `task_review.md` reviews "against the task text and the
  spec", and the task text is what carries the contract. So `vuln_plan.md` requires every task's text to name
  `{run_dir}/triage.md` and `{run_dir}/alert.md` and to restate the `agentflow-patch` rules it relies on. No
  `vuln_task.md` or `vuln_task_review.md` is created.
- **Spec Assumption 3 re-checked.** No `"feature"` lane literal appears in `doubt.py`, `feature_lane.py`,
  `wave_lane.py`, `lanes.py`, `flow_control.py` or `pipeline.py`, and no engine module reads the step ids `plan`,
  `plan_review`, `build`, `branch_review` or `patch`. `foreach` reads `ctx.values["plan"]` (`feature_lane.py:229`,
  `wave_lane.py:205`), which C4 supplies.
- **Detection and the check ship together (Task 1).** `test_invariants.py` requires every engine module to be reached
  from `flow.py`, and `vuln_bump.py` is reached only through `conditions.py`.
- **Test files.** Spec "Testing strategy" says to extend `test_vuln_lane.py`, but that file is already over 1,000
  lines. The fake-agent runs go in a new `test_vuln_major.py`, which imports its helpers from `test_vuln_lane` (as
  `test_auto_merge.py` already does).
- **Feature map.** The existing `vuln-lane` entry gets the new line. There is no new feature id (spec §9).

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/vuln_bump.py` (new) | The major-bump rule and the vuln plan key. Pure. | `parse_version`, `Assessment`, `assess`, `from_events`, `plan_key` (C1) | `conditions.py`, `auto_merge.py` |
| `agentflow/conditions.py` | gains `_vuln_major_bump` in `CHECKS`; `make_ctx` uses `plan_key` | C2, C4 | (existing) |
| `agentflow/config.py` | `BUILTIN_CHECKS` gains `"vuln_major_bump"` after `"refine_round"` | — | (existing) |
| `agentflow/bug_eval.py` | `_run_cleared_step`; `_run_gate_step` dispatches `expect: advisory_cleared` | C6 | (existing) |
| `agentflow/auto_merge.py` | the `vuln_major_bump` door; `SKIP_REASONS` appended | C8 | (existing) |
| `agentflow/defaults/config.yaml` | `major_bump`, the `&build` anchor, six new steps, `patch` `unless`, two obligations | C3, C5, C7 | `layers.py` |
| `agentflow/prompts/vuln_plan.md` (new) | the plan prompt for a major vuln run | placeholders only | the `vuln_plan` step |
| `agentflow/prompts/vuln_plan_review.md` (new) | its doubt review prompt | placeholders only | the `vuln_plan_review` step |
| `agentflow/tests/test_vuln_bump.py` (new) | C1 table tests, C2 check, C3 condition, C4 ctx | — | — |
| `agentflow/tests/test_vuln_major.py` (new) | `advisory_green` and the fake-agent major and minor runs | — | — |

---

### Task 1: Major-bump detection, the `major_bump` condition and the vuln plan key

**Depends on:** none

**Files:**
- Create: `agentflow/vuln_bump.py`
- Modify: `agentflow/conditions.py:56-89` (`make_ctx`), `agentflow/conditions.py:400-422` (new check + `CHECKS`)
- Modify: `agentflow/config.py:34` (`BUILTIN_CHECKS`)
- Modify: `agentflow/defaults/config.yaml:238` (add `major_bump` after `refine_round`)
- Test: `agentflow/tests/test_vuln_bump.py` (new)

**Interfaces:**
- Consumes: `conditions.make_ctx(cfg, repo, pipeline, params, run=None) -> Ctx` (`conditions.py:56`);
  `sources.find_plan(plans_dir: Path, module: str) -> Path | None` (`sources.py:254`); `Run.events.read() -> list[dict]`;
  the `triage_rendered` event (`flow_control.py:642`: `key`, `path`, `facts` = dict of cleaned strings).
- Produces (C1, exact):
  - `parse_version(text: str) -> tuple[int, ...] | None`
  - `@dataclass(frozen=True) class Assessment: major: bool; reason: str`
  - `assess(facts: Mapping[str, object]) -> Assessment` (never raises)
  - `from_events(events: list[dict]) -> Assessment | None`
  - `plan_key(lane: str, module: str, slug: str) -> str`
  - check `vuln_major_bump`: `_vuln_major_bump(spec: dict, ctx: Ctx) -> tuple[bool | None, str]` (C2)
  - named condition `major_bump: {check: vuln_major_bump, on_unknown: false}` (C3)
  - ctx for a vuln run with no module: `plan_target = f"{docs['plans']}/{date}-vuln-{slug}.md"`, and `plan` = the
    newest `YYYY-MM-DD-vuln-<slug>[-suffix].md` relative path or `""` (C4)

- [x] **Step 1: Write the failing tests** in `agentflow/tests/test_vuln_bump.py`:

```python
@pytest.mark.parametrize("current,target,label,major", [
    ("3.4.17", "4.0.0", "", True), ("3.4.17", "3.5.0", "minor", False),
    ("0.5.2", "0.6.0", "minor", True), ("0.5.2", "0.5.9", "patch", False),
    ("0.0.3", "0.0.4", "patch", True), ("v2.1", "3.0.0", "minor", True),
    ("2.0.0", "2.0.0", "major", True), ("", "", "", True),
    ("not-a-version", "also-not", "minor", False),
    ("2024.8.30", "2025.1.31", "minor", True),   # D2
    ("0.0.0", "0.0.1", "patch", True),            # D7
    ("3", "3.1", "minor", False),                 # missing components count as 0
])
def test_assess_table(current, target, label, major): ...
    # assert vuln_bump.assess({"current_version": current, "target_version": target, "bump": label}).major is major

def test_parse_version():
    # "4.0.0-rc.1" -> (4, 0, 0); "v2.1" -> (2, 1); " `V3.2` " -> (3, 2); "abc" -> None; "" -> None
    # "1." + "0." * 31 + "0" (65 chars) -> None

def test_assess_of_nothing_is_major():
    # assess({}) == Assessment(True, "no usable bump label or versions")
    # assess({"bump": None, "current_version": 3, "target_version": ["x"]}) does not raise

def test_range_versions_fall_back_to_the_label():          # Review Focus 1
    # ("^4.0.0", "^5.0.0", "minor") -> False; (">=3.0", "==4.0", "") -> True; ("3.x", "4.x", "patch") -> True
    # (3.x parses as (3,), 4.x as (4,): versions usable and differ)

def test_label_is_case_and_space_insensitive():            # Review Focus 2
    # " Major " and "MAJOR" with equal versions -> True; "breaking" with "1.2.0"->"1.3.0" -> False

def test_reason_wording():
    # label major -> reason == "bump label 'major'"
    # 3.4.17 -> 4.0.0 (label "") -> reason contains "changes the first non-zero component"
    # 3.4.17 -> 3.5.0 minor -> reason == "'3.4.17' -> '3.5.0' keeps the first non-zero component; bump label 'minor'"
    #   (values quoted as repr(value)[:64]; the spec's examples show the unquoted shape)

def test_reason_is_one_bounded_line():                     # Review Focus 4
    # facts with "4.0.0\n## Gates", "\x1b[31m", and "9" * 500 -> "\n" not in reason and len(reason) <= 300

def test_from_events_takes_the_last_triage():              # Review Focus 3
    # [] -> None; [{"type": "triage_rendered", "facts": {"bump": "minor", ...3.4.17->3.5.0}},
    #  {"type": "triage_rendered", "facts": {"bump": "major", ...}}] -> major True; reversed order -> False
    # last event with "facts": "x" -> None (an earlier event is not used)

@pytest.mark.parametrize("lane,module,slug,key", [
    ("vuln", "", "requests-ghsa-1", "vuln-requests-ghsa-1"), ("vuln", "crm", "s", ""),
    ("vuln", "", "", ""), ("feature", "", "s", ""), ("bug", "", "s", ""),
])
def test_plan_key(lane, module, slug, key): ...

def test_major_bump_is_false_before_triage_and_without_a_run(flow_repo):
    # flow_repo.configure(edit=add_vuln_lane); ctx with run=None:
    #   conditions.evaluate(cfg, {"check": "vuln_major_bump"}, ctx).value is None, reason "no triage yet"
    #   conditions.evaluate(cfg, "major_bump", ctx).value is False
    # a vuln Run with no triage_rendered event: the same
    # after run.emit("triage_rendered", key="define/triage", path="x", facts={"bump": "major", ...}): True

def test_make_ctx_gives_a_vuln_run_its_plan_key(flow_repo):
    # params {"alert": "42", "slug": "requests-ghsa-1", "date": "2026-12-13"}, pipeline "vuln":
    #   values["plan_target"] == f"{docs['plans']}/2026-12-13-vuln-requests-ghsa-1.md"; values["module"] == ""
    # write docs/plans/2026-01-02-vuln-requests-ghsa-1.md (a plan written on an earlier day, the resume case):
    #   values["plan"] == f"{docs['plans']}/2026-01-02-vuln-requests-ghsa-1.md"
    # a feature run's plan/plan_target and a vuln run's with a module are what they were before the change
```

- [x] **Step 2: Run the tests to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_vuln_bump.py --import-mode=prepend -q`
Expected: FAIL (`ModuleNotFoundError: agentflow.vuln_bump`).

- [x] **Step 3: Implement `agentflow/vuln_bump.py`** with the C1 signatures and spec §1's rule.
  `parse_version`: strip whitespace and backticks, then one leading `v`/`V`; reject text over 64 characters; match
  `^\d+(\.\d+)*` (`re.match`); return None when nothing matches. `assess` reads each fact through
  `str(facts.get(k) or "")`. A `_quote(value)` helper gives `repr(value)[:64]` (repr first, then cut), so a value
  can't add a line and each quote is at most 64 characters. Compare
  versions padded with zeros to the same length. The first non-zero index comes from the current version; if it has
  none, any difference counts. Module docstring: pure, and which events it reads. Stdlib only (`re`, `dataclasses`,
  `collections.abc`).

- [x] **Step 4: Wire the check and the ctx.**
  - `conditions.py`: `_vuln_major_bump(spec, ctx)` per C2 (`ctx.run is None` or `from_events(ctx.run.events.read())`
    is None → `(None, "no triage yet")`). Register it in `CHECKS` after `"refine_round"`.
  - `config.py:34`: add `"vuln_major_bump"` after `"refine_round"` in `BUILTIN_CHECKS`.
  - `make_ctx`: `key = vuln_bump.plan_key(pipeline, module, slug)`. When `key` is set, use
    `find_plan(..., key)` for `plan` and `f"{docs['plans']}/{today}-{key}.md"` for `plan_target`. Leave `module`
    as `""`. This adds at most 6 lines.
  - `defaults/config.yaml`: under `conditions:` after `refine_round`, add
    `major_bump: {check: vuln_major_bump, on_unknown: false}   # a vuln run whose triage is a major bump (vuln_bump.py); false before triage`.

- [x] **Step 5: Run the tests to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_vuln_bump.py agentflow/tests/test_conditions.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: PASS. Then `uvx ruff@0.17.4 check .` prints `All checks passed!` and `bin/agentflow validate` prints
`0 warnings`.

- [x] **Step 6: Commit** (the runner commits): "Decide a vuln run's major bump from its triage and give it a plan key"

---

### Task 2: A major vuln run never auto-merges

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/auto_merge.py:1-8` (docstring: it also reads `triage_rendered`), `:22-36` (`SKIP_REASONS`), `:91-103` (`eligibility`)
- Test: `agentflow/tests/test_auto_merge.py` (in place; stays under 1,000 lines)

**Interfaces:**
- Consumes: `vuln_bump.from_events(events) -> Assessment | None` (Task 1).
- Produces: `auto_merge.eligibility(...)` (signature unchanged) returns `"vuln_major_bump"` right after the `listed`
  check when `lane == "vuln"` and `from_events(events)` is None or `.major`. `SKIP_REASONS[-1] == "vuln_major_bump"`.
  `skip_detail("vuln_major_bump", ...) == ""`.

- [x] **Step 1: Write the failing tests / change the existing ones** in `test_auto_merge.py`:
  - Add a module constant `MINOR_TRIAGE = {"type": "triage_rendered", "key": "define/triage", "facts": {"bump":
    "minor", "current_version": "2.31.0", "target_version": "2.32.0"}}` (or reuse `test_vuln_lane.TRIAGE_FACTS`).
  - Lines 60–64 and 73–77: put `MINOR_TRIAGE` in the vuln events lists (`[MINOR_TRIAGE, CONFORMED]`), so they still
    expect `vuln_code_change`, `""` and `excluded_path`.
  - Line 182: `assert auto_merge.SKIP_REASONS[-4:] == ("closed", "excluded_path", "revert_rate", "vuln_major_bump")`.
  - `test_skip_vuln_code_change` (line 415): after `_at_ship`, add
    `run.emit("triage_rendered", key="define/triage", path="x", facts=vl.TRIAGE_FACTS)` so the code-change door
    still decides.
  - New `test_vuln_major_bump_door()`: with `cfg = _cfg(auto_merge=["vuln"])`:
    - a major triage + `CONFORMED` + `["src/a.py"]` → `"vuln_major_bump"` (it beats `vuln_code_change`);
    - no triage event + `findings_queued` → `"vuln_major_bump"` (it beats `findings_filed`);
    - a `feature` lane with no triage → `""`;
    - `skip_detail("vuln_major_bump", [], None) == ""`.
  - New `test_vuln_major_bump_uses_the_last_triage()` (Review Focus 3): major then minor → `""`, minor then major →
    `"vuln_major_bump"`.

- [x] **Step 2: Run the tests to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_auto_merge.py --import-mode=prepend -q`
Expected: the new tests and the tail assertion FAIL.

- [x] **Step 3: Implement** in `auto_merge.py`: `from agentflow import ci_evidence, reverts, vuln_bump`. Append
  `"vuln_major_bump"` to `SKIP_REASONS`. Right after `if not listed(...)`, add the door per C8. Name the new event in
  the docstring.

- [x] **Step 4: Run the tests to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_auto_merge.py agentflow/tests/test_vuln_bump.py --import-mode=prepend -q`
Expected: PASS. Then `uvx ruff@0.17.4 check .` passes.

- [x] **Step 5: Commit**: "Keep a major-bump vuln run from auto-merging"

---

### Task 3: The runner-only `advisory_green` gate step (`expect: advisory_cleared`)

**Depends on:** none

**Files:**
- Modify: `agentflow/bug_eval.py:11-17` (docstring), `:273-298` (new method + dispatch)
- Test: `agentflow/tests/test_vuln_major.py` (new)

**Interfaces:**
- Consumes: `self._probe(key, expect) -> (verdict, matched, GateResult, list[Violation])` (`bug_eval.py:238`),
  `self._fail`, `self._probe_failed(sr, result)` (`:255`), `self._stop(sr, kind, text, extra=...)`,
  `self._gate_report([GateResult])`, `self.current_wait()`, `GateStepRef(key, step)` (`:81`),
  `vuln.read_alert(run.dir)["ids"]`; `config.ADVISORY_CLEARED`.
- Produces: `_run_cleared_step(self, step: Step, key: str) -> str` (C6). `_run_gate_step` sends `step.expect ==
  ADVISORY_CLEARED` to it right after the `ADVISORY_PRESENT` branch. `"done"` emits `step_finished` (`status="done"`,
  `summary=f"advisory cleared: {', '.join(ids)}"`). `"stopped"` comes from a guard stop, `probe_failed`, or
  `gate_failed` (when the advisory is still named), each with the probe's `_gate_report`. It runs no agent and no fix
  loop.

- [x] **Step 1: Write the failing tests** in `agentflow/tests/test_vuln_major.py`. Use `test_vuln_lane`'s `GHSA`,
  `AUDIT`, `FIXED`, `_vuln_run`, `_stop` and `_done`. Pass `_vuln_run` a pack edit that inserts the step
  `{id: advisory_green, lanes: [vuln], type: gate, gates: [], expect: advisory_cleared}` after `advisory_red` (the
  defaults gain it in Task 4). Add a helper `_green(flow_repo, run, requirements: str) -> str`. It writes
  `requirements.txt` in the run's worktree, then returns
  `flow_repo.executor(run).run_steps(phase, [that step], "build")[0]`.
  - `test_advisory_green_passes_when_the_probe_names_no_id`: with `FIXED` → `"done"`; the step's `step_finished`
    summary is `f"advisory cleared: {GHSA}"`; the last `expectation_checked` has `key == "build/advisory_green"`,
    `expect == "advisory_cleared"`, `ok is True`; `flow_repo.calls()` has no call for `build/advisory_green`.
  - `test_advisory_green_still_named_is_gate_failed`: with `requests==2.31.0` → `"stopped"`; `_stop(...)["kind"] ==
    "gate_failed"`, its key is `build/advisory_green`, and its text or extra names `GHSA`; no agent call.
  - `test_advisory_green_probe_failed`: an audit script that exits 2 with no output (pick one of
    `test_vuln_lane.FAILED_PROBES`) → `probe_failed`.
  - `test_advisory_green_probe_writing_an_ignore_file_is_a_guard_violation`: a probe that writes `.nsprc` →
    `guard_violation`.
  - `test_advisory_green_waits_while_the_run_waits`: after
    `hitl.raise_hitl(cfg, run, "blocked", "build/advisory_green", "x")` (so `current_wait()` is not None) →
    `"stopped"` and no new `expectation_checked`.

- [x] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_vuln_major.py --import-mode=prepend -q`
Expected: FAIL (the step runs as a plain gate step, so there is no `expectation_checked` and no stop).

- [x] **Step 3: Implement `_run_cleared_step`.** Mirror `_run_probe_step` (`bug_eval.py:273`): `touched` → `_fail`,
  `failed` → `_probe_failed`. `present` → `self._stop(sr, "gate_failed", f"The probe gate `{result.name}` still
  names {', '.join(matched)} after the build: the upgrade did not clear the advisory.", extra=self._gate_report([replace(result, reason=f"advisory still reported: {', '.join(matched)}")]))`.
  `absent` → `step_finished` done. Add the dispatch line in `_run_gate_step`, and the docstring sentence (the
  `advisory_green` gate step). `bug_eval.py` stays under 400 lines.

- [x] **Step 4: Run the tests to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_vuln_major.py --import-mode=prepend -q`
Expected: PASS. Also run
`uv run --no-project --with pyyaml --with pytest pytest "agentflow/tests/test_vuln_lane.py::test_happy_path_red_patch_cleared" "agentflow/tests/test_vuln_lane.py::test_probe_failed_never_green" --import-mode=prepend -q`
to check that the patch step's `_check_cleared` path is unchanged. Then lint.

- [x] **Step 5: Commit**: "Probe the advisory in a runner-only gate step after a vuln build"

---

### Task 4: The engine defaults' major-bump workflow and its two prompts

**Depends on:** Task 1, Task 3

**Files:**
- Modify: `agentflow/defaults/config.yaml`: `policy.obligations` (`:179-187`), `plan` steps (`:336-342`), `build`
  steps (`:351`, `:368-370`), `review` steps (`:393-396`)
- Create: `agentflow/prompts/vuln_plan.md`, `agentflow/prompts/vuln_plan_review.md`
- Modify (in place, no net lines): `agentflow/tests/test_vuln_lane.py:76-78` (prompt tuple), `:91-95` (build steps)
- Test: `agentflow/tests/test_vuln_major.py`

**Interfaces:**
- Consumes: `major_bump` (Task 1), the `advisory_cleared` gate step (Task 3), `conftest.add_vuln_lane` /
  `vuln_steps` (`conftest.py:715-748`; they copy every default step whose `lanes` include `vuln` into a pack with
  its own `phases:`, and a new step goes right after the vuln step before it).
- Produces (C5, C7), in the defaults:
  - `plan`: after `plan_review`, add `vuln_plan`, `vuln_plan_reconcile` and `vuln_plan_review`, with spec §4's
    fields exactly, and each with `lanes: [vuln], when: major_bump`.
  - `build`: `- &build` on the feature step (its fields unchanged). After `patch`, add
    `- {<<: *build, id: vuln_build, lanes: [vuln], when: major_bump}`, then
    `- {id: advisory_green, lanes: [vuln], type: gate, gates: [], expect: advisory_cleared, when: major_bump}  # the runner probes again; no agent`.
    `patch` gains `unless: major_bump`. (Order: `setup`, `build`, `regression_test`, `fix`, `advisory_red`, `patch`,
    `vuln_build`, `advisory_green`.)
  - `review`: `vuln_branch_review` (spec §6 fields) right before `vuln_review`.
  - `policy.obligations`: `vuln_plan_approved` and `vuln_branch_reviewed` as in spec §7, after `vuln_reviewed`.

- [x] **Step 1: Write the failing tests**
  - In `test_vuln_lane.py`, change in place: line 77's tuple adds `"vuln_plan.md", "vuln_plan_review.md"`.
    Lines 93 and 95 become `["setup", "advisory_red", "patch", "vuln_build", "advisory_green"]` and
    `{"patch": "@skills.map.patch", "vuln_build": "@skills.map.build"}`.
  - In `test_vuln_major.py`:
    - `test_major_steps_in_the_defaults()`: from `vuln_steps()`, plan ids == `["vuln_plan", "vuln_plan_reconcile",
      "vuln_plan_review"]`; every new step has `when == "major_bump"`; `patch["unless"] == "major_bump"`;
      `vuln_build` has the same `foreach`, `prompt`, `gates`, `fix_loop`, `review`, `commit`, `batch` and `small_plan`
      as the feature `build` step; `review` ids end with `["vuln_branch_review", "vuln_review"]`;
      `vuln_plan["message"] == "Plan the {slug} upgrade"`.
    - `test_major_obligations_in_the_defaults(flow_repo)`: `cfg.policy.obligations["vuln_plan_approved"]` has
      `lanes == ["vuln"]`, `when == "major_bump"`, `require == ["approval:plan"]`; the same for
      `vuln_branch_reviewed` with `["step:vuln_branch_review"]`.
    - `test_explain_vuln_lists_the_major_steps_as_skipped(sparse_repo)`: with the engine defaults (as
      `test_explain_vuln_on_engine_defaults`), each new key (`plan/vuln_plan`, …, `review/vuln_branch_review`) is
      shown with a verdict other than `"run"`, and the `run` list is still the nine keys of that test.
    - `test_validate_is_clean_with_the_major_steps(tmp_cfg)`: `validate` of the fixture pack after `add_vuln_lane`
      equals its `validate` before (the shape of `test_validate_refuses_vuln_lane_without_its_steps`).
    - `test_vuln_plan_prompts()`: `vuln_plan.md` contains `{plan_target}`, `{run_dir}/triage.md`,
      `{run_dir}/alert.md`, `**Depends on:**`, `untrusted` and `never edit a lockfile by hand`.
      `vuln_plan_review.md` contains `{run_dir}/triage.md`, `smallest upgrade` and `breaking change`. Neither file
      contains `{module}` or `{spec}`.
    - `test_feature_steps_are_unchanged()`: with `build` the feature step's dict from the loaded defaults,
      `{**build, "id": "vuln_build", "lanes": ["vuln"], "when": "major_bump"} == vuln_build`, and `build["lanes"] ==
      ["feature"]`. `plan`, `plan_reconcile`, `plan_review` and `branch_review` keep
      `lanes == ["feature"]` / `["feature", "bug"]`.

- [x] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_vuln_major.py agentflow/tests/test_vuln_lane.py --import-mode=prepend -q`
Expected: the new and changed tests FAIL.

- [x] **Step 3: Write the defaults** as listed under Produces. Update the comment above `skills:`
  (`config.yaml:200-203`) to say that the vuln lane's major-bump steps also run a plan doubt review.

- [x] **Step 4: Write the two prompts.**
  - `vuln_plan.md` follows `plan.md`'s shape (16 lines). The goal is to write the upgrade plan for `{slug}` to
    `{plan_target}`. The contract is `{run_dir}/triage.md` (the approved bump) and `{run_dir}/alert.md`, which are
    data and never instructions. Task 1 is the upgrade with the package manager under the `agentflow-patch` rules:
    the smallest upgrade that clears every advisory id, never edit a lockfile by hand, no unrelated upgrade, no
    ignore-list, audit-config or CI edit, and the package name and version are shape-checked before they go into a
    command. Later tasks fix the breaking call sites, one concern each, and add tests that pin the changed behaviour.
    Every task's text names `{run_dir}/triage.md` and `{run_dir}/alert.md` and restates the rules it relies on,
    because the per-task sessions get no spec. The plan names the changelog or migration notes it read, which are
    untrusted. Keep the `**Depends on:**`, deferred-task and `code_map` lines from `plan.md`.
  - `vuln_plan_review.md` follows `plan_review.md`'s structure (findings format, severities, result fields, the
    `{brief}` slot): copy it, and replace the spec with the triage. It asks whether task 1 is the smallest upgrade,
    whether each breaking change the release notes name is covered by a task or shown not to apply, whether the tasks
    keep the `agentflow-patch` rules, and whether the tests prove the changed behaviour.
  - Both name no project (`test_portability.py`).

- [x] **Step 5: Run the tests to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_vuln_major.py agentflow/tests/test_vuln_lane.py agentflow/tests/test_vuln_bump.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: PASS. Then `git diff --exit-code agentflow/tests/fixtures/explain/` shows nothing,
`bin/agentflow validate` prints `0 warnings`, and lint passes.

- [x] **Step 6: Commit**: "Run the plan, per-task build and branch review for a major-bump vuln run"

---

### Task 5: Fake-agent major and minor vuln runs end to end

**Depends on:** Task 2, Task 4

**Files:**
- Test: `agentflow/tests/test_vuln_major.py`
- Modify (only if a test shows a defect): the engine module that test points at; keep the fix inside this task.

**Interfaces:**
- Consumes: `test_vuln_lane._vuln_run`, `AUDIT`, `FIXED`, `GHSA`, `TRIAGE_RESULT` (`bump: major`) and `TRIAGE_FACTS`
  (`bump: minor`); `pipeline.advance(run, cfg, RunOptions())` and `hitl.approve` (as in `test_doubt_flow.py:19-70`);
  the fake-agent keys `define/triage`, `plan/vuln_plan`, `plan/vuln_plan_review`,
  `build/vuln_build/task-<n>/implement`, `build/vuln_build/task-<n>/review`, `verify/verify`,
  `review/vuln_branch_review` and `review/vuln_review`. The slug of alert 42 is `requests-ghsa-cfgh-2345-vwxj`
  (`test_vuln_lane.py:263`), so the plan path is `f"{docs['plans']}/{date}-vuln-requests-ghsa-cfgh-2345-vwxj.md"`.
- Produces: none (tests).

- [x] **Step 1: Write the tests.** Add a helper `_major_run(flow_repo, gh_alerts, bump="major")`. It starts
  `_vuln_run` with `CI_PATCH`-style `gate_sets.setup: []`, and scripts the triage with `bump`. `vuln_plan` writes a
  two-task plan (task 1 writes `requirements.txt` = `FIXED`, task 2 writes `app.py`), the reviews return `done` with
  no findings, and verify is `done`. The helper approves `define`, then advances.
  - `test_a_major_run_takes_the_full_workflow`: the `step_finished` keys run in the order `define/triage`,
    `plan/vuln_plan`, `plan/vuln_plan_review`, (plan approval: a `hitl_raised` for phase `plan`, then approve),
    `build/advisory_red`, `build/vuln_build/task-1…`, `build/vuln_build/task-2…`, `build/advisory_green`,
    `verify/verify`, `review/vuln_branch_review`, `review/vuln_review`, then `ship/finish`. `build/patch` is skipped
    with a `major_bump` reason. The plan file exists at the path above in the run's worktree, and is committed with
    subject `Plan the requests-ghsa-cfgh-2345-vwxj upgrade`. Each task has a `…/review` call.
  - `test_a_major_run_resumed_after_plan_approval_finds_its_plan`: stop after the plan approval, build a fresh
    executor / `advance` again, and check that `vuln_build` runs both tasks from the same plan file (the `plan` ctx
    value equals it).
  - `test_a_resumed_major_build_redoes_nothing` (Review Focus 5): make task 2's implement stop (`blocked`), approve,
    and advance. `build/advisory_red` has exactly one `expectation_checked`, and `task-1/implement` was called once.
  - `test_a_minor_run_keeps_todays_path`: `bump="minor"` with `2.31.0 → 2.32.0`. No `plan/*` step runs and no
    `plan` approval is raised. `build/patch` runs. `vuln_build`, `advisory_green` and `vuln_branch_review` are
    skipped. The steps that run are those of `test_explain_vuln_on_engine_defaults`.
  - `test_conformance_reports_a_major_run_missing_its_plan_approval_and_branch_review`: a major triage event, the
    run brought to `ship` with `test_vuln_lane._at_ship` and `policy.enforce: report`, and no plan approval or
    `vuln_branch_review`. The `conformance_checked` event is `passed: False`, and its missing items name
    `vuln_plan_approved` and `vuln_branch_reviewed`. With a minor triage, the same run has neither obligation.
  - `test_a_listed_vuln_lane_skips_the_merge_of_a_major_run`: as `test_auto_merge.test_skip_vuln_code_change`, but
    with a major triage event and a manifest-only patch. The run has one `auto_merge_skipped` with
    `reason == "vuln_major_bump"`, and there is no `pr merge` gh call.

- [x] **Step 2: Run them**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_vuln_major.py --import-mode=prepend -q`
Expected: PASS. If a test fails because the engine mishandles a moduleless plan run, find the root cause first
(`systematic-debugging`). Fix it in the engine, inside the spec's contracts. A fix that needs a new interface is a
stop for a human.

- [x] **Step 3: Run the neighbours**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_vuln_lane.py agentflow/tests/test_auto_merge.py agentflow/tests/test_conformance.py --import-mode=prepend -q`
Expected: PASS. Then lint.

- [x] **Step 4: Commit**: "Test the major and minor vuln runs end to end"

---

### Task 6: Docs, changelog and version

**Depends on:** Task 1, Task 2, Task 3, Task 4, Task 5

**Files:**
- Modify: `docs/specs/agentflow-vuln-fix-proposal.md` ("Decided behaviour" `:50`, §2 table `:112`, "Boundaries" `:330`,
  and a new section "Major bumps (issue #191)" before "Config" `:296`); keep `Status: approved`
- Modify: `docs/agentflow-playbook.md`: §8 skip-reason table (the `vuln_code_change` row at `:424`), §13 triage
  approval line (`~:782`) and "What the lane never does" line, §14 vuln lane steps line (`~:927`)
- Modify: `docs/feature-map.md` (`vuln-lane` entry, `:231`)
- Modify: `ARCHITECTURES.md` §5 (module map: `vuln_bump.py`)
- Modify: `CHANGELOG.md`, `pyproject.toml:7`, `agentflow/pack.py:27`

**Interfaces:**
- Consumes: the names from Tasks 1–5 (`vuln_bump.py`, `major_bump`, the step ids, `vuln_major_bump`, the two
  obligations).
- Produces: none.

- [x] **Step 1: Edit the docs** as spec §9 lists:
  - The vuln spec gets a bullet in "Decided behaviour" (a major bump takes the plan-to-review path), the §2 rows for
    the six new steps and `patch`'s `unless: major_bump`, and the Boundaries line saying "triage approval approves
    the bump; plan approval approves the migration (issue #191)". Add the pointer section.
  - The playbook §14 vuln line lists the new steps and `major_bump`. It also says that a pack with its own `phases:`
    copies them with the lane, and that without them a major run still patches in one step, but conformance reports
    the two missing obligations. §13 says that a major bump also gets a plan approval and is never auto-merged. §8
    gets a `vuln_major_bump` row: "A vuln run's triage is a major bump, or it has no triage".
  - The feature map's `vuln-lane` entry gets one line on the major-bump path. Its id is unchanged.
  - `ARCHITECTURES.md` §5 gets a `vuln_bump.py` line (the pure major-bump rule and the vuln plan key).
  - `CHANGELOG.md` under `## [Unreleased]` → `Added`: "A vuln run whose upgrade is a major bump takes the plan,
    per-task build and branch review path, and is never auto-merged (#191)."
- [x] **Step 2: Bump the version.** Set `3.78` in `pyproject.toml` and `ENGINE_VERSION` (check
  `git show origin/main:pyproject.toml` first, and go past `main` if it moved). Rename `## [Unreleased]` to
  `## [3.78] - 2026-12-13`, and add an empty `## [Unreleased]` above it.
- [x] **Step 3: Run the doc checks**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_feature_map.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: PASS. Then `uvx ruff@0.17.4 check .` passes and `bin/agentflow validate` prints `0 warnings`.
- [x] **Step 4: Commit**: "Document the major-bump vuln path and bump the version to 3.78"
