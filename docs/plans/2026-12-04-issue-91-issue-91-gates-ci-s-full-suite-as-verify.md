# Issue 91: CI's Full Suite as Verify Evidence, G4 and G5 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a pack take CI's full suite on the pushed sha as the verify evidence (`verify.evidence: ci`), open the draft PR after `verify` by default (G4), and ship the `python-uv` starter's affected tier plus the "Slow test gates" docs (G5).

**Architecture:** One new pure module, `agentflow/ci_evidence.py`, holds the rules: the per-app latest-run judgement of check runs and commit statuses, the `ci_paths` floor, and the list of changed files no local gate covers. The code that acts on them lives in the existing modules. `gitops` reads the checks and statuses on one sha, `conformance` marks `gates:verify` as `waiting_ci` or falls back, `lanes._gate_tier` runs the verify step at the affected tier from the fork base, and `ci_lane` records `ci_evidence` before it marks the PR ready or merges. G4 is one config helper, `config.early_pr_phase`, used everywhere `ci.early_pr_after` is read today. q2 adds job tracking to `detect` and a commented block to `init`.

**Tech Stack:** Python 3.12, stdlib and `pyyaml>=6`, pytest with `fake_agent.py` and the fake `tests/bin/gh`.

**Spec:** `docs/agentflow-issue-91-proposal.md` (approved). It points to `docs/agentflow-issue-84-proposal.md` §"CI evidence", §"G4" and §"G5" for the design it takes over. Read those sections by heading (`grep -n '^#'`) and don't read either doc whole.

## Global Constraints

- Engine dependencies stay stdlib + `pyyaml>=6`. No new import.
- No project strings in the engine (`test_portability.py`).
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical: `git diff --exit-code agentflow/tests/fixtures/explain/`.
- Config keys:
  - `verify.evidence`: `local` | `ci`, default `local`. Any other value is an error.
  - `verify.ci_checks`: under `ci`, a non-empty list of non-empty strings (error). Set under `local`, it is a warning.
  - `verify.ci_paths`:
    - Default `[".github/workflows/**"]`, and that default is a floor. The effective list is `[".github/workflows/**", *pack's]`.
    - `[]` or `null` is a warning.
  - The whole `verify` block is in `config_edit._PROTECTED_KEYS`.
- `validate` warns when a pack sets `verify.evidence: ci` and a lane in `lanes` has no `type: ci` step.
- Event names and payloads:
  - `ci_evidence {sha, checks: [{name, conclusion, app, url}]}`
  - `ci_evidence_fallback {reason: "ci_paths", paths}` or `{reason: "no_ci_step"}`
  - `ci_evidence_missing {sha, missing}`
- Per-app rule (q3, q5):
  - For each app, the latest completed run of each name counts, and every counted run must be `success`.
  - `neutral`, `skipped`, `cancelled`, `timed_out`, `action_required` and `stale` block. An in-progress run is pending.
  - A commit status whose `context` equals the name counts as app `"status"` with its `target_url`. Only the latest status per context counts.
    - `success` passes, `pending` waits, and `failure` or `error` blocks.
  - Unparseable output is pending, never met.
- Never accept a check or a status from any sha but the pushed one. Never count a pending check. Never mark ready or merge while `gates:verify` is `waiting_ci`.
- `init` and `detect` never write an active `verify` key. q2's block is commented out and only for a non-matrix job, and the job name passes the safe-name check (no newline, no `#`, quoted).
- G4: `ci.early_pr_after` defaults to `verify`, or to `""` for a pack with no `verify` phase before `finish`. The phase-order check runs only on a value the pack wrote.
- G5: only the `python-uv` starter's `tests` gate ships `affected` and a `report`. `node-pnpm` and `go` ship neither. `detect` proposes a parallel-runner flag only when the repository already depends on one.
- The security overlay applies: this plan changes `detect.py` and `init.py`, and `gitops`, `detect` and `init` read untrusted data.
- Ask first: switching this repository's pack to `ci`, or changing `.github/workflows/`. Don't do either in this plan.
- Test command: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/<file>.py --import-mode=prepend -q`. Lint with `uvx ruff@0.17.4 check .`, which must print `All checks passed!`.

## Review Focus

1. A CI job name containing `${{ }}`, `#`, a newline or a quote. `init` writes no block, prints a note, and never writes an active key (Task 9, `test_init_skips_unsafe_ci_job_name`).
2. A commit with more than 100 check runs. The reader pages through all of them, so a matching check on page 2 still counts (Task 3, `test_check_runs_at_reads_every_page`).
3. A re-run still in progress on top of an earlier `success` of the same name and app. It is pending, never met (Task 3, `test_rerun_in_progress_is_pending`).
4. A pack that writes `ci_paths: []`. Validate warns, and a change to `.github/workflows/ci.yml` still falls back to the local full set (Task 5, `test_empty_ci_paths_keeps_workflow_floor`).
5. A run whose graph snapshot is missing or corrupt. The verify step fails open to the changed paths alone, with no stop (Task 4, `test_ci_verify_without_snapshot_uses_changed_paths`).

