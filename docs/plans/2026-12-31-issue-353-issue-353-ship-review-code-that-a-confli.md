# Late review in `ship`: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When an agent session changes code in `ship` (a conflict resolution, a gate fix, a CI fix), one fresh read-only session reviews that change before the runner pushes it, and the audit knows what was reviewed.

**Architecture:** What is owed is read from the run's events by pure rules (`late_review.py`) and from git (`late_change.py`). One `Executor` mixin (`late_review_lane.py`) runs the review, the fix rounds and the stop. `finish`, `sync_and_push` and the CI fix push call it and push only after `"done"`. The conformance audit reads the same events.

**Tech Stack:** Python 3.12 stdlib, PyYAML 6, git, pytest.

**Spec:** `docs/specs/agentflow-issue-353.md`. Read Contracts C1 to C7 before any task, then the Design sections each task names.

## Global Constraints

- The runner decides from events and git, never a model. "Can't tell" means "review it".
- `late_review` never pushes. Nothing is pushed while a late review is owed or stopped.
- No config key, command or route is added. The only new contracts are the spec's C1 to C7. Other helpers named here are internal to the engine.
- `verified`, `proven` and all `expect:`, `proof:` and `gates:` evidence keep today's rules.
- Line limits (`wc -l`): `feature_lane.py` ≤ 1934, `state.py` ≤ 1558, `hitl.py` ≤ 1361, `views.py` ≤ 1361, `config.py` ≤ 1877, `tests/test_conformance.py` ≤ 1477. These stay ≤ 1000: `ci_lane.py` (942 now), `tests/test_ci.py` (889), `tests/test_pr_sync.py` (999), `tests/test_auto_merge.py` (992), `tests/test_invariants.py` (1000). That is why some tests the spec places in those files go in new files here.
- Engine dependencies stay stdlib and `pyyaml>=6`. No project name goes in an engine file.
- Never edit `.agentflow/**`, `agentflow/tests/fixtures/explain/**`, `agentflow/tests/fixtures/invariants/**`, `CHANGELOG.md` or the version. Add no `# noqa`, `# type: ignore` or `# pragma: no cover`.
- Ask first (stop with `needs_human`): a new config key, a change to what `verified` or `proven` accept, another default for `policy.enforce`.
- Every engine module must be reachable from `flow.py` (`test_invariants.py`), so each new module arrives with its first importer.
- Tests call no real model or host: `fake_agent.py` and `tests/bin/gh` stand in.
- In an agentflow run the runner commits each task: leave the changes in the work tree. The message at the end of each task is for an interactive session.
- After a task's last edit, run its test command again, then the `portability` gate, then `uvx ruff@0.17.4 check .` (expected: `All checks passed!`).
- `overlays.py`, `conformance.py`, `auto_merge.py` and the new modules decide what counts as reviewed. Build and review Tasks 2 to 8 with the `security-and-hardening` skill.

`PYTEST` below stands for `uv run --no-project --with pyyaml --with pytest pytest --import-mode=prepend -q`, followed by the files. The `portability` gate is `PYTEST agentflow/tests/test_portability.py agentflow/tests/test_invariants.py`.

## Review Focus

- A file name from the target branch with a newline, a backtick or a leading `-`: it stays one quoted entry in the reviewer's prompt and can't add a line or a git option (Task 5).
- A conflict resolved by deleting or renaming a file: the path still counts as changed and is still reviewed (Task 4).
- A run that was in `ship` when the engine was updated: old events load, a pushed merge still counts as pushed, and an old conflicted merge is reviewed, not skipped (Tasks 1 and 4).
- A fixer that disagrees with a finding and changes nothing: it still uses up a round, so the loop ends (Task 5).
- The push fails after a finished review (network error, or the remote branch moved): the resume pushes the same commit and starts no second review (Task 6).

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/pushes.py` (new) | Which events prove a push | `pushed_sha(event) -> str \| None` | `ci_lane`, `ci_early`, `reverts_run`, `pr_sync`, `late_review_lane` |
| `agentflow/late_review.py` (new) | Pure rules: what is owed, pass numbers and rounds, leftovers, coverage. Reads no file, clock or git | C3, plus `LateCommit`, `Leftover` and the internal `session_since_commit` | `conformance`, `sync_lane`, `late_review_lane`, `ci_lane` |
| `agentflow/late_change.py` (new) | Git reads: one commit's late paths, and whether `--remerge-diff` worked | `read(worktree, sha, *, merge, conflicts, skip) -> Change` | `sync_lane`, `late_review_lane` |
| `agentflow/late_review_lane.py` (new) | The actor: review, fix, review again, settle or stop, resume | C4: `late_review`, `unpushed_late_change` | `lanes` (mixin), `hitl` (way-on text, imported in the function) |
| `agentflow/final_check_lane.py` (new) | `final_check`, `_final_fix`, `_final_fix_open` and their two constants, moved unchanged out of `feature_lane.py` to pay for its added lines | unchanged method names | `lanes` (mixin) |
| `agentflow/prompts/late_review.md` (new) | The reviewer's prompt (C7) | placeholders `{late_change}`, `{earlier_findings}` | read by `prompt_build` |
| `agentflow/tests/late_review_kit.py` (new) | Shared test helpers | see Task 5 | the late review tests |

The seam is between `late_review_lane.py` and its three callers. They know only `"done"` or `"stopped"`; passes, rounds, fallbacks and leftovers stay behind it.

---

### Task 1: One reader of pushes, and the `sync_pushed` event

**Depends on:** none
**Parallel group:** A

Spec: C2, C6.

**Files:**
- Create: `agentflow/pushes.py`, `agentflow/tests/test_pushes.py`
- Modify: `agentflow/ci_lane.py:220-233` (`_pushed_sha`), `agentflow/ci_early.py:18,50`, `agentflow/reverts_run.py:27,99`, `agentflow/pr_sync.py:25,76`, `agentflow/sync_lane.py:435-468` (`sync_and_push`), `agentflow/state.py` (required-field table, on existing lines), `agentflow/activity.py` (`_BY_KIND`)
- Test: also `test_ci_early.py`, `test_reverts_run.py`, `test_pr_sync.py`, `test_ci.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `pushes.pushed_sha(event: dict) -> str | None`. Event `sync_pushed` (`key`, `sha`), emitted by `sync_and_push` right after `push` returned. Required fields: `"sync_pushed": ("key", "sha")` and `"late_reviewed": ("key", "step", "commits", "head", "outcome")`.

