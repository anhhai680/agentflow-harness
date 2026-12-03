# Ship: keep a run's ready PR mergeable after the run ends — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** For the lanes `ci.keep_mergeable` lists, `agentflow sync-prs` (and the queue, in the background) finds a finished run's ready PR that GitHub calls `CONFLICTING` or `DIRTY`. It syncs that PR in a `pr_sync` engine pipeline record that can be resumed: a sync session, the merge gates at the full tier, a push by sha, and the CI loop. The record ends `done` with GitHub calling the PR mergeable, or stops for a person. The finished run's own state and events are never touched.

**Architecture:** This follows the engine's pairing of a pure rule module with the code that acts on it.
- `agentflow/pr_sync.py` is pure: the skip reasons, `candidates`, `last_pushed`, `verdict`, `declined` and `failed_in_a_row`. It reads no file, no clock and no `gh`.
- `agentflow/pr_sync_run.py` acts on it:
  - the pass lock, the GitHub reads and `last_pass.json`;
  - the record: `Run.create(..., "pr_sync", engine_pipeline=True)`, a detached worktree, and a lanes `Executor` (`briefs=False`) that runs the shared helpers.
- `CILane` gains two helpers, extracted from `run_ci` and `_merge_sync` with no change in behaviour:
  - `watch_ci`, the wait-fix-rerun loop;
  - `_sync_for`, which syncs, then records the event its caller names.
- `gitops.push` raises a `PushRejected` subclass when git refuses a push because the branch moved. `sync_and_push(..., moved_ok=True)` turns that into `"moved"` instead of a stop.
- The record has no workflow step, so the golden `explain` files stay byte-identical.

**Tech Stack:** Python 3.12, stdlib plus `pyyaml`, the `gh` CLI (argv only, through `gitops`), and pytest with `fake_agent.py` and the fake `tests/bin/gh`.

**Spec:** `docs/agentflow-issue-92-proposal.md` (Status: approved). Read it by section (`grep -n '^#'`). The sections that matter most:
- "Decided behaviour" and "Acceptance criteria";
- "Design": the config, one pass, the `pr_sync` record, counting rounds, stops and the inbox, the queue, notifications, shared code;
- "Code Style", "Testing Strategy" and "Boundaries".

## Global Constraints

- The engine stays stdlib + `pyyaml>=6`. No project strings in the engine (`test_portability.py`).
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical. Check with `git diff --exit-code agentflow/tests/fixtures/explain/`.
- `ci.keep_mergeable`:
  - It is a list of lane names, default `[]`.
  - It is a `_PROTECTED_KEYS` entry. It is never a Settings field and never a `USER_KEYS` entry.
  - The code reads it with `.get(..., [])`, because a pack's own `ci:` block replaces the default block.
  - It ships with its four obligations: the `_PROTECTED_KEYS` entry, the `validate` checks, a `test_config_edit.py` case, and a playbook §14 line.
- These keys are reused with their current meaning, and no other key is added: `ci.sync_rounds`, `ci.fix_rounds`, `ci.rerun_rounds`, `ci.timeout_min`, `ci.appear_min` and `ci.poll_s`.
- `SKIP_REASONS = ("closed", "draft", "branch", "head_moved", "declined", "unknown", "mergeable", "waiting")`.
- `PR_SYNC_PIPELINE = "pr_sync"`:
  - It lives in `config.py` beside `RETRO_PIPELINE` and `ASK_PIPELINE`, and joins `state.ENGINE_PIPELINES`.
  - `state.NEVER_RESUMED = (RETRO_PIPELINE, ASK_PIPELINE)` is what the refusals read instead of `ENGINE_PIPELINES`.
- New events:
  - `pr_synced(key, sha, round, reason="conflicts")`;
  - `pr_sync_skipped(key, reason="head_moved")`;
  - `pr_sync_finished(key, outcome="ok", sha)`.
  - A record ends with the existing `run_finished(summary)`, `run_failed(reason)` or `run_cancelled(...)`.
  - A reject ends it with `run_cancelled(reason="rejected", note=<note>)`.
- The record's params are `{"source_run": <run id>, "url": <PR url>}`. Its key for every step event is the source lane's ci step key (`f"{ship_phase.name}/{ci_step.id}"`), so `_rounds`, `_fix` and the results files line up with the `ci` step.
- `last_pass.json` is `<pack.state_dir(repo)>/pr_sync/last_pass.json`, written only through `safeio`. The pass lock is `<runs_root(repo)>/pr_sync.lock` (an `fcntl.flock`, as in `retro._creating`).
- Push rules:
  - Only the runner pushes, by sha (`gitops.push(worktree, branch, sha=...)`), and never forced.
  - The branch it pushes is the source run's `state.branch`, never GitHub's `headRefName`, which is only compared.
  - No agent commits, pushes or calls `gh`. Nothing here merges a PR.
  - The finished source run's `state.json` and `events.jsonl` are never written.
  - The resolver never takes a `pr_sync` stop.
- Lint: run `uvx ruff@0.17.4 check .` after every task, test files included. It must print `All checks passed!`. `bin/agentflow validate` must print `0 warnings`.
- Every PR bumps the version (Task 9): `pyproject.toml` and `pack.ENGINE_VERSION` go from `3.34` to `3.35` (or past whatever `main` holds by then), and `CHANGELOG.md` gets its entry.
- Don't edit `.agentflow/**`. Turning the key on in this repository is "ask first".
- Security: plan and review with `security-and-hardening` and the `security-auditor` agent. The checks are in Tasks 1, 4, 6 and 7.

### Decisions this plan makes that the spec leaves open

1. **`last_pushed` also reads the records' `ci_round` shas.** The spec's list names only the records' `pr_synced` events, but its definition is "the sha the runner pushed last". A CI fix pushed inside a record is such a sha (`_push` records it as `ci_round`). Without it, every PR whose record pushed a fix would be `head_moved` for good.
2. **"No `pr_sync` record is live" means no record whose status is `running`.** If one is running, the pass prints one line naming it and stops. A record stopped for a person is not live: its PR's verdict is `waiting`.
3. **Continuing a record (`approve`, `retry`) waits for the pass lock** (a blocking `flock`), so one record runs at a time. What to do next depends on the state:
   - GitHub's head isn't `last_pushed`: `pr_sync_skipped head_moved`, end `done`.
   - The PR still conflicts, or the worktree has an unfinished merge (`MERGE_HEAD`): sync.
   - Otherwise, watch CI, then finish.
