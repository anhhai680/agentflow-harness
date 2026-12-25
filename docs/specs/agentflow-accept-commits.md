# Spec: accept a person's commits, so a hand fix unblocks a run — V1

Status: approved

## Objective

A stop often tells a person to fix something by hand and commit it. The runner then refuses that commit, and every
approval meets the same stop. The ways out today are to write an event into `events.jsonl` by hand or to cancel the run.

**What we build:** a person can accept named commits as part of `approve`, `answer`, `retry`, `reject` or
`resume`. The run then goes on from them.

**The rule:** accepting a commit settles **who made it**, and nothing else. It passes no gate, lifts no constraint and
stands in for no review. A gate that fails on the accepted tree still stops the run.

**Success:** a person can fix a stop with a commit or a merge of the target branch, and the run goes on to its PR with
no cancel and no edit of the event log. What it pushes met the same gates, constraints and obligations as any other run.

## Two parts

Each part is its own plan and pull request. Part 2 needs part 1.

1. **Accept commits.** Everything below except "Forbidden files". It is what unblocks runs. The planned-file stop that
   exists today keeps its text plus the accept command, and the commit it asks for can be accepted.
2. **Ask for forbidden-file edits.** The section "Forbidden files".

## Root cause

**The runner treats "a commit I did not record" as "a commit an agent made", and no operation lets a person say
otherwise.** Four things make the loop:

1. **The advice.** `feature_lane._needs_human_files` says to make the changes in the worktree, commit them and approve.
   `hitl._way_on` says "Commit or remove the changes yourself" for `dirty_tree`.
