# Proposal: keep a run's ready pull request mergeable after the run ends, for the lanes `ci.keep_mergeable` lists

Status: proposed

**Depends on:** none

Source: GitHub issue #92, and the run's answers to ten idea questions (q1–q10, all taken as recommended, recorded
under "Decided behaviour" below). This proposal is the spec. Every claim about today's code was checked on the
branch at `26b5f1a`.

## Objective

When several runs are live at once, every merge into `origin/<fork_from>` can leave the other runs' ready pull
requests `CONFLICTING`. Nothing brings them back: the run is `done`, and a person updates or fixes each branch by
hand. On 2026-12-02/03, PRs #85, #86, #87, #88 and #90 all needed the base merged in again before they could merge.

This change adds an opt-in setting, `ci.keep_mergeable` (a list of lanes, default `[]`), and a command,
`agentflow sync-prs`. One pass of the command finds the ready PRs of finished runs of the listed lanes that GitHub
calls conflicting, and syncs them one at a time. Each sync follows the rules the runner already uses for conflicts:
the `sync` session resolves them, conflicts on security or protected paths or with no conflict markers go to a
person, the merge gates run, the runner pushes and waits for CI again (with fix rounds), and after `ci.sync_rounds`
failed syncs in a row the PR stops for a person. With the list empty nothing changes.

**User:** a maintainer who runs several agentflow runs at once (the queue, the Backlog) and doesn't want to update
each waiting PR by hand every time another one merges.

**The hard rules:** agents still never commit, push or merge. The runner never pushes on top of a person's commits,
and never merges a PR (merging stays with `ci.auto_merge`).

### Today (checked on the branch)

1. `finish` brings `origin/<fork_from>` in with `SyncLane.run_sync` (`sync_lane.py:85`), opens the PR, then
   `SyncLane.confirm_mergeable` (`sync_lane.py:289`) re-syncs up to `ci.sync_rounds` times while GitHub calls the PR
   `CONFLICTING`. Each round is `SyncLane.sync_and_push` (`sync_lane.py:307`): the `finish` step's `sync:` sub-step
   at the full gate tier, `runner_commits_only`, the vuln probe (`probe_before_push`), then `gitops.push` by sha.
2. `CILane.run_ci` (`ci_lane.py:103`) waits for CI, runs fix and rerun rounds, marks the PR ready (`_ready`,
   `pr_marked_ready`) and, for a lane `ci.auto_merge` doesn't list, ends the step (`ci_lane.py:139`). For a listed
   lane, `_merge_sync` (`ci_lane.py:452`) syncs before a merge and counts its syncs in `auto_merge_synced` events
   since the last `hitl_approved` on the step (`_merge_syncs`, `ci_lane.py:443`).
3. After that the run is `done` and nothing watches the PR. The engine never removes a finished run's worktree
   (`gitops.remove_worktree`, `gitops.py:934`, is called only by `ask_run` and `init`), but it may be gone, dirty or
   on a stale head, and its branch is still checked out there.
4. `gitops.push(worktree, branch, sha=...)` (`gitops.py:1453`) pushes `<sha>:refs/heads/<branch>`, never forced: a
   push on top of commits the runner didn't make is refused by git as a non-fast-forward.
5. A run of an engine pipeline (`state.ENGINE_PIPELINES`, today `retro` and `ask`) is never resumed, approved or
   retried (`hitl.refuse_retro`, `run_control._refuse_retro`) and holds no `{slot}` (`slots.py:92`).
6. `agentflow queue` already runs one engine pipeline between ticks (`module_queue._retro_if_due`,
   `module_queue.py:1065`).

### Decided behaviour (not up for change in this proposal)

From the idea answers:
- **q1, trigger:** a new command, `agentflow sync-prs`: one pass over the eligible PRs, run by hand or by
  `agentflow queue` once per tick when the key names a lane. The run's `ci` step still ends as it does today.