4. **`pipeline.advance` refuses a `pr_sync` record** (a `ValueError` naming `pr_sync_run`). Its `engine_refusal` call now reads `NEVER_RESUMED`, and without this guard an `advance` would walk the lane's phases for an engine record.
5. **After CI passes, a GitHub head that isn't the record's pushed sha** (a person pushed during CI) ends the record `done` with `pr_sync_skipped head_moved`. It is not counted as a failed sync.
6. Internal names that are not public interfaces:
   - `gitops.PushRejected(GitError)` and the `moved_ok` keyword of `sync_and_push`;
   - `CILane.watch_ci` and `CILane._sync_for`;
   - `pr_sync_run.run_pass`, `resume_record`, `pass_running`, `drop_worktree` and `last_pass`.

## Review Focus

1. **A person pushes to the PR's branch after the record fetched it and before the runner pushes.** git must refuse the push (never forced), and the record ends `done` with `pr_sync_skipped head_moved`, with no stop and no notification. Task 1's `test_push_rejected_when_branch_moved` and Task 6's `test_branch_moves_before_push_ends_head_moved` pin this.
2. **A record pushed a CI fix, then a later pass looks at the same PR.** `last_pushed` must be the fix's sha, so the PR isn't `head_moved` for good. Task 3's `test_last_pushed_reads_record_ci_rounds` and Task 6's `test_fix_push_is_last_pushed_for_next_pass` pin this.
3. **`approve` or `retry` on a `pr_sync` stop, in the foreground or with `--detach` (a spawned `resume`).** It must continue through `pr_sync_run.resume_record` and never reach `pipeline.advance`, which would walk the workflow. Task 4's `test_advance_refuses_a_pr_sync_record` and Task 7's `test_approve_detach_continues_through_pr_sync_run` pin this.
4. **A pass that raises or is interrupted while its record runs.** The record ends `run_failed` or `run_cancelled`, its worktree is removed and the lock is released, so the next pass runs. Task 6's `test_record_exception_ends_failed_and_frees_lock` pins this.
5. **A pack whose own `ci:` block predates the key, or a repository that never turns it on.** `validate` reports 0 warnings, `sync-prs` prints that the feature is off and makes no `gh` call, and the queue starts no pass. Task 2's `test_ci_block_without_keep_mergeable`, Task 6's `test_off_creates_nothing_and_calls_no_gh` and Task 8's `test_queue_starts_no_pass_when_off` pin this.

---

## File Structure

New package files (deep-module design: a small interface over the whole pass):

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/pr_sync.py` (new) | Pure rules: which runs are candidates, the sha the runner pushed last, the verdict for one PR, whether a person declined it, and the failed syncs in a row. No file, no clock, no `gh`. | `SKIP_REASONS`, `Candidate`, `Verdict`, `candidates`, `last_pushed`, `verdict`, `declined`, `failed_in_a_row` | `pr_sync_run.py`, tests |
| `agentflow/pr_sync_run.py` (new) | The pass (lock, reads, verdicts, `last_pass.json`) and the record (create, worktree, `Executor` loop, end, worktree removal), plus continuing a stopped record. | `run_pass`, `resume_record`, `pass_running`, `drop_worktree`, `last_pass`, `LOCK_NAME`, `PASS_FILE` | `flow.py`, `module_queue.py`; function-level imports in `hitl.py` and `run_control.py` |

Changed files:
- `agentflow/gitops.py`: `MergeState.draft` and `.branch`; `pr_merge_state` reads `isDraft,headRefName`; `PushRejected`.
- `agentflow/sync_lane.py`: `sync_and_push(..., moved_ok=False)`.
- `agentflow/ci_lane.py`: `watch_ci`, `_sync_for`, and `_pushed_sha` reads `pr_synced`.
- `agentflow/config.py`: `PR_SYNC_PIPELINE`, `keep_mergeable` in `CI_LISTS`/`CI_OPTIONAL`, the validate checks, and the reserved lane name.
- `agentflow/state.py`: `ENGINE_PIPELINES` and `NEVER_RESUMED`; `engine_refusal` reads `NEVER_RESUMED`.
- `agentflow/pipeline.py`: `advance` refuses `pr_sync`.
- `agentflow/slots.py`, `agentflow/run_control.py`: read `NEVER_RESUMED`; cancel and archive drop the record's worktree.
- `agentflow/views.py`: `lane_phases`, and `_label` for a record.
- `agentflow/autonomy.py`: `runner_settles` returns False for `pr_sync`.
- `agentflow/hitl.py`: `_way_on` lines, and `reject` on a record.
- `agentflow/flow.py`: `sync-prs`, continuation routing, inbox and status lines.
- `agentflow/module_queue.py`: the background pass.
- `agentflow/defaults/config.yaml`, `agentflow/config_edit.py`, `agentflow/tests/bin/gh`.
- Docs: `CLAUDE.md`, `ARCHITECTURES.md`, `docs/agentflow-playbook.md`, `CHANGELOG.md`.

Test files: `test_gitops.py`, `test_config.py`, `test_config_edit.py`, `test_pr_sync.py` (new), `test_slots.py`, `test_hitl.py`, `test_autonomy.py`, `test_ci.py` and `test_auto_merge.py` (unchanged, must pass), and `test_next_queue.py` (where the queue tick is tested; the spec's `test_queue.py` doesn't exist).

---

### Task 1: GitHub's draft and branch fields, and a push git refuses because the branch moved

**Files:**
- Modify: `agentflow/gitops.py` (`MergeState` at 59–67, `pr_merge_state` at 165, `push` at 1453)
- Modify: `agentflow/tests/bin/gh` (the `pr view --json mergeable...` reply at 239–262; the header doc at 42–44)
- Test: `agentflow/tests/test_gitops.py`

**Interfaces:**
- Consumes: none.
- Produces:
  - `MergeState` gains `draft: bool = False` and `branch: str = ""` (defaults, so every existing constructor still works).
  - `pr_merge_state(worktree, url)` asks `--json mergeable,mergeStateStatus,headRefOid,title,number,state,isDraft,headRefName`.
    - It requires `isDraft` to be a bool and `headRefName` to be a str, and raises `GhError` otherwise, as it does for its other fields.
  - `class PushRejected(GitError)`: raised by `push` when git's output says the push was refused because the remote moved (`rejected`, `non-fast-forward` or `fetch first`). Every other failure stays a plain `GitError`.
  - Fake gh: `isDraft` comes from `FAKE_GH_DRAFT` (`"1"` means true, default false). `headRefName` comes from `FAKE_GH_HEAD_REF`, by default the cwd's current branch, or the branch the existing head lookup already uses.

- [x] **Step 1: Write the failing tests**

```python
def test_merge_state_reads_draft_and_branch(gh_env, flow_repo):  # use the file's existing fixtures for a PR worktree
    gh_env.setenv("FAKE_GH_DRAFT", "1")
    gh_env.setenv("FAKE_GH_HEAD_REF", "someone/else")
    state = gitops.pr_merge_state(worktree, URL)
    assert state.draft is True and state.branch == "someone/else"

