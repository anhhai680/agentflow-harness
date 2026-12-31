# Spec: Ship syncs as soon as a PR conflicts with its target — V1

Status: proposed

**Depends on:** none

Module `issue-339`, from GitHub issue #339. It is slice S2 of [`agentflow-ship-fail-fast.md`](agentflow-ship-fail-fast.md)
(approved), called "the parent spec" below. The slices before it, #337 and #338, are merged. #340 is a separate run.

The parent spec holds the evidence and the reasons. This spec holds what to build. **Where the two differ on S2, this one
wins**: a human answered five questions on its gaps (D10–D14). Line numbers are from `9bf182ac`.

In short:

- While the `ci` step waits, every poll first asks whether the PR conflicts with its target. If it does, the runner syncs and
  pushes at once, on all five integrations.
- Git answers first. The host's verdict is a second opinion, and counts only for the commit the runner pushed.
- The runner leaves a conflict it can't settle itself, or one past `ci.sync_rounds`. CI finishes, and the PR is marked ready
  with `conflicts: true`, a reason and a notification.
- Just before a PR is marked ready, the runner asks once more.
- On Azure Repos, builds that already started still count while the PR conflicts.

## Objective

A conflict that appears after CI started goes unnoticed today until CI ends: a median of 35 minutes and up to 87 since 15
December. In 7 of 12 cases the PR was then marked ready while it conflicted.

**Who benefits:** everyone who runs agentflow. A PR that reaches "ready for review" can be merged, or says why it can't.

**Done means:** the sync starts within two polls (`ci.poll_s`) of the conflict, and no PR is marked ready with an unreported
conflict.

## Current behaviour

- `_wait` (`agentflow/ci_lane.py:268`) asks about a conflict only when no check has been reported for `ci.appear_min` minutes
  (`:310`).
- `_conflict_sync` (`:767`) and `_moved_target_sync` (`:781`) share one count of `ci_synced` events, limited by
  `ci.sync_rounds`.
- `_ready` (`:569`) marks the PR ready without asking about a conflict, and sends no notification.
- `gitops.base_contained` (`agentflow/gitops.py:1466`) returns False both for a missing target and for a failed fetch.
- Azure's `checks` (`agentflow/forge_azure.py:630`) returns None for any conflicting PR.

## Design

### 1. The question each poll asks

It comes after the pause and cancel check and before anything else: before Azure builds are queued, GitLab's manual jobs are
looked at or a check is read. A `pr_sync` record skips it and keeps its own loop.

1. **Fetch** `origin/<fork_from>`. A failed fetch is no verdict: the poll goes on, and the next one asks again.
2. **Is the target in the pushed head?** Then there is no conflict, whatever the host says.
3. **Read the host once** (`pr_merge_state`: one read, no retry).
   - The PR isn't open, or its head isn't the commit the runner pushed last: no conflict check on this poll. Today's rules for
     such a head apply. This keeps the runner from syncing over a person's push.
   - The read failed: git decides alone.
4. **Ask git** with `git merge-tree --write-tree` on the pushed head and the target. It touches no work tree. The answer is kept
   while both commits stay the same.
5. Git **or** the host (`CONFLICTING`) sees a conflict: decide with the table in §2. Neither does: go on to the checks.

How `git merge-tree` is read:

| Result | Meaning |
|---|---|
| exit 0 | no conflict |
| exit 1 and the first line of output is a tree id | a conflict, in the files it lists |
| anything else: exit 1 without a tree id, another exit code, a timeout | git can't say, so the host decides alone. A git older than 2.38 always ends here |

The conflict goes before any verdict of the checks, a failed or a green one. A fix session that runs is never interrupted:
the first poll after it sees the conflict. In a fix round that waits for the other checks (`ci_early_lane.py:75`), a conflict
ends the wait, and the next poll syncs.

The wait for named checks (`_evidence`, `ci_lane.py:413`) asks the same question on each of its polls (D16).