---

## File Structure

| File | Change | Responsibility |
|---|---|---|
| `agentflow/ci_evidence.py` | Create | Pure rules. It reads no file or clock and never raises. It is imported by `conformance.py`, `ci_lane.py`, `lanes.py`, `feature_lane.py` and `config.py`, which imports it only inside functions. |
| `agentflow/defaults/config.yaml` | Modify | The `verify:` block. Drops the active `ci.early_pr_after: ""`. |
| `agentflow/config.py` | Modify | `VerifyConfig`, `Config.verify`, `early_pr_phase`, and the `validate` checks. |
| `agentflow/config_edit.py` | Modify | Adds `"verify"` to `_PROTECTED_KEYS`. |
| `agentflow/gitops.py` | Modify | `check_runs_at` and `statuses_at`. |
| `agentflow/tests/bin/gh` | Modify | Fake `commits/<sha>/check-runs` and `commits/<sha>/status`. |
| `agentflow/lanes.py` | Modify | `_gate_tier` for the verify step under `ci`. |
| `agentflow/graph_lane.py` | Modify | `_test_importers`, which finds the test files that import the changed paths, from the pinned snapshot. |
| `agentflow/conformance.py` | Modify | The `waiting_ci` status, the fallbacks, and satisfying a finding by `ci_evidence`. |
| `agentflow/ci_lane.py` | Modify | Evidence before ready or merge, the missing-checks fallback, and `ci.fix` at the affected tier with `ci_paths` forbidden. |
| `agentflow/pipeline.py` | Modify | Calls `early_pr_phase` at lines 893 and 1293. |
| `agentflow/feature_lane.py`, `agentflow/verification.py` | Modify | The PR body's "changed files with no local tests" line. |
| `agentflow/signals.py` | Modify | `full_suite_runs` counts each `ci_evidence`. |
| `agentflow/starters/python-uv/config.yaml` | Modify | The `tests` gate's `affected` and `report`. |
| `agentflow/detect.py`, `agentflow/init.py` | Modify | The xdist flag, `Detected.ci_test_job`, and the commented `verify` block. |
| Docs | Modify | Playbook §7, §8, §12 ("Slow test gates") and §14; `ARCHITECTURES.md` §5; the `CLAUDE.md` module list; throughput decision 3; `CHANGELOG.md`. |

---

### Task 1: The `verify` config block

**Files:**
- Modify: `agentflow/defaults/config.yaml`, `agentflow/config.py`, `agentflow/config_edit.py:71-78`, `docs/agentflow-playbook.md` (§14)
- Test: `agentflow/tests/test_config.py`, `agentflow/tests/test_config_edit.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class VerifyConfig: evidence: str = "local"; ci_checks: tuple[str, ...] = (); ci_paths: tuple[str, ...] = (".github/workflows/**",)` in `config.py`
  - `Config.verify: VerifyConfig`
  - `config.has_ci_step(config: Config, lane: str) -> bool`: true when the lane's phases hold a step with `type: ci`. It is static and evaluates no `when:`.
  - `ci_evidence.CI_PATHS_FLOOR = (".github/workflows/**",)`
  - `ci_evidence.effective_ci_paths(pack_paths: Sequence[str] | None) -> list[str]`: the floor first, then the pack's paths, deduplicated in order.

**Depends on:** none

- [x] **Step 1: Write the failing tests**

```python
# test_config.py
def test_verify_defaults_to_local(tmp_path):         # engine layer only
    cfg = load(...); assert cfg.verify.evidence == "local"
    assert cfg.verify.ci_checks == () and cfg.verify.ci_paths == (".github/workflows/**",)
def test_verify_evidence_must_be_local_or_ci():      # evidence: remote -> error at "verify.evidence"
def test_verify_ci_needs_ci_checks():                # evidence: ci, ci_checks: [] / [""] / missing -> error "verify.ci_checks"
def test_verify_ci_checks_under_local_warns():       # evidence: local, ci_checks: [tests] -> warning
def test_verify_empty_ci_paths_warns():              # ci_paths: [] and ci_paths: null -> warning "verify.ci_paths"
def test_verify_ci_warns_for_lane_without_ci_step(): # evidence: ci, a lane whose phases have no type: ci step -> warning naming the lane
def test_effective_ci_paths_keeps_floor():
    assert effective_ci_paths([]) == [".github/workflows/**"]
    assert effective_ci_paths(None) == [".github/workflows/**"]
    assert effective_ci_paths(["ci/**", ".github/workflows/**"]) == [".github/workflows/**", "ci/**"]
# test_config_edit.py
def test_verify_block_is_protected():                # propose(...) on verify.evidence / verify.ci_checks / verify.ci_paths is refused as protected
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py agentflow/tests/test_config_edit.py --import-mode=prepend -q -k "verify or ci_paths"`
Expected: FAIL (`Config` has no attribute `verify`).