def test_merge_state_defaults_not_draft_on_own_branch(...):
    state = gitops.pr_merge_state(worktree, URL)
    assert state.draft is False and state.branch == <the worktree's branch>

def test_push_rejected_when_branch_moved(tmp_path):
    # a clone pushes a commit to origin/<b>; the worktree pushes its own sha (not a descendant) to <b>
    with pytest.raises(gitops.PushRejected):
        gitops.push(worktree, "b", sha=local_sha)

def test_push_other_failure_is_plain_git_error(tmp_path):
    # origin removed or a bad remote: GitError, and not PushRejected
    with pytest.raises(gitops.GitError) as err:
        gitops.push(worktree, "b", sha=local_sha)
    assert not isinstance(err.value, gitops.PushRejected)
```

- [x] **Step 2: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitops.py --import-mode=prepend -q`
Expected: FAIL (`MergeState` has no `draft`; there is no `PushRejected`).

- [x] **Step 3: Implement the fields, the read, `PushRejected` and the fake gh fields**

`push` catches the `GitError` from `_git_or_raise` and re-raises it as `PushRejected` when the error text (stderr) matches `rejected|non-fast-forward|fetch first` (case-insensitive). Keep the argv exactly as it is: no `--force`, no `--force-with-lease`.

- [x] **Step 4: Run to verify they pass**

Run the command from Step 2, then `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_auto_merge.py agentflow/tests/test_ci.py --import-mode=prepend -q`
Expected: PASS. The auto-merge and ci tests are unchanged and still pass with the new fake gh fields.

- [x] **Step 5: Lint, then commit**

Run `uvx ruff@0.17.4 check .` (it must print `All checks passed!`), then commit: "Read a PR's draft flag and head branch, and tell a push refused because the branch moved".

**Depends on:** none

---

### Task 2: The `ci.keep_mergeable` key with its four obligations

**Files:**
- Modify: `agentflow/defaults/config.yaml:267-268` (add `keep_mergeable: []` after `merge_method`, with a one-line comment)
- Modify: `agentflow/config.py:77-81` (`CI_OPTIONAL`, `CI_LISTS`), the validate checks beside `auto_merge()` (around 3518)
- Modify: `agentflow/config_edit.py:77` (`"ci.keep_mergeable"` in `_PROTECTED_KEYS`)
- Modify: `docs/agentflow-playbook.md` §14 (one line)
- Test: `agentflow/tests/test_config.py`, `agentflow/tests/test_config_edit.py`

**Interfaces:**
- Consumes: none.
- Produces:
  - `cfg.ci` (the raw block) carries `keep_mergeable`, read everywhere as `cfg.ci.get("keep_mergeable", [])`. Match the attribute the `auto_merge` reads use in `ci_lane.py`.
  - The validate messages, with exact text the implementer may word, each naming `ci.keep_mergeable`:
    - not a list of strings: an **error**;
    - a lane the pack's `lanes` doesn't define: a **warning**;
    - a listed lane whose phases (`config.for_lane(phase.steps, lane)`, walked into groups) have no `type: finish` step with a `sync:` sub-step: a **warning** ("its conflicts could only stop for a person").

- [x] **Step 1: Write the failing tests**

```python
def test_keep_mergeable_defaults_empty(python_pack_cfg):
    assert cfg.ci.get("keep_mergeable") == []

def test_keep_mergeable_not_a_list_is_an_error(...):      # ci: {keep_mergeable: feature}
def test_keep_mergeable_unknown_lane_is_a_warning(...):   # ci: {keep_mergeable: [nosuch]}
def test_keep_mergeable_lane_without_finish_sync_warns(...):  # a lane whose finish step has no sync:
def test_ci_block_without_keep_mergeable(...):            # a pack ci: block with no key -> 0 warnings, reads []

# test_config_edit.py
def test_keep_mergeable_is_protected():
    assert "ci.keep_mergeable" in config_edit._PROTECTED_KEYS
    # and a proposal that changes it is refused, as the ci.auto_merge case does
```