### 2. Sync or leave

The first row that matches decides. The reason is the one recorded in §4.

| # | Case | Action | Reason |
|---|---|---|---|
| 1 | The pipeline's `finish` step has no `sync:` | leave | `no_sync` |
| 2 | The work tree's `HEAD` doesn't contain the pushed head, because the runner adopted a merge made on the host (`head_adopted`). Its push would be refused | leave | `head_moved` |
| 3 | A conflicted file is reserved for a person: `sync.human_paths`, or a path forbidden in this run | leave | `human_only` |
| 4 | A conflicted file has no conflict markers: a binary file, or one that a side deleted (D10) | leave | `no_markers` |
| 5 | Git can't name the files, and the files changed on both sides can't be listed either (D11) | leave | `unknown_files` |
| 6 | `ci.sync_rounds` conflict syncs were made since a person last approved a stop on this step | leave | `limit` |
| 7 | Anything else | sync | |

- **Rows 3 and 4 use the rules of `finish`'s sync**, so the watch never starts a sync that could only stop there:
  `_human_only` (`sync_lane.py:236`), plus `vuln.run_forbidden` in a vuln run. Markers are looked for in the merged tree that
  `git merge-tree` wrote. A file that can't be read there counts as having none.
- **The backlog file is left out of rows 3 and 4** in a pack with a `backlog` work source. The runner settles that file itself
  (`backlog_writes.bring_in`), although it is a forbidden path.
- **When git can't say but the host reports a conflict**, row 3 looks at the files that both sides changed since the merge
  base (`sync_baseline.both_sides`). Row 4 can't be judged then, so such a conflict may still end in today's `blocked` stop.
- **When git merges cleanly but the host reports a conflict** (`merge=union`), there is no conflicted file, so rows 3 to 5
  don't apply.
- **A merge that a stop left in the work tree is finished first.** When one is in progress and the PR conflicts, rows 3 to 5
  don't apply. A person may have just resolved those files.

**Sync** is today's `_conflict_sync`: `finish`'s sync with its session, gates, guards and vuln probe, a push, and
`ci_synced` with the reason `conflicts`. It ends an open hold first. A failed sync can still stop the run, as it does today.

**Leave** changes nothing in the watch: the checks are read as usual. Two cases follow:

- **No check appears for `ci.appear_min` minutes** and the last poll saw a conflict. The watch calls `_conflict_sync`, as
  today, so the run gets the same `blocked` stop as today, or today's sync. A stale host verdict on a head that already holds
  the target is no longer a conflict: the run then gets today's `ci_failed` stop.
- **A check fails.** `_moved_target_sync` still runs before any fix session, whether the conflict was left or not (D12). For
  a reserved file it ends in today's `human_only` stop, which names the files.

**The counts.** Conflict syncs and `base_moved` syncs are counted apart, by the `reason` of `ci_synced`, each up to
`ci.sync_rounds`. `round` counts within its own reason. One watch can so make 4 syncs by default instead of 2.

### 3. The last question before "ready"

The CI evidence and the dependency review can take long after the last poll. So `run_ci` asks the question of §1 again right
before `_ready`:

| Answer | What happens |
|---|---|
| no conflict | the PR is marked ready, as today |
| sync | `_conflict_sync`, then the watch starts again |
| leave | the PR is marked ready and flagged (§4) |
| the fetch failed | ask again every `ci.poll_s` for up to `ci.appear_min` minutes in all. A pause or a cancel ends the wait. Then mark the PR ready as today, and flag it with `unfetched` if the host reports a conflict (D14) |
| the host's head is not the pushed one | as today, and flag the PR with `head_moved` if the host reports a conflict |

When git can't say, this question reads an `UNKNOWN` host verdict again a few times, as `_merge_state` does today, because
nothing else would find the conflict.

### 4. How a left conflict is reported

