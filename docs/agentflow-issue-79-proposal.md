# Proposal: auto-merge the pull request when every pipeline passes, for the lanes `ci.auto_merge` lists

Status: proposed

**Depends on:** none

Source: GitHub issue #79 (settled in a grilling session), plus the run's answers to four follow-up questions (q1–q4,
recorded under "Decided behaviour" below). This proposal is the spec. Every claim about today's code was checked on
the branch at `7d5492d`.

## Objective

Today a run ends with its pull request marked ready, and a person merges it. For low-risk lanes (a Dependabot
upgrade, a small bug fix) that last click is the only thing left once CI is green, and the run's Backlog item, claim
and issue all wait on it.

This change adds an opt-in setting, `ci.auto_merge` (a list of lanes, default `[]`). For a lane it lists, the `ship`
phase's existing `ci` step merges the run's pull request itself once every check has passed on the current base, the
run is eligible, and GitHub reports the PR clean. With the list empty nothing changes.

**User:** a maintainer who runs agentflow unattended (the queue, the Backlog) and wants trusted lanes to land
without a click, while every risky run still ends ready for review.

**The one hard rule:** the runner never merges a PR that has conflicts or that CI didn't pass on the exact head and
base being merged. It resolves conflicts first through the existing `sync` path, pushes, waits for CI on the new
head, and merges only after that head passes.

### Today (checked on the branch)

1. `finish` (`feature_lane.py:1366`) brings `origin/<fork_from>` in with `SyncLane.run_sync` (`sync_lane.py:85`),
   opens or updates the PR, then `SyncLane.confirm_mergeable` (`sync_lane.py:289`) re-syncs up to `ci.sync_rounds`
   times while GitHub calls the PR `CONFLICTING`, then stops `blocked`.
2. `ci` (`CILane.run_ci`, `ci_lane.py:91`) polls `gh pr checks` (`_wait`), runs fix rounds (`_fix`, `_push`) and
   reruns, runs the vuln dependency review (`vuln.review_dependencies`) on a pass, then `_ready` (`ci_lane.py:339`)
   refreshes the PR body, runs `gh pr ready`, emits `pr_marked_ready` and finishes the step. Its docstring says
   "Never merge", and no part of the engine runs `gh pr merge`.
3. `gitops.pr_mergeable` (`gitops.py:149`) already asks for `mergeable,mergeStateStatus` but returns only
   `mergeable`.
4. Agents can never call `gh` (`agents.RUNNER_ONLY_DENY`, `agents.py:1020`), so the merge is a runner call by
   construction.
5. After a merge lands on `origin/<fork_from>`, `claim_sync.release_merged` (`claim_sync.py:400`) releases the
   claims of merged items, and the Backlog's Done column reads `finished.MERGED` evidence.
6. The `ship` phase's `sync:` sub-step (prompt `sync_conflicts.md`) belongs to the `finish` step
   (`defaults/config.yaml:358`); the `ci` step has only a `fix:` sub-step.

### Decided behaviour (not up for change in this proposal)

From the issue:
- Two keys, `ci.auto_merge` (protected) and `ci.merge_method` (editable). See Config.
- The merge happens inside the existing `ci` step, after `_ready`. No new step: the golden `explain` files stay
  byte-identical.
- The eligibility rules, the pre-merge checks, the merge call, the after-merge steps and the skip reasons below.
- Out of scope: an observe mode, a route-size cap (`ci.auto_merge_max_route`), and waiting for a required review.

From the follow-up answers:
- **q1, merge commit message:** for `squash` and `merge`, the runner passes `--subject "<PR title> (#<n>)"` and a
  `--body` made of `project.commit_trailer` and nothing else from the PR, so no trailer from the run's commits is
  copied in. `rebase` passes neither: the run's own commits already carry the trailer.
- **q2, end status:** a merged run ends `done`, as today. `pr_merged` is the only new record of the merge. The claim
  is released right away through `claim_sync.release_merged(cfg, repo, fetch=True)`, and the Backlog's Done column
  comes from the existing `finished.MERGED` evidence. No new terminal status.