- [x] **Step 2: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py agentflow/tests/test_config_edit.py --import-mode=prepend -q`
Expected: FAIL.

- [x] **Step 3: Implement the default, the known key, the three validate checks and the protected entry**

Use the `auto_merge` validate pattern (3518). `config.py` cannot import `ci_lane`, so write the "finish step with `sync:`" walk as a small private helper in `config.py`.

- [x] **Step 4: Add the playbook §14 line**

"`ci.keep_mergeable` (list of lanes, default `[]`, protected): the lanes whose finished runs' ready PRs `agentflow sync-prs` keeps mergeable (§8)."

- [x] **Step 5: Run the tests and the checks**

- Run the command from Step 2: it passes.
- `bin/agentflow validate` prints `0 warnings`.
- `git diff --exit-code agentflow/tests/fixtures/explain/` shows no diff.
- `uvx ruff@0.17.4 check .` passes.

- [x] **Step 6: Commit** "Add the protected `ci.keep_mergeable` key with its validate checks".

**Depends on:** none

---

### Task 3: The pure rules (`pr_sync.py`)

**Files:**
- Create: `agentflow/pr_sync.py`
- Test: `agentflow/tests/test_pr_sync.py` (unit section)

**Interfaces:**
- Consumes: `gitops.MergeState` with `draft` and `branch` (Task 1); `config.Config`.
- Produces:
  - `SKIP_REASONS` (Global Constraints).
  - `@dataclass(frozen=True) class Candidate: run_id: str; lane: str; branch: str; url: str; opened_at: str`.
  - `@dataclass(frozen=True) class Verdict: action: str; reason: str; detail: str = ""`. `action` is `"sync"` or `"skip"`; a sync's reason is `"conflicts"`.
  - `candidates(cfg: Config, runs: list[tuple[dict, list[dict]]]) -> list[Candidate]`. Each item is a run's `(state, events)`. It keeps a run only when all of these hold:
    - it is not archived (`state["archived"]` is falsy);
    - its `status == "done"`;
    - its pipeline is a lane in `cfg.ci.get("keep_mergeable", [])`;
    - it is not an engine pipeline;
    - its events have a `pr_marked_ready` and no `pr_merged`;
    - it has a last `pr_opened` with a url.
    - The url and `opened_at` come from that last `pr_opened`. Order: `opened_at`, oldest first.
  - `last_pushed(run_events: list[dict], record_events: list[list[dict]]) -> str`. The `sha` of the latest event, by `ts`, among:
    - the run's `pr_updated`, `pr_opened`, `ci_round`, `base_synced` and `auto_merge_synced` events;
    - the records' `pr_synced` and `ci_round` events (decision 1).
    - It returns `""` when there is none.
  - `verdict(state: MergeState, branch: str, pushed: str, declined: bool = False) -> Verdict`, in the table's order:
    1. `MERGED`/`CLOSED`: skip `closed`, with the state as detail.
    2. draft: skip `draft`.
    3. A branch that isn't the run's: skip `branch`, with GitHub's branch as detail.
    4. A head that isn't `pushed`: skip `head_moved`.
    5. `declined`: skip `declined`.
    6. `CONFLICTING` or `DIRTY`: sync `conflicts`.
    7. `UNKNOWN`: skip `unknown`.
    8. Anything else: skip `mergeable`, with the merge state as detail.
    - A `gh` read failure never reaches `verdict`: the caller records `Verdict("skip", "unknown", <error>)`.
  - `declined(record_events: list[list[dict]]) -> bool`: the last record (the list is in creation order) has a `run_cancelled` whose `reason == "rejected"`.
  - `failed_in_a_row(records_events: list[list[dict]]) -> int`: across the records in order, count the `pr_synced` events that no `pr_sync_finished` with `outcome == "ok"` follows. Start counting after the latest `ok` or `hitl_approved` event, whichever comes last.

- [x] **Step 1: Write the failing unit tests** (plain dicts for events, `MergeState(...)` for states)

```python
@pytest.mark.parametrize("state, reason", [
    (ms(state="MERGED"), "closed"), (ms(state="CLOSED"), "closed"), (ms(draft=True), "draft"),
    (ms(branch="other"), "branch"), (ms(head="f" * 40), "head_moved"),
    (ms(mergeable="UNKNOWN"), "unknown"), (ms(merge_state="BEHIND"), "mergeable"),
    (ms(merge_state="CLEAN"), "mergeable"), (ms(merge_state="BLOCKED"), "mergeable"),
])
def test_verdict_skips(state, reason):
    v = pr_sync.verdict(state, "flow/feature/x", PUSHED)
    assert (v.action, v.reason) == ("skip", reason) and reason in pr_sync.SKIP_REASONS

def test_verdict_declined_skips(): ...          # conflicting + declined=True -> skip declined
def test_verdict_conflicting_or_dirty_syncs():  # mergeable CONFLICTING, and merge_state DIRTY -> ("sync", "conflicts")
def test_verdict_order_closed_beats_draft(): ...  # first row wins

def test_candidates_filters_and_orders():
    # done+listed+ready kept; failed, unlisted lane, no pr_marked_ready, pr_merged, archived, retro pipeline dropped;
    # two kept runs come back oldest pr_opened first, with the last pr_opened's url
def test_candidates_off_is_empty():             # keep_mergeable missing -> []

def test_last_pushed_across_run_and_records():  # a record's pr_synced later than the run's ci_round wins
def test_last_pushed_reads_record_ci_rounds():  # a record's ci_round after its pr_synced wins
def test_last_pushed_none_is_empty(): ...

def test_declined_only_after_reject():          # run_cancelled reason rejected -> True; plain run_cancelled -> False;
                                                # an older rejected record followed by a newer one -> False
def test_failed_in_a_row_counts_and_resets():
    # two records each with a pr_synced and no ok -> 2; then an ok -> 0;
    # pr_synced, pr_synced, hitl_approved, pr_synced -> 1
def test_failed_in_a_row_never_counts_auto_merge_synced(): ...
```

- [x] **Step 2: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_pr_sync.py --import-mode=prepend -q`
Expected: FAIL (no module `agentflow.pr_sync`).

- [x] **Step 3: Implement `agentflow/pr_sync.py`**

The interfaces above fix the signatures. Docstrings say what each function decides and why, as in `ci_lane.py`. Import nothing but `dataclasses`, `config` (for `Config` and the pipeline names) and `gitops.MergeState`.

- [x] **Step 4: Run to verify they pass**

Run the command from Step 2, then `uvx ruff@0.17.4 check .`.

- [x] **Step 5: Commit** "Add the pure rules of the pr_sync pass".

**Depends on:** Task 1

---

### Task 4: `pr_sync` as an engine pipeline that can be approved and holds a slot

**Files:**
- Modify: `agentflow/config.py:33-34` (`PR_SYNC_PIPELINE`), and around 2915–2918 (the reserved lane names include `pr_sync`)
- Modify: `agentflow/state.py:33` (`ENGINE_PIPELINES`, `NEVER_RESUMED`), and 1453 (`engine_refusal` reads `NEVER_RESUMED`)
- Modify: `agentflow/pipeline.py:331-333` (`advance` refuses `pr_sync`)
- Modify: `agentflow/slots.py:92` and `agentflow/run_control.py:391` (read `NEVER_RESUMED`)
- Modify: `agentflow/views.py:318` (`lane_phases` returns `["pr_sync"]`)
- Modify: `agentflow/autonomy.py:354` (`runner_settles` returns `False` first for a `pr_sync` record)
- Test: `agentflow/tests/test_slots.py`, `agentflow/tests/test_autonomy.py`, `agentflow/tests/test_pr_sync.py`, `agentflow/tests/test_config.py`