- **Event:** `pr_marked_ready` gets `conflicts: true`, `conflict_reason` (a reason above) and `conflict_files` (at most 20
  names, empty when git can't name them). A PR without a conflict keeps the event it has today.
- **Step summary:** `ready for review, but it conflicts with origin/<target> (<reason in words>): <url>`. Every place that
  writes the "ready for review" summary uses it, a resumed step included.
- **Notification:** one `notify_run` message, for a flagged PR only, with the url and the reason in words (D13). It names no
  file, since a file name is text from the repository. In digest mode the digest's rules apply, so it may not be sent.
- **Activity:** the dashboard's line for the event (`activity.py:200`) says that the PR conflicts.

A lane in `ci.auto_merge` is flagged the same way, and then goes on to its own sync before the merge, which doesn't change.

The texts this module touches name the host with `repo_context.HOST_LABELS`. Today the conflict stop calls Azure Repos
"GitHub".

### 5. Azure Repos: `checks` while the PR conflicts

`checks` no longer returns None for every conflict. While the PR conflicts:

- It returns the builds and statuses as usual if **every** build policy that applies has a build that is proven to be for the
  PR's head, running or finished. The proof is the source commit in the build's `parameters`, as in the auto-merge.
- Otherwise it returns None. Azure starts no build for a conflicting PR, so the missing one would never come. An old green
  build must not count for a newer head.

This costs one more read per running build, and only during a conflict. Without a conflict nothing changes.

### 6. Where the code goes

`ci_lane.py` has 942 lines of its 1,000, and `gitops.py` may not grow past 1,801.

| File | Change |
|---|---|
| `agentflow/ci_conflict.py` | new, pure: the table of §2, the reasons and their words |
| `agentflow/ci_conflict_lane.py` | new mixin of `CILane`: the question, the last question, the flag and the notification. `_conflict_sync`, `_moved_target_sync` and `_syncs_conflicts` move here |
| `agentflow/merge_preview.py` | new: `git merge-tree`, the markers in its tree, and whether the target is in a commit (yes, no, or unknown after a failed fetch) |
| `agentflow/ci_lane.py` | calls the above in `_wait`, `_evidence`, `run_ci` and `_ready`; its module text |
| `agentflow/forge_azure.py`, `agentflow/azure_checks.py` | §5 |
| `agentflow/activity.py` | the event's line |
| `agentflow/defaults/config.yaml` | the comment of `ci.sync_rounds` |

`gitops.base_contained` stays for the auto-merge and `_moved_target_sync`. No forge method is added, and decisions stay out
of the forges.

### 7. Docs

- `docs/feature-map.md`, `ci-watch`: the check on every poll, the flag, and the new files. The id stays.
- `ARCHITECTURES.md`: §5 rows for the three new modules, and the conflict edge and one paragraph in §6.5.
- `docs/agentflow-playbook.md`: §8, how a conflict during the watch is handled and what a flagged PR means; the `ci_failed`
  row of the stop table (`:354`); §14, the `ci` line (`:1132`).
- `docs/specs/agentflow-ship-fail-fast.md`: one sentence in its S2 section that points here.
- `changelog.d/issue-339.md`: bullets under `### Changed` and `### Fixed`.

No prompt changes, so `pack_fix.py` needs no `Retired` entry.

## Settings page

No key is added, renamed or removed, and there is no switch.

- `ci.sync_rounds`: stays in the "CI" section as "Sync rounds", a whole number from 0, and belongs to the pack. When it is
  unset, the page shows the engine's 2, as today. Its help text is the comment beside the key. The engine default has none
  today and gets one: resolver sessions at `finish`, and in `ci` the limit for conflict syncs and, counted apart, for
  moved-target syncs.
- `ci.poll_s` and `ci.appear_min` keep their fields and get the uses above.

## Code style

The rule is pure and the mixin only gathers facts:

```python
@dataclass(frozen=True)
class Conflict:
    """A conflict that git or the host sees, with what decides about it."""

    files: tuple[str, ...] | None  # None: nobody can name them
    reserved: bool  # one of them is a person's
    unmarked: bool  # one of them has no conflict markers
    resuming: bool  # a merge a stop left is in the work tree


def leave_reason(conflict: Conflict, *, has_sync: bool, can_push: bool, used: int, limit: int) -> Reason | None:
    """Why the runner leaves the conflict; None to sync it now."""
```

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ci_conflict.py agentflow/tests/test_merge_preview.py agentflow/tests/test_ci_conflict_hosts.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ci.py agentflow/tests/test_ci_early_lane.py agentflow/tests/test_ci_evidence_lane.py agentflow/tests/test_auto_merge.py agentflow/tests/test_pr_sync.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_forge_azure.py agentflow/tests/test_azure_checks.py agentflow/tests/test_azure_lane.py agentflow/tests/test_azure_ci_run.py agentflow/tests/test_gitlab_ci_run.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py --import-mode=prepend -q
python3 .github/scripts/policy_checks.py --base origin/main --worktree --changelog
uvx ruff@0.17.4 check .
```

The full suite runs in CI only.

## Testing strategy

Tests come first, and none calls a real host.

- **`test_ci_conflict.py` (pure):** each row of §2, their order, `ci.sync_rounds: 0`, a merge in progress, and the words of
  every reason.
- **`test_merge_preview.py` (real git in throwaway repositories):** a clean merge; a text conflict; a binary file; a file one
  side deleted; `merge=union`; a commit git can't read (exit 1 without a tree id); a git that doesn't know `--write-tree`; a
  timeout; a file name with a newline or bytes that aren't UTF-8; a failed fetch against a missing target.
- **`test_ci_conflict_hosts.py`, once per integration** (as `test_ci_early_hosts.py` does, each on its own stand-in):
  1. a conflict appears while checks run: the sync starts within two polls;
  2. all checks passed and the PR conflicts: it is synced, not marked ready;
  3. a stale `CONFLICTING` from the host starts no sync, both when the target is in the head and when the host's head is
     an older one;
  4. a failed fetch starts no sync;
  5. past the limit: CI finishes, the PR is ready, and the event, the summary and the notification say so;
  6. a reserved file: the same, with `human_only`.
- **In the `ci` tests, on one host:** a conflict with a failed check beside it; during a hold (it ends once); in a settling
  fix round; during the wait for named checks; a conflict that appears after the last poll; the fetch that fails until
  `ci.appear_min` ends, with and without the host's conflict; a pause during that wait; no `sync:`; only the backlog file
  conflicts; a person pushed to the branch; an adopted head; a merged PR; a red check after a left conflict; the two counts;
  a resume after a stop with the merge in the tree; a PR without a conflict sends no notification.
- **Azure:** `test_checks_none_on_conflicts` changes: started builds are returned; a policy with no build, an expired one, or
  one whose build is for another commit gives None; malformed `parameters` give None.
- **Unchanged and still passing:** `pr_sync` starts no `ci_synced`, and the auto-merge keeps its sync and its count.

Some tests patch `SyncLane._mergeable` to fake a conflict (`test_ci.py:225`). They move to a real conflict or to
`pr_merge_state`. What they assert about stops and counts stays.

## Boundaries

- **Always:** check with git that the target is missing from the pushed head before a sync. Push only through the existing
  sync, with its gates, guards and vuln probe. Treat file names from git as untrusted text, and pass only full commit ids to
  git. Run git with the runner's hardened flags and a timeout.
- **Ask first:** a new `ci` key; a sync when the target moved without a conflict; a change to the sync loops of `pr_sync` or
  `ci.auto_merge`.
- **Never:** start a sync after a failed fetch or on a host verdict about another commit. Interrupt a session. Mark a PR ready
  before every check passed. Add a new kind of stop. Edit `agentflow/tests/fixtures/explain/*.txt`, `.agentflow/**`, the
  version or `CHANGELOG.md`.

## Success criteria

- [ ] 1. On each of the five integrations, the sync of a conflict that appears while checks run starts within two polls.
- [ ] 2. A stale host verdict or a failed fetch starts no sync.
- [ ] 3. No PR is marked ready while git or the host sees a conflict, unless a reason of §2 or §3 applies. Then
      `pr_marked_ready` has `conflicts: true` and the reason, and the step summary and the notification say so.
- [ ] 4. A conflict in a reserved file, in a file without markers, or in a pipeline with no `sync:` starts no conflict sync
      while CI has checks to report.
- [ ] 5. Conflict syncs and moved-target syncs each have their own `ci.sync_rounds`.
- [ ] 6. No new kind of stop exists. With no check at all, a left conflict ends in today's `blocked` stop.
- [ ] 7. On Azure Repos, CI that started before the conflict can finish, and a build for an older commit never counts.
- [ ] 8. `pr_sync`, the auto-merge's sync and a PR without a conflict behave as today, apart from one `git fetch` and at most
      one more host read per poll.
- [ ] 9. The scenarios of `test_ci_conflict_hosts.py` pass once per integration, the golden files are byte-identical, and the
      `portability`, `policy`, `changelog` and `lint` gates pass.

## Out of scope (deferred)

- Syncing when the target moved without a conflict: it would restart CI on every commit to the target.
- Conflicts after the PR is ready: `ci.keep_mergeable` and `agentflow sync-prs` do that.
- The sync loops of `pr_sync` and `ci.auto_merge`.
- Ending the watch when a person merges or closes the PR. This module only makes sure that such a PR isn't synced.
- An event at the moment a conflict is left. Today only the end of the step reports it.
- Failed jobs inside a running pipeline: #340 (S5).
- The comment beside `sync_rounds` in this repository's `.agentflow/config.yaml`. It is still true but doesn't name the `ci`
  step's syncs, and a run may not edit that folder.

## Decisions

The numbers go on from the parent spec, whose D1–D9 hold.

| # | Decision | Source |
|---|---|---|
| D10 | A conflict without markers is left and flagged. A run that finishes today keeps finishing. The cost: a phase with `resolve: true` gets no try at it | idea q1, answer A |
| D11 | When git can't name the files, the files changed on both sides decide. The conflict is left when one is reserved or the list can't be read. This settles a contradiction in the parent spec | idea q2, answer A |
| D12 | A red check still brings the target in first (`base_moved`), also after a left conflict, with its own count | idea q3, answer A |
| D13 | One notification, only for a PR marked ready with a conflict | idea q4, answer A |
| D14 | With every check green and the target not fetchable, ask for up to `ci.appear_min` minutes, then mark the PR ready | idea q5, answer A |
| D15 | The host's verdict counts only when the same reply shows the pushed commit as the PR's head. Otherwise the runner would sync on a stale verdict, or over a person's push | derived from "a stale verdict starts no sync" |
| D16 | The wait for named checks asks too, and the question is asked again before "ready" | derived from acceptance criteria 1 and 3 |
| D17 | A conflict on an adopted head is left. The runner's own branch lacks the merge made on the host, so its push would be refused and the run would stop | derived from D6 |
| D18 | On Azure Repos a build counts during a conflict only when it is proven for the PR's head | derived from "no current build for the head" |
| D19 | The git helpers go in a new module, not in `gitops.py`, as the parent spec had it | the size limit in `CLAUDE.md` |

## Open Questions

None. The five idea questions are answered (D10–D14), and D15–D19 follow from the issue, the parent spec and the code.

## Next step

A human approves this spec (edit `Status: proposed` to `approved`), then `writing-plans` writes the plan in `docs/plans/`. No
file on the security overlay's list changes.