2. **The refusals.** Four checks know only the commits in `commit_checks.RUNNER_COMMITS`: `guards.check_step`
   (`agent_commit`, and the person's files as `forbidden_path`), the recorded-`HEAD` check in `lanes.py` ("reset it
   first"), `expected_head` in `gitops.commit`, and `commit_checks.foreign_commits` before the push.
3. **Nothing records the commit.** `hitl.approve` and `run_control.retry` never record the new `HEAD`.
   `step_output_lane._baseline` also counts only `step_committed` and `constraint_approved` as other changes, so an event
   that records the commit for one step can still leave its parent step stopped (run `20261212-1415`).

4. **A commit can be buried.** Starting a step records the current `HEAD` as its `start_head`, which `runner_head` reads.
   After a hand commit and a `reject`, the next task was built on top of it: `HEAD` equalled `runner_head`, while
   `foreign_commits` still listed the commit. So `HEAD` alone cannot tell whether a run holds an unaccepted commit.

**Evidence** (2026-12-24):

- Reproduced in a throwaway clone: a hand commit and three approvals gave three stops.
- In the local run logs 12 runs hit these checks. In 11 the cause was a person's commit. In 9 of the 12, adoption events
  had been written by hand.
- All 17 commits in those runs that the runner did not make were made while the run waited for a person, with no agent
  session running.
- The twelfth run (`20261206-1640`, issue 116) stopped on the runner's own commits. That is a separate bug, out of scope.

## Forbidden files: agentflow asks, a person edits (part 2)

**Decided 2026-12-24:** when a run needs a change to a forbidden file (`guardrails.forbidden_paths` or `.agentflow/**`),
agentflow asks a person to make it. No agent makes the edit, and neither does the runner.

Today only one place asks. `_needs_human_files` stops before the first task when the plan names such a file (7 stops in
the local logs). It names the task and the file but not the change, and `approve` goes on without looking whether the
change was made. When a step needs the file unplanned, `autonomy._revert` puts the agent's edit back once. A second edit
stops as `guard_violation`, whose text says "Revert or fix the files yourself" and never asks for the edit.

1. **Planned.** The stop stays before the first task. For each task it lists the files and the change the plan describes.
2. **Not planned.** The first edit is still put back and the step told to finish without it, so a needless edit costs a
   person nothing. A step that cannot finish without it stops as `blocked` and reports each file, the change and why, in
   a new optional `human_edits` field of its result. A second edit stops the same way, from the guard's file list. A
   wave still dissolves first, and the ask comes from the task built alone.
3. **It goes straight to the person.** The stop is raised `human_only`, the mark `raise_hitl` already has, so no resolver
   session runs on it first (a plain `blocked` stop can get two).
4. **The run waits.** The stop is never parked. A parked stop lets other tasks run in the same worktree, where the
   person's commit would be blamed on the task that is running and could not be accepted while the runner is live.
5. **The ask.** Both stops use one message: the files, the change wanted, why, the worktree path, and the commands to
   commit and `approve`. It says to add the named files only, not `git add -A`. An agent's words are shown as its
   suggestion, as plain text, never as a command to run. Only paths that really are forbidden are listed.
6. **Going on.** The person commits the edit and accepts it as below. `approve` names any asked file that no accepted
   commit changed and does not go on, and says so when the edit is there but not committed. Two ways past it: the plan no
   longer names the file, or `--no-edit-needed "<why>"`, which is recorded. `--note` never skips this check: it keeps its
   one meaning, a message to the agent, which a `blocked_repeat` stop already requires.
7. **Telling the agent.** The step that goes on is told which files the person changed, and that it must not touch them.
8. **Never to pass a check.** agentflow does not ask for an edit whose purpose is to get a failing gate through: the
   `eval_regression` text ("`eval/baseline.json` is never edited to pass it") stays, and so does `approve --constraint`.
   Scanner ignore files in a vuln run are never asked for or accepted.

## Cases

| The person's commit | What happens |
|---|---|
| An ordinary fix | Accepted. The step's gates run on it |
| A merge of the target branch | Accepted. Only commits not already on `origin/<fork_from>` are listed, and only the person's own changes count as their files |
| A file in `guardrails.forbidden_paths` or `.agentflow/**` | Accepted, with those files listed apart, and a second confirmation for any that no stop asked for. The rule bars agents, not the person agentflow asks. Files a merge brought from the target branch are listed as the target's, not the person's |
| A commit that later runner commits sit on (a buried commit) | Accepted, the same way |
| A message with a `guardrails.reject_trailers` trailer | **Refused.** Reword the commit without it. A constraint is lifted only by `approve --constraint` |
| A scanner ignore file in a vuln run (`vuln.run_forbidden`) | **Refused.** It could hide the advisory the run must fix |
| Rewritten history (`HEAD` does not descend from the recorded `HEAD`) | **Refused.** The message names the recorded sha |
| Any commit while a wave is open | **Refused.** Giving a wave up restores its start tree: in the prototype a fix accepted there was left in neither the files nor the branch (`wave_lane.py`) |

## Behaviour

1. **Offer.** When the run holds an unrecorded commit and no runner is live, `approve`, `answer`, `retry`, `reject` and
   `resume` list each one (sha, author, subject), its files and any forbidden files. Unrecorded commits are found over
   the whole run, from its fork commit to `HEAD`, by the rule `foreign_commits` uses before the push. They are not found
   by comparing `HEAD` with `runner_head`, which misses a buried commit. Commits dated while an agent session was running
   are marked "an agent may have made this".
2. **Accept.** On a terminal the command asks `Accept these commits as yours? [y/N]`, with No as the default.
   `--accept-commits <head-sha>` does it without the prompt. The sha must be the current `HEAD`, in full. It accepts
   every commit listed.
3. **Confirm forbidden files nobody asked for.** An agent's uncommitted edit can end up in a person's commit through
   `git add -A`. So each forbidden file that no stop asked for is asked about again by name, with No as the default, or
   named with `--accept-forbidden <path>` (repeatable). A file is "asked for" when an open plan task names it, or a
   part 2 stop does.
4. **Decline.** With no acceptance the command changes nothing, exits 1 and prints both ways on: the exact accept
   command, or how to take the commit out. It never records an action that would only repeat the stop or bury the commit.
5. **Dashboard.** V1 cannot accept there. The five actions answer 409 with the CLI command to run.
6. **Record.** Acceptance emits `commits_accepted{key, by, sha, commits, paths, forbidden, target}` before the action's
   own event. `sha` is `HEAD`. `target` is the target-branch tip a merge brought in, else null. `paths` holds what the
   listed commits changed themselves. For a merge that is only the files whose result differs from every parent (a
   conflict the person resolved, or an edit made in the merge), so files that came from the target are left out.
7. **With a constraint.** `approve --constraint --accept-commits <sha>` accepts first; `constraint.write` then puts its
   override commit on top. Its own refusals are unchanged.

## What must hold after an acceptance

- **Recorded head.** `runner_head`, `foreign_commits` and `_baseline` read `commits_accepted`, for the stopped step and
  for any other step open at the time (a resolver's parent step stopped again in run `20261212-1415`).
- **Buried commits clear.** After an acceptance `foreign_commits` lists none of the accepted commits, wherever they sit in
  the run's history.
- **Agent edits stay visible.** The resumed step's baseline is the accepted commit's own tree, so uncommitted agent
  edits are still checked by the guards.
- **Gates cover the fix.** The accepted paths join the changed paths of an `affected` tier. Without this the new
  baseline hides them and their tests do not run. No earlier result counts for the new tree unless the existing reuse
  rules allow it. Files that only came from the target do not join, or a merge would push the tier towards the full suite.
- **Evidence goes stale.** An acceptance is a code change in `conformance`, never one its own step covers. The
  "covered" rule must not apply to it: in the first prototype it did, and a commit accepted at `ship` was pushed with no
  new verify or review. The runner reruns the finished verify and review steps it makes stale, with no conformance stop.
  A review step skipped earlier has its condition decided again after an acceptance.
  Where the runner settles phase approvals, that asks a person nothing more. Where a person approves phases, each rerun
  phase asks again (two more approvals in the prototype).
- **Swept-up work.** If the commit took the step's unfinished work, the step still runs its gates and finishes. It
  records the accepted sha as its own (the prototype finished but recorded none).
- **Parked tasks.** If the runner had shelved a task's work and the person committed the same work, the task can stop once
  more at its `unshelve` step. V1 keeps that stop, and a second `approve` finishes the task. The accept output says so when
  a shelf exists.
- **A person merges.** Auto-merge skips the run with `human_override`.
- **It is visible.** The PR body lists the accepted commits, who accepted them and any forbidden files.
- **Messages agree.** `feature_lane`, `hitl._way_on`, `lanes` ("reset it first") and playbook §12 name this way out.

## Safety

- **Highest remaining risk:** an agent's edit swept into a person's commit. In the prototype a forbidden edit an agent had
  left in the tree was listed, accepted and the run finished. The list and the second confirmation are the protection.
- Only a person accepts: refused for the runner's own name, inside an agent session (`AGENTFLOW_STEP` or `AGENTFLOW_RUN`
  set), and while a runner or one of the run's agents is alive. These are the rules `--constraint` has, plus the
  liveness check. The environment check stops accidents. It is not proof against a hostile local process.
- `HEAD` is read again under the run lock. A commit that lands after the list was shown is not accepted.
- Git output is data: shas are matched in full, paths are read with `-z`, git runs with `HARDENED`, and control
  characters are removed before printing.
- An agent's commit is still refused by default. The guards in `guards.check_step` do not change.

## Effects to know about

- A forbidden-file ask stops the whole run until a person acts. A late commit costs another verify and review.
- `approve` can now refuse where it used to go on (an unaccepted commit, or an asked edit that is missing), so a script
  that calls it can see exit 1.
- An older engine ignores `commits_accepted`, so a run goes back to the old stop if the engine is downgraded midway.
- `human_edits` is a new line in the engine's `_result.md`. A pack that overrides that prompt does not get it, and its
  steps report a plain `blocked` stop until the override has the line.

## Out of scope

- The issue-116 stop, where the runner refused its own commits.
- Committing by hand while the runner is live. The way on is `pause`, commit, then `resume` with the acceptance.
- Accepting from the dashboard, and accepting during an open wave (a later version).
- Commits pushed only to the PR branch on the host (`ci_lane._adopt_head` keeps its own rule).
- Automatic acceptance, and any config key that turns acceptance on or widens it.

## Code

A new pure module `accept_rules.py` (what may be accepted, and why not) and `accept.py` (git reads and the event). The
forbidden-file ask gets its own module, and callers change by a few lines. Files over 1,000 lines may not grow, so
`feature_lane.py`, `hitl.py`, `state.py` and `dashboard.py` need an equal cut. Plan and review with
`security-and-hardening` and the `security-auditor` agent.

One existing test changes on purpose: `test_approving_the_forbidden_file_stop_goes_on` approves without making the edit
and expects the run to go on. It must make the edit first, or approve with
`--no-edit-needed` (part 2).

## What the prototype proved, and what it did not

A prototype in a throwaway clone passed 18 probes and the 1,037 tests of the 11 related test files. The
probes called the prototype's `accept()` directly. They covered the cases above except the vuln refusal, and the points
of "What must hold" except the last three and the gaps listed here.

Not proved yet, so each needs a test in the implementation:

- the CLI list, prompt, flag and "an agent may have made this" mark, and the dashboard's 409;
- the refusal while one of the run's agents is alive without its runner;
- the vuln refusal and the auto-merge skip (written in the prototype, not probed);
- the runner starting the verify and review reruns itself (the probe issued those retries), and a step recording the
  accepted sha for swept-up work;
- finding commits over the whole run: the prototype compared `HEAD` with `runner_head`, and on a buried commit it listed
  nothing and cleared nothing;
- `reject` and `resume`, the second confirmation, and the merge rule for `paths` (the prototype counted every file the
  merge brought in);
- all of part 2: `human_only`, no parking, the shared message, `human_edits`, the check on `approve`,
  `--no-edit-needed` and the note to the agent. Only its simplest path was probed: a task that needed nothing but the
  person's edit finished once the edit was accepted;
- the PR body, and the target's files listed apart from the person's;
- a run with a live agent, the full suite (CI) and the security review.

## Acceptance criteria

Part 1:

- [ ] A regression test, seen failing before the fix, makes a hand commit at a stop and gets past it with one
      `approve --accept-commits`. Without acceptance, `approve` exits 1 and changes no event.
- [ ] Each accepted row of "Cases" reaches a pushed PR in a test, with no hand-written event.
- [ ] Each refused row changes no event, and its message names the way on.
- [ ] A commit buried under later runner commits is offered, accepted, and no longer listed by `foreign_commits`.
- [ ] A hand commit followed by `reject`, and one made while paused and followed by `resume`, are each offered before any
      step starts. Declining changes no event.
- [ ] A forbidden file no stop asked for needs its own confirmation. `--accept-commits` alone is refused and names it.
- [ ] After a merge of the target branch, `paths` holds only the person's own changes and the conflicts they resolved, and
      the `affected` tier does not grow by the target's files.
- [ ] An accepted commit that fails a gate stops the run on that gate.
- [ ] A failing constraint gate still stops after `--accept-commits` alone, and passes only with `--constraint`.
- [ ] Accepted after `review`, the commit is verified and reviewed again before the push, with no conformance stop. With
      runner-settled approvals no person is asked again.
- [ ] A step whose work the commit took finishes and records the accepted sha.
- [ ] A task whose shelved work the person committed finishes after at most one more `approve`.
- [ ] After a merge of the target branch, its files are not listed as the person's forbidden files.
- [ ] A `dirty_tree` or forbidden-file stop names the accept command, and following its text gets the run past the stop.
- [ ] A test only the accepted commit affects runs at the `affected` tier.
- [ ] An uncommitted agent edit to a forbidden path is still caught after an acceptance.
- [ ] A resolver stop and its parent step both go on after one acceptance.
- [ ] A listed `ci.auto_merge` lane does not merge the run itself.
- [ ] A stale sha, an agent session, a live runner, a live agent without its runner and the runner's
      own name are each refused.
- [ ] The existing tests that refuse an unaccepted commit pass with their refusals unchanged.
- [ ] Playbook, `docs/feature-map.md`, `CHANGELOG.md` and the version are updated.

Part 2:

- [ ] A plan that names a forbidden file stops before its first task and shows the file and the change wanted.
- [ ] A step that needs a forbidden file it was not planned to change stops with the same ask, and its own edit is never
      kept or committed.
- [ ] That stop starts no resolver session and is not parked while another task could run.
- [ ] `approve` without the asked change names the missing file and does not go on, with `--note` too. With the change
      accepted, or with `--no-edit-needed`, the run goes on, and the agent is told what the person changed.
- [ ] A `blocked_repeat` stop approved with `--note` still checks the asked files.
- [ ] Playbook, `docs/feature-map.md`, `CHANGELOG.md` and the version are updated.

## Open Questions

None