**Interfaces:**
- Consumes: none.
- Produces:
  - `config.PR_SYNC_PIPELINE = "pr_sync"`.
  - `state.ENGINE_PIPELINES = (RETRO_PIPELINE, ASK_PIPELINE, PR_SYNC_PIPELINE)`.
  - `state.NEVER_RESUMED = (RETRO_PIPELINE, ASK_PIPELINE)`.
  - `engine_refusal(run_id, pipeline)` returns text only for `NEVER_RESUMED`.
  - `pipeline.advance` raises `ValueError` for `pr_sync` ("a pr_sync record continues through `agentflow sync-prs`, `approve` or `retry`").
  - `available_actions` offers a `pr_sync` record the lane run's actions (approve, reject, retry, cancel), and still offers retro and ask none.
  - `hitl.constraint_line` keeps skipping all of `ENGINE_PIPELINES` (no change).

- [x] **Step 1: Write the failing tests**

```python
def test_pr_sync_is_an_engine_pipeline(flow_repo, cfg):
    rec = Run.create(cfg, repo, "pr_sync", {"source_run": "r1", "url": URL}, engine_pipeline=True)
    assert rec.state["pipeline"] == "pr_sync"
    assert state.engine_refusal(rec.id, "pr_sync") is None and state.engine_refusal("x", "retro")

def test_advance_refuses_a_pr_sync_record(...):
    with pytest.raises(ValueError, match="pr_sync"):
        pipeline.advance(rec, cfg, RunOptions())

def test_pr_sync_record_leases_a_slot(...):   # test_slots.py, beside 447-452: a live pr_sync record holds a slot; retro still doesn't
def test_available_actions_pr_sync_vs_retro(...)
def test_lane_phases_pr_sync(...):            # views.lane_phases(cfg, "pr_sync") == ["pr_sync"]
def test_runner_never_settles_pr_sync(...):   # test_autonomy.py: runner_settles(cfg, rec, "blocked", key, qs) is False
def test_lane_named_pr_sync_is_an_error(...): # test_config.py, as the retro/ask case
```

- [x] **Step 2: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_pr_sync.py agentflow/tests/test_slots.py agentflow/tests/test_autonomy.py agentflow/tests/test_config.py --import-mode=prepend -q`
Expected: FAIL.

- [x] **Step 3: Implement the constants and the readers listed under Files**

- `advance` checks `pipeline == PR_SYNC_PIPELINE` right after its `engine_refusal` check.
- `runner_settles` reads `run.state.get("pipeline")`.

- [x] **Step 4: Run to verify they pass**

Run the command from Step 2, then `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_retro.py agentflow/tests/test_hitl.py --import-mode=prepend -q`. The retro and ask records are still refused.

- [x] **Step 5: Lint, then commit** "Make pr_sync an engine pipeline that can be approved and holds a slot".

**Depends on:** none

---

### Task 5: Shared CI helpers (`watch_ci`, `_sync_for`, `moved_ok`)

**Files:**
- Modify: `agentflow/ci_lane.py`:
  - `run_ci` at 103–159;
  - `_pushed_sha` at 169–177;
  - `_merge_sync` at 452–472.
- Modify: `agentflow/sync_lane.py:307-328` (`sync_and_push`)
- Test: `agentflow/tests/test_ci.py` and `agentflow/tests/test_auto_merge.py` (**unchanged**, must pass), and a new test in `agentflow/tests/test_auto_merge.py` only for `moved_ok`

**Interfaces:**
- Consumes: `gitops.PushRejected` (Task 1).
- Produces:
  - `SyncLane.sync_and_push(phase, step, key, *, moved_ok: bool = False) -> tuple[str, str]`. With `moved_ok`, a `PushRejected` from the push returns `("moved", "")` with no stop and no event. Without it, and for every other push failure, the behaviour is today's `blocked` stop.
  - `CILane.watch_ci(phase: Phase, step: Step, key: str, url: str, *, each_round: Callable[[], None] | None = None) -> str` is the loop from `run_ci`: `ci_watching`, `_wait`, `fix_rounds` → `_fix`, `_push`, `_rerun`, `_ci_stop`. It returns `"pass"` or `"stopped"`. `each_round` is called at the top of each loop round after the first; `run_ci` passes its `link(self.run)` call there, so its calls are unchanged.
  - `run_ci` keeps its preamble and its after-pass work (`review_dependencies`, `_ready`, auto-merge), and calls `watch_ci`.
  - `CILane._sync_for(event: str, phase: Phase, key: str, reason: str, used: int, *, moved_ok: bool = False) -> str`:
    - It looks up `_ci_finish_step(cfg, phase)`. With none, it raises the same `blocked` stop `_merge_sync` raises today and returns `"stopped"`.
    - Otherwise it calls `sync_and_push(phase, step, key, moved_ok=moved_ok)`.
    - `"moved"` returns `"moved"`; a stop returns `"stopped"`.
    - On success it emits `event(key, sha, round=used + 1, reason)` and returns `"wait"`.
  - `_merge_sync` keeps its `used >= limit` cap and calls `_sync_for("auto_merge_synced", ...)`.
  - `_pushed_sha` also reads `pr_synced`.

- [x] **Step 1: Write the failing test for `moved_ok`**

```python
def test_sync_and_push_moved_ok_returns_moved(...):  # monkeypatch gitops.push (as imported by sync_lane) to raise PushRejected
    assert ex.sync_and_push(phase, step, key, moved_ok=True) == ("moved", "")
    # and without moved_ok the same failure is today's blocked stop (raise_hitl, status blocked)
```

- [x] **Step 2: Run to verify it fails**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_auto_merge.py --import-mode=prepend -q -k moved_ok`
Expected: FAIL (unexpected keyword `moved_ok`).

- [x] **Step 3: Add `moved_ok`, then extract `watch_ci` and `_sync_for`**

This is a pure move: the events, their order, their fields and the stop texts stay byte-for-byte. `_pushed_sha`'s tuple gains `"pr_synced"`.