- **q2, which PRs:** only an open, non-draft PR on the run's own branch, whose run ended `done` after
  `pr_marked_ready`, and whose GitHub head is still the sha the runner pushed last. A PR a person pushed to is
  skipped with a recorded reason (`head_moved`) and left to that person. A PR whose `pr_sync` record a person
  rejected is skipped as `declined` (o1).
- **q3, record:** a new sync-only engine pipeline record per sync, never a lane (like `retro`). It names the run it
  came from, has its own `events.jsonl`, and its stops show in the inbox and take `approve`, `reject` and `retry`.
  The finished run stays terminal.
- **q4, worktree and claim:** a fresh detached worktree in the state dir at the head the runner pushed last
  (fetched from `origin`), removed when the record ends. No backlog claim.
- **q5, merge states:** only `CONFLICTING` or `DIRTY` start a sync. A `BEHIND` PR with no conflict is left alone,
  so CI doesn't rerun every time the base moves.
- **q6, config:** `ci.keep_mergeable: [lanes]`, default `[]`, protected (a `_PROTECTED_KEYS` entry, not a Settings
  field), like `ci.auto_merge`. It stays off in this repository's pack and in the fixture packs, so the golden
  `explain` files don't change. Turning it on here is a person's commit outside a run.
- **q7, `ci.auto_merge`:** shared code: `sync_and_push` plus the merge gates and the CI wait the auto-merge uses,
  extracted so both call them. The sync records its own event, never `auto_merge_synced`, so the counts stay apart.
  It covers every PR left ready, including an auto-merge lane's PR whose merge was skipped (`base_moving`,
  `blocked`, `unstable`, `unknown`).
- **q8, round counting:** `ci.sync_rounds` caps failed syncs in a row on one PR: the PR still conflicts after the
  push, or the merge gates or CI fail. A sync that ends with the PR mergeable and CI green resets the count, and a
  person's approval earns fresh rounds.
- **q9, CI fails after the push:** the same loop as the `ci` step: fix sessions up to `ci.fix_rounds`, reruns up
  to `ci.rerun_rounds`, then a `ci_failed` stop for a person.
- **q10, order:** one sync at a time per repository, oldest PR first. Each pass re-reads GitHub's states, and every
  sync counts toward `workspace.max_active_runs` like any agent session. An open PR is synced only with
  `origin/<fork_from>`, never with another open PR, so a later sync can't undo an earlier one.

From the issue (not in scope): merging PRs (stays with `ci.auto_merge`) and waiting for a required review
(`BLOCKED`).

### Acceptance criteria

1. With `ci.keep_mergeable: []` (the default), nothing changes: `sync-prs` prints that the feature is off and
   creates nothing, the queue starts no pass, the existing suite passes, the golden `explain` files are
   byte-identical, and `ruff`, `validate` (0 warnings) and `test_portability.py` pass.
2. With the lane listed, a finished run's ready PR that GitHub calls `CONFLICTING` or `DIRTY` is synced by a
   `pr_sync` record: a `sync` session resolves the conflicts, the merge gates pass at the full tier, the runner
   pushes, CI passes on the new head, and the record ends `done` with GitHub calling the PR mergeable. The finished
   run's own state and `events.jsonl` are unchanged.
3. A PR that is `BEHIND` only, merged, closed, a draft, of a lane not listed, of a run that didn't end `done` after
   `pr_marked_ready`, whose GitHub head isn't the sha the runner pushed last, or whose latest `pr_sync` record a
   person rejected (`declined`), gets no record and no push; the pass names the reason.
4. Conflicts on security or protected paths, or with no conflict markers, go to a person exactly as at `finish`.
   CI that still fails after `ci.fix_rounds` and `ci.rerun_rounds` stops as `ci_failed`. After `ci.sync_rounds`
   failed syncs in a row the PR stops `blocked`. Every stop is in the inbox, and `approve`, `reject` and `retry`
   work on it.
5. No agent commits, pushes or calls `gh`, and no push is ever forced or made on top of a commit the runner didn't
   push; a push git refuses ends the record with `head_moved`, not a stop.

## Tech Stack