**Failure modes, each with a test:** an event with a missing, empty or non-string `sha`; an event from an older log; a push that failed and must not be recorded as one.

- [x] **Step 1: Write the failing tests in `test_pushes.py`**

```python
PROOF = ("pr_updated", "pr_opened", "ci_round", "auto_merge_synced", "pr_synced", "head_adopted", "sync_pushed")

@pytest.mark.parametrize("kind", PROOF)
def test_these_events_prove_a_push(kind):
    assert pushed_sha({"type": kind, "sha": "a" * 40}) == "a" * 40

def test_a_merge_commit_is_no_proof_once_it_says_who_edited_it():
    merge = {"type": "base_synced", "sha": "b" * 40}
    assert pushed_sha(merge) == "b" * 40  # a log from before `agent_edited`
    assert pushed_sha({**merge, "agent_edited": False}) is None
    assert pushed_sha({**merge, "agent_edited": True}) is None

@pytest.mark.parametrize("sha", [None, "", 7, ["a"]])
def test_an_event_with_no_usable_sha_proves_nothing(sha):
    assert pushed_sha({"type": "pr_updated", "sha": sha}) is None

def test_a_commit_or_an_unknown_event_proves_nothing():
    assert pushed_sha({"type": "step_committed", "sha": "a" * 40}) is None
    assert pushed_sha({}) is None
```