- [x] **Step 4: Run the shared tests, unchanged**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ci.py agentflow/tests/test_auto_merge.py agentflow/tests/test_sync.py --import-mode=prepend -q` (drop `test_sync.py` if no such file exists; `grep -ln sync_and_push agentflow/tests` names the files that cover it)
Expected: PASS, with `git diff agentflow/tests/test_ci.py` empty and only the new test added to `test_auto_merge.py`.

- [x] **Step 5: Lint, then commit** "Share the CI watch loop and the sync-then-wait step between the ci step and pr_sync".

**Depends on:** Task 1

---

### Task 6: The pass and the record (`pr_sync_run.py`) and `agentflow sync-prs`

**Files:**
- Create: `agentflow/pr_sync_run.py`
- Modify: `agentflow/flow.py`: `cmd_sync_prs`, and the `sync-prs` subparser beside the retro (1470–1476) and ask (1482) parsers
- Test: `agentflow/tests/test_pr_sync.py` (end-to-end section)

**Interfaces:**
- Consumes:
  - from Task 3: `pr_sync.candidates`, `last_pushed`, `verdict`, `declined`, `failed_in_a_row`, `Candidate`, `Verdict`;
  - from Task 4: `PR_SYNC_PIPELINE`;
  - from Task 5: `CILane.watch_ci`, `CILane._sync_for`, `CILane._merge_state`, `CILane._pushed_sha`;
  - from Task 1: `gitops.pr_merge_state` with draft and branch.
  - Existing:
    - `state.list_runs(repo)`, `Run.create(..., engine_pipeline=True)`, `Run.load`, `run.events.read()`, `run.lock()`;
    - `slots.acquire(cfg, run)`, `run_cap.turn(run, cfg)`;
    - `gitops.fetch_remote_branch`, `add_detached_worktree`, `remove_worktree`;
    - `lanes.Executor(cfg, run, agents.make_agents(cfg), ctx, {}, briefs=False)`, with `ctx = conditions.make_ctx(cfg, repo, <source lane>, <source params>, record)`;
    - `config.worktrees_root(cfg, repo)` (`config.py:853`, as `retro.py:1063` uses it);
    - `safeio` for `last_pass.json` and the pass log;
    - `retro._creating` as the lock pattern and `retro`'s run-ending emits (1033/1035) as the end pattern.
- Produces:
  - `LOCK_NAME = "pr_sync.lock"` (under `state.runs_root(repo)`) and `PASS_FILE = Path("pr_sync") / "last_pass.json"` (under `pack.state_dir(repo)`).
  - `run_pass(cfg: Config, repo: Path, *, dry_run: bool = False, as_json: bool = False, out: TextIO = sys.stdout) -> int` (the exit code).
  - `pass_running(repo: Path) -> bool`: a non-blocking try of the lock, released at once.
  - `resume_record(cfg: Config, run: Run, *, out: TextIO = sys.stdout) -> str`: the record's status when it returns.
  - `drop_worktree(cfg: Config, repo: Path, run: Run) -> None`: removes the record's worktree, never raises.
  - `last_pass(repo: Path) -> dict | None`: reads `last_pass.json`, `None` when it is missing or unreadable.
  - `last_pass.json` is `{"at": <iso>, "prs": [{"run": id, "url": str, "verdict": "skip"|"sync", "reason": str, "detail": str, "record": id|null, "status": str|null}]}`.
  - `agentflow sync-prs [--dry-run] [--json]`. Exit 2, with one line on stderr, when `AGENTFLOW_RUN` is set.

**The pass** (`run_pass`, the spec's "One pass"):
1. If `cfg.ci.get("keep_mergeable", [])` is empty: print one line and return 0. Create nothing, call no `gh`.
2. Take the lock non-blocking. If another pass holds it: print that and return 0. `--dry-run` takes no lock and writes nothing.
3. Read the candidates with `pr_sync.candidates` over `list_runs` (state and events).
4. Group each candidate's records: the `pr_sync` runs whose `params.source_run` is the candidate's id, in creation order.
5. For each candidate, in order:
   - If any `pr_sync` record of the repository has status `running`, print it and stop the pass (decision 2).
   - If the candidate's latest record isn't in `TERMINAL`: skip `waiting`, with no `gh` read.
   - Otherwise read GitHub through `_merge_state`'s retry pattern (`sync_lane.MERGEABLE_TRIES`). A `GhError` gives `Verdict("skip", "unknown", <error>)`.
   - Otherwise take `verdict(state, run.state["branch"], last_pushed(...), declined(...))`.
   - A sync creates one record and runs it to its end before the next candidate.
6. Print one line per PR (`<url> <verdict> <reason>`), or JSON with `--json`, and write `last_pass.json` (not with `--dry-run`).

**The record** (the spec's "The `pr_sync` record", with decisions 3 and 5):
- Create the record with params `{"source_run", "url"}`.
- Take its run lock (`run.lock().acquire()`) and `slots.acquire(cfg, record)`, and run the loop inside `run_cap.turn(record, cfg)`. The Executor's own session path applies the usage governor (`GovernorLane`). Check that it does, and wrap it if it doesn't.
- `fetch_remote_branch(repo, branch)`. If `origin/<branch>` isn't `last_pushed`: emit `pr_sync_skipped head_moved` and end `done`.
- Add the worktree at `config.worktrees_root(cfg, repo) / record.id`, then emit `run_updated(branch=<source branch>, worktree=<path>, base_sha=<PR head>)`. No claim, no issue status, no graph pin.
- Find the steps: the phase whose `config.for_lane(phase.steps, lane)` holds a `type: ci` step, that ci step, and `_ci_finish_step(cfg, phase)`. The key is `f"{phase.name}/{ci_step.id}"`.
- The loop:
  1. If `failed_in_a_row` (over all the source run's records' events, this one's included) is at least `sync_rounds`: stop `blocked` with "still conflicts with `origin/<fork_from>` after N syncs".
  2. `_sync_for("pr_synced", phase, key, "conflicts", used=<failed_in_a_row>, moved_ok=True)`. On `"moved"`: emit `pr_sync_skipped head_moved` and end `done`. On `"stopped"`: return.
  3. `watch_ci(phase, ci_step, key, url)`. On `"stopped"`: return.
  4. `_merge_state(url)`. A head that isn't `_pushed_sha()`: emit `pr_sync_skipped head_moved` and end `done`. Still `CONFLICTING`/`DIRTY`: back to step 1. Otherwise emit `pr_sync_finished(outcome="ok", sha)` and end `done` (`run_finished`).
- How it ends:
  - Ending `done`, `failed` or `cancelled` calls `drop_worktree`. A stop keeps the worktree.
  - An exception emits `run_failed(reason=<error>)` and re-raises after cleanup.
  - A `KeyboardInterrupt` or `SIGTERM` (retro's `_signals_interrupt`) emits `run_cancelled`.
  - The run lock and the pass lock are released in `finally`.
- The record calls `notify_run` only through its stops (`raise_hitl` already does); a success calls none.
- `resume_record` (decision 3): wait for the pass lock (blocking), take the run lock and the slot, then:
  - Re-read GitHub. A head that isn't `last_pushed`: emit `pr_sync_skipped head_moved` and end `done`.
  - Conflicting, or `MERGE_HEAD` in the worktree: enter the loop at step 1.
  - Otherwise enter it at step 3.

- [ ] **Step 1: Write the failing end-to-end tests**

Build them on the `python` fixture pack, with `ci.keep_mergeable: [feature]` set in the test's copy. Make a finished run with the existing helpers (`test_auto_merge.py`'s `merging`, `land_after_ready`, `play_states`, and `test_ci.py`'s `to_ship` and `go`). Script the PR state through the fake gh env, or `play_states` on `ci_lane.pr_merge_state`.

```python
def test_off_creates_nothing_and_calls_no_gh(...):          # keep_mergeable [] -> exit 0, no record, gh.calls() == []
def test_conflicting_pr_is_synced_and_ends_done(...):
    # source run events.jsonl bytes before == after; one pr_sync record, status done; pr_synced then pr_sync_finished ok;
    # the push argv is `<sha>:refs/heads/<branch>` with no --force; the record's worktree path no longer exists