- [x] **Step 3: Implement**

- Add the `verify:` block to `defaults/config.yaml` with a comment for each key.
- Add `VerifyConfig`, parse it in the config loader, and add `has_ci_step`.
- Add a `verify()` validator called from the main validate pass: the errors and warnings above, and the `no_ci_step` warning for each lane in `lanes` when `evidence == "ci"`.
- Create `ci_evidence.py` with `CI_PATHS_FLOOR` and `effective_ci_paths` only, and a module docstring stating that it is pure.
- Add `"verify"` to `_PROTECTED_KEYS`.
- Add one §14 line per key to the playbook.

- [x] **Step 4: Run them and see them pass**

Run the Step 2 command. Then:
- `bin/agentflow validate` prints `0 warnings`.
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_explain.py --import-mode=prepend -q` passes.
- `git diff --exit-code agentflow/tests/fixtures/explain/` exits 0.

- [x] **Step 5: Commit**: "Add the verify.evidence, ci_checks and ci_paths config keys"

### Task 2: G4: open the draft PR after `verify` by default

**Files:**
- Modify:
  - `agentflow/defaults/config.yaml:266`
  - `agentflow/config.py:3597-3609`
  - `agentflow/pipeline.py:893`, `:1293`
  - `agentflow/config_edit.py:258` (the field's help text: "empty = after verify, or at finish with no verify phase")
  - `CHANGELOG.md` (under `Changed`)
- Test: `agentflow/tests/test_config.py:2152-2162`, `agentflow/tests/test_ci.py`

**Interfaces:**
- Produces: `config.early_pr_phase(config: Config) -> str`.
  - It returns the pack's `ci.early_pr_after` when any layer above the engine wrote it, `""` included.
  - Otherwise it returns `"verify"` when a phase named `verify` comes before the phase holding the `finish` step.
  - Otherwise it returns `""`.

**Depends on:** none

- [x] **Step 1: Write the failing tests**

```python
def test_early_pr_defaults_to_verify():          # python fixture pack, no early_pr_after -> early_pr_phase(cfg) == "verify"
def test_early_pr_empty_without_verify_phase():  # pack with phases [define, build, ship] -> "" and validate gives 0 warnings
def test_early_pr_explicit_empty_keeps_finish(): # ci.early_pr_after: "" -> ""
def test_early_pr_order_check_only_on_written(): # pack writes "ship" -> error as today; default never errors
# test_ci.py
def test_default_pack_opens_draft_after_verify(): # a run with no early_pr_after: pr_opened (draft) comes after verify's phase_approved and before finish
```

Update `test_early_pr_after_must_name_a_phase_before_finish` (line 2153) to assert `early_pr_phase` instead of the raw engine value. Existing `test_ci.py` and `test_pipeline.py` cases that pin the PR opening at `finish` get `"early_pr_after": ""` in their own `ci` dict, as `test_ci.py:592` already does. Don't edit the fixture packs.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py agentflow/tests/test_ci.py --import-mode=prepend -q -k early_pr`
Expected: FAIL (`early_pr_phase` is not defined).

- [x] **Step 3: Implement**

- Remove the active `early_pr_after: ""` line and keep a comment with the new rule.
- To learn whether the pack wrote the key, read the merged layers' origin, as `config show --effective` does (`layers.py`).
- Replace both `cfg.ci.get("early_pr_after") == name` comparisons with `early_pr_phase(cfg) == name`.
- Add the CHANGELOG `Changed` line.

- [x] **Step 4: Run them and see them pass**

Run the Step 2 command, then the whole of `test_ci.py`, `test_pipeline.py` and `test_config.py` with the same command (drop `-k`). Then `bin/agentflow validate` prints `0 warnings`, and `git diff --exit-code agentflow/tests/fixtures/explain/` exits 0.

- [x] **Step 5: Commit**: "Open the draft PR after verify by default"

### Task 3: Read and judge CI checks on one sha

**Files:**
- Modify: `agentflow/ci_evidence.py`, `agentflow/gitops.py` (next to `gh_json` at line 70), `agentflow/tests/bin/gh`
- Test: `agentflow/tests/test_ci_evidence.py` (create), `agentflow/tests/test_gitops.py`