- **q3, CI budgets after a pre-merge sync:** `ci.fix_rounds` and `ci.rerun_rounds` are shared across the whole `ci`
  step (they already count `ci_round` events since the last approval on the step, `_rounds`, `ci_lane.py:178`).
  `ci.timeout_min` and `ci.appear_min` restart for each pushed head, as each `_wait` call already does. The number of
  pre-merge syncs is capped by `ci.sync_rounds`.
- **q4, this repository's own pack and rules:** `ci.auto_merge` stays off here and in the fixture packs (turning it
  on is a separate reviewed commit by a person). The CLAUDE.md permission paragraph gains one clause: merging is
  allowed only for the lanes `ci.auto_merge` lists. The `ci` step's "Never merges" comment in
  `.agentflow/config.yaml` is updated to match. A run may never change `.agentflow/**`, so a person makes that pack
  comment edit outside a run (see Boundaries).

### Acceptance criteria

1. With `ci.auto_merge: []` (the default), nothing changes: no `gh pr merge` call, no new event, the existing suite
   passes, the golden `explain` files are byte-identical, and `ruff`, `validate` (0 warnings) and
   `test_portability.py` pass.
2. With the run's lane listed, an eligible run whose PR passes every check on the current base with no conflicts
   ends `done`, merged, with `pr_merged` (url, sha, method) recorded, its claim released, its remote branch deleted,
   one PR comment, one notification and the `auto_merged` signal.
3. A PR with conflicts is never merged before the runner has resolved them, pushed, and seen CI pass on the new
   head. Conflicts it can't resolve within `ci.sync_rounds` stop the run `blocked`, unmerged.
4. Every skip ends the run `done` with the PR ready for review and one `auto_merge_skipped` event that names its
   reason.
5. Any merge failure other than a moved head is a `merge_failed` stop that the resolver never takes; a person's
   `approve` retries the merge once, behind the same checks.

## Tech Stack

Python 3.12+, stdlib plus `pyyaml>=6` (no new dependency). The `gh` CLI, called by the runner only, through
`gitops._gh`. Tests use `fake_agent.py` and the fake `tests/bin/gh`.

## Commands

```bash
# while working: the files this change touches
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ci.py agentflow/tests/test_auto_merge.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py agentflow/tests/test_doctor.py agentflow/tests/test_signals.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_packaging.py --import-mode=prepend -q

# before finishing
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q   # 25-60 min
uvx ruff@0.17.4 check .                       # must print "All checks passed!"
bin/agentflow validate                        # must print "0 warnings"
git diff --exit-code agentflow/tests/fixtures/explain/   # the golden files are untouched
```

## Project Structure