@pytest.mark.parametrize("case, reason", [("BEHIND", "mergeable"), ("CLEAN", "mergeable"), ("MERGED", "closed"),
    ("CLOSED", "closed"), ("draft", "draft"), ("other_branch", "branch")])
def test_skips_create_no_record(case, reason, ...):          # no record, no push; the line printed; last_pass.json has reason
def test_unlisted_lane_is_not_a_candidate(...)
def test_head_not_last_pushed_is_head_moved(...)             # FAKE_GH_HEAD set to another sha
def test_branch_moves_before_push_ends_head_moved(...):
    # wrap the Executor's probe_before_push to land a commit on origin/<branch> (conftest.land_on_origin) first:
    # the real push is refused -> pr_sync_skipped head_moved, record done, no stop, notified == []
def test_security_path_conflict_stops_for_a_person(...)      # no push; the record waits in the inbox
def test_conflict_without_markers_stops_for_a_person(...)
def test_ci_fails_then_fix_then_ci_failed(...)               # fix commit pushed by the runner; after fix_rounds: ci_failed
def test_fix_push_is_last_pushed_for_next_pass(...)          # after a record's ci_round push, the next pass doesn't say head_moved
def test_still_conflicting_after_sync_rounds_is_blocked(...)  # across two passes; an ok sync between resets the count
def test_auto_merge_base_moving_run_is_a_candidate(...)       # auto_merge_synced and pr_synced counted apart
def test_second_pass_while_locked_creates_nothing(...)        # hold the lock with fcntl in the test
def test_sync_prs_inside_a_run_is_refused(...)                # AGENTFLOW_RUN set -> exit 2
def test_success_is_quiet_and_a_stop_notifies(notified, ...)
def test_record_exception_ends_failed_and_frees_lock(...):
    # monkeypatch CILane.watch_ci to raise RuntimeError -> run_failed, worktree removed, pass_running(repo) is False
def test_dry_run_creates_nothing(...)                         # verdicts printed; no record, no worktree, no last_pass.json
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_pr_sync.py --import-mode=prepend -q`
Expected: FAIL (no module `agentflow.pr_sync_run`).

- [ ] **Step 3: Implement `pr_sync_run.py` and `cmd_sync_prs`**

Follow the steps above. Security checks:
- `url` and the branch come only from the source run's own events and state.
- A url that doesn't start with `https://` is a skip `unknown`, never passed to `gh`.
- GitHub's `headRefName` is compared only, never used as a ref.
- Every `gh`/`git` call is an argv list through `gitops`.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_pr_sync.py agentflow/tests/test_auto_merge.py agentflow/tests/test_ci.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Lint and check the golden files, then commit**

Run `uvx ruff@0.17.4 check .` and `git diff --exit-code agentflow/tests/fixtures/explain/`, then commit: "Add the sync-prs pass and the pr_sync record".

**Depends on:** Task 1, Task 3, Task 4, Task 5

---

### Task 7: `approve`, `retry` and `reject` on a `pr_sync` stop, and the inbox and status lines

**Files:**
- Modify: `agentflow/hitl.py`:
  - `_way_on` at 818: a `pr_sync` branch with the approve, retry and reject lines;
  - `reject` at 1231: a `pr_sync` branch before `open_refine`.
- Modify: `agentflow/run_control.py`: `cancel` (290) and `archive` drop a `pr_sync` record's worktree (`pr_sync_run.drop_worktree`, imported inside the function).
- Modify: `agentflow/flow.py`:
  - `_continue` (603) and `cmd_resume` route a `pr_sync` record to `pr_sync_run.resume_record`;
  - `cmd_inbox` (353/374): a `pr_sync` line naming `source_run` and `url`;
  - `cmd_status`: the last pass's verdict lines from `pr_sync_run.last_pass(repo)`.
- Modify: `agentflow/views.py:172` (`_label`): for a `pr_sync` record it returns `f"{source_run} · {url}"`, so the `agents` table, `status` and the dashboard's cards and inbox (all read `_label` as `module`) name the source run and the PR. Lane runs never have these params, so their labels are unchanged.
- Test: `agentflow/tests/test_pr_sync.py`, `agentflow/tests/test_hitl.py`

