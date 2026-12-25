# Accept a person's commits (part 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A person can accept their own commits with `approve`, `answer`, `retry`, `reject` or `resume`, and the run goes on to its pull request with every gate, constraint and review still applied.

**Architecture:** One new event, `commits_accepted`, that every reader of "the runner's commits" honours. `accept_rules.py` (pure) decides what may be accepted, `accept.py` reads git and writes the event, `accept_cli.py` asks the person. At the start of each turn the runner itself retries the evidence steps an acceptance made stale.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, pytest via `uv`, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-accept-commits.md`, **part 1 only**. The section "Forbidden files" is part 2 and is not built here.

**Security:** this changes the commit guards. Build it with `security-and-hardening` and review it with the `security-auditor` agent.

## Global Constraints

- Accepting settles who made a commit, and nothing else. It passes no gate, lifts no constraint, stands in for no review.
- `guards.check_step` does not change. Every existing test that refuses an unaccepted commit passes unchanged.
- No config key. No new dependency. The engine names no project.
- A file over 1,000 lines may not grow, and none may cross 1,000 (tests too). Over: `feature_lane.py`, `hitl.py`, `state.py`, `dashboard.py`, `gitops.py`, `pipeline.py`, `test_conformance.py`, `test_agent_step.py`, `test_feature_lane.py`, `test_dashboard.py`. Near: `test_auto_merge.py` (992). A line added to one is paid for in the same file by tightening a docstring or comment. Check with `git diff --numstat main`.
- `state.py` is not touched: the reducer ignores an event with no handler.
- Git output is data: full shas, `-z` paths, `HARDENED` on every new git call, `doctor.printable` on everything printed.
- Never edit `.agentflow/**`, `.claude/**` or the `explain` and `invariants` fixtures. No new `# noqa`, `# type: ignore` or `# pragma: no cover`.
- Never run the full suite. Each task ends with its own tests, `uvx ruff@0.17.4 check .` (`All checks passed!`) and the portability gate. Below, `PYTEST` is `uv run --no-project --with pyyaml --with pytest pytest --import-mode=prepend -q`, and the gate is `PYTEST agentflow/tests/test_portability.py agentflow/tests/test_invariants.py`.
- Work on a new branch, `feat/accept-commits`. Commit messages are one imperative sentence and end with the attribution trailer.

## Decisions this plan makes

1. **When the offer appears.** Only when `events.lock_state(run.dir)` is `idle`. `live` is a working runner. `stalled` is a runner that died, maybe between making a commit and recording it, and its recovery (`constraint._already_written`) must not turn into a question. An explicit `--accept-commits` is refused only for `live`.
2. **Records nothing walks.** `retro`, `ask` and `pr_sync` runs, and a run with no worktree or `base_sha`, are never offered.
3. **The target tip is fetched.** An agent can move the local ref `origin/<fork_from>` and so hide its commit as "the target's". Before a non-null `target` is accepted, `fetch_remote_branch` runs, and a failed fetch is a refusal.
4. **Fast-forward.** A person who only fast-forwards to the target adds no commit of their own, yet the run stops today. It is offered with `commits: []` and a `target`.
5. **The runner derives reruns from the log** at the start of a turn (`accept.rerun_stale`). It does not write them at acceptance: `pipeline.retried` ignores a `step_retry` older than the `phase_approved` that follows, so a commit accepted while approving `review` would ship unreviewed under `policy.enforce: report`.
6. **After the pull request exists.** `finish` treats a pull request opened before the acceptance as one to update, so the commit is audited and pushed. Today it would return early.
7. **The dashboard's `done` action** is refused like the other five, as it is `resume --mark-done`.

## Review Focus

1. **Commit accepted while approving the `review` phase itself.** It is reviewed again and the phase asks again, in `report` mode too. (Task 4)
2. **Fast-forward to the target, no commit of one's own.** Offered, accepted, and the run goes on. (Task 2)
3. **A commit whose subject or path holds escape sequences or a newline.** Printed escaped; the list cannot be redrawn. (Task 3)
4. **`approve --detach`, a pipe, or a closed stdin with unaccepted commits.** Exit 1 with the command to run, never a hang or a silent approval. (Task 3)
5. **A runner killed after its constraint override commit but before recording it.** `resume` recovers as today, with no question. (Task 3)

## File Structure

| File | Responsibility |
|---|---|
| Create `agentflow/accept_rules.py` | Pure: `Commit`, `Found`, refusals, unasked forbidden files, stale steps, texts |
| Create `agentflow/accept.py` | Reads git and the log; `find`, `accept`, `refuse_unaccepted`, `rerun_stale` |
| Create `agentflow/accept_cli.py` | The two flags, the list and the prompts |
| Modify `commit_checks.py`, `step_output_lane.py`, `step_gates_lane.py`, `conformance.py`, `auto_merge.py` | Honour the event |
| Modify `run_cli.py`, `run_control.py`, `dashboard.py`, `pipeline.py`, `feature_lane.py`, `hitl.py`, `lanes.py` | Call it, and say so |
| Create `agentflow/tests/test_accept_event.py`, `test_accept.py`, `test_accept_cli.py`, `test_accept_flow.py` | One per layer |

The event, written by `accept.accept` only:
`commits_accepted{by, key?, sha, commits: [sha], paths: [str], forbidden: [str], target: sha | null}`. `key` is the waiting key, left out when the run waits on nothing.

---

### Task 1: Every reader honours `commits_accepted`

**Files:**
- Modify: `agentflow/commit_checks.py:25-70`, `agentflow/step_output_lane.py:50-81,197-235`, `agentflow/step_gates_lane.py:_gate_tier`, `agentflow/conformance.py:78-123`, `agentflow/auto_merge.py:111`
- Test: `agentflow/tests/test_accept_event.py`

**Interfaces:**
- Produces: `commit_checks.accepted(events: list[dict]) -> list[dict]` (the `commits_accepted` events, in order); `commit_checks.unrecorded(run: Run, worktree: Path, base: str, exclude: Sequence[str] = ()) -> list[str]` (full shas in `base..HEAD` that are neither a runner commit nor accepted, leaving out every recorded target and `exclude`). `foreign_commits` keeps its signature and output.

The tests write the event with `run.emit`. Reuse `flow_repo` and the step helper pattern of `test_hardening.py`. A module helper `hand(root, files, msg="hand fix") -> sha` commits as a person.

- [x] **Step 1: Write the failing tests**

| Test | Asserts |
|---|---|
| `test_a_hand_commit_at_a_stop_loops_until_accepted` | blocked step, hand commit: three `approve`s give `stopped` each time; after the event and one `approve`, `done` |
| `test_foreign_commits_drops_accepted_commits_wherever_they_sit` | hand commit, then a recorded runner commit on top, then the event with `commits=[hand]`: `foreign_commits(...) == []` |
| `test_an_accepted_commit_with_a_rejected_trailer_is_still_foreign` | the line still holds `rejected trailer` |
| `test_an_accepted_target_is_left_out` | a merge with `target` set to the target tip: `foreign_commits(...) == []` |
| `test_the_parent_step_goes_on_after_one_acceptance` | event keyed on `<step>/resolve-1`: the parent step resumes with no `guard_tripped` |
| `test_an_uncommitted_forbidden_edit_is_still_caught` | `LOCK.md` left in the tree: stop is `guard_violation` and names it |
| `test_the_agents_other_uncommitted_edits_stay_in_the_guards_view` | on a `read_only_roles` step, an edit left before the acceptance is still a `read_only_edit` |
| `test_the_affected_tier_covers_accepted_paths` | event `paths=["tests/test_mine.py"]`, agent writes `src/b.py`: `_gate_tier(...)["changed"] == ["src/b.py", "tests/test_mine.py"]` |
| `test_an_acceptance_makes_evidence_stale_even_on_the_evidences_own_key` | `conformance._step` for `verify` is not ok when the event follows its finish, with the same key and all verify gates green |
| `test_a_step_whose_work_was_committed_records_the_accepted_sha` | nothing left to commit: the `step_finished` event's `sha` is the accepted `HEAD`, and no `step_committed` is written |
| `test_an_accepted_commit_is_a_human_override` | `auto_merge.eligibility(...) == "human_override"` |

- [x] **Step 2: Run them.** `PYTEST agentflow/tests/test_accept_event.py`. Expected: all fail except the loop's first half, the trailer test and the forbidden-edit test, which pin today's protection.

- [x] **Step 3: Implement**
  - `commit_checks`: add `commits_accepted` to `RUNNER_COMMITS`; count each event's `commits` as ours and its `target` as a target. `foreign_commits` uses `unrecorded` for its "not made by the runner" half.
  - `_baseline`: a `commits_accepted` of any key counts in `others`; its `commits` are ours; pass its `target` as `exclude`. When one is among `others`, `start_tree` is `gitops.head_tree(worktree)`, not the snapshot, so uncommitted edits stay visible.
  - `_finish`: on `NothingToCommit`, `sha` is the last `commits_accepted.sha` in `_since_step_started(key)` when it equals `HEAD`, else `None`.
  - `_gate_tier`: union the `paths` of the events in `_since_step_started(key)` into `changed`, sorted.
  - `conformance`: the event is a code change; `_staling` never treats it as covered; `_stale_by` never skips it for sharing the evidence's key.
  - `auto_merge.eligibility`: `kind in ("constraint_approved", "commits_accepted")`.

- [x] **Step 4: Run** the new file, then `test_hardening.py test_guards.py test_constraint.py`, `test_conformance.py`, `test_auto_merge.py test_gate_tier.py` and `test_agent_step.py` in parallel. Expected: PASS. Then ruff and the gate.

- [x] **Step 5: Commit** "Honour a commits_accepted event wherever the runner checks its own commits".

---

### Task 2: Find and accept, with `approve --accept-commits`

**Files:**
- Create: `agentflow/accept_rules.py`, `agentflow/accept.py`, `agentflow/accept_cli.py`
- Modify: `agentflow/run_control.py` (after `_verify`), `agentflow/run_cli.py` (`cmd_approve`, `add_approve`)
- Test: `agentflow/tests/test_accept.py`

**Interfaces:**
- Consumes: Task 1's `unrecorded`, `accepted`.
- Produces, in `accept_rules.py`:

```python
@dataclass(frozen=True)
class Commit:
    sha: str; author: str; subject: str; message: str
    paths: tuple[str, ...]   # what this commit changed itself
    in_session: bool         # its commit date is inside an agent session of the run

@dataclass(frozen=True)
class Found:
    head: str
    known: str               # runner_head
    commits: tuple[Commit, ...]   # oldest first, none of the target's
    target: str | None       # target-branch tip a merge or fast-forward brought in
    forbidden: tuple[str, ...]    # forbidden paths among the commits' own paths
    unasked: tuple[str, ...]      # those no open plan task names

def person_problem(by: str, env: Mapping[str, str]) -> str        # "" = fine
def content_problem(found: Found, rejected: Mapping[str, str], scanner: Sequence[str]) -> str
```

- Produces, in `accept.py`: `class Refused(hitl.NotWaiting)`; `find(run: Run, cfg: Config) -> Found | None`; `holds_any(run: Run) -> bool` (needs no config); `accept(run: Run, cfg: Config, sha: str, by: str, forbidden_ok: Collection[str] = ()) -> dict` (the event).
- Produces, in `run_control.py`: `live_agents(run: Run, cfg: Config | None) -> list[int]`, over `_verify` and `_agent_commands`.
- Produces, in `accept_cli.py`: `add_flags(parser)` for `--accept-commits SHA` and `--accept-forbidden PATH` (repeatable); `settle(run, args, cfg=None) -> bool` (True: go on). In this task it handles only the flag; without it, nothing changes yet.

- [x] **Step 1: Write the failing tests**

| Test | Asserts |
|---|---|
| `test_find_lists_a_commit_buried_under_the_runners_own` | hand commit, `reject`, next task built on top: `HEAD == runner_head` and `[c.sha for c in find(...).commits] == [hand]`; after `accept`, `foreign_commits == []` |
| `test_find_is_none_for_a_run_of_runner_commits` | also for no worktree, no `base_sha`, and pipelines `retro`, `ask`, `pr_sync` |
| `test_a_merge_lists_only_the_persons_changes` | target changes `x.py`, `t.py` and forbidden `LOCK.md`; person changes and resolves `x.py`: the paths are `["x.py"]`, `forbidden == ()`, `target` is the target tip |
| `test_a_fast_forward_to_the_target_is_accepted` | `commits == ()`, `target` set; after `accept`, `foreign_commits == []` and the step goes on |
| `test_a_moved_target_ref_cannot_hide_a_commit` | `update-ref refs/remotes/origin/<fork>` to an agent's commit: `accept` fetches, and the commit is listed or refused, never recorded as the target |
| `test_a_failed_fetch_of_the_target_refuses` | `fetch_remote_branch` returns False: `Refused`, no event |
| `test_forbidden_files_no_task_names_need_their_own_yes` | `unasked == ("LOCK.md",)`; `accept` refuses and names it; with `forbidden_ok=["LOCK.md"]` it is accepted |
| `test_a_forbidden_file_an_open_task_names_was_asked_for` | plan task names `eval/baseline.json`: `forbidden` has it, `unasked == ()` |
| `test_a_plan_edited_but_not_committed_asks_for_nothing` | naming `LOCK.md` only in the work tree's plan leaves it in `unasked` |
| `test_refusals_write_no_event`, parametrized | short sha, older sha, `by="runner"`, empty `by`, `AGENTFLOW_STEP` set, `AGENTFLOW_RUN` set, live runner, live agent without a runner, rewritten history (message has the recorded sha), open wave, rejected trailer, scanner ignore file in a vuln run. The event count is unchanged and the message names the way on |
| `test_a_commit_that_lands_after_the_list_is_refused` | `find`, second hand commit, `accept` with the first head: `Refused` |
| `test_approve_with_the_flag_gets_past_the_stop` | the CLI `approve <run> <key> --accept-commits <sha>`: events in order `commits_accepted`, `hitl_approved` |
| `test_the_constraint_flag_still_needs_its_gate` | `--accept-commits` alone: the gate stops again; with `--constraint` it passes |

- [x] **Step 2: Run them.** `PYTEST agentflow/tests/test_accept.py`. Expected: FAIL with `No module named 'agentflow.accept'`.

- [x] **Step 3: Implement.** What the tests don't settle:
  - Own commits: `unrecorded(run, wt, base_sha, exclude=[origin tip])`. `target` is `git merge-base HEAD <origin tip>` when `unrecorded` without that exclude finds more, else `None`.
  - Paths of one commit: `git diff-tree -r -c --root --no-commit-id --no-renames --name-only -z <sha>`. For a merge, `-c` gives the files that differ from every parent.
  - `unasked`: the plan's path from `plan_view.run_plan`, its text from `gitops.read_blob` at `runner_head`, its files from `conditions.forbidden_plan_files`.
  - Open wave: a `wave_started` whose key has no later `wave_finished` or `wave_dissolved`.
  - `accept` runs its checks and `emit` inside `run.locked()`, on a fresh `find`. The fetch goes before the lock.

- [x] **Step 4: Run** the new file, `test_accept_event.py` and `test_constraint.py`. Expected: PASS. Then ruff and the gate.

- [x] **Step 5: Commit** "Let a person accept their commits when approving a stop".

---

### Task 3: Offer it on all five commands, and refuse on the dashboard

**Files:**
- Modify: `agentflow/accept_cli.py`, `agentflow/accept.py`, `agentflow/run_cli.py` (`cmd_answer`, `cmd_approve`, `cmd_reject`, `cmd_resume`, `cmd_retry` and their `add_*`), `agentflow/dashboard.py:1374-1382`
- Test: `agentflow/tests/test_accept_cli.py`

**Interfaces:**
- Consumes: `find`, `holds_any`, `accept`, `Found`.
- Produces: `accept_cli.settle` complete; `accept_rules.listing(found: Found) -> list[str]`; `accept_rules.command(run_id: str, action: str, found: Found) -> str`; `accept.refuse_unaccepted(run: Run, cfg: Config, action: str) -> None` (raises `Refused` with that command).

Texts, exact:
- Prompt: `Accept these commits as yours? [y/N] `
- Second prompt, per file: `No stop asked for a change to <path>, which agents may not touch. Did you make it? [y/N] `
- Mark on a commit: `(an agent may have made this)`
- Target line: `From origin/<fork_from>: up to <12 characters of the sha>`
- Decline: `Nothing was changed. To accept them: <command>` then `To take them out instead, put the branch back to <recorded sha> yourself, then run the command again.` For a buried commit the second line is `They sit under the runner's own commits, so taking them out means reverting them yourself.`

- [x] **Step 1: Write the failing tests**

| Test | Asserts |
|---|---|
| `test_each_command_offers_before_it_acts`, for the five commands | "y" on a terminal: `commits_accepted` comes before the action's own event (for `resume`, before any `step_started`) |
| `test_declining_changes_no_event_and_exits_1`, for the five | output has the exact command and the recorded sha |
| `test_no_terminal_never_prompts` | stdin not a tty, with and without `--detach`: exit 1, no event, no runner spawned |
| `test_an_unasked_forbidden_file_is_asked_about_by_name` | "y" then "n": no event, exit 1; `--accept-commits` alone: exit 1 and names `--accept-forbidden LOCK.md` |
| `test_the_list_is_escaped` | subject `\x1b[2Jhi` and a path with a newline are printed as backslash escapes |
| `test_a_commit_made_during_a_session_is_marked` | commit date inside `agent_started`..`agent_exited` |
| `test_a_live_or_stalled_run_is_not_offered` | `approve` of a parked stop with a live runner records it as today |
| `test_a_killed_override_commit_still_recovers` | an approved constraint whose override commit is on `HEAD` with no `constraint_approved` yet, and a lock file naming a dead PID: `resume` writes `constraint_approved` and asks nothing |
| `test_a_run_with_nothing_to_accept_loads_no_config` | an unreadable pack config: `approve --no-continue` works as today |
| `test_the_dashboard_refuses_with_the_command`, for approve, reject, answer, resume, done, retry | 409, the error holds `agentflow <action> <run>` and `--accept-commits <sha>`, no event; `pause` and `cancel` still work |

- [x] **Step 2: Run them.** `PYTEST agentflow/tests/test_accept_cli.py`. Expected: FAIL.

- [x] **Step 3: Implement.** Each `cmd_*` calls `settle(run, args, cfg)` once `find_run` has returned and before it reads answers or acts; False returns 1. `settle` returns True at once when `holds_any` is False or the lock is not `idle` and no flag was given, and loads the config only after that. `cmd_resume` calls it before `mark_done`. An acceptance stands when the action after it is refused, and the error is printed as today. In `dashboard.py` call `refuse_unaccepted` inside the existing `try`, skipping `pause` and `cancel`, and pay for the lines from the module docstring.

- [x] **Step 4: Run** the new file, `test_accept.py`, `test_constraint.py`, and in parallel `test_dashboard.py`. Expected: PASS. Then ruff, the gate, and `git diff --numstat main -- agentflow/dashboard.py` (added ≤ removed).

- [x] **Step 5: Commit** "Offer a person's commits for acceptance on every command that continues a run".

---

### Task 4: The runner reruns what an acceptance made stale, and pushes it

**Files:**
- Modify: `agentflow/accept_rules.py`, `agentflow/accept.py`, `agentflow/pipeline.py` (`_Loop.go`, before the first phase is walked), `agentflow/feature_lane.py:1377-1386`
- Test: `agentflow/tests/test_accept_flow.py`

**Interfaces:**
- Produces: `accept_rules.stale_steps(cfg: Config, steps: Mapping[str, dict], events: list[dict]) -> list[str]`; `accept.rerun_stale(run: Run, cfg: Config) -> None`, which emits `step_retry{by: "runner", key, reason: "a person's commit was accepted"}` for each.

A step key is stale when all hold:
1. Its last segment is a step some configured obligation needs: the id of a `step:` item, `verify` for `proof:verify`, or the step with `expect: green` for `expect:red_then_green`. As in `conformance.missing_steps`, only the run's last such key counts.
2. Its status is `done`, and its last `step_finished` is older than the last `commits_accepted`.
3. No `step_retry` for it is newer than that acceptance.

A `finish` step is stale by rules 2 and 3 alone.

- [x] **Step 1: Write the failing tests**

| Test | Asserts |
|---|---|
| `test_stale_steps_table` | pure cases for the three rules and `finish`; a second call after the retries returns `[]` |
| `test_accepted_at_ship_is_verified_and_reviewed_before_the_push`, for `enforce` `block` and `report` | autopilot: after one `approve`, sessions `verify/verify` and `review/branch_review` start before `pr_opened`; no `conformance_failed`; no person asked |
| `test_accepted_while_approving_review_is_reviewed_again` | manual approvals, `enforce: report`: `branch_review` runs again after `phase_approved`, `review` asks again, nothing is pushed before that |
| `test_a_bug_run_proves_red_then_green_again` | accepted at `review/branch_review`: `build/fix` runs again, a green `expectation_checked` follows the acceptance, conformance passes |
| `test_a_commit_accepted_at_a_ci_stop_reaches_the_pull_request` | `ci_failed` stop, hand fix, accept: `pr_updated.sha` contains the fix, one `gh pr create` in total, `ci` then reads the new sha |
| `test_accepted_during_build_retries_nothing` | no `step_retry` by the runner |

- [x] **Step 2: Run them.** `PYTEST agentflow/tests/test_accept_flow.py`. Expected: FAIL.

- [x] **Step 3: Implement.** In `run_finish`, `opened` counts only pull request events newer than the last acceptance, and `early` also takes a `pr_opened` older than it, so the existing "push and update" branch handles it. Keep both files' line counts level.

- [x] **Step 4: Run** the new file, and in parallel `test_conformance.py`, `test_ci.py`, `test_feature_lane.py`, `test_autonomy.py`. Expected: PASS. Then ruff, the gate and the numstat check.

- [x] **Step 5: Commit** "Verify and review again after a person's commit is accepted".

---

### Task 5: Messages, the pull request body and end-to-end cases

**Files:**
- Modify: `agentflow/feature_lane.py:337-341` and `render_pr_body`, `agentflow/hitl.py` (`_way_on`: `guard_violation`, `dirty_tree`), `agentflow/lanes.py:313`, `agentflow/accept_rules.py`, `agentflow/accept_cli.py`
- Test: `agentflow/tests/test_accept_flow.py`

**Interfaces:**
- Produces: `accept_rules.pr_lines(events: list[dict]) -> list[str]`, rendered as the section "Commits a person accepted": one line per commit (12 characters of the sha, who accepted it), then its forbidden files. It is left out when there are none.

- [x] **Step 1: Write the failing tests**

| Test | Asserts |
|---|---|
| `test_the_stops_name_the_way_on` | the planned-file stop, `dirty_tree`, and the "reset it first" stop each contain `--accept-commits` |
| `test_following_a_stops_own_text_gets_past_it`, for the planned-file and `dirty_tree` stops | do what it says, once: the run goes on |
| `test_the_pull_request_lists_accepted_commits` | sha, name and `LOCK.md` are in the body; a run with none has no such section; a name with markdown or a newline is cleaned with `hitl.clean_fact` |
| `test_each_accepted_case_reaches_a_pull_request` | an ordinary fix, a merge of the target, an asked forbidden file and a buried commit each end in `pr_opened`, with every event written by the engine |
| `test_a_failing_gate_on_an_accepted_commit_still_stops` | stop on that gate, nothing pushed |
| `test_a_shelved_task_needs_at_most_one_more_approve` | the person commits the shelved work: `done` after at most two approvals, and the accept output names the shelf |
| `test_an_auto_merge_lane_leaves_it_to_a_person` | listed lane: `auto_merge_skipped` with `human_override` |

- [x] **Step 2: Run them.** Expected: FAIL on the messages, the section and the shelf line. The other cases pass already and pin the behaviour.

- [x] **Step 3: Implement** the texts and `pr_lines`. Edit messages in place, with no growth in `hitl.py` or `feature_lane.py`.

- [x] **Step 4: Run** the four `test_accept*.py` files, and in parallel `test_feature_lane.py`, `test_agent_step.py`, `test_auto_merge.py` and the test files that quote a changed message (`grep -rln "reset it first\|commit them, or edit the plan\|Commit or remove the changes" agentflow/tests`). Expected: PASS. Then ruff, the gate and the numstat check.

- [x] **Step 5: Commit** "Tell people how to accept a commit, and list accepted commits in the pull request".

---

### Task 6: Documentation, version and security review

**Files:**
- Modify: `docs/feature-map.md` (`human-decisions`, `run-control`), `docs/agentflow-playbook.md` §8 (beside "A constraint gate is lifted by a person only"), §10, §12, `ARCHITECTURES.md` §5 and §9, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`, `docs/large-files.md` if a count changed

- [ ] **Step 1: Write the docs.** `human-decisions` gains the two flags and `accept.py`. Playbook §12 gains one row, "A stop refuses a commit you made", with the command, the refusals and "pause, commit, resume" for a working run. Say that a late commit costs a verify and a review, and that it turns auto-merge off. Part 2's `--no-edit-needed` is not mentioned.
- [ ] **Step 2: Bump the version** to the next minor above `main`'s (`3.110` today) in both files, and move the `[Unreleased]` entries under it.
- [ ] **Step 3: Run** `PYTEST agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py`, the four `test_accept*.py` files, ruff, the gate and `bin/agentflow validate` (`0 warnings`). Expected: all pass.
- [ ] **Step 4: Security review.** Give the `security-auditor` agent the branch diff and the spec's Safety section. Fix each confirmed finding with a failing test first, then run its test files again.
- [ ] **Step 5: Commit** "Document accepting commits and bump the version". Do not push or open a pull request unless asked. CI runs the full suite there.

## Not covered by a test

A run with a live agent. After Task 6, make one hand commit at a real stop in a scratch repository, accept it, and follow the run to its draft pull request. This spends real agent calls, so ask first.