| File | Change |
|---|---|
| `agentflow/auto_merge.py` (new) | The pure rule module: `eligibility(cfg, events, lane, ...) -> str \| None` (the skip reason, `""` for eligible, `None` when the lane isn't listed), `pre_merge(merge_state, base_contained) -> Action`, `merge_args(method, url, sha, title, number, trailer) -> list[str]`, the reason constants and `HUMAN_OVERRIDE_STOPS`. Reads no file, no clock, no `gh`. |
| `agentflow/ci_lane.py` | `run_ci` calls a new `_auto_merge` after a pass, in place of finishing in `_ready`. The pre-merge sync, the merge, the after-merge steps, the re-entry after an approved `merge_failed`. The docstring's "Never merge" is reworded. |
| `agentflow/sync_lane.py` | `confirm_mergeable`'s sync-and-push body is factored into one helper the `ci` step reuses (`sync_and_push`), so both paths keep the same rules. No behaviour change for `finish`. |
| `agentflow/gitops.py` | `pr_merge_state(worktree, url) -> MergeState` (`mergeable`, `merge_state`, `head`, `title`, `number`, `state`), with `pr_mergeable` delegating to it; `pr_merge(worktree, args)`; `pr_comment(worktree, url, body)`; `delete_remote_branch(worktree, branch)`; `base_contained(worktree, target, sha) -> bool` (fetch `origin/<fork_from>`, then `merge-base --is-ancestor`). |
| `agentflow/config.py` | The two keys in the known `ci` keys, their `validate` checks, `merge_failed` in `NEVER_RESOLVED`. |
| `agentflow/defaults/config.yaml` | `ci.auto_merge: []`, `ci.merge_method: squash`. |
| `agentflow/config_edit.py` | `ci.auto_merge` in `_PROTECTED_KEYS`; a `ci.merge_method` choice field in the CI section. |
| `agentflow/doctor.py` | The repository merge-settings check (one read-only `gh api repos/{owner}/{repo}`) and its line in the module docstring's list of commands. |
| `agentflow/signals.py` | `auto_merged` (`higher`, no parameter) and `auto_merge_skipped` (`lower`, parameter: a reason) in `FAMILIES`; `auto_merge_skipped` in `COUNT_FAMILIES`. |
| `agentflow/tests/bin/gh` | `pr merge` (recording argv, scripted refusals), `mergeStateStatus`/`headRefOid`/`title`/`number`/`state` in `pr view`, `pr comment`, `api repos/{owner}/{repo}` merge settings. |
| `agentflow/tests/test_auto_merge.py` (new) | The rule module's unit tests and the end-to-end cases (Testing Strategy). |
| Docs | `CLAUDE.md` (the `ci_lane.py` and `guards.py` paragraphs, the permission paragraph per q4, the `doctor` command list), `ARCHITECTURES.md` (§6, and the two other "never merges" lines at the HITL and Git rows), playbook §10, §14 and a short auto-merge subsection under §8, `CHANGELOG.md`. |

`retro.py` doesn't change: a retro isn't a lane and never reaches a `ci` step.

## Design

### Config (each key ships with all four obligations)

| Key | Default | Settings | `validate` | Notes |
|---|---|---|---|---|
| `ci.auto_merge` | `[]` | `_PROTECTED_KEYS` entry, never a `USER_KEYS` entry | Must be a list of strings (error otherwise). A lane the pack's `lanes` doesn't define is a warning. | The lanes whose runs may auto-merge, e.g. `[vuln, bug]`. Turning it on takes a reviewed commit to `.agentflow/config.yaml`. |
| `ci.merge_method` | `squash` | A choice field (`merge`, `squash`, `rebase`) in the CI section | Any other value is an error. | When `ci.auto_merge` isn't empty, `doctor` warns if the repository disallows the method. |

`ci` is a workflow key (`layers.WORKFLOW_KEYS`), so a pack that writes its own `ci:` block, like this repository's
and the `python` fixture pack, replaces the default one: the code reads both keys with `.get` and treats a missing
`auto_merge` as `[]` and a missing `merge_method` as `squash`. Neither pack needs an edit for the feature to stay
off. Each key gets a `test_config_edit.py` case and a playbook §14 line.

### Where it sits in `run_ci`

On a pass (after the dependency review, unchanged), the step calls `_ready` as today, which emits `pr_marked_ready`
only the first time; on a later pass (after a pre-merge sync) it refreshes the PR body only. Then:

1. If the run's lane isn't in `ci.auto_merge`, the step finishes as today ("ready for review"), with no new event.
2. Otherwise `_auto_merge` checks eligibility, then GitHub's merge state, then merges or skips. A skip emits
   `auto_merge_skipped` (reason, detail) and finishes the step as today. A pre-merge sync that pushes goes back to
   the top of the `run_ci` loop (`ci_watching`, `_wait`, fix rounds included).
3. The step emits `step_finished` once, after the merge or the skip.

Re-entry: today `run_ci` returns `done` at once when `pr_marked_ready` is in the events. With the lane listed, it
does so only when a `pr_merged` or an `auto_merge_skipped` follows the latest `pr_marked_ready`; otherwise (a stop
after the PR was marked ready: a sync stop, a `merge_failed`, a pause) it goes back to the wait loop, so the merge is
never attempted on a verdict older than the current re-entry.

### Eligibility (`auto_merge.eligibility`, pure)

Read from the run's events, the lane and the head about to be merged. The first failing row gives the reason.

| Condition | Skip reason |
|---|---|
| The run's lane is in `ci.auto_merge` | none: the feature is off for this lane, no event |
| Every check passed or was skipped on `_pushed_sha()` | none: the existing CI flow, no merge |
| In a vuln run, the dependency review is clean | none: the existing `new_advisory` / `dependency_review_failed` stops |
| The run isn't paused, cancelled or waiting on a person (`run.refresh()` just before the merge) | none: no merge |
| The latest `conformance_checked` has `passed: true`, whatever `policy.enforce` says (a miss under `enforce: report` still skips; no `conformance_checked` at all also skips) | `conformance` |
| `overlays.security_path(cfg, ctx)` doesn't hold on the head about to be merged; an unknown answer counts as holding (as `approval_ramp`'s `no_security_overlay` does) | `security_path` |
| A vuln run changed nothing outside `vuln.dependency_files` (`vuln.code_change_paths` over the paths changed from the merge base to the head) | `vuln_code_change` |
| No person accepted a failed check in the run: no `hitl_approved` of a stop whose kind is `new_advisory`, `dependency_review_failed` or `conformance_failed`, and no `constraint_approved`. Ordinary approvals don't count (a spec or plan approval, an answered question, fresh CI rounds after `ci_failed`). | `human_override` |