**Interfaces:**
- Consumes: the existing `gitops._gh` (line 102) and `gitops.gh_json` (line 70).
- Produces:
  - `ci_evidence.Counted`: frozen dataclass `name: str; conclusion: str; app: str; url: str`. Its `as_event()` returns a dict with exactly those four keys.
  - `ci_evidence.Judgement`: frozen dataclass `state: Literal["met", "failed", "pending", "missing"]; counted: tuple[Counted, ...]; failed: tuple[str, ...]; missing: tuple[str, ...]`.
  - `ci_evidence.judge(check_runs: object, statuses: object, names: Sequence[str]) -> Judgement`. It never raises.
    - A non-list input, an entry that isn't a dict, or a missing `name`/`context` is not counted.
    - `check_runs is None` (a failed read) gives `pending`.
    - The latest run per (name, app) is the highest integer `id`.
    - State order: `failed` if any counted entry blocks; else `pending` if any matching entry is in progress or `pending`; else `missing` if some name has no matching entry at all; else `met`.
  - `gitops.check_runs_at(worktree: Path, sha: str) -> list[dict] | None`.
    - It runs `gh api --paginate "repos/{owner}/{repo}/commits/<sha>/check-runs?per_page=100" --jq '.check_runs[] | {id, name, status, conclusion, app: .app.slug, url: .html_url}'` and parses one JSON object per line.
    - It returns `None` on any failure or when `sha` doesn't match `^[0-9a-f]{40}$|^[0-9a-f]{64}$`.
  - `gitops.statuses_at(worktree: Path, sha: str) -> list[dict] | None`: the same rules, with `commits/<sha>/status` and `--jq '.statuses[] | {id, context, state, url: .target_url}'`.
  - Fake `gh`:
    - `api ... commits/<sha>/check-runs` prints the file `$FAKE_GH_CHECK_RUNS_DIR/<sha>` (NDJSON) or nothing.
    - `api ... commits/<sha>/status` prints `$FAKE_GH_STATUSES_DIR/<sha>`.
    - `FAKE_GH_FAIL_COMMITS=1` exits 1.

**Depends on:** Task 1

- [x] **Step 1: Write the failing tests**

```python
# test_ci_evidence.py
def run(name, app="github-actions", status="completed", conclusion="success", id=1): ...
def test_success_is_met():
    j = judge([run("tests")], [], ["tests"]); assert j.state == "met"
    assert j.counted[0].as_event() == {"name": "tests", "conclusion": "success", "app": "github-actions", "url": ""}
def test_rerun_pass_on_same_app_counts():   # id 1 failure, id 2 success, same app -> met
def test_other_app_failure_blocks():        # github-actions success + other-app failure, same name -> failed, failed == ("tests",)
@pytest.mark.parametrize("c", ["neutral","skipped","cancelled","timed_out","action_required","stale"])
def test_non_success_blocks(c): assert judge([run("tests", conclusion=c)], [], ["tests"]).state == "failed"
def test_rerun_in_progress_is_pending():     # id 1 success, id 2 status in_progress, same app -> pending
def test_missing_name():                     # run("lint") only, names ["tests"] -> missing, missing == ("tests",)
def test_status_success_counts_as_app_status():  # statuses [{context:"tests", state:"success", url:"u", id:1}] -> met, counted app "status", url "u"
def test_status_pending_waits_and_failure_blocks():  # pending -> pending; failure / error -> failed
def test_latest_status_per_context_counts(): # id 1 failure, id 2 success -> met
def test_malformed_input_never_raises():     # judge("x", 3, ["tests"]), judge([1, {"name": None}], [None], ["tests"]) -> state != "met"
def test_unreadable_checks_are_pending():    # judge(None, [], ["tests"]).state == "pending"
# test_gitops.py
def test_check_runs_at_refuses_bad_sha():    # "HEAD", "abc;rm", "a"*39 -> None, and no gh call is recorded
def test_check_runs_at_reads_every_page():   # fake file with 150 lines; the matching name is on line 140 -> its entry is returned
def test_check_runs_at_failure_is_none():    # FAKE_GH_FAIL_COMMITS=1 -> None
def test_statuses_at_reads_ndjson():
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ci_evidence.py agentflow/tests/test_gitops.py --import-mode=prepend -q -k "judge or met or pending or blocks or missing or status or check_runs or malformed or unreadable or rerun"`
Expected: FAIL (`judge` is not defined).

- [x] **Step 3: Implement** `judge`, `check_runs_at`, `statuses_at` and the fake `gh` handlers.

**Security:**
- Validate the sha before building the path.
- Pass every argument as a list element and never through a shell.
- Treat every field as untrusted. Keep `name`, `app` and `url` only when each is a `str`, cut each to 200 characters, and drop control characters.
- A line that isn't JSON is skipped and never raises.

- [x] **Step 4: Run them and see them pass**: run the Step 2 command.

- [x] **Step 5: Commit**: "Read and judge the CI checks on one commit"

