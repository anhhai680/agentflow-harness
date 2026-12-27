# Proposal: fewer blocked runs

Status: approved

**Depends on:** none

Source: the Claude Code insights report of 2026-12-27 (58 sampled sessions, 2026-12-11 to 2026-12-27), checked against
the event logs of this repository's 83 runs started since 2026-12-11.

## Objective

Remove the causes that most often stop a run or send it into another fix round, and prefer a check that always runs
over an instruction an agent can skip.

The report and the logs disagree on what matters most. Two of the biggest blockers are not in the report, and one it
stresses is mostly fixed.

## Evidence

| Problem | Runs since 2026-12-11 | In the report? |
|---|---|---|
| A run stops over `.agentflow/` or `backlog.yml`, which an agent in a run can't edit | 10 of 83 runs, often with several stops each | No |
| The version bump collides with `main` or is missing | 11 of 83 runs | No |
| A review finds blocking bugs | 96 blocking findings | Yes, its top item |
| `sed -i` with GNU syntax fails on macOS | 68 errors in 21 runs | Yes, understated |
| A verification claim is stale | 155 claims, all in runs started by 2026-12-19, none since the #234 fix | Yes, but outdated |
| A prerequisite is not on `main` | 2 runs (#284, #247) | Yes |

The 96 blocking findings, sorted by hand, so the counts are approximate. The rest are mostly logic errors with no
common cause.

| Class | Findings |
|---|---|
| Weak or missing tests | 15 |
| Untrusted input or resource limits | 15 |
| Stale or false docs | 13 |
| Version bumps | 9 |
| Swallowed failures | 4 |

Lessons L-0001 to L-0003 already cover the first three classes in prose. By the scorecard's measure (blocking findings
from task reviews, per finished run that had one) the mean is 1.38 over the 40 such runs that ended since 2026-12-11,
and 1.44 over the 16 since 2026-12-19. The lessons' baseline was 2.14, over 7 runs to 2026-12-03. So the rate has
fallen, but it has levelled off above 1.

Fixes for those findings are often unproven. Of the 40 fix sessions after a blocking task review, 23 followed a finding in
code. About 13 of the 23 show a failing test after a test edit, and 5 edited no test. The next review blocked again in 10
of the 40, by a hand reading mostly over new problems rather than failed fixes. The 40 sessions and their re-reviews cost about $84.

## Decisions

Settled with the maintainer on 2026-12-27.

| # | Decision |
|---|---|
| D1 | Versions are assigned at release, not by each PR. Each PR adds a `changelog.d/` file instead |
| D2 | `preflight` is turned on, and its daily cache also depends on the starting commit's tree. No gate declares `inputs`. Warnings still fail the pack check |
| D3 | When a run's own change needs a pack edit, a plan task names the pack file and the exact edit, and marks it as a human's. A human makes it once, at the stop the engine already raises before the first task. The resolver still sees that stop first, but it passes a marked edit on and never removes it. The plan phase still needs no approval |
| D4 | Changes 1, 4 and 5 go first, in one PR built in an interactive session. It merges only when no run is open (running, waiting or paused) |
| D5 | Change 3 keeps safe parsing and the network block. The failure-modes list moves to change 5, in this pack's plan prompt only, and ships in the first PR |
| D6 | The maintainer cuts releases on demand, through a release PR of two commits that a script prepares. The tag goes on the first, which still carries the released version |
| D7 | Between releases, `main` carries the next, unreleased version |
| D8 | Only a PR that changes `agentflow/` outside its tests needs a `changelog.d/` file |
| D9 | A `policy` gate in the `build` and `verify` gate sets runs every policy check except the version and changelog check. That check stays in CI, and change 2 adds a `changelog` gate to `verify` alone for the `changelog.d/` file |
| D10 | Success is measured over 20 finished runs that had a task review, against a scorecard baseline of the runs that ended since 2026-12-11, frozen before the first PR merges |
| D11 | The rule against `sed -i` goes in the engine's preamble and in `CLAUDE.md` |
| D12 | All of change 6 stays deferred |
| D13 | A `lint` gate runs CI's ruff command in the `build` and `verify` gate sets, in the first PR |
| D14 | `CLAUDE.md` gains two rules: run the checks after the last edit, and test the failure modes listed in change 5 |
| D15 | Every gate in `build` is also in `verify`, so bug runs and late fixes get the same checks. The existing `portability` gate joins `verify` too |
| D16 | The pack sets `skills.map.review_feedback: agentflow-respond`, in the first PR. It covers task-review fixes only: the review phase's `plan_fixes` and `fix_findings` steps and interactive sessions keep `receiving-code-review` |
| D17 | A runner check that a review fix's test fails without the fix is deferred, with its own spec |
| D18 | If success criterion 4 is missed, the failure-modes list becomes a check: each failure mode names a test, and the runner confirms that it ran |

