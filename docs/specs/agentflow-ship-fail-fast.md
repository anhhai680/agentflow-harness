# Spec: Ship reacts to the first failure — V1

Status: approved

**Depends on:** none

A change to the shipped `ci` step (`ARCHITECTURES.md` §6.5, feature `ci-watch`). It repairs part 6 of
[`agentflow-issue-306-all-lanes.md`](../proposals/agentflow-issue-306-all-lanes.md) ("start the CI fix early") and extends
the conflict sync of the `ci` step. Line numbers are from `2dd07850`.

In short:

- **The early CI fix already exists, but it has never worked on GitHub.** `gh` refuses to print a log that contains colour
  codes, so the runner believes no log is ready and waits for every check. One flag repairs it.
- **A conflict with the target branch is noticed only when CI ends.** The runner will look on every poll and sync at once.
- **On Azure Repos and in GitLab child pipelines, a failed job is hidden until its whole pipeline ends.** The runner will look
  inside a running pipeline, so that one failed job counts there as it does on GitHub.
- **A failing test stays hidden until the whole `test` job ends.** No engine change can fix that. Splitting the job in this
  repository's CI can, and is a separate slice.

**The behaviour is the same on all five integrations**: GitHub, GitHub Enterprise, Azure Repos, GitLab and GitLab Enterprise.
"The same on every host" below says how each one gets there.

## Objective

**The problem.** In `ship`, a run often learns of a failure in the first minutes and acts on it an hour or more later.

**Who it is for.** Everyone who runs agentflow: a run reaches "ready for review" sooner, and the PR it leaves can be merged.

**Done means:** the runner starts on a failed check or a conflict within two polls (`ci.poll_s`, 60 s) of the host showing
it, whatever the other checks are doing, on every integration. The exceptions are the same everywhere: a cancelled job, a check
with no log the runner can read, and the last fix round wait until every check has settled.

## The same on every host

Read from the code on 2026-12-30, with small checks of the pure rules. No live Azure DevOps, GitLab or GitHub Enterprise server
was used.

| Behaviour | GitHub, GitHub Enterprise | Azure Repos | GitLab, GitLab Enterprise |
|---|---|---|---|
| What one check is | a job | **a whole pipeline** (a build) | a job. A child pipeline is **one** check |
| Early fix today | broken: `gh` refuses the log | works between pipelines, not inside one | works between jobs, not inside a child pipeline |
| Repaired by | S1 | S5 | S5 |
| Log text a session reads | raw, with colour codes | raw, with colour codes | cleaned |
| Repaired by | S1, for every host in one place | S1 | nothing to do |
| Conflict while CI runs, today | not noticed until CI ends | noticed once Azure reports it, but not in the first `ci.appear_min`: `checks` hides every check during a conflict | not noticed until CI ends |
| When the host works out a conflict | soon after a push | documented only for a push to the *source* branch | in the background, after someone asks |
| Repaired by | S2 | S2 | S2 |

Two rules keep the hosts alike:

- **Decisions are made in the `ci` step, never in a forge.** A forge only reports facts (checks, a log, a verdict), so a rule
  can't differ by host.
- **Every new test of a decision runs once per forge.** A host that can't give a fact makes the runner wait as it does today,
  never guess.

GitHub Enterprise uses the GitHub forge and GitLab Enterprise the GitLab one, so each pair shares its code and its tests.

## Evidence

All of it is from GitHub, the only host this repository's runs use.

Measured on 2026-12-30 from this repository's run logs since 2026-12-15 (54 runs that watched CI, 65 pushed heads) and
GitHub's job times.