### Task 4: The verify step at the affected tier under `ci`

**Files:**
- Modify: `agentflow/lanes.py:1527` (`_gate_tier`), `agentflow/graph_lane.py`, `agentflow/ci_evidence.py`, `agentflow/verification.py:165` (`render_pr`), `agentflow/feature_lane.py:1898`
- Test: `agentflow/tests/test_verify_ci.py` (create)

**Interfaces:**
- Consumes:
  - `Config.verify` (Task 1)
  - `verification.VERIFY_KEY`
  - `gitops.changed_since(worktree, sha) -> list[str]`
  - `graph_store.importers(conn, paths, cap) -> list[tuple[str, str, str]]`
- Produces:
  - `ci_evidence.untested(changed: Sequence[str], patterns: Sequence[str]) -> list[str]`: the changed paths that match no verify gate's `affected.paths` glob and were not mapped to a test file.
  - `GraphLane._test_importers(self, paths: Sequence[str], patterns: Sequence[str]) -> list[str]`: the source paths of `imports`/`tests` edges into `paths` that match `patterns`, read from the run's pinned `graph.sqlite`. It returns `[]` when there is no snapshot or on any error.
  - Event `untested_paths {key, paths}`, emitted once per verify gate set.
  - `verification.render_pr(found, story, stale, untested: Sequence[str] = ()) -> list[str]` adds the line `Changed files with no local tests: ` followed by each path in backticks, comma-separated, when `untested` is non-empty.

**Depends on:** Task 1

- [x] **Step 1: Write the failing tests**

```python
def test_ci_verify_runs_affected_from_fork_base():   # evidence: ci; a test file changed in build (not verify) -> verify's gate_result tier == "affected", command has that path
def test_ci_verify_adds_graph_importers():           # snapshot edge tests/test_a.py -imports-> src/a.py; src/a.py changed -> tests/test_a.py in the command
def test_ci_verify_without_snapshot_uses_changed_paths():  # no graph.sqlite -> no stop, tier affected over changed paths
def test_ci_verify_gate_without_affected_runs_full():
def test_ci_verify_skips_gate_with_no_mapped_path(): # only README.md changed -> gate result skipped "no affected paths"
def test_untested_paths_in_pr_body():                # src/b.py changed, no test imports it -> body has "Changed files with no local tests: `src/b.py`"
def test_local_verify_unchanged():                   # evidence: local -> verify tier == "full" (pins today's behaviour)
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_verify_ci.py --import-mode=prepend -q`
Expected: FAIL.

- [x] **Step 3: Implement**

`_gate_tier` returns `{"tier": "affected", "changed": (*changed_since(worktree, state.base_sha), *self._test_importers(...))}` when `self.cfg.verify.evidence == "ci"` and `sr.key == VERIFY_KEY`. The tracked importers must match the gate's `affected.paths`, and the cap is 200.

**Security:** the snapshot is opened read-only (`mode=ro` URI), as `graph_lane._impact` does. A path coming back from the store is kept only if it is a tracked path of the worktree.

- [x] **Step 4: Run them and see them pass**: run the Step 2 command, plus `test_gates.py`, `test_verification.py`, and `git diff --exit-code agentflow/tests/fixtures/explain/`.

- [x] **Step 5: Commit**: "Run the verify step at the affected tier when CI gives the evidence"

### Task 5: Conformance: `waiting_ci` and the local fallbacks

**Files:**
- Modify: `agentflow/conformance.py` (`Status` at line 45, `_gates` at 124, `audit` at 352, `render_section` at 494), `agentflow/ci_evidence.py`
- Test: `agentflow/tests/test_conformance.py`

**Interfaces:**
- Consumes:
  - `effective_ci_paths` and `has_ci_step` (Task 1)
  - `conditions.evaluate(cfg, cond, ctx).value`, the evaluator `flow_control.py:555` uses for a step's `when:`/`unless:`
- Produces:
  - `Status` gains `"waiting_ci"`.
  - `ci_evidence.ci_paths_changed(paths: Sequence[str], patterns: Sequence[str]) -> list[str]`, matched with the same glob rule as `guards`.
  - `conformance.ci_step_holds(executor, lane: str) -> bool`: a `type: ci` step exists in the lane and its `when:` holds now.
  - `conformance.satisfied_by_ci(events: list[dict], sha: str) -> bool`: a `ci_evidence` event exists for exactly that `sha`.
  - The `conformance_checked` finding for `gates:verify` carries `status: "waiting_ci"` or, after evidence, `"satisfied"` with `via: "ci_evidence"`.

**Depends on:** Task 1, Task 3

- [x] **Step 1: Write the failing tests**