## Changes

### 1. Stop runs failing on pack state their agents can't fix

`test_this_repos_pack_validates_clean` (`agentflow/tests/test_portability.py`) is part of the `portability` gate. The
stops traced to it, in 8 of the 10 runs, have four causes:

| Cause | Runs | Covered by |
|---|---|---|
| The main checkout's pack was ahead of the run's branch: the test loads it through `pack.pack_config`, which always finds the main checkout | 3 (GitHub Enterprise E1, #235, #237) | Gate |
| The run started from a commit with a spec that had no backlog item | 2 (#262, #266) | Preflight |
| The run's own change made a pack edit necessary | 2 (verify-proof, merge-doors) | Plan task |
| The run added a spec with no backlog item to its own branch | 1 (#248) | Not covered |

Three stops are outside this table:

- **#190:** a pack change on `main` broke the engine's tests in CI. Not covered.
- **settings-gaps:** a false alarm from the engine's forbidden-file stop. A plan's `Modify:` line quoted a pack path in its
  changelog wording. A resolver session corrected the plan in under a minute. The plan prompt below makes this rarer.
- **#235, again:** its own fix also needed a pack edit. It was a bug run, which has no plan, so it is not covered: a bug
  run still stops at its fix step, and a human makes the edit there.

The changes:

- **Gate:** the test validates the pack in the branch under test, as `test_every_pack_validates_clean` in
  `test_config.py` already does.
- **Preflight (D2):** the pack sets `preflight.enabled: true`, which runs the `setup` gates, `portability` among them,
  before the first agent call. Today a pass is cached for the day by the machine's programs alone, so a later run would
  skip the gates even if `main` had changed. The cache key gains the hash of the starting commit's tree. The gates'
  `inputs` key is not used for this: once one gate declares it, `validate` warns about every `verify` gate without it,
  and `policy` can't declare it, because its result also depends on the base branch. A run stopped this way keeps its old
  starting commit, so the way out is to fix `main`, cancel the run and start it again. Playbook §14 describes the cache
  and changes with it.
- **Plan task (D3):** this pack's `plan.md` says to give each pack edit a human must make to the task that needs it: the
  file on the task's `Modify:` line, and in its text a line that starts with `**A human makes this edit:**` and gives the
  exact edit. It also says not to put a pack path on the `Modify:` line for any other reason. The engine already stops
  before the first task when an open task names a forbidden file (`_needs_human_files` in `feature_lane.py`).
- **Resolver first (D3):** that stop is `blocked`, which this pack sends to a resolver session before a human, and that
  stays. The stop has been raised seven times in the recorded runs. Six were mistakes in the plan, which the resolver
  corrected within two minutes. The seventh needed a human, and the resolver passed it on in 28 seconds. The risk is that
  it drops an edit the plan really needs, so this pack's `resolve.md` gains three rules for a forbidden file in a plan:
  - The edit is marked: stop as `blocked`, quote it exactly, and don't remove or reword it in the plan.
  - The edit is not marked: correct the plan if the task doesn't need it, as today. If the task does need it, stop as
    `blocked` and name it.
  - After the human's approval, when the session resumes: check that the edit is committed, take the file off the
    `Modify:` line, keep the marked line, and finish. If it is not committed, stop as `blocked` again.
- **One stop:** the human commits the edit in the run's worktree and approves the resolver's stop with
  `--accept-commits`. The last rule above is what keeps it to one stop: the approval is recorded on the resolver's step,
  not on `build`, so a plan that still lists the file would stop the run again. A trial with the fake agent showed both
  results. No engine change is needed.

### 2. Remove version collisions

Every PR edits `pyproject.toml`, `agentflow/pack.py` and `CHANGELOG.md`, so parallel runs claim the same number.
`CHANGELOG.md` shows the result: 3.118 sits above 3.119, and three separate changes share 3.117. Nothing has been tagged
since v3.0, so the numbers are not used as releases either.

- **Changelog files (D1, D8):** a PR that changes `agentflow/` outside its tests adds `changelog.d/<name>.md`. CI fails
  any other PR edit to the version or `CHANGELOG.md`, except in a release PR or a major bump.
- **Version on `main` (D7):** always the next, unreleased number, so a pack's `engine:` range and a `Retired` entry can
  name the version they ship in. A breaking PR raises it to the next major itself.
- **Before CI (D9):** a `changelog` gate, in `verify` only, fails when a change to `agentflow/` outside its tests has no
  `changelog.d/` file. It is not in `build`, where it would fail every task until one writes the file.
- **Releases (D6):** a script prepares the release PR as two commits. The first collects the `changelog.d/` files into
  `CHANGELOG.md` under the version `main` already carries. The second moves `main` to the following number. The
  maintainer merges it with a merge commit, not a squash, and pushes the tag on the first commit, so the tagged tree
  carries the version it is tagged with. Nothing pushes to `main` automatically.
- **Also changes:** what states or enforces the rule that every PR bumps the version: `CLAUDE.md`, `ARCHITECTURES.md`
  (its table of common changes), `policy_checks.py`, `ci.yml` (a comment), `test_dev_guards.py`, `test_packaging.py`,
  `.claude/hooks/bash_guard.py`, and `.agentflow/prompts/parallel_eval.md`, which lists the version files as shared.

The cost: two installs between releases can show the same version. Two things rely on it today, and the spec for this
change covers both:

- **Graph index:** it rebuilds when the engine version changes. It gets its own index version, raised by any change to
  how the index is built.
- **`SETUP.md`:** its update guide compares version numbers. Its `diff` of the installed files becomes the only test of
  whether an install is current.

This change merges when no run (as in D4) and no pull request is open: an older branch carries a version bump, which the
new CI rule refuses.

Not chosen: the runner bumps the version at `finish`. The engine can't name this project's version files, so it would
need a new protected key that runs a command, and `sync-prs` would have to bump again whenever `main` moves.

### 3. Catch the common bugs before review

- **Safe parsing:** one module, `agentflow/untrusted.py`, parses YAML and dates with size limits and full error
  handling. Each caller passes the size limit its file has today. A test in `test_invariants.py` refuses direct
  `yaml.safe_load` and `fromisoformat` calls in every other module of `agentflow/`. It names two exceptions, which parse
  text the engine itself wrote: `config.py` reading the shipped `defaults/config.yaml`, and `user_seed.py` checking what
  it has just rendered.
- **No network in tests:** `conftest.py` blocks non-local sockets and sets `GIT_ALLOW_PROTOCOL=file:http`, so git can't
  reach a real remote over HTTPS or SSH. A trial of this block on the 37 test files closest to git hosts found one test
  that reaches a real host: `test_both_on_boards_tracker` in `test_switches.py` calls `dev.azure.com`. It gets a local
  stand-in first. The rest of the suite is still to be tried, in CI.

### 4. Run CI's policy and lint checks before the push

Only the build step of a feature run uses the `build` gate set. A bug run's fix step, and the fixes after verify and
review in every run, use only `verify`, which holds just `engine_tests` today. So the two sets change together (D15):

| Gate set | Today | After |
|---|---|---|
| `setup` | `portability` | `portability` |
| `build` | `portability` | `portability`, `policy`, `lint` |
| `verify` | `engine_tests` | `portability`, `policy`, `lint`, `engine_tests` (change 2 adds `changelog`) |

`.github/scripts/policy_checks.py` runs only in CI and reads committed files. It caused three extra CI fix rounds: one
version bump and two files that grew past the size limit.

- Add a mode that includes uncommitted files and make it a `policy` gate, without the version and changelog check (D9).
  That check would fail every task until the last one writes the entry.
- Decode git's output as UTF-8. The script uses the system's encoding today, which on Windows misreads this repository's
  files.
- While `finish` has a merge in progress, compare with the merge target, so changes from `main` don't count as the run's.
- Refuse new files whose names start with `-`. One run committed an empty file named `-i`.
- Mark the backlog item `check-l-0006` ready. It moves the whole-engine source scans into the `portability` gate, as its
  own piece of work.

Lint has the same gap. `bash_guard.py` runs ruff only when Claude commits or pushes, but in a run the runner commits, so
nothing enforces it before CI. It has not cost a CI fix round yet (0 of 9 in the 83 runs), because agents ran ruff
themselves in 72 of those runs.

- **A `lint` gate (D13):** `uvx ruff@0.17.4 check .`, the command CI runs, with `agent_check: true` so the build prompt
  lists it too. It declares no `affected` command, so it always checks the whole tree.
- **The pin:** `check_ruff_pin` compares the version in `CLAUDE.md` and `ci.yml`. It also reads `.agentflow/config.yaml`,
  so the third copy can't drift.

**`portability` in `verify`:** a bug run meets this gate only as a `setup` check, before an agent starts. A fix that
breaks an invariant therefore fails at the next phase's setup, outside the fix loop of the agent that caused it, and a
fix made after review isn't checked until CI. In `verify`, the failure goes back to that agent. The gate takes about 11
seconds (median of 550 runs of it).

### 5. Small instruction fixes

- **The engine's `_preamble.md` and `CLAUDE.md` (D11):** change files with the file-editing tool, not `sed -i`. The
  wording names no tool, because Codex reads the preamble too.
- **The engine's `_preamble.md`, test runs:** run tests in the foreground, in groups small enough to finish within the
  shell's time limit, and never pipe their output. Agents made 210 `Monitor` or `sleep` calls in 39 of the 83 runs, most
  of them apparently waiting for their own tests. The number is falling: 143 calls in the 28 runs started 2026-12-11 to
  2026-12-14, and 67 in the 55 since.
- **`verify.md`, the engine's and the pack's:** finish edits and delete temporary files before running the commands the
  result cites. Since the #234 fix, 9 of 31 verify steps needed a reminder, and 7 of those 9 had edited the worktree.
- **This pack's `plan.md` (D5):** each task lists the failure modes that apply to it, with a test for each. This is an
  instruction, and findings have levelled off under the lessons in prose, so success criterion 4 decides whether it
  becomes a check (D18). The failure modes, used here and in `CLAUDE.md`:
  - in code that parses external data (YAML, HTML, dates, API responses, config values): malformed or oversized input,
    out-of-range values, unusual paths, and loops that may not end;
  - in code that runs a check or calls something that can fail: a failure that is ignored, or recorded as a pass.
- **`CLAUDE.md` (D14):** two short rules, which also reach bug runs (they have no plan step) and interactive sessions:
  - After the last edit, including tests and temporary files, run every affected check again before calling work done.
    In a run, that means the commands the agent ran itself: the runner runs the gates again, and `verify.md` tells the
    agent not to.
  - Code with one of the failure modes above gets a test for it.
- **The review-feedback skill (D16):** `.agentflow/config.yaml` sets `skills.map.review_feedback: agentflow-respond`, the
  engine's bundled skill, which says to write a failing test first. None of the 40 fix sessions got a skill. Commit
  `e1cb3c1e` commented out the pack's `skills.map`, and a pack that writes its own `phases:` doesn't get the engine's
  default map either. The new entry replaces the commented-out block, which still names `receiving-code-review`.
  `CLAUDE.md` still says that `skills.map` records the whole stage table, so that sentence is corrected in the same PR.
  Its Review row stays, because it describes interactive sessions.

### 6. Deferred

- **Prerequisites:** the runner checks a spec's `**Depends on:**` line before the plan step. That would have caught #284
  but not #247, a bug run, which has no spec step, so the check must also cover bug runs, for example from the issue's
  own dependencies. Until then, a person adds a backlog item with `depends_on` before starting an issue that depends on
  other work.
- **Stale-claim gap:** `verify_proof.py` counts only edit tools, so a file changed through Bash doesn't make a claim
  stale.
- **Piped and background tests:** `verify_proof.py` trusts the shell call's error flag, so a failing `pytest … | tail`, or
  a background run that has not finished, would back a claim that it passed. It has not happened in the 83 runs: none of
  the 449 command claims used a pipe, and the 4 that used a background run had really passed. But agents piped about 490
  of 2,305 test commands, none with `pipefail`. Until this is fixed, the preamble rule in change 5 is the only guard.
- **Test strength:** a trial that removes a new guard clause and checks that a test fails.
- **Proof for review fixes (D17):** the runner checks that a review fix's new test fails on the code before the fix and
  passes after it. This takes one rule from the report's adversarial-reviewer idea: every finding is proven by a failing
  test. The fix session has to supply the proof, because reviewers are read-only and can't run tests. The bug lane's
  `expect: red` and `expect: green` checks are the starting point, but there the test is written in a step before the fix.
  Here one session writes both, so running the test against the old code is new work. The spec also says what happens to a
  finding that no test fits, such as a stale doc.

## Report suggestions not taken

| Suggestion | Why |
|---|---|
| A ruff hook after every edit | It would flag half-finished edits. The `lint` gate in change 4 checks the finished step instead, and the runner enforces it |
| A freshness guard with a Stop hook | `verify_proof.py` already checks claims against the commands that ran |
| Four parallel reviewers for up to three rounds | Review already costs about $171 of $1,125; the checks in change 3 are cheaper and run earlier. Four reviewers would cost about $290 for one round over the same tasks, against $84 for all the fix rounds they could prevent. Their rule that a failing test proves each finding is deferred, not dropped (D17) |
| The full suite after each change | It runs in CI only (`CLAUDE.md`, Commands) |
| A worktree orchestrator | Parallel waves already exist |
| A `finish-step` skill | `verify.md` and the runner's gates already set that order, except that no gate ran ruff and nothing told a build step to check after its last edit. Changes 4 and 5 close both gaps |
| A hostile-review subagent before handoff | A run with task reviews already gives each task a fresh reviewer session before its commit, so a second reviewer would mostly repeat it. The failure-modes list and the new `CLAUDE.md` rule ask for the same cases earlier, as tests |
| A log file for the agent's own slow test runs | The runner's gate logs don't cover these runs, but the waits are already falling, so change 5 adds an instruction (foreground, small groups, no pipes) instead of a log file |
| A check that a task is already built | Seen once: in the connect-hosts H2 run, Task 3 was built with Task 2. The extra step cost about $0.21 and 2 minutes and changed nothing |
| A Biome rule | It belongs in the pack of the repository that uses Biome, as `agent_check: true` on that gate |

## Coverage of the report

| What went wrong | Covered? |
|---|---|
| Blocking bugs found at review | Partly. Changes 2 and 3 address two classes, 24 of the 96 findings from all reviews. If task reviews have the same share, that alone would bring 1.38 per run to about 1.0. The failure-modes list (change 5) targets weak tests and swallowed failures, such as the discarded gate results in the report, but it is an instruction, not a check |
| Stale or incomplete verification | Yes. The #234 fix ended the stale claims, and change 5 addresses the remaining reminders, for build steps and interactive sessions too |
| `sed` syntax on macOS | Yes, change 5 |
| Lint failures that surface late | Yes, the `lint` gate in change 4 |
| Tests that reach the network | Yes, change 3 |
| A prerequisite that is not on `main` (#284, #247) | Not by a check: deferred (D12). `depends_on` in the backlog is the interim answer, and a person has to add it |
| Waiting on slow test runs | Partly: an instruction in change 5, not a check |
| A task that was already built | No. It cost too little to fix |
| SSH and Git setup on one machine | No. It is one-off machine setup |

## Compatibility

No change may break an existing pack, or make native Windows, which is experimental, work less well than today.

| Change | Other repositories | Windows |
|---|---|---|
| 1. Pack check | The test and the pack settings are this repository's. The cache change reaches only a pack that turns `preflight` on: its `setup` gates run once for each new starting commit, not once a day. The resolver's new rules are in this pack's `resolve.md`, so other packs keep theirs | No platform code |
| 2. Versions | Ranges such as `>=3,<4` and `>=3.28,<4` keep working, because the version still only rises | The release script is stdlib Python, runs no shell, and writes UTF-8 with LF endings. `changelog.d/` names use only lowercase letters, digits and hyphens |
| 3. Safe parsing | Every file that loads today still loads, anchors and aliases included. The limits are the ones the engine already has (`layers.py`, `detect.py`) | The network block allows loopback, which Windows uses where other systems use Unix sockets |
| 4. Policy and lint checks | The script and both gates are this repository's | UTF-8 decoding, and both gates start through `uv`, like the other gates |
| 5. Prompts | Text is only added, so no `Retired` entry is needed. A pack that overrides `_preamble.md` or `verify.md` keeps its own text. The failure-modes list, the `CLAUDE.md` rules and the `skills.map` entry are this repository's only | The rule applies to every platform |

Each PR proves its row: the fixture packs validate with 0 warnings, the golden files don't change, and CI's `windows` job
passes. Changes 2, 3 and 4 add their own new tests to that job, because it runs only a chosen subset. `config_edit.py` is
already over 1,000 lines, so change 3 may not grow it.

## Order

1. Changes 1, 4 and 5, in one PR. It still bumps the version under today's rule.
2. Change 2, with its own spec.
3. Change 3, with its own spec.

The first PR merges only when no run is open (D4), waiting and paused runs included. The runner reads the pack from the
main checkout, so the new gates would also reach those runs, whose worktrees don't have the new script mode. A run can't
edit `.agentflow/**` or `.claude/**`, so changes 1, 2, 4 and 5 need an interactive session.

## Settings page

No change adds a config key. `preflight.enabled` and `skills.map.review_feedback` already exist, and this pack only
sets them. If a spec adds a key, it carries its own "Settings page" section.

## Success criteria

Just before the first PR merges, `agentflow scorecard --freeze --from 2026-12-11` freezes the baseline. The criteria are
measured over the first 20 finished runs that had a task review and started after changes 1 to 5 are on `main`. `sed`
errors and version collisions are counted from the event logs.

1. No run stops because the main checkout's pack or backlog differs from its branch's. No run spends an agent call before
   it stops over a starting commit that fails the pack check: a preflight stop is the intended result there, not a miss.
2. No version collisions.
3. `sed` errors in at most one run.
4. Blocking findings from task reviews (the scorecard's `review_blocking:build`) at 1.0 per run or lower, against 1.38
   when this was written. If they stay above that, D18 applies.

## Open Questions

None