Python 3.12+, stdlib plus `pyyaml>=6` (no new dependency). `git` and the `gh` CLI, called by the runner only,
through `gitops`. Tests use `fake_agent.py` and the fake `tests/bin/gh`.

## Commands

```bash
# while working: the files this change touches
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_pr_sync.py agentflow/tests/test_auto_merge.py agentflow/tests/test_ci.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py agentflow/tests/test_queue.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_packaging.py --import-mode=prepend -q

# before finishing
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q   # 25-60 min
uvx ruff@0.17.4 check .                       # must print "All checks passed!"
bin/agentflow validate                        # must print "0 warnings"
git diff --exit-code agentflow/tests/fixtures/explain/   # the golden files are untouched

# the feature itself
agentflow sync-prs [--dry-run] [--json]       # one pass; --dry-run reads GitHub, lists each PR's verdict, creates nothing
```

The test file names other than `test_pr_sync.py` are the plan's to confirm.

## Project Structure

| File | Change |
|---|---|
| `agentflow/pr_sync.py` (new) | The pure rule module: `candidates(cfg, runs) -> list[Candidate]` (finished runs of a listed lane with `pr_marked_ready` and no `pr_merged`, oldest PR first), `last_pushed(run_events, record_events) -> str`, `verdict(candidate, state: MergeState, pushed: str) -> Verdict` (`sync`, or `skip` with a reason), `failed_in_a_row(records_events) -> int`, and the reason constants. Reads no file, no clock, no `gh`. |
| `agentflow/pr_sync_run.py` (new) | The pass and the record: the repository lock, the GitHub reads, the record (`Run.create(..., "pr_sync", engine_pipeline=True)`), the detached worktree, an `Executor` that runs the shared sync-and-CI loop, the end of the record and the worktree's removal. |
| `agentflow/ci_lane.py` | The CI wait-fix-rerun loop of `run_ci` and the sync of `_merge_sync` are extracted into helpers both the `ci` step and `pr_sync` call; `_pushed_sha()` also reads `pr_synced`. No behaviour change for the `ci` step. |
| `agentflow/state.py`, `agentflow/config.py` | `PR_SYNC_PIPELINE = "pr_sync"` in `ENGINE_PIPELINES`, and a separate `NEVER_RESUMED = (RETRO_PIPELINE, ASK_PIPELINE)` that the refusals read instead of `ENGINE_PIPELINES`. `ci.keep_mergeable` in the known `ci` keys and its `validate` checks. |
| `agentflow/hitl.py`, `agentflow/run_control.py`, `agentflow/flow.py` | `approve`, `reject` and `retry` accept a `pr_sync` record; continuing one runs `pr_sync_run`, not `pipeline.advance`. The `sync-prs` subcommand. |
| `agentflow/slots.py` | A live `pr_sync` record leases a `{slot}` like a lane run (its merge gates may use one). |
| `agentflow/module_queue.py` | Once per tick, when `ci.keep_mergeable` isn't empty and no pass is running, start one pass in the background. |
| `agentflow/defaults/config.yaml` | `ci.keep_mergeable: []`. |
| `agentflow/config_edit.py` | `ci.keep_mergeable` in `_PROTECTED_KEYS`. |
| `agentflow/tests/bin/gh` | `isDraft` and `headRefName` in `pr view`, if not already there. |
| `agentflow/tests/test_pr_sync.py` (new) | The rule module's unit tests and the end-to-end cases (Testing Strategy). |
| Docs | `CLAUDE.md` (the `ci_lane.py` paragraph, a `pr_sync` line, the command list, and the permission paragraph: `agentflow sync-prs` joins `run \| resume \| queue` as a place where the runner may commit and push), `ARCHITECTURES.md` (§5 module table, §6 run lifecycle), playbook §8 (a "Keeping ready PRs mergeable" subsection beside "Auto-merge"), §9 (the queue's pass), §10 and §14, `CHANGELOG.md`. |

`retro.py` and `ask_run.py` don't change: their records stay never-resumed.

## Design

### Config (the key ships with all four obligations)

| Key | Default | Settings | `validate` | Notes |
|---|---|---|---|---|
| `ci.keep_mergeable` | `[]` | `_PROTECTED_KEYS` entry, never a `USER_KEYS` entry | Must be a list of strings (error otherwise). A lane the pack's `lanes` doesn't define is a warning. A listed lane whose pipeline has no `finish` step with a `sync:` sub-step is a warning (its conflicts could only stop for a person). | The lanes whose finished runs' ready PRs `sync-prs` keeps mergeable. |

`ci` is a workflow key (`layers.WORKFLOW_KEYS`), so a pack with its own `ci:` block replaces the default one: the
code reads the key with `.get` and treats a missing one as `[]`. Neither this repository's pack nor the fixture
packs need an edit for the feature to stay off. The key gets a `test_config_edit.py` case and a playbook §14 line.
`ci.sync_rounds`, `ci.fix_rounds`, `ci.rerun_rounds`, `ci.timeout_min`, `ci.appear_min` and `ci.poll_s` are reused
with their current meaning; no other key is added.

### One pass (`agentflow sync-prs`)

1. With `ci.keep_mergeable` empty: print one line and exit 0, creating nothing.
2. Take the repository's pass lock (a file in the state dir, as `retro._creating` does). If another pass holds it,
   print that and exit 0. Inside a run (`AGENTFLOW_RUN` set) the command is refused with exit 2.
3. List the candidates (`pr_sync.candidates`): runs in the runs dir that are not archived, whose status is `done`,
   whose lane is listed, whose events have a `pr_marked_ready`, and no `pr_merged`. The PR is the url of the run's
   last `pr_opened`. Order: oldest `pr_opened` first.
4. For each candidate, in order, and only while no `pr_sync` record of this repository is live:
   - If the PR has a `pr_sync` record that is waiting on a person, skip it (`waiting`): the person's answer decides.
   - Read GitHub once (`gitops.pr_merge_state`, retried while `UNKNOWN` up to `sync_lane.MERGEABLE_TRIES`), with
     `isDraft` and `headRefName`.
   - `pr_sync.verdict` takes the first row that holds:

| Condition | Verdict |
|---|---|
| `state` is `MERGED` or `CLOSED` | skip `closed` |
| `isDraft` | skip `draft` |
| `headRefName` isn't the run's `state.branch` | skip `branch` |
| GitHub's head isn't `last_pushed` (the latest sha of the run's `pr_updated`, `pr_opened`, `ci_round`, `base_synced`, `auto_merge_synced` events and of this PR's `pr_sync` records' `pr_synced` events) | skip `head_moved` |
| the PR's latest `pr_sync` record ended `cancelled` by a `reject` (`pr_sync.declined`; an ordinary `cancel` doesn't count) | skip `declined` (o1) |
| `mergeable` is `CONFLICTING` or `merge_state` is `DIRTY` | **sync** |
| `UNKNOWN` after the retries, or a `gh` read failure | skip `unknown` |
| anything else (`BEHIND`, `CLEAN`, `BLOCKED`, `UNSTABLE`, …) | skip `mergeable` (nothing to do) |

   - A skip creates no record. It is printed (one line per PR, or `--json`) and written, with the time and the
     detail, to `<state dir>/pr_sync/last_pass.json` through `safeio`, so `status` can show the last verdict of
     each PR. This is the "recorded reason" of q2.
   - A sync creates one `pr_sync` record and runs it to its end (below) before the next candidate.
5. `--dry-run` reads GitHub and prints each verdict, and creates no record, worktree or file.

A pass makes at most one record per candidate, and re-reads GitHub for each one, so a PR the previous sync's merge
made conflicting is seen in the same pass if it comes later, or in the next pass.

### The `pr_sync` record

`Run.create(cfg, repo, "pr_sync", {"source_run": <id>, "url": <url>}, engine_pipeline=True)`. It is an engine
pipeline (no phases of the workflow, never a lane), but unlike `retro` and `ask` it can be approved, rejected and
retried, and it holds a `{slot}`.

1. Before an agent session or gate set, it waits for a machine-wide slot past `workspace.max_active_runs`
   (`run_cap`) and honours the usage governor (`governor`), as a lane run does.
2. The worktree: `gitops.fetch_remote_branch` for the PR's branch, check that `origin/<branch>` is `last_pushed`
   (otherwise end the record `done` with `pr_sync_skipped` `head_moved`), then `gitops.add_detached_worktree` at
   that sha under the state dir's worktrees root, named by the record's id. The record emits `run_updated` with
   `branch` (the PR's branch, used for the push), `worktree` and `base_sha` (the PR head). No backlog claim, no
   issue status, no graph pin.
3. The pipeline's steps come from the source run's lane: its `ship` phase's `finish` step (for the `sync:`
   sub-step and the `sync_conflicts.md` prompt) and its `ci` step (for the `fix:` sub-step). If the lane has no
   `finish` step with a `sync:` sub-step, the record stops `blocked` with no session, as `_merge_sync` does.
4. The loop (the shared helpers, q7):
   1. `sync_and_push` with the `finish` step at the full gate tier: the same `_human_only` rule sends the `finish`
      step's `human_paths` and forbidden-path conflicts (raised `human_only`: the resolver never takes them), and
      conflicts with no markers, to a person; a security-path conflict goes to the session and is recorded (issue #198); the vuln
      probe runs before the push in a vuln lane's PR; the runner pushes by sha. On success emit
      `pr_synced` (key, sha, round, reason `conflicts`).
   2. A push git refuses because the branch moved (non-fast-forward): emit `pr_sync_skipped` `head_moved` and end
      the record `done`. Any other push failure is the existing `blocked` stop.
   3. The CI loop: `ci_watching`, the wait, fix sessions up to `ci.fix_rounds` and reruns up to
      `ci.rerun_rounds`, each fix pushed by the runner, then `ci_failed` (q9). The fix and rerun budgets are per
      record; `ci.timeout_min` and `ci.appear_min` restart for each pushed head.
   4. On a pass: re-read GitHub. Mergeable (not `CONFLICTING`/`DIRTY`, head equal to the pushed sha): emit
      `pr_sync_finished` (outcome `ok`, sha) and end the record `done`. Still conflicting (the base moved during
      the sync): that sync counts as failed; if the PR's failed syncs in a row are below `ci.sync_rounds`, go back
      to step 1; otherwise stop `blocked` ("still conflicts with `origin/<fork_from>` after N syncs").
5. The record ends with its worktree removed (`gitops.remove_worktree`), whether it ended `done`, `failed` or
   `cancelled`. A stop keeps the worktree until the record ends, so `retry` and `approve` continue in it.

Interrupts and errors end the record as `retro` does: an exception is `run_failed`, an interrupt is
`run_cancelled`, and the pass lock is released.

### Counting rounds (q8)

`pr_sync.failed_in_a_row` reads every `pr_sync` record of the same source run, in order, and counts failed syncs
since the latest of: a `pr_sync_finished` with outcome `ok`, or a `hitl_approved` on a `pr_sync` record of that PR.
A failed sync is a `pr_synced` that wasn't followed by an `ok` (the PR still conflicted, or CI or the merge gates
failed). Reaching `ci.sync_rounds` stops the record `blocked` before another session. `auto_merge_synced` is never
counted here, and `pr_synced` is never counted by `_merge_syncs`.

### Stops and the inbox

A `pr_sync` stop is an ordinary stop of the record (`blocked`, `ci_failed`, the sync session's own stops). It shows
in `inbox`, `status`, `agents` and the dashboard with the source run's id and the PR url.

- `approve`: earns fresh rounds (q8) and continues the record, in the foreground or with `--detach`, like a lane
  run. Continuing a `pr_sync` record calls `pr_sync_run`, never `pipeline.advance`.
- `retry`: continues the record from the stopped point, with the same rounds.
- `reject`: the person takes the PR. It ends the record `cancelled` with the reason, and later passes skip that PR
  as `declined` (o1) while its GitHub head is still the sha the runner pushed last; once a person pushes, it is
  `head_moved` anyway, so in practice the PR is never synced again.

The resolver (`autonomy.py`) doesn't take `pr_sync` stops: a sync that already failed after its rounds is for a
person.

### The queue (q1, q10)

`agentflow queue`, once per tick, after the retro check and before starting modules: when `ci.keep_mergeable` names
a lane and no pass holds the lock, it starts one `agentflow sync-prs` pass in the background (as it starts feature
runs) and logs one line. The queue never waits for the pass (o2): a pass can take as long as one CI run per
conflicting PR, and the queue's module throughput doesn't depend on CI latency. It does not run inline the way
`_retro_if_due` runs the retro. The repository's pass lock stops a second pass. A pass that fails says so and never
stops the queue. The pass counts toward `workspace.max_active_runs` through its record, not toward the queue's
`--max-parallel`.

### Notifications (o3)

A `pr_sync` record calls `hitl.notify_run` only on its stops (needs a decision, parked, reminders), like any run. A
successful sync is quiet: it shows in `status`, the record's card and `last_pass.json`. With several live runs a
sync can follow every merge, and a notice per success would be noise for an action that needs nothing from the
person.

### Shared code with auto-merge (q7)

`run_ci`'s wait-fix-rerun loop and `_merge_sync`'s "sync then wait" are extracted into `CILane` helpers that take
the key, the url, and the event name to record (`auto_merge_synced` or `pr_synced`). The `ci` step calls them with
its current events and caps, so its behaviour and its events are unchanged; `test_ci.py` and `test_auto_merge.py`
pass unchanged. `_pushed_sha()` reads `pr_synced` too, so a record's CI verdict is read for the sha it pushed.

## Code Style

Follow the existing split of a pure rule module beside the code that acts on it (`auto_merge.py` + `ci_lane.py`,
`route.py` + `route_lane.py`). For example:

```python
SKIP_REASONS = ("closed", "draft", "branch", "head_moved", "declined", "unknown", "mergeable", "waiting")


def verdict(state: MergeState, branch: str, pushed: str, declined: bool = False) -> Verdict:
    """The first row of the pass table that holds: `sync` only for a conflicting PR the runner pushed last."""
    if state.state in ("MERGED", "CLOSED"):
        return Verdict("skip", "closed", state.state)
    if state.draft:
        return Verdict("skip", "draft")
    if state.branch != branch:
        return Verdict("skip", "branch", state.branch)
    if state.head != pushed:
        return Verdict("skip", "head_moved", state.head)
    if declined:
        return Verdict("skip", "declined")
    if state.mergeable == "CONFLICTING" or state.merge_state == "DIRTY":
        return Verdict("sync", "conflicts")
    ...
```

Docstrings say what a function decides and why, in plain sentences, as in `ci_lane.py`.

## Testing Strategy

pytest, in `agentflow/tests/`. No real model or GitHub: `fake_agent.py` scripts the sync and fix sessions, and
`tests/bin/gh` scripts `pr view` (`mergeable`, `mergeStateStatus`, `headRefOid`, `headRefName`, `isDraft`, `state`)
and `pr checks`.

Unit tests of `pr_sync.py` (no git, no `gh`): each verdict row and reason; `candidates` (status, lane, ready,
merged, archived, order); `last_pushed` across a run and its records; `failed_in_a_row` with an `ok` and with an
approval in between.

End to end (`test_pr_sync.py`, on the `python` fixture pack with `ci.keep_mergeable` set in the test's copy, a
finished run made by the existing helpers):
- `ci.keep_mergeable: []`: `sync-prs` creates nothing and makes no `gh` call; the queue starts no pass.
- Lane listed, PR `CONFLICTING`: a `pr_sync` record syncs, pushes (by sha, not forced), waits for CI, and ends
  `done`; the source run's `events.jsonl` is byte-identical; the worktree is removed.
- `BEHIND`, `CLEAN`, `MERGED`, `CLOSED`, draft, other branch, lane not listed: no record, no push, each reason
  printed and in `last_pass.json`.
- GitHub's head isn't the last pushed sha: `head_moved`, no record. The branch moves between the check and the push:
  the push is refused and the record ends `done` with `pr_sync_skipped` `head_moved`.
- Conflicts on a security or protected path, and with no markers: a person's stop, no push.
- CI fails after the push: a fix session, its commit pushed by the runner; still failing after `ci.fix_rounds`:
  `ci_failed`.
- Still conflicting after `ci.sync_rounds` failed syncs in a row (across two passes): `blocked`. An `ok` sync in
  between resets the count; an `approve` earns fresh rounds and continues the record.
- `retry` and `reject` on a `pr_sync` stop work; `retro` and `ask` records are still refused. After a `reject`, the
  next pass skips the PR as `declined` (no record, no push, in `last_pass.json`) while its head is the last pushed
  sha, and as `head_moved` once a person has pushed.
- A pass in the queue is started in the background: the tick doesn't wait for it, a second pass is stopped by the
  lock, and a failed pass doesn't stop the queue. A successful sync calls no `notify_run`; a stop does.
- A second pass while one holds the lock creates nothing. `sync-prs` inside a run is refused.
- An auto-merge lane's run that ended with `auto_merge_skipped` (`base_moving`) is a candidate; `auto_merge_synced`
  and `pr_synced` are counted apart.
- `validate`: a non-list, an unknown lane, a lane with no `finish` `sync:`. `test_config_edit.py`:
  `ci.keep_mergeable` can't be changed from the Settings page.
- The existing `test_ci.py`, `test_auto_merge.py`, `test_retro.py` and the explain golden tests pass unchanged.

## Boundaries

- **Always:** make every `git push` and `gh` call in the runner; push by sha, never forced; re-read GitHub before
  each sync; keep the golden `explain` files byte-identical; ship the config key with its four obligations; run
  `ruff` and `validate`.
- **Ask first (a human decides):** turning `ci.keep_mergeable` on in this repository; syncing `BEHIND` PRs; syncing
  on top of a person's commits; any change to who may call `gh` or push.
- **Never:** merge a PR here; push on top of a commit the runner didn't push; reopen or change the finished run's
  state or events; let an agent commit, push or call `gh`; let the resolver take a `pr_sync` stop; make
  `ci.keep_mergeable` a user key or a Settings field; edit `.agentflow/**` in a run.

This change touches `state.py` and `hitl.py` (who may be approved) and widens when the runner pushes (after a run
has ended). None of its files is on the security overlay's path list, but plan and review it with
`security-and-hardening` and the `security-auditor` agent all the same.

## Success Criteria

- Acceptance criteria 1–5 hold, each with a test from the list above.
- The full suite, `uvx ruff@0.17.4 check .`, `bin/agentflow validate` (0 warnings) and `test_portability.py` pass.
- `git diff main -- agentflow/tests/fixtures/explain/` is empty.
- CLAUDE.md's permission paragraph names `agentflow sync-prs`, and `CHANGELOG.md` has the entry.

## Out of Scope (Deferred)

- Syncing `BEHIND` PRs, or only when branch protection requires up-to-date branches (q5: reruns CI on every move).
- Syncing in parallel (q10: one at a time per repository).
- A dashboard view of `last_pass.json` beyond the record cards; a PR comment on each sync.
- A `signals.py` family for these syncs (for example `prs_kept_mergeable`).
- Merging and waiting for reviews: they stay with `ci.auto_merge` (issue).

## Open Questions

None.

**Resolved (2026-12-04, each as recommended)**

- **o1 — Reject of a `pr_sync` stop.** A: the person takes the PR; the record ends `cancelled` and later passes
  skip it as `declined` while its head is the last pushed sha (pass table, "Stops and the inbox", acceptance
  criterion 3, Testing Strategy). B would recreate the record, and the paid sync session and stop, on the next
  queue tick.
- **o2 — The queue and its pass.** A: the queue starts the pass in the background and never waits; the pass lock
  stops a second one ("The queue", Testing Strategy).
- **o3 — Notifications.** A: a `pr_sync` record notifies only on its stops; a successful sync is quiet
  ("Notifications (o3)", Testing Strategy).