```python
def test_ci_mode_marks_verify_waiting_without_local_run():  # evidence: ci, ci step holds, no ci_paths change -> status waiting_ci, no gate_result, no block in block mode
def test_ci_paths_change_falls_back():                       # .github/workflows/ci.yml changed -> ci_evidence_fallback {reason: "ci_paths", paths: [".github/workflows/ci.yml"]}, full set runs
def test_empty_ci_paths_keeps_workflow_floor():              # pack ci_paths: [] -> same fallback as above
def test_pack_ci_paths_add_to_floor():                       # ci_paths: ["ci/**"], ci/run.sh changed -> fallback
def test_no_ci_step_falls_back():                            # lane's ci step when: false -> ci_evidence_fallback {reason: "no_ci_step"}, full set runs, no human
def test_ci_evidence_on_pushed_sha_satisfies():              # satisfied_by_ci(events, sha) True; another sha -> False
def test_render_section_shows_waiting_ci():                  # the PR's Conformance section names "waiting for CI" for gates:verify
def test_local_mode_unchanged():                             # evidence: local -> full set runs once, as today
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_conformance.py --import-mode=prepend -q`
Expected: FAIL.

- [x] **Step 3: Implement**

In `audit`, before `missing_gates` runs the verify set, when `evidence == "ci"`:
- No ci step holds: emit `ci_evidence_fallback {reason: "no_ci_step"}` and go on as `local`.
- Else, the `ci_paths` changed in `changed_since(base_sha)`: emit `ci_evidence_fallback {reason: "ci_paths", paths}` and go on as `local`.
- Else: the `gates:verify` finding is `waiting_ci`. It is not missing and doesn't count toward a block.

- [x] **Step 4: Run them and see them pass**: run the Step 2 command and `test_feature_lane.py -k conformance`.

- [x] **Step 5: Commit**: "Let conformance wait on CI for the verify gates"

### Task 6: The `ci` step records evidence before ready or merge

**Files:**
- Modify: `agentflow/ci_lane.py` (`run_ci` at line 103, `_fix` at 317, `_ready` at 366, `_auto_merge` at 377), `agentflow/feature_lane.py` (`_conformance` near line 1721)
- Test: `agentflow/tests/test_ci_evidence_lane.py` (create)

**Interfaces:**
- Consumes:
  - `judge`, `check_runs_at`, `statuses_at` (Task 3)
  - `satisfied_by_ci` and `waiting_ci` (Task 5)
  - `gate_report.failed_paths(report, tail, tracked, patterns) -> list[str]`
  - `gitops.job_log(worktree, job_id) -> str`
- Produces:
  - `CiLane._ci_evidence(self, key: str, sha: str, waited_s: float) -> Literal["met", "failed", "pending", "missing"]`. It emits `ci_evidence` or `ci_evidence_missing`.
  - `CiLane._local_full_verify(self, key: str) -> bool`: runs the verify gate set at the full tier on the pushed tree and records results. A pass emits `conformance_checked` with `gates:verify` satisfied.
  - After evidence, `conformance_checked` is emitted again and `gitops.update_pr_body` refreshes the Conformance section.

**Depends on:** Task 3, Task 5

- [x] **Step 1: Write the failing tests**

```python
def test_ready_only_after_ci_evidence():         # checks pass, check-runs file has "tests" success -> events: ci_evidence{sha==pushed, checks[0].app}, then pr_ready
def test_evidence_from_other_sha_ignored():      # check-runs file only for an older sha -> no ci_evidence for pushed sha, no pr_ready
def test_failed_named_check_goes_to_fix():       # "tests" failure -> ci fix round, no pr_ready
def test_missing_check_runs_local_full_suite():  # no "tests" after appear_min -> ci_evidence_missing{sha, missing:["tests"]}, gate_result tier full; pass -> pr_ready
def test_missing_check_local_failure_goes_to_fix():
def test_status_only_success_is_evidence():      # statuses file only -> ci_evidence with app "status"
def test_never_merge_while_waiting_ci():         # ci.auto_merge lists the lane, evidence pending until timeout -> ci_failed stop, no gh pr merge call
def test_fix_runs_affected_and_forbids_ci_paths():  # failing log names tests/test_x.py -> fix gates tier affected incl. it; fix touching .github/workflows/ci.yml -> guard_violation
def test_new_push_needs_new_evidence():          # after a fix push, the old sha's ci_evidence doesn't satisfy; a new one is recorded for the new sha
def test_local_mode_ci_step_unchanged():         # evidence: local -> no check-runs read
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ci_evidence_lane.py --import-mode=prepend -q`
Expected: FAIL.

- [x] **Step 3: Implement**