| # | Cause | What was seen |
|---|---|---|
| 1 | The early fix never starts on GitHub | Run `20261230-1331` (#334): `windows` failed after 31 seconds and was handed to a session **96 minutes** later, when `test` ended. The event says `early: false`. The installed engine had the early-fix code |
| 2 | A conflict is seen only at the end | 12 of the 65 heads came to conflict with `main` during the watch. It went unnoticed for a median of **35 minutes** and at most **87** (#325). In 7 of the 12, the PR was then marked ready **while it conflicted** |
| 3 | A timed-out job gets a fix session (its fix, S3, is deferred) | 3 runs (#284, #327, `connect-hosts-h2`) spent **12 to 30 minutes** on a session that changed nothing, then reran the job |
| 4 | `test` reports only when it ends | Its median went from 58 minutes (17–23 Dec) to 74 (24–30 Dec), with passes of up to 111 against a limit of 120. In agentflow runs, 4 real `test` failures appeared 69 to 120 minutes in |

How the conflicts were found: `git merge-tree` of each pushed head against each commit that reached `main` during its watch.
The host's own verdict at the time isn't recorded, so the times are close estimates.

**Most of cause 2 is already gone in this repository.** 10 of the 12 conflicts, and all 7 of the PRs marked ready while
conflicting, were in `CHANGELOG.md` (one also in `backlog.yml`, which the runner settles itself). Since `changelog.d/`
landed on 29 Dec, PRs don't edit that file: 1 of the 11 heads pushed since then conflicted (#325, the 87-minute one). Expect
the conflict check to act rarely here, and more often in a repository whose PRs share a file such as a changelog.

### Cause 1 in detail

`early_job_log` (`forge_github.py:187`) asks for the log in two ways, and both fail while the workflow run is going:

| Read | Result, tried by hand with gh 2.104.0 |
|---|---|
| `gh api …/actions/jobs/<id>/logs` | exit 1: `the response contains terminal escape sequences; pass --allow-escape-sequences to output it anyway` |
| `gh run view --job <id> --log-failed` | exit 1: `run … is still in progress; logs will be available when it is complete` |
| `gh api --allow-escape-sequences …/logs` | **exit 0, the whole log** |

GitHub does serve a finished job's log while its run is going (seen on two public runs in progress; not tried on a GitHub
Enterprise server, where the runner waits as today if the log can't be read). That answers the check
the issue-306 spec left as "Result: pending". The tests missed the bug because the stand-in `gh` never refuses a log, and
operators missed it because `_early_ready` (`ci_early_lane.py`) drops an unreadable log without a word.

### Cause 2 in detail

`_wait` (`ci_lane.py:268`) asks whether the PR conflicts only when **no** check is reported for `ci.appear_min` minutes. If
the target moves after CI started, the checks are there, so it never asks. `_moved_target_sync` brings the target in only
after a red verdict, and a green one goes straight to "ready".

## Design

### 1. Read the log of a finished job (cause 1)

In `forge_github.early_job_log`:

1. Read over REST with `--allow-escape-sequences`.
2. If `gh` answers that it doesn't know the flag (an older `gh`), read again without it.
3. If that gives nothing, use `gh run view --log-failed`, as today.

The flag lets raw terminal codes through, so the text is cleaned before anything uses it. A pure function, `plain_log`,
removes escape sequences and every control character except tab and newline. The GitHub forge also drops what follows the last
`##[error]` line: REST returns the whole job, and the cleanup steps at its end would use up part of the 200 lines a session
gets.

The cleaning of control characters happens in the `ci` step (`_report`), for early and late logs of every host, because Azure's
text is raw too. Only the cut after `##[error]` belongs to the GitHub forge.

**An unreadable log is no longer silent.** When a check has failed, others are pending and its log can't be read on two polls
in a row, the runner records `ci_early_blocked` (`key`, `sha`, `names`) once per check and head, then waits as today. One
miss is normal, since a log can appear shortly after its job ends. The event gives no reason: `Forge.early_log` returns only
the text or None, and that contract doesn't change. It is the same on every host: GitLab, for example, can't give a log that is
kept in object storage.

### 2. Look for a conflict on every poll (cause 2)

Each poll of `_wait` first checks for a conflict, before it queues Azure builds, looks at GitLab's manual jobs or reads a check.
`docs/specs/agentflow-issue-339.md` is the source of truth for this slice.

**Git decides, not the host.** The hosts work out their verdict at different times, and Azure documents it only for a push to the
source branch. So the runner asks git, which gives the same answer everywhere:

1. Fetch `origin/<target>`. If its commit and the pushed head are the ones of the last poll, that poll's answer stands.
2. If the target is already in the pushed head, there is no conflict, whatever the host says: its answer is about an older head.
3. Otherwise run `git merge-tree --write-tree` on the two commits. It touches no work tree.
4. Ask the host too (`pr_mergeable`, one read, no retry). It can refuse a merge that git accepts: with `merge=union` in
   `.gitattributes`, git merges a file that a host may still call conflicting.

| Target in the head | Git or the host sees a conflict | Action |
|---|---|---|
| no | yes, either one | sync and push now, through the existing `_conflict_sync` |
| no | neither | nothing |
| yes | any | nothing |
| the fetch failed | any | no verdict: the next poll asks again |

`merge-tree` exits 1 for a conflict **and** for a commit it can't read, so exit 1 counts as a conflict only when the first line of
the output is a tree id. A git older than 2.38 has no such command. The host's verdict alone then decides.

Two cases stay as they are today, because a sync there could only end in a stop for a person. The runner leaves the conflict,
lets CI finish and marks the PR ready with `conflicts: true`:

- The pipeline's `finish` step has no `sync:`.
- A conflicted file is reserved for a person (`sync.human_paths` or a forbidden path). `git merge-tree` names the files. If git
  can't say, the conflict is left too.

Today `base_contained` returns False both when the target is missing from the head and when the fetch failed, so this needs a
form with three answers. Otherwise a network error would start a sync.

- **Order.** The conflict comes before any verdict of the checks. If a check failed too, the sync goes first, because the
  merged tree is what must pass. If all checks passed, the PR is not marked ready until it is synced.
- **Only a conflict triggers it.** A target that moved without a conflict changes nothing here: syncing on every commit to
  `main` would restart CI without end.
- **A running fix session is never interrupted.** The conflict is found at the first poll after its push.
- **The limit.** Conflict syncs are counted apart from `base_moved` ones, each up to `ci.sync_rounds`. Past the limit the
  runner doesn't stop: it lets CI finish and marks the PR ready with `conflicts: true` on `pr_marked_ready`, and says so in the
  step's summary and the notification. Counting them apart allows up to 4 syncs in one watch instead of 2.
- **When a conflict is left, CI that has started may finish, on every host.** Azure's `checks` returns None for any conflict
  today, which throws away builds that are running or done. It will return them, and None only when a build policy has no current
  build for the head. A host that starts no CI for a conflicting PR (GitHub and Azure, and GitLab with merged results pipelines)
  still ends in today's `blocked` stop when no check exists.
- **What a sync costs.** It is the sync `finish` runs: it may need a session, it runs the merge gates, and its push restarts
  CI. The 23 conflict syncs since 17 Dec took 1 to 41 minutes, with a median of 16.
- **A failed sync can still stop the run**, as `finish`'s does today: the merged tree fails its gates, or the session can't
  resolve the files. None of those 23 did.
- **Names.** `host_name` calls Azure Repos "GitHub", so the conflict stop names the wrong host there. The texts this slice touches
  use the host's own label.
- **Unchanged paths.** A `pr_sync` record keeps its own loop, and a lane in `ci.auto_merge` keeps its sync before the merge.

### 3. See a failed job inside a running pipeline (Azure Repos, GitLab child pipelines)

GitHub reports each job as a check, so one failed job shows while the others run. Azure Repos reports a whole build as one check,
`running` until its last job ends, and GitLab a child pipeline as one trigger job. A job that fails in minute 1 of an hour-long
pipeline is hidden there for the hour.

`forge.Check` gets one field, `failing`: the check is still pending, and a job inside it has already failed.

| Host | How it is found | Not counted |
|---|---|---|
| Azure Repos | the timeline of each running build: a `Job` record that is `completed` with the result `failed` | a job that may fail (`succeededWithIssues`) |
| GitLab | the jobs of each unfinished child pipeline, also while other jobs run | `allow_failure` jobs |

- `ready_early` accepts a `failing` check as it does a failed one, and the session gets the log of the failed job. Both forges'
  `early_log` already pick the failed parts, so they need no new code to read them.
- **The bucket stays `pending`.** Passing, readiness, merging, the CI evidence, a rerun and the last fix round still see a
  pipeline that isn't done, so none of them can act too soon.
- GitLab's extra reads set `failing` only. They must not change when the `ci_manual_job` stop is raised.
- **Cost:** one more read per running Azure build and two per unfinished GitLab child on each poll, within the forges' limits.
- **To confirm on a real Azure DevOps organization before this is built:** a running build's timeline and the logs of its
  finished tasks can be read. The documentation gives the record states but doesn't say so. If they can't, `early_log` gives
  None, and the runner waits as it does today and records `ci_early_blocked`.

### 4. This repository's CI: split `test` (cause 4)

Not an engine change, and agents in a run can't make it: CI files are off limits to them.

- `test` becomes 4 parallel shards with `fail-fast: false`, each with a fixed share of the test files.
- A small job that keeps the name **`test`** needs all shards and passes only if each one succeeded. A cancelled or skipped
  shard fails it. The pack's `verify.ci_checks: [test]` stays as it is. (The ruleset of `main` requires no status check
  today, so `test` is held only by the pack.)
- With S1, the first failed shard starts a fix while the others run.
- **One side effect.** When a shard fails, `test` fails too, under a name of its own, so a round may spend one more session on
  it.
- **How the files are shared out.** A small script in `.github/scripts/` gives each shard test files by the number of tests they
  hold, so a new file is assigned by itself. The first PR measures the shards, and they are rebalanced if the slowest takes more
  than 1.5 times as long as the fastest.

Measured on the first PR (#350, 2026-12-31), where the single job had taken 71 minutes: shared out by test count alone, the shards
took 45, 20, 29 and 17 minutes, 2.6 times from the fastest to the slowest. So the script holds measured weights for the 8 files
whose time was furthest from their test count. With them, the same test times give shards of 24 to 27 minutes.

## What this saves, and what it doesn't

- A failure found in seconds is acted on in 1–2 minutes instead of 45–95.
- A conflict is resolved while CI would have been running on a head that can't be merged.
- **A run that would have been marked ready while conflicting now takes longer to finish**: one sync and one more CI pass. In
  return, its PR can be merged.
- **Early fixes can use more rounds.** Two checks that fail an hour apart may take two pushes, where waiting would have
  fixed both in one. No run since 15 Dec used more than 2 of its 3 `ci.fix_rounds`, and the last round still waits for
  every check. The limit stays 3. It is looked at again after 10 runs that hit a failure or a conflict.
- **Every push still restarts CI, and the last head still needs one full pass.** With a 74-minute `test` job, that is the
  floor for any run that needed a fix. Only S4 lowers it.

## Effect on the current system

Checked on 2026-12-30 with a throwaway prototype in a scratch clone of `dc8b5403`. It held the log flag, a conflict check that
asked the host first and git second, and the direct rerun that is now deferred. It left out `plain_log`, `ci_early_blocked`, the
`conflicts: true` marker, S4 and S5. **The git-first conflict check and S5 were added later and have not been prototyped.**

| Check | Result |
|---|---|
| The 14 test files on CI, merges, syncs, forges and `pr_sync`, for GitHub, GitLab and Azure Repos | 731 pass, 10 fail |
| The 10 that fail | 9 in `test_forge_early_log.py` pin the exact `gh` command, and change with S1. `test_a_cancelled_check_waits` failed only because of the rerun that is now deferred |
| Known tests that S2 changes, not in that prototype | `test_checks_none_on_conflicts` (Azure Repos) pins that a conflict hides every check |
| New scenarios: conflict while pending, all green but conflicting, stale verdict, failed fetch, past the limit, cancelled once and twice, coloured log | 8 of 8 pass on the prototype. On today's code 6 fail, and the 2 that expect no action pass |

What stays the same: `finish`, a `pr_sync` record's own sync loop, the merge doors, the CI evidence, the dependency review, the
pack's keys and defaults, and a PR that has no conflict and no failed check. That PR costs one more read of the host and one
`git fetch` per poll, plus the reads of S5 while a pipeline runs.

## Slices

| Order | Slice | Issue | Content | Hosts | Built by |
|---|---|---|---|---|---|
| 1 | S1 | #337 | Read GitHub's early log, clean every host's log, `ci_early_blocked` | all | an interactive session, as a bug PR |
| 2 | S4 | #338 | Split `test` in this repository's CI | this repository only | an interactive session, as its own PR |
| 3 | S2 | #339 | The conflict check on every poll | all | an agentflow `feature` run, once S1 and S4 are done |
| 4 | S5 | #340 | A failed job inside a running pipeline | Azure Repos, GitLab | its own `feature` run, once the check on a real Azure DevOps organization is done |

S2 and S5 are separate runs, so that the Azure check doesn't hold up S2. A run builds only the slice of its issue. S3, the direct
rerun of a timed-out job, is deferred. The spec has one backlog entry, added in the PR that adds this file.

## Settings page

No key is added, renamed or removed. `ci.poll_s`, `ci.fix_rounds` and `ci.sync_rounds` keep their form fields. `ci.sync_rounds` now limits conflict syncs and moved-target syncs separately, so its help text and its playbook §14
line change. As with the early fix, there is no switch: the runner does the same work sooner.

## Project structure

| File | Change |
|---|---|
| `agentflow/forge_github.py` | the reads of `early_job_log` |
| `agentflow/forge.py`, `agentflow/ci_early.py` | S5: `Check.failing`, and `ready_early` accepts it |
| `agentflow/forge_azure.py`, `agentflow/azure_checks.py` | S5: the timeline of a running build. S2: `checks` while the merge conflicts |
| `agentflow/gitlab_pipelines.py`, `agentflow/gitlab_checks.py` | S5: the jobs of an unfinished child pipeline |
| `agentflow/ci_log.py` | new, pure: `plain_log` |
| `agentflow/ci_conflict.py` | new, pure: what to do on a conflict, from git's answer, the host's verdict and the syncs used |
| `agentflow/ci_conflict_lane.py` | new mixin: the check on each poll. `_conflict_sync`, `_moved_target_sync` and `_syncs_conflicts` move here, because `ci_lane.py` has 942 of its 1,000 lines |
| `agentflow/ci_lane.py`, `agentflow/ci_early_lane.py` | call the above, clean every log, record `ci_early_blocked` |
| `agentflow/gitops.py` | the three-answer form of `base_contained`, and the `merge-tree` check |
| `.github/workflows/ci.yml` | S4 only |
| docs | `ci-watch` in the feature map, `ARCHITECTURES.md` §5 and §6.5, playbook §8, §12 and §14, the pending result in the issue-306 spec, one `changelog.d/` file per PR |

## Code style

Rules are pure and sit beside the mixin that uses them:

```python
def on_conflict(git: bool | None, host: str, contained: bool | None, used: int, limit: int) -> Literal["none", "sync", "leave"]:
    """What a poll does about a conflict. `git` is what `merge-tree` says and `contained` whether the target is in the
    pushed head; each is None when git can't tell. `limit` is 0 when no sync applies (no `sync:` step, or a file
    reserved for a person)."""
    if contained is not False or not (git or host == "CONFLICTING"):
        return "none"
    return "sync" if used < limit else "leave"
```

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_forge_early_log.py agentflow/tests/test_ci_early.py agentflow/tests/test_ci_early_lane.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ci.py agentflow/tests/test_ci_conflict.py agentflow/tests/test_auto_merge.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_azure_checks.py agentflow/tests/test_forge_azure.py agentflow/tests/test_azure_lane.py agentflow/tests/test_azure_ci_run.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
```

The full suite runs in CI only.

## Testing strategy

Tests come first, and none calls a real host.

- **The stand-in must behave like the real `gh`.** It refuses a log with an escape code unless the flag is given, and has a
  mode that doesn't know the flag. The first test fails on today's code.
- **`plain_log`:** colour codes, a title-setting sequence, an unfinished sequence, a lone carriage return, no `##[error]`
  line, several of them, an empty log, a very large one.
- **Early fix, end to end:** one check failed and one pending, with a coloured log: the session starts before the second ends.
- **Conflict:** while checks are pending; with a failed check; when all passed; during a hold; while a round waits for the
  checks to settle; a stale verdict; a failed fetch; `UNKNOWN` for ever; past the limit; no `sync:` step; a file reserved for a
  person; not at all for a `pr_sync` record; seen by git but not by the host, and the reverse; `merge-tree` given a commit it can't
  read; a git without `--write-tree`.
- **Every host.** The early-fix and conflict scenarios run once per forge (GitHub, GitHub Enterprise, Azure Repos, GitLab, GitLab
  Enterprise), each with its own stand-in.
- **A failed job inside a running pipeline:** the session starts early; a job that may fail starts none; the PR isn't ready, merged
  or rerun while the pipeline runs; a malformed or very large timeline; the GitLab manual-job stop is raised as before.
- **S4:** the shards together hold every test file exactly once, and `test` fails when a shard is cancelled or skipped.

## Boundaries

- **Always:** treat a CI log as untrusted text. Check with git that the target is missing from the head before syncing. Push through the existing sync,
  with its gates, guards and vuln probe.
- **Ask first:** any CI change beyond S4, which is approved. A new `ci` setting. Syncing when the target moved without a conflict.
- **Never:** mark a PR ready or merge it before every check has passed. Interrupt a session. Start a fix from a log that
  couldn't be read. Change `agentflow/tests/fixtures/explain/*.txt`.

## Success criteria

- [ ] 1. On each of the five integrations, with one job failed and others still running, in the same pipeline or another, a fix
      session starts within two polls and `ci_handed` says `early: true`.
- [ ] 2. On every host, the log a session reads has no control characters other than tab and newline.
- [ ] 3. A log that can't be read on two polls leaves one `ci_early_blocked` event per check and head.
- [ ] 4. On every host, the sync of a conflict that appears while checks run starts within two polls, without waiting for CI to end.
- [ ] 5. A stale verdict or a failed fetch starts no sync.
- [ ] 6. No PR is marked ready while git or the host reports a conflict, except past the limit or when no sync applies. The event and
      the notification then say so.
- [ ] 7. A pipeline with a failed job still counts as pending for readiness, merging, the CI evidence and reruns.
- [ ] 8. No new kind of human stop is added. The conflict check starts no sync on a file reserved for a person, or in a
      pipeline with no `sync:` step.
- [ ] 9. In the 10 runs after release that hit a failure or a conflict, the median time to react is under 5 minutes.
- [ ] 10. The golden files are byte-identical, and the `portability` gate and lint pass.

## Decisions

| # | Decision | Reason |
|---|---|---|
| D1 | Sync on a conflict at once, even if CI is nearly done | The head can't be merged, so its CI result is worth little |
| D2 | The conflict goes before a failed check | The merged tree must pass, and the merge may change the failure |
| D3 | Past the sync limit, finish and say so | A busy target should not turn into a stop for a person |
| D4 | No fix session without a log | It would guess. The event makes the case visible instead |
| D5 | The direct rerun of a timed-out job (S3) is deferred | It isn't one of the two cases asked for, and after S4 a timed-out shard makes `test` fail, not end as cancelled |
| D6 | Leave a conflict that only a person may resolve | Syncing would turn a run that finishes today into a stop |
| D7 | Git finds a conflict, and the host's verdict is a second opinion | The hosts work out their verdict at different times |
| D8 | A failed job counts while its pipeline runs, on every host | Otherwise "early" would mean a job on GitHub and an hour-long pipeline on Azure |
| D9 | `ci.fix_rounds` stays 3, looked at again after 10 runs that hit a failure or a conflict | No run needed more, though S4 may change that |

## Out of scope (deferred)

- **S3: rerun a timed-out job with no fix session first.** Three runs lost 12 to 30 minutes each to a session with nothing to fix.
  It would apply when every failed check was cancelled, after the sync of a moved target and after the `ci.fix_rounds` check:
  on Azure Repos a rerun with nothing to requeue counts as a fix round, and only that limit ends the loop.
- **Acting on the early draft's CI while review runs.** 28 of 53 early drafts had a CI run that could be tied to them, and
  none had a failed job before `finish`. It would also need edits in the tree the review is reading.
- **One push for a sync and a fix together.** It saves one restart when both happen, for a more complex round.
- **A conflict that appears after the PR is ready.** `ci.keep_mergeable` and `agentflow sync-prs` do that.
- **Ending the watch when a person merges or closes the PR.**
- **Reading the log of a job that is still running.** GitHub doesn't offer it.

## Open Questions

None. The answers of 2026-12-30 are in the decisions and slices above.