The issue's "`enforce: warn`" is `report` in the code (`conformance.py:388`); the rule is the same.

### Before the merge

`gitops.pr_merge_state` reads `mergeable`, `mergeStateStatus`, `headRefOid`, `title`, `number` and `state` in one
`gh pr view`, retried while `UNKNOWN` up to `sync_lane.MERGEABLE_TRIES` times. `gitops.base_contained` fetches
`origin/<fork_from>` and asks whether its tip is an ancestor of `_pushed_sha()`.

0. **`state` is `MERGED` or `CLOSED`** (a person merged or closed the PR while CI ran): make no merge call and no
   sync. Skip with `closed` (detail: `MERGED` or `CLOSED`); for a `MERGED` PR also run
   `claim_sync.release_merged(cfg, repo, fetch=True)`, and the Backlog's Done comes from the existing
   `finished.MERGED` evidence. The run ends `done`, with no `pr_merged`, branch deletion, PR comment or merge
   notification, because the runner didn't merge (q6).
1. **Conflicts (`CONFLICTING` or `DIRTY`): never merge.** Run the shared `sync_and_push` with the `ship` phase's
   `finish` step (its `sync:` sub-step, at the full gate tier, as `confirm_mergeable` does): conflicts on security or
   protected paths, or with no conflict markers, go to a person exactly as today; `probe_before_push` runs in a vuln
   run; the runner pushes, emits `auto_merge_synced` (key, sha, round, reason `conflicts`), and goes back to the wait
   loop. After `ci.sync_rounds` syncs the run stops `blocked`, as `confirm_mergeable` does, and the PR stays
   unmerged. If the lane has no `finish` step with a `sync:` sub-step, the conflict stops `blocked` with no session.
2. **The PR must contain the current base tip.** If `base_contained` is false, whether or not GitHub says `BEHIND`,
   run the same sync (no conflicts expected), push, emit `auto_merge_synced` with reason `base_moved`, and wait for
   CI again. After `ci.sync_rounds` of these, skip with `base_moving`.
3. **`BLOCKED`** (a required review, or a required check GitHub still waits on): skip with `blocked`.
4. **`UNSTABLE`:** skip with `unstable`. **`UNKNOWN`** after `MERGEABLE_TRIES`, or a `gh` read failure: skip with
   `unknown`.
5. **`CLEAN`** (or `HAS_HOOKS`) and `MERGEABLE`, with GitHub's head equal to `_pushed_sha()`: merge.

`_pushed_sha()` also reads `auto_merge_synced` events, so CI's verdict is always read for the sha the runner pushed
last. Syncs are counted from `auto_merge_synced` events since the last `hitl_approved` on the step.

### The merge

`auto_merge.merge_args` builds, and `gitops.pr_merge` runs:

```
gh pr merge <url> --<ci.merge_method> --match-head-commit <_pushed_sha()> [--subject "<title> (#<n>)" --body "<commit_trailer>"]
```

never `--admin`, never `--auto`, never `--delete-branch`. The subject and body are passed for `squash` and `merge`
only (q1). The title is GitHub's PR title, passed as one argv element (no shell), so its text needs no escaping.

- **The head moved** (GitHub refuses, and a fresh `pr_merge_state` shows a head other than `_pushed_sha()`): emit
  `auto_merge_refused` (head), then skip with `head_moved` (detail: the head GitHub now shows); the run ends `done`
  with the PR left ready for review and unmerged, and whoever pushed takes it from there (q5). The step never goes
  back to the wait loop for this: the next merge would stay pinned to `_pushed_sha()`, which GitHub's head can't
  return to, and a foreign commit never passed the runner's conformance audit or guards. Never merge on the stale
  pass.