In `run_ci`, on a pass verdict with `evidence == "ci"` and no `satisfied_by_ci(events, _pushed_sha())`, call `_ci_evidence` and act on the result:
- `met`: refresh the body, then ready or merge.
- `failed`: take the existing fix path.
- `pending`: keep polling, under the same `appear_min` and `timeout_min` clock.
- `missing` once `waited_s >= appear_min`: emit `ci_evidence_missing` and call `_local_full_verify`. A pass leads to ready, and a failure to `_fix` with the gate output.

`_ready` and `_auto_merge` re-check `satisfied_by_ci` for the current `_pushed_sha()` and refuse without it.

In `_fix` under `ci`:
- The step becomes `dataclasses.replace(step, forbid=[*step.forbid, *effective_ci_paths(cfg.verify.ci_paths)])`.
- Its gates run at the affected tier over `changed_since(base_sha)` plus `failed_paths(None, log_tail, tracked, patterns)`, passed through `sr.extra`.

- [x] **Step 4: Run them and see them pass**: run the Step 2 command and `test_ci.py`, `test_auto_merge.py`.

- [x] **Step 5: Commit**: "Take CI's named checks on the pushed commit as the verify evidence"

### Task 7: `full_suite_runs` counts CI evidence

**Files:**
- Modify: `agentflow/signals.py:479`
- Test: `agentflow/tests/test_signals.py`

**Interfaces:**
- Consumes: the `ci_evidence` event (Task 6).
- Produces: `_full_suite_runs(events, full_suite)` counts one run per `ci_evidence` event, on top of the local full batches.

**Depends on:** Task 6

- [x] **Step 1: Write the failing test**: `test_full_suite_runs_counts_ci_evidence`. Events with one `ci_evidence` and no full local batch give `full_suite_runs == 1`, and one `ci_evidence` plus one local full batch gives `2`.
- [x] **Step 2: Run it and see it fail**: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_signals.py --import-mode=prepend -q -k full_suite`. Expected: FAIL (it returns 0).
- [x] **Step 3: Implement**: add the count of `ci_evidence` events in `_full_suite_runs`.
- [x] **Step 4: Run it and see it pass**: run the Step 2 command.
- [x] **Step 5: Commit**: "Count CI evidence as a full-suite run"

### Task 8: G5: the `python-uv` starter's affected tier and the xdist flag

**Files:**
- Modify: `agentflow/starters/python-uv/config.yaml`, `agentflow/detect.py` (`_gate_sets` at 624, `detect` at 660)
- Test: `agentflow/tests/test_layers.py` (where the starters are already loaded), `agentflow/tests/test_detect.py`

**Interfaces:**
- Produces:
  - In the `python-uv` `tests` gate:
    - `run: uv run pytest -q --junitxml=.pytest_cache/agentflow-junit.xml`
    - `affected: {run: "uv run pytest -q --junitxml=.pytest_cache/agentflow-junit.xml {paths}", paths: ["**/test_*.py", "**/*_test.py"]}`
    - `report: .pytest_cache/agentflow-junit.xml`
  - `detect._depends_on(repo: Path, ref: str, package: str) -> bool`: reads `pyproject.toml` and `requirements*.txt` at the base ref through git only, matches a whole requirement name, and never raises.
  - When `pytest-xdist` is a dependency and the proposed pytest gate has no `-n`, `detect` adds ` -n auto` to that gate's `run` (not its `affected`) and a note.

**Depends on:** none

- [ ] **Step 1: Write the failing tests**

```python
def test_python_uv_starter_ships_affected_and_report():  # loaded gate has affected.run with {paths}, report set; validate 0 warnings
def test_node_and_go_starters_ship_no_affected():
def test_detect_adds_xdist_flag_when_dependency():       # pyproject dev deps list "pytest-xdist>=3" at base -> tests gate run ends " -n auto", note present
def test_detect_no_flag_without_dependency():            # no xdist, or "pytest-xdistx" -> run unchanged
def test_detect_reads_dependency_from_base_not_worktree(): # xdist only in the working tree's uncommitted file -> no flag
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_detect.py agentflow/tests/test_layers.py --import-mode=prepend -q -k "xdist or starter"`
Expected: FAIL.

- [ ] **Step 3: Implement** as in the Interfaces block. Then run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_plug_and_play.py --import-mode=prepend -q`, because the `python` toy repository takes this starter.
- [ ] **Step 4: Run them and see them pass**: run the Step 2 command and `test_plug_and_play.py`.
- [ ] **Step 5: Commit**: "Ship the python-uv starter's affected tier and propose xdist only when present"

### Task 9: q2: `init` proposes a commented CI-evidence block

**Files:**
- Modify:
  - `agentflow/detect.py` (`Detected` at line 64, `_Gates.add` at 290, `_job_gates` at 493)
  - `agentflow/init.py` (`render_pack` at 199, `_print_detection` at 596)
- Test: `agentflow/tests/test_detect.py`, `agentflow/tests/test_init.py`