**Interfaces:**
- Consumes: from Task 6, `pr_sync_run.resume_record`, `drop_worktree` and `last_pass`; from Task 4, `NEVER_RESUMED`.
- Produces:
  - `hitl.reject` on a `pr_sync` record emits `run_cancelled(by=<who>, reason="rejected", note=<note>)` and calls `drop_worktree`. There is no `phase_rejected` and no refine round.
  - `hitl.approve` keeps its existing event (`hitl_approved`, which resets `failed_in_a_row`). The continuation in `flow._continue`, foreground or `--detach` through the spawned `resume`, calls `resume_record`.
  - `retry` continues with no `hitl_approved`, so the rounds stay the same.
  - The dashboard's approve, reject and retry go through the same `hitl` and `run_control` functions: check that its continuation also routes `pr_sync` (`run_control.spawn_resume` runs `flow.py resume`, which `cmd_resume` routes).

- [ ] **Step 1: Write the failing tests**

```python
def test_approve_earns_fresh_rounds_and_continues(...):   # a blocked record after sync_rounds; approve -> syncs again, ends done
def test_approve_detach_continues_through_pr_sync_run(monkeypatch, ...):
    # record a call in pr_sync_run.resume_record; make pipeline.advance raise if called; `resume <id>` (what --detach spawns)
    # reaches resume_record and never advance
def test_retry_keeps_the_rounds(...)                      # failed_in_a_row unchanged after retry
def test_reject_ends_cancelled_and_next_pass_declines(...):
    # run_cancelled reason rejected; worktree gone; next pass: skip declined (no record, no push, in last_pass.json);
    # after a person's push (land_on_origin): head_moved
def test_retro_and_ask_records_still_refused(...)         # approve/retry on retro/ask still refused (test_hitl.py)
def test_inbox_names_source_run_and_url(capsys, ...)
def test_agents_and_dashboard_label_name_source_run_and_url(...)  # views._label(record.state, record.id) == f"{src} · {url}"
def test_status_shows_last_pass(capsys, ...)
def test_cancel_drops_the_record_worktree(...)
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_pr_sync.py agentflow/tests/test_hitl.py --import-mode=prepend -q`
Expected: FAIL.

- [ ] **Step 3: Implement the branches listed under Files**

`hitl.py` and `run_control.py` import `pr_sync_run` only inside the function, because `pr_sync_run` imports `lanes`.

- [ ] **Step 4: Run to verify they pass**

Run the command from Step 2, then `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_retro.py --import-mode=prepend -q`.

- [ ] **Step 5: Lint, then commit** "Let a person approve, retry or reject a pr_sync stop".

**Depends on:** Task 4, Task 6

---

### Task 8: The queue starts a pass in the background

**Files:**
- Modify: `agentflow/module_queue.py` (the tick at 1118–1158, after `_retro_if_due`)
- Test: `agentflow/tests/test_next_queue.py` (beside the retro queue tests at 1539–1635, with the `qrepo` fixture)

**Interfaces:**
- Consumes: `pr_sync_run.pass_running(repo)` (Task 6).
- Produces: `module_queue.spawn_pr_sync(repo: Path) -> None`.
  - It starts `[sys.executable, FLOW, "sync-prs"]` with `start_new_session=True` and stdin closed, logging to `runs/pr_sync.log` through `safeio.open_append`, as `spawn_run` does.
  - The tick calls it when `cfg.ci.get("keep_mergeable", [])` isn't empty and `not pass_running(repo)`, and logs one line.
  - Any exception from the spawn is logged and the tick goes on.

- [ ] **Step 1: Write the failing tests**

```python
def test_queue_starts_no_pass_when_off(qrepo, monkeypatch):     # spawn_pr_sync never called
def test_queue_starts_a_pass_in_the_background(qrepo, monkeypatch):
    # keep_mergeable [feature]: spawn_pr_sync called once per tick, and the tick returns without waiting
def test_queue_skips_the_pass_while_one_holds_the_lock(qrepo, monkeypatch)
def test_a_failed_pass_start_never_stops_the_queue(qrepo, monkeypatch)  # spawn raises OSError -> modules still start
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_next_queue.py --import-mode=prepend -q -k pass`
Expected: FAIL.

- [ ] **Step 3: Implement `spawn_pr_sync` and the tick call**

- [ ] **Step 4: Run to verify they pass**

Run the command from Step 2, without `-k`.

- [ ] **Step 5: Lint, then commit** "Start a sync-prs pass in the background from the queue".

**Depends on:** Task 6

---

### Task 9: Docs, the changelog and the version bump

**Files:**
- Modify: `CLAUDE.md`:
  - the permission paragraph: `agentflow sync-prs` joins `run | resume | queue`;
  - the `ci_lane.py` paragraph: `watch_ci`/`_sync_for`, and a `pr_sync.py` + `pr_sync_run.py` line;
  - the command list: `bin/agentflow sync-prs [--dry-run] [--json]`.
- Modify: `ARCHITECTURES.md` §5 (two module rows) and §6 (the record's lifecycle, with no new diagram unless §6 has one per pipeline)
- Modify: `docs/agentflow-playbook.md`:
  - §8: a "Keeping ready PRs mergeable" subsection beside "Auto-merge", covering the pass table, the record, rounds, and approve/retry/reject;
  - §9: the queue's background pass;
  - §10: the cheat sheet line.
- Modify: `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py:27`
- Test: `agentflow/tests/test_portability.py`, `agentflow/tests/test_packaging.py`

**Interfaces:**
- Consumes: the names from Tasks 2–8.
- Produces: none.

- [ ] **Step 1: Write the doc sections**

Read each target section by heading (`grep -n '^## '`) before editing it.

- [ ] **Step 2: Changelog and version**

- Add under `## [Unreleased]` → `Added`: "`ci.keep_mergeable` and `agentflow sync-prs`: keep a finished run's ready PR mergeable by syncing its conflicts in a `pr_sync` record that can be resumed."
- Bump to `3.35` in both `pyproject.toml` and `ENGINE_VERSION`, or past `main`'s version if it moved.
- Rename `[Unreleased]` to `## [3.35] - <today>` and open an empty `## [Unreleased]`.

- [ ] **Step 3: Run the checks**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_packaging.py --import-mode=prepend -q`, then `uvx ruff@0.17.4 check .`, `bin/agentflow validate` (`0 warnings`) and `git diff --exit-code agentflow/tests/fixtures/explain/`.
Expected: all pass.

- [ ] **Step 4: Commit** "Document sync-prs and the pr_sync record, and release 3.35".

**Depends on:** Task 2, Task 6, Task 7, Task 8