- **Any other failure** (a disallowed method, permissions, an outage): a `merge_failed` stop, added to
  `config.NEVER_RESOLVED`, so the resolver never retries a merge on its own. A person's `approve` re-enters the step,
  which waits for CI once more (one poll on an unchanged head), re-checks eligibility and the merge state, and tries
  the merge once; a second failure is a new `merge_failed` stop.

### After the merge

In this order, none of them a stop:
1. Emit `pr_merged` (url, sha, method, key).
2. `claim_sync.release_merged(cfg, repo, fetch=True)` (q2).
3. `gitops.delete_remote_branch`: `git push origin --delete <branch>`, only after `pr_merged`. A failure emits
   `branch_delete_failed`. The local worktree is cleaned up as today, when the run ends or is archived.
4. `notify_run`: "merged `<url>` at `<sha>` (`<method>`)".
5. `gitops.pr_comment`: "Merged by agentflow run `<id>` after CI passed on `<sha>`". A failure emits
   `pr_comment_failed`.
6. The step finishes ("merged: `<url>`"), and the run ends `done`. `issue_status.release` runs at the run's end as
   today; GitHub closes the issue itself through the PR's link.

`signals.py` counts `pr_merged` as `auto_merged` and each `auto_merge_skipped` as `auto_merge_skipped:<reason>`.
The dashboard shows the merge from the `pr_merged` event in the run's activity, with no new status (q2).

### `doctor`

When `ci.auto_merge` isn't empty and `gh` is on `PATH`, one read-only `gh api repos/{owner}/{repo}` call reads
`allow_merge_commit`, `allow_squash_merge` and `allow_rebase_merge`, and `doctor` warns when the configured method is
disallowed. A failed call is a warning that names it, never an error. The list of commands `doctor` runs (its module
docstring and CLAUDE.md) gains this call.

## Code Style

Follow the existing split of a pure rule module beside the lane mixin that acts on it (`route.py` + `route_lane.py`,
`approval_ramp.py`). For example:

```python
SKIP_REASONS = ("conformance", "security_path", "vuln_code_change", "human_override",
                "base_moving", "blocked", "unstable", "unknown", "head_moved", "closed")
HUMAN_OVERRIDE_STOPS = ("new_advisory", "dependency_review_failed", "conformance_failed")


def merge_args(method: str, url: str, sha: str, title: str, number: int, trailer: str) -> list[str]:
    """The `gh` argv of the merge: by method, pinned to the head CI passed on. Never `--admin` or `--auto`."""
    args = ["pr", "merge", url, f"--{method}", "--match-head-commit", sha]
    if method != "rebase":  # rebase keeps the run's own commits, which already end with the trailer
        args += ["--subject", f"{title} (#{number})", "--body", trailer]
    return args
```

Docstrings say what a function decides and why, in plain sentences, as in `ci_lane.py`.

## Testing Strategy

pytest, in `agentflow/tests/`. No real model or GitHub: `fake_agent.py` scripts the sync session, and
`tests/bin/gh` is extended for `pr merge` (argv recorded; scripted refusal by head or by error), `pr view`'s
`mergeStateStatus`, `headRefOid`, `title`, `number` and `state`, `pr comment`, and `api repos/{owner}/{repo}`.

Unit tests of `auto_merge.py` (no git, no `gh`): each eligibility row and reason, `human_override` versus ordinary
approvals, `merge_args` per method.