**Interfaces:**
- Produces:
  - `_Gates.add(self, name: str, run: str, cwd: str | None, job: str | None = None) -> None`. It records `self.jobs[name] = job`.
  - `_job_gates` passes the job's `name:` when it is a `str`, else the job id.
  - `Detected.ci_test_job: str | None`: the job of the first gate in the proposed verify set that came from CI and is not fast (`_FAST_WORDS`). It is `None` when there is no such gate. Matrix jobs are already skipped by `_job_gates`.
  - `init._ci_check_name(name: str) -> str | None` returns `json.dumps(name)`. It returns `None` for an empty name, a name over 100 characters, any control character, newline or CR, a `#`, or a `${{`.
  - `render_pack` appends this block after the `vuln` block when `ci_test_job` passes the check:
    ```
    # CI evidence: take CI's full suite as the verify evidence instead of running it here.
    # Confirm the check's name on a real PR before you turn it on.
    # verify:
    #   evidence: ci
    #   ci_checks: [<quoted name>]
    ```
    When the name fails the check, it writes no block, and `_print_detection` prints the note `CI job name not safe to propose as a check: skipped the verify block`.

**Depends on:** Task 1

- [ ] **Step 1: Write the failing tests**

```python
def test_detect_records_ci_test_job_name():      # workflow job id "test", name "Unit tests", step "uv run pytest" -> ci_test_job == "Unit tests"
def test_detect_ci_test_job_falls_back_to_id():  # no name: -> "test"
def test_detect_matrix_job_gives_none():
def test_init_writes_commented_verify_block():   # pack text has "# verify:" and '#   ci_checks: ["Unit tests"]'; yaml.safe_load(text) has no "verify" key
def test_init_no_block_without_job():
@pytest.mark.parametrize("bad", ["a\nverify:\n  evidence: ci", "x # y", "${{ matrix.os }}", "", "a" * 101, 'a\rb'])
def test_init_skips_unsafe_ci_job_name(bad):     # no "# verify:" in text, note printed, safe_load has no "verify"
def test_init_never_writes_active_verify():      # for every case above, bin/agentflow validate on the written pack -> evidence local
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_detect.py agentflow/tests/test_init.py --import-mode=prepend -q -k "ci_test_job or verify_block or unsafe_ci or active_verify or matrix"`
Expected: FAIL.

- [ ] **Step 3: Implement** as in the Interfaces block.

**Security:**
- The workflow file is untrusted. Its job name is never run, never interpolated unquoted, and never written outside a `#` comment line.
- `json.dumps` quoting plus the check above means no name can end the comment or start a YAML key.

- [ ] **Step 4: Run them and see them pass**: run the Step 2 command and `test_plug_and_play.py`.
- [ ] **Step 5: Commit**: "Propose a commented CI-evidence block in init"

### Task 10: Docs, the changelog and the version bump

**Files:**
- Modify:
  - `docs/agentflow-playbook.md`:
    - §7: `waiting_ci` before ready
    - §8: the new events
    - §12: a new "Slow test gates" subsection covering parallel runners, `affected`, `report`, `timeout_min`, `early_pr_after`, `verify.evidence` and `gates.<name>.resource`
  - `ARCHITECTURES.md` §5: a `ci_evidence.py` row
  - `CLAUDE.md`: one sentence on `ci_evidence.py` next to `ci_lane.py`
  - `docs/specs/agentflow-throughput-proposal.md` decision 3: a note that it is reversed for `ci` packs
  - `CHANGELOG.md`
  - `pyproject.toml`, `agentflow/pack.py:27`
- Test: `agentflow/tests/test_packaging.py`

**Interfaces:** none.

**Depends on:** Task 1, Task 2, Task 3, Task 4, Task 5, Task 6, Task 7, Task 8, Task 9

- [ ] **Step 1: Update the docs and the changelog**

Under `[Unreleased]`:
- `Added`: `verify.evidence: ci`; the `python-uv` affected tier; init's commented block.
- `Changed`: G4, from Task 2.

Then:
- Bump `pyproject.toml` `[project] version` and `ENGINE_VERSION` from `3.34` to `3.35`. If `main` has moved past `3.34`, use the next minor past it.
- Rename `[Unreleased]` to `## [3.35] - 2026-12-04` and add a fresh empty `## [Unreleased]` above it.

- [ ] **Step 2: Run the checks**

Run each of these:
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_portability.py --import-mode=prepend -q`
- `uvx ruff@0.17.4 check .`
- `bin/agentflow validate`
- `git diff --exit-code agentflow/tests/fixtures/explain/`

Expected: the tests pass, ruff prints `All checks passed!`, validate prints `0 warnings`, and the explain diff is empty.

- [ ] **Step 3: Commit**: "Document CI evidence and release 3.35"