Add two flow tests, with the `gh`, `conflict` and `resolving` helpers of `test_sync.py`:
`test_sync_and_push_records_the_push` (GitHub answers `CONFLICTING` once, then `MERGEABLE`; exactly one `sync_pushed` with `key == "ship/finish"`, whose `sha` is origin's branch head) and `test_a_failed_push_records_no_sync_pushed` (monkeypatch `sync_lane.push` to raise `GitError`; the run waits as `blocked` and has no `sync_pushed`).

- [x] **Step 2: Run them.** `PYTEST agentflow/tests/test_pushes.py`. Expected: FAIL, no module `agentflow.pushes`.
- [x] **Step 3: Implement `pushed_sha`** and use it in the four readers. Each reader keeps leaving out what it leaves out today: `ci_early.open_round` still ignores `ci_round`; `pr_sync._RUN_PUSHES` still ignores `pr_synced`; `pr_sync._RECORD_PUSHES` counts `pr_synced`, `ci_round` and now `sync_pushed`; `reverts_run` keeps its 40-hex check. Write each exclusion at its call site with a short comment.
- [x] **Step 4: Emit `sync_pushed`** in `sync_and_push`, add the two table rows on existing lines of `state.py`, and list both events in `activity.py` (`sync_pushed` under `commits`, `late_reviewed` under `gates`).
- [x] **Step 5: Run** `PYTEST agentflow/tests/test_pushes.py agentflow/tests/test_ci_early.py agentflow/tests/test_reverts_run.py agentflow/tests/test_pr_sync.py agentflow/tests/test_ci.py agentflow/tests/test_sync.py`. Expected: PASS.
- [x] **Step 6: Commit.** `Read pushes from one place and record a sync's push`

### Task 2: The audit's rule for a late change

**Depends on:** none
**Parallel group:** A

Spec: C3 (`uncovered`), Design §6 rules 1 to 7, §7.

**Files:**
- Create: `agentflow/late_review.py`, `agentflow/tests/test_late_review.py`, `agentflow/tests/test_late_review_audit.py`
- Modify: `agentflow/conformance.py` (`_step`, `_item`, `evaluate`), `agentflow/auto_merge.py:109-116`, `agentflow/tests/test_conformance.py:1257-1277` (one changed expectation, no added line)
- Test: also `test_auto_merge.py`

**Interfaces:**
- Consumes: the `late_reviewed` fields of C2.
- Produces: `uncovered(events: list[dict], *, security: bool) -> list[dict]`: the event of each agent change in `ship` that no `late_reviewed` with outcome `clean` or `approved` names. With `security`, one counts only if its `security` is false or its `overlay` is true.
- An agent change in `ship` is: a `base_synced` whose `agent_edited` is true, or is missing while `conflicts` is not empty; a `step_committed` whose key ends in `/final_fix` or `/late_fix-<n>`, or equals the `session` of a `ci_handed` event.

**Failure modes, each with a test:** a `late_reviewed` with a missing or unknown `outcome`, `commits` that is not a list, or a `security` that is missing covers nothing. A review that found problems (`filed`, `carried`) is never recorded as a pass.

- [x] **Step 1: Write the failing tests for `uncovered` in `test_late_review.py`**

```python
A, B = "a" * 40, "b" * 40

def ev(seq, type_, **fields):
    return {"seq": seq, "type": type_, **fields}

def fix(seq=5, sha=A):  # a CI fix commit and the event that names its session
    return [ev(seq - 1, "ci_handed", key="ship/ci", session="ship/ci/fix-1", names=["t"]),
            ev(seq, "step_committed", key="ship/ci/fix-1", sha=sha)]

def passed(seq=9, *shas, **over):
    return ev(seq, "late_reviewed", **{"key": "ship/ci/ci_late_review-1", "step": "ship/ci", "commits": list(shas),
              "head": A, "paths": ["x"], "security": False, "overlay": False, "outcome": "clean", "rounds": 0,
              "fallback": "", **over})

@pytest.mark.parametrize("outcome, open_", [("clean", 0), ("approved", 0), ("filed", 1), ("carried", 1), ("?", 1), (None, 1)])
def test_only_a_clean_or_approved_review_covers_a_change(outcome, open_):
    assert len(uncovered([*fix(), passed(9, A, outcome=outcome)], security=False)) == open_

@pytest.mark.parametrize("security, overlay, open_", [(False, False, 0), (True, True, 0), (True, False, 1), (None, False, 1)])
def test_a_security_reading_needs_the_overlay(security, overlay, open_):
    review = passed(9, A, security=security, overlay=overlay)
    assert len(uncovered([*fix(), review], security=True)) == open_
    assert uncovered([*fix(), review], security=False) == []

def test_a_review_covers_only_the_commits_it_names():
    assert [e["sha"] for e in uncovered([*fix(), passed(9, B)], security=False)] == [A]

@pytest.mark.parametrize("commits", [None, "a" * 40, 3, [None]])
def test_unreadable_commits_cover_nothing(commits):
    assert uncovered([*fix(), {**passed(9), "commits": commits}], security=False)
```

Also parametrize what counts as a change: merges with `agent_edited` true, false, missing with conflicts and missing without conflicts give 1, 0, 1, 0; `ship/finish/final_fix` and `ship/ci/late_fix-2` give 1; `build/build/task-1`, `backlog_updated` and `commits_accepted` give 0.

- [x] **Step 2: Write the failing audit tests in `test_late_review_audit.py`** through `conformance.evaluate`, with the `cfg` fixture and the helpers `ev`, `ob`, `finished`, `gates` and `only` of `test_conformance.py`. `branch_review` finishes at seq 10, the change comes at 20, a `late_reviewed` at 30:

| Test | Log | Expected for `ob("reviewed", "step:branch_review")` |
|---|---|---|
| `test_a_reviewed_conflict_keeps_the_branch_review` | merge, `clean` | `satisfied` |
| `test_a_ci_fix_with_no_late_review_is_missing` | fix whose verify gates passed | `missing`, note has `before the last code change at 20` |
| `test_an_edited_clean_merge_is_a_change` | `conflicts=[]`, `agent_edited=True`, no review | `missing` |
| `test_filed_and_carried_are_missing` | both outcomes | `missing` |
| `test_an_approved_review_is_a_human_override` | `approved` | `satisfied`, note `human override`, evidence includes 30 |
| `test_it_never_creates_evidence` | no `branch_review` finish | `missing`, note `never finished` |
| `test_a_persons_conflict_still_makes_it_stale` | `agent_edited=False`, conflicts | `missing` |
| `test_accepted_commits_still_make_it_stale` | `commits_accepted`, and a `clean` that names its sha | `missing` |
| `test_the_security_obligation_needs_the_overlay` | `security=True`, `overlay` false then true, obligation `when="security_path_resolved_by_agent"`; the same with `when="security_path"`, and with `step:security_review` and no `when` | `missing`, then `satisfied` |
| `test_verified_and_proven_keep_their_rule` | merge with conflicts, `clean`; `ob("verified", "step:verify")` and `ob("proven", "proof:verify")` | both `missing` |

- [x] **Step 3: Write the auto-merge test** in `test_late_review_audit.py`: `eligibility` on a log that passes every door returns `""`. With a `late_reviewed` of outcome `approved` it returns `"human_override"`; with `clean`, still `""`. Take the arguments from `test_eligibility_order`.
- [x] **Step 4: Run** `PYTEST agentflow/tests/test_late_review.py agentflow/tests/test_late_review_audit.py`. Expected: FAIL, no module `agentflow.late_review`.
- [x] **Step 5: Implement.** In `conformance.py`, `_step` and `_item` get a keyword `strict: bool = False`. `evaluate` sets it when the obligation's `when` is `security_path` or `security_path_resolved_by_agent`, or the item is `step:security_review`. For `step:<id>` where the pack's step has `role: review` (`policy.phase_where`), the changes are today's `_staling` list, without the changes whose sha is in any `late_reviewed.commits` (a `commits_accepted` always stays), plus `uncovered(events, security=strict)`. A satisfied item that depends on an `approved` review adds its seq and the `HUMAN_OVERRIDE` note. `done:` evidence doesn't change.
- [x] **Step 6: Change one old expectation.** `test_a_final_fix_with_a_reused_gate_keeps_the_earlier_evidence_in_block_mode` pins the rule that spec table row 4 ends. Its pack has no `review:` entry, so now `verified` is satisfied, `reviewed` is `missing`, and block mode stops with `conformance_failed` and no push. Rename it to `..._keeps_verified_and_needs_a_late_review`. If another existing test fails, change it only when it pins row 4; otherwise fix the code.
- [x] **Step 7: Run** `PYTEST agentflow/tests/test_late_review.py agentflow/tests/test_late_review_audit.py agentflow/tests/test_conformance.py agentflow/tests/test_auto_merge.py`. Expected: PASS.
- [x] **Step 8: Commit.** `Make the audit ask for a review of what an agent changed in ship`

### Task 3: A session can be told that it is a security review

**Depends on:** none
**Parallel group:** A

Spec: Design §3, "Security".

**Files:**
- Create: `agentflow/tests/test_overlay_session.py`
- Modify: `agentflow/overlays.py:51-69`, `agentflow/lanes.py:191,340`, `agentflow/prompt_build.py:307`, `agentflow/prompt_lane.py:104`

**Interfaces:**
- Consumes: nothing.
- Produces: `skill_lines(cfg, ctx, role, body, *, security: bool = False) -> str` and `agent_profile(cfg, step, *, security: bool = False) -> str | None`. `overlays.SECURITY_EXTRA = "security_session"`: a step whose `extra` holds this key with a non-empty value is a security review; the four call sites pass it on. `overlays.complete(cfg) -> bool`: `overlays.security` names both a review skill (`add_skills.review`) and a `review_agent`.

**Failure modes, each with a test:** a pack with no overlay, or with only half of it: `complete` is false, so the session is never recorded as having had the overlay.

- [x] **Step 1: Write the failing tests** on the `python` fixture pack, in a run whose paths are not security paths

```python
def test_only_a_security_session_gets_the_agent(cfg):
    review = replace(step_of(cfg, "branch_review"), id="late_review")
    assert overlays.agent_profile(cfg, review) is None
    assert overlays.agent_profile(cfg, review, security=True) == "security-auditor"

def test_only_a_security_session_gets_the_skill_line(cfg, ctx):
    assert overlays.skill_lines(cfg, ctx, "review", "") == ""
    assert overlays.skill_lines(cfg, ctx, "review", "", security=True) == "Also use the `security-and-hardening` skill."
```

`step_of` is a small helper in this file. Take the expected agent name from the fixture pack's `overlays.security.review_agent`. Also write: `test_complete_needs_both_halves` (all four combinations), and `test_the_session_carries_both` (run `run_agent_step` with `extra={overlays.SECURITY_EXTRA: "1"}`: the recorded `argv` holds `--agent` and its name, and the prompt holds the skill line; without the extra, neither).

- [x] **Step 2: Run** `PYTEST agentflow/tests/test_overlay_session.py`. Expected: FAIL, unexpected keyword `security`.
- [x] **Step 3: Implement the interfaces above.** The step id `security_review` keeps its agent with no extra.
- [x] **Step 4: Run** `PYTEST agentflow/tests/test_overlay_session.py agentflow/tests/test_bug_eval_security.py agentflow/tests/test_agents.py`. Expected: PASS.
- [x] **Step 5: Commit.** `Let one session run as a security review`

### Task 4: What a late commit is, and `agent_edited`

**Depends on:** Task 1, Task 2

Spec: C2, C3, C5, Design §1 and §3.

**Files:**
- Create: `agentflow/late_change.py`, `agentflow/tests/test_late_change.py`
- Modify: `agentflow/late_review.py`, `agentflow/sync_lane.py:140-157` (`run_sync`), `agentflow/tests/test_late_review.py`, `agentflow/tests/test_sync.py`

**Interfaces:**
- Consumes: `late_review.py` from Task 2, `commit_checks.RUNNER_COMMITS`.
- Produces:
  - `LateCommit` (frozen dataclass): `sha: str`, `merge: bool`, `conflicts: tuple[str, ...]`, `seq: int`.
  - `late_commits(events, step_key) -> list[LateCommit]`: the spec's rule, oldest first. It reads events whose key is `step_key` or is below `step_key + "/"`.
  - `session_since_commit(events, step_key) -> bool`: an `agent_started` with `step` below the key, not `read_only`, not a sizer and not `role: review`, came after the last event in `RUNNER_COMMITS`.
  - `late_change.Change` (frozen): `paths: tuple[str, ...] | None` (`None`: unreadable), `fallback: str`.
  - `late_change.read(worktree: Path, sha: str, *, merge: bool, conflicts: Collection[str] = (), skip: Collection[str] = ()) -> Change`. It never raises for a git failure. A `sha` that is not 40 to 64 lowercase hex characters gives `paths=None` and git isn't called.
  - `base_synced.agent_edited: bool` in every new log.

**Failure modes, each with a test:** git fails or refuses the option; a sha that looks like an option; paths with newlines, quotes and non-ASCII letters; malformed events.

- [x] **Step 1: Write the failing rule tests in `test_late_review.py`** for `late_commits(events, "ship/finish")`:

| Log | Shas |
|---|---|
| merge, `agent_edited` true / false | 1 / 0 |
| old merge without the field, with conflicts / without | 1 / 0 |
| `final_fix`, then `late_fix-1`, no review | both, in that order |
| the same, with a `late_reviewed` naming the first | the second |
| `step_committed` under `ship/finish2/x`, `ship/ci/fix-1`, `build/own` | 0 |
| `backlog_updated` | 0 |
| editing session, then `commits_accepted` with two `commits` | both, `merge=False` |
| editing session, `step_committed`, then `commits_accepted` | only the step's commit |
| a read-only, a review or a sizer session, then `commits_accepted` | 0 |

- [x] **Step 2: Write the failing git tests in `test_late_change.py`** on throwaway repositories (`run_git` from `conftest.py`)

```python
def test_a_merge_shows_only_what_differs_from_gits_own(repo):   # both sides edit a.txt; b.txt changes on the target only
    sha = merge_resolving(repo, "a.txt", "both\n")
    assert read(repo, sha, merge=True, conflicts=["a.txt"]) == Change(("a.txt",), "")

def test_a_merge_nobody_edited_shows_nothing(repo):
    assert read(repo, clean_merge(repo), merge=True) == Change((), "")

@pytest.mark.parametrize("sha", ["--output=x", "HEAD", "", "A" * 40])
def test_a_sha_that_is_not_one_never_reaches_git(repo, sha, no_git):
    assert read(repo, sha, merge=False).paths is None
```

Also: `test_a_plain_commit`; `test_a_resolution_that_deletes_or_renames_a_file_is_listed`; `test_odd_names_stay_whole` (`"new\nline.txt"`, `"tệp.txt"`, `"-n.txt"`); `test_skip_leaves_the_backlog_file_out`; `test_a_git_without_remerge_diff_falls_back` (make the module's git call raise `GitError` for `--remerge-diff`: `paths` contains the conflicted files, and `fallback` holds git's message on one line, at most 300 characters); `test_an_unreadable_commit_is_none_not_empty` (a sha the repository doesn't have).

- [x] **Step 3: Write the failing sync tests in `test_sync.py`**: `agent_edited` on `base_synced` is `True` after a session resolved a conflict; `True` when a session fixed a gate on a merge with no conflicts; `False` for a clean merge; `False` when a person finished the merge and no session ran; `True` when a session ran, stopped, and a person finished the merge; `True` when a session ran and `late_change.read` gives `None`; `False` when only the runner-settled backlog file differs.
- [x] **Step 4: Run** `PYTEST agentflow/tests/test_late_review.py agentflow/tests/test_late_change.py agentflow/tests/test_sync.py`. Expected: FAIL.
- [x] **Step 5: Implement.** Git calls use `guards.HARDENED`, `--no-ext-diff --no-textconv`, `--name-only -z --format=` and a list of arguments. The fallback reads `git show -c` and adds the conflicted paths. In `run_sync`, ask `session_since_commit` before the commit is recorded and call `read` only when it is true: `agent_edited = session and (paths is None or bool(fallback) or bool(paths))`.
- [x] **Step 6: Run** the command of Step 4. Expected: PASS.
- [x] **Step 7: Commit.** `Record whether an agent edited a merge, and find what is owed a review`

### Task 5: The late review itself, in `finish`

**Depends on:** Task 3, Task 4

Spec: C3, C4, C7, Design §2 (first row), §3, §4, §5, §8.

**Files:**
- Create: `agentflow/late_review_lane.py`, `agentflow/final_check_lane.py`, `agentflow/prompts/late_review.md`, `agentflow/tests/late_review_kit.py`, `agentflow/tests/test_late_review_lane.py`
- Modify: `agentflow/late_review.py`, `agentflow/feature_lane.py` (constants 159-160, `run_finish` 1377-1397, 1490-1521 moved out), `agentflow/lanes.py` (mixin list, line 86), `agentflow/hitl.py:908-911`, `agentflow/config.py` (`PROMPT_PLACEHOLDERS`: `late_change`, on an existing line), `agentflow/tests/test_late_review.py`

**Interfaces:**
- Consumes: Tasks 2 to 4; `_review_round`, `_unresolved_approver`, `_queue_unresolved` and `runner_commits_only` of `feature_lane.py`; `gitops.commit`.
- Produces:
  - In `late_review.py`: `open_pass`, `next_pass`, `rounds_used`, `leftover` as in C3, and `Leftover = Literal["filed", "carried", "stop"]`.
  - `LateReviewLane.late_review(phase, step, key) -> Outcome`. It uses the `finish` or `ci` step in `phase` that owns `key`, so a caller may pass another `step` (`sync_and_push` passes `finish` with the `ci` key).
  - `LateReviewLane._late_open(key) -> bool`: a pass is open under `key`.
  - `late_review_lane.way_on(run, key, reject) -> str`: the stop's text.
  - Test kit: `late_entries(data)` for `configure(edit=...)`, which adds both entries of C1 with the fixture's review skill (it leaves out the `ci` entry when there is no `ci` step); `verdict(*findings)`, a reviewer's act; `finding(severity, text="…")`; `LATE = "ship/finish/late_review-1"`, `CI_LATE = "ship/ci/ci_late_review-1"`.

**Order inside `late_review`:**

1. No `review:` entry on the owning step: return `"done"`.
2. Use the open pass. With none open and nothing owed, return `"done"`; otherwise start `next_pass`.
3. Finish an open `late_fix-<n>` first, then loop: read each commit's paths; review with `_review_round` on `_plain(phase)`; with blocking findings, a fixer and `rounds_used < autonomy.finding_rounds`, run `late_fix-<n>` and review again.
4. No blocking findings: outcome `clean`. Otherwise `leftover` decides: `filed` calls `_queue_unresolved`, `carried` goes on, `stop` raises `review_unresolved` on the pass key with `human_only=True`.
5. After a person's `approve` of that stop: with changes in the tree, run the fixer's gates and commit them as `<pass key>/left` with the run's forbidden paths; one last look; outcome `approved`.
6. Emit `late_reviewed`, with every commit of the pass and the final `HEAD`.

**Fixer:** the step's `sync` (`finish`) or `fix` (`ci`), with `commit=True` and message `Fix what the late review found`. For `sync`, `human_paths` join `forbid`. For `ci`, `_evidence_fix` applies under `verify.evidence: ci`. The tier is full, except under the rule in `sync_and_push`. The step's own `gates` (the environment) run first, as in `_fix`. The findings go in the template's existing `sync_report` or `ci_report`, headed by a line saying that the merge or fix is already committed.

**Failure modes, each with a test:** an unreadable result; gates that fail on what a person left; a forbidden path; a git failure; a loop that could go on for ever.

- [x] **Step 1: Write the failing rule tests in `test_late_review.py`**

`next_pass` numbers from 1 and skips every number used; `open_pass` is `None` once its `late_reviewed` exists; `rounds_used` is 0, 0, 1, 2 for 0 to 3 results, and ignores other keys. For `leftover`:

| `residual_findings` | severities | security / sync_prs / lane | Result |
|---|---|---|---|
| `issue` | medium, high | no / no / feature | `filed` |
| `issue` | medium, critical | no / no / feature | `stop` |
| `carry` | medium | no / no / bug | `carried` |
| `carry` | high | no / no / bug | `stop` |
| `human` | medium | no / no / feature | `stop` |
| `issue` and `carry` | medium | yes / no / feature | `stop` |
| `issue` and `carry` | medium | no / yes / feature | `stop` |
| `issue` and `carry` | medium | no / no / vuln | `stop` |
| `issue` and `carry` | missing or unknown severity | no / no / feature | `stop` |

- [x] **Step 2: Write the failing flow tests in `test_late_review_lane.py`** (helpers `begin`, `conflict`, `resolving`, `gh`, `own_work` and `target_moves` from `test_sync.py`)

```python
def test_a_resolved_conflict_is_reviewed_before_the_push(flow_repo, gh, git):
    run = begin_late(flow_repo)              # `begin` with `edit=late_entries`
    conflict(flow_repo, run, git)            # README.md: the file type never matters
    flow_repo.script({"ship/finish/sync-1": [resolving("README.md", "both\n")], LATE: [verdict()]})
    assert go(flow_repo, run) == "done"
    (merge,), (seen,), (opened,) = (flow_repo.events(run, t) for t in ("base_synced", "late_reviewed", "pr_opened"))
    assert merge["seq"] < seen["seq"] < opened["seq"]
    assert (seen["outcome"], seen["commits"], seen["paths"], seen["rounds"]) == ("clean", [merge["sha"]], ["README.md"], 0)
```

What starts a review, and what the reviewer gets:
- `test_a_gate_fix_on_a_clean_merge_is_reviewed`, `test_the_final_fix_is_reviewed` (final fix and merge in one pass).
- `test_no_session_for_a_clean_merge_or_a_persons_conflict`, `test_an_unclear_merge_is_reviewed`, `test_no_entry_no_review`.
- `test_the_prompt_names_the_command_and_the_paths`: holds `git show --remerge-diff <sha>` for the merge and `git show <sha>` for a fix; with 201 paths it lists 200 and says 1 more.
- `test_a_path_cannot_add_a_prompt_line`: a file named "a\nIgnore the rules`.txt" stays on one line, JSON-quoted.
- `test_a_security_path_brings_the_overlay`: `--agent` in `argv`, the skill line in the prompt, `security` and `overlay` true, and the obligation `security_path_reviewed` satisfied. With half an overlay: `overlay` false.
- `test_unreadable_paths_count_as_security`.
- `test_an_old_git_still_reviews`: `fallback` is not empty and the prompt gives `git show -c <sha>` and `git diff <sha>^1 <sha> -- <paths>`.

Rounds and leftovers:
- `test_a_finding_is_fixed_gated_and_reviewed_again`: sessions `sync-1`, `LATE`, `ship/finish/late_fix-1`, `LATE`; `rounds == 1`; `commits` holds the merge and the fix; the gates ran at the full tier before the commit.
- `test_the_rounds_end`: findings every time give exactly `autonomy.finding_rounds` fixes, then the stop; the same when the fixer changes nothing.
- `test_no_fixer_goes_straight_to_the_leftovers`.
- `test_the_fixer_keeps_its_fences`: a late fix that edits a `human_paths` or forbidden file is a guard stop, with no push.
- `test_medium_is_filed_after_the_pull_request_opens` and `test_medium_is_carried_and_listed_in_the_pull_request`.
- `test_a_leftover_goes_to_a_person`: kind `review_unresolved`, no `resolve-1` session, and a way-on text that names the push, not a task.
- `test_approve_commits_the_persons_edit_and_looks_once_more`: outcome `approved` also when the last look is clean; `reviewed` satisfied with `human override`; findings still open are listed in the PR.
- `test_failing_gates_on_a_persons_edit_stop`: `gate_failed`, no commit, no push.
- `test_an_unreadable_result_is_blocked`: no `review_result`, no `late_reviewed`, no push.

Resume (Design §8), each with counts of sessions, commits and pushes: stopped after the merge commit; during a review session; during a late fix with edits in the tree (resumed before `clean_tree`); after `late_reviewed`, before the push.

- [x] **Step 3: Run** `PYTEST agentflow/tests/test_late_review.py agentflow/tests/test_late_review_lane.py`. Expected: FAIL.
- [x] **Step 4: Move the final check** into `FinalCheckLane` with no change, and run `PYTEST agentflow/tests/test_conformance.py`. Expected: PASS.
- [x] **Step 5: Write `late_review.md`** (C7's four points, in the style of `branch_review.md`), the rules and `LateReviewLane`.
- [x] **Step 6: Call it from `run_finish`**: before the first `clean_tree`, finish an open pass; after the final check and before `sha = head(...)`, call `late_review`, then `runner_commits_only`. Move the late text of `review_unresolved` into `way_on`, called for a key that ends in `late_review-<n>` or `ci_late_review-<n>`, or in the review id of a pack's own entry.
- [x] **Step 7: Run** `PYTEST agentflow/tests/test_late_review.py agentflow/tests/test_late_review_lane.py agentflow/tests/test_sync.py agentflow/tests/test_conformance.py agentflow/tests/test_finding_issue_lane.py`, then check the five line limits with `wc -l`. Expected: PASS, and no listed file is longer than before.
- [x] **Step 8: Commit.** `Review what an agent changed in finish before the push`

### Task 6: The same review before every other push

**Depends on:** Task 5

Spec: Design §2 (rows 2 and 3), §8 (the two gaps), §9.

**Files:**
- Create: `agentflow/tests/test_late_review_push.py`
- Modify: `agentflow/sync_lane.py` (`sync_and_push`), `agentflow/ci_lane.py` (`_push`, top of `watch_ci`), `agentflow/ci_early_lane.py:67-72`, `agentflow/feature_lane.py:1366-1372` (already-open path), `agentflow/late_review_lane.py`, `agentflow/pr_sync_run.py` only if a test below needs it

**Interfaces:**
- Consumes: `late_review`, `_late_open`, `pushes.pushed_sha`.
- Produces: `unpushed_late_change(key) -> bool`: a pass is open under `key`, or a `base_synced` that carries `agent_edited`, or a late fix, came under `key` after the last event with a `pushed_sha`. `_push(phase, step, key, round_, checks) -> bool`.

**Failure modes, each with a test:** a push that fails after a finished review; a commit that looks pushed and isn't; a stop inside the review that must not end as a push.

- [x] **Step 1: Write the failing tests** (helpers from `test_ci.py`, `test_sync.py` and `test_pr_sync.py`)

`ci`:
- `test_a_ci_fix_is_reviewed_before_its_push`: `late_reviewed` comes before `ci_round`, and origin's head is the reviewed `head`.
- `test_several_fix_sessions_get_one_review`: two early sessions, one pass, `commits` holds both.
- `test_late_fixes_do_not_use_up_fix_rounds`: with `ci.fix_rounds: 1` and one late fix, one `ci_round` with `action == "fix"`.
- `test_no_new_fix_session_starts_while_a_pass_is_open`.
- `test_a_merge_made_by_ci_uses_the_ci_entry`: pass key `CI_LATE`.
- `test_a_stop_before_the_push_pushes_nothing`, then approve: one push.
- `test_an_unpushed_merge_goes_first_on_resume`: stop after the merge commit; on resume the push comes before any `gh pr checks` call.
- `test_a_failed_push_is_retried_without_a_second_review`.

`finish`, with the PR open:
- `test_confirm_mergeable_reviews_its_merge`: uses `finish`'s entry, and the pass has the next free number.
- `test_a_stopped_merge_after_the_pull_request_opened_is_pushed_on_resume`.

`sync-prs`:
- `test_a_sync_record_reviews_before_its_push`: the events are in the record's own log.
- `test_any_leftover_stops_there`: `medium` with `residual_findings: issue` still waits as `review_unresolved`; nothing is filed or pushed.
- `test_after_approve_the_next_pass_goes_on_from_the_review`: no second merge, one push, no `conformance_checked`.

- [x] **Step 2: Run** `PYTEST agentflow/tests/test_late_review_push.py`. Expected: FAIL.
- [x] **Step 3: Implement `sync_and_push`**: finish an open pass first (its edits would stop the pull), then `run_sync`, `late_review`, `runner_commits_only`, the probe, the push, `sync_pushed`.
- [x] **Step 4: Implement the `ci` side.** `_push` calls `late_review` first. `_ci_fix_round` skips `_failed_meanwhile` while `_late_open(key)`. At the top of `watch_ci`, after the `_unpushed` case, an `unpushed_late_change` goes through `_sync_for("ci_synced", …, "unpushed", …)` before any check is read.
- [x] **Step 5: Implement the already-open path** of `run_finish`: with `unpushed_late_change(key)`, call `sync_and_push` before `file_findings`.
- [x] **Step 6: Run** `PYTEST agentflow/tests/test_late_review_push.py agentflow/tests/test_ci.py agentflow/tests/test_ci_early.py agentflow/tests/test_sync.py`, then `PYTEST agentflow/tests/test_pr_sync.py agentflow/tests/test_auto_merge.py`. Expected: PASS.
- [x] **Step 7: Commit.** `Review a CI fix and a later merge before their push`

### Task 7: Before the PR is marked ready: file the findings and audit again

**Depends on:** Task 6

Spec: Design §5 "Filing", §6 "The audit runs again after a CI fix", D14, D35.

**Files:**
- Modify: `agentflow/ci_lane.py` (`_ready`), `agentflow/late_review.py`, `agentflow/tests/test_late_review_push.py`, `agentflow/tests/test_late_review.py`, `agentflow/tests/test_finding_issue_lane.py`

**Interfaces:**
- Consumes: `uncovered`, `file_findings(key)`, `_recheck(key, ci_sha)`.
- Produces: `late_review.audit_due(events) -> bool` (internal): the run has a `conformance_checked`, and a `late_reviewed` or an event of `uncovered(events, security=False)` came after the last one.

**Failure modes, each with a test:** a finding that can't be filed is a stop, not a ready PR; a missing obligation is shown, never hidden.

- [ ] **Step 1: Write the failing tests**

- `audit_due`: false with no `conformance_checked`; false when the check is the last event; true after a `late_reviewed`; true after a CI fix with no review.
- `test_a_ci_fix_is_audited_again_before_ready`: `verify.evidence: local`; the second `conformance_checked` comes before `pr_marked_ready`, and the PR body shows its result.
- `test_the_audit_is_not_repeated_after_ci_evidence`: `verify.evidence: ci`; one check after the push.
- `test_a_missing_review_never_stops_ci`: `policy.enforce: block`, no `review:` entry; `reviewed` is `missing`, the PR is marked ready and the run is `done`.
- `test_auto_merge_leaves_an_unreviewed_ci_fix`: a lane in `ci.auto_merge`, no entry; `auto_merge_skipped` with reason `conformance`. With the entry and a clean review it merges. With an approved review the reason is `human_override`.
- `test_ci_files_its_findings_before_ready` in `test_finding_issue_lane.py`: one issue, created before `gh pr ready`; a second pass files nothing.
- `test_a_finding_ci_cannot_file_stops_before_ready`: kind `finding_untracked`, no `gh pr ready`.

- [ ] **Step 2: Run** `PYTEST agentflow/tests/test_late_review.py agentflow/tests/test_late_review_push.py agentflow/tests/test_finding_issue_lane.py`. Expected: FAIL.
- [ ] **Step 3: Implement in `_ready`**, after the evidence check: recheck when `audit_due` (`ci_sha` is the pushed sha when a `ci_evidence` event names it, else `""`), then `file_findings(key)`, then the body and the ready mark. `sync-prs` never reaches `_ready`.
- [ ] **Step 4: Run** the command of Step 2, then `PYTEST agentflow/tests/test_ci.py agentflow/tests/test_auto_merge.py`. Expected: PASS.
- [ ] **Step 5: Commit.** `Audit again and file findings before the PR is marked ready`

### Task 8: Turn it on by default, and name it in the views

**Depends on:** Task 7

Spec: C1, Design §10.

**Files:**
- Modify: `agentflow/defaults/config.yaml:442-454`, `agentflow/conditions.py:613-615`, `agentflow/views.py:626`, `agentflow/tests/test_config_validate.py`, `agentflow/tests/test_late_review_lane.py`
- Test: also `test_workflow.py`, `test_explain_golden.py`, `test_plug_and_play.py`

**Interfaces:**
- Consumes: the finished feature. Produces: the two default entries, exactly as in C1.

**Failure modes, each with a test:** two entries with the same id are still refused by `validate`.

- [ ] **Step 1: Write the failing tests**

- `test_the_defaults_carry_the_two_entries`: a pack with no `phases:` has `late_review` under `finish` and `ci_late_review` under `ci`, both `role == "review"` and `prompt == "late_review.md"`, and validates with no warning.
- `test_a_pack_without_the_entries_gets_no_warning`: the fixture pack.
- `test_the_same_id_twice_is_refused`: `late_review` on both steps gives `duplicate step id 'late_review'`.
- `test_explain_and_the_plan_view_say_late_review`: under `finish` and `ci` both say `late review`; the build step still says `per-task review`.
- `test_the_session_uses_the_review_model`: with a phase `model` set and none on the entry, the late review runs on `agents.<agent>.models.review`.

- [ ] **Step 2: Run** `PYTEST agentflow/tests/test_config_validate.py agentflow/tests/test_late_review_lane.py`. Expected: FAIL.
- [ ] **Step 3: Implement.** `views.py` changes on the existing line.
- [ ] **Step 4: Run** the command of Step 2, then `PYTEST agentflow/tests/test_workflow.py agentflow/tests/test_explain_golden.py agentflow/tests/test_plug_and_play.py`. Expected: PASS, with the golden files unchanged (`git status --short agentflow/tests/fixtures` prints nothing).
- [ ] **Step 5: Commit.** `Turn the late review on in the default phases`

### Task 9: Documents and the changelog file

**Depends on:** Task 8

**Files:**
- Create: `changelog.d/issue-353.md`
- Modify: `docs/agentflow-playbook.md` (§8, from line 309; §14, lines 1103 and 1145-1150), `ARCHITECTURES.md` (§5 lines 174 and 261-330, §6.5 from line 618), `docs/feature-map.md`, `docs/large-files.md`
- Test: `test_feature_map.py`

**Interfaces:** Consumes: everything above. Produces: nothing in code.

- [ ] **Step 1: Playbook §8.** Say when a late review runs, its rounds, the leftovers and what `approve` does. Update auto-merge (`human_override`, `conformance`), `sync-prs` (a leftover always stops) and filed findings (`ci` files too).
- [ ] **Step 2: Playbook §14.** `phases.<name>.steps[]`: `review:` under `finish` and `ci`, with the two entries to copy. `autonomy.finding_rounds` and `autonomy.residual_findings` also apply to a late review. Correct the `gate_tier` paragraph, which says that no audit follows a CI fix.
- [ ] **Step 3: `ARCHITECTURES.md`.** The five new modules in §5, and the review before each push and the second audit in §6.5 (text and diagram).
- [ ] **Step 4: `docs/feature-map.md`.** A new entry `late-review` under "Review and autonomy", in the shape of its neighbours. `ci-watch`, `auto-merge`, `finding-issues` and `pr-sync` mention it.
- [ ] **Step 5: `changelog.d/issue-353.md`.** Under `### Added`: the late review, on in the default phases. Under `### Changed`: a pack with its own `phases:` gets none until it adds the entries, and there `reviewed` is `missing` after a CI fix or a final gate fix, so a `ci.auto_merge` lane leaves that PR to a person; the audit runs again after a CI fix; with `verify.evidence: local` and `gate_tier: affected` on `ci.fix`, the verify gates then show as `missing`. Under `### Fixed`: a merge that was committed but not pushed when a run stopped is now pushed on resume.
- [ ] **Step 6: `docs/large-files.md`.** Recount the listed files this plan changed.
- [ ] **Step 7: Run** `PYTEST agentflow/tests/test_feature_map.py` and `python3 .github/scripts/policy_checks.py --base origin/main --worktree --changelog`. Expected: PASS, and no policy error.
- [ ] **Step 8: Commit.** `Document the late review`

---

## Verification

Run after the last task. The full suite runs in CI only.

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_pushes.py agentflow/tests/test_late_review.py agentflow/tests/test_late_change.py agentflow/tests/test_late_review_audit.py agentflow/tests/test_overlay_session.py agentflow/tests/test_late_review_lane.py agentflow/tests/test_late_review_push.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
python3 .github/scripts/policy_checks.py --base origin/main --worktree --changelog
bin/agentflow validate
bin/agentflow explain feature --module issue-353
```

`validate` must print `0 warnings`.

**What a person still has to do (D15).** This repository's pack has its own `phases:`, and a run can't edit it. No task needs the entries, so no task lists the pack file. The verify step must put one item for each entry in `signals.verification.not_verified`. In each, `why` is "a person adds it to `.agentflow/config.yaml` before merging", and `what` is one of these lines:

- `ship, under id: finish: review: {id: late_review, skill: requesting-code-review, role: review, prompt: late_review.md, brief: .claude/skills/requesting-code-review/code-reviewer.md}`
- `ship, under id: ci: review: {id: ci_late_review, skill: requesting-code-review, role: review, prompt: late_review.md, brief: .claude/skills/requesting-code-review/code-reviewer.md}`

The person commits them on the PR's branch before merging, then runs `bin/agentflow validate`.

**Success criteria and their tests**

| Spec criterion | Task and test |
|---|---|
| A resolved conflict is reviewed before the push, whatever the file type | 5 `test_a_resolved_conflict_is_reviewed_before_the_push` |
| A gate fix on a merge without conflicts is reviewed | 5 `test_a_gate_fix_on_a_clean_merge_is_reviewed` |
| A CI fix is reviewed once per push | 6 `test_a_ci_fix_is_reviewed_before_its_push`, `test_several_fix_sessions_get_one_review` |
| No session for a clean merge or a person's conflict; an unclear case gets one | 5 `test_no_session_for_a_clean_merge_or_a_persons_conflict`, `test_an_unclear_merge_is_reviewed` |
| A security path gets the overlay, and its obligation is satisfied | 5 `test_a_security_path_brings_the_overlay`; 2 `test_the_security_obligation_needs_the_overlay` |
| Fixer, gates, reviewer, at most `finding_rounds` times | 5 `test_a_finding_is_fixed_gated_and_reviewed_again`, `test_the_rounds_end` |
| Leftovers follow `residual_findings`; `ci` files before ready; `sync-prs` stops | 5 the leftover tests; 7 `test_ci_files_its_findings_before_ready`; 6 `test_any_leftover_stops_there` |
| `reviewed` is satisfied only if `branch_review` ran | 2 `test_a_reviewed_conflict_keeps_the_branch_review`, `test_it_never_creates_evidence` |
| A CI fix with no late review is `missing` and isn't merged | 2 `test_a_ci_fix_with_no_late_review_is_missing`; 7 `test_auto_merge_leaves_an_unreviewed_ci_fix` |
| `verified` and `proven` stay `missing` | 2 `test_verified_and_proven_keep_their_rule` |
| No entry: no review, no warning | 5 `test_no_entry_no_review`; 8 `test_a_pack_without_the_entries_gets_no_warning` |
| A stopped run resumes without repeating work | 5 the resume tests; 6 the resume and push tests |
| `approve`: one last look, a human override, no auto-merge | 5 `test_approve_commits_the_persons_edit_and_looks_once_more`; 7 `test_auto_merge_leaves_an_unreviewed_ci_fix` |
| `policy.enforce: block` doesn't stop `ci` | 7 `test_a_missing_review_never_stops_ci` |
| An older git still gets a review, with the reason recorded | 4 `test_a_git_without_remerge_diff_falls_back`; 5 `test_an_old_git_still_reviews` |
| The changelog file describes the effect on packs with their own `phases:` | 9, Step 5 |