End to end (`test_auto_merge.py`, on the `python` fixture pack with `ci.auto_merge` set in the test's copy):
- `ci.auto_merge: []`: the PR is marked ready and there's no `pr merge` call.
- Lane listed, PR `CLEAN`: merged with `--match-head-commit` equal to the pushed sha and the q1 subject and body;
  `pr_merged`, the claim release, the branch deletion, the PR comment, the notification and the `auto_merged` signal.
  `--rebase` passes no subject or body.
- A lane that isn't listed isn't merged.
- `CONFLICTING`: a sync session resolves, the runner pushes, CI runs again, and only then is the PR merged; no
  `pr merge` call before the resolution.
- Conflicts unresolved after `sync_rounds`: the run stops `blocked`, never merged.
- Conflicts on a security or protected path: the run goes to a person, never merged.
- The base moved after CI passed: synced and CI run again before the merge; after `sync_rounds` of this, skip with
  `base_moving`.
- `BLOCKED`, `UNSTABLE`, `UNKNOWN`: each gives `auto_merge_skipped` with its reason, and the run ends ready.
- The head moved between the pass and the merge: GitHub refuses, `auto_merge_refused` then `auto_merge_skipped` with
  `head_moved`, no merge on the stale verdict, and the run ends `done` with the PR ready and unmerged (q5).
- The PR is `MERGED` or `CLOSED` before the merge: no `pr merge` call, `auto_merge_skipped` with `closed`; a merged PR
  also releases its claim; no `pr_merged`, branch deletion, PR comment or notification; the run ends `done` (q6).
- Any other `gh pr merge` failure: `merge_failed`; the resolver never resolves it; `approve` retries once.
- Skips: `security_path`, `conformance` (a miss under `enforce: report`), `vuln_code_change`, `human_override`.
- `validate`: a non-list or an unknown lane in `ci.auto_merge`, a bad `ci.merge_method`. `doctor` warns when the
  repository disallows the method, and makes no `gh api` call with the list empty.
- A failed branch deletion or PR comment is an event, not a stop.
- `test_config_edit.py`: `ci.auto_merge` can't be changed from the Settings page; `ci.merge_method` can, and only to
  the three values.
- `test_signals.py`: the two new families parse and count.
- The existing `test_ci.py`, `test_retro.py` and the explain golden tests pass unchanged.

## Boundaries

- **Always:** make every `gh` call in the runner; pin the merge with `--match-head-commit`; re-read the run's state
  just before the merge; keep the golden `explain` files byte-identical; ship each config key with its four
  obligations; run `ruff` and `validate`.
- **Ask first (a human decides):** turning `ci.auto_merge` on in this repository; adding an observe mode, a route cap
  or waiting for reviews; any change to `agents.RUNNER_ONLY_DENY` or to who may call `gh`.
- **Never:** merge with conflicts, on a head or base CI didn't pass on, with `--admin`, `--auto` or
  `--delete-branch`; let the resolver retry a merge; let an agent merge, push or call `gh`; make `ci.auto_merge` a
  user key or a Settings field; edit `.agentflow/**` in a run (the q4 pack comment edit is a person's, outside a run).

This change touches no file on the security overlay's path list, but it widens what the runner may do on `origin`
(merge to the base branch, delete a branch): plan and review it with `security-and-hardening` and the
`security-auditor` agent all the same.

## Success Criteria

- Acceptance criteria 1–5 hold, each with a test from the list above.
- The full suite, `uvx ruff@0.17.4 check .`, `bin/agentflow validate` (0 warnings) and `test_portability.py` pass.
- `git diff main -- agentflow/tests/fixtures/explain/` is empty.
- Every "never merges" statement listed under Project Structure reads "never merges unless `ci.auto_merge` names
  the run's lane", and `CHANGELOG.md` has the entry.

## Open Questions

None open.

**Resolved (2026-12-01, each as recommended)**

- **q5 — The head moved after GitHub refused the merge.** Skip with the new reason `head_moved` after the
  `auto_merge_refused` event; the run ends `done`, the PR left ready for review and unmerged (see "The merge",
  Testing Strategy; acceptance criterion 4 already covers it). This departs from the issue's "goes back to watching
  CI" on purpose: the merge is pinned to `_pushed_sha()`, so watching again can't end in a merge, and the foreign
  commit never passed the conformance audit or guards. Rejected: going back to the wait loop (ends as a `ci_failed`
  stop that doesn't name the cause) and a new `head_moved` stop kind.
- **q6 — The PR is already `MERGED` or `CLOSED` before the merge.** No merge call; skip with the new reason `closed`
  (detail `MERGED` or `CLOSED`); a merged PR also releases its claim through `release_merged`, and Done comes from
  `finished.MERGED`. The run ends `done`, with no `pr_merged`, branch deletion, comment or notification (see "Before
  the merge", row 0). Rejected: a `merge_failed` stop, and a split where a closed-unmerged PR stops the run.
